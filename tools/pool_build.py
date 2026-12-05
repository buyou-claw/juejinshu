# -*- coding: utf-8 -*-
"""训练池生成器：`stocks.json` → 分钟完整性过滤 → `pool.json` + 入库生成物 `pool-counts.json`。

为什么需要它
------------
资源库 2026-11-25 重建之后，5 分钟数据不再整齐：3,808 只里只有 2,632 只覆盖到最新
交易日（2026-02-27），1,041 只止于 2001，135 只中途断在 2012 至 2025 之间。全量当
训练池的后果是随机开到一只分钟只有两年的票：15 分钟图缩两下就到头，用户会以为界面坏了
（`adr/0013`）。数据本轮不补，问题在**选票**这一层解决。

本脚本是池子的**唯一真源**，只做三件事：

1. 调 `juejinshu.domain.pool.build_pool()`（**与抽票同一个口径**，不在这里抄第二份）；
2. 把结果写进运行期数据根的 `pool.json`（默认 `<仓库>\\cache\\pool.json`，
   `juejinshu/core/paths.py::pool_path()`）—— 产品抽票用它；
3. 把同一个结果写成**入库的生成物** `analysis\\pool-counts.json` —— 文档门（
   `analysis/check_docs.py` 第 12 条）只跟这一份比，不再现算活库。

为什么要有第 3 步（票 02，`retro-2026-12-05`）
------------------------------------------------
第 12 条以前「读不到 `cache/pool.json` 就现算活库」。1.0.0 回填期池子从 2,632 涨到
3,546，于是这条判据对**每一棵树**都红：门读的是环境，不是仓库。生成物入库之后，
「这份数对应哪一版库」写在文件里，库怎么变都不影响门；要更新数字就重跑本脚本、把
生成物一起提交（`docs/09-数据质量.md` §7）。

生成物**不许**放 `analysis/reports/`：那个目录在 `.gitattributes` 里是 `merge=ours`，
并行树上各自重跑、合并一律取集成分支那份 —— 生成物会静默变旧，正是这一票要消灭的病。

资源库一个字节都不写（它是只读数据集）；`stocks.json` 原文不动。

幂等
----
`pool.json` 的 `built_at` 取资源库自己的构建时间（`meta.json` 的 `built_at`），不取当下时刻；
入库生成物里的 `generated_at` 只在**内容真的变了**的时候才更新。同一版库连跑两次，两份文件
字节完全一致（第二次会打印 `unchanged`，连 mtime 都不碰）。

用法
----
```
python tools\\pool_build.py                    # 写 pool.json + analysis\\pool-counts.json
python tools\\pool_build.py --lib <资源库>   # 指定资源库
python tools\\pool_build.py --check            # 只比对不写：两份都和盘上一致才退出 0
python tools\\pool_build.py --out .tmp\\pool.json   # 换个运行期输出位置（调试用）
python tools\\pool_build.py --artifact .tmp\\counts.json   # 换个生成物位置（调试用）
```

退出码：`0` 成功 / 一致；`1` `--check` 发现盘上不一致（哪一份、差在哪儿会打出来）；
`2` 找不到资源库（判据：目录里没有 `coverage.db`）；`3` 写不动（目标文件被别的进程
开着 / 没权限 —— 与「缺库」分开，不然一次 `WinError 5` 会被当成库的问题去查）。

约定
----
* 只用标准库；T1（控制台 GBK）靠模块顶部 `sys.stdout.reconfigure`。
* 重建资源库 / 补数据之后：重跑本脚本，池子跟着变，**代码一行不改**。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from juejinshu.core import paths                        # noqa: E402
from juejinshu.core.store import write_text_atomic       # noqa: E402
from juejinshu.data.resource import ResourceLibrary     # noqa: E402
from juejinshu.domain import pool                       # noqa: E402

#: 退出码 3 = 写不动（目标文件被别的进程开着 / 没有权限）。
#: 与 2 分开：2 只表示**找不到资源库**（判据是「目录里没有 coverage.db」）。
#: 以前一次 `WinError 5` 也退 2，下一个人会照着去查库（`AGENTS.md` T6、评审 A7）。
EXIT_WRITE = 3

#: 本机 v1 仓库（资源库在它里面；与 `tools\\exp.py`、`analysis/tests/v1_golden.py` 同一套探测）
V1_ROOT_ENV = "JJS_V1_ROOT"
DEFAULT_V1_ROOT = r"E:\ai_project\trader-pratice"

#: 入库生成物的相对路径（**仓库内**、随代码提交）。理由见模块头「为什么要有第 3 步」。
ARTIFACT_REL = Path("analysis") / "pool-counts.json"
#: 生成物自己记是谁写的、按哪版 schema 写的（将来换形状时好判新旧）。
#: schema 2（评审 R1 的 S1）：`library.path` → `library.dir` —— 生成物**入库**，不许带
#: 建池那台机器的绝对路径；定位靠目录名 + 下面那几个指纹（`stocks.json` / `meta.json` /
#: `coverage.db` 的 sha256 与字节数）。
TOOL_ID = "tools/pool_build.py"
SCHEMA = 2


def _candidates(explicit: str | None) -> list[Path]:
    """探测顺序：`--lib` → 环境变量/数据根（产品自己的四跳）→ v1 仓库。"""
    out: list[Path] = []
    if explicit:
        out.append(Path(explicit).expanduser())
    out.extend(paths.resource_lib_candidates())
    v1_root = Path(os.environ.get(V1_ROOT_ENV, "").strip() or DEFAULT_V1_ROOT)
    out.append(v1_root / "resource_lib")
    return out


def _find_lib(explicit: str | None) -> ResourceLibrary | None:
    """按候选顺序找库，判据与内核一致（目录里有 `coverage.db`）。"""
    for candidate in _candidates(explicit):
        try:
            lib = ResourceLibrary(candidate)
        except (OSError, ValueError, TypeError):
            continue
        if lib.ready:
            return lib
    return None


def _payload_text(payload: dict) -> str:
    """固定格式（缩进 1、保留中文、末尾换行）—— 幂等的前提是没有第二种写法。"""
    return json.dumps(payload, ensure_ascii=False, indent=1) + "\n"


def _report(lib: ResourceLibrary, payload: dict, out: Path, artifact: Path,
            elapsed_ms: float) -> None:
    """一张表：池子多大、排除多少、按原因分开、最新交易日、写到哪里。"""
    reasons = Counter(row["reason"] for row in payload["excluded"])
    total = len(payload["codes"]) + len(payload["excluded"])
    print("- 训练池 ------------------------------------------------")
    print("资源库      %s" % lib.path)
    print("池子        %d 只（stocks.json %d 只）" % (len(payload["codes"]), total))
    print("最新交易日  %s" % payload["latest_trade_day"])
    print("库构建时间  %s" % (payload["built_at"] or "（meta.json 没有 built_at）"))
    print("排除        %d 只" % len(payload["excluded"]))
    for reason in pool.REASONS:
        if reasons.get(reason):
            print("            %-22s %d" % (reason, reasons[reason]))
    print("运到期      %s" % out)
    print("入库生成物  %s（门只跟这一份比）" % artifact)
    print("耗时        %.0f ms" % elapsed_ms)
    print("--------------------------------------------------------")


# ---------------------------------------------------------------- 入库生成物
#
# 三块字段各有分工，别合并：
# * `pool` / `excluded` —— **门只看这两块**（只数 + 排除清单）；
# * `library` —— 这份数算在**哪一版库**上（目录名 + `meta.json` 的构建时间 + 三个文件的
#   sha256 / 字节数）。它的作用是将来有人问「为什么是 3,546 不是 3,547」时能回答，
#   **不是**让门去比它 —— 门一比，库一改就把全队的提交堵住，正是这一票要消灭的病；
#   **也不许写绝对路径**：这份文件进仓库，绝对路径等于把建池那台机器的私人目录提交上去
#   （评审 R1 的 S1：公共面扫描的「私人路径」判据不该为自己的生成物开豁免）；
# * `generated_at` —— 什么时候算的。同一版库连跑两次会**保留**旧戳，字节不变（幂等）。


def _path_of(lib: object, attr: str, fallback: str | None = None) -> Path | None:
    """取资源库的某个文件路径（假资源库缺属性 / 给了怪值都返 `None`，不抛）。"""
    raw = getattr(lib, attr, None)
    if not raw and fallback:
        base = getattr(lib, "path", None)
        raw = Path(base) / fallback if base else None
    if not raw:
        return None
    try:
        return Path(raw)
    except (TypeError, ValueError):
        return None


def _bytes_of(path: Path | None) -> int | None:
    try:
        return path.stat().st_size if path is not None else None
    except OSError:
        return None


def _sha256_of(path: Path | None) -> str | None:
    """整个文件的 sha256（分块读）；读不到 → `None`。

    `coverage.db` 331 MB 级，本机实测 0.9 s —— 值得：它是「这份数对应哪一版库」最硬的读数。
    """
    if path is None:
        return None
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _lines_of(path: Path | None) -> int | None:
    """行数（`progress.jsonl` 那种「跑到哪儿了」的读数）；读不到 → `None`。"""
    if path is None:
        return None
    try:
        with path.open("rb") as handle:
            return sum(1 for _line in handle)
    except OSError:
        return None


def _now() -> str:
    """带时区的本地时刻（秒级足够：区分的是「哪一次回填之后重算的」）。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _library_state(lib: object, payload: dict) -> dict:
    """这份数算在哪个库状态上：**目录名** + 库构建时间 + 三个文件的规模 / sha256。

    为什么只留目录名、不留绝对路径（评审 R1 的 S1）：这份文件**进仓库**。`analysis/
    tools_scan_public.py` 的头号判据就是「私人绝对路径不许混进会进仓库的文件」，而它为了让
    这道生成物过关，专门在 `POLICY` 里给自己开了一条豁免 —— 一条防线对**自己人**空转，
    比没有这条防线更糟。定位不需要绝对路径：目录名 `resource_lib` 加上 `stocks.json` /
    `meta.json` / `coverage.db` 的 sha256 与字节数，足够回答「这是哪一版库」。

    全是「读数」，缺了就落 `None`/`""`（假资源库、只读挂载、库正在被重建都不该让生成器崩）。
    """
    base = _path_of(lib, "path")
    coverage = _path_of(lib, "coverage_db", "coverage.db")
    stocks = _path_of(lib, "stocks_json", "stocks.json")
    meta = _path_of(lib, "meta_json", "meta.json")
    progress = _path_of(lib, "progress_jsonl", "progress.jsonl")
    return {"dir": base.name if base else "",
            "meta_built_at": str(payload.get("built_at") or ""),
            "meta_json_sha256": _sha256_of(meta),
            "stocks_json_sha256": _sha256_of(stocks),
            "coverage_db_bytes": _bytes_of(coverage),
            "coverage_db_sha256": _sha256_of(coverage),
            "progress_jsonl_lines": _lines_of(progress),
            "progress_jsonl_sha256": _sha256_of(progress)}


def build_artifact(lib: object, payload: dict, generated_at: str | None = None) -> dict:
    """入库生成物的载荷：只数 + 排除清单 + 库状态（字段分工见上面那段注释）。"""
    codes = sorted(str(row["code"]) for row in payload.get("codes") or [])
    excluded = sorted((str(row["code"]), str(row["reason"]))
                      for row in payload.get("excluded") or [])
    reasons = Counter(reason for _code, reason in excluded)
    return {"schema": SCHEMA,
            "tool": TOOL_ID,
            "generated_at": generated_at or _now(),
            "library": _library_state(lib, payload),
            "latest_trade_day": payload.get("latest_trade_day"),
            "pool": {"count": len(codes),
                     # 哪 3,546 只：整份清单不必入库，一个指纹足够判「同一批票」。
                     "codes_sha256": hashlib.sha256(
                         "\n".join(codes).encode("utf-8")).hexdigest()},
            "excluded": {"count": len(excluded),
                         "by_reason": {reason: reasons[reason] for reason in sorted(reasons)},
                         "items": {code: reason for code, reason in excluded}}}


def artifact_text(artifact: dict) -> str:
    """生成物的字节表示（缩进 1、保留中文、末尾换行）—— 与 `pool.json` 同一套写法。"""
    return _payload_text(artifact)


def _keep_stamp(artifact: dict, path: Path) -> dict:
    """盘上那份除了 `generated_at` 之外和新算的一样 → 沿用旧戳（幂等，见模块头）。"""
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return artifact
    if not isinstance(old, dict):
        return artifact
    stamp = old.get("generated_at")
    if stamp and {k: v for k, v in old.items() if k != "generated_at"} == {
            k: v for k, v in artifact.items() if k != "generated_at"}:
        artifact = dict(artifact, generated_at=stamp)
    return artifact


def _on_disk(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pool_build.py",
        description="训练池生成器：按分钟完整性过滤 stocks.json，写 pool.json（产品用）"
                    "与入库生成物 analysis\\pool-counts.json（门用）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lib", metavar="DIR", help="资源库目录（缺省走四跳探测 + v1 仓库）")
    parser.add_argument("--out", metavar="FILE", help="运行期输出路径（缺省 <数据根>\\pool.json）")
    parser.add_argument("--artifact", metavar="FILE",
                        help="入库生成物路径（缺省 <仓库>\\analysis\\pool-counts.json）")
    parser.add_argument("--check", action="store_true",
                        help="只比对不写：两份都与盘上一致才退出 0")
    parser.add_argument("--print-plan", action="store_true",
                        help="只打印探测结果与将要写的路径，不读库、不写盘")
    args = parser.parse_args(argv)

    out = Path(args.out).expanduser() if args.out else paths.pool_path()
    artifact_path = Path(args.artifact).expanduser() if args.artifact else ROOT / ARTIFACT_REL

    if args.print_plan:
        print("- 计划 --------------------------------------------------")
        for candidate in _candidates(args.lib):
            mark = "有 coverage.db" if (candidate / "coverage.db").is_file() else "-"
            print("  候选 %-50s %s" % (candidate, mark))
        print("  运到期 %s" % out)
        print("  生成物 %s" % artifact_path)
        print("--------------------------------------------------------")
        return 0

    lib = _find_lib(args.lib)
    if lib is None:
        print("找不到行情资源库（判据：目录里有 coverage.db）。试过：")
        for candidate in _candidates(args.lib):
            print("  %s" % candidate)
        print("修法：--lib 指定资源库目录，或设 JJS_RESOURCE_LIB / YF_RESOURCE_LIB。")
        return 2

    started = time.perf_counter()
    payload = pool.build_pool(lib)
    runtime_text = _payload_text(payload)
    artifact = _keep_stamp(build_artifact(lib, payload), artifact_path)
    artifact_body = artifact_text(artifact)
    elapsed_ms = (time.perf_counter() - started) * 1000
    _report(lib, payload, out, artifact_path, elapsed_ms)

    status = 0
    targets = ((out, runtime_text, "运到期 pool.json", len(payload["codes"])),
               (artifact_path, artifact_body, "入库生成物", len(payload["codes"])))
    for path, body, label, count in targets:
        same = _on_disk(path) == body
        if args.check:
            if same:
                print("[ok] %s 与现算的一致（%d 只）：%s" % (label, count, path))
            else:
                print("[no] %s 与现算的不一致：%s → 重跑一次（去掉 --check）" % (label, path))
                status = 1
            continue
        if same:
            print("[ok] %s 内容没变，不动盘上的文件（幂等）：%s" % (label, path))
            continue
        try:
            write_text_atomic(path, body)     # 临时文件 + 忙等重试（`core/store.write_text_atomic`）
        except OSError as exc:
            print("写不动 %s：%s" % (path, exc))
            print("这不是「找不到资源库」（那一条退 2）。多半是目标文件正被别的进程读着："
                  "等一拍重跑，或换个 --out / --artifact。")
            return EXIT_WRITE
        print("[ok] 写出 %s：%d 只（%d 字节）" % (label, count, len(body.encode("utf-8"))))
    return status


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""训练池生成器：`stocks.json` → 分钟完整性过滤 → `pool.json`（不入产品包）。

为什么需要它
------------
资源库 2026-11-25 重建之后，5 分钟数据不再整齐：3,808 只里只有 2,632 只覆盖到最新
交易日（2026-02-27），1,041 只止于 2001，135 只中途断在 2012 至 2025 之间。全量当
训练池的后果是随机开到一只分钟只有两年的票：15 分钟图缩两下就到头，用户会以为界面坏了
（`adr/0013`）。数据本轮不补，问题在**选票**这一层解决。

本脚本只做两件事：

1. 调 `juejinshu.domain.pool.build_pool()`（**与抽票同一个口径**，不在这里抄第二份）；
2. 把结果写进运行期数据根的 `pool.json`（默认 `<仓库>\\cache\\pool.json`，
   `juejinshu/core/paths.py::pool_path()`）。

资源库一个字节都不写（它是只读数据集）；`stocks.json` 原文不动。

幂等
----
`built_at` 取资源库自己的构建时间（`meta.json` 的 `built_at`），不取当下时刻：同一版库
连跑两次，文件字节完全一致（第二次会打印 `unchanged`，连 mtime 都不碰）。

用法
----
```
python tools\\pool_build.py                    # 生成 pool.json（库里四跳探测自动找库）
python tools\\pool_build.py --lib D:\\resource_lib   # 指定资源库
python tools\\pool_build.py --check            # 只比对不写：和盘上一致退出 0，不一致退出 1
python tools\\pool_build.py --out .tmp\\pool.json   # 换个输出位置（调试用）
```

退出码：`0` 成功 / 一致；`1` `--check` 发现盘上不一致；`2` 找不到资源库（判据：目录里
没有 `coverage.db`）；`3` 写不动（目标文件被别的进程开着 / 没权限 —— 与「缺库」分开，
不然一次 `WinError 5` 会被当成库的问题去查）。

约定
----
* 只用标准库；T1（控制台 GBK）靠模块顶部 `sys.stdout.reconfigure`。
* 重建资源库 / 补数据之后：重跑本脚本，池子跟着变，**代码一行不改**。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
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


def _report(lib: ResourceLibrary, payload: dict, out: Path, elapsed_ms: float) -> None:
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
    print("落到        %s" % out)
    print("耗时        %.0f ms" % elapsed_ms)
    print("--------------------------------------------------------")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pool_build.py",
        description="训练池生成器：按分钟完整性过滤 stocks.json，写出 pool.json（幂等）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lib", metavar="DIR", help="资源库目录（缺省走四跳探测 + v1 仓库）")
    parser.add_argument("--out", metavar="FILE", help="输出路径（缺省 <数据根>\\pool.json）")
    parser.add_argument("--check", action="store_true",
                        help="只比对不写：与盘上一致退出 0，不一致退出 1")
    parser.add_argument("--print-plan", action="store_true",
                        help="只打印探测结果与将要写的路径，不读库、不写盘")
    args = parser.parse_args(argv)

    if args.print_plan:
        print("- 计划 --------------------------------------------------")
        for candidate in _candidates(args.lib):
            mark = "有 coverage.db" if (candidate / "coverage.db").is_file() else "-"
            print("  候选 %-50s %s" % (candidate, mark))
        print("  输出 %s" % (Path(args.out) if args.out else paths.pool_path()))
        print("--------------------------------------------------------")
        return 0

    lib = _find_lib(args.lib)
    if lib is None:
        print("找不到行情资源库（判据：目录里有 coverage.db）。试过：")
        for candidate in _candidates(args.lib):
            print("  %s" % candidate)
        print("修法：--lib 指定资源库目录，或设 JJS_RESOURCE_LIB / YF_RESOURCE_LIB。")
        return 2

    out = Path(args.out).expanduser() if args.out else paths.pool_path()
    started = time.perf_counter()
    payload = pool.build_pool(lib)
    text = _payload_text(payload)
    elapsed_ms = (time.perf_counter() - started) * 1000
    _report(lib, payload, out, elapsed_ms)

    old: str | None = None
    if out.is_file():
        try:
            old = out.read_text(encoding="utf-8")
        except OSError:
            old = None
    if args.check:
        if old == text:
            print("[ok] 盘上的 pool.json 与现算的池子一致（%d 只）" % len(payload["codes"]))
            return 0
        print("[no] 盘上的 pool.json 与现算的池子不一致 → 重跑一次（去掉 --check）")
        return 1
    if old == text:
        print("[ok] 内容没变，不动盘上的文件（幂等）")
        return 0
    try:
        write_text_atomic(out, text)      # 临时文件 + 忙等重试（`core/store.write_text_atomic`）
    except OSError as exc:
        print("写不动 %s：%s" % (out, exc))
        print("这不是「找不到资源库」（那一条退 2）。多半是目标文件正被别的进程读着："
              "等一拍重跑，或换个 --out。")
        return EXIT_WRITE
    print("[ok] 写出 %d 只（%d 字节）" % (len(payload["codes"]), len(text.encode("utf-8"))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

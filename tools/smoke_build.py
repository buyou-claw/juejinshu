# -*- coding: utf-8 -*-
"""小规模池生成器：`pool.json` → 按固定 seed 抽 10 只 → `smoke.json`（不入产品包）。

为什么需要它
------------
本轮要在现有数据上把双盲训练**从头到尾跑通**（`docs/08`）。全量池 2,632 只里随机开局，
一局验不完某个功能（分钟图、仓位档、画线各自要复现同一只票），所以另开一个小规模池：
从训练池按固定 seed 抽 **10 只**写进 `smoke.json`，开局只在这 10 只里抽（`docs/08` §3、
`docs/04` §1.1）。名单可复现，出问题能回到同一只票上复现。

本脚本只做两件事：

1. 读 `pool.json` 的 `codes`（**池子的唯一档案**，不在这里重算过滤口径 —— 那是
   `juejinshu.domain.pool.build_pool()` 的活，`tools/pool_build.py` 生成）；
2. 调 `juejinshu.domain.pool.build_smoke()` 抽 10 只，写进运行期数据根的 `smoke.json`
   （默认 `<仓库>\\cache\\smoke.json`，`juejinshu/core/paths.py::smoke_path()`）。

**只认 `codes`**：`excluded` 里的票一只都不会进小规模池（票面判据第 3 条）。

幂等
----
抽签是「按 `sha256("<seed>:<code>")` 排序取前 N」，不依赖解释器版本的随机算法：同一份
`pool.json` + 同一个 seed 连跑两次字节完全一致（第二次打印 `unchanged`，连 mtime 都不碰）；
换 seed 名单跟着变，同样可复现。

用法
----
```
python tools\\smoke_build.py                     # 生成 smoke.json（seed 42 / 10 只）
python tools\\smoke_build.py --seed 7            # 换 seed（名单跟着变）
python tools\\smoke_build.py --check             # 只比对不写：一致退出 0，不一致退出 1
python tools\\smoke_build.py --print-plan        # 只打印路径与参数，不读不写
python tools\\smoke_build.py --pool .tmp\\pool.json --out .tmp\\smoke.json
```

退出码：`0` 成功 / 一致；`1` `--check` 发现盘上不一致；`2` 找不到 / 读不到 `pool.json`；
`3` 写不动（目标文件被别的进程开着 / 没权限 —— 与「读不到池子」分开，不然一次
`WinError 5` 会被当成缺池子去查）。

约定
----
* 只用标准库；T1（控制台 GBK）靠模块顶部 `sys.stdout.reconfigure`。
* 先跑 `python tools\\pool_build.py` 生成池子，再跑本脚本；重建资源库之后两条一起重跑。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from juejinshu.core import paths                 # noqa: E402
from juejinshu.core.store import write_text_atomic  # noqa: E402
from juejinshu.domain import pool                # noqa: E402

#: 退出码 3 = 写不动（目标文件被别的进程开着 / 没有权限）。
#: 与 2 分开：2 只表示**读不到 `pool.json`**。以前一次 `WinError 5` 也退 2，
#: 下一个人会照着去查池子（`AGENTS.md` T6、评审 A7）。
EXIT_WRITE = 3


def _pool_codes(path: Path) -> list[str] | None:
    """`pool.json` 的 `codes[].code`；文件不在 / 坏 / 形状不对 → `None`。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = payload.get("codes") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return None
    return [str(row["code"]) for row in rows
            if isinstance(row, dict) and row.get("code")]


def _report(source: Path, total: int, payload: dict, out: Path, elapsed_ms: float) -> None:
    """一张表：池子多大、抽几只、名单、落到哪、耗时。"""
    print("- 小规模池 ----------------------------------------------")
    print("池子        %s（%d 只）" % (source, total))
    print("抽签        seed=%d，取 %d 只" % (payload["seed"], len(payload["codes"])))
    print("名单        %s" % " ".join(payload["codes"]))
    print("落到        %s" % out)
    print("耗时        %.0f ms" % elapsed_ms)
    print("--------------------------------------------------------")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="smoke_build.py",
        description="小规模池生成器：从 pool.json 按固定 seed 抽 10 只，写出 smoke.json（幂等）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pool", metavar="FILE", help="输入 pool.json（缺省 <数据根>\\pool.json）")
    parser.add_argument("--out", metavar="FILE", help="输出路径（缺省 <数据根>\\smoke.json）")
    parser.add_argument("--seed", type=int, default=pool.SMOKE_SEED,
                        help="抽签种子（缺省 %d，换它就换名单）" % pool.SMOKE_SEED)
    parser.add_argument("--count", type=int, default=pool.SMOKE_COUNT,
                        help="抽几只（缺省 %d）" % pool.SMOKE_COUNT)
    parser.add_argument("--check", action="store_true",
                        help="只比对不写：与盘上一致退出 0，不一致退出 1")
    parser.add_argument("--print-plan", action="store_true",
                        help="只打印要读写的路径与参数，不读不写")
    args = parser.parse_args(argv)

    source = Path(args.pool).expanduser() if args.pool else paths.pool_path()
    out = Path(args.out).expanduser() if args.out else paths.smoke_path()

    if args.print_plan:
        print("- 计划 --------------------------------------------------")
        print("  输入 %-50s %s" % (source, "在" if source.is_file() else "缺"))
        print("  输出 %s" % out)
        print("  参数 seed=%d count=%d" % (args.seed, args.count))
        print("--------------------------------------------------------")
        return 0

    codes = _pool_codes(source)
    if codes is None:
        print("读不到训练池：%s（判据：JSON 里有 codes 列表）" % source)
        print("修法：先跑 python tools\\pool_build.py 生成 pool.json，或 --pool 指定文件。")
        return 2

    started = time.perf_counter()
    payload = pool.build_smoke(codes, seed=args.seed, count=args.count)
    text = pool.smoke_text(payload)
    elapsed_ms = (time.perf_counter() - started) * 1000
    _report(source, len(codes), payload, out, elapsed_ms)

    old: str | None = None
    if out.is_file():
        try:
            old = out.read_text(encoding="utf-8")
        except OSError:
            old = None
    if args.check:
        if old == text:
            print("[ok] 盘上的 smoke.json 与现算的名单一致（%d 只，seed=%d）"
                  % (len(payload["codes"]), payload["seed"]))
            return 0
        print("[no] 盘上的 smoke.json 与现算的名单不一致 → 重跑一次（去掉 --check）")
        return 1
    if old == text:
        print("[ok] 内容没变，不动盘上的文件（幂等）")
        return 0
    try:
        write_text_atomic(out, text)      # 临时文件 + 忙等重试（`core/store.write_text_atomic`）
    except OSError as exc:
        print("写不动 %s：%s" % (out, exc))
        print("这不是「读不到池子」（那一条退 2）。多半是目标文件正被别的进程读着："
              "等一拍重跑，或换个 --out。")
        return EXIT_WRITE
    print("[ok] 写出 %d 只（%d 字节）" % (len(payload["codes"]), len(text.encode("utf-8"))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

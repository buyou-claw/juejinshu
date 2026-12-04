# -*- coding: utf-8 -*-
"""票 19 · 单帧快照体积的量尺与复现器（`docs/03` §5 的 raw ≤400 KiB / gzip ≤100 KiB）。

为什么需要它
------------
票 03（库补全到 7 亿根）+ 票 05（8 个周期都出复权价）之后，同一 seed 的单帧从 608 KiB
涨到 1562 KiB，`accept_v0` 的 `chart.periods` 一步 40 s CDP 超时。要修就得先能**量**：
哪一节的字节在涨、涨到多少根、gzip 之后还剩多少。

本脚本不是产品代码、不入包：它只按 `docs/03` §7 的快照形状把**同一份状态**序列化成
线上字节（`server.snapshot_payload()` → `json.dumps(ensure_ascii=False)`，与
`server._json` 逐字节同口径），再按字段拆开数。

用法
----
```
python tools\\snapshot_budget.py --seed 1 --span 500                 # 8 个周期各量一次
python tools\\snapshot_budget.py --seed 1 --span -1 --advance 200     # 整条历史、推进 200 根
python tools\\snapshot_budget.py --seed 1 --periods 5m,1d --json      # 只要两个周期 + JSON
python tools\\snapshot_budget.py --seed 1 --repeat 3                  # 同一组合连跑 3 次（可复现性）
python tools\\snapshot_budget.py --seed 1 --report                    # 写 analysis/reports/snapshot_budget.json
python tools\\snapshot_budget.py --hunt 1..40 --span 500              # 扫 seed，找最坏帧
```

判据口径
--------
* **最坏帧** = 同一局里 8 个周期中 raw 最大的那一帧（不是「1d 那一帧」）；
* `raw` = `/api/snapshot` 不压时的响应体字节（`json.dumps(..., ensure_ascii=False)`）；
* `gzip` = 同一份文本按 `server.GZIP_LEVEL` 压出来的字节（`mtime=0`，与线上同一实现）；
* `chart.*` 的每一节按「`{"键":值}` 的总字节 − 键名与标点」精确扣出来（同一套 separators）。

约定
----
* 只用标准库 + 仓库自己的解释器（`$env:JJS_PYTHON`）；控制台 GBK 靠 `utf8_console()`。
* **不写产品代码**：量的是现有快照，改快照的是 `kernel/providers/live.py`。
* 资源库要真库（`coverage.db` 在）。找不到就退出 2，不猜。
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools._console import rule, say, utf8_console, width   # noqa: E402

utf8_console()

from juejinshu.data import resource as resource_mod          # noqa: E402
from juejinshu.domain import periods as periods_mod         # noqa: E402
from juejinshu.kernel import api, bridge, server            # noqa: E402
from juejinshu.kernel.providers import live                 # noqa: E402

VERSION = "1.0"
#: 8 个周期（`docs/03` §5，界面页签顺序）
ALL_PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")
#: 资源库探测：与产品同一套（`resource_lib` 里要有 `coverage.db`）
LIB_MARKER = "coverage.db"
DEFAULT_V1_ROOT = Path(r"E:\ai_project\trader-pratice")
#: 预算真值（`docs/03` §5 / `adr/0016`）
RAW_BUDGET_BYTES = 400 * 1024
GZIP_BUDGET_BYTES = 100 * 1024


# ------------------------------------------------------------------ 量尺

def _dump(value: Any) -> str:
    """与 `server._json` 同口径的序列化（默认 separators，`ensure_ascii=False`）。"""
    return json.dumps(value, ensure_ascii=False)


def _bytes(value: Any) -> int:
    return len(_dump(value).encode("utf-8"))


def _field_bytes(key: str, value: Any) -> int:
    """`{"key": value}` 里 **value 本身** 的字节（键名与标点扣掉）。"""
    overhead = len(key) + 6          # `{` + `"key"` + `: ` + `}` + 两个引号
    return max(0, _bytes({key: value}) - overhead)


def _points(lines: Iterable[Any]) -> int:
    """一组线里 `data` 的点数合计（指标折线的「根数」就是它）。"""
    total = 0
    for line in lines or ():
        if isinstance(line, dict):
            total += len(line.get("data") or [])
    return total


@dataclass
class Frame:
    """一帧（某周期的快照）的读数。"""

    period: str
    raw: int = 0
    gzip: int = 0
    bars: int = 0
    line_points: int = 0
    parts: dict[str, int] = field(default_factory=dict)
    indicator_parts: dict[str, int] = field(default_factory=dict)
    top: dict[str, int] = field(default_factory=dict)
    elapsed_ms: float = 0.0
    text: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "period": self.period,
            "raw_bytes": self.raw,
            "raw_kib": round(self.raw / 1024, 1),
            "gzip_bytes": self.gzip,
            "gzip_kib": round(self.gzip / 1024, 1),
            "bars": self.bars,
            "line_points": self.line_points,
            "over_budget": (self.raw > RAW_BUDGET_BYTES or self.gzip > GZIP_BUDGET_BYTES),
            "parts": dict(sorted(self.parts.items(), key=lambda kv: -kv[1])),
            "indicator_parts": dict(sorted(self.indicator_parts.items(), key=lambda kv: -kv[1])),
            "top": dict(sorted(self.top.items(), key=lambda kv: -kv[1])),
            "elapsed_ms": round(self.elapsed_ms, 1),
        }


def measure_frame(snapshot: dict[str, Any], period: str, elapsed_ms: float = 0.0) -> Frame:
    """一份快照 → 一帧读数（`parts` 是 `chart.*` 的逐项字节，`top` 是各顶层分区的字节）。"""
    text = _dump(snapshot)
    frame = Frame(period=period, raw=len(text.encode("utf-8")),
                  gzip=len(gzip.compress(text.encode("utf-8"), server.GZIP_LEVEL, mtime=0)),
                  elapsed_ms=elapsed_ms, text=text)
    chart = snapshot.get("chart") or {}
    frame.bars = len(chart.get("bars") or [])
    for key, value in chart.items():
        frame.parts[key] = _field_bytes(key, value)
    indicators = chart.get("indicators") or {}
    for key, value in indicators.items():
        frame.indicator_parts[key] = _field_bytes(key, value)
    frame.line_points = (_points(indicators.get("main_lines"))
                         + _points(indicators.get("sub_lines")))
    for key, value in snapshot.items():
        frame.top[key] = _field_bytes(key, value)
    return frame


# ------------------------------------------------------------------ 会话

def find_lib(explicit: str | None) -> Path | None:
    """资源库：`--lib` → `YF_RESOURCE_LIB` / `JJS_RESOURCE_LIB` → v1 主 clone。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    for name in ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB"):
        import os
        raw = os.environ.get(name, "").strip()
        if raw:
            candidates.append(Path(raw))
    candidates.append(DEFAULT_V1_ROOT / "resource_lib")
    for path in candidates:
        try:
            if (path / LIB_MARKER).is_file():
                return path
        except OSError:
            continue
    return None


def open_context(root: Path, lib: Path, seed: int) -> api.KernelContext:
    found = resource_mod.find_resource_lib(path=lib)
    if found is None:
        raise SystemExit(f"资源库里没有 {LIB_MARKER}：{lib}")
    return api.KernelContext(root=root, resource_lib=found, seed=seed)


def start_session(ctx: api.KernelContext, span: int, steps: int = 0,
                  symbol: str | None = None) -> dict[str, Any]:
    """开一局（`span<0` = 整条历史），可选推进 `steps` 根。"""
    args: dict[str, Any] = {
        "cash": 100000, "span_days": span, "allow_short": False,
        "hide_date": True, "hide_name": True,
        "random_pick": symbol is None,
    }
    if symbol:
        args["symbol"] = symbol
    try:
        bridge.dispatch(ctx, "train.start", args)      # 失败抛 KernelError
    except Exception as exc:                            # noqa: BLE001 — 量尺不吞产品异常
        raise SystemExit(f"开局失败：{exc}") from None
    result = {"snapshot": None}
    for _ in range(max(0, steps)):
        if live.current_session(ctx).expired:
            break
        bridge.dispatch(ctx, "replay.next", {})
    return {}


def goto_period(ctx: api.KernelContext, period: str) -> dict[str, Any]:
    """切到某个周期并取回**线上口径**的那份快照（`server.snapshot_payload`）。"""
    try:
        bridge.dispatch(ctx, "chart.period", {"period": period})
    except Exception as exc:                            # noqa: BLE001
        raise SystemExit(f"切 {period} 失败：{exc}") from None
    return server.snapshot_payload(ctx)


# ------------------------------------------------------------------ 输出

def pad(text: Any, size: int = 8) -> str:
    text = str(text)
    return text + " " * max(0, size - width(text))


def print_frames(frames: list[Frame], *, seed: int, span: int, steps: int,
                 code: str) -> Frame:
    worst = max(frames, key=lambda f: f.raw)
    rule(f"快照体积 · seed={seed} · span={span} · advance={steps} · 票={code}")
    say(f"{pad('周期', 7)}{pad('根数', 10)}{pad('线点', 10)}{pad('raw', 12)}"
        f"{pad('gzip', 11)}结论")
    for frame in frames:
        flag = "超预算" if frame.raw > RAW_BUDGET_BYTES else "ok"
        gz = "超预算" if frame.gzip > GZIP_BUDGET_BYTES else "ok"
        say(f"{pad(frame.period, 7)}{pad(frame.bars, 10)}{pad(frame.line_points, 10)}"
            f"{pad(f'{frame.raw / 1024:.1f} KiB', 12)}"
            f"{pad(f'{frame.gzip / 1024:.1f} KiB', 11)}{flag}/{gz}")
    rule(f"最坏帧 {worst.period}：raw {worst.raw / 1024:.1f} KiB / "
         f"gzip {worst.gzip / 1024:.1f} KiB（预算 400 / 100 KiB）")
    say("chart 分区占比（最坏帧）：")
    total = max(1, worst.raw)
    for key, size in sorted(worst.parts.items(), key=lambda kv: -kv[1]):
        say(f"  {pad(key, 16)}{pad(f'{size / 1024:.1f} KiB', 12)}{size / total:6.1%}")
    say("chart.indicators 内部（最坏帧）：")
    for key, size in sorted(worst.indicator_parts.items(), key=lambda kv: -kv[1]):
        say(f"  {pad(key, 16)}{pad(f'{size / 1024:.1f} KiB', 12)}")
    say("顶层分区 top 5（最坏帧）：")
    for key, size in sorted(worst.top.items(), key=lambda kv: -kv[1])[:5]:
        say(f"  {pad(key, 16)}{pad(f'{size / 1024:.1f} KiB', 12)}{size / total:6.1%}")
    return worst


def measure(seed: int, span: int, steps: int, periods: list[str], *,
            lib: Path | None = None, symbol: str | None = None,
            root: Path | None = None) -> tuple[list[Frame], str]:
    """一局 → 8 个周期各一帧。返回 `(frames, 票代码)`。"""
    lib = lib or find_lib(None)
    if lib is None:
        raise SystemExit(f"找不到资源库（要有 {LIB_MARKER}）：用 --lib 指一个")
    work = root or Path(tempfile.mkdtemp(prefix="jjs-budget-"))
    ctx = open_context(work, lib, seed)
    start_session(ctx, span, steps, symbol)
    session = live.current_session(ctx)
    code = str(getattr(session, "code", "") or "?")
    frames: list[Frame] = []
    for period in periods:
        started = time.monotonic()
        snapshot = goto_period(ctx, period)
        frames.append(measure_frame(snapshot, period, (time.monotonic() - started) * 1000))
    return frames, code


def parse_periods(raw: str) -> list[str]:
    if not raw or raw == "all":
        return list(ALL_PERIODS)
    wanted = [part.strip() for part in raw.split(",") if part.strip()]
    unknown = [part for part in wanted if part not in ALL_PERIODS]
    if unknown:
        raise SystemExit(f"没有这些周期：{unknown}（可选：{'/'.join(ALL_PERIODS)}）")
    return wanted


def parse_hunt(raw: str) -> list[int]:
    """`1..40` / `1,5,9` / `20260101` → seed 列表。"""
    raw = raw.strip()
    if ".." in raw:
        low, high = raw.split("..", 1)
        return list(range(int(low), int(high) + 1))
    return [int(part) for part in raw.split(",") if part.strip()]


# ------------------------------------------------------------------ 入口

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="snapshot_budget.py",
        description="票 19：单帧快照体积的量尺（raw ≤400 KiB / gzip ≤100 KiB）",
        epilog="口径见 docs/03 §5；量的是 server.snapshot_payload() 的线上字节。",
    )
    parser.add_argument("--seed", type=int, default=1, help="选股种子（可复现）")
    parser.add_argument("--span", type=int, default=500,
                        help="跨度交易日（<0 = 整条历史；accept_v0 抽的是 300–500）")
    parser.add_argument("--advance", type=int, default=0, help="开局后推进多少根再量")
    parser.add_argument("--periods", default="all", help=f"逗号分隔，或用 all（{','.join(ALL_PERIODS)}）")
    parser.add_argument("--symbol", default=None, help="指定票（不给就按 seed 随机选）")
    parser.add_argument("--lib", default=None, help="资源库目录（默认按三跳探测）")
    parser.add_argument("--root", default=None, help="运行期数据根（默认临时目录）")
    parser.add_argument("--repeat", type=int, default=1, help="同一组合连跑几次（看字节是否稳定）")
    parser.add_argument("--hunt", default=None,
                        help="扫 seed 找最坏帧：`1..40` 或 `1,5,9`（只看每个 seed 的最坏帧）")
    parser.add_argument("--json", action="store_true", help="额外打印 JSON")
    parser.add_argument("--report", action="store_true",
                        help="写 analysis/reports/snapshot_budget.json（生成物，别手改）")
    parser.add_argument("--version", action="version", version=f"snapshot_budget.py {VERSION}")
    args = parser.parse_args(argv)

    periods = parse_periods(args.periods)
    lib = find_lib(args.lib)
    if lib is None:
        say(f"找不到资源库（要有 {LIB_MARKER}）：用 --lib 指一个，或设 JJS_RESOURCE_LIB")
        return 2
    root = Path(args.root) if args.root else None

    if args.hunt:
        return _hunt(args, periods, lib, root)

    payload: dict[str, Any] = {"version": VERSION, "seed": args.seed, "span": args.span,
                               "advance": args.advance, "frames": []}
    worst: Frame | None = None
    code = "?"
    for attempt in range(max(1, args.repeat)):
        frames, code = measure(args.seed, args.span, args.advance, periods, lib=lib,
                               symbol=args.symbol, root=root)
        worst = print_frames(frames, seed=args.seed, span=args.span,
                             steps=args.advance, code=code)
        if args.repeat > 1:
            say(f"  第 {attempt + 1}/{args.repeat} 次：最坏帧 {worst.raw} B / gzip {worst.gzip} B")
        payload["frames"] = [frame.as_dict() for frame in frames]
        payload["code"] = code

    assert worst is not None
    payload["worst"] = worst.as_dict()
    payload["budget"] = {"raw_bytes": RAW_BUDGET_BYTES, "gzip_bytes": GZIP_BUDGET_BYTES,
                         "ok": worst.raw <= RAW_BUDGET_BYTES and worst.gzip <= GZIP_BUDGET_BYTES}

    if args.report:
        target = ROOT / "analysis" / "reports" / "snapshot_budget.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        payload["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        payload["lib"] = str(lib)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8")
        say(f"报告 → {target}")
    if args.json:
        say(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0 if payload["budget"]["ok"] else 1


def _hunt(args: argparse.Namespace, periods: list[str], lib: Path,
          root: Path | None) -> int:
    seeds = parse_hunt(args.hunt)
    rows: list[dict[str, Any]] = []
    rule(f"扫 seed：{len(seeds)} 个 · span={args.span} · 周期={','.join(periods)}")
    say(f"{pad('seed', 8)}{pad('票', 12)}{pad('最坏周期', 10)}{pad('raw', 12)}gzip")
    best: dict[str, Any] | None = None
    for seed in seeds:
        try:
            frames, code = measure(seed, args.span, args.advance, periods, lib=lib, root=root)
        except SystemExit as exc:
            say(f"{pad(seed, 8)}开局/取数失败：{exc}")
            continue
        worst = max(frames, key=lambda f: f.raw)
        row = {"seed": seed, "code": code, "period": worst.period,
               "raw_bytes": worst.raw, "gzip_bytes": worst.gzip, "bars": worst.bars,
               "line_points": worst.line_points}
        rows.append(row)
        say(f"{pad(seed, 8)}{pad(code, 12)}{pad(worst.period, 10)}"
            f"{pad(f'{worst.raw / 1024:.1f} KiB', 12)}{worst.gzip / 1024:.1f} KiB")
        if best is None or row["raw_bytes"] > best["raw_bytes"]:
            best = row
    if best:
        rule(f"最狠：seed={best['seed']} 票={best['code']} 周期={best['period']} "
             f"→ {best['raw_bytes'] / 1024:.1f} KiB（{best['bars']} 根 / "
             f"{best['line_points']} 线点）")
    if args.json:
        say(json.dumps({"rows": rows, "worst": best}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


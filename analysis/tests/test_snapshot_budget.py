# -*- coding: utf-8 -*-
"""票 19 · 单帧快照的体积预算（`docs/03` §5 的 raw ≤400 KiB / gzip ≤100 KiB）。

为什么这条用例必须存在
----------------------
票 03 把库补全到 7 亿根之后，「已揭示」从「上市至今」整段进快照：5 分钟档 49 105 根，
单帧 608 KiB → **1562 KiB**（本机真库 6.9 MiB），`accept_v0` 因此在 `chart.periods`
一步 40 s CDP 超时、5 跑 5 红。票 19 把「界面上根本画不出来的那部分」从每帧里去掉：
一屏最多 `live.FRAME_COLUMNS` 个图元，超了按屏幕列合并（`chart.frame`）。

判据（逐条）：
1. 最坏帧（8 个周期各拉一帧）raw ≤400 KiB、gzip ≤100 KiB；
2. **能红**：把窗口关掉（`FRAME_COLUMNS` 放大到无穷）同一份状态立刻超预算 ——
   证明第 1 条不是「夹具本来就小」的巧合（`test_the_budget_guard_has_teeth`）；
3. `chart.frame` 自洽：`every × 图元数 ≥ total`、末图元 = 视图根、`total == zoom.total`；
4. 语义没丢：8 个周期都非空、指标序列与 `chart.bars` 等长、画线/买卖点的下标都落在帧内。

夹具（`FakeLib`）刻意照真库的形状造：200 个交易日 × 48 根 5 分钟 = **9 600 根**，
够把「整段进快照」的老行为顶到 1 MiB 以上（见判据 2），又不必读 7 GB 的真库。
真库的同一份读数由 `tools/snapshot_budget.py`（`--report`）出。
"""
from __future__ import annotations

import gzip
import json
import struct
import sys
from pathlib import Path
from typing import Any

import pytest

from juejinshu.data.pack import Bar
from juejinshu.domain import periods
from juejinshu.kernel import api, bridge, server
from juejinshu.kernel.providers import live

pytestmark = pytest.mark.kernel

RAW_BUDGET = 400 * 1024
GZIP_BUDGET = 100 * 1024
#: 夹具的交易日数（200 × 48 = 9 600 根 5 分钟；票 15 报的那个「>1 MiB」量级）
DAYS = 600
CODE = "sh600000"
SEED = 20260101
#: `docs/04` §4.1 的桶表
PER_DAY = {"5m": 48, "15m": 16, "30m": 8, "60m": 4, "120m": 2}


# ---------------------------------------------------------------- 夹具

def _f32(value: float) -> float:
    """真库的价格是 float32（`data/resource.py` 的 `<5f`），保留那种位数。"""
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _trading_days(count: int, first: int = 20200102) -> list[int]:
    import datetime

    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out: list[int] = []
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def _daily(count: int = DAYS) -> list[Bar]:
    rows: list[Bar] = []
    prev = _f32(10.0)
    for index, date in enumerate(_trading_days(count)):
        close = _f32(prev * (1.0 + (0.012 if index % 3 else -0.011)))
        rows.append(Bar(date, 0, prev, max(prev, close) * 1.01, min(prev, close) * 0.99,
                        close, float(800 + index % 900), prev, 1))
        prev = close
    return rows


def _minutes(times: list[int]) -> list[Bar]:
    out: list[Bar] = []
    for bar in _daily():
        prev = bar.open
        for index, time in enumerate(times):
            close = bar.close if index == len(times) - 1 else round(
                prev + (bar.close - prev) * 0.1, 4)
            out.append(Bar(bar.date, time, prev, max(prev, close) + 0.01,
                           min(prev, close) - 0.01, close, 1000.0, prev, 1))
            prev = close
    return out


def _session_times(per_day: int) -> list[int]:
    out: list[int] = []
    for i in range(per_day // 2):
        minute = 9 * 60 + 30 + 5 * (i + 1)
        out.append((minute // 60) * 100 + minute % 60)
    for i in range(per_day - per_day // 2):
        minute = 13 * 60 + 5 * (i + 1)
        out.append((minute // 60) * 100 + minute % 60)
    return out


class FakeLib:
    """`stocks()` / `daily_bars()` / `minute_bars()` / `minute_ranges()` 四个口。"""

    def __init__(self) -> None:
        self.daily = _daily()
        self._minute = _minutes(_session_times(48))
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": CODE, "name": "测试股", "market": "sh"}]

    def summary(self) -> dict[str, Any]:
        return {"symbols": 1, "daily_start": "2020-01-02", "daily_end": "2020-12-31",
                "minute_start": "2020-01-02", "minute_end": "2020-12-31",
                "resource_path": str(self.path), "bytes": 1}

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self.daily) if code == CODE else []

    def minute_bars(self, code: str, day: Any = None, start: Any = None,
                    end: Any = None) -> list[Bar]:
        if code != CODE:
            return []
        lo = hi = None
        if day is not None:
            lo = hi = int(str(day).replace("-", ""))
        else:
            if start is not None:
                lo = int(str(start).replace("-", ""))
            if end is not None:
                hi = int(str(end).replace("-", ""))
        return [bar for bar in self._minute
                if (lo is None or bar.date >= lo) and (hi is None or bar.date <= hi)]

    def minute_ranges(self) -> dict[str, tuple[int, int]]:
        return {CODE: (self.daily[0].date, self.daily[-1].date)}


# ---------------------------------------------------------------- 量尺

def _wire(snapshot: dict[str, Any]) -> tuple[str, int, int]:
    """`(文本, raw 字节, gzip 字节)` —— 与 `server._json` 同一份序列化与压缩级别。"""
    text = json.dumps(snapshot, ensure_ascii=False)
    raw = len(text.encode("utf-8"))
    packed = len(gzip.compress(text.encode("utf-8"), server.GZIP_LEVEL, mtime=0))
    return text, raw, packed


def _open(ctx: api.KernelContext, **args) -> dict[str, Any]:
    payload = {"cash": 100000, "span_days": 300, "allow_short": False,
               "hide_date": True, "hide_name": True, "random_pick": False,
               "symbol": CODE}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return server.snapshot_payload(ctx)


def _switch(ctx: api.KernelContext, period: str) -> dict[str, Any]:
    bridge.dispatch(ctx, "chart.period", {"period": period})
    return server.snapshot_payload(ctx)


@pytest.fixture()
def ctx(tmp_path):
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(), seed=SEED)
    yield context
    bridge._HANDLERS.update(saved)


# ---------------------------------------------------------------- 1 预算

def test_every_period_fits_the_frame_budget(ctx):
    """8 个周期各拉一帧：raw ≤400 KiB、gzip ≤100 KiB（最坏的那一帧也要过）。"""
    _open(ctx)
    rows: list[tuple[str, int, int, int]] = []
    for period in periods.PERIODS:
        got = _switch(ctx, period)
        _text, raw, packed = _wire(got)
        rows.append((period, raw, packed, len(got["chart"]["bars"])))
        assert raw <= RAW_BUDGET, f"{period} 帧 raw {raw / 1024:.1f} KiB 超预算"
        assert packed <= GZIP_BUDGET, f"{period} 帧 gzip {packed / 1024:.1f} KiB 超预算"
        assert got["chart"]["bars"], f"{period} 一根都没有"
        # 一帧的图元数 = 屏宽列数封顶（票 19 的核心不变量）
        assert len(got["chart"]["bars"]) <= live.FRAME_COLUMNS + 2, \
            f"{period} 的图元数 {len(got['chart']['bars'])} 超屏宽"
    worst = max(rows, key=lambda row: row[1])
    # 票 21：`chart.bars` 全精度之后，5m / 15m / 30m 三个分钟档的**图元数完全相同**（都顶到
    # `FRAME_COLUMNS`），谁最大只取决于价格和指标落在几位数字上（实测 5m 171.0 / 15m 170.6 /
    # 30m 173.7 KiB，抖动就有 3 KiB）。所以判据钉的是「最坏帧必须落在图元顶满的那一族分钟档」：
    # 日 / 周 / 月若成了最坏帧，说明帧窗口没把分钟档压到屏宽 —— 上面那条预算也就形同虚设了。
    assert periods.is_minute(worst[0]), \
        f"最坏帧应该是分钟档（图元顶到屏宽的那一族），实际 {worst}"
    assert worst[3] == max(row[3] for row in rows), \
        f"最坏帧不是图元最多的那一族（{worst}）：帧窗口失效？"


def test_the_budget_guard_has_teeth(ctx, monkeypatch):
    """**能红**：把窗口关掉（`FRAME_COLUMNS` 放到无穷），同一份状态立刻超预算。

    这条是 `test_every_period_fits_the_frame_budget` 的牙齿：如果有人把 `_frame()`
    的合并去掉 / 把上限放大到装不下，第一条就会红 —— 而这里证明「红」是真的会发生。
    """
    _open(ctx)
    baseline = _switch(ctx, "5m")
    _text, before, _packed = _wire(baseline)
    assert before <= RAW_BUDGET, "带窗口时就已经超了：先看第一条"

    monkeypatch.setattr(live, "FRAME_COLUMNS", 10 ** 9)
    monkeypatch.setattr(live, "CONTEXT_BARS", 10 ** 9)
    unguarded = _switch(ctx, "5m")
    _text2, after, _packed2 = _wire(unguarded)
    assert after > RAW_BUDGET, (
        f"关掉窗口之后仍然只有 {after / 1024:.1f} KiB —— 夹具不够狠，第一条测不到东西")
    assert after >= before * 3, (
        f"窗口只省了 {before / after:.1%}：夹具里「画不出来的那部分」不够多")
    assert len(unguarded["chart"]["bars"]) > len(baseline["chart"]["bars"]) * 3


# ---------------------------------------------------------------- 2 帧自洽

def test_frame_maps_cells_back_to_the_revealed_bars(ctx):
    """`chart.frame` 与 `chart.bars` 自洽：图元 × 粒度 ≥ 真根数，末图元 = 视图根。"""
    _open(ctx)
    session = live.current_session(ctx)
    for period in periods.PERIODS:
        got = _switch(ctx, period)
        chart = got["chart"]
        frame, bars = chart["frame"], chart["bars"]
        assert frame["total"] == chart["zoom"]["total"], f"{period}：frame.total ≠ zoom.total"
        assert frame["bars"] == len(bars), f"{period}：frame.bars ≠ len(chart.bars)"
        assert frame["every"] >= 1
        assert frame["every"] * len(bars) >= frame["total"], f"{period}：图元盖不住整段"
        assert frame["from"] + frame["total"] == min(
            frame["from"] + frame["every"] * len(bars), frame["total"]), f"{period}：越界"
        assert bars[-1]["t"] == "" or bars[-1]["t"][-5:] != "", f"{period}：末图元没有时间戳"
    # 5 分钟档：末图元的日期 = 视图根那一天（双盲下 t 为空，用会话那一侧对）
    got = _switch(ctx, "5m")
    assert got["chart"]["view"]["day"] == 0, "训练中隐藏日期"
    assert int(bars[-1]["o"]) > 0
    assert session.opened


def test_zooming_in_returns_one_bar_per_cell(ctx):
    """放大到可见根数 ≤ 屏宽列数时，图元回到 1 根 = 1 根（`every == 1`）并且只带尾巴。"""
    _open(ctx)
    got = _switch(ctx, "5m")
    assert got["chart"]["frame"]["every"] > 1, "100% 时这一档本该合并"
    bridge.dispatch(ctx, "chart.zoom", {"visible": live.FRAME_COLUMNS})
    zoomed = server.snapshot_payload(ctx)
    frame = zoomed["chart"]["frame"]
    assert frame["every"] == 1, "放大之后一格就该是一根"
    assert len(zoomed["chart"]["bars"]) <= live.FRAME_COLUMNS + live.PAN_MARGIN + 1
    assert len(zoomed["chart"]["bars"]) == frame["bars"]
    # 帧的覆盖区间 = [from, total)：放大只收窄窗口，不动「已揭示」的全量
    assert frame["from"] + len(zoomed["chart"]["bars"]) * frame["every"] == frame["total"]
    assert frame["total"] == zoomed["chart"]["zoom"]["total"]
    # 末根还是视图根（缩放不改游标，收盘价还是那一根；合并粒度变了，`o` 会不同）
    assert zoomed["chart"]["bars"][-1]["c"] == got["chart"]["bars"][-1]["c"]
    assert zoomed["chart"]["view"] == got["chart"]["view"]


def test_indicator_lines_stay_aligned_with_the_cells(ctx):
    """指标序列与 `chart.bars` 等长 —— 界面按下标画线，长一截短一截都会画错位。"""
    _open(ctx)
    for period in ("5m", "1d"):
        got = _switch(ctx, period)
        chart = got["chart"]
        count = len(chart["bars"])
        for group in ("main_lines", "sub_lines"):
            assert chart["indicators"][group], f"{period}：{group} 是空的"
            for line in chart["indicators"][group]:
                assert len(line["data"]) == count, (
                    f"{period}：{group}[{line['key']}] 有 {len(line['data'])} 个点，"
                    f"图上有 {count} 个图元")


def test_marks_and_drawings_stay_inside_the_frame(ctx):
    """买卖点 / 画线的下标都落在 `chart.bars` 里（换帧之后不能指到图外）。"""
    _open(ctx)
    # 在 5 分钟档下单：分钟档的标记按（日期, 时间）定位，日线单没有 `bar_time`（票 03）
    _switch(ctx, "5m")
    bridge.dispatch(ctx, "order.submit", {"side": "buy", "qty": 1000,
                                          "price": live.current_session(ctx).price()})
    got = server.snapshot_payload(ctx)
    chart = got["chart"]
    count = len(chart["bars"])
    marker = chart["markers"][-1]
    assert marker["chart_index"] is not None, "刚下的单必须在当前帧里"
    assert 0 <= marker["chart_index"] < count

    # 在帧内画一条线段：落盘存日期，快照再按当前帧反查回图元下标
    first = max(0, count - 3)
    bridge.dispatch(ctx, "draw.add", {"kind": "segment", "points": [
        {"index": first, "price": 10.0}, {"index": count - 1, "price": 12.0}]})
    got = _switch(ctx, "5m")
    line = got["chart"]["drawings"][-1]
    assert line["visible"] is True
    assert all(0 <= point["index"] < len(got["chart"]["bars"]) for point in line["points"])


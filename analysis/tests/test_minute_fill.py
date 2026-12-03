# -*- coding: utf-8 -*-
"""票 03 · 分钟档成交记在哪一根、标记画在哪（内核半边）。

口径：`.scratch/tablet-ux-2026-12-03/spec.md` 决定 7–10 与
`issues/03-分钟成交与标记.md` 的四条判据。这里只断言**快照与导出物**，不碰私有量：

1. 分钟档下单：`trades[].bar_time` = 视图游标那根分钟 K 的 `HHMM`，缺省成交价 = 那根的收盘
   （`chart.bars[-1].c` 是同一根，两边是同一个真值来源）；
2. `chart.markers[].chart_index` 在分钟档按（日期, 时间）定位 —— 它是 `chart.bars` 里的下标，
   取 `chart.bars[chart_index].t` 必须**就是下单时那根**的时间；
3. 切到日线：同一笔的 `chart_index` 指向当日那根（`chart.bars[chart_index].t` = 成交日）；
4. 日 / 周 / 月档成交：`bar_time` 是 `null`，标记照旧按 `trades[].index` / 成交日定位；
5. 用户手填价仍然优先（`bar_time` 照记）；
6. CSV 还是 15 列，且 `bar_time` **不进 CSV**（`docs/01` 的硬门）。

界面那一半（标记横向对准、纵向钳位与出窗箭头）在 `test_minute_marker_ui.py`。
"""
from __future__ import annotations

import csv

import pytest

from juejinshu.data.pack import Bar
from juejinshu.domain import csvio
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from sample_bars import _minutes_of_session, daily

pytestmark = pytest.mark.kernel

#: 一手（`trading.LOT_DEFAULT`；判据只看「成交了没有」，不猜别的档位）
LOT = 100
#: 15 分钟的桶表（`docs/04` §4.1，`test_view_cursor` 同一份手抄）：当日第 4 根 = 10:30
H15_4TH = 1030


# ---------------------------------------------------------------- 假资源库

def _build_minutes(dailies: list[Bar]) -> list[Bar]:
    """每个交易日 48 根 5 分钟，收盘对齐当日日线收盘（与 `test_view_cursor` 同一份造法）。"""
    times = _minutes_of_session(48)
    out: list[Bar] = []
    for bar in dailies:
        prev = bar.open
        for index, time in enumerate(times):
            close = bar.close if index == len(times) - 1 else round(
                prev + (bar.close - prev) * 0.1, 4)
            out.append(Bar(bar.date, time, prev, max(prev, close) + 0.01,
                           min(prev, close) - 0.01, close, 1000.0, prev, 1))
            prev = close
    return out


class FakeLib:
    """`stocks()` / `daily_bars()` / `minute_bars()` / `minute_ranges()`，只有一只票。"""

    def __init__(self, code: str = "sh600000", days: int = 900) -> None:
        self.code = code
        self.daily = daily(days)
        self._minute = _build_minutes(self.daily)
        self.path = "C:/fake/resource_lib"

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self.code, "name": "浦发银行", "market": "sh"}]

    def summary(self) -> dict:
        return {"symbols": 1, "daily_start": "2020-01-02", "daily_end": "2023-06-30",
                "minute_start": "2020-01-02", "minute_end": "2023-06-30",
                "resource_path": str(self.path), "bytes": 1}

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self.daily) if code == self.code else []

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list[Bar]:
        if code != self.code:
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
        return {self.code: (self.daily[0].date, self.daily[-1].date)}


# ---------------------------------------------------------------- 夹具

@pytest.fixture()
def ctx(tmp_path):
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(),
                                seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


def snap(ctx) -> dict:
    return api.snapshot(ctx)


def open_session(ctx, **args) -> dict:
    payload = {"cash": 100000, "span_days": 313, "allow_short": False,
               "hide_date": False, "hide_name": True, "random_pick": False,
               "symbol": "sh600000"}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return snap(ctx)


def switch(ctx, period: str) -> dict:
    bridge.dispatch(ctx, "chart.period", {"period": period})
    return snap(ctx)


def press(ctx, times: int = 1) -> dict:
    for _ in range(times):
        bridge.dispatch(ctx, "replay.next", {})
    return snap(ctx)


def buy(ctx, **args) -> None:
    args.setdefault("side", "buy")
    args.setdefault("qty", LOT)
    bridge.dispatch(ctx, "order.submit", args)


# ---------------------------------------------------------------- 1 分钟档

def test_a_minute_fill_records_the_bar_time_and_the_minute_close(ctx):
    """判据 1 + 2 的内核半边：`bar_time` 是游标那根，缺省价是那根的收盘。"""
    open_session(ctx)
    switch(ctx, "15m")
    got = press(ctx, 3)
    bar = got["chart"]["bars"][-1]                    # 视图游标那一根
    assert bar["t"].endswith("10:30"), "第三次「下一根」= 当日第 4 根 15 分"
    buy(ctx)

    got = snap(ctx)
    trade = got["trades"][0]
    assert trade["bar_time"] == H15_4TH, \
        "分钟档成交要记下视图游标那根的时间（HHMM）：%r" % (trade["bar_time"],)
    assert trade["price"] == pytest.approx(bar["c"]), \
        "缺省成交价 = 该分钟根的收盘：%r ≠ %r" % (trade["price"], bar["c"])
    assert trade["time"] == bar["t"][:10], "成交日还是那一根所在的交易日"


def test_a_minute_fill_marks_the_very_bar_the_cursor_was_on(ctx):
    """判据 1：`chart.markers` 有一条非空 `chart_index`，且落在下单那根上。"""
    open_session(ctx)
    switch(ctx, "15m")
    got = press(ctx, 3)
    stamp = got["chart"]["bars"][-1]["t"]
    buy(ctx)

    got = snap(ctx)
    markers = got["chart"]["markers"]
    assert len(markers) == 1, "一笔成交一条标记：%r" % (markers,)
    marker = markers[0]
    assert marker["chart_index"] is not None, "分钟档不再恒为 null"
    bars = got["chart"]["bars"]
    assert 0 <= marker["chart_index"] < len(bars)
    assert bars[marker["chart_index"]]["t"] == stamp, \
        "标记那根 = 下单时游标那根：%r ≠ %r" % (bars[marker["chart_index"]]["t"], stamp)


# ---------------------------------------------------------------- 2 切日线

def test_the_same_fill_points_at_that_day_after_switching_to_daily(ctx):
    """判据 2：切到日线，同一笔的 `chart_index` 指向当日那根。"""
    open_session(ctx)
    switch(ctx, "15m")
    press(ctx, 3)
    day = live.current_session(ctx).bar().date
    buy(ctx)

    got = switch(ctx, "1d")
    trade = got["trades"][0]
    marker = got["chart"]["markers"][0]
    assert marker["chart_index"] is not None
    assert got["chart"]["bars"][marker["chart_index"]]["t"] == trade["time"], \
        "日线的标记要落在成交那一个交易日"
    assert marker["chart_index"] == trade["index"], "日线仍是 `trades[].index` 那套下标"
    assert live._fmt(day) == trade["time"], "成交日 = 下单时交易游标所在那一天"


# ---------------------------------------------------------------- 3 日/周/月

@pytest.mark.parametrize("period", ["1d", "1w", "1M"])
def test_a_daily_weekly_or_monthly_fill_has_no_bar_time(ctx, period):
    """日 / 周 / 月档：`bar_time` 是 `null`，标记定位不变（`docs/03` §7 的只增口径）。"""
    open_session(ctx)
    switch(ctx, period)
    got = press(ctx, 2)
    close = live.current_session(ctx).price()
    buy(ctx)

    got = snap(ctx)
    trade = got["trades"][0]
    assert trade["bar_time"] is None, "%s 档没有「哪一分钟」可言" % period
    assert trade["price"] == pytest.approx(close), "非分钟档仍是当前根收盘"
    marker = got["chart"]["markers"][0]
    assert marker["chart_index"] is not None, "非分钟档的标记定位本来就成立"
    assert got["chart"]["bars"][marker["chart_index"]]["t"] == trade["time"]


# ---------------------------------------------------------------- 4 手填价

def test_a_typed_price_still_wins_over_the_minute_close(ctx):
    """用户手填价优先；`bar_time` 照记那根（票面「用户手填价仍然优先」）。"""
    open_session(ctx)
    switch(ctx, "15m")
    got = press(ctx, 2)
    bar = got["chart"]["bars"][-1]
    typed = round(float(bar["c"]) - 0.01, 2)
    buy(ctx, price=typed)

    got = snap(ctx)
    trade = got["trades"][0]
    assert trade["price"] == pytest.approx(typed), "手填价照原样成交"
    assert trade["bar_time"] == int(bar["t"][11:13] + bar["t"][14:16])
    assert got["chart"]["markers"][0]["chart_index"] is not None


# ---------------------------------------------------------------- 5 CSV 15 列

def test_the_csv_keeps_its_fifteen_columns_and_no_bar_time(ctx, tmp_path):
    """CSV 15 列一个字不动：`bar_time` 只进快照与存档，不进 CSV（`docs/01` 硬门）。"""
    open_session(ctx)
    switch(ctx, "15m")
    press(ctx, 1)
    buy(ctx)
    target = tmp_path / "exports" / "trades.csv"
    bridge.dispatch(ctx, "csv.export", {"path": str(target)})

    text = target.read_text(encoding=csvio.ENCODING)
    table = list(csv.reader(text.splitlines()))
    assert len(csvio.CSV_COLUMNS) == 15
    assert len(table[0]) == 15, "表头 15 列：%d" % len(table[0])
    assert all(len(row) == 15 for row in table), "每一行都 15 列"
    assert len(table) == 2, "表头 + 一笔成交"
    assert "bar_time" not in text, "新字段不许进 CSV"

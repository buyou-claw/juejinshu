# -*- coding: utf-8 -*-
"""票 06 · 视图游标与交易游标分离（`chart.view` / `chart.minute_note`，`docs/08` §5）。

判据 = 票面 4 条 checkbox + §5 的字段契约：

1. 15 分下连按 5 次「下一根」：`chart.view.index` 加 5、`session.index` 不变；
2. 推到当日末根再按一次：`session.index` 加 1、`chart.view.index` 归零；
3. 切回日线：`chart.view.index` 回到交易游标、`chart.view.period == "1d"`；
4. `chart.bars` 只画到视图游标那根（末根 = 视图根）；
5. §5 的两条形状：字段名一个不多一个不少；`chart.minute_note` 无缺口时为 `null`。

真值来自规格，不来自实现：15 分钟的 16 个收盘时刻是 `docs/04` §4.1 的桶表原文（下面
`_H15` 手抄一遍），字段名是 `docs/08` §5 原文。假资源库只有 1 只票，日线 + 每天 48 根
5 分钟，不碰 7 GB 真库。
"""
from __future__ import annotations

import pytest

from juejinshu.data.pack import Bar
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from sample_bars import _minutes_of_session, daily

pytestmark = pytest.mark.kernel

#: `docs/04` §4.1 的 15 分钟桶（桶结束时刻，一天 16 根）
_H15 = ("09:45", "10:00", "10:15", "10:30", "10:45", "11:00", "11:15", "11:30",
        "13:15", "13:30", "13:45", "14:00", "14:15", "14:30", "14:45", "15:00")

#: `docs/08` §5 的字段名（一个不多一个不少）
_VIEW_KEYS = {"period", "index", "day", "bars_in_day", "at_day_end"}


# ---------------------------------------------------------------- 假资源库

def _build_minutes(dailies: list[Bar]) -> list[Bar]:
    """每个交易日 48 根 5 分钟（`_minutes_of_session(48)`），收盘对齐当日日线收盘。"""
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
    """`stocks()` / `daily_bars()` / `minute_bars()` + 可选的 `minute_range()`。"""

    def __init__(self, code: str = "sh600000", days: int = 900,
                 minute_range: tuple[int, int] | None = None) -> None:
        self.code = code
        self.daily = daily(days)
        self._minute = _build_minutes(self.daily)
        # 缺省：分钟覆盖整段日线（= 没有缺口）；给 `minute_range` 就换成那一对日期
        self._range = minute_range or (self.daily[0].date, self.daily[-1].date)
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
        """分钟的「一票一行」索引（`coverage.db.minute_range`，票 03 的 `ResourceLibrary`）。"""
        return {} if self._range is None else {self.code: self._range}

    def without_minute_ranges(self) -> None:
        """模拟「资源库报不出这只票的分钟范围」（平板包 / 老数据包）。"""
        self._range = None


# ---------------------------------------------------------------- 夹具

@pytest.fixture()
def ctx(tmp_path):
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(),
                                seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


@pytest.fixture()
def gap_ctx(tmp_path):
    """分钟数据只到 2001 的票（真实资源库里 `sz000921` 就是这种）。"""
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run",
                                resource_lib=FakeLib(minute_range=(20000104, 20011231)),
                                seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


@pytest.fixture()
def silent_ctx(tmp_path):
    """资源库报不出这只票的分钟范围（平板包 / 老数据包）→ 不给假话。"""
    lib = FakeLib()
    lib.without_minute_ranges()
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run", resource_lib=lib, seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


def snap(ctx) -> dict:
    return api.snapshot(ctx)


def _total(got: dict) -> int:
    """已揭示的真 bar 根数（票 19：`chart.frame.total`；`chart.bars` 是图元）。"""
    return int(got["chart"]["frame"]["total"])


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


# ---------------------------------------------------------------- 1 连推 5 根

def test_five_presses_advance_only_the_view_cursor(ctx):
    """判据 1：15 分下连按 5 次，视图游标 +5，交易游标一厘米不动。"""
    open_session(ctx)
    got = switch(ctx, "15m")
    assert got["chart"]["view"]["period"] == "15m"
    assert got["chart"]["view"] == {"period": "15m", "index": 0,
                                    "day": live.current_session(ctx).bar().date,
                                    "bars_in_day": 16, "at_day_end": False}
    index_before = got["session"]["index"]
    date_before = live.current_session(ctx).bar().date

    got = press(ctx, 5)
    view = got["chart"]["view"]
    assert view["index"] == 5, "连按 5 次 = 当日第 6 根"
    assert view["bars_in_day"] == 16
    assert view["at_day_end"] is False
    assert got["session"]["index"] == index_before, "日内推 5 根，交易游标不许动"
    assert live.current_session(ctx).bar().date == date_before, "交易口径还停在同一交易日"


def test_intraday_presses_do_not_touch_the_trading_book(ctx):
    """交易口径：日内推根不写权益曲线、不清 T+1 的「当日开仓」（只有跨日那一下动）。"""
    open_session(ctx, allow_short=True)
    session = live.current_session(ctx)
    equity_before = list(session.equity_curve)
    bridge.dispatch(ctx, "order.open", {"side": "buy"})
    bridge.dispatch(ctx, "order.submit", {"side": "buy", "qty": 100})
    session = live.current_session(ctx)
    today_before = session.long.today
    equity_after_trade = list(session.equity_curve)

    switch(ctx, "15m")
    press(ctx, 5)
    assert live.current_session(ctx).long.today == today_before, "T+1 的当日开仓数量不许清"
    assert live.current_session(ctx).equity_curve == equity_after_trade, "日内推根不记账"
    assert len(equity_before) == len(equity_after_trade)


# ---------------------------------------------------------------- 2 跨日

def test_crossing_the_day_end_moves_the_trading_cursor_once(ctx):
    """判据 2：推到当日末根再按一次 → 交易游标 +1、视图游标归零、换日。"""
    open_session(ctx)
    got = switch(ctx, "15m")
    per_day = got["chart"]["view"]["bars_in_day"]
    assert per_day == len(_H15) == 16

    got = press(ctx, per_day - 1)
    view = got["chart"]["view"]
    assert view["index"] == per_day - 1
    assert view["at_day_end"] is True, "末根要能被界面识别（界面据此提示「再推就换日」）"
    index_before = got["session"]["index"]
    day_before = view["day"]

    got = press(ctx, 1)
    view = got["chart"]["view"]
    assert got["session"]["index"] == index_before + 1, "越过末根，交易游标 +1"
    assert view["index"] == 0, "新的一天从第一根开始"
    assert view["day"] > day_before, "视图的 day 跟着交易游标走"
    assert view["at_day_end"] is False
    assert view["bars_in_day"] == 16


def test_the_day_cross_is_where_the_book_is_written(ctx):
    """跨日那一刻才记一次权益 + 清 T+1（与日线推进同一套 `next_bar()`）。"""
    open_session(ctx)
    got = switch(ctx, "15m")
    per_day = got["chart"]["view"]["bars_in_day"]
    session = live.current_session(ctx)
    equity_len = len(session.equity_curve)
    cur_date = session.bar().date

    press(ctx, per_day)                    # per_day-1 根到末根 + 1 根换日
    session = live.current_session(ctx)
    assert session.bar().date > cur_date
    assert len(session.equity_curve) == equity_len + 1, "换日只记一次权益"


def test_pressing_past_the_window_end_keeps_the_view_on_the_last_bar(ctx):
    """窗口终点：交易游标推不动，视图停在当日末根（不许缩回当日第一根）。"""
    open_session(ctx, span_days=2)
    got = switch(ctx, "15m")
    per_day = got["chart"]["view"]["bars_in_day"]
    total_before = got["session"]["total"]
    press(ctx, per_day * total_before + 5)
    session = live.current_session(ctx)
    got = snap(ctx)
    assert session.cursor == session.stop_index, "游标停在窗口终点"
    assert got["session"]["expired"] is True
    assert got["chart"]["view"]["index"] == per_day - 1, "停在末根，不回到开头"
    assert got["chart"]["view"]["at_day_end"] is True


# ---------------------------------------------------------------- 3 切回日线

def test_switching_back_to_daily_reanchors_the_view_on_the_trading_cursor(ctx):
    """判据 3：切回日线时 `view.index` 回到交易游标，两条游标不会各走各的。"""
    open_session(ctx)
    switch(ctx, "15m")
    press(ctx, 3)
    back = switch(ctx, "1d")
    assert back["chart"]["view"]["period"] == "1d"
    assert back["chart"]["view"]["index"] == back["session"]["index"]
    assert back["chart"]["view"]["bars_in_day"] == 1
    assert back["chart"]["view"]["day"] == live.current_session(ctx).bar().date

    after = press(ctx, 1)
    assert after["session"]["index"] == back["session"]["index"] + 1
    assert after["chart"]["view"]["index"] == after["session"]["index"], "日线共用一条游标"

    # 再切回分钟：视图从当日起点重新走，不继承上一次的日内位置
    again = switch(ctx, "15m")
    assert again["chart"]["view"]["index"] == 0
    assert again["session"]["index"] == after["session"]["index"]


def test_weekly_and_monthly_advance_by_level(ctx):
    """日/周/月按**当前级别**推进（票 02）：按一次多一根，视图游标 = 交易游标。

    周线一下跨 1–5 个交易日（推到下一周最后一个交易日）、月线跨一整月；
    `chart.view.index` 仍等于 `session.index`（日/周/月共用交易游标，`adr/0012`）。
    """
    open_session(ctx)
    for period in ("1w", "1M"):
        got = switch(ctx, period)
        assert got["chart"]["view"]["index"] == got["session"]["index"]
        before_index = got["session"]["index"]
        before_bars = len(got["chart"]["bars"])
        after = press(ctx, 1)
        assert after["session"]["index"] > before_index + 1, f"{period} 按一次跨多天"
        assert len(after["chart"]["bars"]) == before_bars + 1, f"{period} 按一次多一根"
        assert after["chart"]["view"]["index"] == after["session"]["index"]


# ---------------------------------------------------------------- 4 chart.bars

def test_chart_bars_end_on_the_view_bar(ctx):
    """判据 4：`chart.bars` 只画到视图游标那根，推一根多一根（末根 = 视图根）。

    分钟窗口从票 01 起是**整段**（开局第一根 → 游标日，`adr/0020`），所以绝对根数 =
    已揭示的整天 × 每天根数 + `view.index` + 1；这里钉的是「每推一根只多这一根」
    与「末根的收盘 = 那一刻 5 分钟根的收盘」（`docs/04` §4.1：`close` = 组内末根）。

    票 19：`chart.bars` 的长度是**一帧的图元**（`chart.frame`），已揭示的真根数在
    `chart.frame.total` —— 判「整段」读后者，判「末根是哪一根」仍读 `bars[-1]`。
    """
    got = open_session(ctx)
    lib = live.current_session(ctx).pack.lib
    got = switch(ctx, "15m")
    base = _total(got)
    assert base > 1, "分钟窗口带左侧上下文"
    assert got["chart"]["bars"][-1]["t"][-5:] == _H15[0], "起点是当日第一根 15 分钟"
    today = got["chart"]["view"]["day"]

    got = press(ctx, 5)
    view = got["chart"]["view"]
    bars = got["chart"]["bars"]
    every = int(got["chart"]["frame"]["every"])
    assert view["index"] == 5
    assert _total(got) == base + 5, "推一根多一根（根数与 view.index 同步走）"
    # 票 19：末 `ceil(6/every)` 个图元盖住今天前 6 根，时间戳全落在 _H15[:6] 里
    tail = [bar["t"][-5:] for bar in bars[-(-(-6) // every):]]
    assert all(stamp in _H15[:6] for stamp in tail), tail
    assert bars[-1]["t"].endswith(_H15[5])
    assert bars[-1]["c"] == pytest.approx(_five_min_close(lib, today, _H15[5]))


def _five_min_close(lib: FakeLib, date: int, hhmm: str) -> float:
    """那一根 15 分钟的收盘 = 它组内最后一根 5 分钟的收盘（`docs/04` §4.1）。"""
    time = int(hhmm.replace(":", ""))
    for bar in lib.minute_bars(lib.code):
        if bar.date == date and bar.time == time:
            return bar.close
    raise AssertionError(f"假库里没有 {date} {hhmm} 这根 5 分钟")


def test_chart_bars_grow_one_per_press_and_never_show_the_rest_of_the_day(ctx):
    """推一根多一根：末根恒等于视图根，当日剩下那些根一根都不许提前露出来。

    票 19：`chart.bars` 是一帧的图元（一列可能盖多根），所以「已揭示根数」读
    `chart.frame.total`；「不许提前露未来」改成逐根比时间戳（比原来更强）。
    """
    open_session(ctx)
    switch(ctx, "15m")
    base = _total(snap(ctx))
    for step in range(1, 6):
        got = press(ctx, 1)
        view = got["chart"]["view"]
        bars = got["chart"]["bars"]
        assert view["index"] == step
        assert _total(got) == base + step
        assert bars[-1]["t"][-5:] == _H15[step]
        assert all(bar["t"] <= bars[-1]["t"] for bar in bars), "未来一根都不许露"
        assert len(bars) == got["chart"]["frame"]["bars"]


def test_after_a_day_cross_the_previous_day_comes_back_in_full(ctx):
    """跨日之后：前一天那 16 根是已揭示的上下文，新的这一天只到视图根。

    票 19：`chart.bars` 的图元可能一列盖多根（`chart.frame.every`），所以「前一天
    16 根齐全」换成「帧的覆盖范围装得下前一天整段」：`图元数 × every ≥ per_day`。
    """
    open_session(ctx)
    got = switch(ctx, "15m")
    per_day = got["chart"]["view"]["bars_in_day"]
    press(ctx, per_day)                    # per_day-1 根到末根 + 1 根换日
    got = snap(ctx)
    bars = got["chart"]["bars"]
    every = int(got["chart"]["frame"]["every"])
    assert got["chart"]["view"]["index"] == 0
    assert bars[-1]["t"][-5:] == _H15[0], "新的一天只给第一根"
    assert len(bars) * every >= per_day, "前一天 %d 根全在帧里" % per_day
    earlier = [bar for bar in bars if bar["t"][:10] < bars[-1]["t"][:10]]
    assert earlier, "帧里没有前一天的任何图元"
    # 跨日那一列把「昨收 + 今开」并在一格里（时间戳取今日第一根，与 `mergeColumns` 同），
    # 所以前一日的图元最多到倒数第二根；整段仍在帧内。
    assert earlier[-1]["t"][-5:] >= _H15[-2], earlier[-1]["t"]


# ---------------------------------------------------------------- 5 形状与缺口

def test_chart_view_and_minute_note_follow_the_contract(ctx):
    """§5：字段名一个不多一个不少；分钟覆盖住整段窗口时 `minute_note` 为 `null`。"""
    idle = snap(ctx)["chart"]
    assert set(idle["view"]) == _VIEW_KEYS
    assert idle["minute_note"] is None, "未开局不给缺口提示"

    got = open_session(ctx)                # hide_date=False，真日期
    assert set(got["chart"]["view"]) == _VIEW_KEYS
    assert got["chart"]["minute_note"] is None, "分钟覆盖住整段窗口 → 无缺口 → null"


def test_minute_note_reports_the_real_coverage_when_the_window_is_not_covered(gap_ctx):
    """缺口照实说：`该票分钟数据 2000-01-04 ~ 2001-12-31`（§5 的原文格式）。"""
    got = open_session(gap_ctx)
    assert got["chart"]["minute_note"] == "该票分钟数据 2000-01-04 ~ 2001-12-31"
    # 切周期不影响这条提示（它说的是这票的分钟覆盖，不是当前周期）
    assert switch(gap_ctx, "15m")["chart"]["minute_note"] == "该票分钟数据 2000-01-04 ~ 2001-12-31"


def test_minute_note_is_null_when_the_library_cannot_report_the_range(silent_ctx):
    """资源库报不出这只票的分钟范围 → `null`（宁可不说，也不说假话）。"""
    got = open_session(silent_ctx)
    assert got["chart"]["minute_note"] is None


def test_view_day_is_masked_while_dates_are_hidden(ctx):
    """双盲：`docs/03` §10 —— 同一根 K 线的日期字段一个打码就全打码。"""
    open_session(ctx, hide_date=True)
    got = switch(ctx, "15m")
    assert all(bar["t"] == "" for bar in got["chart"]["bars"])
    assert got["chart"]["view"]["day"] == 0, "隐藏日期时 day 不给真日期"
    assert got["chart"]["view"]["bars_in_day"] == 16, "打码的只是日期，根数照给"
    open_gap = switch(ctx, "1d")
    assert open_gap["chart"]["view"]["day"] == 0


def test_an_idle_kernel_still_has_both_fields(ctx):
    got = snap(ctx)
    assert got["chart"]["view"] == {"period": "1d", "index": 0, "day": 0,
                                   "bars_in_day": 0, "at_day_end": False}
    assert got["chart"]["minute_note"] is None

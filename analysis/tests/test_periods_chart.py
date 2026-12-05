# -*- coding: utf-8 -*-
"""票 08 · 实战屏的 8 个周期（`chart.period` + `chart.bars` 分区）。

判据（票面 1、2、4）：

1. 8 个周期都能切；切到 5 分钟时**左侧至少 240 根上下文**；
2. 15/30/60/120 由 5 分钟聚合、周/月由日线聚合（根数规则按 `docs/04` §4 独立算一遍）；
3. **截止重采样（双盲泄漏点）**：游标在周/月中途时，最后一根的 `date` == 游标日、
   `close` == 当日日线 close，图上没有任何游标日之后的时点；
4. 切周期不动 `session.index` / 游标日期 / 成交记录（持仓/现金归 06/07，别被重置）。

假资源库：日线 900 根 + **同一天的** 5 分钟（48 根/天），所以 15m 每天 16 根这类
根数规则可以直接数出来，不必碰 7 GB 真库。
"""
from __future__ import annotations

import datetime

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.domain import blind, periods
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from sample_bars import _minutes_of_session, daily

pytestmark = pytest.mark.kernel

BARS_PER_DAY = {"5m": 48, "15m": 16, "30m": 8, "60m": 4, "120m": 2}


# ---------------------------------------------------------------- 假资源库

class FakeLib:
    """`stocks()` / `daily_bars()` / `minute_bars()` 三个口，够 `blind.pick` 与 8 周期用。"""

    def __init__(self, code: str = "sh600000", days: int = 900) -> None:
        self.code = code
        self.daily = daily(days)
        self._minute = self._build_minutes(self.daily)
        self.path = "C:/fake/resource_lib"

    @staticmethod
    def _build_minutes(dailies: list[Bar]) -> list[Bar]:
        """每个交易日 48 根 5 分钟：收盘对齐当日日线收盘（方便断言「末根=当日」）。"""
        times = _minutes_of_session(48)
        out: list[Bar] = []
        for bar in dailies:
            prev = bar.open
            for index, time in enumerate(times):
                close = bar.close if index == len(times) - 1 else round(
                    prev + (bar.close - prev) * 0.1, 4)
                high = max(prev, close) + 0.01
                low = min(prev, close) - 0.01
                out.append(Bar(bar.date, time, prev, high, low, close, 1000.0, prev, 1))
                prev = close
        return out

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self.code, "name": "浦发银行", "market": "sh"}]

    @property
    def ready(self) -> bool:
        return True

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
            text = str(day).replace("-", "")
            lo = hi = int(text)
        else:
            if start is not None:
                lo = int(str(start).replace("-", ""))
            if end is not None:
                hi = int(str(end).replace("-", ""))
        return [b for b in self._minute
                if (lo is None or b.date >= lo) and (hi is None or b.date <= hi)]


@pytest.fixture()
def ctx(tmp_path):
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(), seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


def snap(ctx) -> dict:
    return api.snapshot(ctx)


def open_session(ctx, **args) -> dict:
    payload = {"cash": 100000, "span_days": 313, "allow_short": False,
               "hide_date": True, "hide_name": True, "random_pick": False,
               "symbol": "sh600000"}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return snap(ctx)


def switch(ctx, period: str) -> dict:
    bridge.dispatch(ctx, "chart.period", {"period": period})
    return snap(ctx)


def cursor_date(ctx) -> int:
    return live.current_session(ctx).bar().date


def _weekday(date: int) -> int:
    return datetime.date(date // 10000, (date // 100) % 100, date % 100).weekday()


def _iso_week(date: int) -> tuple[int, int]:
    day = datetime.date(date // 10000, (date // 100) % 100, date % 100)
    iso = day.isocalendar()
    return (iso[0], iso[1])


def advance_to_mid_week(ctx) -> None:
    """把游标推到「周中（周一~周三）且下一天还在同一 ISO 周」的那根。"""
    session = live.current_session(ctx)
    for _ in range(60):
        date = session.bar().date
        nxt = session.all_bars[session.cursor + 1].date
        if _weekday(date) <= 2 and _iso_week(date) == _iso_week(nxt):
            return
        bridge.dispatch(ctx, "replay.next", {})
    raise AssertionError("60 根内没找到周中的游标")


# ---------------------------------------------------------------- 8 个周期

@pytest.mark.parametrize("period", list(periods.PERIODS))
def test_every_period_can_be_switched_and_renders_bars(ctx, period):
    open_session(ctx)
    got = switch(ctx, period)
    assert got["chart"]["period"] == period
    assert got["chart"]["bars"], period
    closes = [bar["c"] for bar in got["chart"]["bars"]]
    assert all(c > 0 for c in closes), period
    # 末根就是游标那根（周期不同、时点相同）
    session = live.current_session(ctx)
    if periods.is_minute(period):
        # 票 06：分钟周期画到**视图游标**那根 —— 切进来停在当日起点（当日常开那根），
        # 所以末根不再是当日收盘（末根 = 当日第一根，`test_bar_counts...` 那边钉日期）。
        assert got["chart"]["view"]["index"] == 0, period
        assert got["chart"]["view"]["bars_in_day"] == BARS_PER_DAY[period], period
    else:
        assert closes[-1] == pytest.approx(session.bar().close, rel=1e-9), period


def test_bar_counts_follow_the_aggregation_rule(ctx):
    """根数规则独立算一遍：分钟级按「已揭示交易日 × 每天桶数」，周/月按 ISO 周 / 月份分组数。

    票 01 起分钟窗口是**整段**（开局第一根 → 游标日），窗口深度不再由天数预算决定；
    票 06 起末段是**当日起点**（视图游标 index=0）：根数 = 每天桶数 × 前几天 + `view.index` + 1
    —— 当日剩下的根还没揭示，一根都不许算进来。
    """
    open_session(ctx, hide_date=False)
    session = live.current_session(ctx)
    revealed = live._revealed(session)          # 票 19：图上那一段（已揭示 + 左侧上下文）
    assert len(switch(ctx, "1d")["chart"]["bars"]) == len(revealed)
    for period, per_day in BARS_PER_DAY.items():
        got = switch(ctx, period)
        bars, view = got["chart"]["bars"], got["chart"]["view"]
        days = len({_bar_date(bar) for bar in bars})
        frame = got["chart"]["frame"]
        assert view["index"] == 0, period
        assert view["bars_in_day"] == per_day, period
        # 票 19：图元可能一列盖多根（`frame.every`），交易日数按**覆盖范围**算
        assert days * frame["every"] >= len(revealed) - 1, \
            f"{period} 的交易日数 = 已揭示的日线根数（整段）"
        assert frame["total"] == per_day * (len(revealed) - 1) + view["index"] + 1, period
        assert frame["total"] <= live.MINUTE_BARS_LIMIT, f"{period} 超出根数上限"
        assert len(bars) <= live.FRAME_COLUMNS + 2, f"{period} 一帧的图元数超屏宽"
        assert _bar_date(bars[0]) == int(revealed[0].date), f"{period} 起点不是开局第一根"
        assert _bar_date(bars[-1]) == session.bar().date, f"{period} 末根不是游标日"
    weeks = len({_iso_week(bar.date) for bar in revealed})
    months = len({bar.date // 100 for bar in revealed})
    assert len(switch(ctx, "1w")["chart"]["bars"]) == weeks
    assert len(switch(ctx, "1M")["chart"]["bars"]) == months


def test_five_minute_keeps_the_whole_left_context(ctx):
    """票面判据 1：切到 5 分钟，游标左侧 ≥ 240 根上下文可往左翻。

    票 01 之后这句话更强了：左侧上下文就是**图上那一段**（开局第一根起）；
    票 19 起「图上那一段」= 已揭示 + `CONTEXT_BARS` 根左侧上下文，一帧再按屏宽合并。
    所以「≥240 根」按 `frame.total`（真根数）算，按图元数算的那一份见 `frame.bars`。
    """
    open_session(ctx, hide_date=False)
    got = switch(ctx, "5m")
    bars = got["chart"]["bars"]
    frame = got["chart"]["frame"]
    cursor = cursor_date(ctx)
    assert frame["total"] >= 241
    assert sum(1 for bar in bars if _bar_date(bar) < cursor) * frame["every"] >= 240
    assert _bar_date(bars[0]) == int(live._revealed(live.current_session(ctx))[0].date)


def test_minute_bars_carry_hhmm_and_respect_the_blind_mask(ctx):
    open_session(ctx, hide_date=False)
    got = switch(ctx, "15m")
    last = got["chart"]["bars"][-1]
    assert len(last["t"]) == 16 and last["t"][4] == "-" and last["t"][10] == " ", last["t"]
    # 票 06：切进来视图游标在当日起点，末根是当日第一根 15 分钟（09:45 那根）
    assert last["t"].endswith("09:45"), "切进 15 分停在当日起点"
    for _ in range(15):                     # 推到当日末根
        bridge.dispatch(ctx, "replay.next", {})
    last = snap(ctx)["chart"]["bars"][-1]
    assert last["t"].endswith("15:00"), "当日末根是收盘那根"
    open_session_after_abandon(ctx)
    got = switch(ctx, "15m")
    assert all(bar["t"] == "" for bar in got["chart"]["bars"])


def open_session_after_abandon(ctx) -> None:
    if snap(ctx)["phase"] != "idle":
        bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    open_session(ctx)


def _bar_date(bar: dict) -> int:
    text = str(bar["t"]).replace("-", "").replace(":", "").replace(" ", "")
    return int(text[:8])


# ---------------------------------------------------------------- 截止重采样（防未来）

def test_week_bar_stops_at_the_cursor_and_never_sees_the_future(ctx):
    open_session(ctx, span_days=120, hide_date=False)
    advance_to_mid_week(ctx)
    session = live.current_session(ctx)
    cursor = session.cursor
    today = session.bar().date
    got = switch(ctx, "1w")
    last = got["chart"]["bars"][-1]
    assert _bar_date(last) == today, "周线最后一根必须是游标日，不是本周最后一天"
    assert last["c"] == pytest.approx(session.bar().close)
    assert last["h"] >= last["c"] and last["l"] <= last["c"]
    # 图上没有任何游标日之后的时点
    assert max(_bar_date(bar) for bar in got["chart"]["bars"]) <= today
    # 再按一次：周线跨到下一周最后一个交易日（票 02），末根仍然只到游标日、
    # 图上不会出现游标日之后的任何时点（截止重采样不变）
    bridge.dispatch(ctx, "replay.next", {})
    session = live.current_session(ctx)
    assert session.cursor > cursor + 1, "周线按一次跨多天（票 02：按当前级别推进）"
    last = switch(ctx, "1w")["chart"]["bars"][-1]
    assert _bar_date(last) == session.bar().date
    assert max(_bar_date(bar) for bar in switch(ctx, "1w")["chart"]["bars"]) \
        <= session.bar().date


def test_month_bar_stops_at_the_cursor(ctx):
    open_session(ctx, span_days=120, hide_date=False)
    session = live.current_session(ctx)
    # 推进到「月份最后 5 个交易日之内」，这样月线才是未完成组
    for _ in range(200):
        nxt = session.all_bars[session.cursor + 1].date
        if nxt // 100 != session.bar().date // 100:
            break
        bridge.dispatch(ctx, "replay.next", {})
    got = switch(ctx, "1M")
    last = got["chart"]["bars"][-1]
    assert _bar_date(last) == session.bar().date
    assert last["c"] == pytest.approx(session.bar().close)


def test_weekly_high_low_only_come_from_revealed_days(ctx):
    """最后一根周线的高/低 = 已揭示那几天的高/低（不许把本周未来的高低也算进去）。"""
    open_session(ctx, span_days=120, hide_date=False)
    advance_to_mid_week(ctx)
    session = live.current_session(ctx)
    week = _iso_week(session.bar().date)
    revealed_same_week = [b for b in session.bars if _iso_week(b.date) == week]
    got = switch(ctx, "1w")["chart"]["bars"][-1]
    assert got["h"] == pytest.approx(max(b.high for b in revealed_same_week))
    assert got["l"] == pytest.approx(min(b.low for b in revealed_same_week))
    assert got["o"] == pytest.approx(revealed_same_week[0].open)


# ---------------------------------------------------------------- 切周期保留

def test_switching_period_keeps_the_cursor_and_the_trades(ctx):
    open_session(ctx)
    for _ in range(5):
        bridge.dispatch(ctx, "replay.next", {})
    before = snap(ctx)
    session = live.current_session(ctx)
    index_before, total_before = before["session"]["index"], before["session"]["total"]
    date_before = session.bar().date
    trades_before = len(before["trades"])
    for period in periods.PERIODS:
        got = switch(ctx, period)
        assert got["session"]["index"] == index_before
        assert got["session"]["total"] == total_before
        assert live.current_session(ctx).bar().date == date_before
        assert len(got["trades"]) == trades_before
        assert got["phase"] == "training"


def test_unknown_period_is_a_bad_request(ctx):
    open_session(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "chart.period", {"period": "2h"})
    assert exc.value.code == "BAD_REQUEST"
    assert snap(ctx)["chart"]["period"] == "1d", "拒绝时不许改状态"


def test_period_switch_on_an_idle_kernel_is_harmless(ctx):
    got = switch(ctx, "1w")
    assert got["chart"]["period"] == "1w"
    assert got["chart"]["bars"] == []
    assert got["phase"] == "idle"


def test_both_commands_are_registered_by_this_provider():
    for cmd in ("chart.period", "chart.indicator"):
        assert cmd in bridge._HANDLERS, cmd
        assert callable(bridge._HANDLERS[cmd])


# ---------------------------------------------------------------- 拿真数据前的静态自检

def test_the_minute_budget_is_a_bar_count_not_a_day_window():
    """票 01：预算从「最近 N 天 / 480 根」换成**根数上限**（`adr/0020` 决定 3）。

    480 根那一族（`MINUTE_CONTEXT_BARS`、`_context_days`、懒加载）已经整条删掉；
    上限要能装下「跨度不限 × 5 分钟」那约 85 000 根，否则一局长票连整段都放不进。
    """
    assert not hasattr(live, "MINUTE_CONTEXT_BARS"), "480 根的基础窗口已经删掉"
    assert live.MINUTE_BARS_LIMIT >= 100_000, "上限要装得下跨度不限的那 85 000 根"
    assert blind.WARMUP >= 121

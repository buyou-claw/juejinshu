# -*- coding: utf-8 -*-
"""票 02 · 「下一根」按当前级别推进（`.scratch/tablet-ux-2026-12-03/issues/02-下一根按级别.md`）。

口径（`spec.md` 的「『下一根』按级别」决定 5–6）：

* 日 / 周 / 月：**推进到下一根聚合的结束交易日** —— 周 = 该周最后一个交易日、
  月 = 该月最后一个交易日；日线就是下一个交易日（与旧行为一致）；
* 跨过的交易日**逐日**各记一次权益（各自收盘口径），T+1 解锁与到期锁存在真实日期上
  判定，结果与「一天一天推」逐值等价；
* 分钟档不动：仍走视图游标（`adr/0012`、`test_view_cursor.py`）。

真值不来自实现：周/月的「结束交易日」在这里按 `datetime.isocalendar()` 与 `YYYYMM`
**独立分组一遍**（`docs/04` §4.2：周键 = ISO 年/周、月键 = YYYYMM），窗口终点按
`session.stop_index` 夹住。
"""
from __future__ import annotations

import datetime

import pytest

from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from sample_bars import daily

pytestmark = pytest.mark.kernel


# ---------------------------------------------------------------- 假资源库

class FakeLib:
    """`stocks()` / `daily_bars()` 两个口就够日/周/月用（不碰 7 GB 真库）。"""

    def __init__(self, code: str = "sh600000", days: int = 900) -> None:
        self.code = code
        self.daily = daily(days)
        self.path = "C:/fake/resource_lib"

    @property
    def ready(self) -> bool:
        return True

    def summary(self) -> dict:
        return {"symbols": 1, "daily_start": "2020-01-02", "daily_end": "2023-06-30",
                "minute_start": "", "minute_end": "",
                "resource_path": str(self.path), "bytes": 1}

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self.code, "name": "浦发银行", "market": "sh"}]

    def daily_bars(self, code: str) -> list:
        return list(self.daily) if code == self.code else []

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list:
        return []


@pytest.fixture()
def ctx(tmp_path):
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(), seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


# ---------------------------------------------------------------- 小工具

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
    """真按 `times` 下「下一根」（与界面按钮 / 空格 / 播放定时器同一条命令）。"""
    for _ in range(times):
        bridge.dispatch(ctx, "replay.next", {})
    return snap(ctx)


def bar_date(bar: dict) -> int:
    return int(str(bar["t"]).replace("-", "")[:8])


def group_key(date: int, period: str):
    """`docs/04` §4.2 的分组键：周 = ISO 年/周（周一起），月 = YYYYMM。"""
    if period == "1M":
        return date // 100
    day = datetime.date(date // 10000, (date // 100) % 100, date % 100)
    iso = day.isocalendar()
    return (iso[0], iso[1])


def next_group_end_index(bars: list, index: int, period: str) -> int:
    """从 `index` 起，**下一根聚合**的结束交易日在 `bars` 里的下标（独立分组一遍）。"""
    key = group_key(int(bars[index].date), period)
    i = index
    while i < len(bars) and group_key(int(bars[i].date), period) == key:
        i += 1                                  # 下一组的第一天
    if i >= len(bars):
        return len(bars) - 1                    # 没有下一组：停在最后一天
    next_key = group_key(int(bars[i].date), period)
    while i + 1 < len(bars) and group_key(int(bars[i + 1].date), period) == next_key:
        i += 1                                  # 这一组的最后一个交易日
    return i


def book(session) -> dict:
    """这一局的账本读数（「一天一天推」与「按周跳」两边逐值比这个）。"""
    return {
        "cursor": int(session.cursor),
        "cash": round(float(session.cash), 6),
        "long": (int(session.long.qty), round(float(session.long.cost), 6),
                 int(session.long.today)),
        "short": (int(session.short.qty), round(float(session.short.cost), 6),
                  int(session.short.today)),
        "equity_curve": [(int(date), round(float(value), 6))
                         for date, value in session.equity_curve],
        "expired": bool(session.expired),
        "playing": bool(session.playing),
        "trades": [(int(row["seq"]), int(row["date"]), float(row["price"]), int(row["qty"]))
                   for row in session.trades],
    }


# ---------------------------------------------------------------- 判据 1：按一次多一根

def test_one_weekly_press_adds_exactly_one_weekly_bar(ctx):
    """周线按一次：`chart.bars` +1，游标落在**下一根周线的结束交易日**。"""
    got = open_session(ctx)
    got = switch(ctx, "1w")
    session = live.current_session(ctx)
    bars = session.all_bars
    before_bars = len(got["chart"]["bars"])
    before_cursor = session.cursor
    want = min(next_group_end_index(bars, before_cursor, "1w"), session.stop_index)
    assert want > before_cursor, "这一局的窗口里还有下一根周线"

    after = press(ctx, 1)

    assert len(after["chart"]["bars"]) == before_bars + 1, "周线按一次，图上多一根"
    assert session.cursor == want, "游标落在下一根周线的结束交易日"
    last = after["chart"]["bars"][-1]
    assert bar_date(last) == int(bars[want].date), "末根 = 游标那根"
    assert group_key(int(bars[want].date), "1w") != group_key(int(bars[before_cursor].date),
                                                             "1w"), "确实进了下一周"
    assert group_key(int(bars[want + 1].date), "1w") != group_key(int(bars[want].date),
                                                                 "1w"), "该周最后一天"


def test_one_monthly_press_adds_exactly_one_monthly_bar(ctx):
    """月线按一次：`chart.bars` +1，游标落在**当月最后一个交易日**。"""
    got = open_session(ctx)
    got = switch(ctx, "1M")
    session = live.current_session(ctx)
    bars = session.all_bars
    before_bars = len(got["chart"]["bars"])
    before_cursor = session.cursor
    want = min(next_group_end_index(bars, before_cursor, "1M"), session.stop_index)
    assert want > before_cursor, "这一局的窗口里还有下一根月线"

    after = press(ctx, 1)

    assert len(after["chart"]["bars"]) == before_bars + 1, "月线按一次，图上多一根"
    assert session.cursor == want, "游标落在下一根月线的结束交易日"
    assert bar_date(after["chart"]["bars"][-1]) == int(bars[want].date), "末根 = 游标那根"
    assert group_key(int(bars[want].date), "1M") != group_key(int(bars[before_cursor].date),
                                                             "1M"), "确实进了下个月"
    assert group_key(int(bars[want + 1].date), "1M") != group_key(int(bars[want].date),
                                                                 "1M"), "该月最后一天"


def test_daily_press_is_still_exactly_one_trading_day(ctx):
    """日线不受影响：按一次还是一个交易日（`session.next_bar()` 的语义没动）。"""
    open_session(ctx)
    switch(ctx, "1d")
    session = live.current_session(ctx)
    before = session.cursor
    bars_before = len(snap(ctx)["chart"]["bars"])
    after = press(ctx, 1)
    assert session.cursor == before + 1
    assert len(after["chart"]["bars"]) == bars_before + 1
    assert bar_date(after["chart"]["bars"][-1]) == int(session.all_bars[before + 1].date)


# ---------------------------------------------------------------- 判据 2：权益逐日记

def test_five_weekly_presses_write_one_equity_point_per_crossed_day(ctx):
    """连按 5 次周线：权益点数 = 跨过的交易日数（不多不少），且按各自收盘记。"""
    open_session(ctx)
    session = live.current_session(ctx)
    session.submit_order("buy", 1000)            # 让权益跟着每天的收盘走
    switch(ctx, "1w")
    before_cursor = session.cursor
    before_points = len(session.equity_curve)
    before_bars = len(snap(ctx)["chart"]["bars"])

    for _ in range(5):
        press(ctx, 1)

    crossed = session.cursor - before_cursor
    assert crossed >= 5, "周线一下至少跨一个交易日"
    assert len(session.equity_curve) == before_points + crossed, \
        "跨过的每一天各记一次权益（不多不少）"
    assert len(snap(ctx)["chart"]["bars"]) == before_bars + 5, "连按 5 次 = 多 5 根周线"

    bars = session.all_bars
    tail = session.equity_curve[-(crossed + 1):]
    walked = bars[before_cursor:session.cursor + 1]
    assert [int(date) for date, _ in tail] == [int(bar.date) for bar in walked], \
        "权益曲线的日期 = 逐日走过的那几天"
    for (date, value), bar in zip(tail, walked):
        assert value == pytest.approx(session.cash + 1000 * float(bar.close)), \
            "权益按各自收盘算（%s）" % date


# ---------------------------------------------------------------- 判据 3：与一天一天推等价

def test_weekly_jump_equals_pressing_one_day_at_a_time(ctx):
    """周线连按 3 次 == 同起点、同样天数的日线一下一下推（账本逐值相同）。"""
    open_session(ctx)
    session = live.current_session(ctx)
    session.submit_order("buy", 700)
    switch(ctx, "1w")
    before_cursor = session.cursor
    for _ in range(3):
        press(ctx, 1)
    weekly = book(session)
    assert weekly["cursor"] - before_cursor >= 3, "周线确实跨了多天（不是一天一根）"

    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    open_session(ctx)                                    # 同 seed → 同起点
    other = live.current_session(ctx)
    other.submit_order("buy", 700)
    switch(ctx, "1d")
    while other.cursor < weekly["cursor"]:
        press(ctx, 1)

    assert book(other) == weekly, "按周跳与一天一天推：现金 / 持仓 / 权益曲线 / 到期逐值相同"


def test_weekly_jump_unlocks_t_plus_one_on_the_crossed_days(ctx):
    """跨日那一下按真实日期判定 T+1：跨过之后当日开仓数量归零、卖得出去。"""
    open_session(ctx)
    session = live.current_session(ctx)
    session.submit_order("buy", 1000)
    assert session.long.today == 1000, "当日开仓，当天可平 0 股（T+1）"
    switch(ctx, "1w")

    press(ctx, 1)

    assert session.cursor > 0
    assert session.long.today == 0, "跨过的每一天都按真实日期判定：T+1 已解锁"
    session.submit_order("sell", 1000)               # 真的卖得出去
    assert session.long.qty == 0


def test_weekly_presses_reach_the_window_end_and_latch_expiry(ctx):
    """窗口只剩一组时：按到窗口终点（不空转、不越过），到期锁存 + 自动停。"""
    open_session(ctx, span_days=8)
    switch(ctx, "1w")
    session = live.current_session(ctx)

    press(ctx, 10)

    got = snap(ctx)
    assert session.cursor == session.stop_index, "游标停在窗口终点"
    assert got["session"]["expired"] is True
    assert got["session"]["playing"] is False, "到期自动暂停"
    assert len(session.equity_curve) == session.stop_index - session.start_index + 1, \
        "窗口里每个交易日都记了权益"
    assert got["session"]["index"] == got["session"]["total"] - 1

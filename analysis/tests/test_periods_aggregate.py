# -*- coding: utf-8 -*-
"""票 08 · 8 周期统一入口 `periods.aggregate(bars, period)`。

判据（`docs/04` §4、`docs/03` §13「08 拥有 `domain/periods.py` 的 `aggregate`」）：

1. 一个口子认全部 8 个周期：分钟级走 5 分钟聚合、周/月走日线聚合、`1d` 原样；
2. **训练窗口的截止重采样**（双盲泄漏点）：周/月的最后一根只能用到「当前游标日」为止
   的日线，`date` = 组内最后一个交易日（= 游标日）、`close` = 当日日线 close；
   喂进来的日线已经由 `Session.bars` 裁到游标日，聚合器不许自己往后看；
3. 不在 8 个周期里的键 → `KernelError("BAD_REQUEST")`（调用点的编程错误）。
"""
from __future__ import annotations

import datetime

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.domain import periods

pytestmark = pytest.mark.domain


# ---------------------------------------------------------------- 造数据

def _daily(dates: list[int]) -> list[Bar]:
    """`date` → 一根日线；开高低收随日期递增，方便认出组内首/末根。"""
    out = []
    for step, date in enumerate(dates):
        base = 10.0 + step
        out.append(Bar(date, 0, base, base + 0.5, base - 0.5, base + 0.2, 1000.0 + step, base, 1))
    return out


def _weekdays(first: int, count: int) -> list[int]:
    """从 `first`（YYYYMMDD）起取 `count` 个交易日（跳过周末，够本文件用）。"""
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out: list[int] = []
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def _minute_day(date: int, count: int = 48) -> list[Bar]:
    """一天 `count` 根 5 分钟（`time` = 区间终点：935, 940, …）。"""
    out = []
    for i in range(count):
        minute = 9 * 60 + 30 + 5 * (i + 1)
        if minute > 11 * 60 + 30:
            minute = 13 * 60 + 5 + (minute - (11 * 60 + 35))
        time = (minute // 60) * 100 + minute % 60
        out.append(Bar(date, time, 10.0 + i, 10.5 + i, 9.5 + i, 10.2 + i, 100.0, 10.0, 1))
    return out


# ---------------------------------------------------------------- 统一入口

def test_aggregate_passes_through_the_two_raw_periods():
    daily = _daily(_weekdays(20240102, 3))
    assert periods.aggregate(daily, "1d") == daily
    minutes = _minute_day(20250102)
    assert periods.aggregate(minutes, "5m") == minutes


def test_aggregate_recognises_all_eight_periods():
    """8 个键都得有结果；周/月来自日线、分钟级来自 5 分钟（不是同一份输入）。"""
    minutes = _minute_day(20250102)
    for period in ("15m", "30m", "60m", "120m"):
        got = periods.aggregate(minutes, period)
        assert len(got) == len(periods.MINUTE_BUCKETS[period]), period
    daily = _daily(_weekdays(20240102, 10))
    for period in ("1d", "1w"):
        assert periods.aggregate(daily, period), period
    assert len(periods.aggregate(daily, "1M")) == 1


def test_aggregate_rejects_unknown_period():
    with pytest.raises(KernelError) as exc:
        periods.aggregate([], "2h")
    assert exc.value.code == "BAD_REQUEST"


# ---------------------------------------------------------------- 截止重采样（防未来）

def test_week_bar_stops_at_the_cursor_date_not_at_friday():
    """游标停在周三：最后一根周线的 `date` 必须是周三（不是周五/未来）。"""
    dates = _weekdays(20240102, 5)          # 周二…周一（跨一个周末）
    daily = _daily(dates)
    cursor = 2                              # 周三（当前已揭示到第 3 根）
    got = periods.aggregate(daily[: cursor + 1], "1w")
    last = got[-1]
    assert last.date == dates[cursor]
    assert last.close == pytest.approx(daily[cursor].close)
    assert last.open == pytest.approx(daily[0].open)          # 组内首根
    assert last.high == pytest.approx(max(b.high for b in daily[: cursor + 1]))
    assert last.low == pytest.approx(min(b.low for b in daily[: cursor + 1]))
    assert last.trading_days == cursor + 1
    assert all(b.date <= dates[cursor] for b in got), "不许有游标日之后的日期"


def test_month_bar_stops_at_the_cursor_date():
    """月线同理：月中切过去，最后一根只到游标日。"""
    dates = _weekdays(20240102, 20)          # 2024-01 整月
    daily = _daily(dates)
    cursor = 9
    got = periods.aggregate(daily[: cursor + 1], "1M")
    assert len(got) == 1
    assert got[0].date == dates[cursor]
    assert got[0].close == pytest.approx(daily[cursor].close)
    assert got[0].trading_days == cursor + 1


def test_finished_groups_are_not_rewritten_by_the_cut():
    """截止重采样只影响最后一组：前一组（已走完的周）与整段聚合逐字段相同。"""
    dates = _weekdays(20240102, 12)
    daily = _daily(dates)
    full = periods.aggregate(daily, "1w")
    cut = periods.aggregate(daily[: 8], "1w")
    assert cut[:-1] == full[: len(cut) - 1]


def test_aggregate_of_an_empty_series_is_empty():
    assert periods.aggregate([], "1w") == []
    assert periods.aggregate([], "15m") == []

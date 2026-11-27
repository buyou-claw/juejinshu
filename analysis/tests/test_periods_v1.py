# -*- coding: utf-8 -*-
"""票 08 · 8 个周期的图表数据与 v1 现算同源（`docs/04` §4）。

票 03 已经把 `aggregate_minutes/aggregate_daily` 的整段结果跟 v1 对过；本文件补的是
**本票新增的那一段**——`kernel/providers/live.py` 的 `chart.bars`：真库里取一段、
按周期聚合、按游标裁完之后，逐字段仍然与 v1 现算一致（`date/time/o/h/l/c/v`）。

为什么不会因为窗口左边界而错位：分钟桶按 `(date, bucket_index)` 分组、周/月按
`(ISO 年, ISO 周)`/`YYYYMM` 分组，**都不跨日/不跨组**，所以按日期区间切出来的那段
与「整段聚合后再切」逐根相同。
"""
from __future__ import annotations

import sys

import pytest

from juejinshu.domain import blind, periods
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from v1_golden import (LIB_PATH, requires_lib, requires_v1, v1_daily, v1_merge_minutes,
                       v1_month, v1_week)

pytestmark = pytest.mark.kernel

CODE = "sh600000"


def _fields(bar) -> tuple:
    return (int(bar.date), int(bar.time), round(float(bar.open), 6), round(float(bar.high), 6),
            round(float(bar.low), 6), round(float(bar.close), 6), round(float(bar.volume), 6))


def _v1_fields(bar) -> tuple:
    return _fields(bar)


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    if LIB_PATH is None:  # pragma: no cover - 无资源的机器
        pytest.skip("本机没有资源库")
    saved = dict(bridge._HANDLERS)
    lib = pytest.importorskip("juejinshu.data.resource").ResourceLibrary(LIB_PATH)
    context = api.KernelContext(root=tmp_path_factory.mktemp("t08-v1") / "run",
                                resource_lib=lib, seed=20260101)
    bridge.dispatch(context, "train.start", {"cash": 100000, "span_days": 120,
                                             "random_pick": False, "symbol": CODE,
                                             "hide_date": False, "hide_name": False,
                                             "allow_short": False})
    yield context
    bridge._HANDLERS.update(saved)


def _window(ctx, period: str) -> list[tuple]:
    bridge.dispatch(ctx, "chart.period", {"period": period})
    return [_fields(b) for b in live.current_session(ctx).bars]  # 只为拿日期区间，不用它做断言


def _snapshot_bars(ctx, period: str) -> list[dict]:
    bridge.dispatch(ctx, "chart.period", {"period": period})
    return api.snapshot(ctx)["chart"]["bars"]


@pytest.mark.parametrize("period,width", [("15m", 15), ("30m", 30), ("60m", 60), ("120m", 120)])
@requires_v1
@requires_lib
def test_minute_periods_match_v1_on_the_same_window(ctx, period, width):
    got = _snapshot_bars(ctx, period)
    assert got, period
    lo = int(str(got[0]["t"]).replace("-", "")[:8])
    hi = int(str(got[-1]["t"]).replace("-", "")[:8])
    golden = [bar for bar in v1_merge_minutes(CODE, width) if lo <= bar.date <= hi]
    assert len(got) == len(golden), f"{period}：v2 {len(got)} 根 vs v1 {len(golden)} 根"
    for mine, want in zip(got, golden):
        assert int(str(mine["t"]).replace("-", "").replace(":", "").replace(" ", "")[:8]) \
            == want.date
        assert mine["t"].endswith(f"{want.time // 100:02d}:{want.time % 100:02d}"), period
        assert (round(mine["o"], 6), round(mine["h"], 6), round(mine["l"], 6),
                round(mine["c"], 6), round(mine["v"], 6)) == (
            round(float(want.open), 6), round(float(want.high), 6),
            round(float(want.low), 6), round(float(want.close), 6),
            round(float(want.volume), 6)), f"{period} {want.date} {want.time}"


@pytest.mark.parametrize("period", ["1w", "1M"])
@requires_v1
@requires_lib
def test_week_and_month_match_v1_resampled_on_the_revealed_daily(ctx, period):
    """已走完的组逐字段与 v1 `resample()` 相同；**最后一组是未完成的**（截止重采样）。"""
    got = _snapshot_bars(ctx, period)
    session = live.current_session(ctx)
    revealed = session.bars
    source = v1_week(CODE) if period == "1w" else v1_month(CODE)
    assert len(got) >= 3, period
    body, last = got[:-1], got[-1]
    limit = int(str(body[-1]["t"]).replace("-", ""))
    golden = [bar for bar in source if bar.date <= limit]
    assert len(body) == len(golden), f"{period}：v2 {len(body)} 根 vs v1 {len(golden)} 根"
    for mine, want in zip(body, golden):
        assert mine["t"] == f"{str(want.date)[:4]}-{str(want.date)[4:6]}-{str(want.date)[6:]}"
        assert (round(mine["o"], 6), round(mine["h"], 6), round(mine["l"], 6),
                round(mine["c"], 6), round(mine["v"], 6)) == (
            round(float(want.open), 6), round(float(want.high), 6),
            round(float(want.low), 6), round(float(want.close), 6),
            round(float(want.volume), 6)), f"{period} {want.date}"

    # 未完成组：date = 游标日（组内最后一个交易日），价格只来自已揭示的那几天
    today = session.bar().date
    assert int(str(last["t"]).replace("-", "")) == today
    assert round(last["c"], 6) == round(session.bar().close, 6)
    same_group = [bar for bar in revealed
                  if (period == "1M" and bar.date // 100 == today // 100)
                  or (period == "1w" and _iso_week(bar.date) == _iso_week(today))]
    assert round(last["o"], 6) == round(same_group[0].open, 6)
    assert last["h"] == pytest.approx(max(bar.high for bar in same_group))
    assert last["l"] == pytest.approx(min(bar.low for bar in same_group))
    assert last["v"] == pytest.approx(sum(bar.volume for bar in same_group))


def _iso_week(date: int) -> tuple[int, int]:
    import datetime

    iso = datetime.date(date // 10000, (date // 100) % 100, date % 100).isocalendar()
    return (iso[0], iso[1])


@requires_v1
@requires_lib
def test_daily_period_is_the_plain_revealed_daily(ctx):
    """`1d` 不许绕路：图表上的日线就是 `Session.bars`（双盲的唯一裁剪点）。"""
    got = _snapshot_bars(ctx, "1d")
    session = live.current_session(ctx)
    assert len(got) == len(session.bars)
    golden = [bar for bar in v1_daily(CODE) if bar.date <= session.bar().date]
    assert golden[-1].date == session.bar().date
    assert round(got[-1]["c"], 6) == round(float(golden[-1].close), 6)


@requires_v1
@requires_lib
def test_every_period_stays_inside_the_training_window(ctx):
    """8 个周期的末根都是游标那天的收尾时点，且不含未来。"""
    session = live.current_session(ctx)
    today = session.bar().date
    for period in periods.PERIODS:
        bars = _snapshot_bars(ctx, period)
        assert bars, period
        stamps = [int(str(b["t"]).replace("-", "").replace(":", "").replace(" ", "")[:8])
                  for b in bars]
        assert max(stamps) <= today, period
        assert stamps[-1] == today, period
        assert stamps == sorted(stamps), period
    print(f"[periods-v1] 窗口 {session.bars[0].date}..{today}，"
          f"warmup={session.start_index} 根", file=sys.stderr)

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

import samples
from v1_golden import (LIB_PATH, requires_lib, requires_v1, v1_daily, v1_merge_minutes,
                       v1_month, v1_week)

pytestmark = pytest.mark.kernel


@pytest.fixture(scope="module")
def code():
    """池内样本（票 04，`adr/0013`）：分钟数据覆盖到最新交易日的那一只。

    不再钉 `sh600000` —— 它现在正是被池子排除的那一类（5 分钟止于 2001-12-31），
    `chart.bars` 的 5 分钟窗口（11 个交易日）取不到数据。挑不到就带缺数据清单红。
    """
    return samples.minute_day().code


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
    # v1 黄金对照：内核读的是**库里的原始字节**（`adjust=False`）。复权是读时折算、字节不动
    # （`adr/0023` 决定 3），折算后的 8 个周期由 `test_adjust_read_path.py` 管
    lib = pytest.importorskip("juejinshu.data.resource").ResourceLibrary(LIB_PATH, adjust=False)
    symbol = samples.minute_day(lib).code
    context = api.KernelContext(root=tmp_path_factory.mktemp("t08-v1") / "run",
                                resource_lib=lib, seed=20260101)
    bridge.dispatch(context, "train.start", {"cash": 100000, "span_days": 120,
                                             "random_pick": False, "symbol": symbol,
                                             "hide_date": False, "hide_name": False,
                                             "allow_short": False})
    yield context
    bridge._HANDLERS.update(saved)


def _window(ctx, period: str) -> list[tuple]:
    bridge.dispatch(ctx, "chart.period", {"period": period})
    return [_fields(b) for b in live.current_session(ctx).bars]  # 只为拿日期区间，不用它做断言


def _snapshot_bars(ctx, period: str) -> list[dict]:
    """切到该周期 → 把**视图游标推到当日末根** → 取 `chart.bars`。

    票 06 起分钟周期的末段是视图游标（`chart.view.index`），切进来停在当日起点；
    这里要和 v1 比的是**整段已揭示窗口**，所以先把当日那一根推到末根再取。
    """
    bridge.dispatch(ctx, "chart.period", {"period": period})
    for _ in range(64):
        view = api.snapshot(ctx)["chart"]["view"]
        if view["at_day_end"] or not view["bars_in_day"]:
            break
        bridge.dispatch(ctx, "replay.next", {})
    return api.snapshot(ctx)["chart"]["bars"]


def _real_bars(ctx, period: str) -> list:
    """**真 bar** 的那一串（票 19：`chart.bars` 是一帧的图元，v1 对账要比聚合后的真序列）。

    口径不变：还是「开局第一根 → 游标日」按该周期聚合出来的那一段，只是不再经过
    `Frame` 的按列合并 —— 与 v1 的逐根对账本来就不该比合并之后的东西。
    """
    _snapshot_bars(ctx, period)
    return live._chart_bars(ctx, live.current_session(ctx), period)


@pytest.mark.parametrize("period,width", [("15m", 15), ("30m", 30), ("60m", 60), ("120m", 120)])
@requires_v1
@requires_lib
def test_minute_periods_match_v1_on_the_same_window(ctx, code, period, width):
    got = _real_bars(ctx, period)
    assert got, period
    lo, hi = int(got[0].date), int(got[-1].date)
    golden = [bar for bar in v1_merge_minutes(code, width) if lo <= bar.date <= hi]
    assert len(got) == len(golden), f"{period}：v2 {len(got)} 根 vs v1 {len(golden)} 根"
    for mine, want in zip(got, golden):
        assert int(mine.date) == want.date
        assert int(mine.time) == want.time, period
        assert (round(mine.open, 6), round(mine.high, 6), round(mine.low, 6),
                round(mine.close, 6), round(mine.volume, 6)) == (
            round(float(want.open), 6), round(float(want.high), 6),
            round(float(want.low), 6), round(float(want.close), 6),
            round(float(want.volume), 6)), f"{period} {want.date} {want.time}"


@pytest.mark.parametrize("period", ["1w", "1M"])
@requires_v1
@requires_lib
def test_week_and_month_match_v1_resampled_on_the_revealed_daily(ctx, code, period):
    """已走完的组逐字段与 v1 `resample()` 相同；**最后一组是未完成的**（截止重采样）。"""
    got = _real_bars(ctx, period)
    session = live.current_session(ctx)
    revealed = live._revealed(session)
    source = v1_week(code) if period == "1w" else v1_month(code)
    assert len(got) >= 4, period
    # 票 19：图上的第一组可能被「左侧上下文」切在组中间（不是自然周/月的开头），
    # 它的 o/h/l/c 必然与 v1 的整组不同 —— 对账从第二组算起（最后一组本来就不比）。
    body, last = got[1:-1], got[-1]
    limit = int(body[-1].date)
    # 票 19：图上那一段从「已揭示 + 左侧上下文」的第一根起，golden 也要按同一段收口
    floor = int(body[0].date)
    golden = [bar for bar in source if floor <= bar.date <= limit]
    assert len(body) == len(golden), f"{period}：v2 {len(body)} 根 vs v1 {len(golden)} 根"
    for mine, want in zip(body, golden):
        assert int(mine.date) == want.date
        assert (round(mine.open, 6), round(mine.high, 6), round(mine.low, 6),
                round(mine.close, 6), round(mine.volume, 6)) == (
            round(float(want.open), 6), round(float(want.high), 6),
            round(float(want.low), 6), round(float(want.close), 6),
            round(float(want.volume), 6)), f"{period} {want.date}"

    # 未完成组：date = 游标日（组内最后一个交易日），价格只来自已揭示的那几天
    today = session.bar().date
    assert int(last.date) == today
    assert round(last.close, 6) == round(session.bar().close, 6)
    same_group = [bar for bar in revealed
                  if (period == "1M" and bar.date // 100 == today // 100)
                  or (period == "1w" and _iso_week(bar.date) == _iso_week(today))]
    assert round(last.open, 6) == round(same_group[0].open, 6)
    assert last.high == pytest.approx(max(bar.high for bar in same_group))
    assert last.low == pytest.approx(min(bar.low for bar in same_group))
    assert last.volume == pytest.approx(sum(bar.volume for bar in same_group))


def _iso_week(date: int) -> tuple[int, int]:
    import datetime

    iso = datetime.date(date // 10000, (date // 100) % 100, date % 100).isocalendar()
    return (iso[0], iso[1])


@requires_v1
@requires_lib
def test_daily_period_is_the_plain_revealed_daily(ctx, code):
    """`1d` 不许绕路：图表上的日线就是已揭示的日线（双盲的唯一裁剪点）。

    票 19：日线图那一段 = 已揭示 + `live.CONTEXT_BARS` 根左侧上下文（`live._revealed`），
    不再是「上市至今」—— 与 v1 的对账按同一段比。
    """
    got = _real_bars(ctx, "1d")
    session = live.current_session(ctx)
    assert len(got) == len(live._revealed(session))
    golden = [bar for bar in v1_daily(code) if bar.date <= session.bar().date]
    assert golden[-1].date == session.bar().date
    assert round(got[-1].close, 6) == round(float(golden[-1].close), 6)


@requires_v1
@requires_lib
def test_every_period_stays_inside_the_training_window(ctx, code):
    """8 个周期的末根都是游标那天的收尾时点，且不含未来。

    这条曾经红在 5m（`assert bars, period` → `[]`）：根因是**数据**不是算法 ——
    游标那天落在 `sh600000` 分钟数据的有效范围（止于 2001-12-31）之外，5 分钟窗口
    只有 11 个交易日、够不着那段。所以样本换成池内一只分钟完整的票（票 04），
    并且先问库「游标这天有没有分钟」；没有就带缺数据清单红（`samples.require_minute_day`），
    不静默跳过。
    """
    session = live.current_session(ctx)
    today = session.bar().date
    samples.require_minute_day(ctx.resource, code, today)
    for period in periods.PERIODS:
        bars = _snapshot_bars(ctx, period)
        assert bars, period
        stamps = [int(str(b["t"]).replace("-", "").replace(":", "").replace(" ", "")[:8])
                  for b in bars]
        assert max(stamps) <= today, period
        assert stamps[-1] == today, period
        assert stamps == sorted(stamps), period
    print(f"[periods-v1] {code} 窗口 {session.bars[0].date}..{today}，"
          f"warmup={session.start_index} 根", file=sys.stderr)

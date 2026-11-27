"""`data/pack.py` 的目录实现 + `domain/periods.py` 的两级聚合（票 03 落地票 08 要用的口）。

判据来自 `docs/04` §4（v1 `datasource.py:379-511` 的代码事实）：
时钟分桶、桶结束时刻表、`time`=组内末根、缺桶不补、ISO 周、`YYYYMM`、
`date`=组内最后一个交易日、`trading_days` 逐根累加。

**样本一律从训练池里挑**（票 04，`adr/0013`）：库在 2026-11-25 重建过，`sh600000`
的 5 分钟只到 2001-12-31，钉死「这只票 + 20250102」必然红。需要「一个完整交易日」的
用例问 `samples.minute_day(lib)`：它从池子里现挑一只「这一天真有 48 根」的票，
挑不到就带缺数据清单红（不静默跳过）。
"""
from __future__ import annotations

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data import pack, resource
from juejinshu.domain import periods

import samples
from v1_golden import (LIB_PATH, requires_lib, requires_v1, v1_merge_minutes,
                       v1_month, v1_week)

pytestmark = pytest.mark.domain


@pytest.fixture()
def lib():
    if LIB_PATH is None:  # pragma: no cover - 无资源的机器
        pytest.skip("本机没有资源库")
    return resource.ResourceLibrary(LIB_PATH)


@pytest.fixture()
def datapack(lib):
    return periods.directory_pack(lib)


# ---------------------------------------------------------------- 分钟聚合（docs/04 §4.1）

@requires_lib
def test_aggregate_minutes_15m_is_16_clock_buckets(lib):
    """一天 48 根 5 分钟 → 16 根 15 分钟，`time` 落在桶结束时刻表上。

    「240 分钟 = 16 个 15 分钟桶」是**口径**，不随数据变；所以样本要挑「真有完整交易日」
    的票与日（`samples.minute_day`），不是把期望桶数改成数据实际给了几个桶。
    """
    sample = samples.minute_day(lib)                # 池内「某天满 48 根」的票 + 日
    one_day = lib.minute_bars(sample.code, day=sample.day)
    assert len(one_day) == sample.bars == 48        # 口径：A 股 240 分钟 / 5 = 48 根
    got = periods.aggregate_minutes(one_day, "15m")
    assert len(got) == 16
    assert tuple(b.time for b in got) == periods.MINUTE_BUCKETS["15m"]
    assert sum(b.volume for b in got) == pytest.approx(sum(b.volume for b in one_day))
    # 第一个桶 = 头三根 5 分钟（09:35/09:40/09:45）：开=首根、高=最大、低=最小、
    # 收=末根、量=和 —— 期望值按桶的定义现算，不抄某个固定价
    head = one_day[:3]
    first = got[0]
    assert (first.date, first.time) == (sample.day, 945)
    assert first.open == pytest.approx(head[0].open)
    assert first.high == pytest.approx(max(bar.high for bar in head))
    assert first.low == pytest.approx(min(bar.low for bar in head))
    assert first.close == pytest.approx(head[-1].close)
    assert first.volume == pytest.approx(sum(bar.volume for bar in head))
    assert got[-1].close == pytest.approx(one_day[-1].close)


@requires_v1
def test_aggregate_minutes_matches_v1_whole_series(lib):
    """整段（99,390 根 15 分钟）与 v1 `merge_minutes()` 逐根对齐。"""
    got = periods.aggregate_minutes(lib.minute_bars("sh600000"), "15m")
    golden = v1_merge_minutes("sh600000", 15)
    assert len(got) == len(golden)
    assert [(b.date, b.time, b.open, b.high, b.low, b.close, b.volume) for b in got] == \
        [(b.date, b.time, b.open, b.high, b.low, b.close, b.volume) for b in golden]


@pytest.mark.parametrize("minute_period", ["15m", "30m", "60m", "120m"])
def test_aggregate_minutes_per_bucket_counts_one_day(lib, minute_period):
    """一天满 48 根时，各周期的根数 = 桶表长度（16 / 8 / 4 / 2）。"""
    sample = samples.minute_day(lib)
    one_day = lib.minute_bars(sample.code, day=sample.day)
    assert len(one_day) == sample.bars == 48
    assert len(periods.aggregate_minutes(one_day, minute_period)) == \
        len(periods.MINUTE_BUCKETS[minute_period])


def test_aggregate_minutes_does_not_fill_missing_buckets():
    """半天市：缺的桶不补，末根 `time` 就是组内末根（不是桶边界）。"""
    bars = [pack.Bar(20250102, 935, 10.0, 10.1, 9.9, 10.05, 100.0),
            pack.Bar(20250102, 940, 10.05, 10.2, 10.0, 10.15, 100.0),
            pack.Bar(20250102, 1005, 10.15, 10.3, 10.1, 10.25, 50.0)]
    got = periods.aggregate_minutes(bars, "15m")
    assert [(b.time, b.close) for b in got] == [(940, 10.15), (1005, 10.25)]
    assert [b.volume for b in got] == [200.0, 50.0]


def test_aggregate_minutes_buckets_do_not_cross_days():
    bars = [pack.Bar(20250102, 1500, 10.0, 10.0, 10.0, 10.0, 1.0),
            pack.Bar(20250103, 935, 11.0, 11.0, 11.0, 11.0, 1.0)]
    got = periods.aggregate_minutes(bars, "15m")
    assert [b.date for b in got] == [20250102, 20250103]


def test_aggregate_minutes_passes_5m_through():
    bars = [pack.Bar(20250102, 935, 10.0, 10.1, 9.9, 10.05, 100.0)]
    assert periods.aggregate_minutes(bars, "5m") == bars


def test_aggregate_minutes_rejects_daily_period():
    with pytest.raises(KernelError) as exc:
        periods.aggregate_minutes([], "1d")
    assert exc.value.code == "BAD_REQUEST"


# ---------------------------------------------------------------- 周/月聚合（docs/04 §4.2）

@requires_lib
def test_aggregate_daily_week_first_bar_matches_v1_caliber(lib):
    """`docs/04` §4.2 的实测：20000107 周线 o=24.75 h=27.50 l=24.75 c=26.90 v=367713。"""
    weeks = periods.aggregate_daily(lib.daily_bars("sh600000"), "1w")
    first = weeks[0]
    assert first.date == 20000107              # date = 组内最后一个交易日（不是周末）
    assert first.open == pytest.approx(24.75)
    assert first.high == pytest.approx(27.50)
    assert first.low == pytest.approx(24.75)
    assert first.close == pytest.approx(26.90)
    assert first.volume == pytest.approx(367713.0)
    assert first.trading_days == 4


@requires_lib
def test_aggregate_daily_month_first_bar_matches_literal(lib):
    months = periods.aggregate_daily(lib.daily_bars("sh600000"), "1M")
    first = months[0]
    assert first.date == 20000128              # 2000-01 的最后一个交易日
    assert first.open == pytest.approx(24.75)
    assert first.high == pytest.approx(27.79, abs=0.005)
    assert first.low == pytest.approx(23.75)
    assert first.close == pytest.approx(25.01, abs=0.005)
    assert first.volume == pytest.approx(1943462.0)
    assert first.trading_days == 19


@requires_v1
def test_aggregate_daily_week_and_month_match_v1_whole_series(lib):
    daily = lib.daily_bars("sh600000")
    for unit, expected in (("1w", v1_week("sh600000")), ("1M", v1_month("sh600000"))):
        got = periods.aggregate_daily(daily, unit)
        assert len(got) == len(expected)
        assert [(b.date, b.open, b.high, b.low, b.close, b.volume, b.trading_days)
                for b in got] == \
            [(b.date, b.open, b.high, b.low, b.close, b.volume, b.trading_days)
             for b in expected]


def test_aggregate_daily_trading_days_accumulate():
    """`trading_days` 逐根累加（停牌股少几天要如实少几天）。"""
    daily = [pack.Bar(20250106, 0, 10.0, 10.0, 10.0, 10.0, 1.0),
             pack.Bar(20250107, 0, 11.0, 11.0, 11.0, 11.0, 1.0),
             pack.Bar(20250108, 0, 12.0, 12.0, 12.0, 12.0, 1.0)]
    weeks = periods.aggregate_daily(daily, "1w")     # 周一~周三 = 同一 ISO 周
    assert len(weeks) == 1
    assert weeks[0].trading_days == 3
    assert weeks[0].date == 20250108 and weeks[0].open == 10.0 and weeks[0].close == 12.0


def test_aggregate_daily_week_splits_on_iso_week_not_on_month():
    """周五与下周一属于两个 ISO 周（别按自然月/自然年切）。"""
    daily = [pack.Bar(20250103, 0, 10.0, 10.0, 10.0, 10.0, 1.0),
             pack.Bar(20250106, 0, 11.0, 11.0, 11.0, 11.0, 1.0)]
    weeks = periods.aggregate_daily(daily, "1w")
    assert [b.date for b in weeks] == [20250103, 20250106]
    assert [b.trading_days for b in weeks] == [1, 1]


def test_aggregate_daily_iso_week_across_year_boundary():
    """跨年那一周按 ISO 周（周一开头）分，不按自然年切。"""
    daily = [pack.Bar(20241231, 0, 10.0, 10.0, 10.0, 10.0, 1.0),
             pack.Bar(20250102, 0, 11.0, 11.0, 11.0, 11.0, 1.0),
             pack.Bar(20250103, 0, 12.0, 12.0, 12.0, 12.0, 1.0)]
    weeks = periods.aggregate_daily(daily, "1w")
    assert len(weeks) == 1
    assert weeks[0].date == 20250103 and weeks[0].trading_days == 3


def test_aggregate_daily_rejects_minute_period():
    with pytest.raises(KernelError) as exc:
        periods.aggregate_daily([], "15m")
    assert exc.value.code == "BAD_REQUEST"


# ---------------------------------------------------------------- DirectoryPack

@requires_lib
def test_directory_pack_is_a_datapack(datapack):
    assert isinstance(datapack, pack.DataPack)


@requires_lib
def test_directory_pack_1d_equals_library_daily(lib, datapack):
    """`1d` 不许绕路：拿池内一只票，包给的日线必须与资源库逐根相同（含 `pre_close`）。"""
    code = samples.code_with_pre_close(lib)      # 有扩展列的票：pre_close 才看得出丢没丢
    got = datapack.bars(code, "1d")
    want = lib.daily_bars(code)
    assert got == want
    first, last = lib.daily_ranges()[code]       # 起止问索引表，不写死
    assert (got[0].date, got[-1].date) == (first, last)
    assert any(bar.pre_close for bar in got)     # 日线的 pre_close 必须一路带出来


@requires_lib
def test_directory_pack_5m_range_only_reads_that_range(datapack, lib):
    sample = samples.minute_day(lib)
    got = datapack.bars(sample.code, "5m", samples.dashed(sample.day),
                        samples.dashed(sample.day))
    assert len(got) == sample.bars
    assert {bar.date for bar in got} == {sample.day}
    assert got[0].time == 935 and got[-1].time == 1500


@requires_lib
def test_directory_pack_minute_periods_are_windowed(datapack, lib):
    sample = samples.minute_day(lib)
    for period in ("15m", "30m", "60m", "120m"):
        got = datapack.bars(sample.code, period, samples.dashed(sample.day),
                            samples.dashed(sample.day))
        assert len(got) == len(periods.MINUTE_BUCKETS[period]), period
        assert got[0].date == sample.day


@requires_lib
def test_directory_pack_1w_and_1M_are_resampled_and_windowed(datapack):
    week = datapack.bars("sh600000", "1w", "2000-01-01", "2000-01-31")
    assert [b.date for b in week][:2] == [20000107, 20000114]
    assert week[0].high == pytest.approx(27.50)
    month = datapack.bars("sh600000", "1M", "2000-01-01", "2000-02-29")
    assert [b.date for b in month] == [20000128, 20000229]


@requires_lib
def test_directory_pack_bars_are_ascending_and_valid(datapack):
    for period in periods.PERIODS:
        got = datapack.bars("sh600000", period, None, "2001-12-31")
        assert got, period
        dates = [(b.date, b.time) for b in got]
        assert dates == sorted(dates), period
        for bar in got:
            assert bar.high >= max(bar.open, bar.close, bar.low), (period, bar)
            assert bar.low <= min(bar.open, bar.close), (period, bar)


def test_directory_pack_unknown_symbol_is_empty(datapack):
    assert datapack.bars("sz000000", "1d") == []
    assert datapack.bars("sz000000", "5m") == []


@requires_lib
def test_directory_pack_rejects_unknown_period(datapack):
    with pytest.raises(KernelError) as exc:
        datapack.bars("sh600000", "7m")
    assert exc.value.code == "BAD_REQUEST"


# ---------------------------------------------------------------- 唯一入口（换实现不改调用点）

def test_wire_gives_any_raw_pack_the_eight_periods():
    """平板包将来只要实现 `bars(原始 5m/1d)`，`periods.wire()` 就给它 8 个周期。

    这条钉的是票面判据「数据访问接口只有一处入口，后续平板实现无需改调用方」：
    调用方只认 `DataPack.bars(symbol, period, start, end)`。
    """
    class RawPack:
        """只会读原始 5 分钟 / 日线的「平板包」替身。"""

        def bars(self, symbol, period, start=None, end=None):
            if period == "5m":
                return [pack.Bar(20250102, 935, 10.0, 10.1, 9.9, 10.0, 100.0),
                        pack.Bar(20250102, 940, 10.0, 10.2, 9.9, 10.1, 50.0)]
            if period == "1d":
                return [pack.Bar(20250102, 0, 10.0, 10.2, 9.9, 10.1, 150.0),
                        pack.Bar(20250103, 0, 10.1, 10.3, 10.0, 10.2, 150.0)]
            raise AssertionError(f"原始包不该被直接要 {period}")

    wired = periods.wire(RawPack())
    assert isinstance(wired, pack.DataPack)
    assert len(wired.bars("sh000000", "15m")) == 1                 # 09:35/09:40 同一个桶
    assert len(wired.bars("sh000000", "1w")) == 1                  # 两天同一 ISO 周
    assert len(wired.bars("sh000000", "5m")) == 2                  # 原始级别原样
    with pytest.raises(KernelError):
        wired.bars("sh000000", "7m")

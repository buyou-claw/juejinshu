"""`data/calendar.py`：交易日历（`calendar.json` 升序 int 列表）的索引/区间/前一交易日。

票面判据：「交易日历（`calendar.json` 升序 int 列表）+ `index_of(date)`、`range(first,last)`；
`prev_trading_day`」。日期一律是 8 位 int（`YYYYMMDD`），与 `Bar.date` 同口径。
"""
from __future__ import annotations

import pytest

from juejinshu.data import calendar as cal_mod

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.domain


def _write(path, days):
    path.mkdir(parents=True, exist_ok=True)
    (path / "calendar.json").write_text("[" + ",".join(str(d) for d in days) + "]",
                                       encoding="utf-8")
    return path


@pytest.fixture()
def small(tmp_path):
    # 一周：周五 20250103、周一 20250106、周二 20250107
    lib = _write(tmp_path / "lib", [20250103, 20250106, 20250107])
    return cal_mod.TradingCalendar.from_lib(lib)


def test_load_missing_file_returns_none(tmp_path):
    assert cal_mod.load(tmp_path / "nope.json") is None
    assert cal_mod.TradingCalendar.from_lib(tmp_path / "nope") is None


def test_load_sorts_and_len(small):
    assert len(small) == 3
    assert list(small) == [20250103, 20250106, 20250107]
    assert small.first == 20250103
    assert small.last == 20250107


def test_index_of(small):
    assert small.index_of(20250103) == 0
    assert small.index_of("2025-01-07") == 2
    assert small.index_of(20250104) is None      # 周六不是交易日
    assert small.index_of(20990101) is None


def test_range_is_inclusive_and_never_invents_days(small):
    assert small.range(20250103, 20250107) == [20250103, 20250106, 20250107]
    assert small.range("2025-01-06", "2025-01-06") == [20250106]
    assert small.range(20250104, 20250105) == []      # 区间里没有交易日
    assert small.range(20250106, 20250103) == []      # 反了就空
    assert small.range(None, 20250106) == [20250103, 20250106]
    assert small.range(20250106, None) == [20250106, 20250107]


def test_prev_trading_day(small):
    assert small.prev_trading_day(20250107) == 20250106
    assert small.prev_trading_day("2025-01-04") == 20250103   # 非交易日也往前找
    assert small.prev_trading_day(20250103) is None           # 第一天没有前一天


def test_trading_days_counts_inclusive(small):
    assert small.trading_days(20250103, 20250107) == 3
    assert small.trading_days(20250104, 20250105) == 0


def test_calendar_reports_real_measurements():
    """实测值：6348 个交易日，20000104..20260227（`v1-caliber-2.md` §6）。"""
    if not requires_lib:  # pragma: no cover - 只在本机实测
        pytest.skip("本机没有资源库")
    cepted = cal_mod.TradingCalendar.from_lib(LIB_PATH)
    assert cepted is not None
    assert len(cepted) == 6348
    assert cepted.first == 20000104
    assert cepted.last == 20260227
    assert cepted.index_of(20250102) is not None
    assert cepted.prev_trading_day(20250102) == 20241231

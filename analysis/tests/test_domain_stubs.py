"""domain 九个模块：存在、签名固定、未实现处显式抛 `NOT_IMPLEMENTED`。

这些签名是给票 04/06/08/09/10/11 的接口；本票只钉形状，不实现口径。
"""
from __future__ import annotations

import inspect

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import (
    archive,
    csvio,
    indicators,
    periods,
    session,
    settlement,
    statistics,
)

pytestmark = pytest.mark.domain


def _raises_not_implemented(fn, *args, **kwargs):
    with pytest.raises(KernelError) as exc:
        fn(*args, **kwargs)
    assert exc.value.code == "NOT_IMPLEMENTED"


def test_session_has_four_fixed_methods():
    for name in ("open", "next_bar", "submit_order", "snapshot"):
        assert callable(getattr(session.Session, name)), name
    # 票 04 定稿签名：`open(settings, pack, seed=None, symbol=None)`（取数口是 DataPack）
    sig = inspect.signature(session.Session.open)
    assert list(sig.parameters) == ["self", "settings", "pack", "seed", "symbol"]


def test_session_opens_idle_and_keeps_unowned_methods_explicit():
    """票 04 已接 `open/next_bar/snapshot`，票 06 已接 `submit_order`；其余仍走显式错误。"""
    s = session.Session()
    snap = s.snapshot()
    assert snap["symbol"] is None and snap["symbol_label"] == "股票 A"
    assert snap["index"] == 0 and snap["expired"] is False
    # 未开局就下单 = 阶段错误（不是"悄悄地开一局"）
    with pytest.raises(KernelError) as exc:
        s.submit_order("buy", 100, 10.0)
    assert exc.value.code == "BAD_PHASE"
    with pytest.raises(KernelError) as exc:
        s.next_bar()
    assert exc.value.code == "BAD_PHASE"


def test_periods_are_the_eight_contract_keys():
    assert periods.PERIODS == ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")
    assert periods.PERIOD_LABELS["1d"] == "日线"
    assert periods.PERIOD_LABELS["1M"] == "月线"
    assert periods.is_minute("120m") is True
    assert periods.is_minute("1d") is False


def test_periods_aggregate_is_implemented_by_ticket_08():
    """票 08 接上了统一入口：8 个周期都算得出（不再是桩）。

    逐周期的口径断言在 `test_periods_aggregate.py` / `test_periods_chart.py`，
    这里只钉「桩已经拆掉」这件事。
    """
    assert periods.aggregate([], "1d") == []
    assert periods.aggregate([], "1w") == []
    with pytest.raises(KernelError) as exc:
        periods.aggregate([], "2h")
    assert exc.value.code == "BAD_REQUEST"


def test_indicators_registry_is_filled_by_ticket_08():
    """票 08 把 29 个指标接上了：注册表非空、默认主/副图未变（逐条口径在 `test_indicators_*`）。"""
    assert indicators.DEFAULT_MAIN == "MA"
    assert indicators.DEFAULT_SUB == "MACD"
    assert isinstance(indicators.REG, dict)
    assert indicators.names() == list(indicators.ALL_KEYS) != []
    # docs/04 §5：主图 6 + 副图 23 = 29
    assert len(indicators.MAIN_KEYS) == 6
    assert len(indicators.SUB_KEYS) == 23
    assert len(indicators.ALL_KEYS) == 29
    assert indicators.DEFAULT_PARAMS["MACD"] == (12, 26, 9)
    # 不再是桩：空输入算得出来（不是抛 NOT_IMPLEMENTED）
    assert indicators.compute("MA", [])["series"]["MA"] == []


def test_archive_columns_are_the_eleven_v1_columns():
    names = [name for name, _width in archive.ARCHIVE_COLUMNS]
    assert len(names) == 11
    assert names[0] == "存档编号" and names[-1] == "当前状态"
    assert "本次总收益" in names
    # 票 11 把桩拆掉了：空目录读出来是空列表（不再抛 NOT_IMPLEMENTED）
    assert archive.list_records("不存在的目录") == []
    assert archive.parse_ident("B3") == 3


def test_csvio_columns_follow_v1_trade_columns(tmp_path):
    # docs/04 §9：v1 的 14 列 + 末尾「交易理由」= 15 列
    assert len(csvio.TRADE_COLUMNS) == 13
    assert csvio.TRADE_COLUMNS[0] == "交易日期"
    assert csvio.TRADE_COLUMNS[1] == "操 作"
    assert csvio.TRADE_COLUMNS[-1] == "交易序号"
    assert len(csvio.CSV_COLUMNS) == 15
    assert csvio.CSV_COLUMNS[0] == "序号"
    assert csvio.CSV_COLUMNS[-1] == "交易理由"
    assert csvio.ENCODING == "utf-8-sig"
    assert csvio.LINE_TERMINATOR == "\r\n"
    # 票 10 把桩拆掉了：0 笔成交也写得出一份「只有表头」的文件（逐格格式见 test_csv_format.py）
    written = csvio.export(tmp_path / "empty.csv", [])
    assert (tmp_path / "empty.csv").is_file() and written.endswith("empty.csv")


def test_settlement_shape_keys():
    # 摘要 6 项 + 收益率 + 空仓天数 = 7；full 恒 14 键，flat_days 只在 summary（docs/03 §8 定稿）
    assert len(settlement.SUMMARY_KEYS) == 7
    assert "duration_days" in settlement.SUMMARY_KEYS
    assert "flat_days" in settlement.SUMMARY_KEYS
    assert len(settlement.FULL_KEYS) == 14
    assert "avg_pnl" in settlement.FULL_KEYS
    assert "flat_days" not in settlement.FULL_KEYS
    payload = settlement.empty_payload()
    assert set(payload) == {"summary", "full", "markers", "csv_path"}
    assert set(payload["summary"]) == set(settlement.SUMMARY_KEYS)
    assert set(payload["full"]) == set(settlement.FULL_KEYS)
    assert payload["summary"]["duration_days"] == 0
    assert payload["markers"] == [] and payload["csv_path"] is None


def test_period_keys_and_v1_mapping():
    assert periods.V1_TO_V2["M120"] == "120m"
    assert periods.V1_TO_V2["Month"] == "1M"
    assert len(periods.V1_PERIODS) == 8
    assert periods.MINUTE_BUCKETS["120m"] == (1130, 1500)


def test_statistics_is_implemented_by_ticket_09():
    """票 09 把 statistics 接上了：14 项/6 项的口径在 `test_stats_full.py`、
    与 v1 的对照在 `test_stats_v1.py`；这里只钉「桩已经拆掉」。

    （写法照票 08 的先例：桩被接上之后，这条断言从「显式抛错」改成「真的算得出来」。）
    """
    got = statistics.summary(statistics.Books())
    assert set(got) == set(settlement.SUMMARY_KEYS)
    assert statistics.full(statistics.Books())["duration_days"] == 1

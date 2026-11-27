# -*- coding: utf-8 -*-
"""票 10 · 交易记录 CSV 的**逐格格式**（`docs/04` §9，纯 `domain.csvio`，不碰内核）。

判据（票面第 4 条）：
* 15 列 = `序号` + v1 的 13 列 + `交易理由`，列名逐字（含「操 作」中间那个空格）；
* `utf-8-sig` + 逗号 + CRLF；价 `.2f`、成本价/参考成本 `.3f`、盈亏 `.2f`、
  盈亏比率 ×100 `.2f%`、金额/手续费 `.2f`、数量整数；
* **开仓行**「盈亏情况 / 盈亏比率」= 空串（v1 `Trade.row()` 只对平仓印这两个数）；
* 双盲三列打码（代码→`隐藏`、名称→`GP########`、日期→`日期已隐藏`），结算后写真实值；
* 0 笔成交 = 只有表头（不是空文件、不是报错）。

期望值一律从 `docs/04` §9 的格式串推（v1 `engine.py:229-239` 的代码事实），
不从实现反推：`10.0 → "10.00"`、`10.0345 → "10.035"`（四舍五入到 3 位）等。
"""
from __future__ import annotations

import csv
import io
import sys

import pytest

from juejinshu.domain import csvio

pytestmark = pytest.mark.domain

#: 一笔平仓成交（字段名照会话内部的成交行；跨票 06 的记录）
CLOSE_TRADE = {
    "seq": 2, "index": 130, "date": 20240205, "time": "2024-02-05",
    "action": "卖平仓", "side": "sell", "code": "sh600000",
    "price": 10.1, "qty": 9900, "amount": 99990.0,
    "fees": {"rate": 0.003, "commission": 299.97, "stamp": 0.0,
             "transfer": 0.0, "total": 299.97},
    "fee_total": 299.97, "cash_after": 199692.03,
    "pnl": -594.0, "pnl_pct": -0.005982053838484547,
    "cost_basis": 10.03, "ref_cost": 10.03,
    "reason": "跌破均线离场",
}
#: 一笔开仓成交（盈亏两列必须留空）
OPEN_TRADE = {
    "seq": 1, "index": 129, "date": 20240202, "time": "2024-02-02",
    "action": "买开仓", "side": "buy", "code": "sh600000",
    "price": 10.0, "qty": 9900, "amount": 99000.0,
    "fees": {"rate": 0.003, "commission": 297.0, "stamp": 0.0,
             "transfer": 0.0, "total": 297.0},
    "fee_total": 297.0, "cash_after": 703.0,
    "pnl": None, "pnl_pct": None,
    "cost_basis": 10.03, "ref_cost": 10.03,
    "reason": "回踩 20 日线支撑",
}


def write(tmp_path, trades, **kwargs):
    path = tmp_path / "trades.csv"
    written = csvio.export(str(path), trades, **kwargs)
    assert written == str(path), "返回值就是落盘路径（界面要拿它显示）"
    return path


def read_rows(path):
    """按 UTF-8-SIG 读回（CSV 自带 BOM，界面/Excel 都靠它认编码）。"""
    text = path.read_text(encoding="utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline="")))


def test_header_is_fifteen_columns_in_documented_order(tmp_path):
    rows = read_rows(write(tmp_path, []))
    header = rows[0]
    assert len(header) == 15, header
    assert header == ["序号", "交易日期", "操 作", "股票代码", "股票名称", "成交价", "成本价",
                      "盈亏情况", "盈亏比率", "成交数量", "成交金额", "手续费", "参考成本",
                      "交易序号", "交易理由"]
    assert header[2] == "操 作" and header[2] != "操作", "列名中间那个全角空格是 v1 原文"


def test_empty_session_writes_header_only(tmp_path):
    rows = read_rows(write(tmp_path, []))
    assert len(rows) == 1, "0 笔成交只写表头（票面判据：空成交导出只有表头）"


def test_file_is_utf8_sig_with_crlf(tmp_path):
    path = write(tmp_path, [OPEN_TRADE])
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "utf-8-sig 的 BOM 必须在（Excel 靠它认中文）"
    assert raw.endswith(b"\r\n"), "行尾是 CRLF"
    # 三行（表头 + 1 行）→ 两个 CRLF；不该出现裸 LF
    assert raw.count(b"\r\n") == 2
    assert raw.count(b"\n") == raw.count(b"\r\n")


def test_close_row_cells_follow_v1_formats(tmp_path):
    rows = read_rows(write(tmp_path, [CLOSE_TRADE], name="浦发银行"))
    row = rows[1]
    assert row == [
        "2",                       # 序号 = 成交序号
        "20240205",                # 日期 YYYYMMDD
        "卖平仓",                   # 四字动作名（docs/04 §11）
        "sh600000",                # 真代码（未双盲）
        "浦发银行",                 # 真名
        "10.10",                   # 成交价 .2f
        "10.030",                  # 成本价 .3f
        "-594.00",                 # 盈亏情况 .2f
        "-0.60%",                  # 盈亏比率 = pnl_pct×100，.2f%
        "9900",                    # 成交数量（整数）
        "99990.00",                # 成交金额 .2f
        "299.97",                  # 手续费 .2f
        "10.030",                  # 参考成本 .3f
        "2",                       # 交易序号
        "跌破均线离场",             # 交易理由（adr/0005 单源）
    ]


def test_open_row_leaves_pnl_columns_blank(tmp_path):
    row = read_rows(write(tmp_path, [OPEN_TRADE], name="浦发银行"))[1]
    assert row[7] == "", "开仓行的「盈亏情况」是空串（不是 0）"
    assert row[8] == "", "开仓行的「盈亏比率」是空串（不是 0.00%）"
    assert row[9] == "9900" and row[10] == "99000.00"


def test_reason_is_carried_verbatim_and_quoted_when_it_has_commas(tmp_path):
    trade = dict(CLOSE_TRADE, reason="先减半，再看 20 日线")
    rows = read_rows(write(tmp_path, [trade], name="浦发银行"))
    assert rows[1][-1] == "先减半，再看 20 日线", "逗号由最小引用处理，不得被拆成两格"


def test_empty_reason_is_empty_cell(tmp_path):
    trade = dict(CLOSE_TRADE, reason="")
    assert read_rows(write(tmp_path, [trade], name="浦发银行"))[1][-1] == ""


def test_blind_mask_hides_code_name_and_date(tmp_path):
    mask = {"code": csvio.MASK_CODE, "name": "GP01734562", "date": csvio.MASK_DATE}
    rows = read_rows(write(tmp_path, [CLOSE_TRADE], name="浦发银行", mask=mask))
    row = rows[1]
    assert row[1] == "日期已隐藏"
    assert row[3] == "隐藏"
    assert row[4] == "GP01734562"
    # 打码只碰这三列：价格/数量/理由照旧
    assert row[5] == "10.10" and row[9] == "9900" and row[-1] == "跌破均线离场"


def test_default_path_sits_in_exports_with_a_timestamp(tmp_path):
    path = csvio.default_path(tmp_path)
    assert path.parent == tmp_path / "exports"
    assert path.name.startswith("交易记录-") and path.suffix == ".csv"
    stamp = path.stem[len("交易记录-"):]
    # 时间戳 = YYYYMMDD-HHMMSS（排序即时间序）
    assert len(stamp) == 15 and stamp[8] == "-", stamp
    assert stamp.replace("-", "").isdigit(), stamp


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(__import__("pytest").main([__file__, "-q", "-s"]))

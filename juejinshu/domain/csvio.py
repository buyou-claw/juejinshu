"""CSV 导出（票 10 实现）：列名/顺序/编码/单元格格式逐字照 `docs/04` §9。

v1 引擎 `export_csv` = `["序号"] + TRADE_COLUMNS` 14 列；v2 定稿在其后**追加一列
`交易理由`** = 15 列（`adr/0005` 单源）。编码 `utf-8-sig`、逗号分隔、CRLF 行尾。
"""
from __future__ import annotations

from typing import Any, Sequence

from . import not_implemented

ENCODING = "utf-8-sig"
DELIMITER = ","
LINE_TERMINATOR = "\r\n"

# 13 列逐字照抄 v1（注意「操 作」中间有一个空格）；不重排、不改名
TRADE_COLUMNS: tuple[str, ...] = (
    "交易日期", "操 作", "股票代码", "股票名称", "成交价", "成本价",
    "盈亏情况", "盈亏比率", "成交数量", "成交金额", "手续费", "参考成本", "交易序号",
)
CSV_COLUMNS: tuple[str, ...] = ("序号",) + TRADE_COLUMNS + ("交易理由",)
REASON_COLUMN = "交易理由"


def export(path: str, trades: Sequence[Any]) -> str:
    """把成交明细写成 CSV，返回落盘路径（票 10）。"""
    raise not_implemented("domain/csvio.export")

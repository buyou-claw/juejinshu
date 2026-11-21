"""CSV 导出（票 10 实现）：列名/顺序/编码逐字照 v1。

v1 的写法（`engine.export_csv`）：`utf-8-sig`（带 BOM，Excel 直接认）、逗号分隔、
首列 `序号` + `TRADE_COLUMNS` 13 列。「交易理由」列同源 `reason`（`adr/0005`）。

注：`docs/03` §9 写「13 列」，v1 实际导出的是 `序号` + 13 列 = 14 列 —— 两处口径
冲突已写进票 01 的报告，由票 10 定案；这里两个常量都摆出来，避免二次猜。
"""
from __future__ import annotations

from typing import Any, Sequence

from . import not_implemented

ENCODING = "utf-8-sig"
DELIMITER = ","

TRADE_COLUMNS: tuple[str, ...] = (
    "交易日期", "操 作", "股票代码", "股票名称", "成交价", "成本价",
    "盈亏情况", "盈亏比率", "成交数量", "成交金额", "手续费", "参考成本", "交易序号",
)
CSV_COLUMNS: tuple[str, ...] = ("序号",) + TRADE_COLUMNS
REASON_COLUMN = "交易理由"  # 最终列集由票 10 按 docs/04 定；理由单源见 adr/0005


def export(path: str, trades: Sequence[Any]) -> str:
    """把成交明细写成 CSV，返回落盘路径（票 10）。"""
    raise not_implemented("domain/csvio.export")

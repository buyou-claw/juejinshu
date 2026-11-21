"""交易口径（票 06 实现）：费用、T+1、涨跌停、整手、可买/可卖量、成交回报。

v1 口径（`docs/00` D05）：费率 3‰、每手 100 股、T+0 默认关、涨跌停限制开、
做空默认关。**字段名与公式不改**。
"""
from __future__ import annotations

from typing import Any

from . import not_implemented

FEE_RATE_DEFAULT = 0.003
LOT_DEFAULT = 100

# 四向动作名与技术动作键的对应（票 07 的下单框按这个顺序排）
SIDES = ("buy", "sell", "short", "cover")
ACTIONS = {"buy": "买开仓", "sell": "卖平仓", "short": "卖开仓", "cover": "买平仓"}


def calc_fees(amount: float, side: str = "buy") -> dict[str, Any]:
    """算一笔成交的佣金 / 印花税 / 过户费与合计（票 06）。"""
    raise not_implemented("domain/trading.calc_fees")


def validate_order(
    side: str, qty: int, price: float, *args: Any, **kwargs: Any
) -> dict[str, Any]:
    """校验一单：整手、涨跌停、T+1 冻结、到期拦截（票 06 / 04）。"""
    raise not_implemented("domain/trading.validate_order")

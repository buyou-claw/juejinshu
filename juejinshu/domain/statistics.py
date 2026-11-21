"""统计（票 09 实现）：结算页 6 项摘要 + 14 项完整统计（`docs/03` §8）。"""
from __future__ import annotations

from typing import Any, Sequence

from . import not_implemented


def summary(trades: Sequence[Any], initial_cash: float) -> dict[str, Any]:
    """6 项摘要：胜率 / 盈亏比 / 最大回撤 / 交易次数 / 训练历时 / 空仓天数。"""
    raise not_implemented("domain/statistics.summary")


def full(account: Any = None, trades: Sequence[Any] = ()) -> dict[str, Any]:
    """14 项完整统计（键名固定，见 `settlement.FULL_KEYS`）。"""
    raise not_implemented("domain/statistics.full")

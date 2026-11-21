"""结算视图（票 09 实现）：结算屏要的全部字段（`docs/03` §8）。"""
from __future__ import annotations

from typing import Any

from . import not_implemented

# 结算页摘要（6 项指标 + 收益率）+ 空仓天数
SUMMARY_KEYS: tuple[str, ...] = (
    "return_pct", "win_rate", "profit_factor", "max_drawdown",
    "trades", "duration", "flat_days",
)

# 14 项完整统计；中文名与公式见 docs/04（v1 口径）
FULL_KEYS: tuple[str, ...] = (
    "cash", "market_value", "equity", "account_pnl", "pnl_ratio",
    "return_pct", "monthly_return", "yearly_return", "max_drawdown",
    "trades", "win_rate", "profit_factor", "avg_pnl", "duration",
)


def empty_payload() -> dict[str, Any]:
    """未结算时的空形状（`settlement` 分区默认给 `None`，这里给「展开前的骨架」）。"""
    return {
        "summary": {key: 0.0 if key != "duration" else "00:00:00" for key in SUMMARY_KEYS},
        "full": {key: 0.0 if key != "duration" else "00:00:00" for key in FULL_KEYS},
        "markers": [],
        "csv_path": None,
    }


def build(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """把会话终态算成结算视图（票 09）。"""
    raise not_implemented("domain/settlement.build")

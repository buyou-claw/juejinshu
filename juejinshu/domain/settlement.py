"""结算视图（票 09 实现）：结算屏要的全部字段（`docs/03` §8、`docs/04` §6）。

- `训练历时` = **交易日数**（`duration_days`），不是墙钟时间（`docs/04` §0.2/§6.1 #14）；
- `avg_pnl` / `flat_days` 是 v2 补齐项（v1 没有这两列，`docs/04` §6.3）；
- `full` **恒 14 键**，`flat_days` 只出现在 `summary`（`docs/03` §8 定稿，2026-11-21 对齐）；
- 摘要里的同名列必须与 14 项里的同名值**逐值相等**，不是各算一遍（`docs/04` §6.2）。
"""
from __future__ import annotations

from typing import Any

from . import not_implemented

# 结算页左卡摘要（6 项指标 + 收益率 + 空仓天数）
SUMMARY_KEYS: tuple[str, ...] = (
    "return_pct", "win_rate", "profit_factor", "max_drawdown",
    "trades", "duration_days", "flat_days",
)

# 14 项完整统计（`docs/03` §8 键名固定；`flat_days` 不在其中，只在 `SUMMARY_KEYS`）
FULL_KEYS: tuple[str, ...] = (
    "cash", "market_value", "equity", "account_pnl", "pnl_ratio",
    "return_pct", "monthly_return", "yearly_return", "max_drawdown",
    "trades", "win_rate", "profit_factor", "avg_pnl", "duration_days",
)

ZERO_FLOAT_KEYS = frozenset(set(FULL_KEYS) - {"trades", "duration_days"}
                            | {"return_pct", "win_rate", "profit_factor", "max_drawdown"})


def empty_payload() -> dict[str, Any]:
    """未结算时的空形状（`settlement` 分区默认给 `None`，这里给「展开前的骨架」）。"""
    return {
        "summary": {key: (0 if key in ("trades", "duration_days", "flat_days") else 0.0)
                    for key in SUMMARY_KEYS},
        "full": {key: (0 if key in ("trades", "duration_days") else 0.0)
                 for key in FULL_KEYS},
        "markers": [],
        "csv_path": None,
    }


def build(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """把会话终态算成结算视图（票 09）。"""
    raise not_implemented("domain/settlement.build")

"""结算视图（票 09 实现）：结算屏要的全部字段（`docs/03` §8、`docs/04` §6）。

- `训练历时` = **交易日数**（`duration_days`），不是墙钟时间（`docs/04` §0.2/§6.1 #14）；
- `avg_pnl` / `flat_days` 是 v2 补齐项（v1 没有这两列，`docs/04` §6.3）；
- `full` **恒 14 键**，`flat_days` 只出现在 `summary`（`docs/03` §8 定稿，2026-11-21 对齐）；
- 摘要里的同名列必须与 14 项里的同名值**逐值相等**，不是各算一遍（`docs/04` §6.2）
  —— 所以 `summary` 直接从 `statistics.full()` 的同一份结果里取。

本文件只做三件事：把会话终态**填成** `statistics.Books`、调统计、把成交投影成买卖点。
算术一律在 `domain/statistics.py`（一处口径），这里不写第二个公式。
"""
from __future__ import annotations

from typing import Any, Sequence

from ..core import format as fmt
from . import statistics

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


def books_of(session: Any) -> statistics.Books:
    """会话终态 → 统计的输入（`cash/两本账/现价/成交/权益曲线/持仓日数`）。

    价格取**当前根收盘**（`Session.price()`，与 `equity()` 同一口径）；结束训练时
    已经强平，所以两本账通常是空的、`market_value` 为 0 —— 那是 v1 的真实结果，
    不是没算（`docs/04` §6.1 #2/#3）。
    """
    settings = getattr(session, "settings", None)
    initial = float(getattr(settings, "initial_cash", 0.0) or 0.0)
    long_leg = getattr(session, "long", None)
    short_leg = getattr(session, "short", None)
    return statistics.Books(
        cash=float(getattr(session, "cash", 0.0) or 0.0),
        initial_cash=initial,
        long_qty=int(getattr(long_leg, "qty", 0) or 0),
        short_qty=int(getattr(short_leg, "qty", 0) or 0),
        price=float(session.price()) if hasattr(session, "price") else 0.0,
        trades=tuple(getattr(session, "trades", ()) or ()),
        equity_curve=tuple(getattr(session, "equity_curve", ()) or ()),
        active_days=int(session.active_day_count()) if hasattr(session, "active_day_count") else 0,
    )


def markers_of(trades: Sequence[Any], start_index: int = 0) -> list[dict[str, Any]]:
    """成交 → 右卡「买卖点与理由」的行。

    键：`seq`（行号，界面的 `data-seq`）、`time`、`action`（四字动作名，`docs/04` §11）、
    `price`、`reason`（票 10 才写理由，空就是空串）、`return_pct`（百分数，平仓笔给
    盈亏比率、开仓笔 0）、`index`（点行跳转要用 —— `docs/03` §8 的 markers 形状上
    **只增不改**地加了这一个键）。

    `price_text`（票 08 / release-1.0，只增不改）：成交价的**显示串**，口径只有
    `core/format.py` 一份（≥1 元两位、<1 元三位）。结算屏照印，不再自己 `toFixed(2)`。

    `index` 用**与 `session.index` 相同的坐标**（0 = 窗口起点、逐根 +1）：
    `trades[].index` 是它在整条日线里的绝对下标（票 06 的定义），减去窗口起点
    才能和 `session.index`／`settle.jump` 对上。结算屏的判据就是
    「点一行之后 `session.index` 等于这一行的 `index`」。
    """
    rows: list[dict[str, Any]] = []
    offset = max(0, int(start_index or 0))
    for trade in trades or ():
        if not isinstance(trade, dict):
            continue
        try:
            pnl_pct = float(trade.get("pnl_pct") or 0.0)
        except (TypeError, ValueError):
            pnl_pct = 0.0
        try:
            index = int(trade.get("index") or 0) - offset
        except (TypeError, ValueError):
            index = 0
        price = float(trade.get("price") or 0.0)
        rows.append({
            "seq": int(trade.get("seq") or len(rows) + 1),
            "time": str(trade.get("time") or ""),
            "action": str(trade.get("action") or ""),
            "price": price,
            "price_text": fmt.price_text(price),
            "reason": str(trade.get("reason") or ""),
            "return_pct": pnl_pct * 100.0,
            "index": max(0, index),
        })
    return rows


def build(session: Any) -> dict[str, Any]:
    """把会话终态算成结算视图（票 09）：`{summary, full, markers, csv_path}`。"""
    books = books_of(session)
    return {
        "summary": statistics.summary(books),
        "full": statistics.full(books),
        "markers": markers_of(getattr(session, "trades", ()) or (),
                              start_index=int(getattr(session, "start_index", 0) or 0)),
        "csv_path": None,
    }

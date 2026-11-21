"""统计（票 09 实现）：14 项完整统计 + 6 项摘要（`docs/03` §8、`docs/04` §6）。

## 口径来源

`docs/04` §6.1 的 14 行是 v1 `engine.py:1269-1318` 的 `stats()`，本文件逐项照抄，
只把中文键换成 `docs/03` §8 定稿的 14 个英文键。**不要自己发明公式**：

| # | 项 | 本文件的键 | 算式 |
|---|---|---|---|
| 1 | 资金余额 | `cash` | 账面现金 |
| 2 | 持仓市值 | `market_value` | `long_qty × price`（**只多头**，§2.3） |
| 3 | 总资产 | `equity` | `cash + long_value − short_value` |
| 4 | 帐户盈亏 | `account_pnl` | `equity − initial_cash` |
| 5 | 盈亏比率 | `pnl_ratio` | `account_pnl / initial_cash` |
| 6 | 收益率 | `return_pct` | 同 #5（两键同值，照抄别合并） |
| 7 | 月均收益率 | `monthly_return` | `(1+r)^(1/(days/20.4)) − 1` |
| 8 | 年均收益率 | `yearly_return` | `(1+r)^(1/(days/244)) − 1` |
| 9 | 最大回撤 | `max_drawdown` | `max((peak−v)/peak)`，`peak>0` 才计 |
| 10 | 交易次数 | `trades` | `len(trades)`（开仓+平仓都算） |
| 11 | 胜率 | `win_rate` | `胜/(胜+负)`；`pnl>0` 胜、`<0` 负、`==0` 不计 |
| 12 | 盈亏比 | `profit_factor` | `Σ盈利 / |Σ亏损|`；无亏损 → `0.0` |
| 13 | 平均盈亏 | `avg_pnl` | **v2 定稿**（§6.3）：`Σpnl(平仓)/平仓笔数`，无平仓 → `0.0` |
| 14 | 训练历时 | `duration_days` | `max(1, len(equity_curve 的唯一日期))` = **交易日数** |

`flat_days`（空仓天数，§6.3 的 v2 定稿）只在 `summary` 里，不进 `full`（`docs/03` §8）。

## 单位

快照里凡是「比率」类的量都是**百分数**（`1.23` 表示 1.23%）：`docs/03` §8 的示例就是
这么给的（`"win_rate": 50.0`、`"max_drawdown": 2.1`），而 `ui/app.js` 的 `pct()` 只补
`%`、不乘 100。v1 的 `stats()` 给的是**比率**（`0.0123`），所以对 v1 做黄金对照时按
`× 100` 比（`analysis/tests/test_stats_v1.py` 钉着这条换算，容差 1e-9）。
幂公式内部仍用比率算底数（`1 + r`），出口再 `× 100`。

## 为什么输入是一个 `Books` 而不是一堆位置参数

`settlement.build()` 从会话终态填 `Books`（一处口径），本文件只做纯算术 ——
测试可以手工拼一份账本，不被会话/数据源带着跑（`test_stats_full.py` 的手算算例）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from . import trading

#: 一年 / 一个月的交易日数（`docs/04` §6.1 #7/#8，v1 `engine.py:1283-1284`）
TRADING_DAYS_PER_YEAR = 244.0
TRADING_DAYS_PER_MONTH = 20.4

#: 平仓侧的四字动作名（`docs/04` §11）；胜率/盈亏比/平均盈亏只看这几笔
CLOSING_ACTIONS = frozenset(trading.ACTIONS[side] for side in trading.CLOSING_SIDES)

#: 出口要 ×100 的键（其余是金额/笔数/倍数）
PERCENT_KEYS = frozenset({
    "pnl_ratio", "return_pct", "monthly_return", "yearly_return",
    "max_drawdown", "win_rate",
})

#: 14 项里按「笔」计数的两个（整型出口）
COUNT_KEYS = frozenset({"trades", "duration_days"})


@dataclass(frozen=True)
class Books:
    """一局结束时的账本终态（统计的唯一输入）。

    `active_days` = **有持仓的交易日数**：当日末 `long.qty+short.qty > 0` 或当日有成交
    （`docs/04` §6.3）。v1 的 `equity_curve` 只有 `(date, 总值)`，派生不出来，所以由
    `Session` 自己逐日记（`domain.session`），这里只收一个数。
    """

    cash: float = 0.0
    initial_cash: float = 0.0
    long_qty: int = 0
    short_qty: int = 0
    price: float = 0.0
    trades: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    equity_curve: Sequence[tuple[int, float]] = field(default_factory=tuple)
    active_days: int = 0


def _closing(trade: Mapping[str, Any]) -> bool:
    return str(trade.get("action") or "") in CLOSING_ACTIONS


def _pnl(trade: Mapping[str, Any]) -> float:
    try:
        return float(trade.get("pnl") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _max_drawdown(equity_curve: Sequence[tuple[int, float]]) -> float:
    """`max((peak−v)/peak)`，`peak > 0` 才计（§6.1 #9，v1 `engine.py:1276-1280`）。"""
    peak = float("-inf")
    worst = 0.0
    for row in equity_curve or ():
        try:
            value = float(row[1])
        except (IndexError, TypeError, ValueError):
            continue
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, (peak - value) / peak)
    return worst


def days_of(equity_curve: Sequence[tuple[int, float]]) -> int:
    """训练历时 = 权益曲线上的**唯一日期数**（至少 1；§6.1 #14）。"""
    seen = set()
    for row in equity_curve or ():
        try:
            seen.add(int(row[0]))
        except (IndexError, TypeError, ValueError):
            continue
    return max(1, len(seen))


def _force_one(ratio: float, periods: float) -> float:
    """`(1+r)^(1/periods) − 1`；`r <= −1` 或 `periods <= 0` → 0（§6.1 #7 的括号）。"""
    if periods <= 0 or ratio <= -1.0:
        return 0.0
    return float((1.0 + ratio) ** (1.0 / periods) - 1.0)


def full(books: Books) -> dict[str, Any]:
    """14 项完整统计（`docs/03` §8 的键；单位见模块头：比率类都是百分数）。"""
    initial = float(books.initial_cash or 0.0)
    cash = float(books.cash or 0.0)
    price = float(books.price or 0.0)
    long_value = int(books.long_qty or 0) * price
    short_value = int(books.short_qty or 0) * price
    equity = cash + long_value - short_value
    account_pnl = equity - initial
    ratio = (account_pnl / initial) if initial else 0.0

    trades = list(books.trades or ())
    closes = [trade for trade in trades if _closing(trade)]
    wins = [trade for trade in closes if _pnl(trade) > 0]
    losses = [trade for trade in closes if _pnl(trade) < 0]
    gross_win = sum(_pnl(trade) for trade in wins)
    gross_loss = sum(_pnl(trade) for trade in losses)
    win_rate = (len(wins) / (len(wins) + len(losses))) if (wins or losses) else 0.0
    profit_factor = (gross_win / abs(gross_loss)) if gross_loss else 0.0
    avg_pnl = (sum(_pnl(trade) for trade in closes) / len(closes)) if closes else 0.0

    days = days_of(books.equity_curve)
    monthly = _force_one(ratio, days / TRADING_DAYS_PER_MONTH)
    yearly = _force_one(ratio, days / TRADING_DAYS_PER_YEAR)

    hundred = 100.0
    return {
        "cash": cash,
        "market_value": float(long_value),
        "equity": float(equity),
        "account_pnl": float(account_pnl),
        "pnl_ratio": float(ratio * hundred),
        "return_pct": float(ratio * hundred),
        "monthly_return": float(monthly * hundred),
        "yearly_return": float(yearly * hundred),
        "max_drawdown": float(_max_drawdown(books.equity_curve) * hundred),
        "trades": int(len(trades)),
        "win_rate": float(win_rate * hundred),
        "profit_factor": float(profit_factor),
        "avg_pnl": float(avg_pnl),
        "duration_days": int(days),
    }


def summary(books: Books) -> dict[str, Any]:
    """6 项摘要 + 收益率 + 空仓天数（`docs/04` §6.2/§6.3）。

    **同名字段直接从 `full()` 的结果里取**，不另算一遍 —— §6.2 的判据就是
    「摘要值必须与 14 项同名字段逐值相等」，各算一遍就等着两边漂。
    """
    got = full(books)
    payload = {
        "return_pct": got["return_pct"],
        "win_rate": got["win_rate"],
        "profit_factor": got["profit_factor"],
        "max_drawdown": got["max_drawdown"],
        "trades": got["trades"],
        "duration_days": got["duration_days"],
    }
    active = max(0, min(int(books.active_days or 0), int(got["duration_days"])))
    payload["flat_days"] = int(got["duration_days"]) - active
    return payload

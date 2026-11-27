# -*- coding: utf-8 -*-
"""票 09 · 14 项完整统计 + 6 项摘要（`docs/04` §6 逐项）。

期望值从哪来（**不是从实现反推**）：

* 手算算例（下面每个用例的注释里都写着算式）：一笔买开 + 一笔卖平，金额与费用按
  `docs/04` §2.1 的公式 `fee = amount × fee_rate`；胜率/盈亏比/平均盈亏按 §6.1 #11/#12
  与 §6.3 的定义逐项手算。
* 幂公式只验**能口算的三个点**（§6.1 #7/#8）：`r = 0 → 0`、`days = 244 → 年化 = r`、
  `days = 488 → 年化 = √(1+r) − 1`。乱数场景的幂值与 v1 现算对照在 `test_stats_v1.py`。
* 单位：快照里的「比率」类量是**百分数**（`1.23` = 1.23%），依据 `docs/03` §8 的示例
  （`"win_rate": 50.0`、`"return_pct": 1.23`、`"max_drawdown": 2.1`）与
  `ui/app.js` 的 `pct()`（只补 `%`，不乘 100）。
"""
from __future__ import annotations

import pytest

from juejinshu.domain import settlement, statistics

pytestmark = pytest.mark.domain


def books(**kw):
    """一只账本终态（`statistics.Books`）：默认「一局没做任何交易」。"""
    base = dict(cash=100000.0, initial_cash=100000.0, long_qty=0, short_qty=0,
                price=10.0, trades=(), equity_curve=((20240102, 100000.0),))
    base.update(kw)
    return statistics.Books(**base)


def dates(n: int, first: int = 20240102) -> tuple[int, ...]:
    """`n` 个连续交易日（日线一天一根；只当日期用，不必是真实的周内日）。"""
    return tuple(first + i for i in range(n))


# ---------------------------------------------------------------- 形状

def test_full_has_exactly_the_fourteen_contract_keys():
    """`docs/03` §8：`full` 恒 14 键，键名固定（`flat_days` 只在 summary）。"""
    got = statistics.full(books())
    assert set(got) == set(settlement.FULL_KEYS)
    assert len(got) == 14
    assert "flat_days" not in got


def test_summary_has_the_seven_contract_keys_and_no_more():
    got = statistics.summary(books())
    assert set(got) == set(settlement.SUMMARY_KEYS)
    assert "flat_days" in got and "avg_pnl" not in got


def test_counts_are_ints_and_money_is_float():
    got = statistics.full(books(cash=100000.5))
    assert isinstance(got["trades"], int) and isinstance(got["duration_days"], int)
    assert isinstance(got["cash"], float)


# ---------------------------------------------------------------- 空账

def test_empty_round_trip_is_all_zeros_but_cash_and_days():
    """一局什么都没做：钱没变、成交 0 笔、历时 1 天（开局那根就已经上曲线）。"""
    got = statistics.full(books())
    assert got == {
        "cash": 100000.0, "market_value": 0.0, "equity": 100000.0,
        "account_pnl": 0.0, "pnl_ratio": 0.0, "return_pct": 0.0,
        "monthly_return": 0.0, "yearly_return": 0.0, "max_drawdown": 0.0,
        "trades": 0, "win_rate": 0.0, "profit_factor": 0.0,
        "avg_pnl": 0.0, "duration_days": 1,
    }
    # 空仓天数 = 历时 − 有持仓天数 = 1 − 0
    assert statistics.summary(books())["flat_days"] == 1


# ---------------------------------------------------------------- 手算算例

def test_worked_example_matches_hand_computed_figures():
    """手算（`docs/04` §2.1 + §6.1）：

    ```
    初始 100000；一笔买开 1000 股 @10.00 → fee=30.0；一笔卖平 @12.00 → fee=36.0
    平仓 pnl = 12000 − 36 − 10030 = 1934.0
    余额 cash = 101934.0；期末无持仓 → 总资产 = 101934.0
    帐户盈亏 = 1934.0；盈亏比率 = 1934/100000 = 0.01934 → 1.934%
    胜率 1 胜 0 负 → 100.0%；无亏损 → 盈亏比 0.0（§6.1 #12 的「无亏损 → 0.0」）
    平均盈亏 = 1934.0 / 1 笔平仓 = 1934.0
    ```
    """
    got = statistics.full(books(
        cash=101934.0,
        trades=(
            {"action": "买开仓", "pnl": 0.0},
            {"action": "卖平仓", "pnl": 1934.0},
        ),
        equity_curve=tuple((d, v) for d, v in zip(dates(5),
                                                  (100000.0, 98000.0, 101934.0,
                                                   102000.0, 101000.0))),
    ))
    assert got["cash"] == 101934.0
    assert got["market_value"] == 0.0
    assert got["equity"] == 101934.0
    assert got["account_pnl"] == 1934.0
    assert got["pnl_ratio"] == pytest.approx(1.934, abs=1e-12)
    assert got["return_pct"] == pytest.approx(1.934, abs=1e-12)
    assert got["max_drawdown"] == pytest.approx(2.0, abs=1e-12)   # (100000−98000)/100000
    assert got["trades"] == 2
    assert got["win_rate"] == 100.0
    assert got["profit_factor"] == 0.0
    assert got["avg_pnl"] == 1934.0
    assert got["duration_days"] == 5


def test_win_rate_profit_factor_and_avg_pnl_follow_the_definitions():
    """§6.1 #11/#12 + §6.3：

    ```
    平仓三笔：+2000 / −500 / 0
    胜 = 1 笔，负 = 1 笔（0 不计） → 胜率 = 1/(1+1) = 50.0%
    盈亏比 = Σ盈利 / |Σ亏损| = 2000/500 = 4.0
    平均盈亏 = (2000 − 500 + 0)/3 = 500.0            # 平仓笔都算，含 0
    交易次数 = 6（开仓 + 平仓都算）
    ```
    """
    got = statistics.full(books(
        cash=101500.0,
        trades=(
            {"action": "买开仓", "pnl": 0.0},
            {"action": "卖平仓", "pnl": 2000.0},
            {"action": "买开仓", "pnl": 0.0},
            {"action": "卖平仓", "pnl": -500.0},
            {"action": "卖开仓", "pnl": 0.0},
            {"action": "买平仓", "pnl": 0.0},
        ),
        equity_curve=tuple((d, 101500.0) for d in dates(5)),
    ))
    assert got["trades"] == 6
    assert got["win_rate"] == pytest.approx(50.0, abs=1e-12)
    assert got["profit_factor"] == pytest.approx(4.0, abs=1e-12)
    assert got["avg_pnl"] == pytest.approx(500.0, abs=1e-12)
    assert got["account_pnl"] == pytest.approx(1500.0, abs=1e-12)


def test_market_value_counts_long_only_but_equity_nets_the_short():
    """`docs/04` §2.3：持仓市值**只算多头**；总资产 = 现金 + 多头 − 空头。"""
    got = statistics.full(books(cash=0.0, long_qty=1000, short_qty=500, price=10.0))
    assert got["market_value"] == 10000.0
    assert got["equity"] == pytest.approx(0.0 + 10000.0 - 5000.0)
    assert got["account_pnl"] == pytest.approx(-95000.0)


# ---------------------------------------------------------------- 幂公式（可口算的点）

def test_annualised_return_is_exact_when_days_equals_one_year():
    """`days = 244` → 幂指数恰好 1：年化 = r；`r = 0.21` → 21.0%。"""
    got = statistics.full(books(cash=121000.0,
                                equity_curve=tuple((d, 121000.0) for d in dates(244))))
    assert got["return_pct"] == pytest.approx(21.0, abs=1e-12)
    assert got["yearly_return"] == pytest.approx(21.0, abs=1e-12)


def test_annualised_return_over_two_years_is_the_square_root():
    """`days = 488` 两年：`r = 0.44` → √1.44 − 1 = 20.0%；同 r 的单年化是 44.0%。"""
    got = statistics.full(books(cash=144000.0,
                                equity_curve=tuple((d, 144000.0) for d in dates(488))))
    assert got["return_pct"] == pytest.approx(44.0, abs=1e-12)
    assert got["yearly_return"] == pytest.approx(20.0, abs=1e-9)


def test_zero_return_gives_zero_monthly_and_yearly():
    """`r = 0` → 两套年化都是 0（幂公式的底数是 1）。"""
    got = statistics.full(books(equity_curve=tuple((d, 100000.0) for d in dates(60))))
    assert got["monthly_return"] == 0.0 and got["yearly_return"] == 0.0


def test_total_loss_clamps_the_power_formulas_to_zero():
    """`r <= −1` 时幂公式没有实数意义 → 0（`docs/04` §6.1 #7 的括号）。"""
    got = statistics.full(books(cash=0.0, equity_curve=tuple((d, 0.0) for d in dates(30))))
    assert got["return_pct"] == pytest.approx(-100.0)
    assert got["monthly_return"] == 0.0 and got["yearly_return"] == 0.0


# ---------------------------------------------------------------- 摘要 ≡ full

def test_summary_values_are_the_same_numbers_as_full():
    """`docs/04` §6.2：摘要里的同名项必须与 14 项**逐值相等**（不是各算一遍）。"""
    ledger = books(
        cash=108000.0, long_qty=200, short_qty=0, price=11.0,
        trades=({"action": "买开仓", "pnl": 0.0},
                {"action": "卖平仓", "pnl": 8000.0}),
        equity_curve=tuple((d, v) for d, v in zip(
            dates(4), (100000.0, 99000.0, 106000.0, 108000.0))),
        active_days=2,
    )
    full = statistics.full(ledger)
    summary = statistics.summary(ledger)
    for key in settlement.SUMMARY_KEYS:
        if key == "flat_days":
            continue
        assert summary[key] == full[key], key
    # 空仓天数 = 历时 4 − 有持仓 2
    assert summary["flat_days"] == 2

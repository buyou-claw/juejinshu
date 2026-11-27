# -*- coding: utf-8 -*-
"""票 09 · 仓位算量（`trading.position_plan`）：四档 × 买卖 × 有无冻结，逐条对上手算表。

判据（票面 3 条）：
1. 四档（1/4、1/2、3/4、全）× 买/卖（+ 开空/平空）× 有无冻结，结果与手算表逐条相符；
2. 资金不足或可卖为 0 → `qty=0` 且 `reason` 是人话，**不抛异常**；
3. 取整永远向下，不出现负数、不超过可买上限。

口径出处：`docs/08` §2「仓位四档，买按可用资金、卖按可卖持仓（扣掉 T+1 冻结）」；
费用/整手/T+1 沿用 `docs/04` §2.1/§2.2/§2.4（`max_open_qty` / `sellable` 的同一份算法）。

**手算表**（p=10.00 fee_rate=0.003 lot=100 cash=100000.00）：:

    一手的钱 = 100 × 10.00 × 1.003 = 1003.00
    买 / 开空（可用资金 × 档位，再逐手退到 amount+fee <= 预算）
      1/4 →  25000.00 → 2400 股        # 2500 股要 25075.00 > 25000
      1/2 →  50000.00 → 4900 股        # 5000 股要 50150.00 > 50000
      3/4 →  75000.00 → 7400 股        # 7500 股要 75225.00 > 75000
      全  → 100000.00 → 9900 股        # 10000 股要 100300.00 > 100000（= §2.2 算例）
    卖 / 平空（可卖持仓 × 档位，向下取整手）
      可卖 1000 →  200 / 500 /  700 / 1000
      可卖 1500 →  300 / 700 / 1100 / 1500
      可卖  600 →  100 / 300 /  400 /  600
      可卖  900 →  200 / 400 /  600 /  900
      可卖  150 →    0 /   0 /  100 /  100   # 150 股卖全 = 100 股（一手 100）
"""
from __future__ import annotations

import sys

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import trading

pytestmark = pytest.mark.domain

CASH = 100000.0
PRICE = 10.0
RATE = 0.003
LOT = 100
FRACTIONS = (0.25, 0.5, 0.75, 1.0)

#: 四档的中文名（`reason` 里要说清是哪一档）
LABELS = {0.25: "1/4", 0.5: "1/2", 0.75: "3/4", 1.0: "全"}


def account(*, cash: float = CASH, long_qty: int = 0, long_frozen: int = 0,
            short_qty: int = 0, short_frozen: int = 0) -> dict:
    """`Session.account()` 的形状（`cash` / `long` / `short`）+ 算量要的 `fee_rate`。

    两条腿都给 `frozen`（会话那边空头也按 T+1 判，`validate_order` 平空同样走 `sellable`）。
    """
    return {"cash": cash, "fee_rate": RATE,
            "long": {"qty": long_qty, "frozen": long_frozen},
            "short": {"qty": short_qty, "frozen": short_frozen}}


def plan(side: str, fraction: float, *, price: float = PRICE, lot: int = LOT,
         **kwargs) -> dict:
    return trading.position_plan(account(**kwargs), price, side, fraction, lot=lot)


# ---------------------------------------------------------------- 判据 1：买 / 开空

@pytest.mark.parametrize("fraction,want", [(0.25, 2400), (0.5, 4900),
                                           (0.75, 7400), (1.0, 9900)])
def test_buy_quarters_follow_the_hand_table(fraction, want):
    got = plan("buy", fraction)
    assert got["qty"] == want
    assert got["reason"] is None, "算得出来就不该有原因"


@pytest.mark.parametrize("fraction,want", [(0.25, 2400), (0.5, 4900),
                                           (0.75, 7400), (1.0, 9900)])
def test_short_opens_off_the_same_cash_table(fraction, want):
    """开空与买入同口径：`order.open` 的默认数量本来就都是 `max_open_qty(cash, ...)`。"""
    assert plan("short", fraction)["qty"] == want


def test_buy_ignores_the_position_side_entirely():
    """买入只看钱：仓里有没有、冻不冻都不影响（§2.2 只吃 `cash`）。"""
    for kwargs in ({}, {"long_qty": 1500, "long_frozen": 1500},
                   {"short_qty": 900, "short_frozen": 900}):
        assert plan("buy", 1.0, **kwargs)["qty"] == 9900, kwargs


# ---------------------------------------------------------------- 判据 1：卖 / 平空

@pytest.mark.parametrize("fraction,want", [(0.25, 200), (0.5, 500),
                                           (0.75, 700), (1.0, 1000)])
def test_sell_quarters_with_part_of_the_position_frozen(fraction, want):
    """多头 1500 股、今日开仓 500 冻结 → 可卖 1000（§2.4）。"""
    got = plan("sell", fraction, long_qty=1500, long_frozen=500)
    assert got["qty"] == want
    assert got["sellable"] == 1000
    assert got["reason"] is None


@pytest.mark.parametrize("fraction,want", [(0.25, 300), (0.5, 700),
                                           (0.75, 1100), (1.0, 1500)])
def test_sell_quarters_with_nothing_frozen(fraction, want):
    got = plan("sell", fraction, long_qty=1500, long_frozen=0)
    assert got["qty"] == want
    assert got["sellable"] == 1500


@pytest.mark.parametrize("fraction,want", [(0.25, 100), (0.5, 300),
                                           (0.75, 400), (1.0, 600)])
def test_cover_quarters_with_part_of_the_short_frozen(fraction, want):
    """平空也扣 T+1（`validate_order` 平空同样走 `sellable`）。"""
    got = plan("cover", fraction, short_qty=900, short_frozen=300)
    assert got["qty"] == want
    assert got["sellable"] == 600


@pytest.mark.parametrize("fraction,want", [(0.25, 200), (0.5, 400),
                                           (0.75, 600), (1.0, 900)])
def test_cover_quarters_with_nothing_frozen(fraction, want):
    assert plan("cover", fraction, short_qty=900)["qty"] == want


# ---------------------------------------------------------------- 判据 3：取整与上限

@pytest.mark.parametrize("side", ["sell", "cover"])
@pytest.mark.parametrize("fraction", FRACTIONS)
def test_closing_never_rounds_up(side, fraction):
    """1500 × 3/4 = 1125 → 1100；× 1/4 = 375 → 300（向下取整手，不四舍五入）。"""
    qty = plan(side, fraction, long_qty=1500, short_qty=1500)["qty"]
    assert qty % LOT == 0 and qty >= 0


@pytest.mark.parametrize("fraction", FRACTIONS)
def test_buy_never_exceeds_what_the_cash_can_carry(fraction):
    cap = trading.max_open_qty(CASH, PRICE, RATE, LOT)
    for kwargs in ({}, {"cash": 10030.0}, {"cash": 33333.33}):
        qty = plan("buy", fraction, **kwargs)["qty"]
        cash = kwargs.get("cash", CASH)
        assert 0 <= qty <= cap
        assert qty % LOT == 0
        assert qty * PRICE * (1 + RATE) <= cash + 1e-9, (qty, cash)


def test_hundred_and_fifty_shares_sold_in_full_is_one_lot():
    """票面边界：持仓 150 股卖全 = 100 股（一手 100，末尾 50 股卖不掉）。"""
    assert plan("sell", 1.0, long_qty=150, long_frozen=0)["qty"] == 100


def test_bad_lot_is_honoured():
    """`lot` 由调用方决定（会话递 100）；换成 1 就按 1 股取整。"""
    assert plan("buy", 0.25, lot=1)["qty"] == 2492          # int(25000/10.03) = 2492
    assert plan("sell", 0.5, lot=10, long_qty=150)["qty"] == 70


# ---------------------------------------------------------------- 判据 2：算不出来就说原因

def test_no_position_at_all_returns_zero_with_a_reason():
    got = plan("sell", 1.0)
    assert got["qty"] == 0 and got["sellable"] == 0
    assert got["reason"] and "没有多头持仓" in got["reason"]

    got = plan("cover", 1.0, long_qty=1500)
    assert got["qty"] == 0
    assert got["reason"] and "没有空头持仓" in got["reason"]


def test_fully_frozen_position_says_t1_and_returns_zero():
    got = plan("sell", 1.0, long_qty=1500, long_frozen=1500)
    assert got["qty"] == 0
    assert got["sellable"] == 0
    assert "T+1" in got["reason"] and "1500" in got["reason"]

    got = plan("cover", 1.0, short_qty=500, short_frozen=500)
    assert got["qty"] == 0 and "T+1" in got["reason"]


def test_insufficient_cash_returns_zero_and_never_raises():
    """差一分钱不够一手：`qty=0` + 原因（不抛异常，界面直接显示这句话）。"""
    got = plan("buy", 1.0, price=100.0, cash=10029.99)
    assert got["qty"] == 0
    assert "不足一手" in got["reason"]
    assert "10030.00" in got["reason"]          # 一手 = 100 × 100.00 × 1.003
    assert "10029.99" in got["reason"]


def test_exactly_enough_for_one_lot_is_one_lot():
    got = plan("buy", 1.0, price=100.0, cash=10030.0)
    assert got["qty"] == 100
    assert got["reason"] is None


def test_no_cash_at_all_says_zero_and_why():
    got = plan("buy", 1.0, cash=0.0)
    assert got["qty"] == 0 and got["reason"] and "不足一手" in got["reason"]


def test_a_quarter_of_a_small_position_rounds_to_zero_with_a_reason():
    """可卖 150 股 × 1/4 = 37 股，不够一手 → 0，且说清是哪一档不够。"""
    got = plan("sell", 0.25, long_qty=150, long_frozen=0)
    assert got["qty"] == 0
    assert got["sellable"] == 150
    assert "1/4" in got["reason"] and "不足一手" in got["reason"]


def test_a_quarter_of_small_cash_rounds_to_zero_with_a_reason():
    got = plan("buy", 0.25, cash=10030.0)        # 1/4 = 2507.50 < 一手 1003 × 3? → 200 股
    assert got["qty"] == 200
    assert got["reason"] is None

    got = plan("buy", 0.25, cash=1000.0)         # 1/4 = 250 < 一手 1003
    assert got["qty"] == 0 and "1/4" in got["reason"]


# ---------------------------------------------------------------- 形状与入参

def test_plan_returns_exactly_the_contract_keys():
    got = plan("buy", 0.5, long_qty=1500, long_frozen=500)
    assert set(got) == {"qty", "reason", "cash", "sellable", "price"}
    assert isinstance(got["qty"], int) and not isinstance(got["qty"], bool)
    assert isinstance(got["sellable"], int)
    assert got["cash"] == CASH and got["price"] == PRICE
    assert got["qty"] == 4900


def test_opening_sides_report_zero_sellable():
    """开仓侧不占持仓，`sellable` 恒 0（买/开空都用不上「可卖」）。"""
    assert plan("buy", 1.0, long_qty=1500)["sellable"] == 0
    assert plan("short", 1.0, short_qty=900)["sellable"] == 0


def test_price_reads_from_the_argument_not_from_the_account():
    assert plan("buy", 1.0, price=20.0)["qty"] == 4900      # 100000 / 20.06 → 4900
    assert plan("buy", 1.0, price=0.0)["qty"] == 0


def test_only_the_four_quarters_are_accepted():
    for bad in (0.3, 0.1, 2, 0, -0.5, "abc", None):
        with pytest.raises(KernelError) as exc:
            plan("buy", bad)
        assert exc.value.code == "BAD_CHOICE", bad


def test_fractions_arrive_as_int_or_float():
    """`1` 与 `1.0` 是同一档（界面按键给的是数字，别因类型就报错）。"""
    assert plan("buy", 1)["qty"] == plan("buy", 1.0)["qty"] == 9900


def test_unknown_side_is_a_bad_request():
    with pytest.raises(KernelError) as exc:
        plan("hold", 1.0)
    assert exc.value.code == "BAD_REQUEST"


def test_fraction_labels_are_the_four_from_docs_08():
    assert trading.FRACTION_LABELS == {0.25: "1/4", 0.5: "1/2", 0.75: "3/4", 1.0: "全"}


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

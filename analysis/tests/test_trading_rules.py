# -*- coding: utf-8 -*-
"""票 06 · 交易口径（`docs/04` §2 逐条）：费用、整手、可买/可卖量、涨跌停档位。

这里的期望值**全部来自 `docs/04` §2 的字面口径**（v1 `engine.py:844-866`、
`datasource.py:148-194` 的代码事实），不是从实现里反推的：

```
fee  = amount × fee_rate             # amount = qty × price，全程 float 不取整
max_open_qty: qty = int(cash/(price*(1+rate)) // lot) * lot，再逐手退到 amount+fee <= cash
limit_up   = round(prev_close×(1+pct) + 1e-9, 2)
limit_down = round(prev_close×(1−pct) + 1e-9, 2)
档位：主板 .10 / 创业板(30) .20 / 科创板(68) .20 / 北交所(92,8,4 或 market=bj) .30
      基金 .10；**只有主板** ST/*ST 降 .05
```
"""
from __future__ import annotations

import sys

import pytest

from juejinshu.domain import trading

pytestmark = pytest.mark.domain


# ---------------------------------------------------------------- 费用（§2.1）

def test_fee_is_amount_times_rate_and_nothing_else():
    """费用只有一个数：没有印花税、过户费、最低佣金、滑点（`docs/04` §0 第 1 条）。"""
    fees = trading.calc_fees(99000.0, "buy", rate=0.003)
    assert fees["rate"] == pytest.approx(0.003)
    assert fees["commission"] == pytest.approx(297.0)
    assert fees["stamp"] == 0.0
    assert fees["transfer"] == 0.0
    assert fees["total"] == pytest.approx(297.0)


def test_fee_is_not_rounded_anywhere():
    """全程 float：1234567.89 × 0.003 的原值一字不改（不 round、不截断）。"""
    amount = 1234567.89
    fees = trading.calc_fees(amount, "sell", rate=0.003)
    assert fees["total"] == amount * 0.003          # 精确相等，不是 approx
    assert fees["total"] == 3703.70367


def test_both_sides_pay_the_same_fee():
    """买卖、开平两侧都收（`docs/04` §0 第 1 条）。"""
    for side in trading.SIDES:
        assert trading.calc_fees(12345.0, side)["total"] == pytest.approx(12345.0 * 0.003)


# ---------------------------------------------------------------- 最大可买（§2.2）

def test_max_open_qty_matches_the_worked_example():
    """算例条件 `p=10.00 cash=100000 fee_rate=0.003 lot=100` → 9900 股。"""
    assert trading.max_open_qty(100000.0, 10.0) == 9900


def test_max_open_qty_never_exceeds_the_cash_needed_for_amount_plus_fee():
    """逐手退的判据：`qty×p×(1+rate) <= cash`，再加一手就超。"""
    cash, price = 100000.0, 10.0
    qty = trading.max_open_qty(cash, price)
    need = qty * price * (1 + trading.FEE_RATE_DEFAULT)
    over = (qty + trading.LOT_DEFAULT) * price * (1 + trading.FEE_RATE_DEFAULT)
    assert need <= cash < over


def test_max_open_qty_is_a_whole_lot_and_zero_for_bad_prices():
    for cash, price, want in ((1000.0, 10.0, 0), (1050.0, 10.0, 100),
                              (0.0, 10.0, 0), (100000.0, 0.0, 0),
                              (100000.0, -1.0, 0)):
        assert trading.max_open_qty(cash, price) == want, (cash, price)


# ---------------------------------------------------------------- T+1（§2.4）

def test_sellable_follows_t1_unless_t0_is_on():
    # 当日买 9000、隔日留 5000
    assert trading.sellable(14000, 9000, allow_t0=False) == 5000
    assert trading.sellable(14000, 14000, allow_t0=False) == 0
    assert trading.sellable(14000, 9000, allow_t0=True) == 14000
    assert trading.sellable(0, 0, allow_t0=False) == 0


def test_frozen_is_what_t1_takes_away():
    assert trading.frozen(14000, 9000, allow_t0=False) == 9000
    assert trading.frozen(14000, 9000, allow_t0=True) == 0
    assert trading.frozen(0, 0, allow_t0=False) == 0


# ---------------------------------------------------------------- 涨跌停（§2.5）

def test_limit_prices_round_half_up_with_the_plus_1e9_fix():
    assert trading.limit_prices(10.0, 0.10) == (11.0, 9.0)
    # 3.33×1.2 = 3.996 → 4.00；3.33×0.8 = 2.664 → 2.66（+1e-9 挡住浮点 3.9959999…）
    assert trading.limit_prices(3.33, 0.20) == (4.0, 2.66)
    assert trading.limit_prices(0.0, 0.10) == (0.0, 0.0)


def test_board_tiers_are_the_five_from_docs_04():
    """主板 .10 / 创业板 .20 / 科创板 .20 / 北交所 .30 / 基金 .10。"""
    assert trading.limit_pct_for("sh600000") == pytest.approx(0.10)   # 主板
    assert trading.limit_pct_for("sz000001") == pytest.approx(0.10)   # 主板
    assert trading.limit_pct_for("sz300750") == pytest.approx(0.20)   # 创业板
    assert trading.limit_pct_for("sh688981") == pytest.approx(0.20)   # 科创板
    assert trading.limit_pct_for("bj920001") == pytest.approx(0.30)   # 北交所（92）
    assert trading.limit_pct_for("sz430047") == pytest.approx(0.30)   # 北交所（4）
    assert trading.limit_pct_for("sz830799") == pytest.approx(0.30)   # 北交所（8）
    assert trading.limit_pct_for("sz000001", market="bj") == pytest.approx(0.30)
    assert trading.limit_pct_for("sh510300") == pytest.approx(0.10)   # 基金


def test_st_only_lowers_the_main_board_tier():
    """`ST/*ST → .05` 只在主板生效（创业板/科创板/北交所各有自己的档）。"""
    assert trading.limit_pct_for("sh600001", name="ST某某") == pytest.approx(0.05)
    assert trading.limit_pct_for("sz000002", name="*ST某某") == pytest.approx(0.05)
    assert trading.limit_pct_for("sz300003", name="ST某某") == pytest.approx(0.20)
    assert trading.limit_pct_for("sh688004", name="*ST某某") == pytest.approx(0.20)
    assert trading.limit_pct_for("bj920005", name="ST某某") == pytest.approx(0.30)


def test_st_tier_follows_the_bar_when_the_name_is_only_a_today_label():
    """票 20：5% 档被这根 K 自己的涨跌幅否定时，取能装下它的最小档；真跌停仍按 5%。

    `stocks.json` 只有当期名字：`sh600234` 今天叫「ST山水」，2015 年主板是 ±10%。
    2015-05-05 那根 −5.85% 的收盘 15.12 被算成「跌停价 15.26」下面的价 —— 开空被误杀。
    """
    st = trading.ST_LIMIT_PCT
    # 真跌停（−5.00%）与它的四舍五入噪声：仍是 5%
    assert trading.limit_pct_for_bar(st, 20.0, 19.0) == pytest.approx(st)
    assert trading.limit_pct_for_bar(st, 20.01, 19.01) == pytest.approx(st)
    assert trading.limit_pct_for_bar(st, 20.0, 19.10) == pytest.approx(st)
    # 历史那天不是 ST：−5.85% → 10%；−15% → 20%；−50% → 30%（仍会被 30% 的跌停挡住）
    assert trading.limit_pct_for_bar(st, 16.06, 15.12) == pytest.approx(0.10)
    assert trading.limit_pct_for_bar(st, 20.0, 17.0) == pytest.approx(0.20)
    assert trading.limit_pct_for_bar(st, 20.0, 10.0) == pytest.approx(0.30)
    # 非 5% 档不参与：板块档位是代码属性，不随名字/历史变
    assert trading.limit_pct_for_bar(0.10, 10.0, 8.0) == pytest.approx(0.10)
    assert trading.limit_pct_for_bar(0.20, 10.0, 8.0) == pytest.approx(0.20)
    # 没有昨收 / 非数：原样返回（没有比值就无从判断）
    assert trading.limit_pct_for_bar(st, 0.0, 15.12) == pytest.approx(st)
    assert trading.limit_pct_for_bar(st, None, 15.12) == pytest.approx(st)


# ---------------------------------------------------------------- 动作名

def test_four_way_actions_are_the_v1_four_character_words():
    """`docs/04` §11：`买开仓/卖平仓/卖开仓/买平仓`（快照、标记、CSV 同一串）。"""
    assert trading.SIDES == ("buy", "sell", "short", "cover")
    assert trading.ACTIONS == {"buy": "买开仓", "sell": "卖平仓",
                               "short": "卖开仓", "cover": "买平仓"}
    assert [trading.ACTIONS[s] for s in trading.SIDES] == \
        ["买开仓", "卖平仓", "卖开仓", "买平仓"]


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

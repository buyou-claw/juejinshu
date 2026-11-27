# -*- coding: utf-8 -*-
"""票 09 · 结算视图 `settlement.build()`（`docs/03` §8 的形状 + `docs/04` §6 的口径）。

判据：
* `summary` 7 键、`full` 恒 14 键、`flat_days` 只在 summary；
* 摘要里的同名项与 `full` **逐值相等**（同一个账本各调一次比）；
* 一笔买开 + 结束强平的手算算例逐项对上（费用/盈亏/回撤/空仓天数都手算）；
* `markers` 按成交顺序给出 `seq/time/action/price/reason/return_pct/index`，
  空理由就是空串（票 10 才写理由，界面要能显示空）。
"""
from __future__ import annotations

import pytest

from juejinshu.domain import settlement, statistics

from settle_helpers import advance, books_of, make_session, run_to_expiry

pytestmark = pytest.mark.domain


def test_payload_has_the_contract_shape():
    sess = make_session(span=6)
    payload = settlement.build(sess)
    assert set(payload) == {"summary", "full", "markers", "csv_path"}
    assert set(payload["full"]) == set(settlement.FULL_KEYS) and len(payload["full"]) == 14
    assert set(payload["summary"]) == set(settlement.SUMMARY_KEYS)
    assert payload["csv_path"] is None


def test_summary_equals_full_for_every_shared_key():
    """`docs/04` §6.2：摘要的同名项必须与 14 项逐值相等（不是各算一遍）。"""
    sess = make_session(span=8)
    advance(sess, 2)
    sess.submit_order("buy", 1000, sess.price())
    advance(sess, 3)
    sess.force_close()
    payload = settlement.build(sess)
    for key, value in payload["summary"].items():
        if key == "flat_days":
            continue
        assert value == payload["full"][key], key


def test_worked_example_end_to_end_matches_hand_computed_settlement():
    """手算（横盘 10.00，`docs/04` §2.1）：

    ```
    买开 1000 股 @10.00 → amount=10000 fee=30.0 → cash=89970.0  cost=10.03
    结束强平 @10.00    → amount=10000 fee=30.0 pnl=10000−30−10030=−60.0
    余额 cash=99940.0；无持仓 → 总资产 99940.0；帐户盈亏 −60.0
    盈亏比率 = −60/100000 = −0.0006 → −0.06%
    平仓一笔亏 → 胜率 0.0；无盈利 → 盈亏比 0.0；平均盈亏 = −60.0；交易次数 2
    最大回撤：曲线 100000（第1、2根）→ 99970（第3根买开后，费用已经扣掉）
              → 99940（第5根强平），峰值 100000 → (100000−99940)/100000 = 0.0006 → 0.06%
    ```
    """
    sess = make_session(span=6)
    advance(sess, 2)                       # 第 3 根
    sess.submit_order("buy", 1000, sess.price())
    advance(sess, 2)                       # 第 5 根
    sess.force_close()
    payload = settlement.build(sess)
    full = payload["full"]
    assert full["cash"] == 99940.0
    assert full["market_value"] == 0.0
    assert full["equity"] == 99940.0
    assert full["account_pnl"] == -60.0
    assert full["pnl_ratio"] == pytest.approx(-0.06, abs=1e-12)
    assert full["return_pct"] == pytest.approx(-0.06, abs=1e-12)
    assert full["max_drawdown"] == pytest.approx(0.06, abs=1e-12)
    assert full["trades"] == 2
    assert full["win_rate"] == 0.0
    assert full["profit_factor"] == 0.0
    assert full["avg_pnl"] == -60.0
    # 起点 + 4 次推进 = 走过 5 个交易日（第 6 根还没揭示，不算历时）
    assert full["duration_days"] == 5
    # 5 天里有持仓（第 3、4 天）或有成交（第 3、5 天）→ 活跃 3 天 → 空仓 2 天
    assert payload["summary"]["flat_days"] == 2


def test_flat_days_counts_position_days_and_trade_days():
    """`docs/04` §6.3：空仓天数 = 历时 − 有持仓的交易日数（末持仓>0 或当日有成交）。"""
    sess = make_session(span=10)
    # 第 2 天买、第 3 天卖（当天清仓，但那天有成交 → 算「有持仓」）
    advance(sess, 1)
    sess.submit_order("buy", 1000, sess.price())
    advance(sess, 1)
    sess.submit_order("sell", 1000, sess.price())
    payload = settlement.build(sess)
    # 走到第 10 根才结束
    advance(sess, 7)
    payload = settlement.build(sess)
    assert payload["full"]["duration_days"] == 10
    # 第 2、3 天算活跃（第 3 天有成交），其余 8 天空仓
    assert payload["summary"]["flat_days"] == 8
    assert payload["summary"]["flat_days"] == (
        payload["full"]["duration_days"] - sess.active_day_count())


def test_markers_list_the_trades_in_order_with_empty_reason():
    """右卡「买卖点与理由」：时间/动作/价格/理由/收益率 + 跳转要的 `index`。"""
    sess = make_session(span=8)
    advance(sess, 1)
    first = sess.submit_order("buy", 1000, sess.price(), reason="")
    advance(sess, 2)
    second = sess.submit_order("sell", 1000, sess.price(), reason="止损")
    payload = settlement.build(sess)
    markers = payload["markers"]
    assert [m["action"] for m in markers] == ["买开仓", "卖平仓"]
    assert markers[0]["reason"] == ""            # 空理由就空串（界面要能显示空）
    assert markers[1]["reason"] == "止损"
    assert markers[0]["price"] == 10.0 and markers[1]["price"] == 10.0
    # `docs/03` §8：return_pct 是百分数（平仓笔给盈亏比率，开仓笔 0）
    assert markers[0]["return_pct"] == 0.0
    assert markers[1]["return_pct"] == pytest.approx(-0.005982053838484547 * 100, abs=1e-9)
    # 跳转要用：每行带着它**在窗口里的下标**（与 `session.index` 同一坐标，票面判据 5）。
    # `trades[].index` 是整条日线里的绝对下标，两者差一个窗口起点。
    start = sess.start_index
    assert [m["index"] for m in markers] == [first["index"] - start,
                                             second["index"] - start]
    assert [m["seq"] for m in markers] == [first["seq"], second["seq"]]
    assert markers[0]["time"] == first["time"] and markers[0]["time"].count("-") == 2


def test_settlement_after_force_close_has_no_position_left():
    sess = make_session(span=6)
    advance(sess, 1)
    sess.submit_order("buy", 500, sess.price())
    sess.submit_order("short", 500, sess.price())
    sess.force_close()
    assert sess.long.qty == 0 and sess.short.qty == 0
    payload = settlement.build(sess)
    assert payload["full"]["market_value"] == 0.0
    assert payload["full"]["equity"] == sess.cash


def test_books_of_helper_agrees_with_settlement_full():
    """夹具 `books_of()` 与 `settlement.build()` 是同一套账（测试与实现不各算一份）。"""
    sess = make_session(span=6)
    advance(sess, 1)
    sess.submit_order("buy", 300, sess.price())
    sess.force_close()
    assert statistics.full(books_of(sess)) == settlement.build(sess)["full"]

# -*- coding: utf-8 -*-
"""票 06 · 会话里的四向记账（`docs/04` §2 的算例逐值 + T+1 + 涨跌停 + 做空 + 到期）。

口径出处：`docs/04` §2.1/§2.2/§2.4/§2.5。期望值不是从实现反推的：

```
p=10.00 cash=100000 fee_rate=0.003 lot=100
买开 9900 → amount=99000.0 fee=297.0 cash=703.0 cost=10.03
次日同价卖平 → amount=99000.0 fee=297.0 pnl=-594.0 cash=99406.0
               pnl_pct=-0.005982053838484547
```
"""
from __future__ import annotations

import datetime
import sys

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.domain import periods, session as session_mod, trading

pytestmark = pytest.mark.domain


# ---------------------------------------------------------------- 假资源库（价格可控）

def _dates(n: int, first: int = 20240102) -> list[int]:
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def flat_bars(n: int = 900, price: float = 10.0) -> list[Bar]:
    """横盘价（每根 open/high/low/close 都等于 price），涨跌停判据就好算。"""
    return [Bar(date, 0, price, price, price, price, 1000.0, price, 1)
            for date in _dates(n)]


class FakeLib:
    def __init__(self, bars: list[Bar], code: str = "sh600000", name: str = "测试股",
                 market: str = "sh") -> None:
        self._bars = bars
        self._code = code
        self._name = name
        self._market = market
        from pathlib import Path
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self._code, "name": self._name, "market": self._market}]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars) if code == self._code else []


def make_session(*, bars: list[Bar] | None = None, cash: float = 100000.0,
                 span: int = 313, allow_short: bool = False, allow_t0: bool = False,
                 price_limit: bool = True, code: str = "sh600000",
                 name: str = "测试股", market: str = "sh") -> session_mod.Session:
    lib = FakeLib(bars if bars is not None else flat_bars(), code=code,
                  name=name, market=market)
    settings = config.Settings(initial_cash=cash, span_days=span,
                               allow_short=allow_short, allow_t0=allow_t0,
                               price_limit=price_limit)
    sess = session_mod.Session(settings)
    sess.open(settings, periods.directory_pack(lib), seed=7, symbol=code)
    return sess


def open_position(sess: session_mod.Session, side: str, qty: int,
                  price: float = 10.0) -> dict:
    return sess.submit_order(side, qty, price)


# ---------------------------------------------------------------- 算例（判据 1/5）

def test_worked_example_buy_open_matches_docs_04_every_digit():
    sess = make_session()
    trade = open_position(sess, "buy", 9900)

    assert trade["action"] == "买开仓"
    assert trade["amount"] == 99000.0
    assert trade["fee_total"] == 297.0
    assert trade["fees"] == {"rate": 0.003, "commission": 297.0, "stamp": 0.0,
                             "transfer": 0.0, "total": 297.0}
    assert trade["cash_after"] == 703.0
    assert sess.cash == 703.0
    assert sess.long.qty == 9900
    assert sess.long.cost == pytest.approx(10.03)
    assert sess.long.today == 9900

    account = sess.account()
    assert account["cash"] == 703.0
    assert account["long"] == {"qty": 9900, "cost": pytest.approx(10.03), "frozen": 9900}
    assert account["equity"] == pytest.approx(703.0 + 9900 * 10.0)


def test_worked_example_next_day_close_matches_docs_04_every_digit():
    sess = make_session()
    open_position(sess, "buy", 9900)          # 当日
    sess.next_bar()                           # 次日（today 归零，可以卖）

    trade = sess.submit_order("sell", 9900, 10.0)

    assert trade["action"] == "卖平仓"
    assert trade["amount"] == 99000.0
    assert trade["fee_total"] == 297.0
    assert trade["pnl"] == -594.0
    assert trade["pnl_pct"] == -0.005982053838484547
    assert trade["cash_after"] == 99406.0
    assert sess.cash == 99406.0
    assert sess.realized == -594.0
    # 清仓：cost / code / mark_price 一起归零（§2.1 末条）
    assert sess.long.qty == 0 and sess.long.cost == 0.0
    assert sess.long.code == "" and sess.long.mark_price == 0.0
    assert sess.account()["long"] == {"qty": 0, "cost": 0.0, "frozen": 0}


def test_cost_is_a_weighted_average_across_two_buys():
    """第二次买开的成本价 = 两笔（含费）的加权平均，不是最后成交价。"""
    sess = make_session(price_limit=False)          # 只为跨过涨停，别的不动
    open_position(sess, "buy", 1000, 10.0)          # amount 10000 + fee 30
    open_position(sess, "buy", 1000, 12.0)          # amount 12000 + fee 36
    want = (10000 + 30 + 12000 + 36) / 2000
    assert sess.long.cost == pytest.approx(want)
    assert sess.long.qty == 2000


# ---------------------------------------------------------------- 多空分开记账（判据 3）

def test_long_and_short_are_two_separate_books():
    sess = make_session(allow_short=True)
    open_position(sess, "buy", 1000, 10.0)
    open_position(sess, "short", 500, 10.0)

    # 多头成本含费往上摊；空头成本按**净收入**往下摊（§2.1 的两行不一样）
    assert sess.long.qty == 1000 and sess.long.cost == pytest.approx(10030 / 1000)
    assert sess.short.qty == 500 and sess.short.cost == pytest.approx((5000 - 15) / 500)
    assert sess.cash == pytest.approx(100000 - 10000 - 30 + 5000 - 15)
    assert sess.long.code == "sh600000" and sess.short.code == "sh600000"

    account = sess.account()
    assert account["short"] == {"qty": 500, "cost": pytest.approx(9.97)}
    # 总资产 = 现金 + 多头市值 − 空头市值（§2.3）
    assert account["equity"] == pytest.approx(sess.cash + 1000 * 10.0 - 500 * 10.0)


def test_closing_the_short_computes_its_own_pnl_and_leaves_the_long_alone():
    sess = make_session(allow_short=True)
    open_position(sess, "buy", 1000, 10.0)
    open_position(sess, "short", 500, 10.0)
    sess.next_bar()

    trade = sess.submit_order("cover", 500, 10.0)

    # 空头 pnl = short.cost×qty − amount − fee = 4985 − 5000 − 15
    assert trade["action"] == "买平仓"
    assert trade["pnl"] == pytest.approx(4985 - 5000 - 15)
    assert trade["pnl_pct"] == pytest.approx((4985 - 5000 - 15) / 4985)
    assert trade["cash_after"] == pytest.approx(sess.cash)
    assert sess.short.qty == 0 and sess.short.cost == 0.0
    assert sess.long.qty == 1000, "平空不许动多头"


# ---------------------------------------------------------------- T+1（判据 4）

def test_same_day_sell_is_blocked_by_t1():
    sess = make_session()
    open_position(sess, "buy", 5000)
    before = len(sess.trades)
    with pytest.raises(KernelError) as exc:
        sess.submit_order("sell", 5000, 10.0)
    assert exc.value.code == "ORDER_REJECTED"
    assert "T+1" in exc.value.text and "可平 0 股" in exc.value.text
    assert len(sess.trades) == before, "被拒的单不许留下成交记录"
    assert sess.long.qty == 5000
    assert sess.account()["long"]["frozen"] == 5000


def test_t0_switch_makes_the_same_day_sellable():
    sess = make_session(allow_t0=True)
    open_position(sess, "buy", 5000)                  # 50000 成交额，费 150
    trade = sess.submit_order("sell", 5000, 10.0)
    assert trade["pnl"] == pytest.approx(-300.0)      # 同价进出只亏两次手续费
    assert trade["fee_total"] == pytest.approx(150.0)
    assert sess.long.qty == 0
    assert sess.account()["long"]["frozen"] == 0


def test_today_resets_only_when_a_new_bar_really_comes():
    sess = make_session()
    open_position(sess, "buy", 1000)
    assert sess.long.today == 1000
    sess.snapshot()                     # 原地重绘 / 取快照
    sess.zoom(-1)                       # 切周期（缩放在本票只改可见根数）
    assert sess.long.today == 1000, "没换 K 线不许把 today 清零"
    sess.next_bar()
    assert sess.long.today == 0, "真的换了一根才归零"


def test_t1_lets_the_old_part_go_and_keeps_the_new_part_frozen():
    """当日加仓后：昨天那部分可卖，今天买的那部分冻结（§2.4 的原公式）。"""
    sess = make_session()
    open_position(sess, "buy", 1000)
    sess.next_bar()
    open_position(sess, "buy", 400)
    assert sess.long.qty == 1400 and sess.long.today == 400
    assert trading.sellable(1400, 400, False) == 1000
    trade = sess.submit_order("sell", 1000, 10.0)
    assert trade["action"] == "卖平仓"
    assert sess.long.qty == 400
    assert sess.account()["long"]["frozen"] == 400


def test_force_close_ignores_t1(  ):
    """`force=True`（结束训练强平，票 09）绕过 T+1。"""
    sess = make_session()
    open_position(sess, "buy", 9900)
    trades = sess.force_close(price=10.0)
    assert len(trades) == 1 and trades[0]["action"] == "卖平仓"
    assert trades[0]["pnl"] == -594.0
    assert sess.cash == 99406.0
    assert sess.long.qty == 0


# ---------------------------------------------------------------- 涨跌停（§2.5）

def test_buy_at_limit_up_is_rejected_and_below_it_passes():
    sess = make_session()                      # 前收 10.00 → 涨停 11.00
    with pytest.raises(KernelError) as exc:
        sess.submit_order("buy", 100, 11.0)
    assert exc.value.code == "ORDER_REJECTED"
    assert "涨停价 11.00" in exc.value.text
    assert sess.submit_order("buy", 100, 10.99)["action"] == "买开仓"


def test_short_at_limit_down_is_rejected():
    sess = make_session(allow_short=True)      # 前收 10.00 → 跌停 9.00
    with pytest.raises(KernelError) as exc:
        sess.submit_order("short", 100, 9.0)
    assert exc.value.code == "ORDER_REJECTED"
    assert "跌停价 9.00" in exc.value.text
    assert sess.submit_order("short", 100, 9.01)["action"] == "卖开仓"


def test_st_limit_tier_follows_the_bar_not_only_the_todays_name():
    """票 20：当期名是 ST，但这根 K 的涨跌幅证明那天不是 5% 档 → 按能装下的最小档。

    夹具：400 根日线，窗口起点 122（跨度 313 装不下 → `blind.pick` 取 `low=122`）。
    第 1 根（下标 123）真跌停：20.00 → 19.00（−5.00%），开空必须被拒；
    第 2 根（下标 124）历史那天 −6.00%：19.00 → 17.86，5% 档会误杀，10% 档放行。
    """
    closes = [20.0] * 400
    closes[123] = 19.0
    closes[124:] = [17.86] * (400 - 124)
    bars = [Bar(date, 0, close, close, close, close, 1000.0, 0.0, 1)
            for date, close in zip(_dates(400), closes)]
    sess = make_session(bars=bars, allow_short=True,
                        code="sh600001", name="ST某某", market="sh")
    assert sess.start_index == 122, "窗口起点变了，下面的下标断言要重算"

    sess.seek(1)                                # 窗口第 2 根 = 真跌停那根
    with pytest.raises(KernelError) as exc:
        sess.submit_order("short", 100)
    assert "跌停价 19.00" in exc.value.text, exc.value.text

    sess.seek(2)                                # 窗口第 3 根 = 历史那天的 −6.00%
    trade = sess.submit_order("short", 100)
    assert trade["action"] == "卖开仓"
    assert trade["price"] == pytest.approx(17.86)


@pytest.mark.parametrize("code,name,market,pct", [
    ("sh600000", "浦发银行", "sh", 0.10),      # 主板
    ("sz300001", "特锐德", "sz", 0.20),        # 创业板
    ("sh600001", "ST某某", "sh", 0.05),        # 主板 ST 降档
])
def test_limit_tier_decides_where_the_rejection_happens(code, name, market, pct):
    sess = make_session(code=code, name=name, market=market)
    up = round(10.0 * (1 + pct) + 1e-9, 2)
    with pytest.raises(KernelError) as exc:
        sess.submit_order("buy", 100, up)
    assert exc.value.code == "ORDER_REJECTED", code
    assert f"{up:.2f}" in exc.value.text


def test_closing_is_never_blocked_by_the_limit():
    """平仓不判涨跌停（§2.5 末行）：跌停价照样能卖、涨停价照样能平空。"""
    sess = make_session(allow_short=True)
    open_position(sess, "buy", 1000, 10.0)
    open_position(sess, "short", 1000, 10.0)
    sess.next_bar()
    assert sess.submit_order("sell", 1000, 9.0)["action"] == "卖平仓"      # 跌停价卖出
    assert sess.submit_order("cover", 1000, 11.0)["action"] == "买平仓"    # 涨停价买回


def test_price_limit_off_skips_the_whole_check():
    sess = make_session(price_limit=False)
    assert sess.submit_order("buy", 100, 11.5)["action"] == "买开仓"


# ---------------------------------------------------------------- 数量与资金（判据 5）

def test_zero_and_non_lot_quantities_are_rejected():
    sess = make_session()
    for qty, text in ((0, "数量必须大于0"), (150, "必须是100的整数倍")):
        with pytest.raises(KernelError) as exc:
            sess.submit_order("buy", qty, 10.0)
        assert exc.value.code == "ORDER_REJECTED"
        assert text in exc.value.text
    assert sess.trades == []


def test_insufficient_cash_says_how_much_is_missing():
    sess = make_session(cash=1000.0)
    with pytest.raises(KernelError) as exc:
        sess.submit_order("buy", 1000, 10.0)          # 需要 10000 + 30
    assert exc.value.code == "ORDER_REJECTED"
    assert "可用资金不足" in exc.value.text
    assert "10030.00" in exc.value.text and "1000.00" in exc.value.text
    assert sess.cash == 1000.0 and sess.long.qty == 0


def test_max_open_qty_is_what_the_order_dialog_offers():
    """`order.open` 的默认数量 = `docs/04` §2.2 的算法 → 算例条件下 9900。"""
    sess = make_session()
    intent = sess.order_intent("buy")
    assert intent["side"] == "buy"
    assert intent["max_qty"] == 9900
    assert intent["qty"] == 9900
    assert intent["price"] == 10.0
    assert intent["reason"] == ""


# ---------------------------------------------------------------- 做空关闭（判据 2）

def test_short_and_cover_are_refused_when_short_is_off():
    sess = make_session(allow_short=False)
    before = list(sess.trades)
    for side in ("short", "cover"):
        with pytest.raises(KernelError) as exc:
            sess.submit_order(side, 100, 10.0)
        assert exc.value.code == "SHORT_DISABLED"
        assert exc.value.text == "开局未勾选「允许做空」"
    assert sess.trades == before, "拒单不许留下任何成交"
    assert sess.cash == 100000.0


# ---------------------------------------------------------------- 到期（只拦新开仓）

def _run_to_expiry(sess: session_mod.Session) -> session_mod.Session:
    for _ in range(int(sess.snapshot()["total"]) + 2):
        if sess.expired:
            break
        sess.next_bar()
    assert sess.expired is True
    return sess


def test_expired_blocks_opening_but_not_closing():
    sess = make_session(span=6, allow_short=True)
    open_position(sess, "buy", 1000, 10.0)
    open_position(sess, "short", 1000, 10.0)
    _run_to_expiry(sess)
    for side in ("buy", "short"):
        with pytest.raises(KernelError) as exc:
            sess.submit_order(side, 100, 10.0)
        assert exc.value.code == "EXPIRED"
        assert exc.value.text == "训练跨度已走完，只能平仓；点「结束并结算」出结果"
    # 平仓照常
    assert sess.submit_order("sell", 1000, 10.0)["action"] == "卖平仓"
    assert sess.submit_order("cover", 1000, 10.0)["action"] == "买平仓"


# ---------------------------------------------------------------- 观望与成交记录形状

def test_hold_only_counts_a_watch_and_moves_no_money():
    sess = make_session()
    money = sess.cash
    got = sess.hold()
    assert got["count"] == 1
    assert sess.cash == money
    assert sess.trades == []
    assert sess.hold()["count"] == 2


def test_trade_records_carry_the_contract_fields():
    sess = make_session()
    trade = sess.submit_order("buy", 1000, 10.0)
    for key in ("seq", "index", "time", "action", "price", "qty", "amount", "fees",
                "fee_total", "cash_after", "pnl", "reason"):
        assert key in trade, key
    assert trade["seq"] == 1
    # `index` 是**已揭示序列里的绝对下标**（`chart.bars` 的末根；`docs/03` §7 / chart.js）
    assert trade["index"] == len(sess.bars) - 1
    assert trade["index"] == sess.cursor
    assert isinstance(trade["time"], str) and trade["time"].count("-") == 2
    assert trade["pnl"] is None, "开仓行没有盈亏（CSV 里也是空串）"
    assert sess.trades[0] == trade


def test_trades_and_equity_curve_are_reset_when_a_new_session_opens():
    sess = make_session()
    open_position(sess, "buy", 1000)
    sess.close()
    assert sess.trades == [] and sess.cash == 100000.0
    again = make_session()
    assert again.trades == [] and again.equity_curve


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

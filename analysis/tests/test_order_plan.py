# -*- coding: utf-8 -*-
"""票 09 · `order.plan` 与 `order.submit {fraction}` 的内核侧（口径与下单同一份）。

判据（票面 3 条的内核那一半）：
1. `order.plan {side, fraction}` → 快照 `dialogs.plan` = `{qty, reason, cash, sellable, price}`，
   四档的手算结果与 `test_position_plan.py` 逐条一致（同一份 `trading.position_plan`）；
2. `order.submit {fraction}` 的股数**就是** `order.plan` 的那个数（不另算一套），
   没给 `fraction` 时仍按显式 `qty`（现有调用方不许红）；
3. 算不出数量时 `order.plan` 不抛异常（`qty=0` + 人话 `reason`）；
   `order.submit {fraction}` 算出 0 则拒单并把这句人话留在 `dialogs.order.error`。

手算（p=10.00 cash=100000.00 fee_rate=0.003 lot=100，`docs/04` §2.2 算例）::

    买 1/4 → 2400 ; 1/2 → 4900 ; 3/4 → 7400 ; 全 → 9900
    买 1/2 成交后：amount 49000.00 fee 147.00 cash 50853.00
    卖（多头 1500 / 今日开仓 500 → 可卖 1000）3/4 → 700
"""
from __future__ import annotations

import datetime
import sys

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.kernel import api, bridge

pytestmark = pytest.mark.kernel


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


CODE = "sh600000"


def make_ctx(tmp_path, *, cash: float = 100000.0, allow_short: bool = False,
             allow_t0: bool = False, price_limit: bool = True,
             bars: list[Bar] | None = None) -> api.KernelContext:
    """一个真 `KernelContext`（临时 `JJS_ROOT`）+ 价格可控的假资源库。"""
    lib = FakeLib(bars if bars is not None else flat_bars())
    ctx = api.KernelContext(root=tmp_path / "run", resource_lib=lib, seed=7)
    ctx.settings = config.Settings(initial_cash=cash, span_days=313,
                                   allow_short=allow_short, allow_t0=allow_t0,
                                   price_limit=price_limit)
    return ctx


def start(ctx: api.KernelContext, *, span: int = 313, **args) -> dict:
    payload = {"cash": 100000.0, "span_days": span, "allow_short": False,
               "hide_date": True, "hide_name": True, "symbol": CODE}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return api.snapshot(ctx)


def run(ctx: api.KernelContext, cmd: str, **args) -> dict:
    """跑一条命令，返回**命令之后**的快照（界面拿到的就是这一份）。"""
    bridge.dispatch(ctx, cmd, args)
    return api.snapshot(ctx)


def plan_of(ctx: api.KernelContext, **args) -> dict:
    """`order.plan` 的结果（快照 `dialogs.plan`）。**算不出来也不许抛**。"""
    return (run(ctx, "order.plan", **args)["dialogs"] or {}).get("plan")


def fails(ctx: api.KernelContext, cmd: str, **args) -> tuple[KernelError, dict]:
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, cmd, args)
    return exc.value, api.snapshot(ctx)


def run_to_expiry(ctx: api.KernelContext) -> dict:
    for _ in range(12):
        snap = api.snapshot(ctx)
        if snap["session"]["expired"]:
            return snap
        snap = run(ctx, "replay.next")
    raise AssertionError("没走到到期")


# ---------------------------------------------------------------- 判据 1：四档

@pytest.mark.parametrize("fraction,want", [(0.25, 2400), (0.5, 4900),
                                           (0.75, 7400), (1, 9900)])
def test_order_plan_buy_matches_the_hand_table(tmp_path, fraction, want):
    ctx = make_ctx(tmp_path)
    start(ctx)

    plan = plan_of(ctx, side="buy", fraction=fraction)

    assert plan["qty"] == want
    assert plan["reason"] is None
    assert plan["cash"] == 100000.0
    assert plan["sellable"] == 0
    assert plan["price"] == 10.0


def test_order_plan_returns_exactly_the_five_contract_keys(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    plan = plan_of(ctx, side="buy", fraction=0.5)
    assert set(plan) == {"qty", "reason", "cash", "sellable", "price"}


def test_order_plan_needs_no_open_dialog(tmp_path):
    """算量是独立的：框没开也能算（键位按下就先算一次预估）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    assert api.snapshot(ctx)["dialogs"]["order"] is None
    assert plan_of(ctx, side="sell", fraction=1.0)["qty"] == 0


def test_order_plan_never_touches_the_dialog_the_account_or_the_book(tmp_path):
    """只算不改：框里的数量、现金、成交一律不动（票 10 决定界面怎么用这个数）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    before = run(ctx, "order.open", side="buy")["dialogs"]["order"]
    assert before["qty"] == 9900

    snap = run(ctx, "order.plan", side="buy", fraction=0.5)

    assert snap["dialogs"]["order"] == before, "order.plan 不许改框里的数"
    assert snap["dialogs"]["plan"]["qty"] == 4900
    assert snap["account"]["cash"] == 100000.0
    assert snap["trades"] == []
    assert snap["session"]["index"] == 0, "算量不许推进游标"


def test_order_plan_sell_after_a_frozen_buy_says_what_is_sellable(tmp_path):
    """同日买入被 T+1 冻住：`qty=0` 且说原因，**不抛异常**。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.submit", side="buy", qty=1000)

    plan = plan_of(ctx, side="sell", fraction=1.0)

    assert plan["qty"] == 0
    assert plan["sellable"] == 0
    assert "T+1" in plan["reason"]


def test_order_plan_sell_after_the_position_thaws(tmp_path):
    """次日 1000 股可卖；再加买 500 股冻结 → 可卖 1000，3/4 档 = 700。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.submit", side="buy", qty=1000)
    run(ctx, "replay.next")
    run(ctx, "order.submit", side="buy", qty=500)

    plan = plan_of(ctx, side="sell", fraction=0.75)

    assert plan["sellable"] == 1000
    assert plan["qty"] == 700
    assert plan["reason"] is None


def test_order_plan_sell_with_nothing_bought_says_so(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    plan = plan_of(ctx, side="sell", fraction=1.0)
    assert plan["qty"] == 0 and "没有多头持仓" in plan["reason"]


def test_order_plan_short_is_blocked_when_short_is_off(tmp_path):
    """做空没开：算 0 并说清原因（下单那条路仍是 `SHORT_DISABLED`）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    plan = plan_of(ctx, side="short", fraction=1.0)
    assert plan["qty"] == 0
    assert "允许做空" in plan["reason"]

    err, snap = fails(ctx, "order.open", side="short")
    assert err.code == "SHORT_DISABLED", "下单那侧的错误码不许变"


def test_order_plan_expired_only_blocks_opening(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx, span=6)
    run(ctx, "order.submit", side="buy", qty=1000)
    run_to_expiry(ctx)

    opening = plan_of(ctx, side="buy", fraction=1.0)
    assert opening["qty"] == 0 and "跨度" in opening["reason"]

    closing = plan_of(ctx, side="sell", fraction=1.0)
    assert closing["qty"] == 1000, "到期只拦开仓"


def test_order_plan_insufficient_cash_is_zero_not_an_exception(tmp_path):
    ctx = make_ctx(tmp_path, cash=1000.0)
    start(ctx, cash=1000.0)
    plan = plan_of(ctx, side="buy", fraction=1.0)
    assert plan["qty"] == 0
    assert "不足一手" in plan["reason"]


def test_order_plan_bad_fraction_is_a_bad_choice(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    err, _snap = fails(ctx, "order.plan", side="buy", fraction=0.3)
    assert err.code == "BAD_CHOICE"


def test_order_plan_unknown_side_is_a_bad_request(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    err, _snap = fails(ctx, "order.plan", side="hold", fraction=1.0)
    assert err.code == "BAD_REQUEST"


def test_order_plan_before_starting_says_bad_phase(tmp_path):
    ctx = make_ctx(tmp_path)
    err, _snap = fails(ctx, "order.plan", side="buy", fraction=1.0)
    assert err.code == "BAD_PHASE"


# ---------------------------------------------------------------- 判据 2：与下单同一份口径

def test_order_submit_with_fraction_uses_the_planned_qty(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)

    snap = run(ctx, "order.submit", side="buy", fraction=0.5)

    trade = snap["trades"][-1]
    assert trade["qty"] == 4900, "股数就是 order.plan 算的那一个"
    assert trade["amount"] == 49000.0
    assert trade["fee_total"] == pytest.approx(147.0)
    assert trade["cash_after"] == pytest.approx(50853.0)
    assert snap["account"]["cash"] == pytest.approx(50853.0)
    assert snap["dialogs"]["order"] is None, "成交后框关掉"
    assert snap["dialogs"]["plan"] is None, "预估跟着框一起清掉"


def test_order_submit_full_fraction_equals_the_dialog_default(tmp_path):
    """全档 = `order.open` 的默认数量（两边都走 `max_open_qty`，不是两套算法）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    dialog_qty = run(ctx, "order.open", side="buy")["dialogs"]["order"]["max_qty"]
    planned = plan_of(ctx, side="buy", fraction=1.0)["qty"]
    assert dialog_qty == planned == 9900


def test_order_submit_without_fraction_still_uses_the_explicit_qty(tmp_path):
    """向后兼容：没给 `fraction` 就照框里/参数里的 `qty` 走（现有调用方一个都不许红）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.open", side="buy")
    snap = run(ctx, "order.submit", qty=1000)
    assert snap["trades"][-1]["qty"] == 1000


def test_order_submit_fraction_zero_is_rejected_with_the_plan_reason(tmp_path):
    ctx = make_ctx(tmp_path, cash=1000.0)
    start(ctx, cash=1000.0)
    run(ctx, "order.open", side="buy")

    err, snap = fails(ctx, "order.submit", side="buy", fraction=1.0)

    assert err.code == "ORDER_REJECTED"
    assert "不足一手" in err.text, "拒单理由直接用算量的那句人话"
    assert snap["trades"] == [], "拒单不许留下成交"
    assert snap["account"]["cash"] == 1000.0
    assert "不足一手" in snap["dialogs"]["order"]["error"]["text"], "原因留在框里"


def test_order_submit_fraction_sell_closes_the_planned_part(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.submit", side="buy", qty=1000)
    run(ctx, "replay.next")

    snap = run(ctx, "order.submit", side="sell", fraction=0.5)

    assert snap["trades"][-1]["qty"] == 500
    assert snap["account"]["long"]["qty"] == 500


def test_order_submit_fraction_and_explicit_qty_together_prefers_the_fraction(tmp_path):
    """两个都给：`fraction` 说话（票面「给了 fraction 就走 position_plan」）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    snap = run(ctx, "order.submit", side="buy", qty=100, fraction=0.5)
    assert snap["trades"][-1]["qty"] == 4900


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

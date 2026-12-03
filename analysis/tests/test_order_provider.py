# -*- coding: utf-8 -*-
"""票 07 · 下单框与交易记录的内核侧（`order.open/submit/cancel/hold` + `dialogs.order` + `trades`）。

判据（票面 5 条的内核那一半，逐条对应）：

1. 四条 side 的 `order.open` → `dialogs.order` 的默认**数量 = 内核算的 `max_qty`**、
   默认**价 = 当前 close**（`docs/03` §5/§7）；
2. 校验的错误码 + 中文文案，**框不关**（`dialogs.order.error` 留着）、**账不动**
   （`trades` 与 `account.cash` 都不变）：整手/数量/资金/做空关闭/到期；
3. `order.submit` 的 `price` 就是 `trades[-1].price`，行字段与 `docs/03` §7 一致；
4. `order.cancel`（含关掉再打开）不产生成交；
5. `trades` 是**投影**：只给 §7 的键（真代码/真日期不进快照，`docs/03` §10）。

口径出处：`docs/04` §2.1（费用）、§2.2（`max_open_qty` 算例：p=10 cash=100000 → 9900）、
§11（四字动作名）。期望值照算例手算，不从实现反推。
"""
from __future__ import annotations

import datetime
import sys

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.domain import periods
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
    """开一局（固定代码，免得随机选票把价格换了）。"""
    payload = {"cash": 100000.0, "span_days": span, "allow_short": False,
               "hide_date": True, "hide_name": True, "symbol": CODE}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return api.snapshot(ctx)


def run(ctx: api.KernelContext, cmd: str, **args) -> dict:
    """跑一条命令，返回**命令之后**的快照（界面拿到的就是这一份）。"""
    bridge.dispatch(ctx, cmd, args)
    return api.snapshot(ctx)


def fails(ctx: api.KernelContext, cmd: str, **args) -> tuple[KernelError, dict]:
    """跑一条**该失败**的命令：返回错误与命令之后的快照（失败也要带快照，`docs/03` §4）。"""
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, cmd, args)
    return exc.value, api.snapshot(ctx)


# ---------------------------------------------------------------- 判据 1：四条 side 的默认值

def test_order_open_buy_defaults_to_max_qty_at_close(tmp_path):
    """`docs/04` §2.2 的算例：p=10.00 cash=100000 fee=0.003 → 最多 9900 股。"""
    ctx = make_ctx(tmp_path)
    start(ctx)

    dialog = run(ctx, "order.open", side="buy")["dialogs"]["order"]

    assert dialog["side"] == "buy"
    assert dialog["label"] == "买入"
    assert dialog["qty"] == 9900
    assert dialog["max_qty"] == 9900
    assert dialog["price"] == 10.0
    assert dialog["error"] is None


def test_order_open_sell_defaults_to_what_t1_lets_go(tmp_path):
    """平多默认量 = 可卖量（T+1：隔日全部可卖）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.submit", side="buy", qty=1000, price=10.0)
    run(ctx, "replay.next")                      # 换一根 = 换日，today 归零

    dialog = run(ctx, "order.open", side="sell")["dialogs"]["order"]

    assert dialog["side"] == "sell"
    assert dialog["qty"] == 1000 and dialog["max_qty"] == 1000
    assert dialog["price"] == 10.0


def test_order_open_short_defaults_to_max_open_qty(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx, allow_short=True)

    dialog = run(ctx, "order.open", side="short")["dialogs"]["order"]

    assert dialog["side"] == "short"
    assert dialog["label"] == "开空"
    assert dialog["qty"] == 9900
    assert dialog["price"] == 10.0


def test_order_open_cover_defaults_to_the_short_position(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx, allow_short=True)
    run(ctx, "order.submit", side="short", qty=1000, price=10.0)
    run(ctx, "replay.next")

    dialog = run(ctx, "order.open", side="cover")["dialogs"]["order"]

    assert dialog["side"] == "cover"
    assert dialog["qty"] == 1000 and dialog["max_qty"] == 1000


def test_dialog_payload_carries_a_seq_so_the_ui_does_not_refill_every_poll(tmp_path):
    """`seq` 每开一次 +1：界面按它决定「要不要把默认值填回输入框」。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    first = run(ctx, "order.open", side="buy")["dialogs"]["order"]["seq"]
    second = run(ctx, "order.open", side="buy")["dialogs"]["order"]["seq"]
    assert second > first


# ---------------------------------------------------------------- 判据 3：成交价与记录一致

def test_submit_fills_at_the_price_in_the_dialog(tmp_path):
    """`order.submit` 的 price 就是成交价，账与记录同一串数字（§2.2 算例）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.open", side="buy")

    snap = run(ctx, "order.submit", side="buy", qty=9900, price=10.0)

    trade = snap["trades"][-1]
    assert trade["action"] == "买开仓"
    assert trade["price"] == 10.0
    assert trade["qty"] == 9900
    assert trade["amount"] == 99000.0
    assert trade["fee_total"] == 297.0
    assert trade["cash_after"] == 703.0
    assert snap["account"]["cash"] == 703.0
    assert snap["dialogs"]["order"] is None            # 成交后框自己关掉


def test_submit_uses_the_price_the_user_typed(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)

    snap = run(ctx, "order.submit", side="buy", qty=1000, price=9.98)

    assert snap["trades"][-1]["price"] == 9.98
    assert snap["trades"][-1]["amount"] == 9980.0


# ---------------------------------------------------------------- 判据 4：取消不产生成交

def test_cancel_leaves_no_trade_and_moves_no_money(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.open", side="buy")
    before = api.snapshot(ctx)

    snap = run(ctx, "order.cancel")

    assert snap["dialogs"]["order"] is None
    assert snap["trades"] == []
    assert snap["account"]["cash"] == before["account"]["cash"] == 100000.0
    assert snap["account"]["long"]["qty"] == 0


def test_cancel_is_idempotent(tmp_path):
    """重复取消（关两次框）不该报错、也不该动账。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.open", side="buy")
    run(ctx, "order.cancel")
    snap = run(ctx, "order.cancel")
    assert snap["trades"] == [] and snap["dialogs"]["order"] is None


# ---------------------------------------------------------------- 判据 5：`trades` 是投影

def test_trades_rows_match_the_contract_keys(tmp_path):
    """行只给 `docs/03` §7 的键；`fees` 五个子键齐全（界面/存档按名字取值）。

    12 个键 + 票 03 只增的 `bar_time`（分钟档记在哪一根；这一局是日线，所以是 `None`）。
    """
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.submit", side="buy", qty=1000, price=10.0)

    row = api.snapshot(ctx)["trades"][0]

    assert set(row) == {"seq", "index", "time", "action", "price", "qty", "amount",
                        "fees", "fee_total", "cash_after", "pnl", "reason", "bar_time"}
    assert row["bar_time"] is None, "日线档没有「哪一分钟」可言（票 03）"
    assert set(row["fees"]) == {"rate", "commission", "stamp", "transfer", "total"}
    assert row["fees"]["total"] == row["fee_total"] == 30.0
    assert row["time"] != "", "交易记录页要能读出时间（票面判据 4）"


def test_trades_rows_show_the_date_even_when_the_chart_hides_it(tmp_path):
    """双盲只遮**当前根**的日期（`docs/03` §10）；成交行是已揭示的那一根，照给时间。

    这条与票 13 的 `tools.journal` 同一个口径（它直接读 `trades[].time`）。双盲下
    成交记录要不要遮日期另有口径，留给票 10/ADR —— 这里钉住「现在不遮」。
    """
    ctx = make_ctx(tmp_path)
    start(ctx, hide_date=True)
    run(ctx, "order.submit", side="buy", qty=1000, price=10.0)

    snap = api.snapshot(ctx)
    assert snap["session"]["bar"]["time"] == "", "当前根的日期照旧打码"
    row = snap["trades"][0]
    assert len(row["time"]) == 10 and row["time"].count("-") == 2


def test_trades_rows_show_the_date_when_dates_are_visible(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx, hide_date=False)
    run(ctx, "order.submit", side="buy", qty=1000, price=10.0)

    row = api.snapshot(ctx)["trades"][0]
    assert len(row["time"]) == 10 and row["time"].count("-") == 2


def test_trades_do_not_leak_the_real_code(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.submit", side="buy", qty=1000, price=10.0)
    assert CODE not in repr(api.snapshot(ctx)["trades"])


# ---------------------------------------------------------------- 判据 2：五条校验

def _assert_rejected(ctx, err, snap, code: str, text: str) -> None:
    """一条通用断言：错误码对、文案在里面、框还开着（并带着同一个原因）、账与记录不动。"""
    assert err.code == code
    assert text in err.text, err.text
    dialog = snap["dialogs"]["order"]
    assert dialog is not None, "被拒的单不许把框关掉"
    assert dialog["error"] == {"code": code, "text": err.text}
    assert snap["trades"] == []
    assert snap["account"]["cash"] == 100000.0
    assert snap["account"]["long"]["qty"] == 0 and snap["account"]["short"]["qty"] == 0


def test_non_lot_quantity_is_rejected_inside_the_dialog(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.open", side="buy")

    err, snap = fails(ctx, "order.submit", side="buy", qty=150, price=10.0)

    _assert_rejected(ctx, err, snap, "ORDER_REJECTED", "数量必须是100的整数倍")


def test_zero_quantity_is_rejected_inside_the_dialog(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.open", side="buy")

    err, snap = fails(ctx, "order.submit", side="buy", qty=0, price=10.0)

    _assert_rejected(ctx, err, snap, "ORDER_REJECTED", "数量必须大于0")


def test_selling_more_than_the_position_is_rejected(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.submit", side="buy", qty=1000, price=10.0)
    run(ctx, "replay.next")
    run(ctx, "order.open", side="sell")           # 框里默认 1000，用户手改成 2000

    err, snap = fails(ctx, "order.submit", side="sell", qty=2000, price=10.0)

    assert err.code == "ORDER_REJECTED" and "超过持仓" in err.text
    dialog = snap["dialogs"]["order"]
    assert dialog is not None, "被拒的单不许把框关掉"
    assert dialog["error"]["code"] == "ORDER_REJECTED"
    assert len(snap["trades"]) == 1, "被拒的单不许留下成交"
    assert snap["account"]["long"]["qty"] == 1000


def test_insufficient_cash_is_rejected_inside_the_dialog(tmp_path):
    ctx = make_ctx(tmp_path, cash=1000.0)
    start(ctx, cash=1000.0)
    run(ctx, "order.open", side="buy")

    err, snap = fails(ctx, "order.submit", side="buy", qty=1000, price=10.0)

    assert err.code == "ORDER_REJECTED"
    assert "可用资金不足" in err.text and "10030.00" in err.text
    dialog = snap["dialogs"]["order"]
    assert dialog is not None and dialog["error"]["code"] == "ORDER_REJECTED"
    assert snap["trades"] == [] and snap["account"]["cash"] == 1000.0


def test_short_disabled_says_why_the_box_did_not_open(tmp_path):
    """做空关闭：`SHORT_DISABLED` + 「开局未勾选「允许做空」」，框里写明原因、账不动。"""
    ctx = make_ctx(tmp_path)
    start(ctx, allow_short=False)

    err, snap = fails(ctx, "order.open", side="short")

    assert err.code == "SHORT_DISABLED"
    assert err.text == "开局未勾选「允许做空」"
    dialog = snap["dialogs"]["order"]
    assert dialog["side"] == "short"
    assert dialog["error"] == {"code": "SHORT_DISABLED",
                               "text": "开局未勾选「允许做空」"}
    assert snap["trades"] == [] and snap["account"]["cash"] == 100000.0


def test_expired_blocks_opening_and_says_what_to_do(tmp_path):
    """到期：`EXPIRED` + 「训练跨度已走完，只能平仓；点「结束并结算」出结果」。"""
    ctx = make_ctx(tmp_path)
    start(ctx, span=6)
    for _ in range(12):
        if api.snapshot(ctx)["session"]["expired"]:
            break
        run(ctx, "replay.next")
    assert api.snapshot(ctx)["session"]["expired"] is True

    err, snap = fails(ctx, "order.open", side="buy")

    assert err.code == "EXPIRED"
    assert err.text == "训练跨度已走完，只能平仓；点「结束并结算」出结果"
    assert snap["dialogs"]["order"]["error"]["code"] == "EXPIRED"
    assert snap["trades"] == []


def test_expired_still_allows_closing(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx, span=6)
    run(ctx, "order.submit", side="buy", qty=1000, price=10.0)
    for _ in range(12):
        if api.snapshot(ctx)["session"]["expired"]:
            break
        run(ctx, "replay.next")

    dialog = run(ctx, "order.open", side="sell")["dialogs"]["order"]
    assert dialog["error"] is None and dialog["qty"] == 1000
    snap = run(ctx, "order.submit", side="sell", qty=1000, price=10.0)
    assert snap["trades"][-1]["action"] == "卖平仓"


# ---------------------------------------------------------------- 判据 5：H 只记账不成交

def test_hold_moves_no_money_and_writes_no_trade(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)

    snap = run(ctx, "order.hold")

    assert snap["trades"] == []
    assert snap["account"]["cash"] == 100000.0
    assert snap["dialogs"]["order"] is None


def test_order_commands_need_a_session(tmp_path):
    """没开局就下单 → `BAD_PHASE`（不是静默成功，也不许建出半单）。"""
    ctx = make_ctx(tmp_path)

    err, snap = fails(ctx, "order.open", side="buy")

    assert err.code == "BAD_PHASE"
    assert snap["dialogs"]["order"] is None
    assert snap["trades"] == []


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

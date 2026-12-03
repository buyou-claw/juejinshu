# -*- coding: utf-8 -*-
"""票 04 · 成交提示的内核半边（`ui.toast` 那条通道，不碰 `order.error`）。

票面判据（`.scratch/tablet-ux-2026-12-03/issues/04-成交反馈.md`）：

* 成交成功 → 内核发一条提示，走**已有**的提示条通道（`home.toast` → `ui.toast`，
  `csv.export` 就是这么做的）；文案要能核账：方向 / 数量 / 价格 / 费用 / 成交额；
* 四个方向**各用各的动词**（买入 / 卖出 / 开空 / 平空），不统一成「成交」；
* 失败**仍走框内** `order.error`：两条通道不混 —— 失败时 `ui.toast` 一个字节都不动。

数字都是**手算的**：横盘价 10.00、费率 0.003（`docs/04` §2.1），1000 股 →
成交额 10,000.00、费用 30.00。不从实现反推。
"""
from __future__ import annotations

import datetime

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.kernel import api, bridge

pytestmark = pytest.mark.kernel

CODE = "sh600000"
PRICE = 10.0
RATE = 0.003


# ---------------------------------------------------------------- 价格可控的假资源库

def _dates(n: int, first: int = 20240102) -> list[int]:
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


class FakeLib:
    """横盘 900 根（每根 OHLC 都是 `PRICE`）：涨跌停与费用都好算。"""

    def __init__(self, price: float = PRICE, n: int = 900) -> None:
        from pathlib import Path
        self._bars = [Bar(d, 0, price, price, price, price, 1000.0, price, 1)
                      for d in _dates(n)]
        self._price = price
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": CODE, "name": "测试股", "market": "sh"}]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars) if code == CODE else []


def make_ctx(tmp_path, *, allow_short: bool = False) -> api.KernelContext:
    ctx = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(), seed=7)
    ctx.settings = config.Settings(initial_cash=100000.0, span_days=313,
                                   allow_short=allow_short, allow_t0=False,
                                   price_limit=True)
    return ctx


def start(ctx: api.KernelContext, *, allow_short: bool = False) -> dict:
    bridge.dispatch(ctx, "train.start", {
        "cash": 100000.0, "span_days": 313, "allow_short": allow_short,
        "hide_date": True, "hide_name": True, "symbol": CODE})
    return api.snapshot(ctx)


def run(ctx: api.KernelContext, cmd: str, **args) -> dict:
    bridge.dispatch(ctx, cmd, args)
    return api.snapshot(ctx)


def fails(ctx: api.KernelContext, cmd: str, **args) -> tuple[KernelError, dict]:
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, cmd, args)
    return exc.value, api.snapshot(ctx)


# ---------------------------------------------------------------- 文案形状

def test_buy_fill_toasts_verb_qty_price_fee_and_amount(tmp_path):
    """买入那一笔：`已买入 1000 股 @ 10.00（费用 30.00，成交额 10,000.00）`。"""
    ctx = make_ctx(tmp_path)
    snap = start(ctx)
    assert snap["ui"]["toast"] is None, "开局不该有提示条"

    snap = run(ctx, "order.submit", side="buy", qty=1000, price=PRICE)

    toast = snap["ui"]["toast"]
    assert toast["text"] == "已买入 1000 股 @ 10.00（费用 30.00，成交额 10,000.00）"
    assert toast["seq"] == 1, "提示条序号该从 1 起（和 csv.export 同一条通道）"
    # 通道只有两个键：不往契约里塞新字段（`docs/03` §7 的 `ui.toast`）
    assert set(toast) == {"text", "seq"}
    # 数字与这一笔成交逐项对上（提示不是另算一套）
    trade = snap["trades"][-1]
    assert (trade["qty"], trade["price"], trade["fee_total"], trade["amount"]) == \
        (1000, PRICE, PRICE * 1000 * RATE, PRICE * 1000)


def test_sell_fill_uses_its_own_verb(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.submit", side="buy", qty=1000, price=PRICE)
    run(ctx, "replay.next")                        # 换一根 = 换日，T+1 解锁

    snap = run(ctx, "order.submit", side="sell", qty=1000, price=PRICE)

    assert snap["ui"]["toast"]["text"].startswith("已卖出 1000 股 @ 10.00"), \
        "卖出那一笔该说「已卖出」：%r" % snap["ui"]["toast"]["text"]


def test_short_fill_uses_its_own_verb(tmp_path):
    ctx = make_ctx(tmp_path, allow_short=True)
    start(ctx, allow_short=True)

    snap = run(ctx, "order.submit", side="short", qty=1000, price=PRICE)

    assert snap["ui"]["toast"]["text"].startswith("已开空 1000 股 @ 10.00"), \
        "开空那一笔该说「已开空」：%r" % snap["ui"]["toast"]["text"]


def test_cover_fill_uses_its_own_verb(tmp_path):
    ctx = make_ctx(tmp_path, allow_short=True)
    start(ctx, allow_short=True)
    run(ctx, "order.submit", side="short", qty=1000, price=PRICE)
    run(ctx, "replay.next")                        # 换日：平空不受 T+1 拦

    snap = run(ctx, "order.submit", side="cover", qty=1000, price=PRICE)

    assert snap["ui"]["toast"]["text"].startswith("已平空 1000 股 @ 10.00"), \
        "平空那一笔该说「已平空」：%r" % snap["ui"]["toast"]["text"]


def test_second_fill_overwrites_the_single_toast_slot(tmp_path):
    """同一局两笔：快照里只有**一个** `ui.toast`（覆盖），序号递增、不排队。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    first = run(ctx, "order.submit", side="buy", qty=1000, price=PRICE)["ui"]["toast"]
    second = run(ctx, "order.submit", side="buy", qty=100, price=PRICE)["ui"]["toast"]

    assert isinstance(second, dict), "第二笔之后 `ui.toast` 该还是那个字典"
    assert second["seq"] == first["seq"] + 1, "序号该 +1（界面按它判「新的一条」）"
    assert second["text"].startswith("已买入 100 股"), "第二笔没覆盖第一笔：%r" % second["text"]


def test_rejected_order_keeps_the_error_in_the_box_and_leaves_the_toast_alone(tmp_path):
    """被拒那一单：原因进 `dialogs.order.error`，`ui.toast` 一动都不动（两条通道不混）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    run(ctx, "order.open", side="buy")

    _, snap = fails(ctx, "order.submit", side="buy", qty=150)

    assert snap["ui"]["toast"] is None, "失败不该走提示条"
    dialog = snap["dialogs"]["order"]
    assert dialog is not None, "框该留着"
    assert dialog["error"]["text"], "框里没有原因"
    assert dialog["error"]["code"], "框里没有错误码"
    assert snap["trades"] == [], "失败不该产生成交"

# -*- coding: utf-8 -*-
"""票 10 · 下单框内的四档仓位键：`1`/`2`/`3`/`4` = 1/4 · 1/2 · 3/4 · 全。

判据（票面三条，逐条对应）：

1. 框里按键 → 按 `order.plan`（票 09 的算量，界面不自己算）刷新预估股数；股数与
   **手算**对得上（把价钉在 10.00，期望值就是字面量，不随资源库换票漂）；
2. 框关着时 `1`/`2`/`4` 仍是播放速度（1×/2×/4×），一个键都不被仓位抢走，
   也不许顺手发一条 `order.plan`；
3. 可卖 0（今日开仓全被 T+1 冻住）→ 四档置灰不可点，并把 `dialogs.plan.reason`
   那句话**逐字**显示在框里。

手算依据（`docs/04` §2.2 + 票 09 的 `docs/08` §2 口径）：预算 = 现金 × 档位，
股数 = `floor(预算 / (价 × 1.003) / 100) × 100`（费率 0.3%，一手 100 股）：

| 档位 | 预算 | 预算 ÷ 10.03 | 取整手 |
|---|---|---|---|
| 1/4 | 25000 | 2492.52… | 2400 |
| 1/2 | 50000 | 4985.04… | 4900 |
| 3/4 | 75000 | 7477.56… | 7400 |
| 全 | 100000 | 9969.09… | 9900 |

真窗口（真内核 + headless Edge + 真资源库 + 真键盘），与 `test_order_ui.py` 同一套宿主。
"""
from __future__ import annotations

import json
import sys

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

SEED = 20260101
RATE = 0.003
LOT = 100
#: 把价钉死：期望股数就能写成字面量（换票、换资源库都不动这组数）
PIN_PRICE = 10.00
#: (键, 档位分数, 界面上的档位名, 手算股数)
GEARS = (
    ("1", 0.25, "1/4", 2400),
    ("2", 0.5, "1/2", 4900),
    ("3", 0.75, "3/4", 7400),
    ("4", 1.0, "全", 9900),
)


# ---------------------------------------------------------------- 宿主助手

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-frac")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


def visible(app: uiapp.App, data_id: str) -> bool:
    """看得见 = 没 hidden + 真占了地方（`position: fixed` 的元素 `offsetParent` 恒为 null）。"""
    return bool(app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
        "if (!el || el.hidden) return false;"
        "var r=el.getBoundingClientRect();return r.width>1 && r.height>1;})()"
        % data_id))


def text_of(app: uiapp.App, test_key: str) -> str:
    value = app.eval_js(
        "(function(){var el=document.querySelector('[data-test=\"%s\"]');"
        "return el ? el.textContent : '';})()" % test_key)
    return "" if value is None else str(value).strip()


def value_of(app: uiapp.App, data_id: str) -> str:
    return str(app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
        "return el ? String(el.value) : '';})()" % data_id))


def disabled(app: uiapp.App, data_id: str) -> bool:
    return app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
        "return el ? !!el.disabled : null;})()" % data_id) is True


def wait(app: uiapp.App, pred, timeout: float = 8.0) -> bool:
    return app.wait_until(pred, timeout=timeout)


def booted(app: uiapp.App) -> None:
    assert wait(app, lambda: bool(app.eval_js(
        "!!(window.JJS && JJS.state && JJS.state.snap)")), 20), "界面没起来（没有快照）"


def start(app: uiapp.App, **args) -> dict:
    """开一局（同一 seed + 同一参数 → 同一只票、同一段）。`price_limit=False` 让成交不被涨停挡。"""
    booted(app)
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert wait(app, lambda: app.snapshot()["phase"] == "idle", 8)
    app.eval_js("JJS.state.pinned = null")
    assert wait(app, lambda: app.eval_js("document.body.dataset.screen") == "home", 8)
    payload = {"cash": 100000, "span_days": 313, "hide_date": True, "hide_name": True,
               "random_pick": True, "price_limit": False}
    payload.update(args)
    app.command("train.start", payload)
    assert wait(app, lambda: app.eval_js("document.body.dataset.screen") == "live"
                and text_of(app, "status.price") not in ("—", ""), 15), "实战屏没出数字"
    return app.snapshot()


def close_box(app: uiapp.App) -> None:
    if app.eval_js("JJS.menu.orderPayload() !== null"):
        app.command("order.cancel", {})
        assert wait(app, lambda: not visible(app, "order.dialog"), 6)


def focus_body(app: uiapp.App) -> None:
    """按键之前把焦点挪回 body（用户按热键时焦点不在输入框里）。"""
    app.eval_js("(function(){var a=document.activeElement;"
                "if (a && a.tagName !== 'BODY' && a.blur) a.blur();})()")


def sent(app: uiapp.App, cmd: str) -> list[bool]:
    rows = app.eval_js("JSON.stringify(JJS.state.sent || [])")
    return [row.get("ok") for row in json.loads(rows) if row.get("cmd") == cmd]


def plan_qty_docs(cash: float, price: float, fraction: float,
                  rate: float = RATE, lot: int = LOT) -> int:
    """`docs/04` §2.2 的算量（照文档公式独立算一遍，不看实现）。"""
    budget = cash * fraction
    qty = int(budget / (price * (1 + rate)) // lot) * lot
    while qty > 0:
        amount = qty * price
        if amount + amount * rate <= budget:
            return qty
        qty -= lot
    return 0


# ---------------------------------------------------------------- 判据 1：四档键

@requires_lib
def test_each_gear_key_refreshes_the_estimate_with_a_hand_computed_number(app):
    """框里按 1/2/3/4：数量随档位重算，界面上的档位名与股数都跟手算一致。"""
    start(app)
    close_box(app)

    app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6), "点买入没弹下单框"
    app.fill("order.price", "%.2f" % PIN_PRICE)        # 价钉在 10.00 → 期望值可手算
    focus_body(app)                                    # 用户按热键时焦点不在输入框里

    cash = float(app.snapshot()["account"]["cash"])
    assert cash == pytest.approx(100000.0), "手算前提：现金 10 万"

    for key, fraction, label, expect in GEARS:
        app.press(key)
        assert wait(app, lambda: value_of(app, "order.qty") == str(expect), 8), \
            "按 %s（%s 档）：期望 %d 股，实际 %r（%s）" % (
                key, label, expect, value_of(app, "order.qty"), text_of(app, "order.max_qty"))
        assert int(value_of(app, "order.qty")) == plan_qty_docs(cash, PIN_PRICE, fraction)
        assert label in text_of(app, "order.max_qty"), text_of(app, "order.max_qty")
        assert str(expect) in text_of(app, "order.max_qty"), text_of(app, "order.max_qty")

    close_box(app)


# ---------------------------------------------------------------- 判据 2：框外还是播放速度

@requires_lib
def test_the_same_keys_outside_the_box_stay_playback_speed(app):
    """框关着时 `4`/`2`/`1` 切 4×/2×/1×；不碰数量、不发 `order.plan`。"""
    start(app)
    close_box(app)

    # 先在框里留一个数量记号：关框后按键不许动它
    app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6)
    app.fill("order.qty", "500")
    # 填完要等它真的落到框里（4 Hz 重画 + 预估迟到一拍都可能把这次输入盖回去），
    # 读一次就断言等于「测的是输入框」，不是在测渲染时序（docs/05 §6）。
    assert wait(app, lambda: value_of(app, "order.qty") == "500", 6), \
        "数量框没吃下 500：%r" % value_of(app, "order.qty")
    app.click("order.cancel")
    assert wait(app, lambda: not visible(app, "order.dialog"), 6)
    before = value_of(app, "order.qty")
    app.eval_js("JJS.state.sent.length = 0")
    focus_body(app)

    assert app.snapshot()["session"]["speed"] == 1
    for key, speed in (("4", 4), ("2", 2), ("1", 1)):
        app.press(key)
        assert wait(app, lambda: app.snapshot()["session"]["speed"] == speed, 6), \
            "框外按 %s：期望 %d× 播放，实际 %r" % (
                key, speed, app.snapshot()["session"]["speed"])

    assert sent(app, "order.plan") == [], "框外按键发了 order.plan（仓位抢走了播放键）"
    assert app.snapshot()["dialogs"]["plan"] is None, "框外按键算了一次仓位"
    assert value_of(app, "order.qty") == before, "框外按键改了数量"

    # `3` 在框外保持空闲：不发任何命令，速度也不动（不新占键）
    app.eval_js("JJS.state.sent.length = 0")
    app.press("3")
    app.wait_until(lambda: False, timeout=0.4)        # 给一次轮询的时间，别读早一拍
    assert sent(app, "order.plan") == [], "框外按 3 发了 order.plan"
    assert app.eval_js("(JJS.state.sent || []).length") == 0, \
        "框外按 3 发了命令：%r" % app.eval_js("JSON.stringify(JJS.state.sent || [])")
    assert app.snapshot()["session"]["speed"] == 1, "框外按 3 改了播放速度"


# ---------------------------------------------------------------- 判据 3：可卖 0

@requires_lib
def test_zero_sellable_greys_all_four_gears_and_shows_the_plan_reason(app):
    """今日买入 100 股（T+1 冻结）后点卖出：四档置灰，框里逐字写出 `plan.reason`。"""
    snap = start(app)
    close_box(app)
    price = round(float(snap["session"]["bar"]["close"]), 2)
    app.command("order.submit", {"side": "buy", "qty": 100, "price": price})
    assert wait(app, lambda: int(app.snapshot()["account"]["long"]["qty"]) == 100, 8)

    reason = "可卖 0 股：多头 100 股全是今日开仓（T+1 冻结，下一个交易日才能动）"
    app.click("order.sell")
    assert wait(app, lambda: visible(app, "order.dialog"), 6), "点卖出没弹下单框"
    assert wait(app, lambda: text_of(app, "order.plan_reason") == reason, 8), \
        "框里没写出原因：%r" % text_of(app, "order.plan_reason")
    assert app.snapshot()["dialogs"]["plan"]["reason"] == reason

    for key, fraction, label, _expect in GEARS:
        assert disabled(app, "order.frac." + key) is True, "%s 档没置灰" % label
    # 置灰的档位按键也吃不进：数量、预估都一动不动
    app.press("1")
    assert value_of(app, "order.qty") == "0", value_of(app, "order.qty")
    assert app.snapshot()["dialogs"]["plan"]["qty"] == 0

    close_box(app)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")

# -*- coding: utf-8 -*-
"""票 07 · 真窗口门：下单框与交易记录（真内核 + 真 headless Edge + 真资源库）。

判据（票面 5 条，逐条对应）：

1. 点 `order.buy/sell/short/cover` 或按 `B/M/X/C` → 框弹出来，**默认数量 = 内核算的
   最大可买/可卖**（`docs/04` §2.2 的算法，这里按文档公式独立算一遍）、**默认价 = 当前
   close**；价格可手改；
2. 校验的文案**显示在框里**（`order.error`），框不关、账不动；做空关闭与到期两条各自的
   文案（`docs/02` §9 / `docs/03` §11）；
3. `order.submit` 的价就是成交价：框里填多少就成交多少，账（现金/费用）与交易记录一致；
4. 交易记录页签按时间**倒序**列每一笔（时间/动作/价格/数量/金额/费用/理由），空态
   「暂无成交记录」；取消/关闭对话框（按钮/Esc/点框外）0 成交；
5. 键位与按钮走**同一条路径**：同一局重放两次，一次点按钮、一次按键，成交记录逐字段相同。

键盘走真 CDP 输入（`Input.dispatchKeyEvent`），鼠标走 `Input.dispatchMouseEvent`
（`uiapp.App.click` 也是真点击）—— 门要证明的是「用户按得动」。
"""
from __future__ import annotations

import json
import sys
import time

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

SEED = 20260101
#: 键 → (code, windowsVirtualKeyCode)
KEYS = {
    "b": ("KeyB", 66),
    "m": ("KeyM", 77),
    "x": ("KeyX", 88),
    "c": ("KeyC", 67),
    "h": ("KeyH", 72),
    "Escape": ("Escape", 27),
    "Enter": ("Enter", 13),
    "n": ("KeyN", 78),
}
RATE = 0.003
LOT = 100


# ---------------------------------------------------------------- 宿主助手

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-order")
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


def press(app: uiapp.App, key: str) -> None:
    """真键（CDP `Input.dispatchKeyEvent`）：keydown + keyup。"""
    code, vk = KEYS[key]
    down = {"type": "keyDown", "key": key, "code": code,
            "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    if len(key) == 1:
        down["text"] = key
        down["unmodifiedText"] = key
    app.cdp._send("Input.dispatchKeyEvent", down)
    app.cdp._send("Input.dispatchKeyEvent",
                  {"type": "keyUp", "key": key, "code": code,
                   "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk})


def type_into(app: uiapp.App, data_id: str, text: str) -> None:
    """改输入框的值：聚焦 → `Ctrl+A` 全选 → 插入（真键盘，不是 `value = ...`）。

    直接 `type_text` 是「在光标处插入」，改第二次就会变成 `1500`（用户是先全选再敲）。
    """
    sel = json.dumps('[data-id="%s"]' % data_id)
    app.eval_js("document.querySelector(%s).focus()" % sel)
    for kind in ("keyDown", "keyUp"):
        app.cdp._send("Input.dispatchKeyEvent", {
            "type": kind, "key": "a", "code": "KeyA", "modifiers": 2,
            "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65})
    app.cdp._send("Input.insertText", {"text": text})


def click_at(app: uiapp.App, x: float, y: float) -> None:
    for kind, buttons in (("mouseMoved", 0), ("mousePressed", 1), ("mouseReleased", 0)):
        app.cdp._send("Input.dispatchMouseEvent",
                      {"type": kind, "x": float(x), "y": float(y),
                       "button": "none" if kind == "mouseMoved" else "left",
                       "buttons": buttons, "clickCount": 1})


def wait(app: uiapp.App, pred, timeout: float = 8.0) -> bool:
    return app.wait_until(pred, timeout=timeout)


def booted(app: uiapp.App) -> None:
    assert wait(app, lambda: bool(app.eval_js(
        "!!(window.JJS && JJS.state && JJS.state.snap)")), 20), "界面没起来（没有快照）"


def start(app: uiapp.App, **args) -> dict:
    """开一局（同一 seed + 同一参数 → 同一只票、同一段；重放两次要用这一点）。

    `price_limit=False` 让「按收盘价成交」不会被涨停挡住（涨跌停口径归票 06，
    这里测的是下单框；真数据上偶尔有票停在涨停价，那会把用例变成碰运气）。
    """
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
    """保证下单框是关的（用例之间不串）。"""
    if app.eval_js("JJS.menu.orderPayload() !== null"):
        app.command("order.cancel", {})
        assert wait(app, lambda: not visible(app, "order.dialog"), 6)


def focus_body(app: uiapp.App) -> None:
    """按键之前把焦点挪回 body（对话框收起后浏览器一般已经这么做，这里只兜底）。"""
    app.eval_js("(function(){var a=document.activeElement;"
                "if (a && a.tagName !== 'BODY' && a.blur) a.blur();})()")


def max_qty_docs(cash: float, price: float, rate: float = RATE, lot: int = LOT) -> int:
    """`docs/04` §2.2 的最大可买量（照文档公式独立算，不看实现）。"""
    qty = int(cash / (price * (1 + rate)) // lot) * lot
    while qty > 0:
        amount = qty * price
        if amount + amount * rate <= cash:
            return qty
        qty -= lot
    return 0


def close_of(snap: dict) -> float:
    return round(float(snap["session"]["bar"]["close"]), 2)


def sent(app: uiapp.App, cmd: str) -> list[bool]:
    """界面最近发过的某条命令（`JJS.state.sent` 里那串 `{cmd, ok}`）。"""
    rows = app.eval_js("JSON.stringify(JJS.state.sent || [])")
    return [row.get("ok") for row in json.loads(rows) if row.get("cmd") == cmd]


def open_tools(app: uiapp.App) -> None:
    if not visible(app, "tools.window"):
        app.click("nav.tools")
    assert wait(app, lambda: visible(app, "tools.window"), 6), "工具窗没打开"
    app.click("tools.trade_history")
    assert wait(app, lambda: bool(app.eval_js(
        "(function(){var el=document.querySelector('.tools-pane[data-pane=\"trade_history\"]');"
        "return !!el && !el.hidden && el.offsetParent !== null;})()")), 6), "没切到交易记录页签"


def close_tools(app: uiapp.App) -> None:
    if visible(app, "tools.window"):
        app.click("tools.close")
        assert wait(app, lambda: not visible(app, "tools.window"), 6)


def history_rows(app: uiapp.App) -> list[list[str]]:
    """交易记录表的行（每个单元格的文本）。"""
    raw = app.eval_js(
        "JSON.stringify(Array.from(document.querySelectorAll("
        "'[data-role=\"trade_history\"] tbody tr')).map(function(tr){"
        "return Array.from(tr.children).map(function(td){return td.textContent;});}))")
    return json.loads(raw)


def history_headers(app: uiapp.App) -> list[str]:
    raw = app.eval_js(
        "JSON.stringify(Array.from(document.querySelectorAll("
        "'[data-role=\"trade_history\"] th')).map(function(th){return th.textContent;}))")
    return json.loads(raw)


# ---------------------------------------------------------------- 判据 1：默认值

@requires_lib
def test_buy_and_sell_boxes_default_to_max_qty_and_close_price(app):
    """买开：默认量 = 最大可买（文档公式）、默认价 = 当前收盘；卖平：默认量 = 可平量。"""
    snap = start(app)                                   # 现金 10 万
    close_box(app)
    price = close_of(snap)

    app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6), "点买入没弹下单框"
    assert int(value_of(app, "order.qty")) == max_qty_docs(100000.0, price)
    assert float(value_of(app, "order.price")) == pytest.approx(price)
    assert text_of(app, "order.title") == "下单 · 买入"
    # 票 10 起这一行是**档位预估**（开框默认「全仓」，数就是最大可买；`docs/08` S6）
    qty0 = int(value_of(app, "order.qty"))
    assert wait(app, lambda: text_of(app, "order.max_qty")
                == "全仓 · 预估 %d 股" % qty0, 4), text_of(app, "order.max_qty")
    assert text_of(app, "order.error") == ""
    close_box(app)

    # 买 1000 股 → 换一根 → 卖出的默认量就是可平量
    app.command("order.submit", {"side": "buy", "qty": 1000, "price": price})
    app.command("replay.next", {})
    assert wait(app, lambda: app.snapshot()["session"]["index"] == 1, 6)
    snap = app.snapshot()
    price2 = close_of(snap)

    app.click("order.sell")
    assert wait(app, lambda: visible(app, "order.dialog"), 6), "点卖出没弹下单框"
    assert int(value_of(app, "order.qty")) == 1000
    assert float(value_of(app, "order.price")) == pytest.approx(price2)
    assert text_of(app, "order.title") == "下单 · 卖出"
    close_box(app)


@requires_lib
def test_short_and_cover_boxes_default_to_what_the_kernel_allows(app):
    """开空默认量 = 最大可开空（同文档公式）；平空默认量 = 空头持仓。"""
    snap = start(app, allow_short=True)
    close_box(app)
    price = close_of(snap)

    app.click("order.short")
    assert wait(app, lambda: visible(app, "order.dialog"), 6), "点开空没弹下单框"
    assert int(value_of(app, "order.qty")) == max_qty_docs(100000.0, price)
    assert float(value_of(app, "order.price")) == pytest.approx(price)
    close_box(app)

    app.command("order.submit", {"side": "short", "qty": 1000, "price": price})
    app.command("replay.next", {})
    assert wait(app, lambda: app.snapshot()["session"]["index"] == 1, 6)

    app.click("order.cover")
    assert wait(app, lambda: visible(app, "order.dialog"), 6), "点平空没弹下单框"
    assert int(value_of(app, "order.qty")) == 1000
    assert text_of(app, "order.title") == "下单 · 平空"
    close_box(app)


@requires_lib
def test_the_price_can_be_edited_and_that_is_what_gets_filled(app):
    """价格可手改：改成 9.90 成交，成交价与记录都是 9.90。"""
    start(app)
    close_box(app)

    app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6)
    type_into(app, "order.qty", "1000")
    type_into(app, "order.price", "9.90")
    app.click("order.submit")

    assert wait(app, lambda: not visible(app, "order.dialog"), 8), "成交后框没关"
    trade = app.snapshot()["trades"][-1]
    assert trade["price"] == pytest.approx(9.90)
    assert trade["qty"] == 1000
    assert trade["amount"] == pytest.approx(9900.0)
    assert trade["fee_total"] == pytest.approx(29.7)


@requires_lib
def test_untouched_price_fills_at_the_raw_close(app):
    """价格不动就按 `bar.close` **原值**成交（框里只显示 2 位小数，口径照 v1 §2.1）。"""
    snap = start(app)
    close_box(app)
    close = float(snap["session"]["bar"]["close"])        # 资源库里是 float32，常带尾数

    app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6)
    assert value_of(app, "order.price") == ("%.2f" % close)
    app.click("order.submit")
    assert wait(app, lambda: not visible(app, "order.dialog"), 8)
    assert app.snapshot()["trades"][-1]["price"] == close, "没改价就该按原值成交"


# ---------------------------------------------------------------- 判据 3：账与记录一致

@requires_lib
def test_submit_books_the_trade_and_the_history_row_agrees(app):
    """一笔买开：框里填 1000 股 → 金额/费用/现金与交易记录行同一串数字。"""
    snap = start(app)
    close_box(app)
    price = close_of(snap)
    cash0 = float(app.snapshot()["account"]["cash"])
    assert cash0 == pytest.approx(100000.0)

    app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6)
    type_into(app, "order.qty", "1000")
    app.click("order.submit")
    assert wait(app, lambda: not visible(app, "order.dialog"), 8), "成交后框没关"

    got = app.snapshot()
    trade = got["trades"][-1]
    amount = 1000 * price
    fee = amount * RATE
    assert trade["price"] == pytest.approx(price)
    assert trade["amount"] == pytest.approx(amount)
    assert trade["fee_total"] == pytest.approx(fee)
    assert float(got["account"]["cash"]) == pytest.approx(cash0 - amount - fee)
    assert float(got["account"]["long"]["qty"]) == 1000

    open_tools(app)
    assert wait(app, lambda: history_rows(app) != [], 8), "交易记录里没有这一笔"
    # 票 10 增补（`docs/03` §6.1 登记 `data-id="trade.delete"`）：每行末尾多一列「操作」，
    # 里面是删这一笔的按钮；前 7 列的名字与顺序不变。
    assert history_headers(app) == ["时间", "动作", "价格", "数量", "金额", "费用", "理由", "操作"]
    assert app.eval_js(
        "document.querySelectorAll('[data-role=\"trade_history\"] "
        "[data-id=\"trade.delete\"][data-seq]').length") >= 1, "行上要有「删」"
    row = history_rows(app)[0]
    assert row[1] == "买开仓"
    assert float(row[2]) == pytest.approx(price)
    assert row[3] == "1000"
    assert float(row[4]) == pytest.approx(amount)
    assert float(row[5]) == pytest.approx(fee)
    assert row[0] != "—", "交易记录要能读出时间"
    close_tools(app)


# ---------------------------------------------------------------- 判据 2：校验文案在框里

@requires_lib
def test_bad_quantity_and_insufficient_cash_talk_inside_the_box(app):
    """数量不是整手 / <=0 / 资金不足：文案在框里，框不关、账不动。"""
    start(app, cash=1000)
    close_box(app)

    app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6)
    assert value_of(app, "order.qty") == "0", "1000 块买不起一整手，默认量该是 0"

    type_into(app, "order.qty", "150")
    app.click("order.submit")
    assert wait(app, lambda: "整数倍" in text_of(app, "order.error"), 8), \
        text_of(app, "order.error")
    assert visible(app, "order.dialog"), "被拒的单不许把框关掉"
    assert "100" in text_of(app, "order.error")

    type_into(app, "order.qty", "0")
    app.click("order.submit")
    assert wait(app, lambda: text_of(app, "order.error") == "数量必须大于0", 8), \
        text_of(app, "order.error")

    type_into(app, "order.qty", "1000")
    app.click("order.submit")
    assert wait(app, lambda: "可用资金不足" in text_of(app, "order.error"), 8), \
        text_of(app, "order.error")
    assert visible(app, "order.dialog")
    assert app.snapshot()["trades"] == [], "被拒的单不许留下成交"
    assert float(app.snapshot()["account"]["cash"]) == pytest.approx(1000.0)
    close_box(app)


@requires_lib
def test_short_off_removes_the_button_and_the_box_can_still_say_why(app):
    """做空关闭：开空/平空**整条移除**（docs/02 §9、票 06）；内核这一侧仍要能说清原因。"""
    start(app, allow_short=False)
    close_box(app)

    assert app.eval_js(
        "(()=>{const b=document.querySelector('[data-id=\"order.short\"]');"
        "return !b || b.hidden || getComputedStyle(b).display === 'none';})()") is True, \
        "做空关着，开空还在操作条上（期望整条移除，不是置灰）"

    # 按钮不在，路径改由命令直接戳：内核拒绝的那句话要落在一处（框里或提示条），别静默
    app.eval_js("JJS.menu.openOrder('short')")
    said = wait(app, lambda: ("允许做空" in text_of(app, "order.error"))
                or ("允许做空" in text_of(app, "toast.text")), 6)
    assert said, "做空关着，命令被拒却一句话都没说（order.error=%r / toast=%r）" % (
        text_of(app, "order.error"), text_of(app, "toast.text"))
    assert app.snapshot()["trades"] == []
    close_box(app)


@requires_lib
def test_expired_opening_shows_the_documented_sentence_in_the_box(app):
    """到期：点买入 → 框里写「训练跨度已走完，只能平仓；点「结束并结算」出结果」。"""
    snap = start(app, span_days=6)
    close_box(app)
    for _ in range(12):
        if app.snapshot()["session"]["expired"]:
            break
        app.command("replay.next", {})
    assert wait(app, lambda: app.snapshot()["session"]["expired"] is True, 8)

    app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6), "到期点买入该弹一次原因"
    assert wait(app, lambda: text_of(app, "order.error")
                == "训练跨度已走完，只能平仓；点「结束并结算」出结果", 6), \
        text_of(app, "order.error")
    assert app.eval_js("document.querySelector('[data-id=\"order.submit\"]').disabled") is True
    assert app.snapshot()["trades"] == []
    close_box(app)


# ---------------------------------------------------------------- 判据 4：取消不成交

@requires_lib
def test_cancel_escape_and_clicking_outside_all_leave_no_trade(app):
    start(app)
    close_box(app)
    for path in ("cancel", "escape", "outside"):
        app.click("order.buy")
        assert wait(app, lambda: visible(app, "order.dialog"), 6), path + "：框没弹出来"
        if path == "cancel":
            app.click("order.cancel")
        elif path == "escape":
            press(app, "Escape")
        else:
            click_at(app, 6, 6)                        # 卡片外（遮罩）= 关闭
        assert wait(app, lambda: not visible(app, "order.dialog"), 6), path + "：框关不掉"
        assert app.snapshot()["trades"] == [], path + "：取消却产生了成交"
        assert float(app.snapshot()["account"]["cash"]) == pytest.approx(100000.0)


# ---------------------------------------------------------------- 判据 5：键位 = 按钮

def _one_trade(app: uiapp.App, *, by_key: bool) -> dict:
    """同一局、同一只票、同一根 K 线，用两条路径各下一单，返回那一笔成交。"""
    snap = start(app)
    close_box(app)
    price = close_of(snap)
    if by_key:
        focus_body(app)
        press(app, "b")
    else:
        app.click("order.buy")
    assert wait(app, lambda: visible(app, "order.dialog"), 6), "框没弹出来"
    assert int(value_of(app, "order.qty")) == max_qty_docs(float(snap["account"]["cash"]), price)
    type_into(app, "order.qty", "1000")
    if by_key:
        focus_body(app)
        press(app, "Enter")
    else:
        app.click("order.submit")
    assert wait(app, lambda: not visible(app, "order.dialog"), 8), "框没关"
    assert wait(app, lambda: len(app.snapshot()["trades"]) == 1, 6), "没成交"
    return app.snapshot()["trades"][-1]


@requires_lib
def test_key_and_button_take_the_same_path(app):
    """`B` 与点「买入」：都发 `order.open`，产出的成交记录逐字段相同。"""
    app.eval_js("JJS.state.sent.length = 0")
    by_button = _one_trade(app, by_key=False)
    button_sent = sent(app, "order.open")

    app.eval_js("JJS.state.sent.length = 0")
    by_key = _one_trade(app, by_key=True)
    key_sent = sent(app, "order.open")

    assert button_sent == [True], button_sent
    assert key_sent == [True], key_sent
    assert by_key == by_button, (by_key, by_button)


@requires_lib
def test_h_sends_hold_and_never_opens_the_box(app):
    """`H` → `order.hold`：不弹框、不成交、现金不动。"""
    start(app)
    close_box(app)
    app.eval_js("JJS.state.sent.length = 0")
    focus_body(app)

    press(app, "h")

    assert wait(app, lambda: sent(app, "order.hold") == [True], 6), "H 没发 order.hold"
    assert not visible(app, "order.dialog"), "H 不该弹下单框"
    assert app.snapshot()["trades"] == []
    assert float(app.snapshot()["account"]["cash"]) == pytest.approx(100000.0)


# ---------------------------------------------------------------- 判据 4：记录倒序 + 空态

@requires_lib
def test_trade_history_is_empty_then_newest_first(app):
    start(app)                                     # 新的一局：0 成交
    close_box(app)
    open_tools(app)
    assert wait(app, lambda: visible(app, "tools.trade_history") or True, 4)
    assert text_of(app, "tools.trade_history") == "暂无成交记录"
    assert app.eval_js("document.querySelector('[data-test=\"tools.trade_history\"]').hidden") is False
    assert history_rows(app) == []
    close_tools(app)

    # 三笔：买 → 次日卖 → 再次日买（时间与动作都不一样，倒序一眼能看出来）
    for action in ("buy", "sell", "buy"):
        snap = app.snapshot()
        price = close_of(snap)
        qty = 1000 if action != "sell" else int(snap["account"]["long"]["qty"])
        app.command("order.submit", {"side": action, "qty": qty, "price": price})
        app.command("replay.next", {})
    assert wait(app, lambda: len(app.snapshot()["trades"]) == 3, 8), "三笔没落地"

    open_tools(app)
    assert wait(app, lambda: len(history_rows(app)) == 3, 8), history_rows(app)
    rows = history_rows(app)
    trades = app.snapshot()["trades"]
    assert [row[1] for row in rows] == [trades[2]["action"], trades[1]["action"],
                                        trades[0]["action"]]
    assert [row[0] for row in rows] == [trades[2]["time"], trades[1]["time"],
                                        trades[0]["time"]]
    assert trades[2]["time"] >= trades[1]["time"] >= trades[0]["time"]
    assert float(rows[0][4]) == pytest.approx(trades[2]["amount"])
    close_tools(app)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

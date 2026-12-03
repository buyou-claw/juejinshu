# -*- coding: utf-8 -*-
"""票 04 · 成交之后的屏幕反馈（真内核 + 真 headless Edge + 真资源库）。

票面判据（`.scratch/tablet-ux-2026-12-03/issues/04-成交反馈.md`）在这一条条对上：

1. 点「提交」后 **300 ms 内**提示条出现，文案含**方向与数量**（走已有的 `ui.toast` 通道，
   `csv.export` 那条路）；失败仍走框内 `order.error`，两条通道不混（失败那一半在
   `test_order_feedback_kernel.py`）；
2. 提示条 **6 s 后自收**（同一个元素，不是队列）；
3. 同一局第二笔**覆盖**第一笔：DOM 里只有一条提示条，文本换成第二笔、`ui.toast.seq` 递增；
4. 成交标记带 200 ms 入场类，**只播一次**（`animation-iteration-count: 1`）；
   `prefers-reduced-motion: reduce` 下**不动**（不挂类、`animation-name` 是 `none`）；
5. 持仓数量闪一下（`account.qty` 挂一次 `qty-flash`，颜色变一下再回来）；
6. 不震动（`navigator.vibrate` 一次都没被调用）、不弹窗（成交后 `dialogs.order` 是 `null`）。

计时都在**页面里**用 `performance.now()` 记：从点「提交」到提示条可见。放在 Python 侧量会把
CDP 的一次点击（3 个鼠标事件 + 命中层探测）算进 300 ms —— 那不是用户按下到看见的那段时间。
"""
from __future__ import annotations

import re

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

SEED = 20260110
CODE = "sh600004"
SPAN = 313
FEE_RATE = 0.003          # `docs/04` §2.1：费用 = 成交额 × 费率（v1 只有一个数）

TOAST_BOX = '[data-id="app.toast"]'
QTY_EL = '[data-test="account.qty"]'

#: 提示条的**形状**：`已买入 500 股 @ 37.16（费用 3.72，成交额 18,580.00）`。
#: 数字从界面上抓，再与内核那一笔的账逐个对（`docs/04` §9.1 的口径）。
TOAST_RE = re.compile(
    r"^已(买入|卖出|开空|平空) (\d+) 股 @ (\d+\.\d{2})"
    r"（费用 (\d+\.\d{2})，成交额 (\d{1,3}(?:,\d{3})*\.\d{2})）$")


# ---------------------------------------------------------------- 宿主夹具

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-order-feedback")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


# ---------------------------------------------------------------- 工具

def _js(app: uiapp.App, expr: str):
    return app.eval_js(expr)


def _home(app: uiapp.App) -> None:
    """回到首页（丢掉上一局），相位与屏幕都对齐。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=8), \
            "上一局没收干净"
    app.eval_js("JJS.state.pinned = null")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=8), \
        "没回到首页"


def _start(app: uiapp.App, *, allow_short: bool = True) -> None:
    _home(app)
    assert app.command("train.start", {
        "cash": 100000, "span_days": SPAN, "allow_short": allow_short,
        "hide_date": False, "hide_name": True, "random_pick": False,
        "symbol": CODE,
    }).get("ok") is True, "开局失败"
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=10), \
        "开局没切到实战屏"


def _open_order(app: uiapp.App, side: str = "buy", qty: int | None = None) -> dict:
    """点操作条开框（真点击）；`qty` 给了就改数量（真键盘，走 `order.qty` 的 input 事件）。"""
    app.click("order." + side)
    assert app.wait_until(
        lambda: app.eval_js(
            "(function(){var el=document.querySelector('[data-id=\"order.dialog\"]');"
            "return !!(el && !el.hidden);})()"), timeout=8), "点「%s」没把下单框弹出来" % side
    if qty is not None:
        app.eval_js("document.querySelector('[data-id=\"order.qty\"]').focus()")
        for kind in ("keyDown", "keyUp"):
            app.cdp._send("Input.dispatchKeyEvent", {
                "type": kind, "key": "a", "code": "KeyA", "modifiers": 2,
                "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65})
        app.cdp._send("Input.insertText", {"text": str(qty)})
    # 提交键读到的是框里这两格：等它们有值再读（开框到填默认值差一拍轮询）
    form = app.expect(
        lambda: app.eval_js(
            "(function(){var q=document.querySelector('[data-id=\"order.qty\"]');"
            "var p=document.querySelector('[data-id=\"order.price\"]');"
            "if (!q || !p) return null;"
            "return {qty:String(q.value == null ? '' : q.value),"
            "        price:String(p.value == null ? '' : p.value)};})()"),
        lambda got: bool(got and got.get("qty") and got.get("price")),
        timeout=8, what="下单框里的数量/价格")
    return form


#: 页面侧的「提示条 / 数量闪」读数：一次 eval 拿全（T5：分两次读会被重绘换掉）。
#:
#: * `t0` = 点「提交」那一刻（按钮上的捕获监听，比菜单的 handler 早）；
#: * `at` = 提示条第一次「非空且可见」那一刻；
#: * `hiddenAt` = 它自己收起来那一刻（6 s 定时器）。
#: `qtyCls` / `qtyAnim` 与 `at` 同一次读回 —— 数量闪只有几百毫秒，晚一拍就看不到了。
_FEEDBACK_JS = r"""
(function () {
  var fb = window.__jjsFeedback;
  var qty = document.querySelector('[data-test="account.qty"]');
  var cs = qty ? getComputedStyle(qty) : null;
  return {
    at: fb ? fb.at : null,
    hiddenAt: fb ? fb.hiddenAt : null,
    t0: fb ? fb.t0 : null,
    body: fb ? fb.body : '',
    boxes: document.querySelectorAll('[data-id="app.toast"]').length,
    texts: document.querySelectorAll('[data-test="toast.text"]').length,
    vibrate: window.__jjsVibrate | 0,
    qty: qty ? String(qty.textContent || '') : '',
    qtyCls: qty ? String(qty.className || '') : '',
    qtyAnim: cs ? String(cs.animationName) : ''
  };
})()
"""

#: 装观测器（每个用例一份；`__jjsFeedbackReset` 把三个时刻清零）。
_INSTALL_JS = r"""
(function () {
  var box = document.querySelector('[data-id="app.toast"]');
  var text = document.querySelector('[data-test="toast.text"]');
  var button = document.querySelector('[data-id="order.submit"]');
  if (!box || !text || !button) return 'missing';
  var fb = window.__jjsFeedback = {
    box: box, text: text, at: null, hiddenAt: null, t0: null, body: ''
  };
  window.__jjsVibrate = 0;
  try {
    if (navigator.vibrate) {
      navigator.vibrate = function () { window.__jjsVibrate += 1; return false; };
    }
  } catch (e) { /* 只读属性就算了：没有震动调用本来也读得到 0 */ }
  function read() { return String(text.textContent || ''); }
  function tick() {
    fb.body = read();
    if (fb.at === null && !box.hidden && fb.body.trim()) fb.at = performance.now();
    if (fb.at !== null && box.hidden && fb.hiddenAt === null) fb.hiddenAt = performance.now();
  }
  new MutationObserver(tick).observe(box, {
    subtree: true, childList: true, characterData: true, attributes: true
  });
  button.addEventListener('click', function () {
    if (fb.t0 === null) fb.t0 = performance.now();
  }, true);
  window.__jjsFeedbackReset = function () {
    fb.at = null; fb.hiddenAt = null; fb.t0 = null; fb.body = '';
  };
  tick();
  return 'ok';
})()
"""


def _install(app: uiapp.App) -> None:
    assert _js(app, _INSTALL_JS) == "ok", "页面里找不到提示条 / 提交键：夹具不对"
    _js(app, "window.__jjsFeedbackReset()")


def _feedback(app: uiapp.App) -> dict:
    return _js(app, _FEEDBACK_JS)


def _wait_toast(app: uiapp.App, timeout: float = 4.0) -> dict:
    """等提示条出现（一次 eval 拿全：时刻、文案、数量闪的类名）。"""
    return app.expect(lambda: _feedback(app),
                      lambda got: bool(got and got.get("at") is not None),
                      timeout=timeout, what="提交后提示条出现")


def _toast_text(app):
    return app.text("toast.text")


# ---------------------------------------------------------------- 判据 1+2：300 ms 内出现、6 s 自收

def test_fill_toast_shows_within_300ms_and_hides_after_six_seconds(app):
    _start(app)
    _open_order(app, "buy", qty=500)
    _install(app)

    app.click("order.submit")
    got = _wait_toast(app)

    # ① 300 ms 内（页面自己的时钟，从按下「提交」算起）
    elapsed_ms = float(got["at"]) - float(got["t0"])
    assert 0 <= elapsed_ms < 300, "提示条 %.0f ms 才出现（票面判据是 300 ms 内）" % elapsed_ms

    # ② 文案含方向与数量，且数字能和这一笔成交对上
    text = got["body"]
    match = TOAST_RE.match(text)
    assert match, "提示条文案不是「已买入 N 股 @ 价（费用 X，成交额 Y）」：%r" % text
    verb, qty, price, fee, amount = match.groups()
    assert verb == "买入", "买入那一笔的动词该是「买入」，实得 %r" % verb
    trade = app.snapshot()["trades"][-1]
    assert int(qty) == int(trade["qty"]), "提示里的数量 != 这一笔成交的数量"
    assert float(price) == pytest.approx(round(float(trade["price"]), 2), abs=1e-6)
    assert float(amount.replace(",", "")) == pytest.approx(
        round(float(trade["amount"]), 2), abs=1e-6)
    # 费用按 docs/04 §2.1 的算式独立算一遍（成交额 × 费率），不从实现反推
    assert float(fee) == pytest.approx(round(float(trade["amount"]) * FEE_RATE, 2), abs=1e-6)

    # ③ 数量闪一下（同一刻读回来：窗口只有几百毫秒）；闪的是数量那一格，不是整块面板
    assert got["qtyAnim"] == "qty-flash", \
        "成交后持仓数量没闪（animation-name=%r，class=%r）" % (got["qtyAnim"], got["qtyCls"])
    assert got["qty"] == "500", "数量那一格该是成交后的持仓 500，实得 %r" % got["qty"]
    assert app.wait_until(lambda: _feedback(app)["qtyAnim"] == "none", timeout=3), \
        "数量停在闪的状态里了（该变一下再回来）"

    # ④ 就一条提示条、不震动、不弹窗
    assert got["boxes"] == 1 and got["texts"] == 1, \
        "提示条不是一条：box=%r text=%r" % (got["boxes"], got["texts"])
    assert got["vibrate"] == 0, "提示条通道里出现了震动"
    assert app.snapshot()["dialogs"]["order"] is None, "成交后下单框还开着（现状该由内核收掉）"

    # ⑤ 6 s 后自收（页面里的定时器；容差 ±0.7 s）
    assert app.wait_until(lambda: _feedback(app)["hiddenAt"] is not None, timeout=9), \
        "9 s 内提示条自己没收"
    stayed = float(_feedback(app)["hiddenAt"]) - float(got["at"])
    assert 5500 <= stayed <= 7500, "提示条挂了 %.0f ms（票面是 6 s 自收）" % stayed
    assert app.wait_until(
        lambda: _js(app, "(document.querySelector('[data-id=\"app.toast\"]')||{}).hidden") is True,
        timeout=2), "读了 hiddenAt 还不够：元素本身要收起来"


# ---------------------------------------------------------------- 判据 3：第二笔覆盖第一笔

def test_second_fill_overwrites_the_first_toast(app):
    _start(app)
    _open_order(app, "buy", qty=500)
    _install(app)
    app.click("order.submit")
    first = _wait_toast(app)
    assert first["body"].startswith("已买入 500 股"), "第一笔的提示不对：%r" % first["body"]
    seq_first = int(app.snapshot()["ui"]["toast"]["seq"])

    _js(app, "window.__jjsFeedbackReset()")
    _open_order(app, "buy", qty=200)
    app.click("order.submit")
    second = _wait_toast(app)

    assert second["body"] != first["body"], "第二笔没有覆盖第一笔"
    assert "500 股" not in second["body"], "第二条提示里还带着第一笔的数量（叠出两条了）"
    assert second["body"].startswith("已买入 200 股"), "第二笔的提示不对：%r" % second["body"]
    assert second["boxes"] == 1 and second["texts"] == 1, \
        "提示条叠成了 %r 条（票面：不排队、不叠出两条）" % second["boxes"]
    seq_second = int(app.snapshot()["ui"]["toast"]["seq"])
    assert seq_second > seq_first, "内核的提示序号没往前走：%r → %r" % (seq_first, seq_second)
    # 覆盖的那一刻它必须是看得见的（不是「新的一条在队尾等」）
    assert app.wait_until(
        lambda: _js(app, "(document.querySelector('[data-id=\"app.toast\"]')||{}).hidden") is False,
        timeout=2), "第二笔的提示没显示出来"


# ---------------------------------------------------------------- 判据 4：标记入场，reduced-motion 不动

_MARKER_JS = r"""
(function (seq) {
  var el = document.querySelector('[data-id="chart.marker"][data-seq="' + seq + '"]');
  if (!el) return null;
  var cs = getComputedStyle(el);
  return {cls: String(el.className || ''), enter: el.getAttribute('data-enter'),
          anim: String(cs.animationName), dur: String(cs.animationDuration),
          iter: String(cs.animationIterationCount)};
})(%s)
"""


def _marker(app: uiapp.App, seq: int) -> dict | None:
    return _js(app, _MARKER_JS % int(seq))


def _wait_marker(app: uiapp.App, timeout: float = 5.0) -> dict:
    """等这一笔的标记画出来（`chart_index` 非空才有节点）。"""
    def read():
        last = app.snapshot().get("trades") or []
        return _marker(app, int(last[-1]["seq"])) if last else None
    return app.expect(read, lambda got: bool(got), timeout=timeout, what="成交标记")


def _reduced_motion(app: uiapp.App, on: bool) -> None:
    """CDP 模拟系统的「减少动态效果」开关，并等页面真的看见它。"""
    app.cdp._send("Emulation.setEmulatedMedia", {
        "features": [{"name": "prefers-reduced-motion", "value": "reduce"}] if on else []})
    want = "true" if on else "false"
    assert app.wait_until(
        lambda: _js(app, "String(window.matchMedia"
                    "('(prefers-reduced-motion: reduce)').matches)") == want, timeout=3), \
        "系统开关没生效（reduce=%s）" % on


def test_marker_enters_once_and_stays_still_under_reduced_motion(app):
    _start(app)
    _open_order(app, "buy", qty=100)
    _install(app)
    app.click("order.submit")
    _wait_toast(app)

    marker = _wait_marker(app)
    assert "marker-enter" in marker["cls"].split(), \
        "成交标记没带入场动画类（class=%r）" % marker["cls"]
    assert marker["enter"] == "1", "标记没记下「这一笔是刚成交的」"
    assert marker["anim"] == "marker-enter", "入场动画没挂上：animation-name=%r" % marker["anim"]
    assert marker["dur"] == "0.2s", "入场该是 200 ms：%r" % marker["dur"]
    assert marker["iter"] == "1", "入场只播一次（不循环）：iteration-count=%r" % marker["iter"]

    # 再画一帧（推进一根）也不重播：入场只跟「新成交」走，不跟重绘次数走
    seq = int(app.snapshot()["trades"][-1]["seq"])
    app.command("replay.next", {})
    assert app.wait_until(
        lambda: (lambda m: bool(m) and m["anim"] == "none")(_marker(app, seq)), timeout=5), \
        "推进一根之后标记又播了一次入场（票面：只做一次）"

    try:
        _reduced_motion(app, True)
        _js(app, "window.__jjsFeedbackReset()")
        _open_order(app, "buy", qty=100)
        app.click("order.submit")
        _wait_toast(app)
        still = _wait_marker(app)
        assert "marker-enter" not in still["cls"].split(), \
            "reduce 下还给标记挂了入场类：%r" % still["cls"]
        assert still["enter"] is None, "reduce 下不该记「刚成交要入场」"
        assert still["anim"] == "none", "reduce 下入场动画还在：animation-name=%r" % still["anim"]
    finally:
        _reduced_motion(app, False)

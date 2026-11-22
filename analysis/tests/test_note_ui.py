# -*- coding: utf-8 -*-
"""票 10 · 买卖点理由的**四态**（真内核 + 真 headless Edge + 真资源库）。

判据（票面 1，`docs/02` §7.2）：

| 态 | 表现 | 触发 |
|---|---|---|
| 折叠 | 三角（有理由时右上 5px 圆点） | 默认 |
| 展开 | 气泡显示理由 | 点标记 |
| 收起 | 回到折叠 | 再点标记 / 点空白 |
| 编辑 | 气泡里变输入框 + 保存/取消 | 双击（PC） |

断言的是**用户看得见的东西**：标记的 `data-collapsed` / `data-has-reason`、圆点是否
显示、气泡里的文字与输入框、`dialogs.note` 三个字段。口径/单源的内核侧断言在
`test_note_reason.py`，这里只验「点下去之后界面与快照都对得上」。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

EMPTY_LABEL = "添加理由"
PLACEHOLDER = "写一句为什么"
REASON = "回踩 20 日线支撑，量能缩到位"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-note")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260110,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


def _note(app: uiapp.App):
    return (app.snapshot().get("dialogs") or {}).get("note")


def _start(app: uiapp.App, span: int = 20) -> None:
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=8)
    app.eval_js("JJS.state.pinned = null")
    assert app.command("train.start", {"cash": 100000, "span_days": span,
                                       "allow_short": True, "hide_date": True,
                                       "hide_name": True, "random_pick": True}
                       ).get("ok") is True
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=10)


def _buy(app: uiapp.App) -> None:
    app.command("replay.next", {})
    price = app.snapshot()["session"]["bar"]["close"]
    res = app.command("order.submit", {"side": "buy", "qty": 100, "price": price})
    assert res.get("ok") is True, res
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-id=\"chart.marker\"]').length") == 1,
        timeout=8), "成交之后图上要出现一个买卖点标记"


def _marker(app: uiapp.App) -> dict:
    """标记的可见状态（一次 eval 原子取回，别分两次被下一轮快照盖掉）。"""
    return app.eval_js(
        "(function () { var el = document.querySelector('[data-id=\"chart.marker\"]');"
        " if (!el) return null; var dot = el.querySelector('.marker-dot');"
        " var cs = dot ? getComputedStyle(dot) : null;"
        " return {seq: el.getAttribute('data-seq'), side: el.getAttribute('data-side'),"
        "         collapsed: el.getAttribute('data-collapsed'),"
        "         hasReason: el.getAttribute('data-has-reason'),"
        "         dotShown: !!(cs && cs.display !== 'none'),"
        "         box: el.getBoundingClientRect().width > 0}; })()")


def _bubble(app: uiapp.App) -> dict:
    """气泡的可见状态（同一次 eval：文字 / 输入框 / 保存取消 / 位置）。"""
    return app.eval_js(
        "(function () { var b = document.querySelector('[data-id=\"note.bubble\"]');"
        " if (!b) return null; var text = b.querySelector('[data-test=\"note.reason\"]');"
        " var input = b.querySelector('[data-id=\"note.editor\"]');"
        " var save = b.querySelector('[data-id=\"note.save\"]');"
        " var box = b.getBoundingClientRect();"
        " return {hidden: b.hidden, editing: b.getAttribute('data-editing'),"
        "         text: text ? text.textContent : null, textHidden: text ? text.hidden : null,"
        "         inputHidden: input ? input.hidden : null,"
        "         inputDisabled: input ? input.disabled : null,"
        "         inputValue: input ? input.value : null,"
        "         saveShown: !!(save && save.offsetParent !== null),"
        "         width: Math.round(box.width),"
        "         top: box.top, bottom: box.bottom}; })()")


def _click_blank_chart(app: uiapp.App) -> None:
    """点图上的空白（不是标记、不是气泡）：真事件派发到 SVG 上。"""
    app.eval_js(
        "(function () { var svg = document.querySelector('svg.chart-svg');"
        " svg.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true,"
        " view: window, clientX: 60, clientY: 60})); })()")


def _double_click_marker(app: uiapp.App) -> None:
    app.eval_js(
        "(function () { var el = document.querySelector('[data-id=\"chart.marker\"]');"
        " el.dispatchEvent(new MouseEvent('dblclick', {bubbles: true, cancelable: true,"
        " view: window})); })()")


def _wait_editor(app: uiapp.App, timeout: float = 8.0) -> None:
    """等**输入框真的出现在屏幕上**（用户能敲字的那一态），不是只等内核字段变了。

    4 Hz 轮询下「内核已经是 editing」与「界面已把这一帧画出来」之间有一小段时差；
    直接 `type_text` 会撞上 CDP 的「找不到可见元素」。
    """
    assert app.wait_until(
        lambda: (_note(app) or {}).get("editing") is True
        and _bubble(app)["inputHidden"] is False, timeout=timeout), "输入框没出来"


def _click_marker_until(app: uiapp.App, done, tries: int = 3, per: float = 8.0) -> bool:
    """点标记，直到 `done()` 成真（最多 `tries` 次）。

    为什么重试：气泡展开后会压在标记上方，第二次点的落点可能被气泡或旁边一根 K 线吃掉
    —— 界面看起来「点了没收起」，其实是这一下没落到标记上（AGENTS T5 那类 4 Hz 时序）。
    用户也是再点一次；这里只把「再点一次」写进用例，判据仍是**折叠态本身**。
    """
    for _attempt in range(tries):
        try:
            app.click("chart.marker")
        except Exception:                      # noqa: BLE001 — 标记这一拍没画出来就再等一次
            app.wait_until(lambda: app.exists("chart.marker"), timeout=per)
            continue
        if app.wait_until(done, timeout=per):
            return True
    return False


# ---------------------------------------------------------------- 折叠（默认）

@requires_lib
def test_marker_starts_folded_without_a_dot(app):
    _start(app)
    _buy(app)
    marker = _marker(app)
    assert marker["seq"] == "1" and marker["side"] == "buy"
    assert marker["collapsed"] == "1", "默认折叠"
    assert marker["hasReason"] == "0" and marker["dotShown"] is False, "没理由就没有圆点"
    assert marker["box"] is True, "标记要真的画在图上（命中区 24px）"
    assert _bubble(app)["hidden"] is True, "默认不显示气泡"
    assert _note(app) is None


# ---------------------------------------------------------------- 展开 / 收起

@requires_lib
def test_single_click_opens_the_bubble_with_the_add_reason_label(app):
    _start(app)
    _buy(app)
    app.click("chart.marker")
    assert app.wait_until(lambda: _note(app) is not None, timeout=8), "单击没开出气泡"
    note = _note(app)
    assert note == {"seq": 1, "text": "", "editing": False}, "单击只展开，不进编辑"
    assert app.wait_until(lambda: _bubble(app)["hidden"] is False, timeout=8)
    bubble = _bubble(app)
    assert bubble["text"] == EMPTY_LABEL, "空理由点开显示「添加理由」"
    assert bubble["editing"] == "0"
    assert bubble["textHidden"] is False and bubble["inputHidden"] is True
    assert bubble["saveShown"] is False, "看的那一态不显示保存/取消"
    assert bubble["width"] == 188, "气泡宽 188（docs/02 §4）"
    assert _marker(app)["collapsed"] == "0", "开着的那一条是展开态"


@requires_lib
def test_clicking_the_same_marker_again_folds_it(app):
    _start(app)
    _buy(app)
    assert _click_marker_until(app, lambda: _note(app) is not None), "点标记没展开"
    assert _click_marker_until(app, lambda: _note(app) is None), "再点一次没收起"
    assert _bubble(app)["hidden"] is True
    assert _marker(app)["collapsed"] == "1"


@requires_lib
def test_clicking_blank_chart_folds_the_bubble(app):
    _start(app)
    _buy(app)
    assert _click_marker_until(app, lambda: _note(app) is not None), "点标记没展开"
    _click_blank_chart(app)
    assert app.wait_until(lambda: _note(app) is None, timeout=8), "点空白没收起"
    assert _bubble(app)["hidden"] is True


# ---------------------------------------------------------------- 编辑（双击）

@requires_lib
def test_double_click_enters_editing_with_placeholder_and_buttons(app):
    _start(app)
    _buy(app)
    _double_click_marker(app)
    _wait_editor(app)
    assert (_note(app) or {}).get("editing") is True, "双击没进编辑"
    bubble = _bubble(app)
    assert bubble["editing"] == "1"
    assert bubble["inputHidden"] is False and bubble["inputDisabled"] is False
    assert bubble["textHidden"] is True, "编辑态换输入框，不再同时显示文字"
    assert bubble["saveShown"] is True, "编辑态要有保存/取消"
    placeholder = app.eval_js(
        "document.querySelector('[data-id=\"note.editor\"]').getAttribute('placeholder')")
    assert placeholder == PLACEHOLDER, "占位文案逐字照 docs/02 §9"


@requires_lib
def test_saving_from_the_bubble_writes_the_marker_dot_and_folds(app):
    _start(app)
    _buy(app)
    _double_click_marker(app)
    _wait_editor(app)
    app.type_text("note.editor", REASON)
    app.click("note.save")
    assert app.wait_until(lambda: _note(app) is None, timeout=8), "保存后气泡要收起来"
    assert app.wait_until(
        lambda: app.snapshot()["trades"][0]["reason"] == REASON, timeout=8), \
        "理由要写进那笔成交"
    marker = _marker(app)
    assert marker["hasReason"] == "1" and marker["dotShown"] is True, "有理由 → 5px 圆点"
    assert marker["collapsed"] == "1"
    # 再点开：气泡里是刚写的那句（不是「添加理由」）
    assert _click_marker_until(
        app, lambda: (_bubble(app) or {}).get("text") == REASON), "再点开没看到刚写的理由"
    assert app.snapshot()["tools"]["journal"][0]["reason"] == REASON, "交易日志同源"


@requires_lib
def test_cancel_editing_keeps_the_old_reason(app):
    _start(app)
    _buy(app)
    app.command("note.save", {"seq": 1, "text": "原来那句"})
    assert app.wait_until(
        lambda: app.snapshot()["trades"][0]["reason"] == "原来那句", timeout=8)
    _double_click_marker(app)
    _wait_editor(app)
    app.type_text("note.editor", "改了一半又想算了")
    app.click("note.cancel")
    assert app.wait_until(
        lambda: (_note(app) or {}).get("editing") is False, timeout=8), "取消回到看的那一态"
    assert app.snapshot()["trades"][0]["reason"] == "原来那句", "取消不改理由"
    assert _bubble(app)["text"] == "原来那句"


@requires_lib
def test_escape_folds_the_bubble_instead_of_leaving_the_screen(app):
    _start(app)
    _buy(app)
    assert _click_marker_until(app, lambda: _note(app) is not None), "点标记没展开"
    # 等界面真的把这条快照画出来（Esc 的处理读的是界面手里那份快照）：
    assert app.wait_until(lambda: _bubble(app)["hidden"] is False, timeout=8)
    app.eval_js(
        "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape',"
        " bubbles: true, cancelable: true}))")
    assert app.wait_until(lambda: _note(app) is None, timeout=8), "Esc 该先收起气泡"
    assert app.eval_js("document.body.dataset.screen") == "live", "Esc 不该顺手退出实战屏"


# ---------------------------------------------------------------- 删除成交（界面可见）

@requires_lib
def test_deleting_the_trade_removes_its_marker_and_folds_the_bubble(app):
    _start(app)
    _buy(app)
    app.command("note.save", {"seq": 1, "text": "要删掉的一句"})
    assert _click_marker_until(app, lambda: _note(app) is not None), "点标记没展开"
    res = app.command("trade.delete", {"seq": 1})
    assert res.get("ok") is True, res
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-id=\"chart.marker\"]').length") == 0,
        timeout=8), "删掉成交后标记要消失"
    assert app.wait_until(lambda: _note(app) is None, timeout=8), "气泡一起收掉"
    assert app.snapshot()["trades"] == []


@requires_lib
def test_a_real_double_click_ends_in_editing_not_in_folded(app):
    """PC 上真的双击一次：`click → click → dblclick` 三连发，最终必须停在编辑态。

    （只发一条 `dblclick` 不够真：浏览器的双击是两个 click 加一个 dblclick，
    第二次 click 会命中「再点标记 = 收起」那条路 —— 这里把那一串按真实顺序走一遍。）
    """
    _start(app)
    _buy(app)
    app.eval_js(
        "(function () { var el = document.querySelector('[data-id=\"chart.marker\"]');"
        " el.dispatchEvent(new MouseEvent('click', {bubbles: true, view: window})); })()")
    assert app.wait_until(lambda: (_note(app) or {}).get("editing") is False, timeout=8), \
        "第一下单击只开气泡"
    app.eval_js(
        "(function () { var el = document.querySelector('[data-id=\"chart.marker\"]');"
        " el.dispatchEvent(new MouseEvent('click', {bubbles: true, view: window}));"
        " el.dispatchEvent(new MouseEvent('dblclick', {bubbles: true, view: window})); })()")
    assert app.wait_until(
        lambda: (_note(app) or {}).get("editing") is True, timeout=8), \
        "双击要停在编辑态（不能被第二下 click 的「收起」吃掉）"
    assert _bubble(app)["inputDisabled"] is False


@requires_lib
def test_delete_button_in_the_trade_history_removes_the_trade(app):
    """交易记录里每行的「删」（`data-id="trade.delete"` + `data-seq`）→ `trade.delete {seq}`。"""
    _start(app)
    _buy(app)
    app.command("replay.next", {})
    price = app.snapshot()["session"]["bar"]["close"]
    assert app.command("order.submit", {"side": "sell", "qty": 100,
                                        "price": price}).get("ok") is True
    app.command("note.save", {"seq": 2, "text": "这一句要跟着删掉"})
    app.click("nav.tools")
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-id=\"trade.delete\"]').length") == 2,
        timeout=8), "交易记录里每笔成交都要有一个「删」"
    app.eval_js(
        "(function () { var b = document.querySelector("
        "'[data-id=\"trade.delete\"][data-seq=\"2\"]'); b.click(); })()")
    assert app.wait_until(
        lambda: [row["seq"] for row in app.snapshot()["trades"]] == [1], timeout=8), \
        "点「删」之后那一笔要从成交里消失"
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-id=\"trade.delete\"]').length") == 1,
        timeout=8), "表里也只剩一行"
    assert all("这一句要跟着删掉" not in str(row.get("reason"))
               for row in app.snapshot()["tools"]["journal"]), "理由跟着消失"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

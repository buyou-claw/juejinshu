# -*- coding: utf-8 -*-
"""票 04 · 复盘批注写回的**界面一条**（真内核 + 真 headless Edge + 真资源库）。

判据（`docs/02` §7.5「能改什么」、`docs/03` §9、`adr/0011`）：

* 进复盘 → 双击买卖点写理由 → `review.exit` → 再点开同一条 → 气泡里有那段文字；
* 右键加一条标注（`menu.annotation` → `mark.editor` → `mark.save`）→ 退出重进 →
  图上标注还在（`chart.annotations` 与 SVG 都对得上）；
* 写盘失败（把写盘路径占住）→ 提示条里有「这次改动没存上」、输入框里刚敲的字还在、
  盘上原档 sha256 不变。

真值来源：快照 + 真 DOM（SVG 上的字、气泡里的字、提示条）+ 盘上的存档文件。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

REASON = "回看时补的：这里缩量回踩"
ANNOT = "这一段放量"
#: 写盘失败那句（`docs/02` §7.5 逐字；只断言前缀）
FAIL_PREFIX = "这次改动没存上"
#: 标注贴在第几根（复盘视口停在窗口第 1 根，取靠前的几根一定看得见）
ANNOT_INDEX = 4


# ---------------------------------------------------------------- 宿主动作

def _sel(data_id: str) -> str:
    return '[data-id="%s"]' % data_id


def _screen(app: uiapp.App) -> str:
    return str(app.eval_js("document.body.dataset.screen"))


def _visible(app: uiapp.App, data_id: str) -> bool:
    return bool(app.eval_js(
        "(function(){var el=document.querySelector(%s);"
        "if (!el || el.hidden) return false;"
        "var r=el.getBoundingClientRect();return r.width>1 && r.height>1;})()"
        % json.dumps(_sel(data_id))))


def _svg_text(app: uiapp.App) -> str:
    return str(app.eval_js("document.querySelector('svg.chart-svg').textContent") or "")


def _toast_text(app: uiapp.App) -> str:
    return str(app.eval_js(
        "(function(){var el=document.querySelector('[data-test=\"toast.text\"]');"
        "var bar=document.querySelector('[data-id=\"app.toast\"]');"
        "return (!el || !bar || bar.hidden) ? '' : el.textContent;})()") or "")


def _note(app: uiapp.App):
    return (app.snapshot().get("dialogs") or {}).get("note")


def _mute_toast(app: uiapp.App) -> None:
    """收掉底部提示条（`position: fixed` 会盖住存档行，点了等于没点）。"""
    app.eval_js("""
    (() => {
      const snap = JJS.state.snap || {};
      const toast = (snap.ui && snap.ui.toast) || {};
      if (toast.seq) JJS.state.toastSeq = Number(toast.seq);
      const el = document.querySelector('[data-id="app.toast"]');
      if (el) el.hidden = true;
      return true;
    })()
    """)


def _goto_home(app: uiapp.App) -> None:
    app.eval_js("JJS.state.pinned = null")
    if _screen(app) != "home":
        app.click("nav.home")
    assert app.wait_until(lambda: _screen(app) == "home", timeout=15), "回不了首页"
    _mute_toast(app)


def _to_idle(app: uiapp.App) -> None:
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=15)
    _goto_home(app)


def _start_training(app: uiapp.App, span: int = 90) -> None:
    res = app.command("train.start", {"cash": 100000, "span_days": span,
                                      "allow_short": True, "hide_date": True,
                                      "hide_name": True, "random_pick": True})
    assert res.get("ok") is True, res
    assert app.wait_until(lambda: app.snapshot()["phase"] == "training", timeout=20)
    assert app.wait_until(lambda: _screen(app) == "live", timeout=15), "开局后没到实战屏"


def _advance(app: uiapp.App, steps: int = 1) -> None:
    for _ in range(int(steps)):
        assert app.command("replay.next", {}).get("ok") is True


def _trade(app: uiapp.App, side: str, qty: int) -> None:
    price = float(app.snapshot()["session"]["bar"]["close"])
    assert app.command("order.submit",
                       {"side": side, "qty": qty, "price": price}).get("ok") is True


def _records_dir(app: uiapp.App) -> Path:
    return Path(app._root) / "records"                 # noqa: SLF001 — 门要看盘上的档


def _fingerprint(directory: Path) -> dict[str, str]:
    return {entry.name: hashlib.sha256(entry.read_bytes()).hexdigest()
            for entry in sorted(directory.iterdir()) if entry.is_file()}


def _detail(app: uiapp.App, number: int) -> dict:
    return json.loads((_records_dir(app) / ("jyRec%d.json" % number)).read_text("utf-8"))


def _row_selector(ident: str) -> str:
    return '[data-id="home.archive.row"][data-archive-id="%s"]' % ident


def _marker_selector(seq: int) -> str:
    return '[data-id="chart.marker"][data-seq="%d"]' % seq


def _open_review(app: uiapp.App, ident: str) -> dict:
    """首页点整行 → 复盘（`docs/02` §7.5 的入口）。"""
    _to_idle(app)
    assert app.wait_until(lambda: app.visible(_row_selector(ident)), timeout=20), \
        "首页没有这条存档的行：%s" % ident
    _mute_toast(app)
    app.click(_row_selector(ident))
    assert app.wait_until(lambda: app.snapshot()["phase"] == "reviewing", timeout=20), \
        "点存档行没进复盘（phase=%r）" % app.snapshot()["phase"]
    assert app.wait_until(lambda: _screen(app) == "live", timeout=20)
    return app.snapshot()


def _leave_review(app: uiapp.App) -> None:
    app.click("review.exit")
    assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=20), \
        "退出复盘没回 idle"
    assert app.wait_until(lambda: _screen(app) == "home", timeout=20)


def _double_click_marker(app: uiapp.App, seq: int = 1) -> None:
    """真的双击一次买卖点（`click → click → dblclick` 三连发，浏览器就是这么派的）。"""
    app.eval_js(
        "(function () { var el = document.querySelector(%s);"
        " el.dispatchEvent(new MouseEvent('click', {bubbles: true, view: window}));"
        " el.dispatchEvent(new MouseEvent('click', {bubbles: true, view: window}));"
        " el.dispatchEvent(new MouseEvent('dblclick', {bubbles: true, view: window})); })()"
        % json.dumps(_marker_selector(seq)))


def _sync_paint(app: uiapp.App) -> None:
    """等界面把**当前快照**的 bars 画出来（命中坐标来自上一次实际绘制）。"""
    bars = app.snapshot()["chart"]["bars"]
    assert app.wait_until(lambda: app.eval_js(
        "document.querySelector('svg.chart-svg').getAttribute('data-count')") == str(len(bars)),
        timeout=15), "界面还没画出快照里的 %d 根" % len(bars)


def _mouse(app: uiapp.App, kind: str, x: float, y: float, button: str = "left",
           buttons: int = 0, clicks: int = 1) -> None:
    app.cdp._send("Input.dispatchMouseEvent",                    # noqa: SLF001 — 真输入
                  {"type": kind, "x": float(x), "y": float(y), "button": button,
                   "buttons": buttons, "clickCount": clicks})


def _click_chart(app: uiapp.App, index: int, price: float) -> None:
    _sync_paint(app)
    x = app.eval_js("JJS.chart.barX(%d)" % index)
    y = app.eval_js("JJS.chart.yOf(%f)" % float(price))
    assert x is not None and y is not None, "算不出这一根的坐标"
    _mouse(app, "mouseMoved", x, y, "none", 0)
    _mouse(app, "mousePressed", x, y, "left", 1)
    _mouse(app, "mouseReleased", x, y, "left", 0)


def _right_click_chart(app: uiapp.App) -> None:
    _sync_paint(app)
    x = app.eval_js("JJS.chart.barX(%d)" % (len(app.snapshot()["chart"]["bars"]) // 2))
    y = app.eval_js("JJS.chart.yOf(%f)" % float(app.snapshot()["chart"]["bars"][-1]["c"]))
    assert x is not None and y is not None
    _mouse(app, "mouseMoved", x, y, "none", 0)
    _mouse(app, "mousePressed", x, y, "right", 2)
    _mouse(app, "mouseReleased", x, y, "right", 0)
    assert app.wait_until(lambda: _visible(app, "chart.menu"), timeout=8), "右键没打开菜单"


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-review-persist-ui")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=30)
        yield instance


@pytest.fixture(scope="module")
def archive_id(app):
    """一档两笔（都没理由）的快照档：B1。"""
    _to_idle(app)
    _start_training(app, span=90)
    _advance(app, 30)
    _trade(app, "buy", 1000)
    _advance(app, 15)                        # 两个买卖点拉开距离：真点击不会命中旁边那个
    _trade(app, "sell", 1000)
    _advance(app, 1)
    assert app.command("archive.save", {}).get("ok") is True
    rows = app.snapshot()["home"]["archives"]
    assert rows, "写完存档首页没有行"
    ident = max(rows, key=lambda row: int(row["number"]))["id"]
    _to_idle(app)
    return ident


# ---------------------------------------------------------------- 1 理由

@requires_lib
def test_reason_typed_in_review_survives_exit_and_reentry(app, archive_id):
    """双击买卖点写理由 → 退出 → 再点开同一条，气泡里就是那段文字。"""
    number = int(archive_id[1:])
    got = _open_review(app, archive_id)
    assert [row["reason"] for row in got["trades"]] == ["", ""], \
        "这一档本来没有理由（判据要有意义）"
    assert app.wait_until(
        lambda: app.eval_js("document.querySelectorAll('[data-id=\"chart.marker\"]').length") >= 2,
        timeout=20), "复盘里没有买卖点标记"

    _double_click_marker(app, 1)
    assert app.wait_until(lambda: (_note(app) or {}).get("editing") is True, timeout=15), \
        "双击买卖点没进编辑态"
    assert app.wait_until(lambda: _visible(app, "note.editor"), timeout=15), "输入框没出来"
    app.type_text("note.editor", REASON)
    app.click("note.save")
    assert app.wait_until(
        lambda: [row["reason"] for row in app.snapshot()["trades"]][0] == REASON,
        timeout=15), "理由没写进那笔成交"
    assert _detail(app, number)["trades"][0]["reason"] == REASON, "理由没写回这一条存档"

    _leave_review(app)
    _open_review(app, archive_id)
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-id=\"chart.marker\"]').length") >= 2,
        timeout=20)
    app.click(_marker_selector(1))
    assert app.wait_until(lambda: _visible(app, "note.bubble"), timeout=15), "点标记没开气泡"
    assert (app.snapshot()["dialogs"]["note"] or {}).get("seq") == 1, \
        "点到的是另一条买卖点（%r）" % (app.snapshot()["dialogs"]["note"],)
    assert app.wait_until(
        lambda: app.eval_js(
            "(function(){var el=document.querySelector('[data-test=\"note.reason\"]');"
            "return el ? el.textContent : '';})()") == REASON, timeout=15), \
        "重进之后气泡里不是刚写的那段文字"


# ---------------------------------------------------------------- 2 标注

@requires_lib
def test_annotation_added_from_the_menu_is_still_on_the_chart_after_reentry(app, archive_id):
    """右键加标注 → 退出 → 重进，图上那根 K 线上还有这段字。"""
    number = int(archive_id[1:])
    _open_review(app, archive_id)
    assert app.wait_until(
        lambda: app.eval_js("document.querySelectorAll('[data-id=\"chart.marker\"]').length") >= 2,
        timeout=20)
    bars = app.snapshot()["chart"]["bars"]
    price = float(bars[ANNOT_INDEX]["c"])

    _right_click_chart(app)
    app.click("menu.annotation")
    assert app.wait_until(lambda: _visible(app, "mark.hint"), timeout=8), "没进标注选点态"
    _click_chart(app, ANNOT_INDEX, price)
    assert app.wait_until(lambda: _visible(app, "mark.editor.panel"), timeout=8), \
        "点 K 线后没浮出输入框"
    app.type_text("mark.editor", ANNOT)
    app.click("mark.save")

    assert app.wait_until(
        lambda: any(row["index"] == ANNOT_INDEX and row["text"] == ANNOT
                    for row in app.snapshot()["chart"]["annotations"]), timeout=15), \
        "标注没进快照：" + json.dumps(app.snapshot()["chart"]["annotations"])
    assert app.wait_until(lambda: ANNOT in _svg_text(app), timeout=15), "图上没画出标注"
    assert [(int(row["index"]), str(row["text"]))
            for row in _detail(app, number).get("annotations") or ()] == \
        [(ANNOT_INDEX, ANNOT)], "标注没写回这一条存档"

    _leave_review(app)
    _open_review(app, archive_id)
    assert app.wait_until(
        lambda: any(row["index"] == ANNOT_INDEX and row["text"] == ANNOT
                    for row in app.snapshot()["chart"]["annotations"]), timeout=15), \
        "重进之后标注不在原来那根"
    assert app.wait_until(lambda: ANNOT in _svg_text(app), timeout=15), "重进之后图上没有那段字"


# ---------------------------------------------------------------- 3 写盘失败

@requires_lib
def test_a_failed_write_says_so_and_keeps_the_typed_text(app, archive_id):
    """写盘失败：提示条给中文、输入框里刚敲的字还在、盘上原档一个字节不变。"""
    number = int(archive_id[1:])
    _open_review(app, archive_id)
    assert app.wait_until(
        lambda: app.eval_js("document.querySelectorAll('[data-id=\"chart.marker\"]').length") >= 2,
        timeout=20)
    before = _fingerprint(_records_dir(app))
    typed = "这句存不上"
    blocker = _records_dir(app) / ("jyRec%d.json.tmp" % number)
    blocker.mkdir()
    try:
        _double_click_marker(app, 2)
        assert app.wait_until(lambda: (_note(app) or {}).get("editing") is True, timeout=15)
        assert app.wait_until(lambda: _visible(app, "note.editor"), timeout=15)
        app.type_text("note.editor", typed)
        app.click("note.save")

        assert app.wait_until(lambda: FAIL_PREFIX in _toast_text(app), timeout=15), \
            "写盘失败没有中文提示（提示条：%r）" % _toast_text(app)
        snap = app.snapshot()
        assert (snap["dialogs"]["note"] or {}).get("editing") is True, "界面把气泡收了"
        assert app.value("note.editor") == typed, "界面把用户刚敲的字清空了"
        assert [row["reason"] for row in snap["trades"]][1] == "", "内存里的理由变了"
        assert _fingerprint(_records_dir(app)) == before, "写失败却动了盘上的档"
    finally:
        if blocker.is_dir():
            blocker.rmdir()

    # 占位撤掉之后同一次保存就成
    app.click("note.save")
    assert app.wait_until(
        lambda: _detail(app, number)["trades"][1]["reason"] == typed, timeout=15), \
        "占位撤掉之后还是没写上"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

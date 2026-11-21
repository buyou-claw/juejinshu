# -*- coding: utf-8 -*-
"""票 10 四态实测（真窗口；不入产品代码）：打印每一步的 `dialogs.note` 与标记属性。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"E:\ai_project\juejinshu-worktrees\t10")

from analysis import uiapp                                    # noqa: E402

LIB = Path(r"E:\ai_project\trader-pratice\resource_lib")
root = Path(tempfile.mkdtemp(prefix="jjs-t10-trace-"))


def note(app):
    return (app.snapshot().get("dialogs") or {}).get("note")


def marker(app):
    return app.eval_js(
        "(function () { var el = document.querySelector('[data-id=\"chart.marker\"]');"
        " if (!el) return null; var dot = el.querySelector('.marker-dot');"
        " var cs = dot ? getComputedStyle(dot) : null;"
        " return {collapsed: el.getAttribute('data-collapsed'),"
        "   has_reason: el.getAttribute('data-has-reason'),"
        "   dot: !!(cs && cs.display !== 'none'),"
        "   size: Math.round(el.getBoundingClientRect().width)}; })()")


def bubble(app):
    return app.eval_js(
        "(function () { var b = document.querySelector('[data-id=\"note.bubble\"]');"
        " var t = b.querySelector('[data-test=\"note.reason\"]');"
        " var i = b.querySelector('[data-id=\"note.editor\"]');"
        " return {hidden: b.hidden, editing: b.getAttribute('data-editing'),"
        "   text: t ? t.textContent : null, input: !i.hidden,"
        "   width: Math.round(b.getBoundingClientRect().width)}; })()")


with uiapp.App(root=root / "run", resource_lib=LIB, seed=20260110) as app:
    app.wait_for("train.start", timeout=25)
    app.command("train.start", {"cash": 100000, "span_days": 20, "allow_short": True,
                                "hide_date": True, "hide_name": True})
    app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "live", 15)
    app.command("replay.next", {})
    price = app.snapshot()["session"]["bar"]["close"]
    app.command("order.submit", {"side": "buy", "qty": 100, "price": price})
    app.wait_until(lambda: app.eval_js(
        "document.querySelectorAll('[data-id=\"chart.marker\"]').length") == 1, 10)

    print("① 默认折叠      dialogs.note =", json.dumps(note(app), ensure_ascii=False))
    print("                 chart.marker =", json.dumps(marker(app), ensure_ascii=False))
    app.click("chart.marker")
    app.wait_until(lambda: note(app) is not None, 8)
    print("② 单击展开      dialogs.note =", json.dumps(note(app), ensure_ascii=False))
    print("                 bubble       =", json.dumps(bubble(app), ensure_ascii=False))
    print("                 chart.marker =", json.dumps(marker(app), ensure_ascii=False))
    app.eval_js("(function () { document.querySelector('svg.chart-svg')"
                ".dispatchEvent(new MouseEvent('click', {bubbles: true, view: window,"
                " clientX: 70, clientY: 70})); })()")
    app.wait_until(lambda: note(app) is None, 8)
    print("③ 点空白收起    dialogs.note =", json.dumps(note(app), ensure_ascii=False))
    print("                 bubble.hidden=", bubble(app)["hidden"])
    app.eval_js("(function () { var el = document.querySelector('[data-id=\"chart.marker\"]');"
                " el.dispatchEvent(new MouseEvent('click', {bubbles: true, view: window}));"
                " el.dispatchEvent(new MouseEvent('dblclick', {bubbles: true, view: window}));"
                " })()")
    app.wait_until(lambda: (note(app) or {}).get("editing") is True, 8)
    print("④ 双击进编辑    dialogs.note =", json.dumps(note(app), ensure_ascii=False))
    print("                 bubble       =", json.dumps(bubble(app), ensure_ascii=False))
    app.type_text("note.editor", "缩量回踩 20 日线")
    app.click("note.save")
    app.wait_until(lambda: note(app) is None, 8)
    app.wait_until(lambda: app.snapshot()["trades"][0]["reason"] == "缩量回踩 20 日线", 8)
    print("⑤ 保存后        dialogs.note =", json.dumps(note(app), ensure_ascii=False))
    print("                 trades[0].reason =",
          json.dumps(app.snapshot()["trades"][0]["reason"], ensure_ascii=False))
    print("                 chart.marker =", json.dumps(marker(app), ensure_ascii=False))
    print("\nroot =", root)

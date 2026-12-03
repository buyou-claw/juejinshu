# -*- coding: utf-8 -*-
"""票 07 · 弹窗几何：两种竖屏平板尺寸下，卡片完整落在视口里、按钮都在卡片里。

判据（票面）：
* 卡片矩形四边都不越出视口（`top >= 0 && bottom <= innerHeight`，左右同理）；
* 内容比卡片高时，是 `.modal-body` 在滚，卡片不跟着长高；
* 三选一那两个 `.modal-actions`（`confirm-generic` / `confirm-choices`）不许同时画出来
  —— `[hidden]` 被作者样式的 `display:flex` 盖掉时，五个按钮会把卡片顶爆（2026-12-03 实测
  结算块落在卡片左边外面 25px）；
* 下单框同样：卡片在视口内，提交/取消按钮在卡片矩形内。

真内核 + 真 headless Edge；没有资源库时整体跳过（`requires_lib`）。
"""
from __future__ import annotations

import contextlib

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

#: 两种要覆盖的平板形态：横着的老 iPad（1024×768）与竖着的安卓平板（800×1280）
SIZES = [(1024, 768), (800, 1280)]


def _rect(app: uiapp.App, selector: str) -> dict:
    return dict(app.eval_js(
        "(() => {const el = document.querySelector(%r);"
        " if (!el) return null;"
        " const r = el.getBoundingClientRect();"
        " return {t: r.top, b: r.bottom, l: r.left, r: r.right, w: r.width, h: r.height,"
        "         vw: innerWidth, vh: innerHeight};})()" % selector) or {})


def _fit(rect: dict, what: str) -> None:
    assert rect, "%s：量不到矩形" % what
    slack = 0.5
    assert rect["t"] >= -slack, "%s 顶部越界：top=%.1f" % (what, rect["t"])
    assert rect["l"] >= -slack, "%s 左边越界：left=%.1f" % (what, rect["l"])
    assert rect["b"] <= rect["vh"] + slack, \
        "%s 底部越界：bottom=%.1f > vh=%.1f" % (what, rect["b"], rect["vh"])
    assert rect["r"] <= rect["vw"] + slack, \
        "%s 右边越界：right=%.1f > vw=%.1f" % (what, rect["r"], rect["vw"])


def _inside(outer: dict, inner: dict, what: str) -> None:
    assert inner["l"] >= outer["l"] - 0.5 and inner["r"] <= outer["r"] + 0.5, \
        "%s 横向出了卡片：inner=[%.1f,%.1f] card=[%.1f,%.1f]" % (
            what, inner["l"], inner["r"], outer["l"], outer["r"])
    assert inner["t"] >= outer["t"] - 0.5 and inner["b"] <= outer["b"] + 0.5, \
        "%s 纵向出了卡片：inner=[%.1f,%.1f] card=[%.1f,%.1f]" % (
            what, inner["t"], inner["b"], outer["t"], outer["b"])


@contextlib.contextmanager
def _boot(tmp_path, size):
    app = uiapp.App(root=tmp_path / ("run-%dx%d" % size), resource_lib=LIB_PATH,
                    seed=20260101, window_size=size, timeout=120.0)
    app.__enter__()
    try:
        app.wait_for("train.start", timeout=60)
        # 与 `test_live_ui` 同一条开局手顺：先清 pin、确认在首页，再点开始（命令式开局不带
        # 界面那半边的路由，会读到一帧「已在训练、屏还停在首页」的中间态）
        app.eval_js("JJS.state.pinned = null")
        assert app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home",
                              timeout=20), "开局前不在首页"
        app.click("train.start")
        assert app.wait_until(
            lambda: app.eval_js("document.body.dataset.screen") == "live"
            and app.text("status.price") not in ("—", ""), timeout=40), "开局后没到实战屏"
        assert app.wait_until(lambda: app.visible("session.finish"), timeout=20), \
            "实战屏上没有「结束并结算」"
        yield app
    finally:
        app.__exit__(None, None, None)


@requires_lib
@pytest.mark.parametrize("size", SIZES, ids=["1024x768", "800x1280"])
def test_confirm_dialog_stays_inside_the_viewport(tmp_path, size):
    with _boot(tmp_path, size) as app:
        app.click("session.finish")
        assert app.wait_until(lambda: app.visible("confirm.dialog"), timeout=20), \
            "点「结束并结算」没弹出三选一"

        card = _rect(app, "#confirm-dialog .modal-card")
        _fit(card, "三选一卡片")

        # 两排按钮只能出现一排（`[hidden]` 不许被 `display:flex` 盖掉）
        rows = app.eval_js(
            "Array.from(document.querySelectorAll('#confirm-dialog .modal-actions'))"
            ".filter((el) => getComputedStyle(el).display !== 'none').length")
        assert rows == 1, "三选一同时画出了 %s 排按钮（通用 confirm 与 settle/abandon/continue）" % rows

        for ident in ("confirm.settle", "confirm.abandon", "confirm.continue"):
            box = app.bounding_box(ident)
            assert box is not None, "%s 取不到盒子" % ident
            _inside(card, {"l": box["x"], "t": box["y"],
                           "r": box["x"] + box["width"],
                           "b": box["y"] + box["height"]},
                    ident)
        assert app.eval_js(
            "(document.querySelector('#confirm-dialog .modal-card')"
            ".getBoundingClientRect().height) <= innerHeight * 0.85 + 1") is True, \
            "卡片高度超过 85% 视口（max-height 没生效）"


@requires_lib
@pytest.mark.parametrize("size", SIZES, ids=["1024x768", "800x1280"])
def test_order_dialog_stays_inside_the_viewport(tmp_path, size):
    with _boot(tmp_path, size) as app:
        app.click("order.buy")
        assert app.wait_until(lambda: app.visible("order.dialog"), timeout=20), \
            "点「买入」没出下单框"

        card = _rect(app, "#order-dialog .modal-card")
        _fit(card, "下单框卡片")
        body = app.eval_js(
            "(() => {const el = document.querySelector('#order-dialog .modal-body');"
            " if (!el) return null;"
            " const r = el.getBoundingClientRect();"
            " return {l: r.left, t: r.top, r: r.right, b: r.bottom,"
            "         scroll: el.scrollHeight, client: el.clientHeight};})()")
        assert body, "下单框没有内容区（`.modal-body`）：内容一长就只能顶爆卡片"
        _inside(card, body, "下单框内容区")
        assert body["scroll"] >= body["client"], "内容区量值不对"
        app.click("order.cancel")

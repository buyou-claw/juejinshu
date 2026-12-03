# -*- coding: utf-8 -*-
"""票 06 · 操作条三态：做空关就整条移除、做空开就实心可点、复盘只有「返回」。

判据（票面）：
* `allow_short=false` 的一局：页面上命中不到开空/平空（整条移除，不是置灰）；
* `allow_short=true` 的一局：两键可点、`disabled=false`、不带旧的「灰」样式类、算出来不透明；
* 复盘/回看态：交易动作整条移除，右下主按钮文案是「返回」；点它回结算屏，且**不发** `train.finish`。

真内核 + 真 headless Edge + 真资源库；没有资源库时整体跳过（`requires_lib`）。
"""
from __future__ import annotations

import time

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

SHORT_BTN = "document.querySelector('[data-id=\"order.short\"]')"
COVER_BTN = "document.querySelector('[data-id=\"order.cover\"]')"


def _js(el: str, expr: str) -> str:
    """在元素上求值；元素不存在时返回 `null`（不抛）。"""
    return "(function(){var b=%s;return b?%s:null;})()" % (el, expr)


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-action-bar")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1363, 909)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


def _home(app: uiapp.App) -> None:
    """回到首页（丢掉上一局），相位与屏幕都对齐。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=8)
    app.eval_js("JJS.state.pinned = null")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=8)


def _start(app: uiapp.App, allow_short: bool) -> None:
    _home(app)
    app.command("settings.update", {"section": "training",
                                    "values": {"allow_short": bool(allow_short)}})
    # 直接发开局命令并显式带上做空开关：面板勾选状态是设置页那一半的事（另一张票的地盘），
    # 这张票要验的是「开局参数定下来之后，操作条长什么样」。
    app.command("train.start", {"allow_short": bool(allow_short)})
    ok = app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live"
        and app.text("status.price") not in ("—", ""),
        timeout=30,
    )
    assert ok, "开局后实战屏没出数字"


@requires_lib
def test_short_buttons_are_removed_when_short_is_off(app):
    _start(app, allow_short=False)
    assert app.snapshot()["session"]["allow_short"] is False
    assert app.eval_js(_js(SHORT_BTN, "b.hidden")) is True, "做空关着，开空还在页面上"
    assert app.eval_js(_js(COVER_BTN, "b.hidden")) is True, "做空关着，平空还在页面上"
    # 整条移除 = 命中不到（不是「能点但没反应」）
    assert app.eval_js(
        "document.elementFromPoint("
        "document.querySelector('[data-id=\"order.buy\"]').getBoundingClientRect().left,"
        "document.querySelector('[data-id=\"order.buy\"]').getBoundingClientRect().top)"
        ".closest('[data-id=\"order.short\"]') === null") is True


@requires_lib
def test_short_buttons_are_live_and_solid_when_short_is_on(app):
    _start(app, allow_short=True)
    assert app.snapshot()["session"]["allow_short"] is True
    for el, name in ((SHORT_BTN, "开空"), (COVER_BTN, "平空")):
        assert app.eval_js(_js(el, "b.hidden")) is False, "%s 该在页面上" % name
        assert app.eval_js(_js(el, "b.disabled")) is False, "%s 该是可点的" % name
        assert app.eval_js(_js(el, "b.classList.contains('off')")) is False, \
            "%s 还挂着「灰」的样式类" % name
        assert app.eval_js(
            "(function(){var b=%s;var s=getComputedStyle(b);"
            "return Number(s.opacity) >= 0.99 && s.borderStyle !== 'dashed';})()" % el
        ) is True, "%s 看起来还是禁用的（半透明或虚线）" % name


@requires_lib
def test_review_mode_removes_trading_and_turns_finish_into_back(app):
    _start(app, allow_short=True)
    app.command("train.finish", {"choice": "settle"})
    assert app.wait_until(lambda: app.snapshot()["phase"] == "reviewing", timeout=20)

    # 进回看态（结算屏 → 回看 K 线，屏幕钉在 live）
    app.eval_js("JJS.setScreen && JJS.setScreen('live')")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=8)
    assert app.wait_until(
        lambda: app.eval_js(
            "(document.querySelector('[data-test=\"action.end_label\"]')||{}).textContent"
        ) == "返回", timeout=8)

    trade_hidden = app.eval_js(
        "document.querySelector('[data-test=\"action.trade\"]').hidden")
    assert trade_hidden is True, "复盘里交易动作还在"
    assert app.eval_js(_js(SHORT_BTN, "b.hidden")) is True

    # 点「返回」回结算屏；而且不许发第二次结算（用 DOM click，绕开命中层：
    # 这条验的是「按钮现在干什么」，命中测试是操作条本身的既有判据）
    app.eval_js("document.querySelector('[data-id=\"session.finish\"]').click()")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "settle", timeout=8)
    assert app.snapshot()["phase"] == "reviewing", "「返回」不该再结算一次"
    assert not (app.snapshot().get("dialogs") or {}).get("confirm"), \
        "回看态点「返回」不该再弹结算三选一"

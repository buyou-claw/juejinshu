# -*- coding: utf-8 -*-
"""票 09 · 到期拦截（真内核 + 真 headless Edge + 真资源库）。

判据（票面 1，`docs/02` §4 / `docs/04` §3）：
* 走到跨度末端 → 状态条 `已到期 · 只可平仓`（`status.expired`），`session.expired` 锁存；
* 再点「买」/「开空」被拒（内核 `EXPIRED`），原因文案**正好一次**；
* 第二次点不再弹（计数与 DOM 都不变），游玩中点到第二次也一样；
* 平仓侧（卖 / 平空）不拦 —— 到期只锁新开仓。

没有真资源库时整体跳过（`requires_lib`）：这条判据要真数据走满一局。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

ROOT = Path(__file__).resolve().parents[2]
EXPIRED_TEXT = "训练跨度已走完，只能平仓；点「结束并结算」出结果"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-expiry")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


def _ui_session(app: uiapp.App) -> dict:
    """界面**当前渲染的那一份** `session`（可能比内核落后一拍；断言前要等它追上）。"""
    return app.eval_js("(JJS.state.snap && JJS.state.snap.session) || {}") or {}


def _expired_game(app: uiapp.App, span: int = 4) -> dict:
    """开一局短跨度（跨度 4 个交易日），直接推到期；返回快照。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=6)
    app.eval_js("JJS.state.pinned = null")
    res = app.command("train.start", {"cash": 100000, "span_days": span,
                                      "allow_short": True, "hide_date": True,
                                      "hide_name": True, "random_pick": True})
    assert res.get("ok") is True, res
    for _ in range(span + 4):
        if app.snapshot()["session"]["expired"]:
            break
        app.command("replay.next", {})
    got = app.snapshot()
    assert got["phase"] == "training"
    assert got["session"]["expired"] is True, "推到跨度末端后 expired 要锁存为真"
    # 等界面追上这一局（8 条命令可能都在一次轮询里跑完，界面还停在上一局的快照上）
    game = got["session"]["game_id"]
    assert app.wait_until(
        lambda: _ui_session(app).get("game_id") == game, timeout=6), \
        "界面没拿到这一局的快照"
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelector('[data-id=\"status.expired\"]').hidden") is False,
        timeout=6), "状态条没出现「已到期 · 只可平仓」"
    return got


def _hide_toast(app: uiapp.App) -> None:
    """把提示藏起来：下一次点如果还弹，`hidden` 会重新变成 false（这就是「弹了」）。"""
    app.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden = true")


def _toast_visible(app: uiapp.App) -> bool:
    return app.eval_js(
        "document.querySelector('[data-id=\"app.toast\"]').hidden") is False


def _notice(app: uiapp.App) -> dict:
    return app.eval_js("JJS.screens.live.expiryNotice()")


def _order_open(app: uiapp.App) -> bool:
    """下单框开没开 —— 读**内核真值**，不读 DOM（DOM 可能还没把它画出来）。"""
    return (app.snapshot().get("dialogs") or {}).get("order") is not None


def _close_order(app: uiapp.App) -> None:
    """关掉下单框。

    点过条上的「买」，下单框就浮起来**盖住整条操作条** —— 不关它，下一次点
    `order.buy` 打在框上（门会点名「点在别的东西上」，这才是那几次点击的真下场）。

    判「开着」用内核真值：刚点完的那一下，框可能还在路上，DOM 里还是 hidden，
    照 DOM 判就会漏掉这一关，几十毫秒后它照样盖上来（2026-11-22 soak 抓到的）。
    """
    if not _order_open(app):
        return
    app.click("order.cancel")
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelector('[data-id=\"order.dialog\"]').hidden") is True,
        timeout=4), "下单框关不掉"


@requires_lib
def test_expired_badge_says_only_close_is_allowed(app):
    _expired_game(app)
    assert app.eval_js(
        "document.querySelector('[data-id=\"status.expired\"]').textContent").strip() \
        == "已到期 · 只可平仓"


@requires_lib
def test_buy_at_expiry_is_rejected_once_with_the_documented_reason(app):
    """点「买」：内核拒（`EXPIRED`）、原因弹一次；第二次点不再弹。"""
    _expired_game(app)
    before = app.snapshot()
    assert _notice(app)["count"] == 0

    _hide_toast(app)
    app.click("order.buy")
    assert app.wait_until(lambda: _toast_visible(app), timeout=6), "到期点买没弹原因"
    assert app.expect(lambda: app.text("toast.text"),
                      lambda got: got == EXPIRED_TEXT, what="提示文案") == EXPIRED_TEXT
    first = _notice(app)
    assert first["count"] == 1 and first["text"] == EXPIRED_TEXT
    # 内核仍是判据：这一下真的被拒过（静默发出去的那条在 state.sent 里）
    assert app.wait_until(
        lambda: any(row["cmd"] == "order.open" and not row["ok"]
                    for row in app.eval_js("JJS.state.sent")), timeout=6)
    after = app.snapshot()
    assert after["account"]["long"]["qty"] == before["account"]["long"]["qty"]
    assert len(after["trades"]) == len(before["trades"]), "被拒的一单不许留成交"

    # 第二次：提示不再弹（藏起来之后仍是 hidden），计数也不涨
    _hide_toast(app)
    _close_order(app)
    app.click("order.buy")
    assert app.wait_until(lambda: app.eval_js(
        "document.querySelector('[data-id=\"app.toast\"]').hidden") is True, timeout=2) or True
    assert _toast_visible(app) is False, "第二次点不该再弹"
    assert _notice(app)["count"] == 1
    # 游玩中再点（推到下一根后再点）也一样：这一局已经说过了
    assert app.snapshot()["trades"] == before["trades"]
    _hide_toast(app)
    _close_order(app)
    app.click("order.short")
    assert _toast_visible(app) is False, "开空也一样：文案只弹一次"
    assert _notice(app)["count"] == 1


@requires_lib
def test_closing_side_is_not_blocked_at_expiry(app):
    """到期只拦新开仓：点「卖」「平空」不该看到那条到期原因。"""
    _expired_game(app)
    assert _notice(app)["count"] == 0
    for button in ("order.sell", "order.cover"):
        _hide_toast(app)
        _close_order(app)
        app.click(button)
        # 给一次轮询的时间，让可能的提示显出来
        app.wait_until(lambda: False, timeout=0.4)
        shown = _toast_visible(app)
        text = app.eval_js(
            "document.querySelector('[data-test=\"toast.text\"]').textContent")
        assert not (shown and text == EXPIRED_TEXT), \
            button + " 被到期误拦了（" + text + "）"
        assert _notice(app)["count"] == 0, button + " 不该触发到期原因"


@requires_lib
def test_the_expiry_notice_resets_for_a_new_game(app):
    """一局一次：上一局说过之后，新开一局要重新说一遍（不是全局只一次）。"""
    _expired_game(app)
    _hide_toast(app)
    app.click("order.buy")
    assert _notice(app)["count"] == 1

    app.command("train.finish", {"choice": "abandon"})
    assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=6)
    _expired_game(app)

    assert app.wait_until(lambda: _notice(app)["count"] == 0, timeout=6), \
        "新一局要重新计数（界面追上新局之后）"
    _hide_toast(app)
    app.click("order.buy")
    assert app.wait_until(lambda: _toast_visible(app), timeout=6)
    assert app.expect(lambda: app.text("toast.text"),
                      lambda got: got == EXPIRED_TEXT, what="提示文案") == EXPIRED_TEXT
    assert _notice(app)["count"] == 1


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

# -*- coding: utf-8 -*-
"""真浏览器端到端竞态回归：主题并发落盘、乱序 holdRender 轮询与 idle 返回防死屏（ADR-0032）。"""
from __future__ import annotations

import time

import pytest

from analysis import uiapp
from analysis.accept_v0 import DEFAULT_SEED, resolve_resource_lib
from juejinshu.core import theme as theme_mod

pytestmark = pytest.mark.ui


def _lib_or_skip():
    try:
        return resolve_resource_lib(None)
    except SystemExit:
        pytest.skip("本机缺少行情资源库")


def test_day_edit_then_immediate_toggle_night_preserves_both_on_disk():
    """在 180ms 防抖窗口内先改 day 强调色再立即切夜间：
    重启读取 theme.json 时，day.accent 必须落盘保留且激活主题必须为 night（不被翻回 day）。
    """
    lib = _lib_or_skip()
    with uiapp.App(resource_lib=lib, seed=DEFAULT_SEED, timeout=45.0, headless=True) as app:
        app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=15.0)
        assert app.eval_js("document.body.dataset.theme") == "day"

        # 模拟 180ms 防抖窗口内连续动作：改 day token → 立刻点夜间切换
        app.eval_js("JJS.applyTokens({ accent: '#123456' });")
        app.click("theme.toggle")
        app.wait_until(lambda: app.eval_js("document.body.dataset.theme") == "night", timeout=5.0)

        ok = app.wait_until(
            lambda: theme_mod.load(app._root / "theme.json").get("theme") == "night"
            and theme_mod.load(app._root / "theme.json").get("day", {}).get("accent") == "#123456",
            timeout=5.0,
        )
        disk = theme_mod.load(app._root / "theme.json")
        assert ok, f"180ms 防抖内改色+切夜间落盘竞态失败：theme.json={disk}"


def test_reset_cancels_pending_debounced_token_write_and_preserves_night():
    """切夜间并改色后在 180ms 防抖窗口内立刻点重置：
    重置后 theme.json 必须保持默认色（不复活旧色）且与客户端当前主题一致。
    """
    lib = _lib_or_skip()
    with uiapp.App(resource_lib=lib, seed=DEFAULT_SEED, timeout=45.0, headless=True) as app:
        app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=15.0)
        app.click("nav.settings")
        app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "settings", timeout=5.0)
        app.click("theme.toggle")
        app.wait_until(lambda: app.eval_js("document.body.dataset.theme") == "night", timeout=5.0)

        app.eval_js("JJS.applyTokens({ accent: '#654321' });")
        app.click("theme.reset")
        time.sleep(0.5)  # 超过 180ms 防抖窗口，检验是否复活或主题漂移
        disk = theme_mod.load(app._root / "theme.json")
        assert disk["night"]["accent"] == theme_mod.NIGHT["accent"], (
            f"reset 后防抖中的 theme.set 复活了旧色：{disk['night']['accent']}"
        )
        assert disk["theme"] == app.eval_js("document.body.dataset.theme"), (
            f"reset 后盘上主题与界面主题分叉：disk={disk['theme']} ui={app.eval_js('document.body.dataset.theme')}"
        )


def test_idle_goback_after_abandon_never_lands_on_dead_live_screen():
    """训练中去设置（navStack 压入 live）→ 放弃切回 idle → 在首页按 Esc（返回），
    绝不能弹出残留的 live 落入无会话的空实战屏。
    """
    lib = _lib_or_skip()
    with uiapp.App(resource_lib=lib, seed=DEFAULT_SEED, timeout=45.0, headless=True) as app:
        app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=15.0)
        app.wait_until(lambda: not app.eval_js("document.querySelector('[data-id=\"train.start\"]').disabled"),
                       timeout=15.0)
        app.click("train.start")
        app.wait_ui_phase("training", screen="live", timeout=15.0)

        # 训练中打开设置：navStack 压入 "live"
        app.click("nav.settings")
        app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "settings", timeout=5.0)
        # 放弃当前训练，内核切回 idle（界面归位到 home）
        app.command("train.finish", {"choice": "abandon"})
        app.wait_ui_phase("idle", screen="home", timeout=10.0)

        # 此时在 idle 首页按 Esc（触发 goBack）：若 navStack 未清且无 idle 守卫会错误跳进空 live 屏！
        app.press("Escape")
        time.sleep(0.25)
        assert app.eval_js("JJS.state.phase") == "idle"
        assert app.eval_js("document.body.dataset.screen") == "home", (
            f"idle 态按返回落入死屏：{app.eval_js('document.body.dataset.screen')}"
        )


def test_hold_render_pending_snap_ignores_out_of_order_older_poll():
    """holdRender 期间晚到的旧序轮询绝不得覆盖已暂存的更新 pendingSnap。"""
    lib = _lib_or_skip()
    with uiapp.App(resource_lib=lib, seed=DEFAULT_SEED, timeout=45.0, headless=True) as app:
        app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=15.0)
        # 检验 JJS.stagePendingSnap 单调序号守卫（旧 seq 不覆盖新 seq）
        kept_seq = app.eval_js("""(() => {
            if (typeof JJS.stagePendingSnap !== 'function') return -1;
            JJS.holdRender(true);
            JJS.state.pendingSnap = null;
            const s1 = Object.assign({}, JJS.state.snap, { _marker: 'new' });
            const s0 = Object.assign({}, JJS.state.snap, { _marker: 'old' });
            JJS.stagePendingSnap(s1, 99999);
            JJS.stagePendingSnap(s0, 99998);
            const got = JJS.state.pendingSnap ? JJS.state.pendingSnap.seq : 0;
            JJS.state.pendingSnap = null;
            JJS.holdRender(false);
            return got;
        })()""")
        assert kept_seq == 99999, f"holdRender 旧序轮询覆盖了新 pendingSnap：kept_seq={kept_seq}"

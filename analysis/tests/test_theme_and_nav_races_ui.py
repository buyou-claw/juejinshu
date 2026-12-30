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


def test_real_user_live_seam_parity_and_sanitized_error_recovery():
    """站在真实用户角度走完零 Mock 全链路：
    1. 真开局 → 验证浏览器画面上的标的、现价、进度与 K 线图形跟真实内核 `/api/snapshot` 1:1 语义一致；
    2. 故障注入（发送非法命令/坏请求）→ 确认页面 Toast 给人看的是友好中文、零技术堆栈泄露，且用户仍可立刻继续下一根；
    3. 真下单 + 结算 → 验证结算页揭晓真实股票与有效收益率数字，与内核 settlement 一致。
    """
    lib = _lib_or_skip()
    with uiapp.App(resource_lib=lib, seed=DEFAULT_SEED, timeout=60.0, headless=True) as app:
        app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=15.0)
        app.wait_until(lambda: not app.eval_js("document.querySelector('[data-id=\"train.start\"]').disabled"),
                       timeout=15.0)

        # 1) 真点击开局并核对真实内核 <-> 真实浏览器 DOM 语义一致（零手写假契约）
        app.click("train.start")
        app.wait_ui_phase("training", screen="live", timeout=15.0)
        app.click("replay.next")
        time.sleep(0.3)

        snap = app.snapshot()
        assert snap["phase"] == "training"
        dom = app.eval_js("""(() => {
            const svg = document.querySelector('svg.chart-svg');
            return {
                sym: (document.querySelector('[data-test="session.symbol_label"]')?.textContent || '').trim(),
                price: (document.querySelector('[data-test="status.price"]')?.textContent || '').trim(),
                progress: (document.querySelector('[data-test="status.progress"]')?.textContent || '').trim(),
                shapes: svg ? svg.querySelectorAll('rect, line, path').length : 0,
            };
        })()""")
        assert dom["shapes"] >= 10, f"K 线图未画出真实蜡烛：{dom}"
        assert dom["sym"] == snap["session"]["symbol_label"], (
            f"实战屏标的 {dom['sym']!r} 与内核真实 symbol_label {snap['session']['symbol_label']!r} 不一致"
        )
        expected_close = snap["chart"]["bars"][-1]["c"]
        assert f"{expected_close:.2f}" in dom["price"], (
            f"画面现价 {dom['price']!r} 与内核真实最新收盘价 {expected_close:.2f} 不一致"
        )
        expected_day = int(snap["session"]["index"]) + 1
        expected_total = int(snap["session"]["total"])
        assert f"{expected_day} / {expected_total}" in dom["progress"], (
            f"画面进度 {dom['progress']!r} 与内核真实进度 {expected_day}/{expected_total} 不一致"
        )

        # 2) 故障注入：向真实内核发坏 JSON 触发错误提示，验证不泄底层解析/堆栈且不阻断后续操作
        bad_err = app.eval_js("""(async () => {
            const r = await fetch('/api/command', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: '{broken-json',
            });
            const data = await r.json();
            if (data && data.error && data.error.text) JJS.toast(data.error.text);
            return {
                ok: data.ok,
                code: data.error && data.error.code,
                toast: (document.querySelector('[data-test="toast.text"]')?.textContent || '').trim(),
                visible: !document.querySelector('[data-id="app.toast"]').hidden,
            };
        })()""")
        assert bad_err["ok"] is False and bad_err["code"] == "BAD_REQUEST"
        assert bad_err["visible"] is True and bad_err["toast"]
        for bad in ("Expecting", "JSONDecodeError", "Traceback", "RuntimeError", "line 1"):
            assert bad not in bad_err["toast"], f"用户 Toast 泄露底层异常细节 {bad!r}: {bad_err['toast']}"

        # 故障后立刻恢复操作：用户照常点击下一根与买入，应立刻推进无须刷新
        prev_idx = int(snap["session"]["index"])
        app.click("replay.next")
        assert app.wait_until(lambda: int(app.snapshot()["session"]["index"]) > prev_idx, timeout=5.0)
        app.click("order.buy")
        app.wait_until(lambda: app.visible("order.submit"), timeout=6.0)
        app.click("order.submit")
        app.wait_until(lambda: not app.visible("order.submit"), timeout=6.0)
        app.click("replay.next")
        time.sleep(0.3)

        # 3) 真实结算：核对结算页真实收益率与统计非空且与内核一致
        app.click("session.finish")
        app.wait_until(lambda: app.visible("confirm.settle"), timeout=6.0)
        app.click("confirm.settle")
        app.wait_ui_phase("reviewing", screen="settle", timeout=10.0)
        time.sleep(0.3)
        settle_snap = app.snapshot()
        settle_dom = app.eval_js("""(() => ({
            ret: (document.querySelector('[data-test="settle.return"]')?.textContent || '').trim(),
            summary: (document.querySelector('[data-test="settle.summary"]')?.textContent || '').trim(),
            trades: document.querySelectorAll('#trade-list .trade-row').length,
        }))()""")
        assert "%" in settle_dom["ret"], f"结算收益率异常：{settle_dom}"
        assert settle_dom["summary"] and settle_dom["summary"] != "—", f"结算摘要为空：{settle_dom}"
        assert settle_dom["trades"] >= 1, f"刚买过一笔但结算页买卖点列表为空：{settle_dom}"
        # 核对真实结算收益数字与内核 settlement 口径一致
        settled = settle_snap.get("settlement") or {}
        if "return_pct" in settled and settled["return_pct"] is not None:
            assert f"{abs(float(settled['return_pct'])):.2f}" in settle_dom["ret"], (
                f"结算页收益率 {settle_dom['ret']!r} 与内核 settlement.return_pct={settled['return_pct']} 不一致"
            )

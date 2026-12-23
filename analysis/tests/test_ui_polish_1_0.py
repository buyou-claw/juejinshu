# -*- coding: utf-8 -*-
"""1.0.0 体验打磨 UI 验收（`adr/0028`）：圆角/设置返回/大盘对比面板与视口锚定/微距放大镜/黄金分割编辑/竖屏触控。"""
from __future__ import annotations

import pytest

from analysis import uiapp
from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

TOUCH_ENV = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}
SEED = 20260101


@pytest.fixture(scope="module")
def touch_app(tmp_path_factory):
    root = tmp_path_factory.mktemp("ui-polish-touch")
    with uiapp.App(root=root, resource_lib=LIB_PATH, env=TOUCH_ENV,
                   window_size=(1363, 909), seed=SEED) as app:
        app.command("train.start", {"cash": 100000, "span_days": 120})
        app.wait_until(lambda: app.eval_js("JJS.state.phase") == "training", timeout=30)
        app.wait_until(lambda: (app.bounding_box("chart.canvas") or {}).get("width", 0) > 100, timeout=20)
        yield app


def test_button_radius_is_resolved_non_zero(touch_app):
    """`--r-ctl` / `--r-mark` 已挪进主题块：按钮圆角真实生效（不再是 0px 直角）。"""
    rad = touch_app.eval_js("""(function(){
      var b = document.querySelector('[data-id="nav.settings"]');
      return parseFloat(getComputedStyle(b).borderRadius) || 0;
    })()""")
    assert rad >= 8.0, "按钮圆角失效：%r" % (rad,)


def test_settings_back_during_training_does_not_open_finish_confirm(touch_app):
    """训练中点「设置」→ 点「返回」：只回实战屏，不误弹「结束这一局？」确认框（`adr/0028`）。"""
    touch_app.click("nav.settings")
    touch_app.wait_until(lambda: touch_app.eval_js("document.body.dataset.screen") == "settings", timeout=10)
    # 触屏下设置页页签与行内按钮全部 ≥48px
    for selector in ('[data-id="settings.tab.data"]', '[data-id="settings.data.pack_import"]',
                     '[data-id="settings.field.allow_short"]'):
        touch_app.eval_js("document.querySelector(%r).click()" % selector)
    touch_app.click("settings.tab.data")
    box_tab = touch_app.bounding_box("settings.tab.data")
    box_btn = touch_app.bounding_box("settings.data.pack_import")
    assert box_tab["height"] >= 48 - 0.6, box_tab
    assert box_btn["height"] >= 48 - 0.6, box_btn

    touch_app.click("nav.back")
    touch_app.wait_until(lambda: touch_app.eval_js("document.body.dataset.screen") == "live", timeout=10)
    touch_app.settle(0.4)
    dlg = touch_app.eval_js("""(function(){
      var el = document.querySelector('[data-id="confirm.dialog"]');
      return el ? !el.hidden : false;
    })()""")
    assert dlg is False, "从设置返回实战屏不该弹出「结束这一局？」"


def test_overlay_panel_switches_indexes_anchors_and_never_clips_chart(touch_app):
    """工具条「对比 ▾」：切换指数 / 视口起点与开局固定对齐 / 超额 α 读数 / 缩放不裁出主图（`adr/0028`）。"""
    touch_app.click("chart.overlay.menu")
    touch_app.wait_until(lambda: touch_app.eval_js(
        "!(document.querySelector('[data-id=\"chart.overlay.panel\"]').hidden)"), timeout=8)

    touch_app.click("chart.overlay.index.sz399300")
    touch_app.wait_until(lambda: (touch_app.snapshot()["chart"].get("overlay") or {}).get("index") == "sz399300",
                         timeout=12)
    touch_app.wait_until(lambda: touch_app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"overlay\"] path').length") == 1, timeout=10)

    # 缩小再放大到近端窗口：对照线应按可视窗口重新锚定，且所有点留在主图 price pane 内
    touch_app.command("chart.zoom", {"visible": 45})
    touch_app.wait_until(lambda: touch_app.snapshot()["chart"]["zoom"]["visible"] == 45, timeout=10)
    bounds = touch_app.eval_js("""(function(){
      var g = JJS.chart.geometry();
      var p = document.querySelector('svg.chart-svg [data-role="overlay"] path');
      var r = p.getBBox();
      return { y0: r.y, y1: r.y + r.height, top: g.padT, bot: g.padT + g.priceH,
               stats: JJS.chart.overlayStats(), alpha: (document.querySelector('[data-test="chart.overlay_alpha"]') || {}).textContent };
    })()""")
    assert bounds["y0"] >= bounds["top"] - 2.0, bounds
    assert bounds["y1"] <= bounds["bot"] + 2.0, bounds
    assert bounds["stats"] and bounds["stats"]["anchorMode"] == "viewport"
    assert "超额 α" in (bounds["alpha"] or ""), bounds["alpha"]

    touch_app.click("chart.overlay.anchor")
    touch_app.wait_until(lambda: touch_app.eval_js("JJS.chart.overlayAnchor()") == "start", timeout=8)
    touch_app.click("chart.overlay.anchor")
    touch_app.wait_until(lambda: touch_app.eval_js("JJS.chart.overlayAnchor()") == "viewport", timeout=8)
    touch_app.click("chart.overlay.close")
    touch_app.wait_until(lambda: touch_app.snapshot()["chart"].get("overlay") is None, timeout=10)
    # 关闭外面板并恢复全览视图
    touch_app.click("chart.overlay.menu")
    total_bars = touch_app.snapshot()["chart"]["zoom"]["total"]
    touch_app.command("chart.zoom", {"visible": total_bars})
    touch_app.wait_until(lambda: touch_app.snapshot()["chart"]["zoom"]["visible"] == total_bars, timeout=10)


def test_touch_loupe_segment_rail_and_golden_handle_edit(touch_app):
    """平板工具轨「线段」+ 拖点放大镜 + 黄金分割端点拖动改价位（`adr/0028`）。"""
    assert touch_app.bounding_box("draw.rail.segment")["height"] >= 48 - 0.6

    touch_app.click("draw.rail.segment")
    touch_app.wait_until(lambda: touch_app.eval_js("JJS.draw.armedTool()") == "segment", timeout=8)

    pts = touch_app.eval_js("""(function(){
      var g = JJS.chart.geometry();
      var i1 = g.from + Math.max(2, Math.floor(g.n * 0.28));
      var i2 = g.from + Math.max(6, Math.floor(g.n * 0.58));
      var b1 = JJS.chart.barX(i1), b2 = JJS.chart.barX(i2);
      var host = JJS.chart.host().getBoundingClientRect();
      return { x1: b1, y1: host.top + g.padT + g.priceH * 0.65,
               x2: b2, y2: host.top + g.padT + g.priceH * 0.35 };
    })()""")
    touch_app.touch_press(pts["x1"], pts["y1"])
    touch_app.wait_until(lambda: touch_app.eval_js(
        "document.querySelectorAll('svg.chart-overlay [data-role=\"loupe\"]').length") == 1, timeout=6)
    touch_app.touch_move(pts["x2"], pts["y2"])
    assert touch_app.eval_js("document.querySelectorAll('svg.chart-overlay [data-role=\"loupe\"]').length") == 1
    touch_app.touch_release()
    assert touch_app.wait_until(lambda: len(touch_app.snapshot()["chart"]["drawings"]) == 1, timeout=10)
    assert touch_app.snapshot()["chart"]["drawings"][0]["kind"] == "segment"

    # 画黄金分割后直接点选并拖动其中一个手柄，验证实时预览 + 提交生效
    touch_app.click("draw.rail.golden")
    assert touch_app.wait_until(lambda: touch_app.eval_js("JJS.draw.armedTool()") == "golden", timeout=8)
    touch_app.touch_press(pts["x1"] + 16, pts["y1"] - 10)
    touch_app.touch_move(pts["x2"] + 16, pts["y2"] - 10)
    touch_app.touch_release()
    assert touch_app.wait_until(lambda: len(touch_app.snapshot()["chart"]["drawings"]) == 2, timeout=10)
    g_row = touch_app.snapshot()["chart"]["drawings"][1]
    assert g_row["kind"] == "golden"
    orig_p1 = g_row["points"][1]["price"]

    touch_app.eval_js("JJS.draw.clearSelection && JJS.draw.clearSelection()")
    h1 = touch_app.eval_js("""(function(){
      var g = JJS.state.snap;
      var row = g.chart.drawings[1];
      return { x: JJS.chart.barX(row.points[1].index), y: JJS.chart.yOf(row.points[1].price),
               nx: JJS.chart.barX(row.points[1].index + 4), ny: JJS.chart.yOf(row.points[1].price) + 45 };
    })()""")
    touch_app.touch_press(h1["x"], h1["y"])
    touch_app.touch_release()
    touch_app.settle(0.32)
    assert touch_app.wait_until(lambda: touch_app.eval_js(
        "document.querySelectorAll('svg.chart-overlay [data-role=\"handle\"]').length") == 2, timeout=8)
    touch_app.touch_press(h1["x"], h1["y"])
    touch_app.touch_move(h1["nx"], h1["ny"])
    assert touch_app.eval_js("document.querySelectorAll('svg.chart-overlay [data-role=\"loupe\"]').length") == 1
    touch_app.touch_release()
    assert touch_app.wait_until(lambda: (touch_app.snapshot()["chart"]["drawings"][1]["points"][1]["price"] != orig_p1),
                                timeout=12)


def test_selected_golden_and_horizontal_immediate_drag_with_loupe(touch_app):
    """已选画线（黄金分割 / 水平线）无需苦等 350ms，可直接单指拖线体平移并保持五档与放大镜。"""
    # 1. 对已选中的黄金分割线直接拖动斜边中点（不按手柄，且不等待 350ms）
    before_g = touch_app.snapshot()["chart"]["drawings"][1]
    pan0 = touch_app.eval_js("JJS.chart.pan()")
    mid = touch_app.eval_js("""(function(){
      var row = JJS.state.snap.chart.drawings[1];
      var p0 = row.points[0], p1 = row.points[1];
      var x = (JJS.chart.barX(p0.index) + JJS.chart.barX(p1.index)) / 2;
      var y = (JJS.chart.yOf(p0.price) + JJS.chart.yOf(p1.price)) / 2;
      return { x: x, y: y };
    })()""")
    touch_app.touch_tap_at(mid["x"], mid["y"])
    assert touch_app.wait_until(lambda: touch_app.eval_js("!!JJS.draw.selection()") is True, timeout=8)
    touch_app.touch_press(mid["x"], mid["y"])
    touch_app.touch_move(mid["x"], mid["y"] + 40)
    # 拖动期间必须渲染出黄金分割全部 5 档预览（不只是空壳对角线）
    assert touch_app.wait_until(lambda: touch_app.eval_js(
        "document.querySelectorAll('svg.chart-overlay [data-role=\"draw-drag\"] line').length") >= 5, timeout=6)
    touch_app.touch_release()
    assert touch_app.wait_until(lambda: (
        touch_app.snapshot()["chart"]["drawings"][1]["points"] != before_g["points"]), timeout=12)
    assert touch_app.eval_js("JJS.chart.pan()") == pan0, "拖已选画线不应误平移图表"

    # 2. 画水平线 -> 点选 -> 立即上下拖线体，过程中显示微距放大镜且不改横坐标
    touch_app.click("draw.rail.h")
    assert touch_app.wait_until(lambda: touch_app.eval_js("JJS.draw.armedTool()") == "horizontal", timeout=8)
    hpos = touch_app.eval_js("""(function(){
      var g = JJS.chart.geometry();
      var idx = g.from + Math.floor(g.n * 0.45);
      var host = JJS.chart.host().getBoundingClientRect();
      return { x: JJS.chart.barX(idx), y: host.top + g.padT + g.priceH * 0.42 };
    })()""")
    touch_app.touch_tap_at(hpos["x"], hpos["y"])
    assert touch_app.wait_until(lambda: len(touch_app.snapshot()["chart"]["drawings"]) == 3, timeout=10)
    h_row = touch_app.snapshot()["chart"]["drawings"][2]
    assert h_row["kind"] == "horizontal"
    h_orig_idx = h_row["points"][0]["index"]
    h_orig_price = h_row["points"][0]["price"]
    hx = touch_app.eval_js("JJS.chart.barX(%d)" % h_orig_idx)
    hy = touch_app.eval_js("JJS.chart.yOf(%r)" % float(h_orig_price))
    touch_app.touch_tap_at(hx + 30, hy)
    assert touch_app.wait_until(lambda: (touch_app.eval_js("JJS.draw.selection()") or {}).get("kind") == "horizontal", timeout=8)
    touch_app.touch_press(hx + 30, hy)
    touch_app.touch_move(hx + 30, hy - 36)
    assert touch_app.wait_until(lambda: touch_app.eval_js(
        "document.querySelectorAll('svg.chart-overlay [data-role=\"loupe\"]').length") == 1, timeout=6)
    touch_app.touch_release()
    assert touch_app.wait_until(lambda: touch_app.snapshot()["chart"]["drawings"][2]["points"][0]["price"] != h_orig_price,
                                timeout=12)
    h_after = touch_app.snapshot()["chart"]["drawings"][2]["points"][0]
    assert h_after["index"] == h_orig_idx
    assert touch_app.eval_js("document.querySelectorAll('svg.chart-overlay [data-role=\"loupe\"]').length") == 0


def test_portrait_status_bar_does_not_clip_high_low(touch_app):
    """竖屏（909×1234）顶部状态条自动换行，不裁切最高/最低或账户盈亏。"""
    touch_app.cdp.emulate_device(device_scale_factor=2.5, width=909, height=1234)
    touch_app.wait_until(lambda: touch_app.eval_js("[innerWidth, innerHeight]") == [909, 1234], timeout=12)
    touch_app.settle(0.3)
    ok = touch_app.eval_js("""(function(){
      var bar = document.querySelector('.live-top');
      var low = document.querySelector('[data-test="status.low"]');
      var pnl = document.querySelector('[data-test="status.account_pnl"]');
      var br = bar.getBoundingClientRect(), lr = low.getBoundingClientRect(), pr = pnl.getBoundingClientRect();
      return lr.right <= window.innerWidth && lr.bottom <= br.bottom + 1
          && pr.right <= window.innerWidth && pr.bottom <= br.bottom + 1;
    })()""")
    assert ok is True, "竖屏下状态条仍有字段被裁切或越出视口"

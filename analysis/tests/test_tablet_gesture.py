# -*- coding: utf-8 -*-
"""P2-01 · 触屏手势（单指拖 / 双指捏合 / 长按 600ms / 双击 / `←`）。

判据全是**外部可观察**的那几样：`JJS.chart.pan()`（渲染偏移）、快照里的
`chart.zoom.visible` 与 `session.index`、`chart.menu` 的可见性、`chart.drawings`。
不看函数是否被调用、不比像素。

为什么它们能红（改动前）：P2 之前 `juejinshu/ui/` 里 `pointerdown`/`touchstart`/`pinch`
命中 0，`pan()` 这个 API 也不存在 —— 这些断言一条都过不了。
"""
from __future__ import annotations

import pathlib
import time

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

CAPS = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    root = tmp_path_factory.mktemp("p2-gesture")
    with uiapp.App(root=root, resource_lib=LIB_PATH, env=CAPS,
                   window_size=(1363, 909), seed=20260101) as live:
        live.cdp.emulate_device(device_scale_factor=2.5, width=1363, height=909)
        live.wait_until(lambda: live.eval_js("[innerWidth, innerHeight]") == [1363, 909],
                       timeout=20)
        live.command("train.start", {"cash": 100000, "span_days": 120})
        live.wait_until(lambda: live.eval_js("JJS.state.phase") == "training", timeout=30)
        live.eval_js("JJS.setScreen('live')")
        live.wait_until(lambda: (live.eval_js(
            "Number((document.querySelector('svg.chart-svg')||{}).getAttribute"
            "&&document.querySelector('svg.chart-svg').getAttribute('data-count')) || 0") > 0),
            timeout=20)
        live.settle(0.3)
        yield live


def centre(app: uiapp.App) -> tuple[float, float]:
    box = app.bounding_box("chart.canvas")
    return box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.32


def zoom_in(app: uiapp.App, delta: int = 30) -> None:
    """缩进去（`visible < total`）：不然平移的钳位区间只有 0，拖多少都是空操作。"""
    app.command("chart.zoom", {"delta": -delta})
    app.wait_until(lambda: (lambda z: (z["visible"] or 0) < (z["total"] or 1))(
        app.snapshot()["chart"]["zoom"]), timeout=10)


def test_single_finger_drag_pans_without_moving_the_cursor(app):
    """单指右拖 = **跟手**（`spec` 决定 12）：画面跟着手指往右走 → 看到更早的根。

    `windowInfo().from` 因此变小、`pan()` 变大；`session.index` / `chart.zoom.visible` 一个不动。
    改动前这条拖动的方向是反的（手往右、画面往左），断言 `pan() > before` 会红。
    """
    zoom_in(app)
    for _ in range(3):
        app.press("ArrowLeft")                 # 先把偏移挪到 3：两侧都有余量，反了就能看出「变小」
    app.wait_until(lambda: app.eval_js("JJS.chart.pan()") >= 3, timeout=8)
    before = app.eval_js("JJS.chart.pan()")
    from_before = app.eval_js("JJS.chart.windowInfo().from")
    index_before = app.snapshot()["session"]["index"]
    visible_before = app.snapshot()["chart"]["zoom"]["visible"]
    cx, cy = centre(app)
    app.touch_drag(cx - 160, cy, cx + 160, cy)
    app.wait_until(lambda: app.eval_js("JJS.chart.pan()") != before, timeout=8)
    assert app.eval_js("JJS.chart.pan()") > before, "手指往右 → 偏移应变大（跟手，不是反向）"
    assert app.eval_js("JJS.chart.windowInfo().from") < from_before
    assert app.snapshot()["session"]["index"] == index_before
    assert app.snapshot()["chart"]["zoom"]["visible"] == visible_before


def test_pan_is_a_no_op_when_the_whole_history_is_visible(app):
    """可见 == 全部已揭示时钳位区间是 0（渲染偏移不能把窗口推出左边界）。"""
    app.command("chart.zoom", {"delta": 99})          # 恢复 100%
    app.wait_until(lambda: app.eval_js("JJS.chart.panLimit()") == 0, timeout=10)
    cx, cy = centre(app)
    app.touch_drag(cx + 160, cy, cx - 160, cy)
    assert app.eval_js("JJS.chart.pan()") == 0


def test_arrow_key_pans_through_the_same_offset(app):
    """`←` 与单指拖走同一个偏移（`docs/02` §7.4 那行以前点了没落点）。"""
    zoom_in(app)
    before = app.eval_js("JJS.chart.pan()")
    app.press("ArrowLeft")
    app.wait_until(lambda: app.eval_js("JJS.chart.pan()") == before + 1, timeout=8)


def test_pinch_zooms_without_moving_the_cursor(app):
    """双指张开 = 放大：`chart.zoom.visible` 变小，`chart.view.index` 不动。"""
    app.command("chart.zoom", {"delta": 30})
    app.wait_until(lambda: app.eval_js("JJS.chart.panLimit()") > 0, timeout=10)
    before = app.snapshot()["chart"]["zoom"]["visible"]
    view_before = app.snapshot()["chart"]["view"]["index"]
    cx, cy = centre(app)
    app.touch_pinch(cx, cy, 120.0, 300.0)
    app.wait_until(lambda: app.snapshot()["chart"]["zoom"]["visible"] < before, timeout=12)
    assert app.snapshot()["chart"]["view"]["index"] == view_before


def test_long_press_opens_the_same_menu_as_right_click(app):
    """长按 600ms 出的是**同一份**菜单（`adr/0018` 决定 2、`docs/02` §7.3 的 19 项）。"""
    assert app.visible("chart.menu") is False
    cx, cy = centre(app)
    app.touch_long_press(cx, cy, ms=750)
    assert app.wait_until(lambda: app.visible("chart.menu") is True, timeout=8), \
        "long_press 应弹出右键菜单并在松手后保持可见"
    app.settle(0.15)
    assert app.visible("chart.menu") is True
    assert app.count('[data-id="chart.menu"] button') >= 19
    app.eval_js("JJS.menu.closeAll()")


def test_double_tap_finishes_a_polyline(app):
    """连续线段：两下单点 + 一次双击（双击的第一下就是最后一个顶点，第二下收尾）= 3 个顶点。

    口径写在 `docs/02` §7.6：双击的第一下会落一个顶点、第二下结束 —— 所以「想画 3 个顶点」
    就是「点 2 下 + 双击 1 次」。这条同时证明手势层没有把双击的两下各加一个点。
    """
    app.eval_js("JJS.draw.arm('polyline')")
    assert app.eval_js("JJS.draw.isArmed()") is True
    box = app.bounding_box("chart.canvas")
    xs = [box["x"] + box["width"] * f for f in (0.30, 0.45, 0.60)]
    cy = box["y"] + box["height"] * 0.30
    for x in xs[:2]:
        app.touch_tap_at(x, cy)
    app.wait_until(lambda: len(app.snapshot()["chart"]["drawings"]) == 1, timeout=10)
    app.touch_tap_at(xs[2], cy)                        # 双击的第一下 = 最后一个顶点
    app.touch_tap_at(xs[2], cy)                        # 第二下 = 结束
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is False, timeout=8)
    rows = app.snapshot()["chart"]["drawings"]
    assert rows and rows[-1]["kind"] == "polyline"
    assert len(rows[-1]["points"]) == 3


def test_more_button_toggles_chart_menu_and_stays_open(app):
    app.eval_js("JJS.menu.closeAll()")
    assert app.visible("chart.menu") is False
    box = app.bounding_box("draw.rail.more")
    mx, my = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    app.touch_tap_at(mx, my)
    assert app.wait_until(lambda: app.visible("chart.menu") is True, timeout=8), \
        "draw.rail.more 轻点应弹出图表菜单"
    app.settle(0.15)
    assert app.visible("chart.menu") is True, "draw.rail.more 弹出后不应被 document 点击关闭"
    assert app.count('[data-id="chart.menu"] button') >= 19
    app.touch_tap_at(mx, my)
    assert app.wait_until(lambda: app.visible("chart.menu") is False, timeout=8), \
        "再次轻点 draw.rail.more 应切换关闭图表菜单"


def test_long_press_on_marker_opens_note_editor_and_stays_open(app):
    app.eval_js("JJS.menu.closeAll()")
    app.command("replay.next", {})
    price = app.snapshot()["session"]["bar"]["close"]
    res = app.command("order.submit", {"side": "buy", "qty": 100, "price": price})
    assert res.get("ok") is True, res
    assert app.wait_until(lambda: app.visible("chart.marker") is True, timeout=8)
    app.settle(0.25)

    box = app.bounding_box("chart.marker")
    mx, my = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    app.touch_tap_at(mx, my)
    assert app.wait_until(
        lambda: app.visible("note.bubble") is True
        and app.eval_js("document.querySelector('[data-id=\"note.bubble\"]').getAttribute('data-editing')") == "0",
        timeout=8,
    ), "轻点买卖点应展开只读理由气泡"
    time.sleep(0.35)
    app.touch_tap_at(mx, my)
    assert app.wait_until(lambda: app.visible("note.bubble") is False, timeout=8), \
        "再次轻点买卖点应折叠理由气泡"

    app.touch_long_press(mx, my, ms=750)
    assert app.wait_until(
        lambda: app.visible("note.bubble") is True
        and app.eval_js("document.querySelector('[data-id=\"note.bubble\"]').getAttribute('data-editing')") == "1"
        and app.visible("note.editor") is True,
        timeout=8,
    ), "长按买卖点应进入理由编辑态"
    app.settle(0.2)
    assert app.visible("note.bubble") is True
    assert app.eval_js("document.querySelector('[data-id=\"note.bubble\"]').getAttribute('data-editing')") == "1"
    assert app.visible("note.editor") is True
    app.click("note.save")
    assert app.wait_until(lambda: app.visible("note.bubble") is False, timeout=8)
    app.touch_long_press(mx, my, ms=750)
    assert app.wait_until(
        lambda: app.visible("note.bubble") is True
        and app.eval_js("document.querySelector('[data-id=\"note.bubble\"]').getAttribute('data-editing')") == "1",
        timeout=8,
    )
    app.click("note.save")
    assert app.wait_until(lambda: app.visible("note.bubble") is False, timeout=8)
    app.touch_tap_at(mx, my)
    assert app.wait_until(lambda: app.visible("note.bubble") is True, timeout=8), \
        "长按保存后立刻轻点买卖点，不应被过期的 longUp 吞掉"
    app.eval_js("JJS.menu.closeNote && JJS.menu.closeNote(); JJS.menu.closeAll()")


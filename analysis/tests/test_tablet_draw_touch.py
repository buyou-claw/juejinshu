# -*- coding: utf-8 -*-
"""P2-02/03/05/06 · 工具轨、装填、准星与磁吸、连续线段、选中即编辑、误画兜底。

一条主线（全走真触摸）：点工具轨 → 按住拖 → 准星读数 → 抬手落点 → 快照里多一条线 →
点线选中 → 拖手柄改顶点 → snackbar 撤销。判据只读外部可见的东西：`chart.drawings` /
`chart.undo_depth` / `data-test` 文本 / `data-snap` 属性 / `elementFromPoint`。

改动前这些全是红：`juejinshu/ui/` 里没有 `pointerdown`，工具轨与准星在 DOM 里也不存在
（`chart.crosshair` 当时是个空 `<div>`、`chart.js` 里 `crosshair()` 是空函数）。
"""
from __future__ import annotations

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

CAPS = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}
RAIL = ("draw.rail.polyline", "draw.rail.h", "draw.rail.golden",
        "draw.rail.rect", "draw.rail.more", "draw.rail.undo")


@pytest.fixture()
def app(tmp_path):
    """**每个用例一台新 App**：这一层测的是「手上正在画的那张图」——
    选中态、装填态、兜底条、平移偏移全是会话内状态，共用一台会让后一条用例
    踩到前一条留下的浮动条（实测：留下 300×58 的浮动条，下一条的 tap 正好打在
    「撤销」上）。慢一点，但每条都独立可复现。"""
    with uiapp.App(root=tmp_path, resource_lib=LIB_PATH, env=CAPS,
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


def drawings(app: uiapp.App) -> list[dict]:
    return app.snapshot()["chart"]["drawings"]


def is_visible(app: uiapp.App, ident: str) -> bool:
    """`data-id` 元素在不在屏上（一次 `eval_js` 读完：`App.visible` 会触发「读早了」守卫）。"""
    return bool(app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
        "return !!(el && !el.hidden && el.getClientRects().length);})()" % ident))


def text_of(app: uiapp.App, test: str) -> str:
    return app.eval_js(
        "(function(){var el=document.querySelector('[data-test=\"%s\"]');"
        "return el ? String(el.textContent).trim() : '';})()" % test)


def point_xy(app: uiapp.App, point: dict) -> tuple[float, float]:
    """快照里的一个画线点 → 屏幕坐标（用图表自己的换算，不手算布局）。"""
    got = app.eval_js("({x: JJS.chart.barX(%d), y: JJS.chart.yOf(%r)})"
                      % (int(point["index"]), float(point["price"])))
    return float(got["x"]), float(got["y"])


def line_midpoint(app: uiapp.App, row: dict, at: int = 0) -> tuple[float, float]:
    """快照里那条折线第 `at` 段的屏幕中点（点位是**准星**落点，不是手指落点）。

    点从**内核快照**（Python 侧）拿：页面里的 `JJS.state.snap` 比命令回执晚一拍，
    而 `JJS.chart.barX/yOf` 是当前布局，随时可用 —— 两者拼起来才是「线现在在哪」。
    """
    a, b = row["points"][at], row["points"][at + 1]
    got = app.eval_js("({x: (JJS.chart.barX(%d) + JJS.chart.barX(%d)) / 2,"
                      " y: (JJS.chart.yOf(%s) + JJS.chart.yOf(%s)) / 2})"
                      % (a["index"], b["index"], a["price"], b["price"]))
    return float(got["x"]), float(got["y"])


def clear(app: uiapp.App) -> None:
    """把画线、选中态、兜底条都收干净（`draw.delete` 一条条删，不用调试后门）。

    选中态与兜底条要一起收：浮动条是绝对定位的，留着它下一拍的 tap 会正好打在
    「撤销 / 删除」上（这就是它们必须由同一个 helper 收掉的原因）。
    """
    app.eval_js("JJS.draw.disarm(); JJS.draw.clearSelection(); JJS.draw.hideSnack();")
    while drawings(app):
        app.command("draw.delete", {})
    app.eval_js("JJS.draw.clearSelection(); JJS.draw.hideSnack();")
    app.wait_until(lambda: app.eval_js("!!JJS.draw.selection()") is False, timeout=5)


def bar_pos(app: uiapp.App, offset: int, price_key: str) -> tuple[float, float, float]:
    """取可见窗口里第 `offset` 根的 `(x, y, price)` —— 用图表自己的换算，不手算布局。"""
    got = app.eval_js("""(function(){
      var info = JJS.chart.windowInfo();
      var bars = (JJS.state.snap.chart.bars || []);
      var i = Math.min(bars.length - 1, info.from + %d);
      var bar = bars[i];
      return {x: JJS.chart.barX(i), y: JJS.chart.yOf(bar.%s), p: bar.%s};
    })()""" % (offset, price_key, price_key))
    return float(got["x"]), float(got["y"]), float(got["p"])


def bar_index(app: uiapp.App, offset: int) -> int:
    """可见窗口里第 `offset` 根在 `chart.bars` 里的下标。"""
    return int(app.eval_js("""(function(){
      var info = JJS.chart.windowInfo();
      var bars = (JJS.state.snap.chart.bars || []);
      return Math.min(bars.length - 1, info.from + %d);
    })()""" % offset))


def crosshair_local_y(app: uiapp.App) -> float:
    """准星横线在**宿主内**的 y（`.ch-h` 的 `top`，与画线用的那套坐标同一个原点）。"""
    return float(app.eval_js(
        "(function(){var el=document.querySelector('.chart-crosshair .ch-h');"
        "return el ? parseFloat(el.style.top) : NaN;})()"))


# ---------------------------------------------------------------- 工具轨与装填

def test_tool_rail_is_six_48px_buttons(app):
    """六键都在、都是 48×48、中心点命中自己（`elementFromPoint`），容器把图表让出 48。"""
    for ident in RAIL:
        assert is_visible(app, ident) is True, ident
        box = app.bounding_box(ident)
        assert box["width"] >= 48 - 0.6 and box["height"] >= 48 - 0.6, (ident, box)
        assert app.eval_js(
            "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
            "var r=el.getBoundingClientRect();var hit=document.elementFromPoint(r.left+r.width/2, r.top+r.height/2);"
            "return !!(hit && (hit===el || el.contains(hit)));})()" % ident) is True, ident
    assert app.eval_js("JJS.chart.host().getBoundingClientRect().left") >= 48


def test_rail_disappears_when_the_capability_says_no_touch(app):
    """能力位一关（PC），工具轨就不出现 —— 它不是靠「有没有手指」猜的。"""
    app.eval_js("document.body.dataset.touch='false'; JJS.draw.syncRail();")
    assert is_visible(app, "draw.rail") is False
    app.eval_js("document.body.dataset.touch='true'; JJS.draw.syncRail();")
    assert is_visible(app, "draw.rail") is True


def test_rail_arms_a_tool_and_shows_the_hint(app):
    """点工具轨的「水平线」→ 装填（`aria-pressed`）+ 图上提示行；再点一次退出。"""
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "horizontal", timeout=6)
    assert app.expect(lambda: str(app.attr("draw.rail.h", "aria-pressed")).lower(),
                      lambda v: v == "true") == "true"
    assert app.expect(lambda: text_of(app, "mark.hint"),
                      lambda v: "水平线" in v)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is False, timeout=6)


def test_more_opens_the_same_nineteen_item_menu(app):
    """「更多」弹的是右键层那一份 19 项菜单（工具轨只是快取入口，不是第二套工具集）。"""
    app.click("draw.rail.more")
    app.wait_until(lambda: app.visible("chart.menu") is True, timeout=6)
    assert app.count('[data-id="chart.menu"] button') >= 19
    app.eval_js("JJS.menu.closeAll()")


# ---------------------------------------------------------------- 准星与磁吸

def test_crosshair_reads_the_point_that_gets_committed(app):
    """按住时的准星读数 = 抬手后落进快照的那个点（一处换算，两处显示）。"""
    clear(app)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=6)
    x, y, _price = bar_pos(app, 5, "h")
    app.touch_press(x, y)                      # 准星就在落点上（`adr/0021` 决定 1）
    got = app.eval_js("""(function(){
      var el = document.querySelector('[data-id="chart.crosshair"]');
      var rd = document.querySelector('[data-test="chart.crosshair.readout"]');
      var ix = document.querySelector('[data-test="chart.crosshair.index"]');
      return {readout: String(rd.textContent).trim(), index: String(ix.textContent).trim(),
              snap: el.getAttribute('data-snap')};
    })()""")
    app.touch_release()
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    landed = drawings(app)[0]
    assert got["readout"] == "%.2f" % landed["prices"][0]
    assert got["index"].startswith("T-")
    assert got["snap"] in ("0", "1")


def test_crosshair_sticks_to_the_top_edge_and_still_commits(app):
    """手指压在绘图区**最上面那条带**里：准星贴到上沿、读数翻到下方，抬手仍然画得出线。

    规格 §7.6 的「准星钳在绘图区内；离边缘不足时贴边、读数翻到另一侧」。不这么干的话，
    贴近最高价那一带根本画不了线（`priceAt` 在绘图区外返回 null，整下点击被丢掉）。
    """
    clear(app)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=6)
    box = app.bounding_box("chart.canvas")
    x = box["x"] + box["width"] * 0.5
    y = box["y"] + 4                              # 指尖几乎贴着绘图区上沿
    app.touch_press(x, y)
    got = app.eval_js("""(function(){
      var el = document.querySelector('[data-id="chart.crosshair"]');
      var rd = document.querySelector('[data-test="chart.crosshair.readout"]');
      var tag = document.querySelector('.chart-crosshair .ch-price');
      return {hidden: !!el.hidden, flip: String(tag.dataset.flip || ""),
              readout: String(rd.textContent).trim()};
    })()""")
    assert got["hidden"] is False, "贴边时准星不许消失"
    assert got["flip"] == "1", "贴顶时读数要翻到准星下方"
    assert got["readout"] not in ("", "—")
    app.touch_release()
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    assert drawings(app)[0]["prices"][0] == float(got["readout"])


def test_crosshair_snaps_to_a_bar_price(app):
    """把准星停在某根的高点上 → `data-snap="1"`，落点就是那个价（18dp 磁吸）。"""
    clear(app)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=6)
    x, y, price = bar_pos(app, 7, "h")
    app.touch_press(x, y)
    got = app.eval_js("""(function(){
      var el = document.querySelector('[data-id="chart.crosshair"]');
      var rd = document.querySelector('[data-test="chart.crosshair.readout"]');
      return {readout: String(rd.textContent).trim(), snap: el.getAttribute('data-snap')};
    })()""")
    app.touch_release()
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    assert got["snap"] == "1"
    assert got["readout"] == "%.2f" % price
    assert drawings(app)[0]["prices"][0] == round(price, 2)


# ---------------------------------------------------------------- 连续线段

def test_polyline_vertices_are_added_one_by_one_and_undo_pops_them(app):
    """三点成形 → 撤一步退一个顶点 → 再撤一步整条消失（`adr/0018` 决定 4）。"""
    clear(app)
    app.click("draw.rail.polyline")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "polyline", timeout=6)
    xs = [(0.30, "c"), (0.45, "h"), (0.60, "l")]
    for ratio, key in xs:
        box = app.bounding_box("chart.canvas")
        x = box["x"] + box["width"] * ratio
        y = box["y"] + box["height"] * 0.30
        app.touch_tap_at(x, y)
    app.wait_until(lambda: len(drawings(app)) == 1
                   and len(drawings(app)[0]["points"]) == 3, timeout=12)
    assert drawings(app)[0]["kind"] == "polyline"
    app.command("draw.undo", {})
    app.wait_until(lambda: len(drawings(app)[0]["points"]) == 2, timeout=8)
    app.command("draw.undo", {})
    app.wait_until(lambda: drawings(app) == [], timeout=8)


# ---------------------------------------------------------------- 选中即编辑

def test_tap_selects_a_line_and_handles_have_a_24dp_reach(app):
    """点线选中（浮动条出现 + 手柄）；手柄命中 ±11dp 以内、±13dp 以外。"""
    clear(app)
    app.click("draw.rail.polyline")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "polyline", timeout=6)
    box = app.bounding_box("chart.canvas")
    p1 = (box["x"] + box["width"] * 0.30, box["y"] + box["height"] * 0.25)
    p2 = (box["x"] + box["width"] * 0.55, box["y"] + box["height"] * 0.35)
    for pt in (p1, p2):
        app.touch_tap_at(*pt)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=12)
    app.eval_js("JJS.draw.finish()")
    row = drawings(app)[0]
    mx, my = line_midpoint(app, row)            # 点位是准星落点，不是手指落点
    app.touch_tap_at(mx, my)                    # 点线上 = 选中
    app.wait_until(lambda: app.eval_js("!!JJS.draw.selection()") is True, timeout=8)
    assert is_visible(app, "draw.sel.bar") is True
    hx, hy = point_xy(app, row["points"][0])
    inside = app.eval_js("JJS.draw.hitHandle(%f, %f)" % (hx + 11.0, hy))
    outside = app.eval_js("JJS.draw.hitHandle(%f, %f)" % (hx + 13.0, hy))
    assert inside >= 0
    assert outside < 0


def test_dragging_a_handle_moves_that_vertex_only(app):
    """拖手柄 = `draw.vertex{move}`：第 at 个点变了、其它不动、撤销栈 +1。"""
    clear(app)
    app.click("draw.rail.polyline")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "polyline", timeout=6)
    box = app.bounding_box("chart.canvas")
    xs = [box["x"] + box["width"] * f for f in (0.30, 0.45, 0.60)]
    cy = box["y"] + box["height"] * 0.30
    for x in xs:
        app.touch_tap_at(x, cy)
    app.wait_until(lambda: len(drawings(app)) == 1
                   and len(drawings(app)[0]["points"]) == 3, timeout=12)
    app.eval_js("JJS.draw.finish()")
    before = drawings(app)[0]["points"]
    depth0 = app.snapshot()["chart"]["undo_depth"]
    row = drawings(app)[0]
    mx, my = line_midpoint(app, row)
    app.touch_tap_at(mx, my)                        # 选中那条折线
    app.wait_until(lambda: app.eval_js("!!JJS.draw.selection()") is True, timeout=8)
    hx, hy = point_xy(app, before[1])
    app.touch_drag(hx, hy, hx, hy + 40)
    app.wait_until(lambda: drawings(app)[0]["points"] != before, timeout=10)
    after = drawings(app)[0]["points"]
    assert after[0] == before[0] and after[2] == before[2]
    assert app.snapshot()["chart"]["undo_depth"] == depth0 + 1


def test_tapping_blank_clears_the_selection_without_deleting(app):
    """点空白只取消选中：线还在、条数不变（`adr/0018` 决定 5）。"""
    clear(app)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=6)
    x, y, _ = bar_pos(app, 4, "c")
    app.touch_tap_at(x, y)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    line_y = app.eval_js("JJS.chart.yOf(%s)" % drawings(app)[0]["prices"][0])
    app.touch_tap_at(x, line_y)                 # 点在那条横线上 = 选中
    app.wait_until(lambda: app.eval_js("!!JJS.draw.selection()") is True, timeout=8)
    box = app.bounding_box("chart.canvas")
    app.touch_tap_at(box["x"] + box["width"] * 0.9, box["y"] + box["height"] * 0.75)
    app.wait_until(lambda: app.eval_js("!!JJS.draw.selection()") is False, timeout=8)
    assert len(drawings(app)) == 1


# ---------------------------------------------------------------- 误画兜底

def test_snackbar_offers_one_click_undo_and_expires(app):
    """新增之后 4 s 的「撤销」：点一下回滚；不点就自己收起。"""
    clear(app)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=6)
    x, y, _ = bar_pos(app, 6, "h")
    app.touch_tap_at(x, y)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    app.wait_until(lambda: app.visible("draw.snackbar") is True, timeout=6)
    assert app.expect(lambda: text_of(app, "draw.snackbar.text"),
                      lambda v: "水平线" in v)
    app.click("draw.snackbar.undo")
    app.wait_until(lambda: drawings(app) == [], timeout=10)
    assert is_visible(app, "draw.snackbar") is False

    # 再来一条，不点撤销：4 s 后自己消失
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=6)
    app.touch_tap_at(x, y)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    app.wait_until(lambda: app.visible("draw.snackbar") is False, timeout=10)


# ---------------------------------------------------------------- 落点 = 手指（adr/0021 决定 1–3）

def test_landing_point_is_the_pixel_you_pressed(app):
    """落点 = 手指按下的那一点（`adr/0021` 决定 1，推翻 `adr/0018` 决定 3 的 56dp）。

    准星保留，但它只显示读数：横线画在**落点**上，落点就是手指按下去的那一点。
    改之前这里落点在手背上 56dp 处，读数与落点都跟着偏，所以下面三条一起读：
    压在影线尖上时读数 = 该根的高、落进快照的价 = 该根的高、准星横线就压在那一点上。
    """
    clear(app)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=6)
    x, y, price = bar_pos(app, 5, "h")
    app.touch_press(x, y)                       # 手指压在影线尖上（不再上移 56dp）
    got = app.eval_js("""(function(){
      var el = document.querySelector('[data-id="chart.crosshair"]');
      var rd = document.querySelector('[data-test="chart.crosshair.readout"]');
      var ix = document.querySelector('[data-test="chart.crosshair.index"]');
      return {readout: String(rd.textContent).trim(), index: String(ix.textContent).trim(),
              snap: el.getAttribute('data-snap'), localY: (function(){
                var h = document.querySelector('.chart-crosshair .ch-h');
                return h ? parseFloat(h.style.top) : NaN;
              })()};
    })()""")
    app.touch_release()
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    landed = drawings(app)[0]
    box = app.bounding_box("chart.canvas")
    assert got["snap"] == "1", "压在影线尖上要吸住"
    assert got["readout"] == "%.2f" % round(price, 2), got
    assert got["index"].startswith("T-"), got
    assert landed["prices"][0] == round(price, 2), landed
    assert landed["points"][0]["index"] == bar_index(app, 5), landed
    assert abs(float(got["localY"]) - (y - box["y"])) <= 2, \
        "准星横线要画在落点上（差 %.1f px，等于还在搬 56dp）" % (
            float(got["localY"]) - (y - box["y"]))


def test_rect_runs_from_the_press_point_to_the_release_point(app):
    """矩形从左上拖到右下：起点 = 按下那一点、终点 = 松手那一点（一次拖拽成形）。

    改之前两点工具要两次轻点，拖拽只会落下「松手」那一个点且还在指尖上方 56dp：
    一次拖拽之后 `chart.drawings` 是空的（点数永远凑不满 2）。
    """
    clear(app)
    app.click("draw.rail.rect")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "rect", timeout=6)
    x0, y0, p0 = bar_pos(app, 6, "o")           # 起点：第 6 根的开盘
    x1, y1, p1 = bar_pos(app, 14, "c")          # 终点：第 14 根的收盘
    app.touch_drag(x0, y0, x1, y1)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    row = drawings(app)[0]
    assert row["kind"] == "rect", row
    assert len(row["points"]) == 2, row
    assert row["points"][0] == {"index": bar_index(app, 6), "price": round(p0, 2)}, row
    assert row["points"][1] == {"index": bar_index(app, 14), "price": round(p1, 2)}, row


def test_drag_preview_has_the_same_geometry_as_the_landed_drawing(app):
    """拖动中的预览与松手后的图形**几何一模一样**（`adr/0021` 决定 2：一套坐标变换）。

    预览画在覆盖层（`svg.chart-overlay`），落笔画在主图（`svg.chart-svg`）：
    两边各算一份 `from/step`，拖动时就会先飘一下、松手再跳回去。这里在拖到终点、
    还没抬手时读预览的矩形，松手后读落笔的矩形 —— 四条边的读数必须对得上。
    """
    clear(app)
    app.click("draw.rail.rect")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "rect", timeout=6)
    x0, y0, _p0 = bar_pos(app, 6, "o")
    x1, y1, _p1 = bar_pos(app, 14, "c")
    app.touch_press(x0, y0)
    app.touch_move(x1, y1)
    preview = app.eval_js("""(function(){
      var r = document.querySelector('svg.chart-overlay [data-role="draw-preview"] rect');
      if (!r) return null;
      return {x: +r.getAttribute('x'), y: +r.getAttribute('y'),
              w: +r.getAttribute('width'), h: +r.getAttribute('height')};
    })()""")
    app.touch_release()
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    app.wait_until(lambda: app.eval_js(
        "!!document.querySelector('svg.chart-svg [data-role=\"drawings\"] rect')"), timeout=10)
    landed = app.eval_js("""(function(){
      var r = document.querySelector('svg.chart-svg [data-role="drawings"] rect');
      if (!r) return null;
      return {x: +r.getAttribute('x'), y: +r.getAttribute('y'),
              w: +r.getAttribute('width'), h: +r.getAttribute('height')};
    })()""")
    assert preview is not None, "拖动时覆盖层上没有预览（`[data-role=draw-preview]`）"
    assert landed is not None, "落笔后主图上没有矩形"
    for key in ("x", "y", "w", "h"):
        assert abs(preview[key] - landed[key]) <= 0.6, \
            "预览与落笔的 %s 不一致：预览 %r / 落笔 %r" % (key, preview, landed)


def test_two_coincident_points_do_not_commit_a_drawing(app):
    """两点重合（< 6dp）只提示、不落零尺寸图形（`adr/0021` 决定 3）。

    改之前第二次点在同一处会照常提交——图上多一条看不见的矩形，用户以为自己没画上。
    """
    clear(app)
    app.click("draw.rail.rect")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "rect", timeout=6)
    x, y, _ = bar_pos(app, 8, "c")
    app.touch_tap_at(x, y)
    app.wait_until(lambda: app.eval_js("JJS.draw.pendingPoints().length") == 1, timeout=8)
    app.touch_tap_at(x, y)                       # 同一点再来一下
    app.wait_until(lambda: "两点太近" in text_of(app, "mark.hint"), timeout=8)
    assert drawings(app) == [], "零尺寸矩形不该落进 chart.drawings"
    assert app.eval_js("JJS.draw.pendingPoints().length") == 1, \
        "第一个点要留着，接着往外拉一格就成形"
    assert app.eval_js("JJS.draw.isArmed()") is True, "还在画，别退出装填"


def test_rapid_rail_touch_tap_immediately_after_drag_arms_next_tool(app):
    """画完一条线抬手后无间隔连点工具轨两键 + 快速连击缩放：icon 不劫持命中、不掉 click。"""
    clear(app)
    box = app.bounding_box("draw.rail.polyline")
    hbox = app.bounding_box("draw.rail.h")
    rbox = app.bounding_box("draw.rail.rect")
    hx, hy = hbox["x"] + hbox["width"] / 2, hbox["y"] + hbox["height"] / 2
    rx, ry = rbox["x"] + rbox["width"] / 2, rbox["y"] + rbox["height"] / 2

    css = app.eval_js("""(function(x, y){
      var b = document.querySelector('[data-id="draw.rail.h"]');
      var svg = b.querySelector('svg');
      var kline = document.querySelector('svg.chart-svg');
      var hit = document.elementFromPoint(x, y);
      return {
        btnTouchAction: getComputedStyle(b).touchAction,
        svgPointerEvents: svg ? getComputedStyle(svg).pointerEvents : '',
        klinePointerEvents: kline ? getComputedStyle(kline).pointerEvents : '',
        hitIsButton: hit === b
      };
    })(%r, %r)""" % (hx, hy))
    assert css["btnTouchAction"] == "manipulation", css
    assert css["svgPointerEvents"] == "none", css
    assert css["klinePointerEvents"] == "none", css
    assert css["hitIsButton"] is True, css

    app.touch_tap_at(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "polyline", timeout=6)
    x0, y0, _ = bar_pos(app, 4, "o")
    x1, y1, _ = bar_pos(app, 10, "c")
    app.touch_drag(x0, y0, x1, y1)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)

    # 无任何 eval_js 间隔，直接连点两颗工具轨按钮（先水平线、再矩形）
    app.touch_tap_at(hx, hy)
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "horizontal", timeout=5)
    app.touch_tap_at(rx, ry)
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "rect", timeout=5)

    # 连续两次快点缩放 + 不触发缩放阻断，每次都推近可见窗
    zbox = app.bounding_box("chart.zoom.in")
    zx, zy = zbox["x"] + zbox["width"] / 2, zbox["y"] + zbox["height"] / 2
    before = int(app.snapshot()["chart"]["zoom"]["visible"])
    app.touch_tap_at(zx, zy)
    app.touch_tap_at(zx, zy)
    app.wait_until(lambda: int(app.snapshot()["chart"]["zoom"]["visible"]) < before, timeout=5)




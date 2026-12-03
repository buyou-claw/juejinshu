# -*- coding: utf-8 -*-
"""票 11 · 长按整条拖动 + 连续线收尾/取消 + 端点只在选中时（全走真触摸）。

票面四条判据，一条用例一条：

1. 长按线上任意位置拖动 100px，松手后该线所有顶点**同向平移**（差值一致）；
2. 连点 8 下得 8 个顶点、7 段（≥2 就成线，不等收尾）；
3. 双指点一下：整条丢弃、草稿也不留，`chart.drawings` 回到画之前；而**双指捏合仍然缩放**
   （两条一起测：别让双指既平移又取消）；
4. 画完不选中时页面上没有端点圆点节点（只有线）；选中 / 绘制中才有点。

读的全是外部可见的东西：`chart.drawings` 的坐标、`chart.zoom.visible`、DOM 里
`[data-role="drawings"]` / `[data-role="handle"]` 的节点数、`JJS.draw.*` 的装填态。
落点与几何一律用图表自己的换算（`JJS.chart.barX/yOf/priceAt`），不手算布局。

改动前这四条全是红：长按 350ms 什么都不发生（只有 600ms 的右键层）、连续线要长按才显形、
双指只缩放、每条线的每个顶点在 `chart.js` 里无条件画一个 `r=2.4` 的圆点。
"""
from __future__ import annotations

import time

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

CAPS = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}
WINDOW = (1363, 909)          # 平板那一档（docs/05 §13）


@pytest.fixture()
def app(tmp_path):
    """一台新 App = 一条独立会话（装填态、选中态、浮动条都是会话内状态）。"""
    with uiapp.App(root=tmp_path, resource_lib=LIB_PATH, env=CAPS,
                   window_size=WINDOW, seed=20260101) as live:
        live.cdp.emulate_device(device_scale_factor=2.5, width=WINDOW[0], height=WINDOW[1])
        live.wait_until(lambda: live.eval_js("[innerWidth, innerHeight]") == list(WINDOW),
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


# ---------------------------------------------------------------- helpers

def drawings(app: uiapp.App) -> list[dict]:
    return list(app.snapshot()["chart"]["drawings"])


def points_of(app: uiapp.App, at: int = 0) -> list[dict]:
    rows = drawings(app)
    assert len(rows) > at, "图上没有第 %d 条线：%r" % (at, rows)
    return [dict(point) for point in rows[at]["points"]]


def count(app: uiapp.App, selector: str) -> int:
    """一个选择器命中几个节点（一次 `eval_js` 读完）。"""
    return int(app.eval_js("document.querySelectorAll(%r).length" % selector) or 0)


def visible(app: uiapp.App, ident: str) -> bool:
    """`data-id` 元素在不在屏上（一次 `eval_js` 读完，不触发 `App.visible` 的读早守卫）。"""
    return bool(app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
        "return !!(el && !el.hidden && el.getClientRects().length);})()" % ident))


def text_of(app: uiapp.App, ident: str) -> str:
    return app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
        "return el ? String(el.textContent).trim() : '';})()" % ident)


def canvas(app: uiapp.App) -> dict:
    box = app.bounding_box("chart.canvas")
    return box


def at(app: uiapp.App, rx: float, ry: float) -> tuple[float, float]:
    """图表宿主内按比例取一个视口坐标（与 `test_tablet_draw_touch` 同一口径）。"""
    box = canvas(app)
    return box["x"] + box["width"] * rx, box["y"] + box["height"] * ry


def bar_pos(app: uiapp.App, offset: int, price_key: str) -> tuple[float, float, float]:
    """可见窗口里第 `offset` 根的 `(x, y, price)` —— 用图表自己的换算。"""
    got = app.eval_js("""(function(){
      var info = JJS.chart.windowInfo();
      var bars = (JJS.state.snap.chart.bars || []);
      var i = Math.min(bars.length - 1, info.from + %d);
      var bar = bars[i];
      return {x: JJS.chart.barX(i), y: JJS.chart.yOf(bar.%s), p: bar.%s};
    })()""" % (offset, price_key, price_key))
    return float(got["x"]), float(got["y"]), float(got["p"])


def price_at(app: uiapp.App, client_y: float) -> float:
    return float(app.eval_js("JJS.chart.priceAt(%r)" % float(client_y)))


def bar_index(app: uiapp.App, offset: int) -> int:
    """可见窗口里第 `offset` 根在 `chart.bars` 里的下标。"""
    return int(app.eval_js("""(function(){
      var info = JJS.chart.windowInfo();
      var bars = (JJS.state.snap.chart.bars || []);
      return Math.min(bars.length - 1, info.from + %d);
    })()""" % offset))


def seg_mid(app: uiapp.App, row: dict, at_index: int = 0) -> tuple[float, float]:
    """那条折线第 `at_index` 段的屏幕中点（点位从内核快照拿，换算用当前布局）。"""
    a, b = row["points"][at_index], row["points"][at_index + 1]
    got = app.eval_js("({x: (JJS.chart.barX(%d) + JJS.chart.barX(%d)) / 2,"
                      " y: (JJS.chart.yOf(%s) + JJS.chart.yOf(%s)) / 2})"
                      % (a["index"], b["index"], a["price"], b["price"]))
    return float(got["x"]), float(got["y"])


def clear(app: uiapp.App) -> None:
    """画线、选中态、兜底条一起收干净（每条用例都从空图开始）。"""
    app.eval_js("JJS.draw.disarm(); JJS.draw.clearSelection(); JJS.draw.hideSnack();")
    while drawings(app):
        app.command("draw.delete", {})
    app.eval_js("JJS.draw.clearSelection(); JJS.draw.hideSnack();")


def polyline(app: uiapp.App, spots: tuple[tuple[float, float], ...]) -> dict:
    """工具轨 → 连续线段 → 按 `spots` 连点 → 返回快照里那一条（图上可能已有别的线）。"""
    app.click("draw.rail.polyline")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "polyline", timeout=8)
    for rx, ry in spots:
        app.touch_tap_at(*at(app, rx, ry))
    app.wait_until(lambda: any(row["kind"] == "polyline"
                               and len(row["points"]) == len(spots)
                               for row in drawings(app)), timeout=15)
    return [row for row in drawings(app) if row["kind"] == "polyline"][-1]


def long_press_drag(app: uiapp.App, x: float, y: float, dx: float, dy: float,
                    *, hold: float = 0.45, steps: int = 4) -> None:
    """按住 `hold` 秒（>350ms 的长按）再拖到 `(x+dx, y+dy)`，松手。"""
    app.touch_press(x, y)
    time.sleep(hold)
    for step in range(1, steps + 1):
        app.touch_move(x + dx * step / steps, y + dy * step / steps)
    app.touch_release()


def sent(app: uiapp.App, n: int = 4) -> str:
    """最近几条命令的回执（红的时候把原因写在断言里，别让人再去翻日志）。"""
    return str(app.eval_js("JSON.stringify((JJS.state.sent || []).slice(-%d))" % n))


def click_until(app: uiapp.App, ident: str, pred, *, timeout: float = 6.0,
                tries: int = 3) -> None:
    """点一下，并等**效果真到**；没到就重派这一下。

    重派的是**没送达的输入**（`docs/05` §8 第 1 条，与 `test_draw_ui.take_point` 同一口径），
    不是失败后重试断言：触摸下按钮的合成 `click` 偶尔会丢（同一个点在 350ms 内被手势层
    `consume` 过时最容易被吞），丢了就再点一次，判据仍是「效果到了」。
    """
    for attempt in range(1, tries + 1):
        app.click(ident)
        if app.wait_until(pred, timeout=timeout):
            return
        if attempt < tries:
            app.retries += 1
    raise AssertionError("%s 点了 %d 次都没生效（draft=%r，sent=%s）"
                        % (ident, tries, app.eval_js("JJS.draw.draft()"), sent(app)))


# ---------------------------------------------------------------- 1. 长按整条拖动

def test_long_press_drags_the_whole_line_and_every_vertex_moves_the_same(app):
    """长按线上任意一点 → 整条拖动；松手后每个顶点的位移**逐项一致**（spec 决定 22）。

    改之前：长按 350ms 什么都不发生（600ms 才出右键层），拖动只会平移图表，
    线一个点都不动 —— 判据「差值一致」在旧实现下连差值都拿不到。
    """
    clear(app)
    row = polyline(app, ((0.28, 0.30), (0.44, 0.24), (0.60, 0.36)))
    app.eval_js("JJS.draw.finish()")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is False, timeout=8)
    before = points_of(app)
    assert len(before) == 3

    mx, my = seg_mid(app, row, 0)               # 第 1 段的中点 = 线上任意一点
    dy = 100.0
    long_press_drag(app, mx, my, 0, dy)

    app.wait_until(lambda: drawings(app) and drawings(app)[0]["points"] != before, timeout=12)
    after = points_of(app)
    assert len(after) == 3, "拖动不该改变顶点数：%r" % after
    assert drawings(app)[0]["kind"] == "polyline"

    d_index = [int(a["index"]) - int(b["index"]) for a, b in zip(after, before)]
    d_price = [round(float(a["price"]) - float(b["price"]), 6) for a, b in zip(after, before)]
    assert len(set(d_index)) == 1, "横向位移不一致：%r" % d_index
    assert max(d_price) - min(d_price) <= 1e-3, \
        "每个顶点的价格位移必须一致（差值一致）：%r" % d_price
    assert d_index[0] == 0 and 0.0 < abs(d_price[0]) < 1000, (d_index, d_price)
    # 100px 往下 = 价格变小，且量级对得上（±3px 的吸附/取整余量）
    want = price_at(app, my + dy) - price_at(app, my)
    assert abs(d_price[0] - want) < abs(want) * 0.12 + 0.01, \
        "位移 %r 与 100px 对应的价位变化 %r 差太多" % (d_price[0], want)
    assert len(drawings(app)) == 1, "拖动是「整条挪位」，不是再画一条"


# ---------------------------------------------------------------- 2. 连续线

def test_eight_taps_make_eight_vertices_and_seven_segments(app):
    """点一下一个顶点、≥2 立刻成线（不等收尾）：连点 8 下 = 8 顶点 7 段。

    改之前线要长按才显形、第二个点还不出线 —— 这里在第 2 下之后就等 `chart.drawings`
    出现那一条，证明「成线立刻显示」；再连点到 8 个顶点，数 SVG 里的段数。
    """
    clear(app)
    app.click("draw.rail.polyline")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "polyline", timeout=8)
    xs = [0.14, 0.22, 0.30, 0.38, 0.46, 0.54, 0.62, 0.70]

    first = at(app, xs[0], 0.30)
    app.touch_tap_at(*first)
    app.wait_until(lambda: app.eval_js("JJS.draw.pendingPoints().length") == 1, timeout=8)
    assert drawings(app) == [], "一个顶点还不成线（≥2 才成形）"

    app.touch_tap_at(*at(app, xs[1], 0.26))
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)     # 第 2 下就成线
    assert len(points_of(app)) == 2

    for i, rx in enumerate(xs[2:], start=3):
        app.touch_tap_at(*at(app, rx, 0.22 + 0.05 * (i % 3)))
        app.wait_until(lambda n=i: len(points_of(app)) == n, timeout=10)

    points = points_of(app)
    assert len(points) == 8, "连点 8 下应该 8 个顶点：%r" % points
    segments = count(app, 'svg.chart-svg [data-role="drawings"] [data-drawing-id] line')
    assert segments == 7, "8 个顶点 = 7 段，图上画了 %d 段" % segments
    assert app.eval_js("JJS.draw.isArmed()") is True, "还没收尾，仍在画"


# ---------------------------------------------------------------- 3. 双指取消

def test_two_finger_tap_discards_the_whole_draft(app):
    """双指点一下 = 整条丢弃（草稿也留不下），`chart.drawings` 回到画之前。

    基线先画一条横线：取消之后回到的是**那一条**，不是空图 —— 只测「变成 0」的话，
    把别人的线一起删掉也能绿。
    """
    clear(app)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=8)
    x, y, _p = bar_pos(app, 5, "h")
    app.touch_tap_at(x, y)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    base = drawings(app)
    assert [row["kind"] for row in base] == ["horizontal"]

    row = polyline(app, ((0.30, 0.30), (0.46, 0.24), (0.62, 0.34)))
    assert len(drawings(app)) == 2
    assert row["kind"] == "polyline"

    cx, cy = at(app, 0.46, 0.46)                 # 双指点在图表中间（离顶点远一点）
    app.touch_pinch(cx, cy, 40, 40)              # 指距不变 = 双指点一下

    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    after = drawings(app)
    assert [row["kind"] for row in after] == ["horizontal"], \
        "连续线整条该被丢掉，只剩画之前那条横线：%r" % after
    assert after[0]["points"] == base[0]["points"], "基线那条线一个坐标都不许动"
    assert app.eval_js("JJS.draw.isArmed()") is False, "取消之后退出装填"
    assert app.eval_js("JJS.draw.pendingPoints().length") == 0, "草稿点也不许留"


def test_pinch_while_drafting_still_zooms_instead_of_cancelling(app):
    """装填期双指捏合仍是缩放（`adr/0018` 决定 2），不许被「取消」抢走。

    与上一条成对：同一串双指事件，指距变了 = 缩放（线留着），没变 = 取消（线丢掉）。
    """
    clear(app)
    row = polyline(app, ((0.30, 0.30), (0.48, 0.26)))
    assert row["kind"] == "polyline"
    before = int(app.snapshot()["chart"]["zoom"]["visible"])

    cx, cy = at(app, 0.50, 0.50)
    app.touch_pinch(cx, cy, 40, 120)             # 张开手指 = 放大 = 可见更少
    app.wait_until(lambda: int(app.snapshot()["chart"]["zoom"]["visible"]) < before, timeout=10)
    assert len(drawings(app)) == 1, "捏合不是取消：那条线要留着"
    assert app.eval_js("JJS.draw.isArmed()") is True, "捏合之后仍在画"


# ---------------------------------------------------------------- 3b. 浮动条上的收尾

def test_draft_bar_undo_pops_one_vertex_and_done_finishes(app):
    """绘制中的浮动条：「撤销上一点」退一个顶点、「完成」收尾（`spec` 决定 21）。

    改之前绘制中没有浮动条（它只在「选中一条已有的线」时出现），「完成」也就无从点。
    """
    clear(app)
    polyline(app, ((0.28, 0.30), (0.44, 0.26), (0.60, 0.34)))
    assert len(points_of(app)) == 3
    assert app.eval_js("!!JJS.draw.draft().drafting") is True
    assert visible(app, "draw.sel.bar") is True, "绘制中要出现浮动条"
    assert "撤销上一点" in text_of(app, "draw.sel.undo")

    click_until(app, "draw.sel.undo",                    # 退掉第 3 个顶点
                lambda: len(points_of(app)) == 2)
    click_until(app, "draw.sel.undo",                    # 再退一个：那条线整条没了
                lambda: drawings(app) == [])
    app.wait_until(lambda: app.eval_js("JJS.draw.draft().points") == 1, timeout=8)
    assert app.eval_js("JJS.draw.draft().id") is None, "顶点退到 1 个，草稿 id 归空（%s）" % sent(app)

    app.touch_tap_at(*at(app, 0.52, 0.30))       # 再点一下：重新成一条线
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is True, timeout=8)
    click_until(app, "draw.sel.done",                    # 浮动条「完成」= 收尾
                lambda: app.eval_js("JJS.draw.isArmed()") is False)
    assert len(drawings(app)) == 1 and len(points_of(app)) == 2, sent(app)
    app.wait_until(lambda: visible(app, "draw.sel.bar") is False, timeout=8)


# ---------------------------------------------------------------- 4. 端点圆点

def test_horizontal_only_moves_up_and_down_and_vertical_only_left_and_right(app):
    """横线只上下、竖线只左右（`spec` 决定 22）：另一根轴上的拖动**一个字节都不改**。

    横线的下标、竖线的价位在渲染里用不上；跟着手指一起改的话「拖回来」就回不到原值，
    而用户看到的是「我明明只往上拖，它却动了别的」。
    """
    clear(app)
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "horizontal", timeout=8)
    x, y, price = bar_pos(app, 6, "h")
    app.touch_tap_at(x, y)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    before = points_of(app)
    mx, my = at(app, 0.5, 0.0)
    my = float(app.eval_js("JJS.chart.yOf(%r)" % float(price)))

    long_press_drag(app, mx, my, 120, 0)          # 横着拖一条横线：只当选中，不动
    app.settle(0.5)
    assert points_of(app) == before, "横线的横向拖动不该改任何东西：%r → %r" % (
        before, points_of(app))
    assert len(drawings(app)) == 1, "也不该多出一条"

    long_press_drag(app, mx, my, 0, -60)          # 竖着拖：价位变高，下标不动
    app.wait_until(lambda: points_of(app) != before, timeout=12)
    after = points_of(app)
    assert after[0]["index"] == before[0]["index"], after
    assert after[0]["price"] > before[0]["price"], (before, after)
    assert len(drawings(app)) == 1

    # 竖线：竖着拖不动、横着拖才动（`arm` 是右键层与工具轨共用的那个入口）
    clear(app)
    index0 = bar_index(app, 8)
    app.eval_js("JJS.draw.arm('vertical')")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "vertical", timeout=8)
    vx, vy = float(app.eval_js("JJS.chart.barX(%d)" % index0)), at(app, 0.5, 0.72)[1]
    app.touch_tap_at(vx, vy)
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=10)
    vbefore = points_of(app)

    long_press_drag(app, vx, vy, 0, 80)           # 竖着拖一条竖线：只当选中
    app.settle(0.5)
    assert points_of(app) == vbefore, "竖线的竖向拖动不该改任何东西"
    long_press_drag(app, vx, vy, 120, 0)          # 横着拖：下标变，价位不动
    app.wait_until(lambda: points_of(app) != vbefore, timeout=12)
    vafter = points_of(app)
    assert vafter[0]["index"] > vbefore[0]["index"], (vbefore, vafter)
    assert vafter[0]["price"] == vbefore[0]["price"], (vbefore, vafter)


def test_endpoint_dots_only_show_for_the_selected_line(app):
    """未选中的线只有线；选中（或绘制中）才看得见端点圆点（`adr/0021` 决定 9）。

    改之前 `chart.js` 给每条线的每个顶点无条件画一个 `r=2.4` 的圆 —— 画得越多图上越乱。
    """
    clear(app)
    row = polyline(app, ((0.28, 0.32), (0.44, 0.26), (0.60, 0.36)))
    drawing_dots = count(app, 'svg.chart-svg [data-role="drawings"] circle')
    assert drawing_dots >= 3, "绘制中要看得见端点：%r" % drawing_dots

    app.eval_js("JJS.draw.finish()")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is False, timeout=8)
    app.eval_js("JJS.draw.clearSelection()")
    assert len(drawings(app)) == 1
    assert count(app, 'svg.chart-svg [data-role="drawings"] circle') == 0, \
        "未选中时主图上不该有端点圆点"
    assert count(app, 'svg.chart-overlay [data-role="handle"]') == 0, \
        "未选中时覆盖层上也不该有手柄"

    mx, my = seg_mid(app, drawings(app)[0], 0)
    app.touch_tap_at(mx, my)                     # 选中那条线
    app.wait_until(lambda: app.eval_js("!!JJS.draw.selection()") is True, timeout=8)
    assert count(app, 'svg.chart-overlay [data-role="handle"]') == 3, \
        "选中之后三个端点都要有手柄"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

# -*- coding: utf-8 -*-
"""票 11 · 右键层的画线八项（真内核 + 真 headless Edge + 真资源库）。

判据（票面 4 条里的 1 条 + `docs/08` §6 的风险条目）：

* 右键菜单里有**八项画线工具**（水平线 / 垂直线 / 线段 / 射线 / 趋势线 / 通道线 /
  矩形 / 黄金分割）+ 删除 + 撤销，编号与 `docs/03` §6.1 的 `menu.draw.*` 一致；
* **720p 下菜单装得进图表区**（`docs/08` §6：15 项可能超出图表高度 —— 现在是 18 项，
  用两列；这条用例就是「排版结论」的牙齿）；
* 真点两下能画出线：`chart.drawings` 的条数与种类对得上，图上真有 `<g>`；
* 撤销一次 / 删除一次都动快照，黄金分割的五档能读出来。

界面点法照 `test_menu_ui.py` 的口径：右键 / 画布点击都发真实输入事件，
断言走快照 + DOM 几何，不靠坐标猜元素。
"""
from __future__ import annotations

import json

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

SEED = 20260101
MENU = '[data-id="chart.menu"]'
#: `docs/03` §6 的 8 项 + 票 11 的 10 项（八项画线 + 删除 + 撤销），顺序即 DOM 顺序
EIGHTEEN = ["menu.annotation", "menu.ruler.wave", "menu.ruler.measure", "menu.stop",
            "menu.indicator.params", "menu.overlay", "menu.chart.settings", "menu.csv",
            "menu.draw.horizontal", "menu.draw.vertical", "menu.draw.segment",
            "menu.draw.ray", "menu.draw.trend", "menu.draw.channel",
            "menu.draw.rect", "menu.draw.golden", "menu.draw.polyline",
            "menu.draw.delete", "menu.draw.undo"]
DRAW_IDS = EIGHTEEN[8:]
#: 八项 + 删除 + 撤销 = 10；这是 `menu.draw.*` 那一族的完整名单
DRAW_TOOLS = ("horizontal", "vertical", "segment", "ray", "trend", "channel",
              "rect", "golden", "polyline")


def sel(data_id: str) -> str:
    return '[data-id="%s"]' % data_id


def visible(app: uiapp.App, data_id: str) -> bool:
    return bool(app.eval_js(
        "(function(){var el=document.querySelector(%s);"
        "if (!el || el.hidden) return false;"
        "var r=el.getBoundingClientRect();return r.width>1 && r.height>1;})()"
        % json.dumps(sel(data_id))))


def wait(app: uiapp.App, pred, timeout: float = 8.0) -> bool:
    return app.wait_until(pred, timeout=timeout)


def box(app: uiapp.App, selector: str) -> dict[str, float] | None:
    return app.eval_js(
        "(function(){var el=document.querySelector(%s); if (!el) return null;"
        "var r=el.getBoundingClientRect();"
        "return {x:r.left,y:r.top,w:r.width,h:r.height,bottom:r.bottom};})()"
        % json.dumps(selector))


def start(app: uiapp.App) -> dict:
    """从首页点开始训练（用例之间不共享一局）。"""
    assert wait(app, lambda: bool(app.eval_js(
        "!!(window.JJS && JJS.state && JJS.state.snap)")), 40), "界面没起来"
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=6)
    app.eval_js("JJS.state.pinned = null")
    assert wait(app, lambda: app.eval_js("document.body.dataset.screen") == "home", 6)
    assert wait(app, lambda: app.eval_js(
        "!document.querySelector('[data-id=\"train.start\"]').disabled"), 20), \
        "「开始训练」一直是灰的（资源库没就绪）"
    app.click("train.start")
    assert wait(app, lambda: app.eval_js("document.body.dataset.screen") == "live", 15), \
        "开局没进实战屏"
    return app.snapshot()


def open_menu(app: uiapp.App) -> None:
    app.right_click("chart.canvas")
    assert wait(app, lambda: visible(app, "chart.menu"), 4), "右键没打开菜单"


def arm_menu_item(app: uiapp.App, data_id: str) -> None:
    """点一个菜单项，并**等到它确实可点**（可见、且没有 `disabled`）。

    `menu.js` 的 `openChart` 会先 `enableItems()` 再把菜单显出来；这两件事同一次
    JS 任务里做完，所以「可见」通常已经蕴含「可用」。仍然等一次是因为菜单每帧重排
    （18 项两列），`settle()` 读到盒子不等于这一帧的按钮已经是最终那一份 ——
    等的是**可观测终态**，不是猜时间。
    """
    assert wait(app, lambda: bool(app.eval_js(
        "(function(){var b=document.querySelector(%s);"
        "return !!(b && !b.disabled && !b.hidden);})()"
        % json.dumps(sel(data_id)))), 4), "%s 一直是灰的/不存在" % data_id
    app.click(data_id)


def click_chart(app: uiapp.App, rx: float, ry: float = 0.3) -> None:
    """画布里的一个点：取 **svg.chart-svg** 的盒子（与 `accept_v0._chart_xy` 同一口径）。"""
    area = box(app, "svg.chart-svg")
    assert area, "找不到 svg.chart-svg（拿不到绘图区）"
    x = area["x"] + area["w"] * rx
    y = area["y"] + area["h"] * ry
    app.click_xy(round(x, 2), round(y, 2))


def points_taken(app: uiapp.App) -> int:
    """界面已经收下的取点数（`menu.js` 自己暴露的读数）。"""
    return int(app.eval_js("(JJS.menu && JJS.menu.drawPoints()) ? "
                           "JJS.menu.drawPoints().length : 0") or 0)


def armed(app: uiapp.App) -> str | None:
    """界面当前挂在哪个取点态（`draw` / `ruler` / `annotation` / `stop` / None）。"""
    return app.eval_js("(JJS.menu && JJS.menu.arms) ? JJS.menu.arms() : null")


def take_point(app: uiapp.App, tool: str, index: int, need: int,
               rx: float, ry: float, tries: int = 3) -> None:
    """在画布上取第 `index` 个点，**等到它真进了界面的取点态**才算数。

    为什么不能点一下就走：`click_xy` 派发的是真鼠标事件，而 `chart.js` 的重画是
    `svg.innerHTML = ...`。按下与抬起之间要是被重画换掉节点，浏览器一个 `click` 都不合成
    （2026-11-28 全量偶发：黄金分割的两个点一个都没进，`chart.drawings` 少一条，
    见 `docs/05` §10）。`cdp.click_at` 已经按住重绘堵住这条路；这里再盯一层**可观测终态**，
    让「点丢了」变成一次可数的重派，而不是静默少一个点：

    * 不是最后一个点 → 等 `JJS.menu.drawPoints()` 的条数到 `index`；
    * 最后一个点 → 等取点态退出（`arms() is None`），那条线这时才发得出去。

    重派的是**没送达的输入**（`docs/05` §8 第 1 条），不是失败后重试断言（第 2 条）。
    """
    for attempt in range(1, tries + 1):
        click_chart(app, rx, ry)
        if index < need:
            if wait(app, lambda: points_taken(app) >= index, 3):
                return
        elif wait(app, lambda: armed(app) is None, 3):
            return
        if attempt < tries:
            app.retries += 1                 # 进报告的口径与 `_overlay_retry` 同一条
    raise AssertionError(
        "%s 的第 %d 个点没进选点态（重派 %d 次；drawPoints=%d，arms=%r）"
        % (tool, index, tries, points_taken(app), armed(app)))


def draw(app: uiapp.App, tool: str, points: tuple[tuple[float, float], ...]) -> None:
    """右键 → 那一项 → 在画布上点够点数（菜单每点一次都要重新右键）。"""
    open_menu(app)
    arm_menu_item(app, "menu.draw." + tool)
    assert wait(app, lambda: not visible(app, "chart.menu"), 4), tool + " 点完菜单没收起"
    assert wait(app, lambda: armed(app) == "draw", 4), \
        "%s 没进取点态（arms=%r）" % (tool, armed(app))
    if len(points) > 1:
        assert wait(app, lambda: visible(app, "mark.hint"), 4), \
            "%s 应该进入多点取点态（mark.hint 出现）" % tool
    for index, (rx, ry) in enumerate(points, start=1):
        take_point(app, tool, index, len(points), rx, ry)


def drawings(app: uiapp.App) -> list[dict]:
    return list(app.snapshot()["chart"]["drawings"])


def painted(app: uiapp.App) -> int:
    """图上真画了几条（`chart.js` 的 `<g data-drawing-id>` 数）。"""
    return int(app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"drawings\"] "
        "[data-drawing-id]').length") or 0)


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """720p 的窗口：`docs/08` §6 的风险条目就在这个尺寸上量。"""
    base = tmp_path_factory.mktemp("jjs-draw")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1280, 720)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


# ---------------------------------------------------------------- 1. 菜单与版面

@requires_lib
def test_menu_has_the_draw_group_and_fits_the_chart_at_720p(app):
    """18 项全在、编号逐字对；菜单在 720p 下**装得进图表区**（两列的排版结论）。"""
    start(app)
    open_menu(app)
    ids = app.eval_js(
        "Array.from(document.querySelectorAll('%s button[data-id]'))"
        ".map(function(b){return b.getAttribute('data-id');})" % MENU)
    assert ids == EIGHTEEN, ids
    assert all(app.eval_js("!document.querySelector('%s').disabled" % sel(i)) for i in EIGHTEEN), \
        "有菜单项还是灰的"

    menu = box(app, MENU)
    wrap = box(app, '[data-id="chart.canvas"]')
    assert menu and wrap
    assert menu["h"] <= wrap["h"], \
        "720p 下菜单高 %.0f > 图表区高 %.0f（要两列排版）" % (menu["h"], wrap["h"])
    assert menu["bottom"] <= wrap["bottom"] + 1, \
        "菜单底边 %.0f 超出图表区 %.0f" % (menu["bottom"], wrap["bottom"])
    app.press("Escape")
    assert wait(app, lambda: not visible(app, "chart.menu"), 4), "ESC 没关掉菜单"


# ---------------------------------------------------------------- 2. 画出来、撤、删

@requires_lib
def test_four_kinds_undo_and_delete_move_the_snapshot_and_the_picture(app):
    """画四种 → 撤一次 → 删一次：`chart.drawings` 的条数与种类对得上。"""
    start(app)
    assert drawings(app) == [], "新一局不该带上一局的线"

    draw(app, "horizontal", ((0.40, 0.28),))
    draw(app, "trend", ((0.30, 0.34), (0.62, 0.22)))
    draw(app, "rect", ((0.44, 0.20), (0.74, 0.40)))
    draw(app, "golden", ((0.26, 0.22), (0.58, 0.46)))
    assert [row["kind"] for row in drawings(app)] == \
           ["horizontal", "trend", "rect", "golden"], drawings(app)
    assert wait(app, lambda: painted(app) == 4, 8), "图上只画出 %d 条（期望 4）" % painted(app)
    assert wait(app, lambda: "画线 4 条" in app.eval_js(
        "((document.querySelector('[data-test=\"chart.drawings\"]')||{}).textContent||'')"), 6), \
        "图例没写「画线 4 条」"

    # 黄金分割：五档比例逐字，价位落在两点之间，1.0 就是终点
    golden = drawings(app)[-1]
    assert [level["ratio"] for level in golden["levels"]] == [0.236, 0.382, 0.5, 0.618, 1.0]
    start_price, end_price = golden["points"][0]["price"], golden["points"][1]["price"]
    prices = [level["price"] for level in golden["levels"]]
    assert len(set(prices)) == 5, prices
    assert prices[-1] == pytest.approx(end_price, abs=0.01), "1.0 档就是终点"
    low, high = min(start_price, end_price), max(start_price, end_price)
    assert all(low - 0.01 <= price <= high + 0.01 for price in prices)

    # 撤销一次：最上面那条（黄金）走掉
    open_menu(app)
    app.click("menu.draw.undo")
    assert wait(app, lambda: [row["kind"] for row in drawings(app)]
                == ["horizontal", "trend", "rect"], 6), drawings(app)
    assert wait(app, lambda: painted(app) == 3, 6)

    # 删除一次：最近一条（矩形）走掉
    open_menu(app)
    app.click("menu.draw.delete")
    assert wait(app, lambda: [row["kind"] for row in drawings(app)]
                == ["horizontal", "trend"], 6), drawings(app)
    assert wait(app, lambda: painted(app) == 2, 6)
    assert wait(app, lambda: "画线 2 条" in app.eval_js(
        "((document.querySelector('[data-test=\"chart.drawings\"]')||{}).textContent||'')"), 6), \
        "图例没跟上（期望「画线 2 条」）"
    # 4 画各记一步、撤销吃掉 1 步、删除再记 1 步 → 剩 4 步
    assert int(app.snapshot()["chart"]["undo_depth"]) == 4, \
        "撤销栈应剩 4 步，实际 %r" % app.snapshot()["chart"]["undo_depth"]
    app.press("Escape")


@requires_lib
def test_eight_tools_are_all_listed_and_each_arms_its_own_hint(app):
    """八项都能进自己的取点态（单击的点一下就画，多点的等第二下）。"""
    start(app)
    labels = app.eval_js(
        "Array.from(document.querySelectorAll('%s button[data-id^=\"menu.draw.\"]'))"
        ".map(function(b){return b.textContent.trim().split(' ')[0];})" % MENU)
    # 十项：八种线 + 删除 + 撤销（标签的文字就是用户看到的那几个字）
    assert labels[:9] == ["水平线", "垂直线", "线段", "射线", "趋势线", "通道线",
                          "矩形", "黄金分割", "连续线段"], labels
    assert labels[9:] == ["删除画线", "撤销"], labels

    for tool in DRAW_TOOLS:
        open_menu(app)
        app.click("menu.draw." + tool)
        assert wait(app, lambda: visible(app, "mark.hint"), 4), tool + " 没进取点态"
        assert app.eval_js("JJS.menu.arms()") == "draw", tool + " 进错了模式"
        # 右键取消（`adr/0014`：不给线也能退出来）
        app.right_click("chart.canvas")
        assert wait(app, lambda: not visible(app, "mark.hint"), 4), tool + " 取消后提示条没收起"
        app.press("Escape")
        assert wait(app, lambda: not visible(app, "chart.menu"), 4)
    assert drawings(app) == [], "一条都没点，快照里不该有线"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))




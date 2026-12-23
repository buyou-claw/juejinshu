# -*- coding: utf-8 -*-
"""票 10 · 画线的界面那一半：复盘只读 + 入口整条移除 + 图例标出「日期不在图上」。

票面判据（界面侧两条，与 `test_draw_persist.py` 的内核侧两条配成一对）：

* **复盘只读**：结算之后的回看态，线还在图上（看得见），但工具轨不在、右键层里「画线」
  那一整列不在、长按拖动按住 450 ms 也拖不动（坐标一个字节不变）、浮动条不出来；
* **日期不在图上就不画**：存档里有一条日期不在这段行情里的线 → 图上少那一条
  （`[data-role="drawings"]` 的节点数不变），图例那一句补上「N 条日期不在图上」。

为什么走真界面：这两条判的是「入口在不在、拖得动不动」，只有真 DOM + 真触摸事件能回答；
内核那一半（坐标不变、`BAD_PHASE`）在 `test_draw_persist.py` 里。
"""
from __future__ import annotations

import json
import time

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

CAPS = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}
WINDOW = (1363, 909)          # 平板那一档（docs/05 §13）
LEGEND = '[data-test="chart.drawings"]'


@pytest.fixture()
def app(tmp_path):
    """一局：日线、画一条横线 + 一条三顶点的连续线。"""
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
        two_drawings(live)
        live.records = tmp_path / "records"        # 存档目录（doctor 用）
        yield live


# ---------------------------------------------------------------- helpers

def drawings(app: uiapp.App) -> list[dict]:
    return list(app.snapshot()["chart"]["drawings"])


def shapes(rows: list[dict]) -> list[dict]:
    return [{"id": row["id"], "kind": row["kind"],
             "points": [{"index": point["index"], "price": point["price"]}
                        for point in row["points"]]}
            for row in rows]


def at(app: uiapp.App, rx: float, ry: float) -> tuple[float, float]:
    box = app.bounding_box("chart.canvas")
    return box["x"] + box["width"] * rx, box["y"] + box["height"] * ry


def bar_pos(app: uiapp.App, offset: int, price_key: str) -> tuple[float, float]:
    """可见窗口里第 `offset` 根的 `(x, y)` —— 用图表自己的换算，不手算布局。"""
    got = app.eval_js("""(function(){
      var info = JJS.chart.windowInfo();
      var bars = (JJS.state.snap.chart.bars || []);
      var i = Math.min(bars.length - 1, info.from + %d);
      var bar = bars[i];
      return {x: JJS.chart.barX(i), y: JJS.chart.yOf(bar.%s)};
    })()""" % (offset, price_key))
    return float(got["x"]), float(got["y"])


def two_drawings(app: uiapp.App) -> None:
    """画一条横线 + 一条三顶点的连续线段（都走工具轨 + 真触摸）。"""
    app.click("draw.rail.h")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "horizontal", timeout=8)
    app.touch_tap_at(*bar_pos(app, 5, "h"))
    app.wait_until(lambda: len(drawings(app)) == 1, timeout=12)

    app.click("draw.rail.polyline")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "polyline", timeout=8)
    for rx, ry in ((0.30, 0.30), (0.42, 0.24), (0.54, 0.34)):
        app.touch_tap_at(*at(app, rx, ry))
    app.wait_until(lambda: len(drawings(app)) == 2
                   and len(drawings(app)[1]["points"]) == 3, timeout=15)
    app.eval_js("JJS.draw.finish(); JJS.draw.clearSelection();")
    app.wait_until(lambda: app.eval_js("JJS.draw.isArmed()") is False, timeout=8)


def settle(app: uiapp.App) -> None:
    """结算并走到「回看 K 线」那一屏（`phase=reviewing` + 实战屏在屏上）。

    顺序有讲究：先等**页面自己**收到 `reviewing` 那一帧，再 `setScreen('live')` ——
    反过来会被 `applySnapshot` 的「相位变了就清 `pinned`」拽回结算屏（那时量出来的是
    0×0 的画布，后面所有几何都是假的）。
    """
    app.command("train.finish", {"choice": "settle"})
    app.wait_until(lambda: app.eval_js("JJS.state.phase") == "reviewing", timeout=20)
    app.eval_js("JJS.setScreen('live')")           # 结算屏「回看 K 线」的那一步（pin 住）
    app.wait_until(lambda: app.eval_js(
        "(JJS.state && JJS.state.screen === 'live')"), timeout=20)
    app.wait_until(lambda: (app.bounding_box("chart.canvas") or {}).get("width", 0) > 100,
                   timeout=20)
    app.settle(0.3)


def column_hidden(app: uiapp.App) -> bool:
    """右键层里「画线」那一整列真的不摆了（`hidden` + 算出来的 display）。"""
    return bool(app.eval_js(
        "(function(){var b=document.querySelector('[data-id=\"menu.draw.horizontal\"]');"
        "if (!b) return null; var col=b.closest('.ctx-col');"
        "return !!(col && col.hidden && getComputedStyle(col).display === 'none');})()"))


def drawn_nodes(app: uiapp.App) -> int:
    return int(app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"drawings\"] [data-drawing-id]')"
        ".length") or 0)


def legend(app: uiapp.App) -> str:
    return str(app.eval_js(
        "(function(){var el=document.querySelector(%r);"
        "return el ? String(el.textContent).trim() : '';})()" % LEGEND))


def long_press_drag(app: uiapp.App, x: float, y: float, dy: float,
                    *, hold: float = 0.45, steps: int = 4) -> None:
    """按住 450 ms（>350ms 的长按）再往下拖，松手 —— 与 `test_tablet_draw_edit` 同口径。"""
    app.touch_press(x, y)
    time.sleep(hold)
    for step in range(1, steps + 1):
        app.touch_move(x, y + dy * step / steps)
    app.touch_release()


# ---------------------------------------------------------------- 1. 复盘画线同构（adr/0028）

def test_review_keeps_lines_and_allows_identical_drawing_ux(app):
    """结算之后：线还在，工具轨 / 右键画线 / 装填 / 长按拖动与局内完全一致（`adr/0028`）。"""
    before = shapes(drawings(app))
    assert [row["kind"] for row in before] == ["horizontal", "polyline"]
    settle(app)

    # 看得见：快照 + 图上真有那两个节点，且交易动作仍收起（复盘不能下单）
    assert shapes(drawings(app)) == before, "复盘里必须还能看见这一局画过什么"
    assert drawn_nodes(app) == 2
    assert app.eval_js(
        "(function(){var t=document.querySelector('[data-test=\"action.trade\"]');"
        "return !!(t && t.hidden);})()") is True

    # 入口都在：工具轨（含线段）、右键画线整列
    assert app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"draw.rail\"]');"
        "return !!(el && !el.hidden);})()"), "复盘态工具轨必须保留（与局内一致）"
    assert not column_hidden(app), "右键层里「画线」那一整列复盘态也可用"

    # 装填、拖两点加一条线段 + 长按拖动折线：与局内完全一致
    app.click("draw.rail.segment")
    app.wait_until(lambda: app.eval_js("JJS.draw.armedTool()") == "segment", timeout=8)
    assert app.eval_js("JJS.draw.isArmed()") is True
    app.eval_js("JJS.draw.feedPoint(10, 10.2); JJS.draw.feedPoint(20, 10.8);")
    app.wait_until(lambda: len(drawings(app)) == 3, timeout=8)
    assert drawings(app)[-1]["kind"] == "segment"

    row = drawings(app)[1]
    mid = app.eval_js("({x: (JJS.chart.barX(%d) + JJS.chart.barX(%d)) / 2,"
                      " y: (JJS.chart.yOf(%s) + JJS.chart.yOf(%s)) / 2})"
                      % (row["points"][0]["index"], row["points"][1]["index"],
                         row["points"][0]["price"], row["points"][1]["price"]))
    long_press_drag(app, float(mid["x"]), float(mid["y"]), 90.0)
    app.wait_until(lambda: len(drawings(app)) == 3 and before[1] not in shapes(drawings(app)), timeout=8)
    assert app.wait_until(lambda: "画线 3 条" in legend(app), timeout=6), legend(app)

    # 撤销可退回拖动 / 线段
    app.click("draw.rail.undo")
    app.settle(0.4)
    assert int(app.snapshot()["chart"]["undo_depth"]) >= 1


# ---------------------------------------------------------------- 2. 日期不在图上

def test_a_line_outside_this_window_is_not_drawn_and_the_legend_says_so(app):
    """存档里多一条日期不在图上的线：图上不画它，图例那一句标出条数。"""
    before = shapes(drawings(app))
    settle(app)
    detail_path = app.records / "jyRec1.json"
    detail = json.loads(detail_path.read_text("utf-8"))
    detail["resume"]["drawings"].append(
        {"id": 99, "kind": "horizontal", "period": "1d", "levels": [],
         "points": [{"date": 29990101, "price": 10.0}]})
    detail_path.write_text(json.dumps(detail, ensure_ascii=False, indent=1), "utf-8")

    app.command("archive.resume", {"id": "B1"})
    app.wait_until(lambda: app.snapshot().get("phase") == "training", timeout=25)
    app.eval_js("JJS.setScreen('live')")
    app.settle(0.4)

    chart = app.snapshot()["chart"]
    assert len(chart["drawings"]) == 3, "那一条仍要在 `chart.drawings` 里（图例要数得到）"
    assert chart["drawings_missing"] == 1
    assert shapes(chart["drawings"][:-1]) == before, "原来的两条一条不少"
    assert chart["drawings"][-1]["visible"] is False
    assert drawn_nodes(app) == 2, "日期不在图上那一条不许画（画半条比不画更糟）"
    assert "1 条日期不在图上" in legend(app), legend(app)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

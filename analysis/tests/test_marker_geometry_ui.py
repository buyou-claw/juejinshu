# -*- coding: utf-8 -*-
"""票 10 · 买卖点重做（真内核 + 真 headless Edge + 真资源库）。

票面七条判据里能观察到的部分（`.scratch/release-1.0/issues/10-markers-rework.md`）：

1. 标记锚在**该根 K 线 low 的下沿外侧**：盒子底边 - low 的像素位置 ∈ [6, 20]
   （真几何：`JJS.chart.yOf(low)` 与 `getBoundingClientRect()` 同一次 eval 取回，
   不量 CSS 字符串）；
2. 三角 18px、命中盒 ≥28×28（触摸态 48×48）；
3. 四向可分：买开/卖平实心、卖开/买平空心 + 虚线边；向上/向下分方向；
   颜色仍红涨绿跌（读 computed style，不读类名）；
4. 有理由的 6px 圆点在角上、不与三角重叠；
5. 同一根两笔按 +6px 阶梯错开，各自有独占命中点、各自点开自己的气泡；
6. 气泡锚在标记**下方 8px**，不遮住刚看的那根 K 线；开/收/双击编辑/删除成交的行为不变；
7. 夜间主题下标记与图表底色的对比度 ≥ 3:1（token 断言）+ 出窗贴边（`data-test="marker.clip"`）不回归。

**几何口径**：`chart.marker` 是 DOM 按钮（不是 SVG），所有读数都走
`getBoundingClientRect()`；主图上下沿取 `svg.chart-svg [data-pane="main"]` 的盒子
（与 `test_minute_marker_ui.py` 同一套取法）。读数一律**一次 eval 拿全**（`docs/05` T5）。
"""
from __future__ import annotations

import json
import re
import sys

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

#: 分钟/日线都完整的一只票（与 `test_minute_marker_ui` 同一只）
CODE = "sh600004"
SEED = 20260110
SPAN = 313
QTY = 100


# ---------------------------------------------------------------- 读数（一 eval 拿全）


_MARKER_JS = r"""
(function (seq, low) {
  var el = document.querySelector('[data-id="chart.marker"][data-seq="' + seq + '"]');
  if (!el) return null;
  var r = el.getBoundingClientRect();
  var shape = el.querySelector('.marker-shape');
  var sr = shape ? shape.getBoundingClientRect() : null;
  var poly = el.querySelector('.marker-shape polygon');
  var pc = poly ? getComputedStyle(poly) : null;
  var lead = el.querySelector('.marker-lead');
  var lr = lead ? lead.getBoundingClientRect() : null;
  var dot = el.querySelector('.marker-dot');
  var dr = dot ? dot.getBoundingClientRect() : null;
  var tip = el.querySelector('[data-test="marker.clip"]');
  var tr = tip ? tip.getBoundingClientRect() : null;
  var pane = document.querySelector('svg.chart-svg [data-pane="main"]');
  var pb = pane ? pane.getBoundingClientRect() : null;
  return {
    seq: el.getAttribute('data-seq'),
    index: el.getAttribute('data-index'),
    side: el.getAttribute('data-side'),
    fill: el.getAttribute('data-fill'),
    point: el.getAttribute('data-point'),
    clip: el.getAttribute('data-clip'),
    hasReason: el.getAttribute('data-has-reason'),
    collapsed: el.getAttribute('data-collapsed'),
    top: r.top, bottom: r.bottom, left: r.left, right: r.right,
    width: r.width, height: r.height, cx: r.left + r.width / 2,
    shapeW: sr ? sr.width : null, shapeH: sr ? sr.height : null,
    shapeTop: sr ? sr.top : null, shapeBottom: sr ? sr.bottom : null,
    shapeLeft: sr ? sr.left : null, shapeRight: sr ? sr.right : null,
    polyFill: pc ? pc.fill : null,
    polyDash: pc ? pc.strokeDasharray : null,
    shapeTransform: shape ? getComputedStyle(shape).transform : null,
    color: getComputedStyle(el).color,
    leadW: lr ? lr.width : null, leadH: lr ? lr.height : null,
    leadStyleW: lead ? getComputedStyle(lead).width : null,
    leadShown: !!(lead && getComputedStyle(lead).display !== 'none'),
    dotW: dr ? dr.width : null, dotH: dr ? dr.height : null,
    dotTop: dr ? dr.top : null, dotBottom: dr ? dr.bottom : null,
    dotLeft: dr ? dr.left : null, dotRight: dr ? dr.right : null,
    dotShown: !!(dot && getComputedStyle(dot).display !== 'none'),
    tip: tip ? String(tip.textContent || '') : '',
    tipShown: !!(tr && tr.width > 0),
    yLow: (low == null) ? null : JJS.chart.yOf(low),
    panelTop: pb ? pb.top : null,
    panelBottom: pb ? pb.bottom : null
  };
})(%s, %s)
"""

_OWN_POINT_JS = r"""
(function (seq) {
  var el = document.querySelector('[data-id="chart.marker"][data-seq="' + seq + '"]');
  if (!el) return null;
  var r = el.getBoundingClientRect();
  var x = r.left + r.width / 2;
  for (var y = Math.ceil(r.top) + 1; y < Math.floor(r.bottom); y += 1) {
    var hit = document.elementFromPoint(x, y);
    var m = hit && hit.closest ? hit.closest('[data-id="chart.marker"]') : null;
    if (m === el) return {x: x, y: y};
  }
  return null;
})(%s)
"""

_BUBBLE_JS = r"""
(function () {
  var b = document.querySelector('[data-id="note.bubble"]');
  if (!b || b.hidden) return null;
  var r = b.getBoundingClientRect();
  return {top: r.top, bottom: r.bottom, left: r.left, width: r.width,
          hidden: b.hidden, editing: b.getAttribute('data-editing')};
})()
"""

_CONTRAST_JS = r"""
(function () {
  function rgb(text) {
    var m = String(text || '').match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    var parts = m[1].split(',').map(function (v) { return parseFloat(v); });
    return [parts[0], parts[1], parts[2]];
  }
  function lum(c) {
    var out = c.map(function (v) {
      v = v / 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2];
  }
  var marker = document.querySelector('[data-id="chart.marker"]');
  var probe = document.createElement('span');
  probe.style.position = 'absolute';
  probe.style.visibility = 'hidden';
  probe.style.color = 'var(--chart-bg)';
  document.body.appendChild(probe);
  var bg = rgb(getComputedStyle(probe).color);
  probe.remove();
  var fg = marker ? rgb(getComputedStyle(marker).color) : null;
  if (!fg || !bg) return null;
  var a = lum(fg), b = lum(bg);
  return {theme: document.body.dataset.theme, fg: fg, bg: bg,
          ratio: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)};
})()
"""


def _rgb(text: str) -> tuple[float, float, float]:
    m = re.search(r"rgba?\(([^)]+)\)", str(text or ""))
    assert m, "不是 rgb 颜色：%r" % (text,)
    parts = [float(v) for v in m.group(1).split(",")[:3]]
    assert len(parts) == 3
    return (parts[0], parts[1], parts[2])


def _hex_rgb(text: str) -> tuple[float, float, float]:
    value = str(text or "").strip()
    assert re.fullmatch(r"#[0-9a-fA-F]{6}", value), "不是 6 位 hex 颜色：%r" % (value,)
    return (float(int(value[1:3], 16)), float(int(value[3:5], 16)), float(int(value[5:7], 16)))


# ---------------------------------------------------------------- 开局 / 下单


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-marker-geometry")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


def _start(app: uiapp.App, allow_short: bool = False) -> None:
    """开一局固定的票；上一局先收掉（与 `test_minute_marker_ui._start` 同一条路）。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=8), \
            "上一局没收拾干净"
    app.eval_js("JJS.state.pinned = null")
    assert app.command("train.start", {"cash": 100000, "span_days": SPAN,
                                       "allow_short": allow_short, "hide_date": False,
                                       "hide_name": True, "random_pick": False,
                                       "symbol": CODE}).get("ok") is True
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=10), \
        "开局没切到实战屏"


def _next(app: uiapp.App) -> None:
    before = int(app.snapshot()["session"]["index"])
    app.click("replay.next")
    assert app.wait_until(
        lambda: int(app.snapshot()["session"]["index"]) == before + 1, timeout=8), \
        "「下一根」没推进"


def _next_with_lower_wick(app: uiapp.App, tries: int = 12) -> dict:
    """推进到一根下影线够长的 K 线（low 到 close 的真实像素 > 7px）。

    引线从成交价拉到三角上沿；三角上沿在 low 上方 6px，所以下影线短于 6px 时
    引线按设计就不画（被三角盖住）。这里挑一根真的画得出的。
    """
    for _ in range(tries):
        _next(app)
        bar = app.snapshot()["chart"]["bars"][-1]
        if not (float(bar["c"]) > float(bar["l"])):
            continue
        gap = app.eval_js("JJS.chart.yOf(%r) - JJS.chart.yOf(%r)"
                          % (float(bar["l"]), float(bar["c"])))
        if gap is not None and float(gap) > 7.0:
            return bar
    raise AssertionError("推进 %d 根都没遇到下影线够长的 K 线（引线用例的前提）" % tries)


def _fill(app: uiapp.App, side: str, price: float | None = None,
          count: int | None = None) -> dict:
    """真命令提交一单（`order.submit` 与下单框同一个域层入口）；等成交与标记都上屏。"""
    snap = app.snapshot()
    if price is None:
        price = float(snap["session"]["bar"]["close"])
    before = len(snap["trades"])
    res = app.command("order.submit", {"side": side, "qty": QTY, "price": price})
    assert res.get("ok") is True, res
    want = before + 1 if count is None else int(count)
    assert app.wait_until(lambda: len(app.snapshot()["trades"]) == want, timeout=8), \
        "成交笔数没到 %d（%s @ %.2f）" % (want, side, price)
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-id=\"chart.marker\"]').length") == want,
        timeout=8), "图上的标记数没到 %d" % want
    return app.snapshot()


def _marker(app: uiapp.App, seq: int) -> dict:
    """一个标记的全部外部可观察读数（盒子 / 三角 / 引线 / 圆点 / 主图框 / low 的 y）。"""
    snap = app.snapshot()
    row = next((m for m in snap["chart"]["markers"]
                if str(m.get("seq")) == str(seq)), None)
    assert row is not None, "快照里没有 seq=%r 的标记" % (seq,)
    index = row.get("chart_index")
    assert index is not None, "seq=%r 的 chart_index 是 null（这一根不在窗口里）" % (seq,)
    low = float(snap["chart"]["bars"][int(index)]["l"])
    got = app.eval_js(_MARKER_JS % (json.dumps(str(int(seq))), json.dumps(low)))
    assert got is not None, "图上没有 seq=%r 的标记" % (seq,)
    got["low"] = low
    got["chart_index"] = int(index)
    return got


def _own_point(app: uiapp.App, seq: int) -> dict:
    got = app.eval_js(_OWN_POINT_JS % json.dumps(str(int(seq))))
    assert got is not None, \
        "seq=%r 的标记没有独占命中点（被同一根上的另一笔整个盖住了）" % (seq,)
    return got


def _bubble(app: uiapp.App) -> dict | None:
    return app.eval_js(_BUBBLE_JS)


# ---------------------------------------------------------------- 1 锚在下沿外侧

def test_marker_hangs_below_the_bar_low_and_the_hit_box_is_28(app):
    """判据 1+2：盒底在 low 下方 6–20px；命中盒 ≥28×28、三角 18px。"""
    _start(app)
    for _ in range(3):
        _next(app)
    bar = _next_with_lower_wick(app)
    got = _fill(app, "buy")
    marker = _marker(app, int(got["trades"][-1]["seq"]))
    print("[10] 几何读数=%s" % json.dumps(marker, ensure_ascii=False))

    assert marker["yLow"] is not None
    gap = marker["bottom"] - marker["yLow"]
    assert 6.0 <= gap <= 20.0, \
        "标记盒底离 K 线 low 应是 6-20px，实际 %.1fpx（盒底 %.1f / low %.1f）" % (
            gap, marker["bottom"], marker["yLow"])
    print("[10] 盒底-low = %.1fpx" % gap)

    assert marker["width"] >= 28.0 and marker["height"] >= 28.0, \
        "命中盒应 ≥28×28，实际 %.1f×%.1f" % (marker["width"], marker["height"])
    assert marker["shapeW"] == pytest.approx(18.0) \
        and marker["shapeH"] == pytest.approx(18.0), \
        "三角本体应是 18px，实际 %r×%r" % (marker["shapeW"], marker["shapeH"])
    assert marker["side"] == "buy" and marker["fill"] == "solid" \
        and marker["point"] == "up", "买开 = 实心向上：%r" % (marker,)
    assert marker["leadStyleW"] == "1px", \
        "引线应是 1px 宽，实际 %r" % (marker["leadStyleW"],)
    # `_next_with_lower_wick` 保证收盘价高于最低价：这一笔一定画得出引线
    assert float(bar["c"]) > marker["low"] + 0.01
    assert marker["leadShown"] is True and marker["leadH"] > 0.5, \
        "成交价高于 low 却没画引线：shown=%r h=%r" % (
            marker["leadShown"], marker["leadH"])
    # 盒子整个留在主图区内（贴边/钳位口径不变）
    assert marker["top"] >= marker["panelTop"] - 0.5
    assert marker["bottom"] <= marker["panelBottom"] + 0.5


# ---------------------------------------------------------------- 2 四向可分

def test_four_sides_are_distinguishable_by_shape_and_direction(app):
    """判据 3：四向在 DOM/computed style 上分得开，颜色仍红涨绿跌。"""
    _start(app, allow_short=True)
    _next(app)
    _fill(app, "buy")
    _next(app)
    _fill(app, "sell")
    _fill(app, "short")
    _next(app)
    got = _fill(app, "cover")
    assert [t["action"] for t in got["trades"]] == ["买开仓", "卖平仓", "卖开仓", "买平仓"]

    up = _hex_rgb(app.eval_js(
        "getComputedStyle(document.body).getPropertyValue('--up')"))
    down = _hex_rgb(app.eval_js(
        "getComputedStyle(document.body).getPropertyValue('--down')"))
    want = {"buy": ("solid", "up", up), "sell": ("solid", "down", down),
            "short": ("hollow", "down", up), "cover": ("hollow", "up", down)}
    seen = {}
    for trade in got["trades"]:
        marker = _marker(app, int(trade["seq"]))
        print("[10] %s → %s" % (trade["seq"], json.dumps(marker, ensure_ascii=False)))
        fill, point, color = want[marker["side"]]
        assert marker["fill"] == fill, "%s 应是 %s，实际 %r" % (
            marker["side"], fill, marker["fill"])
        assert marker["point"] == point, "%s 的三角应朝 %s，实际 %r" % (
            marker["side"], point, marker["point"])
        assert _rgb(marker["color"]) == color, \
            "%s 的颜色应是 %r，实际 %r" % (marker["side"], color, marker["color"])
        if fill == "solid":
            assert _rgb(marker["polyFill"]) == color, \
                "实心三角的 fill 应是当前色：%r" % (marker["polyFill"],)
            assert str(marker["polyDash"]).strip() in ("none", ""), \
                "实心三角不该有虚线边：%r" % (marker["polyDash"],)
        else:
            assert str(marker["polyFill"]).strip() == "none" \
                or marker["polyFill"].startswith("rgba(0, 0, 0, 0"), \
                "空心三角不该填色：%r" % (marker["polyFill"],)
            assert str(marker["polyDash"]).strip() not in ("none", ""), \
                "空心三角要有虚线边：%r" % (marker["polyDash"],)
        if point == "up":
            assert marker["shapeTransform"] in ("none", "matrix(1, 0, 0, 1, 0, 0)"), \
                "向上的三角不该旋转：%r" % (marker["shapeTransform"],)
        else:
            assert marker["shapeTransform"] == "matrix(-1, 0, 0, -1, 0, 0)", \
                "向下的三角要转 180°：%r" % (marker["shapeTransform"],)
        seen[marker["side"]] = (fill, point)
    assert seen == {"buy": ("solid", "up"), "sell": ("solid", "down"),
                    "short": ("hollow", "down"), "cover": ("hollow", "up")}


# ---------------------------------------------------------------- 3 有理由的圆点

def test_reason_dot_is_6px_in_the_corner_and_clear_of_the_triangle(app):
    """判据 4：6px 圆点在角上，矩形与三角不相交。"""
    _start(app)
    _next(app)
    got = _fill(app, "buy")
    seq = int(got["trades"][-1]["seq"])
    assert app.command("note.save", {"seq": seq, "text": "理由"}).get("ok") is True
    marker = app.expect(lambda: _marker(app, seq),
                        lambda got_: got_["hasReason"] == "1", what="标记变成「有理由」")
    print("[10] 圆点=%s" % json.dumps(marker, ensure_ascii=False))
    assert marker["dotShown"] is True
    assert marker["dotW"] == pytest.approx(6.0) and marker["dotH"] == pytest.approx(6.0), \
        "提示点应是 6px，实际 %r×%r" % (marker["dotW"], marker["dotH"])
    overlap_x = min(marker["dotRight"], marker["shapeRight"]) - max(marker["dotLeft"],
                                                                    marker["shapeLeft"])
    overlap_y = min(marker["dotBottom"], marker["shapeBottom"]) - max(marker["dotTop"],
                                                                      marker["shapeTop"])
    assert overlap_x <= 0.5 or overlap_y <= 0.5, \
        "圆点压到三角上了（重叠 %.1f×%.1f）" % (overlap_x, overlap_y)


# ---------------------------------------------------------------- 4 同根多笔

def test_two_fills_on_the_same_bar_cascade_and_each_opens_its_own_bubble(app):
    """判据 5：同根两笔按 6px 阶梯错开，各自有独占命中点、各自点开自己的气泡。

    几何口径（为什么这里断言的是「阶梯 + 独占命中带」而不是「两个 28px 盒不相交」）：
    28px 的命中盒 + 6px 的阶梯，两盒必然重叠 22px；要让两个盒不相交，盒底差至少 28px，
    第二笔就会落到 low 下方 40px 以外，违反同一张票的「盒底在 6–20px 内」。
    票面两个数（+6px、盒底 6–20px）同时成立时，能保证的是：两笔不重合、各自的
    露出带仍能被 `elementFromPoint` 只认自己（`_own_point`），并且各点各开。
    """
    _start(app)
    _next(app)
    _fill(app, "buy")
    got = _fill(app, "buy")
    assert got["trades"][0]["seq"] != got["trades"][1]["seq"]
    assert got["chart"]["markers"][0]["chart_index"] == \
        got["chart"]["markers"][1]["chart_index"], "两笔要落在同一根上（本用例的前提）"

    first = _marker(app, int(got["trades"][0]["seq"]))
    second = _marker(app, int(got["trades"][1]["seq"]))
    print("[10] 同根两笔=%s / %s" % (json.dumps(first, ensure_ascii=False),
                                     json.dumps(second, ensure_ascii=False)))
    assert second["top"] - first["top"] == pytest.approx(6.0, abs=0.2), \
        "第二笔应比第一笔低 6px，实际 %.1f" % (second["top"] - first["top"])
    for marker in (first, second):
        gap = marker["bottom"] - marker["yLow"]
        assert 6.0 <= gap <= 20.0, "同根每一笔的盒底都落在 6–20px 内，实际 %.1f" % gap
    assert not (first["left"] == second["left"] and first["top"] == second["top"]), \
        "两笔不许画在同一个位置上"

    # 各有独占命中点：elementFromPoint 在这 1px 采样里只认它自己
    p1 = _own_point(app, int(got["trades"][0]["seq"]))
    p2 = _own_point(app, int(got["trades"][1]["seq"]))
    print("[10] 独占命中点=%r / %r" % (p1, p2))

    # 真点第一笔的独占带 → 开的是第一笔；再点第二笔 → 换成第二笔
    app.click_xy(p1["x"], p1["y"])
    assert app.wait_until(
        lambda: ((app.snapshot().get("dialogs") or {}).get("note") or {}).get("seq")
        == int(got["trades"][0]["seq"]), timeout=8), "点第一笔的独占带没开出它的气泡"
    app.click_xy(p2["x"], p2["y"])
    assert app.wait_until(
        lambda: ((app.snapshot().get("dialogs") or {}).get("note") or {}).get("seq")
        == int(got["trades"][1]["seq"]), timeout=8), "点第二笔没换成它的气泡"


# ---------------------------------------------------------------- 5 气泡锚点 / 行为不变

def test_bubble_anchors_8px_under_the_marker_and_behaves_as_before(app):
    """判据 6：气泡在标记下方 8px、不遮那根 K 线；开/收/双击/删除成交的行为不变。"""
    _start(app)
    _next(app)
    got = _fill(app, "buy")
    seq = int(got["trades"][-1]["seq"])
    marker = _marker(app, seq)

    app.click("chart.marker")
    bubble = app.expect(lambda: _bubble(app), lambda got_: bool(got_), what="点标记开气泡")
    print("[10] 气泡=%s（标记底 %.1f）" % (json.dumps(bubble, ensure_ascii=False),
                                          marker["bottom"]))
    assert bubble["top"] - marker["bottom"] == pytest.approx(8.0, abs=1.0), \
        "气泡应锚在标记下方 8px，实际 %.1fpx" % (bubble["top"] - marker["bottom"])
    assert bubble["top"] > marker["yLow"], \
        "气泡压住了刚看的那根 K 线（气泡顶 %.1f ≤ low %.1f）" % (
            bubble["top"], marker["yLow"])

    # 再点一次收起
    app.click("chart.marker")
    assert app.wait_until(lambda: _bubble(app) is None, timeout=8), "再点一次没收起"

    # 双击进编辑 → 保存 → 圆点出现
    app.double_click("chart.marker")
    assert app.wait_until(
        lambda: app.eval_js(
            "(function(){var b=document.querySelector('[data-id=\"note.bubble\"]');"
            "return !!b && !b.hidden && b.getAttribute('data-editing')==='1';})()"),
        timeout=8), "双击没进编辑"
    app.type_text("note.editor", "票 10 的理由")
    app.click("note.save")
    assert app.wait_until(lambda: _bubble(app) is None, timeout=8), "保存后气泡没收起"
    assert app.wait_until(
        lambda: _marker(app, seq)["hasReason"] == "1", timeout=8), "保存后没有「有理由」"

    # 删除成交 → 标记与气泡一起消失（既有行为）
    app.click("chart.marker")
    assert app.wait_until(lambda: _bubble(app) is not None, timeout=8), "再点没开气泡"
    assert app.command("trade.delete", {"seq": seq}).get("ok") is True
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-id=\"chart.marker\"]').length") == 0,
        timeout=8), "删掉成交后标记还在"
    assert app.wait_until(lambda: _bubble(app) is None, timeout=8), "删掉成交后气泡还在"


# ---------------------------------------------------------------- 6 夜间对比度

def test_markers_stay_readable_in_the_night_theme(app):
    """判据 7：夜间 token 下标记颜色与图表底色的对比度 ≥ 3:1。"""
    _start(app)
    _next(app)
    _fill(app, "buy")
    if app.eval_js("document.body.dataset.theme") != "day":
        app.click("theme.toggle")
        assert app.wait_until(
            lambda: app.eval_js("document.body.dataset.theme") == "day", timeout=5)
    day = app.eval_js(_CONTRAST_JS)
    app.click("theme.toggle")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.theme") == "night", timeout=5), \
        "没切到夜间主题"
    night = app.eval_js(_CONTRAST_JS)
    print("[10] 对比度 day=%s night=%s" % (json.dumps(day), json.dumps(night)))
    assert night["theme"] == "night"
    assert night["ratio"] >= 3.0, \
        "夜间标记与图表底色对比度只有 %.2f:1（%r on %r）" % (
            night["ratio"], night["fg"], night["bg"])
    assert _rgb("rgb(%d,%d,%d)" % tuple(night["fg"])) != \
        _rgb("rgb(%d,%d,%d)" % tuple(day["fg"])), "夜间没有换标记色 token"
    # 恢复日间，别把主题留给后面的用例
    app.click("theme.toggle")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.theme") == "day", timeout=5)


# ---------------------------------------------------------------- 7 出窗贴边不回归

def test_a_fill_outside_the_window_still_pins_and_keeps_the_clip_arrow(app):
    """判据 5（既有行为）：成交价在可见区间外时贴边 + `data-test="marker.clip"`。"""
    _start(app)
    _to_daily(app)
    _next(app)
    app.command("chart.zoom", {"visible": 30})
    got = app.expect(lambda: app.snapshot(),
                     lambda snap: int(snap["chart"]["zoom"]["visible"]) <= 30,
                     what="缩到 30 根")
    window = got["chart"]["bars"][-int(got["chart"]["zoom"]["visible"]):]
    floor = min(float(row["l"]) for row in window)
    typed = round(floor * 0.95, 2)
    assert 0 < typed < floor
    _fill(app, "buy", price=typed)
    marker = app.expect(lambda: _marker(app, int(app.snapshot()["trades"][-1]["seq"])),
                        lambda got_: got_["clip"] == "below", what="出窗贴下沿")
    print("[10] 出窗=%s" % json.dumps(marker, ensure_ascii=False))
    assert marker["tip"].strip() == "▼", "贴下沿要有朝下的小箭头：%r" % (marker["tip"],)
    assert marker["tipShown"] is True, "小箭头要真的画出来"
    assert abs(marker["bottom"] - marker["panelBottom"]) <= 1.5, \
        "贴边要真的贴住下沿：bottom=%.1f，下沿=%.1f" % (
            marker["bottom"], marker["panelBottom"])
    assert marker["top"] >= marker["panelTop"] - 0.5


def _to_daily(app: uiapp.App) -> None:
    app.click("chart.period.1d")
    assert app.wait_until(
        lambda: app.snapshot()["chart"]["period"] == "1d", timeout=8), "切日线没生效"


# ---------------------------------------------------------------- 8 触摸态

def test_touch_mode_keeps_its_bigger_48px_hit_box(tmp_path):
    """判据 2（触摸态另算）：盒子 48×48，三角仍是 18。"""
    with uiapp.App(root=tmp_path / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1200, 800),
                   env={"JJS_CAPABILITIES": "touch=1,dpi=2"}) as touch:
        touch.wait_for("train.start", timeout=20)
        _start(touch)
        _next(touch)
        got = _fill(touch, "buy")
        marker = _marker(touch, int(got["trades"][-1]["seq"]))
        print("[10] 触摸态=%s" % json.dumps(marker, ensure_ascii=False))
        assert marker["width"] == pytest.approx(48.0), \
            "触摸态命中盒应是 48，实际 %r" % (marker["width"],)
        assert marker["height"] == pytest.approx(48.0)
        assert marker["shapeW"] == pytest.approx(18.0) \
            and marker["shapeH"] == pytest.approx(18.0), \
            "触摸态三角仍是 18px（不新增第二套尺寸）"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

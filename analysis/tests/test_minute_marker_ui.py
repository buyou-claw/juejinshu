# -*- coding: utf-8 -*-
"""票 03 · 标记画在哪（界面半边：真内核 + 真 headless Edge + 真资源库）。

票面三条判据的**可观察产物**（`.scratch/tablet-ux-2026-12-03/issues/03-分钟成交与标记.md`）：

1. 5 分档买入后 `chart.markers` 有一条 `chart_index` 非空，且那一根的时间 = 下单时游标所在根
   —— 除了快照，还要在**画布上**横着对准那一根（`.marker` 的中心 x == `JJS.chart.barX`）；
2. 切到日线，同一笔的 `chart_index` 指向当日那根，标记跟着换位置；
3. 成交价落在**可见价格区间外**时：标记仍然整个待在主图区（`[data-pane="main"]` 的上下沿
   之间），并且带一个「在窗口外」的小箭头（`data-clip` + 标记里的 `marker.clip` 箭头）。

几何读数都在**一次 `eval_js`** 里取回（T5：分两次读，中间那一拍重绘会把状态换掉）。
断言只读用户看得见的东西：快照字段、标记盒子与主图框的位置关系。
"""
from __future__ import annotations

import json
import sys

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

#: 分钟完整的一只票（`test_minute_lazy_ui` 同一只：分钟到 2026-02-27）
FULL_CODE = "sh600004"
SEED = 20260110
SPAN = 313

#: 标记盒子的读数：位置、主图框、贴边方向、箭头字符、以及「它该在哪一根」的横坐标。
_MARKER_JS = r"""
(function (idx, seq) {
  var sel = seq ? '[data-id="chart.marker"][data-seq="' + seq + '"]'
                : '[data-id="chart.marker"]';
  var el = document.querySelector(sel);
  if (!el) return null;
  var r = el.getBoundingClientRect();
  var pane = document.querySelector('svg.chart-svg [data-pane="main"]');
  var pb = pane ? pane.getBoundingClientRect() : null;
  var tip = el.querySelector('[data-test="marker.clip"]');
  var want = (JJS.chart && JJS.chart.barX) ? JJS.chart.barX(idx) : null;
  return {
    seq: el.getAttribute('data-seq'),
    cx: r.left + r.width / 2, cy: r.top + r.height / 2,
    top: r.top, bottom: r.bottom, width: r.width, height: r.height,
    panelTop: pb ? pb.top : null, panelBottom: pb ? pb.bottom : null,
    clip: el.getAttribute('data-clip'),
    arrow: tip ? String(tip.textContent || '') : '',
    arrowShown: !!(tip && tip.getBoundingClientRect().width > 0),
    wantX: want
  };
})(%d, %s)
"""


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-minute-marker")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


# ---------------------------------------------------------------- 工具

def _start(app: uiapp.App) -> None:
    """开一局固定的（分钟完整的）票；上一局先收掉。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=8), \
            "上一局没收拾干净"
    app.eval_js("JJS.state.pinned = null")
    assert app.command("train.start", {"cash": 100000, "span_days": SPAN,
                                       "allow_short": False, "hide_date": False,
                                       "hide_name": True, "random_pick": False,
                                       "symbol": FULL_CODE}).get("ok") is True
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=10), \
        "开局没切到实战屏"


def _to_period(app: uiapp.App, period: str) -> dict:
    app.click("chart.period." + period)
    assert app.wait_until(lambda: app.snapshot()["chart"]["period"] == period, timeout=10), \
        "切到 %s 没生效" % period
    return app.snapshot()


def _view_bar(app: uiapp.App) -> dict:
    """视图游标那一根（`chart.bars` 的末根 = 游标所在根，`docs/08` §5）。"""
    bars = app.snapshot()["chart"]["bars"]
    assert bars, "这个周期一根都没有"
    return bars[-1]


def _next(app: uiapp.App) -> None:
    """点一次「下一根」并等**视图游标**真的前进一格。

    回填后 5 分钟档是一整段（`sh600004` 约 3.7 万根），连点三次不等的写法会在
    两次点击之间撞上重画、丢输入（`docs/05` T5 / §8：等终态，不重试断言）。
    """
    before = int(app.snapshot()["chart"]["view"]["index"])
    app.click("replay.next")
    assert app.wait_until(
        lambda: int(app.snapshot()["chart"]["view"]["index"]) == before + 1, timeout=8), \
        "「下一根」没把视图游标推前一格（%d → %r）" % (
            before, app.snapshot()["chart"]["view"]["index"])


def _minute_of(stamp: str) -> int:
    """`"YYYY-MM-DD HH:MM"` → `HHMM`（分钟 K 的 `bar_time` 就是它）。"""
    assert len(stamp) == 16 and stamp[10] == " " and stamp[13] == ":", \
        "分钟档的 `chart.bars[].t` 是 `YYYY-MM-DD HH:MM`：%r" % (stamp,)
    return int(stamp[11:13] + stamp[14:16])


def _fill_price(app: uiapp.App, price: float) -> None:
    """把下单框里的价格改成 `price`。

    `cdp.type_text` 走 `Input.insertText`（**插入**不是覆盖），进数字框会拼在旧值后面；
    这里改成「先选中再输入」的同一件事：写 value + 发一次 `input`，提交仍是真点击。
    """
    app.eval_js(
        "(function () { var el = document.querySelector('[data-id=\"order.price\"]');"
        " el.focus(); el.value = %s;"
        " el.dispatchEvent(new Event('input', {bubbles: true})); })()"
        % json.dumps("%.2f" % float(price)))


def _buy_through_the_dialog(app: uiapp.App, price: float | None = None,
                           count: int = 1) -> dict:
    """点「买入」→（可选）改价 → 点「提交」，等成交与 `count` 个标记都上屏。"""
    app.click("order.buy")
    assert app.wait_until(
        lambda: (app.snapshot().get("dialogs") or {}).get("order") is not None, timeout=8), \
        "点买入没开出下单框"
    if price is not None:
        _fill_price(app, price)
    app.click("order.submit")
    assert app.wait_until(
        lambda: len(app.snapshot()["chart"]["markers"]) == count, timeout=8), \
        "提交之后成交/标记数不对（等 %d 个）" % count
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-id=\"chart.marker\"]').length") == count,
        timeout=8), "成交之后图上的标记数不对（等 %d 个）" % count
    return app.snapshot()


def _marker(app: uiapp.App, chart_index: int, seq: int | None = None) -> dict:
    """标记盒子 + 主图框 + 它该在的横坐标（**一次 eval 取全**）。"""
    got = app.eval_js(_MARKER_JS % (int(chart_index),
                                    "null" if seq is None else str(int(seq))))
    assert got is not None, "图上没有买卖点标记（seq=%r）" % (seq,)
    return got


def _inside_panel(marker: dict) -> bool:
    """标记整个待在主图区里（盒子上下沿都在 `[data-pane="main"]` 之间）。"""
    return (marker["panelTop"] is not None
            and marker["top"] >= marker["panelTop"] - 0.5
            and marker["bottom"] <= marker["panelBottom"] + 0.5)


# ---------------------------------------------------------------- 1 分钟档

def test_a_minute_fill_marks_the_bar_the_view_cursor_is_on(app):
    """判据 1：5 分档买入 → 标记落在下单时游标那根上（快照 + 画布两处都对）。"""
    _start(app)
    _to_period(app, "5m")
    for _ in range(3):
        _next(app)
    assert app.wait_until(lambda: app.snapshot()["chart"]["view"]["index"] == 3, timeout=8), \
        "三次「下一根」之后视图游标没到第 4 根"
    bar = _view_bar(app)
    stamp = bar["t"]
    _minute_of(stamp)                      # 形状不对就在这里红（`YYYY-MM-DD HH:MM`）

    got = _buy_through_the_dialog(app)
    trade = got["trades"][0]
    print("[03] 分钟档成交：bar_time=%r price=%r 游标那根=%r close=%r"
          % (trade["bar_time"], trade["price"], stamp, bar["c"]))
    assert trade["bar_time"] == _minute_of(stamp), \
        "成交记在游标那根：bar_time=%r，游标那根=%r" % (trade["bar_time"], stamp)
    assert trade["price"] == pytest.approx(bar["c"]), \
        "缺省成交价 = 该分钟根的收盘：%r ≠ %r" % (trade["price"], bar["c"])

    marker = got["chart"]["markers"][0]
    print("[03] markers=%s" % json.dumps(got["chart"]["markers"], ensure_ascii=False))
    assert marker["chart_index"] is not None, "分钟档的 chart_index 不许是 null"
    index = int(marker["chart_index"])
    assert got["chart"]["bars"][index]["t"] == stamp, \
        "标记那根不是下单那根：%r ≠ %r" % (got["chart"]["bars"][index]["t"], stamp)

    box = app.expect(lambda: _marker(app, index),
                     lambda got_: got_["wantX"] is not None
                     and abs(got_["cx"] - got_["wantX"]) <= 1.5,
                     what="标记横向对准那一根")
    print("[03] 标记盒子=%s" % json.dumps(box, ensure_ascii=False))
    assert abs(box["cx"] - box["wantX"]) <= 1.5, \
        "标记没对准那一根：%.1f ≠ %.1f" % (box["cx"], box["wantX"])
    assert _inside_panel(box), "标记跑出主图区了：%r" % (box,)
    assert box["clip"] in (None, ""), "价在可见区间里不该有出窗箭头：%r" % (box["clip"],)
    assert box["arrow"] == "", "可见区间里的成交不该贴箭头：%r" % (box["arrow"],)


# ---------------------------------------------------------------- 2 切日线

def test_switching_to_daily_points_the_same_fill_at_that_day(app):
    """判据 2：切到日线，同一笔的标记指向当日那根（位置跟着换）。"""
    _start(app)
    _to_period(app, "5m")
    for _ in range(3):
        _next(app)
    assert app.wait_until(lambda: app.snapshot()["chart"]["view"]["index"] == 3, timeout=8)
    minute_bar = _view_bar(app)
    got = _buy_through_the_dialog(app)
    trade = got["trades"][0]

    got = _to_period(app, "1d")
    marker = got["chart"]["markers"][0]
    assert marker["chart_index"] is not None, "切日线之后标记还在（指向当日那根）"
    index = int(marker["chart_index"])
    assert got["chart"]["bars"][index]["t"] == trade["time"] == minute_bar["t"][:10], \
        "日线的标记要落在成交那一个交易日"
    print("[03] 切日线后 markers=%s" % json.dumps(got["chart"]["markers"], ensure_ascii=False))

    box = app.expect(lambda: _marker(app, index),
                     lambda got_: got_["wantX"] is not None
                     and abs(got_["cx"] - got_["wantX"]) <= 1.5,
                     what="切日线后标记对准当日那根")
    assert abs(box["cx"] - box["wantX"]) <= 1.5, \
        "标记没对准当日那根：%.1f ≠ %.1f" % (box["cx"], box["wantX"])
    assert _inside_panel(box), "标记跑出主图区了：%r" % (box,)


# ---------------------------------------------------------------- 3 出窗贴边

def test_a_fill_price_outside_the_window_pins_the_marker_inside_the_main_pane(app):
    """判据 3：缩放到成交价不在可见区间 → 标记仍整个待在主图区内，并带一个出窗箭头。"""
    _start(app)
    _to_period(app, "1d")
    app.click("replay.next")
    assert app.wait_until(lambda: app.snapshot()["session"]["index"] == 1, timeout=8)
    # 缩到最窄（`MIN_VISIBLE` = 30 根）：可见价格区间跟着收窄，成交价才落得出去。
    app.command("chart.zoom", {"visible": 30})
    got = app.expect(lambda: app.snapshot(),
                     lambda got_: got_["chart"]["zoom"]["visible"] <= 30,
                     what="缩到 30 根")
    visible = int(got["chart"]["zoom"]["visible"])
    window = got["chart"]["bars"][-visible:]
    floor = min(float(row["l"]) for row in window)
    # 手填一个低于可见窗口最低价的买价（买单只判涨停，见 `trading.validate_order`）：
    # 成交价落在可见价格区间下沿之外，正是票面说的「成交价在窗口外」那一态。
    typed = round(floor * 0.95, 2)
    assert 0 < typed < floor
    got = _buy_through_the_dialog(app, price=typed, count=1)
    trade = got["trades"][0]
    assert trade["price"] == pytest.approx(typed), "手填价照原样成交：%r" % (trade["price"],)
    index = int(got["chart"]["markers"][0]["chart_index"])

    box = app.expect(lambda: _marker(app, index),
                     lambda got_: got_["clip"] == "below",
                     what="价格低于可见区间 → 贴下沿")
    print("[03] 出窗标记=%s（买价 %.2f，可见 %d 根的最低 %.2f）"
          % (json.dumps(box, ensure_ascii=False), typed, visible, floor))
    assert _inside_panel(box), "标记被画到主图区外了：%r" % (box,)
    assert abs(box["bottom"] - box["panelBottom"]) <= 1.5, \
        "贴边要真的贴住下沿：bottom=%.1f，下沿=%.1f" % (box["bottom"], box["panelBottom"])
    assert box["arrow"].strip() == "▼", \
        "贴下沿时要有朝下的小箭头示意「在窗口外」：%r" % (box["arrow"],)
    assert box["arrowShown"] is True, "箭头要真的画出来（宽度 > 0）"

    # 反证：同一张图上再买入一笔「在可见区间里」的，它不许贴边（不是一律都贴）
    inside_price = float(got["session"]["bar"]["close"])
    got = _buy_through_the_dialog(app, price=inside_price, count=2)
    other = got["chart"]["markers"][1]
    assert other["chart_index"] is not None
    inside = app.expect(lambda: _marker(app, int(other["chart_index"]), seq=2),
                        lambda got_: got_["clip"] in (None, ""),
                        what="可见区间里的成交不带箭头")
    assert inside["arrow"] == "", "可见区间里的成交不该贴箭头：%r" % (inside["arrow"],)
    assert _inside_panel(inside), "第二笔的标记也要在主图区内：%r" % (inside,)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

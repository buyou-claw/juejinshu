# -*- coding: utf-8 -*-
"""票 05 · 图表按设备像素比放大（上限 2）（真内核 + 真 headless Edge + 真资源库）。

## 这条票在本仓库的真实形状（实测，见票面「交付结果与偏离」）

规格按 canvas 写（`backing store = CSS × min(dpr, 2)` + `setTransform`），而本仓库的图表是
**SVG**：`chart.canvas` 是宿主 `div.chart-wrap` 的 `data-id`，里面是 `svg.chart-svg`。
SVG **没有**「backing store 与布局盒子分开」的两层 —— 实测把 `width/height` 属性设成 2 倍，
盒子当场变成 2 倍（`attrW 2726 / cssW 2726 / 宿主 1363`），溢出去。光栅化由浏览器按**真实**
设备比例做，所以 2.5 倍屏上不存在「放大后的低分辨率位图」这个失败模式。

于是规格的规则在这个渲染器上落成三件可观察的事，本文件钉住后两件（第一件的**结构**那半边
在 `test_canvas_dpr_static.py`，`kernel` 层，进 `fast` 车道 —— 评审 S9：那条判据不碰浏览器，
原来挂在这个文件的 `ui` marker 下，快车道永远跑不到）：

1. **规则只有一处**：`min(devicePixelRatio, 2)` 在 `chart.js` 里读两次（算比例 + 挂换屏监听）、
   上限常量只定义一次，读数挂在宿主 `[data-id="chart.canvas"]` 的 `data-render-scale` 上；
2. **换屏 / 旋转 / 地址栏收起走同一条规则**：只改 DPR（CSS 尺寸一点不动，`ResizeObserver`
   不响）也要重设一次；2.5 → 3 被上限按住（比例没变）时**一次都不重画** —— 这是「成本封顶」
   唯一能观察到的后果；尺寸真的变了则**只重画一次**；
3. **绘制坐标是 CSS 像素**：DPR 前后几何与路径逐字节相同（谁也不许把比例掺进坐标里）。

「K 线发虚不发虚」是人工目视项（票面明说），证据是 `app.shot()` 的截图与它的设备像素尺寸，
不进这里的红绿。
"""
from __future__ import annotations

import sys
import time

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

SEED = 20260101
PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")
#: 票面的上限。本文件是这条真值的**独立**一份（从规格抄的）；产品里那份（`MAX_DPR`）的
#: 定义与唯一性由 `test_canvas_dpr_static.py` 钉住
CAP = 2

#: 一次 eval 拿全：宿主读数、表面属性（= 布局尺寸）、坐标系、CSS 盒子。
#: 中间不许有第二次往返 —— 4 Hz 重绘会把两次读数换成不同的一帧（`AGENTS.md` T5）
SURFACE_JS = """(() => {
  const svg = document.querySelector('svg.chart-svg');
  const wrap = document.querySelector('[data-id="chart.canvas"]');
  if (!svg || !wrap) return null;
  const box = svg.getBoundingClientRect();
  const wbox = wrap.getBoundingClientRect();
  const num = (v) => (v == null ? null : Number(v));
  return {
    dpr: window.devicePixelRatio,
    attrW: num(svg.getAttribute('width')),
    attrH: num(svg.getAttribute('height')),
    viewBox: svg.getAttribute('viewBox'),
    scale: wrap.getAttribute('data-render-scale'),
    cssW: box.width, cssH: box.height,
    wrapW: wbox.width, wrapH: wbox.height,
    apiScale: (window.JJS && JJS.chart && JJS.chart.renderScale)
      ? JJS.chart.renderScale() : null,
    cap: (window.JJS && JJS.chart && JJS.chart.MAX_DPR != null)
      ? JJS.chart.MAX_DPR : null,
    drawn: Number(svg.getAttribute('data-count')),
  };
})()"""

#: 数「图表真的重画了几次」：`chart.js` 每次重画都 `svg.innerHTML = …`，
#: 所以 `svg` 上的 childList 变更次数就是重画次数（DOM 侧的观察，不碰产品内部）
PAINTS_JS = """(() => {
  const svg = document.querySelector('svg.chart-svg');
  if (!svg) return 'no-svg';
  if (window.__dprObserver) window.__dprObserver.disconnect();
  window.__dprPaints = [];
  window.__dprObserver = new MutationObserver((records) => {
    records.forEach((rec) => {
      if (rec.target !== svg) return;
      window.__dprPaints.push({t: Math.round(performance.now()),
                               attrW: Number(svg.getAttribute('width')),
                               attrH: Number(svg.getAttribute('height'))});
    });
  });
  window.__dprObserver.observe(svg, {childList: true});
  return 'ok';
})()"""

#: 几何 + 两处画出来的坐标：判「DPR 有没有掺进坐标里」
GEOMETRY_JS = """(() => {
  const g = JJS.chart.geometry() || {};
  const r = document.querySelector('svg.chart-svg rect');
  const p = document.querySelector('svg.chart-svg path');
  return {
    w: g.w, h: g.h, step: g.step, n: g.n, from: g.from,
    padL: g.padL, padR: g.padR, minP: g.minP, maxP: g.maxP,
    window: JJS.chart.windowInfo(),
    backdrop: r ? [r.getAttribute('width'), r.getAttribute('height')] : null,
    path: p ? String(p.getAttribute('d')).slice(0, 120) : null,
    visible: Number(document.querySelector('svg.chart-svg').getAttribute('data-visible')),
  };
})()"""


def _device(app: uiapp.App, dpr: float, width: int | None = None,
            height: int | None = None, timeout: float = 8.0) -> dict:
    """切到「另一块屏」（可同时换视口），等**表面读数**也跟上再返回。

    只等 `devicePixelRatio` 变了是不够的：比例由浏览器立刻改，而「按新比例重设表面」
    是界面这侧的事（换屏监听 / `ResizeObserver`），中间隔着一次布局与一次重画。
    终态 = 读数 == `min(dpr, 上限)` **且** 连续两次读到同一个表面（布局落定）。
    """
    app.emulate_device(device_scale_factor=dpr, width=width, height=height)
    scale = min(float(dpr), float(CAP))
    # 宿主属性是 `String(数值)`：2 → "2"，1.5 → "1.5"（`str(2.0)` 会是 "2.0"，对不上）
    want = str(int(scale)) if scale == int(scale) else str(scale)
    seen: list[tuple] = []

    def read() -> dict:
        surf = _surface(app)
        seen.append((surf["attrW"], surf["attrH"], round(surf["cssW"], 3),
                     round(surf["cssH"], 3), surf["scale"]))
        return surf

    def settled(surf: dict) -> bool:
        if abs(surf["dpr"] - dpr) > 1e-6 or surf["scale"] != want:
            return False
        return len(seen) >= 2 and seen[-1] == seen[-2]

    return app.expect(read, settled, timeout=timeout,
                      what="%s 倍屏上的表面（读数应为 %r）" % (dpr, want))


def _surface(app: uiapp.App) -> dict:
    surf = app.eval_js(SURFACE_JS)
    assert surf, "找不到 `svg.chart-svg` / `[data-id=\"chart.canvas\"]`（不在实战屏？screen=%r）" % (
        app.eval_js("document.body.dataset.screen"))
    return surf


def _watch_paints(app: uiapp.App) -> None:
    assert app.eval_js(PAINTS_JS) == "ok", "装不上重画计数器（svg.chart-svg 不在？）"


def _paints(app: uiapp.App) -> list[dict]:
    return list(app.eval_js("window.__dprPaints") or [])


def _same_size_paints(app: uiapp.App, surf: dict) -> list[dict]:
    """落在**这一个**尺寸上的重画（尺寸先落在分数像素上时会有一次过渡，那也是真的变了）。"""
    return [row for row in _paints(app)
            if row["attrW"] == surf["attrW"] and row["attrH"] == surf["attrH"]]


def _layout(app: uiapp.App) -> int:
    """`LayoutCount` 的累计值。第一次读会 `Performance.enable` 把计数器清零，先冲一次。"""
    value = int(app.cdp_metrics().get("LayoutCount", -1))
    if not _PRIMED["layout"]:
        _PRIMED["layout"] = True
        value = int(app.cdp_metrics().get("LayoutCount", -1))
    return value


def _flush(app: uiapp.App) -> None:
    """等两帧再读 `LayoutCount`（`test_ui_idle_redraw._flush` 的同一条理由，评审 N4）。

    DOM 改完只是把 layout 标脏，计数器要等下一个渲染帧真的排完才 +1；读早了会漏掉刚发生的
    那次重排 —— 闸门 `after - before <= 3` 就成了「还没涨」的假绿。
    """
    app.eval_js("new Promise(function (resolve) {"
                "  requestAnimationFrame(function () {"
                "    requestAnimationFrame(function () { resolve(1); });"
                "  });"
                "})")


_PRIMED = {"layout": False}


def _start(app: uiapp.App) -> None:
    """开一局（`test_live_ui._start` 的同一条路：先收上一局，再真点开始）。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=8), \
            "收不掉上一局"
    app.eval_js("JJS.state.pinned = null")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=8), "回不到首页"
    app.click("train.start")
    ok = app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live"
        and app.eval_js("Number(document.querySelector('svg.chart-svg')"
                        " && document.querySelector('svg.chart-svg').getAttribute('data-count')) > 0"),
        timeout=30)
    assert ok, "开局后图上没有 K 线（screen=%r）" % app.eval_js("document.body.dataset.screen")


# --------------------------------------------------------------- 夹具


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    if LIB_PATH is None:
        pytest.skip("没有 v1 资源库（requires_lib）")
    base = tmp_path_factory.mktemp("jjs-dpr")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1363, 909)) as instance:
        instance.wait_for("train.start", timeout=20)
        try:
            yield instance
        finally:
            # 别把 2.5 倍屏 / 一局训练留给下一个文件（`docs/05` §5 的同一精神）。
            # 评审 N4：原来整段 `except Exception: pass`，`reset_to_home()` 失败（收尾没做完）
            # 会被静默吞掉，下一份用例带着上一局跑。现在只容忍「清缩放」这一步，且照样打印；
            # 收局与回首页失败就让它红。
            try:
                instance.clear_emulation()
            except Exception as exc:                       # noqa: BLE001
                print("[dpr] 收尾：clear_emulation 失败（继续）：%r" % (exc,), file=sys.stderr)
            if instance.snapshot().get("phase") != "idle":
                instance.command("train.finish", {"choice": "abandon"})
            instance.reset_to_home()


@pytest.fixture()
def live(app):
    """每条例句都从「有一局、图上有 K 线」开始（DPR 与视口由用例自己定）。"""
    try:
        assert app.eval_js("document.body.dataset.screen") == "live", "不在实战屏"
        assert int(app.eval_js(
            "Number(document.querySelector('svg.chart-svg')"
            " && document.querySelector('svg.chart-svg').getAttribute('data-count'))") or 0) > 0
    except AssertionError:
        _start(app)
    yield app


# --------------------------------------------------------------- 1 规则读数 = min(dpr, 2)


@requires_lib
def test_the_ratio_reading_is_the_capped_dpr_and_the_layout_keeps_css_pixels(live):
    """2.5 倍屏：读数 = `min(2.5, 2)` = 2；表面属性与几何仍是 CSS 像素（布局一个像素不动）。"""
    surf = _device(live, 2.5, 1363, 909)
    assert surf["scale"] == str(CAP), (
        "宿主 `data-render-scale` 实得 %r，期望 %r（dpr=%r）"
        % (surf["scale"], str(CAP), surf["dpr"]))
    assert surf["apiScale"] == pytest.approx(float(CAP)), (
        "`JJS.chart.renderScale()` 实得 %r，期望 %r" % (surf["apiScale"], float(CAP)))
    assert surf["cap"] == CAP, "`JJS.chart.MAX_DPR` 实得 %r，期望 %r" % (surf["cap"], CAP)
    # 表面属性 = CSS 尺寸：这个 SVG 的属性就是布局尺寸，比例不许写进这里（写进去盒子会溢出）
    assert surf["attrW"] == round(surf["cssW"]), (
        "`svg` 宽属性 %r 与 CSS 盒 %r 不等（比例被写进布局尺寸了？）"
        % (surf["attrW"], surf["cssW"]))
    assert surf["attrH"] == round(surf["cssH"]), (
        "`svg` 高属性 %r 与 CSS 盒 %r 不等" % (surf["attrH"], surf["cssH"]))
    assert surf["viewBox"] == "0 0 %d %d" % (round(surf["cssW"]), round(surf["cssH"])), (
        "viewBox 应是 CSS 尺寸（绘制坐标 = CSS 像素），实得 %r" % (surf["viewBox"],))
    # 表面放大不许改变排版：SVG 盒子就是宿主盒子（2.5 倍屏上也不许溢出）
    assert surf["cssW"] == pytest.approx(surf["wrapW"], abs=0.5), (
        "SVG 盒子 %r ≠ 宿主 %r（DPR 掺进排版了）" % (surf["cssW"], surf["wrapW"]))
    assert surf["cssH"] == pytest.approx(surf["wrapH"], abs=0.5), (
        "SVG 盒子高 %r ≠ 宿主 %r" % (surf["cssH"], surf["wrapH"]))


# --------------------------------------------------------------- 2 3 倍屏被按在 2


@requires_lib
def test_a_three_x_screen_is_capped_at_two_and_costs_no_repaint(live):
    """3 倍屏：读数仍是 2（上限只有一个数字），且 2.5 → 3 一次都不重画。"""
    _device(live, 2.5, 1363, 909)
    _watch_paints(live)
    surf = _device(live, 3.0, 1363, 909)
    assert surf["scale"] == str(CAP), (
        "3 倍屏上读数实得 %r（上限没生效，dpr=%r）" % (surf["scale"], surf["dpr"]))
    assert surf["apiScale"] == pytest.approx(float(CAP))
    live.settle()
    assert _paints(live) == [], (
        "2.5 → 3 倍屏不该重画（比例被上限按住，表面没变），实得 %r" % (_paints(live),))


# --------------------------------------------------------------- 3 1 倍屏（PC）维持原样


@requires_lib
def test_a_one_x_screen_reads_one_and_keeps_the_surface_equal_to_the_css_box(live):
    """1 倍屏（PC 现有窗口）：读数 1，表面 == CSS 尺寸（与改动前的取值一致）。"""
    surf = _device(live, 1.0, 1363, 909)
    assert surf["scale"] == "1", "`data-render-scale` 实得 %r（1 倍屏应为 \"1\"）" % (
        surf["scale"],)
    assert surf["apiScale"] == pytest.approx(1.0), "`JJS.chart.renderScale()` 实得 %r" % (
        surf["apiScale"],)
    assert surf["attrW"] == round(surf["cssW"]), (
        "1 倍屏表面宽 %r ≠ CSS 宽 %r（改动前的取值）" % (surf["attrW"], surf["cssW"]))
    assert surf["attrH"] == round(surf["cssH"]), (
        "1 倍屏表面高 %r ≠ CSS 高 %r" % (surf["attrH"], surf["cssH"]))


# --------------------------------------------------------------- 4 只换 DPR 不许动坐标


@requires_lib
def test_changing_the_device_ratio_moves_no_coordinate_and_repaints_once(live):
    """只换 DPR（视口不动）= 换屏/系统缩放：坐标一个都不动，重设恰好一次。"""
    one = _device(live, 1.0, 1363, 909)
    geo_one = live.eval_js(GEOMETRY_JS)
    assert one["drawn"] > 20, "图上只有 %r 根（这一条要有真数据）" % (one["drawn"],)
    _watch_paints(live)
    surf = _device(live, 2.5, 1363, 909)
    geo = live.eval_js(GEOMETRY_JS)
    assert surf["scale"] == str(CAP), "换屏后读数实得 %r（期望 %r）" % (surf["scale"], str(CAP))
    assert geo == geo_one, (
        "换屏把坐标也换了（DPR 掺进几何）：\n  1 倍 %r\n  2.5 倍 %r" % (geo_one, geo))
    assert len(_same_size_paints(live, surf)) == 1, (
        "换屏该重设 1 次，实得 %d 次：%r" % (len(_same_size_paints(live, surf)), _paints(live)))


# --------------------------------------------------------------- 5 视口 909 → 780


# 已知抖动（排障前先读 `docs/BACKLOG.md`「测试与文档」节）：本条在部分机器上约一半概率出现
# `LayoutCount` 增量 4（判据 <= 3，测量窗 120 ms）。修改度量前别误判成新回归。
@requires_lib
def test_shrinking_the_viewport_follows_the_same_rule_and_repaints_once(live):
    """1363×909 → 1363×780（横屏全屏 → 浏览器标签）：同一条规则重设，只重画一次。"""
    start = _device(live, 2.5, 1363, 909)
    before_h = start["cssH"]
    _watch_paints(live)
    # 按住 4 Hz 重绘再量：界面自己的轮询每拍也要 2 次布局（票 04 的地盘），
    # 混进这个 120 ms 的窗口就变成量轮询了。按住只挡快照应用，不挡 ResizeObserver 的重画。
    live.eval_js("JJS.holdRender(true);"
                 " (function(){var t=document.querySelector('[data-id=\"app.toast\"]');"
                 " if(t) t.hidden=true;})();")
    try:
        _layout(live)                                 # 先开 Performance.enable 再冲两帧，免得把前戏算进缩放增量
        _flush(live)                                  # 评审 N4：先等帧，再读基准
        before = _layout(live)
        live.emulate_device(device_scale_factor=2.5, width=1363, height=780)
        # 120 ms 的测量窗：够 ResizeObserver + 一次重画
        time.sleep(0.12)
        _flush(live)                                  # 同上：重排发生的那一帧之后才读
        after = _layout(live)
        surf = live.expect(lambda: _surface(live), lambda s: abs(s["cssH"] - before_h) > 1,
                           timeout=8, what="表面跟上拉矮的视口")
    finally:
        live.eval_js("JJS.holdRender(false)")
    assert surf["attrW"] == round(surf["cssW"]), (
        "新视口上 `svg` 宽属性 %r ≠ CSS 宽 %r" % (surf["attrW"], surf["cssW"]))
    assert surf["attrH"] == round(surf["cssH"]), (
        "新视口上 `svg` 高属性 %r ≠ CSS 高 %r" % (surf["attrH"], surf["cssH"]))
    assert surf["cssH"] < before_h - 1, "视口拉矮了但图表高度没变（%r → %r）" % (
        before_h, surf["cssH"])
    assert surf["scale"] == str(CAP), "`data-render-scale` 实得 %r" % (surf["scale"],)
    same = _same_size_paints(live, surf)
    assert len(same) == 1, (
        "新尺寸上重画了 %d 次（判据 1 次）：%r" % (len(same), _paints(live)))
    assert after - before <= 3, (
        "resize 的 `LayoutCount` 增量 %d（判据 ≤3；测量窗 120 ms）" % (after - before))
    # 尺寸稳定之后不许继续重画（重画循环比「重画两次」更坏）
    _watch_paints(live)
    live.settle()
    time.sleep(0.3)
    assert _paints(live) == [], "尺寸稳定后还在重画：%r" % (_paints(live),)


# --------------------------------------------------------------- 6 缩放 / 周期 / 主题


@requires_lib
def test_zoom_periods_and_theme_keep_the_rule_and_the_geometry(live):
    """最大/最小两档缩放、8 个周期、日夜主题：规则读数与几何都不许动。"""
    start = _device(live, 2.5, 1363, 909)
    base = live.eval_js(GEOMETRY_JS)
    width, height = round(start["cssW"]), round(start["cssH"])

    def check(what: str) -> dict:
        surf = _surface(live)
        assert surf["scale"] == str(CAP), "%s：`data-render-scale` 实得 %r" % (
            what, surf["scale"])
        assert surf["attrW"] == round(surf["cssW"]) and surf["attrH"] == round(
            surf["cssH"]), "%s：表面 %r×%r ≠ CSS %r×%r" % (
            what, surf["attrW"], surf["attrH"], surf["cssW"], surf["cssH"])
        assert abs(surf["cssW"] - width) <= 1 and abs(surf["cssH"] - height) <= 1, (
            "%s：CSS 盒子被改了（%r×%r，起始 %r×%r）" % (
                what, surf["cssW"], surf["cssH"], width, height))
        assert surf["viewBox"] == "0 0 %d %d" % (width, height), (
            "%s：viewBox 实得 %r" % (what, surf["viewBox"]))
        return live.eval_js(GEOMETRY_JS)

    # 缩放到最小（30 根）与最大（全部已揭示）
    for _ in range(20):
        live.click("chart.zoom.in")
    live.expect(lambda: live.eval_js("JJS.chart.windowInfo()"),
                lambda w: w["visible"] == 30, timeout=10, what="缩到最小 30 根")
    geo = check("缩放最小档")
    assert geo["step"] > base["step"], "缩到 30 根后每根该更宽（step %r vs %r）" % (
        geo["step"], base["step"])
    live.click("chart.zoom.pct")
    live.expect(lambda: live.eval_js("JJS.chart.windowInfo()"),
                lambda w: w["visible"] == w["total"], timeout=10, what="缩回 100%")
    check("缩放最大档")

    # 8 个周期
    counts: dict[str, int] = {}
    for period in PERIODS:
        live.click("chart.period.%s" % period)
        live.expect(lambda: live.eval_js("document.querySelector('svg.chart-svg')"
                                         ".getAttribute('data-period')"),
                    lambda drawn, want=period: drawn == want, timeout=15,
                    what="周期切到 %s 后重画" % period)
        geo = check("周期 %s" % period)
        # 有意义的断言（评审 N4）：原来只断 `n >= 1`，一根也算过。这里记下每个周期的根数，
        # 循环之后按聚合规则比（周/月必须真的把日线合并掉，任何周期都不许比日线多）。
        counts[period] = int(geo["n"])
        assert counts[period] > 0, "周期 %s 上一根都没画" % period
        assert geo["n"] == int(geo["visible"]), (
            "周期 %s：100%% 缩放下画了 %r 根，可见根数是 %r（两个真值对不上）"
            % (period, geo["n"], geo["visible"]))
    assert counts["1d"] > 0
    assert counts["1w"] < counts["1d"], (
        "1w 没有把日线聚合掉：周线 %d 根 vs 日线 %d 根" % (counts["1w"], counts["1d"]))
    assert counts["1M"] < counts["1w"], (
        "1M 没有把周线聚合成月线：月线 %d 根 vs 周线 %d 根" % (counts["1M"], counts["1w"]))
    # 分钟级读的是**真分钟数据**（资源库里的 5 分钟线比日线多得多，实测 433 vs 136），而且
    # 窗口策略是「每个周期各自取尾部可见段」，所以跨周期比根数不成立（2026-11-28 实测
    # 5m→120m = [433, 465, 473, 477, 271]，不是单调的）。这里只钉「100% 缩放下至少一屏」——
    # 30 是界面自己最小缩放档的根数（`chart.zoom` 的下限），画不满就是窗口算错了。
    for period in ("5m", "15m", "30m", "60m", "120m"):
        assert counts[period] >= 30, (
            "分钟周期 %s 只画了 %d 根（100%% 缩放下至少一屏 = 30 根）"
            % (period, counts[period]))
    live.click("chart.period.1d")
    live.expect(lambda: live.eval_js("document.querySelector('svg.chart-svg')"
                                     ".getAttribute('data-period')"),
                lambda drawn: drawn == "1d", timeout=15, what="周期回到 1d")

    # 日夜主题
    theme = live.eval_js("document.body.dataset.theme")
    live.click("theme.toggle")
    live.expect(lambda: live.eval_js("document.body.dataset.theme"),
                lambda now, old=theme: now != old, timeout=10, what="主题切换生效")
    check("主题 %s" % live.eval_js("document.body.dataset.theme"))
    live.click("theme.toggle")
    live.expect(lambda: live.eval_js("document.body.dataset.theme"),
                lambda now, old=theme: now == old, timeout=10, what="主题切回")
    check("主题切回 %s" % theme)


# --------------------------------------------------------------- 7 上限常量只在一处。

#: 结构判据在 `test_canvas_dpr_static.py`（`kernel` 层，进 `fast` 车道；评审 S9：原来挂在
#: 这个文件的 `ui` marker 下，永远进不了快车道）。这个文件只留**行为**：真起 Edge 读
#: `data-render-scale`、量重画次数、比几何。


if __name__ == "__main__":                       # 便于单跑：`python analysis/tests/test_canvas_dpr.py`
    sys.exit(pytest.main([__file__, "-q"]))

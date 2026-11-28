# -*- coding: utf-8 -*-
"""票 01 · 视口自适应：1363×909（平板全屏）/ 1363×780（浏览器标签）/ 1280×720（下限）。

判据只用几何 —— `scrollHeight` / `clientHeight` / `getBoundingClientRect` / `elementFromPoint`
（票面「判据的写法要求」）：不截图、不看 CSS 变量名、不查函数有没有被调用。

**视口是怎么来的**：`App(window_size=...)` 只给**窗口**，headless Edge 的视口 = 窗口 − 26×93
（2026-11-28 实测：1363×909 窗口 → 1337×816 视口；1363×780 → 1337×687）。平板基线的两个数是
**逻辑视口**（`adr/0016`：全屏 1363×909、浏览器标签 1363×780），所以这里用 CDP 的
`Emulation.setDeviceMetricsOverride` 把视口钉成票面那两个数 —— 还是 `App.cdp` 这一个连接，
不是第二条缝。平板能力照票面走 `App(env={"JJS_CAPABILITIES": "touch=1,dpi=2.5"})`。

三条视口各管一件事：

* `1363×909`：完整三段式，页面**不溢出**（首页与训练屏都 `scrollHeight <= innerHeight`）；
* `1363×780`：副图仍有可读高度（≥96）、主图 ≥280、日期轴整行在视口里；
* `1337×687`（= 窗口 1363×780 在这台机上的真视口，比平板的 780 还矮 93）与 `1280×720`：
  三级下限放不下时**改为滚动** —— 图表区不再缩，状态条与操作条 sticky 常驻。
"""
from __future__ import annotations

import json

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

VIEW_909 = (1363, 909)
VIEW_TAB = (1363, 780)
#: 窗口 1363×780 在这台机上的真视口（`--window-size` 只是窗口，视口要减 26×93）
VIEW_SQUEEZE = (1337, 687)
VIEW_720 = (1280, 720)
#: 明显放不下（比平板/PC 的任何基线都矮）：这里必须走「改为滚动」那条路
VIEW_TINY = (1024, 600)
DPR_TABLET = 2.5
CAPS_TABLET = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}
#: `docs/02` §2.1 的三个下限（票面判据）：主图 280 / 副图 96 / 量窗 44。
#: 这是**第三个**下限（评审 S6）：原来只比 `vol > 0`，量窗被压到 1px 也绿。
MAIN_MIN = 280
SUB_MIN = 96
VOL_MIN = 44

#: 一次 eval 拿全 —— 4 Hz 轮询会重绘，分几次读会被换掉（`docs/05` §6 / T5）
_GEOMETRY = r"""
(() => {
  const doc = document.documentElement;
  const rect = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return {top: r.top, bottom: r.bottom, left: r.left, right: r.right,
            width: r.width, height: r.height};
  };
  const screen = document.querySelector('.screen:not([hidden])');
  const host = document.querySelector('[data-id="chart.canvas"]');
  const svg = host ? host.querySelector('svg.chart-svg') : null;
  const panes = {};
  ['main', 'vol', 'sub'].forEach((k) => {
    const el = svg ? svg.querySelector('[data-pane="' + k + '"]') : null;
    panes[k] = el ? rect(el).height : null;
  });
  let axis = null;
  if (svg) {
    const labels = Array.from(svg.querySelectorAll('[data-role="axis"]'));
    labels.forEach((el) => {
      const r = rect(el);
      if (!axis) axis = {top: r.top, bottom: r.bottom};
      axis.top = Math.min(axis.top, r.top);
      axis.bottom = Math.max(axis.bottom, r.bottom);
    });
  }
  const region = document.querySelector('.live-main');
  return {
    innerW: innerWidth, innerH: innerHeight,
    docScrollW: doc.scrollWidth, docClientW: doc.clientWidth,
    docScrollH: doc.scrollHeight, docClientH: doc.clientHeight,
    screenScrollH: screen ? screen.scrollHeight : null,
    screenClientH: screen ? screen.clientHeight : null,
    screenScrollTop: screen ? screen.scrollTop : null,
    screenBottom: screen ? rect(screen).bottom : null,
    chart: rect(host), axis: axis, panes: panes,
    bars: svg ? svg.getAttribute('data-count') : null,
    /* 图表区下限的真值在 CSS：`--chart-min-h`（= 留白 38 + 280 + 44 + 间隙 28 + 96 = 486）
       压的是 `.live-main` 的 `min-height`（不是 `.chart-wrap`）。用 computed `min-height`
       读它 —— `getPropertyValue('--chart-min-h')` 拿到的是没求值的 `calc(…)`，parseFloat 是 NaN。
       用例读这一个数，不另抄一个 486（评审 S5）。 */
    chartRegion: rect(region),
    chartMinH: region ? parseFloat(getComputedStyle(region).minHeight) : null,
    topbar: rect(document.querySelector('.topbar')),
    actionBar: rect(document.querySelector('.screen:not([hidden]) .action-bar')),
  };
})()
"""

#: 逐个数（`data-id`）在不在可点范围内；滚不到的先用 `scrollIntoView` 挪进来（用户也是这么做的）
_UNREACHABLE = r"""
(() => {
  const scope = document.querySelector('.screen[data-screen="LIVE"]');
  const bad = [];
  Array.from(scope.querySelectorAll('[data-id]')).forEach((el) => {
    if (el.hidden || !el.getClientRects().length) return;      /* 藏起来的不算 */
    el.scrollIntoView({block: 'center'});
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const id = el.getAttribute('data-id');
    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) { bad.push(id + ':在视口外'); return; }
    const hit = document.elementFromPoint(x, y);
    if (!hit || !(hit === el || el.contains(hit) || hit.contains(el))) {
      bad.push(id + ':被 ' + (hit ? (hit.getAttribute('data-id') || hit.className || hit.tagName)
                                 : '空白') + ' 挡住');
    }
  });
  return bad;
})()
"""


# ------------------------------------------------------------------ 夹具


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """一份内核 + 一个 headless Edge；每条用例自己钉视口、自己选屏。"""
    base = tmp_path_factory.mktemp("jjs-tablet")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH,
                   seed=20260101, window_size=VIEW_909, env=CAPS_TABLET,
                   timeout=60) as instance:
        instance.wait_for("train.start", timeout=25)
        instance.click("train.start")
        assert instance.wait_until(lambda: instance.page_snap("phase") == "training",
                                   timeout=30), "开局没进训练态（几何用例需要真 K 线）"
        yield instance


def _pin(app: uiapp.App, size: tuple[int, int], dpr: float = DPR_TABLET) -> None:
    """把布局视口钉成平板逻辑视口（窗口给不了这个数，见文件头）。"""
    width, height = int(size[0]), int(size[1])
    app.cdp._send("Emulation.setDeviceMetricsOverride",
                  {"width": width, "height": height,
                   "deviceScaleFactor": float(dpr), "mobile": False})
    app.wait_until(lambda: app.eval_js("[innerWidth, innerHeight]") == [width, height],
                   timeout=10)


def _show(app: uiapp.App, screen: str = "live") -> None:
    """切到某一屏并等它真画出来（训练屏要等 K 线画完，否则量到的是占位图）。"""
    app.eval_js("JJS.setScreen(%s)" % json.dumps(screen))
    if screen == "live":
        app.wait_until(
            lambda: app.eval_js(
                "(function(){var s=document.querySelector('svg.chart-svg');"
                "return !!(s && s.getAttribute('data-count'))})()"),
            timeout=15)
    app.settle(0.3)


def _geom(app: uiapp.App) -> dict:
    return dict(app.eval_js(_GEOMETRY) or {})


def _at(app: uiapp.App, size: tuple[int, int], screen: str = "live") -> dict:
    """钉视口 → 选屏 → 一次拿全几何。"""
    _pin(app, size)
    _show(app, screen)
    return _geom(app)


# ------------------------------------------------------------------ 909：完整三段式


def test_tablet_909_page_fits_and_action_bar_visible(app):
    """1363×909：首页与训练屏都不溢出，底部操作条整条在视口里（票面第 1 条）。"""
    for screen in ("home", "live"):
        g = _at(app, VIEW_909, screen)
        assert g["innerW"] == 1363 and g["innerH"] == 909, (
            "视口没钉住：%sx%s" % (g["innerW"], g["innerH"]))
        assert g["docScrollH"] <= g["innerH"], (
            "%s 屏：文档高 %s > 视口高 %s（溢出 %s px）"
            % (screen, g["docScrollH"], g["innerH"], g["docScrollH"] - g["innerH"]))
        assert g["docScrollW"] <= g["docClientW"], "%s 屏横向溢出 %s px" % (
            screen, g["docScrollW"] - g["docClientW"])
    live = _geom(app)
    bar = live["actionBar"]
    assert bar["top"] >= 0 and bar["bottom"] <= live["innerH"] + 0.5, (
        "操作条 %s..%s 不在视口 0..%s 里" % (bar["top"], bar["bottom"], live["innerH"]))
    assert bar["height"] >= 84 - 0.6, "平板操作条被压到 %s（应 ≥84）" % bar["height"]
    axis = live["axis"]
    assert axis and axis["bottom"] <= live["innerH"] + 0.5, (
        "日期轴底边 %s 越过视口底边 %s" % (axis and axis["bottom"], live["innerH"]))
    assert live["panes"]["main"] >= MAIN_MIN, "主图只剩 %s（应 ≥%d）" % (
        live["panes"]["main"], MAIN_MIN)
    assert live["panes"]["sub"] >= SUB_MIN, "副图只剩 %s（应 ≥%d）" % (
        live["panes"]["sub"], SUB_MIN)


def test_tablet_780_axis_visible_and_sub_pane_keeps_96(app):
    """1363×780（浏览器标签）：日期轴整行在视口里，副图 ≥96、主图 ≥280（票面第 2 条）。"""
    g = _at(app, VIEW_TAB)
    assert g["innerH"] == 780, "视口没钉住：%s" % g["innerH"]
    axis = g["axis"]
    assert axis, "训练屏没有日期轴（K 线没画出来）"
    assert axis["bottom"] <= g["innerH"] + 0.5, (
        "日期轴最后一行底边 %.1f 越过视口底边 %s（被裁到屏幕外）"
        % (axis["bottom"], g["innerH"]))
    assert g["panes"]["sub"] >= SUB_MIN, "MACD 副图只剩 %.1f（应 ≥%d）" % (
        g["panes"]["sub"], SUB_MIN)
    assert g["panes"]["main"] >= MAIN_MIN, "主图只剩 %.1f（应 ≥%d）" % (
        g["panes"]["main"], MAIN_MIN)
    assert g["docScrollH"] <= g["innerH"], "780 视口下文档高 %s 比视口高 %s 还高" % (
        g["docScrollH"], g["innerH"])


# ------------------------------------------------------------------ 挤压：改为滚动


def _scroll_to(app: uiapp.App, where: str) -> None:
    """把当前屏滚到顶/底（真实滚动，不是改断言）。"""
    expr = "0" if where == "top" else "s.scrollHeight"
    app.eval_js("(function(){var s=document.querySelector('.screen:not([hidden])');"
                "s.scrollTop = %s; return s.scrollTop})()" % expr)
    app.settle(0.2)


def test_squeezed_viewports_keep_pane_floors(app):
    """放不下完整三段式时先压主图、后压副图：主图 ≥280、副图 ≥96（票面第 3 条前半）。

    三个视口都试：窗口 780 的真视口（1337×687）、720p（1280×720）、1024×600。
    前者与 720p 是「PC 上能复现的平板挤压」，最后一个是「明显放不下」。
    """
    for size in (VIEW_SQUEEZE, VIEW_720, VIEW_TINY):
        g = _at(app, size)
        tag = "%dx%d" % size
        assert g["panes"]["main"] is not None, "%s：图表没画出三段式的框" % tag
        assert g["panes"]["main"] >= MAIN_MIN - 0.5, (
            "%s：主图只剩 %.1f（应 ≥%d）" % (tag, g["panes"]["main"], MAIN_MIN))
        assert g["panes"]["sub"] >= SUB_MIN - 0.5, (
            "%s：副图只剩 %.1f（应 ≥%d）" % (tag, g["panes"]["sub"], SUB_MIN))
        assert g["panes"]["vol"] >= VOL_MIN - 0.5, (
            "%s：量窗只剩 %.1f（应 ≥%d）" % (tag, g["panes"]["vol"], VOL_MIN))
        # 状态条常驻：任何滚动位置都在视口顶部；操作条 sticky 在底部
        for where in ("top", "bottom"):
            _scroll_to(app, where)
            now = _geom(app)
            bar = now["actionBar"]
            assert bar["bottom"] <= now["innerH"] + 0.5 and bar["top"] >= -0.5, (
                "%s：滚到%s时操作条跑出视口（%.1f..%.1f / 视口 %s）"
                % (tag, where, bar["top"], bar["bottom"], now["innerH"]))
            assert now["topbar"]["top"] >= -0.5 and now["topbar"]["bottom"] <= now["innerH"], (
                "%s：滚到%s时顶部状态条不在视口里" % (tag, where))
        # 滚到底：日期轴没有被裁到滚动内容之外（要滚就滚得到）
        _scroll_to(app, "bottom")
        bottom = _geom(app)
        assert bottom["axis"]["bottom"] <= bottom["innerH"] + 0.5, (
            "%s：滚到底仍看不到日期轴（底边 %.1f > 视口 %s）"
            % (tag, bottom["axis"]["bottom"], bottom["innerH"]))
        _scroll_to(app, "top")


def test_short_viewport_turns_into_page_scroll(app):
    """1024×600：三级下限放不下 → 图表区不再缩，改由屏幕纵向滚动（票面第 3 条后半）。"""
    g = _at(app, VIEW_TINY)
    assert g["screenScrollH"] > g["screenClientH"] + 1, (
        "下限放不下却没滚动：scrollHeight %s ≤ clientHeight %s"
        % (g["screenScrollH"], g["screenClientH"]))
    # 图表区下限 = CSS 的 `--chart-min-h`（486 = 38 + 280 + 44 + 28 + 96，压的是 `.live-main`
    # 的 min-height），不是 476：原来写成 `MAIN_MIN + SUB_MIN + 100`，比真值低 10 px，
    # 掉 10 px 仍绿（评审 S5）。量的也必须是 `.live-main` —— `.chart-wrap` 是它的子项，
    # 图内留白算不到 `.chart-wrap` 头上。
    assert g["chartMinH"], "读不到 `.live-main` 的 computed `min-height`（样式表没加载？）"
    assert g["chartRegion"]["height"] >= g["chartMinH"] - 0.5, (
        "图表区被压到 %.1f（下限 %.1f 放不下时应保住下限、让屏幕滚）"
        % (g["chartRegion"]["height"], g["chartMinH"]))
    # 滚动之后，页面没有任何一处几何是「被裁掉」的：轴与操作条都在滚动内容里
    _scroll_to(app, "bottom")
    bottom = _geom(app)
    assert bottom["axis"]["bottom"] <= bottom["innerH"] + 0.5, (
        "滚到底仍看不到日期轴（%.1f > %s）" % (bottom["axis"]["bottom"], bottom["innerH"]))
    _scroll_to(app, "top")


# ------------------------------------------------------------------ 规则同一条：反复重算


def test_909_780_909_recomputes_by_the_same_rule(app):
    """909 → 780 → 909：同一套断言两次测量一致（误差 ≤1px），不「跳一下」（票面第 4 条）。"""
    first = _at(app, VIEW_909)
    middle = _at(app, VIEW_TAB)
    again = _at(app, VIEW_909)

    for key in ("main", "vol", "sub"):
        assert abs(first["panes"][key] - again["panes"][key]) <= 1.0, (
            "%s 面板两次 909 测量不一致：%s vs %s"
            % (key, first["panes"][key], again["panes"][key]))
    assert abs(first["chart"]["height"] - again["chart"]["height"]) <= 1.0, (
        "图表区两次 909 高度不一致：%s vs %s" % (first["chart"]["height"], again["chart"]["height"]))
    assert abs(first["axis"]["bottom"] - again["axis"]["bottom"]) <= 1.0, (
        "日期轴两次 909 位置不一致：%s vs %s" % (first["axis"]["bottom"], again["axis"]["bottom"]))
    assert middle["panes"]["sub"] >= SUB_MIN and middle["panes"]["main"] >= MAIN_MIN, (
        "780 那一档没按规则算：主图 %s / 副图 %s"
        % (middle["panes"]["main"], middle["panes"]["sub"]))
    assert middle["chart"]["height"] < first["chart"]["height"], (
        "780 的图表区没比 909 矮（%s vs %s）" % (middle["chart"]["height"], first["chart"]["height"]))


# ------------------------------------------------------------------ 首页不横滚


def test_home_never_scrolls_sideways(app):
    """首页在三种视口下都不出横向滚动条（票面第 5 条）。"""
    for size in (VIEW_909, VIEW_TAB, VIEW_SQUEEZE):
        g = _at(app, size, "home")
        assert g["docScrollW"] <= g["docClientW"] + 0.5, (
            "%dx%d 首页横向溢出 %s px" % (size[0], size[1], g["docScrollW"] - g["docClientW"]))


# ------------------------------------------------------------------ 720p：允许滚动，但点得到


def test_720p_does_not_break_and_every_control_is_clickable(app):
    """720p：允许滚动，但每个 `data-id` 都还点得到（票面第 6 条）。"""
    _pin(app, VIEW_720)
    _show(app, "live")
    g = _geom(app)
    assert g["bars"] and int(g["bars"]) > 0, "720p 下 K 线没画出来（bars=%s）" % g["bars"]
    for screen in ("live", "home"):
        _show(app, screen)
        bad = app.eval_js(_UNREACHABLE.replace("LIVE", screen))
        assert not bad, "%s 屏在 1280×720 下有 %d 个控件点不到：%s" % (
            screen, len(bad), "、".join(bad[:8]))

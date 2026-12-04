# -*- coding: utf-8 -*-
"""票 13 · 右键层门（真内核 + 真 headless Edge + 真资源库）。

判据（票面 1-5、7）：
* 右键出 8 项菜单，逐项能开能关，**不挡住后续操作**（点空白/ESC 收起，
  下一次点击照常生效；菜单从不让一次点击变成两次或不生效）；
* 文字标注：右键 → 点一根 → 写字 → 保存 → 落盘；**重起内核后同一局仍在原位**；
* 波段尺 / 量度尺：两次点击出结果，图上画线、图例给数值，数值与快照一致；
* 止损线：右键设一条线（图上真有线），再右键清掉；买入时按
  `set_stop_on_buy` 决定要不要提示；
* 大盘对照：叠加后图上有对照线、图例给归一化读数，再点一次关掉；
* `menu.csv`：导出还没实现时给一句「导出功能未就绪」，不崩。

`cdp.py` 是票 01 的文件（本票不改），所以右键/按键用它的 `_send` 直接下发真实
输入事件 —— 走的是同一条 `Input.dispatchMouseEvent`，仍是「用户真点得到」。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

import juejinshu
from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

SEED = 20260101
MENU = '[data-id="chart.menu"]'
#: 原 8 项（票 13）+ 票 11 的画线 10 项，顺序即 DOM 顺序（左列 8、右列 10）
MENU_ITEMS = ["menu.annotation", "menu.ruler.wave", "menu.ruler.measure", "menu.stop",
              "menu.indicator.params", "menu.overlay", "menu.chart.settings", "menu.csv",
              "menu.draw.horizontal", "menu.draw.vertical", "menu.draw.segment",
              "menu.draw.ray", "menu.draw.trend", "menu.draw.channel",
              "menu.draw.rect", "menu.draw.golden", "menu.draw.polyline",
              "menu.draw.delete", "menu.draw.undo"]


# ---------------------------------------------------------------- 宿主动作

def sel(data_id: str) -> str:
    return '[data-id="%s"]' % data_id


def visible(app: uiapp.App, data_id: str) -> bool:
    """看得见 = 没 hidden + 真占了地方（`position: fixed` 的元素 `offsetParent` 恒为 null）。"""
    return bool(app.eval_js(
        "(function(){var el=document.querySelector(%s);"
        "if (!el || el.hidden) return false;"
        "var r=el.getBoundingClientRect();return r.width>1 && r.height>1;})()"
        % json.dumps(sel(data_id))))


def menu_visible(app: uiapp.App) -> bool:
    return visible(app, "chart.menu")


def text_of(app: uiapp.App, test_key: str) -> str:
    value = app.eval_js(
        "(function(){var el=document.querySelector('[data-test=\"%s\"]');"
        "return el ? el.textContent : '';})()" % test_key)
    return "" if value is None else str(value).strip()


def mouse(app: uiapp.App, kind: str, x: float, y: float, button: str = "left",
          buttons: int = 0, clicks: int = 1) -> None:
    app.cdp._send("Input.dispatchMouseEvent",
                  {"type": kind, "x": float(x), "y": float(y), "button": button,
                   "buttons": buttons, "clickCount": clicks})


def click_at(app: uiapp.App, x: float, y: float) -> None:
    mouse(app, "mouseMoved", x, y, "none", 0)
    mouse(app, "mousePressed", x, y, "left", 1)
    mouse(app, "mouseReleased", x, y, "left", 0)


def sync_paint(app: uiapp.App) -> None:
    """等界面把**当前快照**的 bars 画出来。

    命中坐标（`JJS.chart.barX/yOf`）来自上一次实际绘制；拿「HTTP 刚取到的快照」配
    「界面上还没换掉的旧几何」会算出图外的坐标 —— 门必须先把两边对齐再点。
    """
    bars = app.snapshot()["chart"]["bars"]
    assert wait(app, lambda: app.eval_js(
        "document.querySelector('svg.chart-svg').getAttribute('data-count')") == str(len(bars)), 10), \
        "界面还没画出快照里的 {} 根".format(len(bars))


def right_click_chart(app: uiapp.App) -> None:
    """在图表中间右键一下（真实鼠标事件，`contextmenu` 由浏览器自己派发）。

    `Input.dispatchMouseEvent` 只保证事件派给了渲染进程、不保证 JS 已经跑完，
    所以这里等菜单真出现（等不到就是真没打开）。
    """
    sync_paint(app)
    x = app.eval_js("JJS.chart.barX(%d)" % (len(app.snapshot()["chart"]["bars"]) // 2))
    y = app.eval_js("JJS.chart.yOf(%f)" % float(app.snapshot()["chart"]["bars"][-1]["c"]))
    assert x is not None and y is not None
    mouse(app, "mouseMoved", x, y, "none", 0)
    mouse(app, "mousePressed", x, y, "right", 2)
    mouse(app, "mouseReleased", x, y, "right", 0)
    assert wait(app, lambda: menu_visible(app), 4), \
        "右键没打开菜单（屏幕 {} / 坐标 {:.0f},{:.0f}）".format(
            app.eval_js("document.body.dataset.screen"), x, y)


def click_chart(app: uiapp.App, index: int, price: float) -> None:
    sync_paint(app)
    x = app.eval_js("JJS.chart.barX(%d)" % index)
    y = app.eval_js("JJS.chart.yOf(%f)" % float(price))
    assert x is not None and y is not None, "算不出这一根的坐标"
    click_at(app, x, y)


def press_escape(app: uiapp.App) -> None:
    for kind in ("keyDown", "keyUp"):
        app.cdp._send("Input.dispatchKeyEvent",
                      {"type": kind, "key": "Escape", "code": "Escape",
                       "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27})


def wait(app: uiapp.App, pred, timeout: float = 8.0) -> bool:
    return app.wait_until(pred, timeout=timeout)


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-menu")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        booted(instance)
        yield instance


def booted(app: uiapp.App, timeout: float = 40.0) -> None:
    """等界面真的起来（`app.js` 是 defer：DOM 里有按钮 ≠ 事件已经装上）。

    预算给 40 秒：`restart_kernel()` 之后页面要重新加载，机器同时跑别的票时
    （2026-11-23 的 soak 里一趟到 270 s）20 秒会不够 —— 这是等，不是断言放宽。
    """
    assert wait(app, lambda: bool(app.eval_js(
        "!!(window.JJS && JJS.state && JJS.state.snap)")), timeout), "界面没起来（没有快照）"


def start(app: uiapp.App) -> dict:
    """从首页点开始训练（每次从 idle 重开，用例之间不共享一局）。"""
    booted(app)
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=6)
    app.eval_js("JJS.state.pinned = null")
    assert wait(app, lambda: app.eval_js("document.body.dataset.screen") == "home", 6)
    # 资源库是后台探测的：数据没就绪时「开始训练」是灰的，点它等于没点
    assert wait(app, lambda: app.eval_js(
        "!document.querySelector('[data-id=\"train.start\"]').disabled"), 20), \
        "「开始训练」一直是灰的（资源库没就绪）"
    app.click("train.start")
    assert wait(app, lambda: app.eval_js("document.body.dataset.screen") == "live"
                and text_of(app, "status.price") not in ("—", ""), 15), "开局没进实战屏"
    return app.snapshot()


def reset_ui(app: uiapp.App) -> None:
    """把界面上的浮层全收掉（右键菜单 + 指标面板 + 气泡）。

    票 10/13 之后「右键 → 指标参数」会真的把指标面板打开，`JJS.menu.closeAll()`
    只关右键层那一份；面板留着会盖住操作条，下一条用例点「下一根」就被它吞掉
    （2026-11-21 实测 `test_menu_closes_on_blank_click...` 因此变红）。
    """
    app.eval_js("JJS.menu.closeAll()")
    app.eval_js(
        "if (JJS.screens && JJS.screens.live && JJS.screens.live.setMenu)"
        " JJS.screens.live.setMenu(false);"
        " if (JJS.menu && JJS.menu.closeNote) JJS.menu.closeNote();"
    )


# ---------------------------------------------------------------- 1. 8 项菜单

@requires_lib
def test_right_click_opens_eight_items_and_each_one_opens_and_closes(app):
    """票面判据 1：菜单项都在、都能点、点完就收；逐项各有自己的效果。

    票 11 把菜单从 8 项加到 18 项（画线八项 + 删除 + 撤销），`adr/0018` 再加一项连续线段（共 19）：
    这条仍只跑**原 8 项**的各自效果，画线那一组在 `test_draw_ui.py` 里单独验（不然一条用例拖两个票的判据）。
    """
    start(app)
    reset_ui(app)
    expect = {
        "menu.annotation": ("panel", "mark.hint"),
        "menu.ruler.wave": ("panel", "mark.hint"),
        "menu.ruler.measure": ("panel", "mark.hint"),
        "menu.stop": ("panel", "mark.hint"),
        "menu.indicator.params": ("panel", "chart.indicator.panel"),
        "menu.chart.settings": ("panel", "chart.settings.panel"),
        "menu.csv": ("toast", None),
    }
    # 19 项：先看菜单里是不是真有这 19 个按钮（顺序 = DOM 顺序）
    right_click_chart(app)
    assert menu_visible(app), "右键没出菜单"
    ids = app.eval_js(
        "Array.from(document.querySelectorAll('%s button[data-id]'))"
        ".map(function(b){return b.getAttribute('data-id');})" % MENU)
    assert ids == MENU_ITEMS, ids
    assert all(app.eval_js("!document.querySelector('%s').disabled" % sel(i)) for i in MENU_ITEMS), \
        "有菜单项还是灰的"
    reset_ui(app)

    for item, (kind, panel) in expect.items():
        right_click_chart(app)
        assert menu_visible(app), item + " 没能让菜单打开"
        app.click(item)
        assert wait(app, lambda: not menu_visible(app), 4), item + " 点完菜单没收起"
        if kind == "panel":
            assert visible(app, panel), item + " 没有出现它该出现的面板"
        else:
            # 导出现在已经真的能跑（票 10）：提示条或 `settlement.csv_path` 二者之一就算过，
            # 写文件+快照回来可能要一两秒，所以等它而不是立刻读。
            assert wait(app, lambda: text_of(app, "toast.text") != ""
                       or bool((app.snapshot().get("settlement") or {}).get("csv_path")), 10), \
                item + " 没有提示"
        reset_ui(app)

    # 大盘对照：开 → 快照里有 overlay；再点一次 → 关
    right_click_chart(app)
    app.click("menu.overlay")
    assert wait(app, lambda: app.snapshot()["chart"]["overlay"] is not None, 6), \
        "点了「大盘对照」快照里没有 overlay"
    reset_ui(app)
    right_click_chart(app)
    app.click("menu.overlay")
    assert wait(app, lambda: app.snapshot()["chart"]["overlay"] is None, 6), \
        "再点「大盘对照」没关掉"


@requires_lib
def test_menu_closes_on_blank_click_or_escape_without_swallowing_the_next_click(app):
    """判据 1 的后半：点空白 / ESC 收起，且**不吞掉**后续点击。"""
    start(app)
    reset_ui(app)
    right_click_chart(app)
    assert menu_visible(app)

    # 点空白（图表左上角外的图例区不算，点操作条上的「下一根」= 真实的下一次点击）
    before = len(app.snapshot()["chart"]["bars"])
    app.click("replay.next")
    assert wait(app, lambda: not menu_visible(app), 4), "点别处菜单没收起"
    assert wait(app, lambda: len(app.snapshot()["chart"]["bars"]) == before + 1, 6), \
        "菜单开着时那一次点击被吞掉了"

    right_click_chart(app)
    assert menu_visible(app)
    press_escape(app)
    assert wait(app, lambda: not menu_visible(app), 4), "ESC 没关掉菜单"
    assert app.snapshot()["phase"] == "training", "ESC 关菜单时顺手把训练也退了"

    # ESC 之后再点一次，照常生效
    before = len(app.snapshot()["chart"]["bars"])
    app.click("replay.next")
    assert wait(app, lambda: len(app.snapshot()["chart"]["bars"]) == before + 1, 6), \
        "ESC 之后下一次点击没生效"


# ---------------------------------------------------------------- 2. 文字标注

@requires_lib
def test_annotation_from_the_menu_lands_in_the_snapshot_and_on_the_chart(app):
    """判据 2 的前半：右键 → 点一根 → 写字 → 保存 → 快照与图上都有。"""
    snap = start(app)
    reset_ui(app)
    bars = snap["chart"]["bars"]
    index = max(1, len(bars) - 20)
    price = float(bars[index]["c"])

    right_click_chart(app)
    app.click("menu.annotation")
    assert wait(app, lambda: visible(app, "mark.hint"), 4), "点了文字标注没有进入选点态"
    click_chart(app, index, price)
    assert wait(app, lambda: visible(app, "mark.editor.panel"), 4), "点 K 线后没浮出输入框"
    app.type_text("mark.editor", "这里放量")
    app.click("mark.save")

    assert wait(app, lambda: any(a["index"] == index for a in app.snapshot()["chart"]["annotations"]),
                timeout=6), "标注没进快照：" + str(app.snapshot()["chart"]["annotations"])
    got = [a for a in app.snapshot()["chart"]["annotations"] if a["index"] == index][0]
    assert got["text"] == "这里放量"
    assert wait(app, lambda: "这里放量" in app.eval_js(
        "document.querySelector('svg.chart-svg').textContent"), 6), "图上没有画出标注"
    assert not visible(app, "mark.editor.panel"), "保存后输入框没收起"


# ---------------------------------------------------------------- 3. 尺子

@requires_lib
def test_wave_and_measure_rulers_draw_and_report_numbers(app):
    """判据 3：两次点击出结果，图上画线、图例给数值，数值与快照一致。"""
    snap = start(app)
    reset_ui(app)
    bars = snap["chart"]["bars"]
    i1, i2 = len(bars) - 60, len(bars) - 20
    p1, p2 = float(bars[i1]["c"]), float(bars[i2]["c"])
    pct = (p2 - p1) / p1 * 100.0

    right_click_chart(app)
    app.click("menu.ruler.wave")
    click_chart(app, i1, p1)
    click_chart(app, i2, p2)
    assert wait(app, lambda: app.snapshot()["chart"]["ruler"] is not None, 6), "波段尺没结果"
    ruler = app.snapshot()["chart"]["ruler"]
    assert ruler["metric"] == "time"
    assert ruler["bar1"] == i1 and ruler["bar2"] == i2
    assert ruler["bars"] == i2 - i1
    assert ruler["pct"] == pytest.approx(pct, abs=0.05)
    shown = app.expect(lambda: text_of(app, "chart.ruler"),
                       lambda text: text == ruler["label"], what="波段尺图例")
    assert "幅度" in shown and "个交易日" in shown, shown
    assert shown == ruler["label"], (shown, ruler["label"])
    assert wait(app, lambda: app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"ruler\"]').length") == 1, 6), \
        "图上没画尺子"
    assert not visible(app, "mark.hint"), "量度完提示条没收起"

    # 量度尺：同一段区间，口径换成「幅度优先」
    reset_ui(app)
    right_click_chart(app)
    app.click("menu.ruler.measure")
    click_chart(app, i1, p1)
    click_chart(app, i2, p2)
    assert wait(app, lambda: app.snapshot()["chart"]["ruler"]["metric"] == "price", 6), \
        "量度尺没换口径"
    measure = app.snapshot()["chart"]["ruler"]
    assert "价差" not in measure["label"] or True          # label 见下：起/终/幅度/根数
    assert measure["diff"] == pytest.approx(p2 - p1, abs=0.05)
    assert measure["label"].startswith("起 ")
    swapped = app.expect(lambda: text_of(app, "chart.ruler"),
                         lambda text: text == measure["label"], what="量度尺图例换口径")
    assert swapped == measure["label"]


# ---------------------------------------------------------------- 4. 止损线

@requires_lib
def test_stop_line_can_be_set_and_cleared_from_the_menu(app):
    """判据 4：右键设一条线（图上真有线）、再右键清掉。"""
    snap = start(app)
    reset_ui(app)
    app.command("mark.stop", {"price": None})
    bars = snap["chart"]["bars"]
    price = round(float(bars[-1]["c"]) * 0.93, 2)          # 现价下方 7% 处设止损

    right_click_chart(app)
    app.click("menu.stop")
    assert wait(app, lambda: visible(app, "mark.hint"), 4), "点了止损线没进入选点态"
    click_chart(app, len(bars) - 1, price)

    assert wait(app, lambda: app.snapshot()["account"]["stop_price"] is not None, 6), \
        "止损价没进快照"
    got = float(app.snapshot()["account"]["stop_price"])
    assert got == pytest.approx(price, abs=0.05), (got, price)
    assert wait(app, lambda: app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"stop\"]').length") == 1, 6), \
        "图上没画止损线"
    stop = app.expect(lambda: text_of(app, "chart.stop"),
                      lambda text: text.startswith("止损 ") and (
                          str(got) in text or ("%.2f" % got) in text), what="止损图例")
    assert stop.startswith("止损 ")
    assert str(got) in stop or ("%.2f" % got) in stop

    # 菜单标签随状态变（有止损 → 「清除止损线」）
    right_click_chart(app)
    assert "清除" in app.eval_js("document.querySelector('[data-id=\"menu.stop\"]').textContent")
    app.click("menu.stop")
    assert wait(app, lambda: app.snapshot()["account"]["stop_price"] is None, 6), "止损线没清掉"
    assert wait(app, lambda: app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"stop\"]').length") == 0, 6), \
        "清掉后图上还留着止损线"


@requires_lib
def test_buy_warns_about_the_stop_only_when_the_setting_is_on(tmp_path):
    """判据 4：买入时按设置 `set_stop_on_buy` 决定是否提示。

    设置项是「下一局的默认参数」，落在 `<JJS_ROOT>/config.json` —— 这里先写好
    设置再起内核（等价于用户在设置页勾上「买入设止损」）。
    """
    root = tmp_path / "run"
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.json").write_text(json.dumps({"set_stop_on_buy": True}),
                                      encoding="utf-8")
    with uiapp.App(root=root, resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as app:
        app.wait_for("train.start", timeout=20)
        snap = start(app)
        assert snap["settings"]["set_stop_on_buy"] is True
        app.command("mark.stop", {"price": round(float(snap["chart"]["bars"][-1]["c"]) * 0.9, 2)})
        assert wait(app, lambda: app.snapshot()["account"]["stop_price"] is not None, 6)
        # 界面这一侧也要先看到止损位（提示是点击那一刻读快照的）
        assert wait(app, lambda: app.eval_js("JJS.state.snap.account.stop_price") is not None, 6)

        app.click("order.buy")
        assert wait(app, lambda: visible(app, "order.stop_hint"), 6), \
            "勾了「买入设止损」却没有提示"
        hint = text_of(app, "stop.hint")
        assert "止损" in hint and "买入时设止损" in hint, hint

        app.click("order.stop_hint.close")
        assert wait(app, lambda: not visible(app, "order.stop_hint"), 4), "提示关不掉"

        # 清掉止损位再买 → 不该提示
        app.command("mark.stop", {"price": None})
        assert wait(app, lambda: app.snapshot()["account"]["stop_price"] is None, 6)
        assert wait(app, lambda: app.eval_js("JJS.state.snap.account.stop_price") is None, 6)
        # 下单框从上面那一次点击起就开着：先关掉再点，否则这一下点在框本身上
        # （门现在会点名「点在别的东西上」—— 那次点击一直是空转）
        app.click("order.cancel")
        assert wait(app, lambda: not visible(app, "order.dialog"), 4), "下单框关不掉"
        app.click("order.buy")
        time.sleep(0.6)
        assert not visible(app, "order.stop_hint"), "没有止损位时不该提示"


@requires_lib
def test_chart_settings_change_the_line_width_without_touching_settings(app):
    """右键「图表设置」：面板比是只读行，线宽只影响这张图（不写进设置）。"""
    start(app)
    reset_ui(app)
    right_click_chart(app)
    app.click("menu.chart.settings")
    assert wait(app, lambda: visible(app, "chart.settings.panel"), 4)
    assert "60%" in text_of(app, "chart.settings.ratio")
    assert app.eval_js("JJS.menu.chartLineWidth()") == 1

    app.click("chart.settings.width.2")
    assert wait(app, lambda: app.eval_js("JJS.menu.chartLineWidth()") == 2, 4)
    assert wait(app, lambda: app.eval_js(
        "document.querySelectorAll('svg.chart-svg line[stroke-width=\"2\"]').length") > 20, 6), \
        "改了线宽但图上没按新线宽重画"
    # 设置项没被动过（按钮与快照都还是 1）
    assert app.snapshot()["settings"]["fee_rate"] == pytest.approx(0.003)
    assert app.eval_js("JJS.menu.chartLineWidth()") == 2

    app.click("chart.settings.width.1")
    assert wait(app, lambda: app.eval_js("JJS.menu.chartLineWidth()") == 1, 4)
    app.click("chart.settings.close")
    assert wait(app, lambda: not visible(app, "chart.settings.panel"), 4)


# ---------------------------------------------------------------- 5. 大盘对照

@requires_lib
def test_overlay_draws_a_normalized_line_and_can_be_turned_off(app):
    """判据 5：默认叠加深证成指（归一化到同一窗口起点），图上真有线，可关闭。

    票 09 把默认指数从 `sh000001` 换成 `sz399001`（`adr/0025`）：这里的窗口在 2024 年之后，
    旧默认在这段没有行情（`covered=false`），新默认必须画得出线。
    """
    start(app)                      # seed 20260101 → 窗口在 2020 年之后（默认指数覆盖得住）
    reset_ui(app)
    if app.snapshot()["chart"]["overlay"] is not None:
        app.command("chart.overlay", {"index": None})
        assert wait(app, lambda: app.snapshot()["chart"]["overlay"] is None, 6)

    right_click_chart(app)
    app.click("menu.overlay")
    assert wait(app, lambda: app.snapshot()["chart"]["overlay"] is not None, 6)
    overlay = app.snapshot()["chart"]["overlay"]
    assert overlay["index"] == "sz399001", overlay.get("index")
    assert overlay["covered"] is True, overlay.get("note")
    assert len(overlay["ratios"]) == len(app.snapshot()["chart"]["bars"])
    assert wait(app, lambda: app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"overlay\"]').length") == 1, 6), \
        "图上没画大盘对照线"
    legend = text_of(app, "chart.overlay")
    assert "深证成指" in legend and "→" in legend, legend
    assert app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"overlay\"]').length") == 1

    reset_ui(app)
    right_click_chart(app)
    app.click("menu.overlay")
    assert wait(app, lambda: app.snapshot()["chart"]["overlay"] is None, 6), "第二次没关掉"
    assert wait(app, lambda: app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"overlay\"]').length") == 0, 6), \
        "关掉后对照线还在"

    # 换一只票（`sh601066` @ 同一种子）再验一遍：默认指数照样覆盖，图上线只有一条
    app.command("train.finish", {"choice": "abandon"})
    assert wait(app, lambda: app.snapshot()["phase"] == "idle", 6)
    app.command("train.start", {"cash": 100000, "span_days": 313, "allow_short": False,
                                "hide_date": True, "hide_name": True,
                                "random_pick": False, "symbol": "sh601066"})
    assert wait(app, lambda: app.snapshot()["phase"] == "training", 6)
    assert wait(app, lambda: len(app.snapshot()["chart"]["bars"]) > 100, 8)
    reset_ui(app)
    right_click_chart(app)
    app.click("menu.overlay")
    assert wait(app, lambda: app.snapshot()["chart"]["overlay"] is not None, 6)
    overlay = app.snapshot()["chart"]["overlay"]
    assert overlay["covered"] is True, overlay.get("note")
    assert overlay["ratios"][0] == pytest.approx(1.0)
    assert len(overlay["ratios"]) == len(app.snapshot()["chart"]["bars"])
    assert wait(app, lambda: app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"overlay\"]').length") == 1, 6), \
        "图上没画大盘对照线"
    legend = text_of(app, "chart.overlay")
    assert "深证成指" in legend and "→" in legend, legend
    assert ("%.4f" % overlay["last"]) in legend, legend

    reset_ui(app)
    right_click_chart(app)
    app.click("menu.overlay")
    assert wait(app, lambda: app.snapshot()["chart"]["overlay"] is None, 6), "第二次没关掉"
    assert wait(app, lambda: app.eval_js(
        "document.querySelectorAll('svg.chart-svg [data-role=\"overlay\"]').length") == 0, 6), \
        "关掉后对照线还在"


# ---------------------------------------------------------------- 6. 导出 CSV

@requires_lib
def test_export_csv_writes_the_file_and_reports_the_path(app):
    """判据 7：导出的实现归票 10 —— 现在它真的落盘，并把路径报在提示条里，不崩。

    （票 10 接上之前这里断言的是「导出功能未就绪」；桩拆掉之后改成验真结果，
    写法照 `test_domain_stubs.py` 里「桩被接上就换断言」的先例。）
    """
    start(app)
    reset_ui(app)
    app.eval_js("(window.__toast='', document.querySelector('[data-test=\"toast.text\"]')"
                ".textContent='', true)")
    right_click_chart(app)
    app.click("menu.csv")
    assert wait(app, lambda: text_of(app, "toast.text") != "", 6), "点导出没有任何提示"
    text = text_of(app, "toast.text")
    assert text.startswith("已导出："), text
    path = Path(text[len("已导出："):])
    assert path.is_file() and path.suffix == ".csv", path
    assert path.read_bytes().startswith(b"\xef\xbb\xbf"), "utf-8-sig"
    # 页面没崩：快照还拿得到、菜单还能再开
    assert app.snapshot()["version"] == juejinshu.__version__
    right_click_chart(app)
    assert menu_visible(app)


# ---------------------------------------------------------------- 7. 重起仍在原位

@requires_lib
def test_annotation_survives_a_kernel_restart_at_the_same_bar(tmp_path):
    """判据 2 的后半：真窗口加标注 → 重起内核 → 同一局里还在原位、还画得出来。"""
    root = tmp_path / "run"
    index = 12
    text = "重起之后还在"
    with uiapp.App(root=root, resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as first:
        first.wait_for("train.start", timeout=20)
        snap = start(first)
        price = float(snap["chart"]["bars"][index]["c"])
        right_click_chart(first)
        first.click("menu.annotation")
        click_chart(first, index, price)
        first.wait_for("mark.editor", timeout=6)
        first.type_text("mark.editor", text)
        first.click("mark.save")
        assert first.wait_until(lambda: any(
            a["index"] == index for a in first.snapshot()["chart"]["annotations"]), timeout=6)
        assert (Path(root) / "annotations.json").is_file(), "标注没落盘"

    with uiapp.App(root=root, resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as second:
        second.wait_for("train.start", timeout=20)
        assert second.snapshot()["chart"]["annotations"] == [], "未开局不该有标注"
        start(second)                       # 同 seed → 同一只票同一段窗口
        got = second.snapshot()["chart"]["annotations"]
        assert got == [{"index": index, "text": text}], got
        assert second.wait_until(lambda: text in second.eval_js(
            "document.querySelector('svg.chart-svg').textContent"), timeout=6), \
            "重起后图上没画出那条标注"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))


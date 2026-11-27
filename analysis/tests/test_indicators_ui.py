# -*- coding: utf-8 -*-
"""票 08 · 工具条（8 周期 + 指标 ▾）与图表三块版面的界面门。

两段：

* **静态**（不起浏览器）：`index.html` 的 8 个周期按钮不再置灰、指标菜单容器在位；
  `chart.js` 的 60/13/27 三块版面与 `main_lines/sub_lines` 接上；`screens.live.js`
  只发 `chart.period` / `chart.indicator` 两条命令、29 个键从快照目录来（不在界面写第二份）。
* **真窗口**（`requires_lib`）：点周期 → `chart.period_label` 与 `chart.bars` 跟着变；
  点「指标 ▾」→ 29 个键都在；换副图 → 图与 chip 同步；改参数 → 序列立刻变；
  换指标后**重起内核**（新的 App 指向同一个 `JJS_ROOT`）→ 还是那个指标（票面判据 5）。
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "juejinshu" / "ui"
PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")


def _ui(name: str) -> str:
    return (UI / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 静态：DOM 与脚本

def test_eight_period_buttons_are_live_and_the_indicator_menu_exists():
    html = _ui("index.html")
    for period in PERIODS:
        assert f'data-id="chart.period.{period}"' in html, period
    # 08 接上了：周期按钮与指标三个控件都不许再置灰
    for data_id in [f"chart.period.{period}" for period in PERIODS] + [
            "chart.indicator.main", "chart.indicator.sub", "chart.indicator.menu"]:
        tag = html.split(f'data-id="{data_id}"', 1)[1].split(">", 1)[0]
        assert "disabled" not in tag, data_id
    assert 'data-id="chart.indicator.panel"' in html
    assert 'data-id="chart.indicator.params"' in html
    assert 'data-test="chart.indicator.main"' in html
    assert 'data-test="chart.indicator.sub"' in html


def test_chart_js_uses_the_documented_panel_ratio():
    """`docs/02` §4：主图 60% / 量窗 13% / 副图 27%。"""
    js = _ui("chart.js")
    assert "RATIO" in js
    for ratio in ("0.60", "0.13", "0.27"):
        assert ratio in js, ratio
    assert "subLines" in js and "main_lines" in js or "sub_lines" in js
    assert 'data-period' in js and 'data-sub' in js


def test_screens_live_only_sends_the_two_commands_and_reads_the_catalog():
    js = _ui("screens.live.js")
    for period in PERIODS:
        assert f'"chart.period." + period' in js or "chart.period." in js
    assert 'send("chart.period"' in js
    assert 'send("chart.indicator"' in js
    # 29 个键从快照的 `catalog` 来：界面不写第二份清单
    assert "catalog" in js
    assert '"KDJ"' not in js and '"BOLL"' not in js, "指标键写进了界面 = 第二份清单"
    assert "ZINC" not in js


# ---------------------------------------------------------------- 真窗口

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-08")
    if LIB_PATH is None:  # pragma: no cover - 无资源的机器
        pytest.skip("本机没有资源库")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


def _live(app: uiapp.App) -> dict:
    """从首页点开局，等实战屏有数字（每次都用同一只票，用例之间不共享一局）。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=6)
    app.eval_js("JJS.state.pinned = null")
    app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=6)
    app.click("train.start")
    ok = app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live"
        and app.text("status.price") not in ("—", ""),
        timeout=15)
    assert ok, "开局后实战屏没出数字"
    return app.snapshot()


@requires_lib
def test_period_buttons_switch_the_chart_and_the_label(app):
    _live(app)
    deadline = time.perf_counter()
    app.click("chart.period.1w")
    ok = app.wait_until(lambda: app.snapshot()["chart"]["period"] == "1w", timeout=6)
    weekly_ms = (time.perf_counter() - deadline) * 1000
    assert ok, "点了「周」但快照里还是日线"
    assert app.wait_until(lambda: app.text("chart.period_label") == "周", timeout=6), \
        "工具条上的周期标签没跟着变"
    assert app.eval_js("document.querySelector('[data-id=\"chart.period.1w\"]').classList"
                       ".contains('on')") is True

    deadline = time.perf_counter()
    app.click("chart.period.5m")
    ok = app.wait_until(lambda: app.snapshot()["chart"]["period"] == "5m", timeout=6)
    minute_ms = (time.perf_counter() - deadline) * 1000
    assert ok
    bars = app.snapshot()["chart"]["bars"]
    assert len(bars) >= 241, "5 分钟左侧上下文不够 240 根"
    # 快照换了、SVG 还在上一帧（4 Hz 重绘，T5）：等它画出 5m 再比，别拿上一拍的元素断言
    drawn_period = app.expect(
        lambda: app.eval_js(
            "document.querySelector('svg.chart-svg').getAttribute('data-period')"),
        lambda got: got == "5m", what="图上画成 5 分钟")
    assert drawn_period == "5m"
    drawn_count = app.expect(
        lambda: app.eval_js(
            "Number(document.querySelector('svg.chart-svg').getAttribute('data-count'))"),
        lambda got: got == len(bars), what="图上根数跟上快照")
    assert drawn_count == len(bars)
    print(f"[08] 切周期到周线 {weekly_ms:.0f} ms / 5 分钟 {minute_ms:.0f} ms（{len(bars)} 根）",
          flush=True)
    app.click("chart.period.1d")


@requires_lib
def test_indicator_menu_lists_29_keys_and_switches_the_sub_panel(app):
    _live(app)
    assert app.snapshot()["chart"]["indicators"]["main"] == "MA"
    assert app.snapshot()["chart"]["indicators"]["sub"] == "MACD"
    app.click("chart.indicator.menu")
    assert app.eval_js("document.querySelector('[data-id=\"chart.indicator.panel\"]')"
                       ".hidden") is False
    main_items = app.eval_js("document.querySelectorAll('.im-items[data-slot=\"main\"] "
                             ".im-item').length")
    sub_items = app.eval_js("document.querySelectorAll('.im-items[data-slot=\"sub\"] "
                            ".im-item').length")
    assert (main_items, sub_items) == (6, 23), "主图 6 / 副图 23（docs/04 §5）"

    app.click("chart.indicator.sub.KDJ")
    ok = app.wait_until(
        lambda: app.snapshot()["chart"]["indicators"]["sub"] == "KDJ", timeout=6)
    assert ok, "点了副图 KDJ 但快照没变"
    assert app.wait_until(lambda: app.text("chart.indicator.sub") == "KDJ", timeout=6), \
        "chip 上还是旧指标"
    assert app.eval_js("document.querySelector('svg.chart-svg').getAttribute('data-sub')") == "KDJ"
    lines = app.snapshot()["chart"]["indicators"]["sub_lines"]
    assert [line["key"] for line in lines] == ["K", "D", "J"]
    assert app.eval_js("document.querySelector('[data-id=\"chart.indicator.panel\"]')"
                       ".hidden") is False, "选完菜单留着：下面就是参数框"


@requires_lib
def test_param_edit_takes_effect_and_survives_a_kernel_restart(tmp_path):
    """票面判据 5：改参数 → 重起内核 → 还是那个指标、那组参数（真窗口 + 真进程）。"""
    root = tmp_path / "run"
    with uiapp.App(root=root, resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as first:
        first.wait_for("train.start", timeout=20)
        _live(first)
        first.click("chart.indicator.menu")
        first.click("chart.indicator.main.BOLL")
        assert first.wait_until(
            lambda: first.snapshot()["chart"]["indicators"]["main"] == "BOLL", timeout=6)
        before = first.snapshot()["chart"]["indicators"]["main_lines"][1]["data"][-1]
        # 等界面把参数框也换成 BOLL 的再改（快照先变、DOM 后变，别抢跑）
        assert first.wait_until(
            lambda: first.eval_js(
                "document.querySelector('.im-group[data-slot=\"main\"] > span').textContent"
            ) == "BOLL", timeout=6), "参数框没跟着切到 BOLL"
        first.eval_js(
            "(()=>{const el=document.querySelector('.im-group[data-slot=\"main\"] "
            ".im-param input');el.value='10';"
            "el.dispatchEvent(new Event('change',{bubbles:true}));return 1;})()")
        assert first.wait_until(
            lambda: first.snapshot()["chart"]["indicators"]["params"]["BOLL"]["N"] == 10,
            timeout=6), "参数改了但内核没收到"
        after = first.snapshot()["chart"]["indicators"]["main_lines"][1]["data"][-1]
        assert before != after, "参数即时生效：上轨应当变了"

    # 同一个 JJS_ROOT 再起一次内核 = 真的重开程序
    with uiapp.App(root=root, resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as second:
        second.wait_for("train.start", timeout=20)
        got = second.snapshot()["chart"]
        assert got["indicators"]["main"] == "BOLL"
        assert got["indicators"]["params"]["BOLL"]["N"] == 10
        # 界面上那个 chip 也跟着恢复（不是只有内核记得）
        second.eval_js("JJS.setScreen('live')")
        assert second.wait_until(
            lambda: second.eval_js(
                "document.querySelector('[data-test=\"chart.indicator.main\"]').textContent"
            ) == "BOLL", timeout=6), "重开程序后 chip 上不是上次选的指标"

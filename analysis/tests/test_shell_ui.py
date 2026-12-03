# -*- coding: utf-8 -*-
"""票 02 · 界面门（真实窗口 + 真实输入 + 真实内核）。

宿主是 01 号票的 `analysis/uiapp.py`（起 `python -m juejinshu serve`、开 headless Edge、
按 `data-id` 点、按 `data-test` 读、截图）。本文件不再自带桩内核或第二套 CDP 客户端。

被测对象：`juejinshu/ui/**` 与 `docs/03` §4/§6/§7/§11 的契约——
四屏在、编号在、能换皮、能记住、缺资源不崩、命令真的发出去。
口径（买卖/统计/存档）不在这里断言：那是 04–13 号票的域测试与 `accept_v0` 的事。
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

import pytest

from analysis import uiapp

pytestmark = pytest.mark.ui

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "juejinshu" / "ui"
REPORTS = ROOT / "analysis" / "reports"


def _fake_resource_lib(base: Path) -> Path:
    """最小可用资源库替身：`ready` 的唯一判据是存在 coverage.db（`data/resource.py`）。"""
    lib = base / "resource_lib"
    lib.mkdir(parents=True, exist_ok=True)
    (lib / "coverage.db").write_bytes(b"")
    return lib


def _toast_visible(app: uiapp.App) -> bool:
    return bool(app.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden===false"))


def _screen(app: uiapp.App) -> str:
    return app.eval_js("document.body.dataset.screen")


def _reload(app: uiapp.App) -> None:
    app.cdp.navigate(app.url)
    app.wait_for("train.start", timeout=10)


# --------------------------------------------------------------- 夹具


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-shell")
    with uiapp.App(root=base / "run", resource_lib=_fake_resource_lib(base),
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=15)
        yield instance


@pytest.fixture()
def home(app):
    """每个用例从首页、日间、无提示的状态开始。"""
    app.eval_js("localStorage.clear();JJS.applyThemeName('day');JJS.setScreen('home');")
    app.wait_for("train.start")
    yield app
    app.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden=true")


# --------------------------------------------------------------- 首页


def test_home_visible_within_three_seconds(app):
    """启动 → 3 秒内首页可见、主按钮可点（票面判据）。"""
    started = time.perf_counter()
    app.cdp.navigate(app.url)
    seen = None
    while time.perf_counter() - started < 3.0:
        if app.eval_js("!!document.querySelector('[data-id=\"train.start\"]')"):
            seen = time.perf_counter() - started
            break
        time.sleep(0.04)
    assert seen is not None, "首页 3 秒内没出现"
    print("[shell] 首页可见 {:.0f} ms".format(seen * 1000), file=sys.stderr)

    assert "掘金鼠" in app.eval_js("document.querySelector('.brand').textContent")
    assert "开始训练" in app.eval_js(
        "document.querySelector('[data-id=\"train.start\"]').textContent"
    )
    assert "隐藏日期与名称" in app.eval_js(
        "document.querySelector('[data-screen=\"home\"] .start-card .sub').textContent"
    )
    for chip in ("cash", "span", "short", "hide", "random"):
        assert app.eval_js(
            "document.querySelectorAll('[data-id=\"train.chip.%s\"]').length" % chip
        ) == 1
    # 4 个统计位、4 列存档表头
    assert app.eval_js(
        "document.querySelectorAll('[data-screen=\"home\"] .stat').length"
    ) == 4
    assert app.eval_js(
        "document.querySelectorAll('[data-screen=\"home\"] .arch-head > span').length"
    ) == 4


def test_home_numbers_come_from_the_snapshot(home):
    """首页显示的是快照里的数（没有真数据时是 0 局/— 而不是瞎编）。"""
    snap = home.snapshot()
    stats = snap["home"]["stats"]
    # 首页第一拍画的是占位（「—」），数字要等第一条快照回来：先等再比，判据不变
    sessions = home.expect(lambda: home.text("home.stat.sessions"),
                           lambda got: got == "%d 局" % stats["sessions"],
                           what="首页局数")
    assert sessions == "%d 局" % stats["sessions"]
    winrate = home.expect(lambda: home.text("home.stat.winrate"),
                          lambda got: got == "%.1f%%" % stats["win_rate"],
                          what="首页胜率")
    assert winrate == "%.1f%%" % stats["win_rate"]
    assert home.text("home.stat.return").endswith("%")
    dd = stats["max_drawdown"]
    shown = home.text("home.stat.drawdown")
    assert shown == ("0.00%" if dd == 0 else "-%.2f%%" % abs(dd)), shown
    assert home.text("data.summary").startswith("资源库就绪")


def test_empty_archives_show_empty_state(home):
    """无存档 → 「还没有训练记录，开始第一局」（docs/02 §3 / §9）。"""
    assert home.snapshot()["home"]["archives"] == []
    home.wait_for("state.empty", timeout=5)
    assert "还没有训练记录，开始第一局" in home.eval_js(
        "document.querySelector('[data-id=\"state.empty\"]').innerText"
    )
    assert home.eval_js("document.querySelectorAll('[data-id=\"home.archive.row\"]').length") == 0


def test_chip_opens_options_without_leaving_page(home):
    """chip 点击就地展开；跨度三选一 + 300–500 输入框；两套主题都看得清。"""
    home.click("train.chip.span")
    assert home.eval_js("document.getElementById('chip-panel').hidden") is False
    assert _screen(home) == "home"
    for opt in ("313", "custom", "unlimited", "input"):
        assert home.eval_js(
            "document.querySelector('[data-id=\"train.span.%s\"]').offsetParent!==null" % opt
        ), "跨度选项 train.span.%s 没露出来" % opt
    home.click("train.span.custom")
    assert home.eval_js(
        "document.querySelector('[data-id=\"train.span.input\"]').disabled"
    ) is False
    home.click("train.span.unlimited")
    assert "不限" in home.expect(lambda: home.text("start.span"),
                                       lambda got: "不限" in got, what="跨度标签")
    for theme in ("day", "night"):
        home.eval_js("JJS.applyThemeName('%s')" % theme)
        fg = home.eval_js(
            "getComputedStyle(document.querySelector('[data-id=\"train.span.input\"]')).color"
        )
        bg = home.eval_js(
            "getComputedStyle(document.querySelector('[data-id=\"train.span.input\"]')).backgroundColor"
        )
        assert fg and bg and fg != bg, "%s 下跨度输入框看不清" % theme
    home.eval_js("JJS.applyThemeName('day')")


# --------------------------------------------------------------- 主题


def test_theme_toggle_applies_and_survives_reload(home):
    """`theme.toggle` 即时生效 + 发回内核 + 重载后仍保持（docs/02 §3 / §10）。"""
    assert home.eval_js("document.body.dataset.theme") == "day"
    before = home.eval_js("getComputedStyle(document.body).backgroundColor")
    home.click("theme.toggle")
    home.wait_until(lambda: home.eval_js("document.body.dataset.theme") == "night", timeout=3)
    assert home.eval_js("getComputedStyle(document.body).backgroundColor") != before
    assert "夜间" not in home.eval_js(
        "document.querySelector('[data-id=\"theme.toggle\"]').textContent"
    )
    assert home.wait_until(
        lambda: any(s["cmd"] == "theme.toggle" for s in home.eval_js("JJS.state.sent")),
        timeout=4,
    ), "点主题按钮没把 theme.toggle 发出去"

    _reload(home)
    assert home.eval_js("document.body.dataset.theme") == "night", "重载后主题丢了"


def test_tweaks_panel_opens_and_changes_accent(home):
    """`theme.tweaks` 打开调色面板；改强调色 → 用户看到的颜色跟着变，重载后仍记得。"""
    home.click("nav.settings")
    home.wait_until(lambda: _screen(home) == "settings", timeout=3)
    home.click("theme.tweaks")
    assert home.eval_js("document.getElementById('tw-panel').hidden") is False
    cta = '[data-id="train.start"]'
    before = home.eval_js("getComputedStyle(document.querySelector('%s')).backgroundColor" % cta)
    home.eval_js(
        """(()=>{const el=document.querySelector('[data-id="theme.color.accent"]');
        el.value='#22cc88';el.dispatchEvent(new Event('input',{bubbles:true}));return true;})()"""
    )
    home.wait_until(
        lambda: home.eval_js("getComputedStyle(document.querySelector('%s')).backgroundColor" % cta)
        == "rgb(34, 204, 136)",
        timeout=3,
    )
    assert home.eval_js(
        "getComputedStyle(document.querySelector('%s')).backgroundColor" % cta
    ) == "rgb(34, 204, 136)", "改强调色后开始按钮没变色"
    assert before != "rgb(34, 204, 136)"
    for key in ("bg", "panel", "fg", "accent", "up", "down", "line", "muted"):
        assert home.eval_js(
            "document.querySelectorAll('[data-id=\"theme.color.%s\"]').length" % key
        ) == 1
    _reload(home)
    assert home.eval_js(
        "getComputedStyle(document.querySelector('%s')).backgroundColor" % cta
    ) == "rgb(34, 204, 136)", "重载后调色丢了"
    home.eval_js("localStorage.clear()")


def test_radius_and_font_scale_are_live(home):
    """圆角与字号也走 token：改一处，卡片圆角与正文字号跟着变（adr/0003）。"""
    home.eval_js("JJS.openTweaks(true)")
    home.eval_js(
        """(()=>{const el=document.querySelector('[data-id="theme.radius"]');
        el.value='6';el.dispatchEvent(new Event('input',{bubbles:true}));return true;})()"""
    )
    assert home.eval_js(
        "getComputedStyle(document.querySelector('.panel-card')).borderTopLeftRadius"
    ) == "6px"
    home.eval_js(
        """(()=>{const el=document.querySelector('[data-id="theme.fontScale"]');
        el.value='1.15';el.dispatchEvent(new Event('input',{bubbles:true}));return true;})()"""
    )
    assert abs(float(home.eval_js("parseFloat(getComputedStyle(document.body).fontSize)")) - 16.1) < 0.2
    assert home.eval_js("document.querySelector('[data-test=\"theme.fontScale\"]').textContent") == "1.15"
    home.eval_js("localStorage.clear();JJS.openTweaks(false)")


def test_short_badge_follows_capabilities(home):
    """键位角标由 `capabilities.touch` 决定（docs/02 §12）。"""
    assert home.eval_js("document.body.dataset.touch") == "false"
    assert home.eval_js(
        "getComputedStyle(document.querySelector('[data-id=\"order.buy\"] kbd')).display"
    ) != "none"
    home.eval_js("JJS.applyCapabilities({touch:true})")
    assert home.eval_js(
        "getComputedStyle(document.querySelector('[data-id=\"order.buy\"] kbd')).display"
    ) == "none"
    home.eval_js("JJS.applyCapabilities({touch:false})")


# --------------------------------------------------------------- 四态与路由


def test_resource_missing_keeps_page_alive_not_crash(tmp_path, monkeypatch):
    """资源库缺失 → 首页照常渲染、训练置灰、一行提示；**不摆错误块、不崩**。

    `tablet-p3b` 票 05 改了口径（`docs/02` §8/§9）：没数据是产品态，不是错误态。
    旧行为是 `state.error` 那一层写「找不到行情资源库 + 设置 YF_RESOURCE_LIB…」，
    平板上既看不懂又指不动 —— 现在只有「开始训练」下面那一句「还没有行情数据」。
    这条用例守的是同一件旧事（缺库时页面必须活着、看得懂），判据跟着口径一起换了。
    """
    # `YF_RESOURCE_LIB` 优先级最高，会盖掉下面传进去的空目录；本机有真库时先摘掉。
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    empty_dir = tmp_path / "no-library-here"
    empty_dir.mkdir()
    with uiapp.App(root=tmp_path / "run", resource_lib=empty_dir) as broken:
        broken.wait_for("train.start", timeout=15)
        hint = broken.expect(
            lambda: broken.eval_js(
                "(() => { const el = document.querySelector('[data-test=\"start.hint\"]');"
                " const err = document.querySelector('[data-id=\"state.error\"]');"
                " const btn = document.querySelector('[data-id=\"train.start\"]');"
                " return { hint: el ? !el.hidden : null,"
                "          text: el ? String(el.textContent || '').trim() : null,"
                "          err: err ? !err.hidden : null,"
                "          disabled: btn ? !!btn.disabled : null }; })()"),
            lambda got: bool(got.get("hint")) and got.get("disabled") is True,
            timeout=10)
        assert hint["text"] == "还没有行情数据"
        assert hint["err"] is False, "没数据不该摆错误块（那一层留给「连不上内核」）"
        body = broken.eval_js("document.body.innerText")
        assert "找不到行情资源库" not in body
        assert "YF_RESOURCE_LIB" not in body
        # 统计位显示快照里的真值（内核此刻给的是 0 局，不是编出来的数）
        assert broken.text("home.stat.sessions") == "%d 局" % broken.snapshot()["home"]["stats"]["sessions"]
        shot = broken.shot("t02-resource-missing")
        REPORTS.mkdir(parents=True, exist_ok=True)  # reports/*.png 被 gitignore，干净 clone 里没有这个目录
        shutil.copy(shot, REPORTS / "t02-resource-missing.png")


def test_stats_show_placeholder_when_snapshot_has_no_home(home):
    """快照里根本没有 `home` 分区时，4 个统计位显示 `—`（不是 0，也不是空白）。

    四个读数必须在同一句 JS 里取完：界面每 1s 轮询 `/api/snapshot` 并重绘，
    分四次往返读数会被轮询覆盖（第 4 个读数已经是内核真值，红得毫无道理）。
    """
    slots = ["sessions", "winrate", "return", "drawdown"]
    expr = (
        "(JJS.applySnapshot(Object.assign({}, JJS.state.snap, {home:null})),"
        " %s.map(function (k) {"
        " return document.querySelector('[data-test=\"home.stat.' + k + '\"]').textContent; }))"
        % json.dumps(slots)
    )
    assert home.eval_js(expr) == ["—"] * len(slots)
    # 轮询下一拍本来也会回到内核真值；这里显式同步一次，别让后面的用例读到残影。
    home.eval_js("JJS.applySnapshot(%s)" % json.dumps(home.snapshot(), ensure_ascii=False))


def test_screens_route_by_nav(home):
    """四屏切换 + 设置四段 tab。"""
    assert _screen(home) == "home"
    home.click("nav.settings")
    home.wait_until(lambda: _screen(home) == "settings", timeout=3)
    assert home.eval_js("document.querySelector('[data-screen=\"settings\"]').hidden") is False
    assert home.eval_js("document.querySelector('[data-screen=\"home\"]').hidden") is True
    home.click("nav.back")
    home.wait_until(lambda: _screen(home) == "home", timeout=3)

    home.click("nav.settings")
    for tab in ("appearance", "training", "data", "about"):
        home.click("settings.tab." + tab)
        home.wait_until(
            lambda t=tab: home.eval_js(
                "document.querySelector('[data-id=\"settings.tab.%s\"]').getAttribute('aria-selected')" % t
            ) == "true",
            timeout=3,
        )
        assert home.eval_js("document.querySelector('[data-pane=\"%s\"]').hidden" % tab) is False
        assert home.eval_js("document.querySelectorAll('[data-pane]:not([hidden])').length") == 1
    home.click("nav.home")


def test_phase_decides_the_main_screen(home):
    """phase 决定主屏：训练中 → 实战，复盘 → 结算（本票只做路由）。

    轮询是 4 Hz，所以这里在同一次求值里「应用快照 → 立刻读屏」，
    不然下一次轮询会把注入的 phase 冲回 idle。
    """
    for phase, screen in (("training", "live"), ("reviewing", "settle"), ("idle", "home")):
        got = home.eval_js(
            "(JJS.applySnapshot(Object.assign({}, JJS.state.snap, {phase:'%s'})),"
            " document.body.dataset.screen)" % phase
        )
        assert got == screen, "phase=%s 时落到 %s 屏（应 %s）" % (phase, got, screen)


def test_disabled_controls_explain_themselves(home):
    """别的票的控件先置灰，并写明原因（docs/03 §11）。"""
    home.eval_js("JJS.setScreen('live')")
    # 票 06 / docs/02 §9：做空没开的一局，开空/平空**整条移除**（不是置灰）
    for sid in ("order.short", "order.cover"):
        assert home.eval_js(
            "(()=>{const b=document.querySelector('[data-id=\"%s\"]');"
            "return !b || b.hidden || getComputedStyle(b).display === 'none';})()" % sid
        ) is True, "%s 该整条移除，而不是留一个灰键" % sid
    assert home.eval_js("document.querySelector('[data-id=\"order.buy\"]').disabled") is False
    # 08 已接周期与指标（`chart.period.*` / `chart.indicator.*` 不再置灰），这里只剩 05 的缩放
    for sid in ("chart.zoom.in",):
        assert home.eval_js("document.querySelector('[data-id=\"%s\"]').disabled" % sid) is True
        assert home.eval_js("document.querySelector('[data-id=\"%s\"]').title" % sid).strip()
    assert home.eval_js(
        "document.querySelector('[data-id=\"chart.period.5m\"]').disabled") is False
    assert home.eval_js(
        "document.querySelector('[data-id=\"chart.indicator.menu\"]').disabled") is False
    # 实战屏现在露出的是占位图区，不是空白
    assert home.eval_js("document.getElementById('chart-placeholder').hidden") is False
    home.eval_js("JJS.setScreen('settle')")
    for sid in ("settle.replay", "settle.csv"):
        assert home.eval_js("document.querySelector('[data-id=\"%s\"]').disabled" % sid) is True
        assert home.eval_js("document.querySelector('[data-id=\"%s\"]').title" % sid).strip()
    assert home.eval_js(
        "(()=>{const t=document.getElementById('tpl-settle-row');"
        "return !!t && !!t.content.querySelector('[data-id=\"settle.marker.row\"][data-seq]');})()"
    )
    home.eval_js("JJS.setScreen('home')")


def test_toast_carries_kernel_text_and_dismisses(home):
    """命令失败 → toast 显示内核给的 error.text；点掉时发 `ui.dismiss`。"""
    expected = home.command("train.start", {"cash": 100000, "span_days": 313})
    if expected.get("ok"):
        pytest.skip("开局已接（04 号票）：这条失败路径改由别的命令覆盖")
    home.click("train.start")
    home.wait_until(lambda: _toast_visible(home), timeout=4)
    assert home.text("toast.text") == expected["error"]["text"]
    assert any(s["cmd"] == "train.start" for s in home.eval_js("JJS.state.sent"))
    home.click("app.toast")
    home.wait_until(lambda: not _toast_visible(home), timeout=3)
    assert home.wait_until(
        lambda: any(s["cmd"] == "ui.dismiss" for s in home.eval_js("JJS.state.sent")), timeout=3
    ), "点 toast 没发 ui.dismiss"


# --------------------------------------------------------------- 尺寸


def _assert_metrics(app: uiapp.App, width: int) -> None:
    overflow = app.eval_js(
        "document.documentElement.scrollWidth-document.documentElement.clientWidth"
    )
    assert overflow <= 1, "%d 宽时横向溢出 %dpx" % (width, overflow)
    top = app.eval_js("document.querySelector('.topbar').getBoundingClientRect().height")
    assert abs(top - 48) <= 0.6, "%d 宽时顶部条 %s（应 48）" % (width, top)
    app.eval_js("JJS.setScreen('live')")
    for sel, want, name in (
        (".chart-toolbar", 34, "图表工具条"),
        (".action-bar", 72, "操作条"),
    ):
        got = app.eval_js(
            "document.querySelector('%s').getBoundingClientRect().height" % sel
        )
        assert abs(got - want) <= 0.6, "%d 宽时%s %s（应 %d）" % (width, name, got, want)
    box = app.bounding_box("order.buy")
    assert abs(box["height"] - 56) <= 0.6, "%d 宽时操作按钮高 %s（应 56）" % (width, box["height"])
    assert box["width"] >= 85.4, "%d 宽时操作按钮宽 %s（应 ≥86）" % (width, box["width"])
    app.eval_js("JJS.setScreen('home')")


def test_layout_metrics_at_1440(app):
    app.cdp.navigate(app.url)
    app.wait_for("train.start", timeout=10)
    _assert_metrics(app, 1440)


def test_layout_metrics_at_1200(tmp_path):
    """docs/02 §2：最小窗口 1280×800，但 1200 宽也要不溢出、按钮不变形。"""
    with uiapp.App(root=tmp_path / "run", resource_lib=_fake_resource_lib(tmp_path),
                   window_size=(1200, 800)) as narrow:
        narrow.wait_for("train.start", timeout=15)
        _assert_metrics(narrow, 1200)
        REPORTS.mkdir(parents=True, exist_ok=True)
        narrow.eval_js(
            "document.querySelector('[data-id=\"app.toast\"]').hidden=true;"
            "JJS.applyThemeName('day');JJS.setScreen('home')"
        )
        time.sleep(0.35)
        shutil.copy(narrow.shot("t02-home-day-1200x800"),
                    REPORTS / "t02-home-day-1200x800.png")
        assert (REPORTS / "t02-home-day-1200x800.png").stat().st_size > 8000


# --------------------------------------------------------------- 证据


def test_screenshots_for_visual_review(home):
    """留证：1200×800 与 1440×900 各一张（reports/*.png 已被 .gitignore 忽略）。"""
    REPORTS.mkdir(parents=True, exist_ok=True)

    def shot(name: str, js: str = "", delay: float = 0.35) -> None:
        if js:
            home.eval_js(js)
        time.sleep(delay)
        # 截图前收掉提示：截图是看版面的，提示条另有断言
        home.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden=true")
        time.sleep(0.05)
        shutil.copy(home.shot(name), REPORTS / (name + ".png"))

    shot("t02-home-day-1440x900", "JJS.applyThemeName('day');JJS.setScreen('home')")
    shot("t02-home-night-1440x900", "JJS.applyThemeName('night')")
    shot("t02-live-night-1440x900", "JJS.setScreen('live')")
    shot("t02-settle-night-1440x900", "JJS.setScreen('settle')")
    shot("t02-settings-day-1440x900", "JJS.applyThemeName('day');JJS.setScreen('settings')")
    home.eval_js("JJS.setScreen('home')")
    for name in (
        "t02-home-day-1440x900.png",
        "t02-home-night-1440x900.png",
        "t02-live-night-1440x900.png",
        "t02-settle-night-1440x900.png",
        "t02-settings-day-1440x900.png",
    ):
        assert (REPORTS / name).stat().st_size > 8000, "%s 是空图" % name


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

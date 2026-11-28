# -*- coding: utf-8 -*-
"""平板契约 · sim 环：PC 上用 headless Edge 钉住平板视口，量同一批几何与触控。

和 `test_shell_tablet_layout.py` 的分工：那一份钉的是**票 01 的六条**（909/780/挤压/720p）；
这一份是**机制**，钉的是「把这套东西放到平板上还成不成立」：

* 视口表来自真机实测（`analysis/reports/tablet-device.json`），不是猜的：
  全屏 1363×909（未来 APK 容器）、浏览器标签 1363×780、分屏 1222×764、竖屏 909×1234；
* 判据在 `analysis/tablet_contract.py` —— 与 device 环**同一份**，所以两环的绿是同一件事；
* 触控命中 48 是**棘轮**（`analysis/tablet_allowlist.json`）：存量欠账只报告，新冒出来的直接红。

测量脚本是 `analysis/tablet_probe.js`；本文件不另写几何 JS。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from analysis import tablet_contract as contract
from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

HERE = Path(__file__).resolve().parent
PROBE_JS = (HERE.parent / "tablet_probe.js").read_text(encoding="utf-8")
ALLOWLIST_PATH = HERE.parent / "tablet_allowlist.json"
REPORT_PATH = HERE.parent / "reports" / "tablet-sim.json"

DPR = 2.5
CAPS_TABLET = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}


@dataclass(frozen=True)
class Profile:
    name: str
    w: int
    h: int
    fit: bool
    why: str


#: 四个视口全部是**真机量到的**（M367FC，2272×3408 物理 / 400 dpi → 逻辑 ×2.5）。
PROFILES = (
    Profile("full", 1363, 909, True, "平板全屏（`adr/0016` 基线，未来 APK 容器的形状）"),
    Profile("tab", 1363, 780, True, "浏览器标签模式：真机 Edge 全屏窗口实测 1363×780"),
    Profile("split", 1222, 764, True, "真机分屏实测 1222×764（比 780 还矮 16，仍在「不滚」那一档）"),
    Profile("portrait", 909, 1234, False, "竖屏实测 909×1234：非基线，允许滚动，但三级下限与命中要成立"),
)


def _allow() -> set[str]:
    data = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))
    return set(data["entries"])


def _deferred() -> set[str]:
    data = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))
    return set(data.get("deferred") or {})


@dataclass
class Recorder:
    """把每个视口量到的摘要记下来，**每加一行就落盘**（别等夹具收尾：
    收尾写文件时最后那条断言已经跑完了，`test_report_is_written` 会读到一个不存在的文件）。"""

    rows: list[dict] = field(default_factory=list)

    def add(self, profile: Profile, screen: str, probe: dict, failures: list[str]) -> None:
        self.rows.append({"profile": profile.name, "why": profile.why,
                          "screen": screen, "summary": contract.summary(probe),
                          "failures": failures,
                          "notes": contract.notes(probe, allow_small=_allow())})
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(
            {"kind": "tablet-sim",
             "profiles": [{"name": p.name, "why": p.why,
                           "viewport": {"w": p.w, "h": p.h}, "fit": p.fit} for p in PROFILES],
             "rows": self.rows}, ensure_ascii=False, indent=1), encoding="utf-8")


def _pin(app: uiapp.App, profile: Profile) -> None:
    app.cdp.emulate_device(device_scale_factor=DPR, width=profile.w, height=profile.h)
    app.wait_until(lambda: app.eval_js("[innerWidth, innerHeight]") == [profile.w, profile.h],
                   timeout=10)


def _show(app: uiapp.App, screen: str) -> None:
    app.eval_js("JJS.setScreen(%s)" % json.dumps(screen))
    if screen == "live":
        app.wait_until(lambda: app.eval_js(
            "(function(){var s=document.querySelector('svg.chart-svg');"
            "return !!(s && s.getAttribute('data-count') && s.getAttribute('data-count') !== '0')})()"),
            timeout=15)
    app.settle(0.25)


def _probe(app: uiapp.App) -> dict:
    return dict(app.eval_js(PROBE_JS + "\n;__jjsProbe({hitMin: 48})") or {})


def _measure(app: uiapp.App, profile: Profile, screen: str) -> tuple[dict, list[str]]:
    _pin(app, profile)
    # 先等能力位落定（`body[data-touch]` 由第一帧快照写入）：P2 的 48 命中全挂在
    # `body[data-touch="true"]` 上，早量一拍量到的是 PC 尺寸 —— 那不是缺陷，是还没换挡。
    app.wait_until(lambda: app.eval_js("document.body.dataset.touch") == "true", timeout=20)
    _show(app, screen)
    probe = _probe(app)
    bad = contract.failures(probe, allow_small=_allow(),
                            require_fit=profile.fit,
                            require_chart=(screen == "live"),
                            require_scale=(screen == "live"),
                            require_bar_in_view=(screen == "live" and profile.fit))
    return probe, bad


# ------------------------------------------------------------------ 夹具


@pytest.fixture(scope="module")
def report() -> Recorder:
    rec = Recorder()
    yield rec
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {"kind": "tablet-sim", "profiles": [
        {"name": p.name, "why": p.why, "viewport": {"w": p.w, "h": p.h}, "fit": p.fit}
        for p in PROFILES], "rows": rec.rows}
    REPORT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


@pytest.fixture(scope="module")
def home_app(tmp_path_factory):
    """首页那一份（还没开局）：量完不复用给训练屏，免得「钉了视口忘了换屏」。"""
    base = tmp_path_factory.mktemp("jjs-tablet-home")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1363, 909), env=CAPS_TABLET, timeout=60) as instance:
        instance.wait_for("train.start", timeout=25)
        yield instance


@pytest.fixture(scope="module")
def live_app(tmp_path_factory):
    """训练屏那一份：真开局，图表里有真 K 线（占位图量出来的高度没有意义）。"""
    base = tmp_path_factory.mktemp("jjs-tablet-live")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1363, 909), env=CAPS_TABLET, timeout=60) as instance:
        instance.wait_for("train.start", timeout=25)
        instance.click("train.start")
        assert instance.wait_until(lambda: instance.page_snap("phase") == "training",
                                   timeout=30), "开局没进训练态"
        yield instance


# ------------------------------------------------------------------ 首页


@pytest.mark.parametrize("profile", PROFILES, ids=[p.name for p in PROFILES])
def test_home_is_green(home_app, report, profile):
    probe, bad = _measure(home_app, profile, "home")
    report.add(profile, "home", probe, bad)
    assert not bad, "%s（%s）首页不合格：\n  %s" % (profile.name, profile.why,
                                                 "\n  ".join(bad))


# ------------------------------------------------------------------ 训练屏


@pytest.mark.parametrize("profile", PROFILES, ids=[p.name for p in PROFILES])
def test_live_is_green(live_app, report, profile):
    probe, bad = _measure(live_app, profile, "live")
    if not profile.fit:
        # 非基线（竖屏）：操作条放不下时横向滚是合法退路 —— 要求「划得出每个按钮」，
        # 不要求「一眼全在视口里」（`require_bar_in_view=False` 已在 `_measure` 里关掉）。
        # 划到头仍够不着的必须在 allowlist 的 `deferred` 段登记，否则红。
        live_app.eval_js("(function(){var b=document.querySelector('.action-bar');"
                         "if(!b) return null; b.scrollLeft = b.scrollWidth; return b.scrollLeft})()")
        live_app.settle(0.2)
        at_end = _probe(live_app)
        gaps, known = contract.bar_reachable([probe, at_end], _deferred())
        bad += ["%sx%s：操作按钮 %s 划到头也点不到"
                % (profile.w, profile.h, tid) for tid in gaps]
        report.add(profile, "live:bar-end", at_end, [])
        live_app.eval_js("(function(){var b=document.querySelector('.action-bar');"
                         "if(b) b.scrollLeft = 0; return null})()")
    report.add(profile, "live", probe, bad)
    assert not bad, "%s（%s）训练屏不合格：\n  %s" % (profile.name, profile.why,
                                                   "\n  ".join(bad))


# ------------------------------------------------------------------ 竖屏：允许滚，但滚得到


def test_portrait_axis_is_reachable(live_app, report):
    """竖屏非基线（`docs/02` §2）：允许滚，但滚到底必须看到日期轴，且三级下限还在。"""
    profile = next(p for p in PROFILES if p.name == "portrait")
    _pin(live_app, profile)
    _show(live_app, "live")
    first = _probe(live_app)
    report.add(profile, "live:top", first, contract.failures(
        first, allow_small=_allow(), require_fit=False, require_scale=True))
    live_app.eval_js("(function(){var s=document.querySelector('.screen:not([hidden])');"
                     "s.scrollTop = s.scrollHeight; return s.scrollTop})()")
    live_app.settle(0.25)
    bottom = _probe(live_app)
    report.add(profile, "live:bottom", bottom, contract.failures(
        bottom, allow_small=_allow(), require_fit=False, require_scale=True))
    axis = bottom.get("axis") or {}
    assert axis.get("bottom") is not None, "竖屏滚到底没有日期轴"
    assert axis["bottom"] <= bottom["vp"]["h"] + 0.6, (
        "竖屏滚到底日期轴仍在视口外（底边 %.1f > 视口 %s）" % (axis["bottom"], bottom["vp"]["h"]))


# ------------------------------------------------------------------ 旋转：同一条规则


def test_rotation_recomputes_with_the_same_rule(live_app, report):
    """横→竖→横：两次横向的每个面板必须一致（≤1px），竖屏不许把下限吃掉。"""
    full = next(p for p in PROFILES if p.name == "full")
    portrait = next(p for p in PROFILES if p.name == "portrait")
    first, bad_first = _measure(live_app, full, "live")
    mid, bad_mid = _measure(live_app, portrait, "live")
    again, bad_again = _measure(live_app, full, "live")
    report.add(full, "live:after-rotation", again, bad_again)
    assert not bad_first and not bad_again, "旋转回来的横向不合格：%s / %s" % (
        bad_first, bad_again)
    for key in ("main", "vol", "sub"):
        a, b = first["panes"].get(key), again["panes"].get(key)
        assert a is not None and b is not None and abs(a - b) <= 1.0, (
            "%s 面板横→竖→横不一致：%s vs %s" % (key, a, b))
    assert mid["vp"]["w"] == portrait.w, "竖屏视口没钉住：%s" % mid["vp"]


# ------------------------------------------------------------------ 真的点得动


def test_round_advances_with_real_clicks(live_app):
    """在平板视口下连点三次「下一根」：界面得真的往前走（几何绿不等于用得动）。"""
    profile = next(p for p in PROFILES if p.name == "tab")
    _pin(live_app, profile)
    _show(live_app, "live")
    read = ("(function(){var el=document.querySelector('.live-top');"
            "return el ? el.textContent.trim() : ''})()")
    before = live_app.eval_js(read)
    for _ in range(3):
        live_app.click("replay.next")
    live_app.settle(0.3)
    after = live_app.eval_js(read)
    assert before and after and before != after, (
        "连点三次「下一根」后行情行没变（%r → %r）" % (before, after))


def test_report_is_written(report):
    """sim 环的读数落盘：device 环拿它当「模拟可信度」的对照。"""
    assert REPORT_PATH.is_file(), "sim 报告没写出来：%s" % REPORT_PATH
    data = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    assert data["kind"] == "tablet-sim"
    assert len(data["rows"]) >= len(PROFILES) * 2, (
        "报告里的行数 %d 少于视口×屏数" % len(data["rows"]))
    seen = {(row["profile"], row["screen"]) for row in data["rows"]}
    for profile in PROFILES:
        assert (profile.name, "live") in seen, "缺 %s 的训练屏读数" % profile.name

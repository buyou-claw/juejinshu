# -*- coding: utf-8 -*-
"""P2-07/08 · 触控命中清账（棘轮清零）。

P2 的机械完工判据（`docs/05` §12.5）：`analysis/tablet_allowlist.json` 的 `entries` 与
`deferred` **两段都空**，而四视口（1363×909 / 1363×780 / 1222×764 / 909×1234）在
`tablet_contract.failures()` 下**零红**。也就是说：欠账不是「登记着不报」，是真没了。

另加一条口径断言：`docs/02` §2 的**操作按钮 68 高 / ≥104 宽**落在 `train.start` 上
（结算三键用 computed `min-height` 盯，那三键要真结算一局才在屏上）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis import tablet_contract as contract
from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui, pytest.mark.slow]

CAPS = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}
DPR = 2.5
ALLOWLIST = Path(__file__).resolve().parent.parent / "tablet_allowlist.json"
PROBE_JS = (Path(__file__).resolve().parent.parent / "tablet_probe.js").read_text(encoding="utf-8")

PROFILES = (("full", 1363, 909, True), ("tab", 1363, 780, True),
            ("split", 1222, 764, True), ("portrait", 909, 1234, False))


def allowlist() -> dict:
    return json.loads(ALLOWLIST.read_text(encoding="utf-8"))


def test_allowlist_has_no_debt_left():
    """两段都空 —— 这就是「P2 完工」的机械证据；新冒出来的小目标会直接红（不再有白名单）。"""
    data = allowlist()
    assert data["entries"] == {}, "触控欠账还留着：%s" % sorted(data["entries"])
    assert (data.get("deferred") or {}) == {}, "够不着的还留着：%s" % sorted(data.get("deferred") or {})


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    root = tmp_path_factory.mktemp("p2-hit")
    with uiapp.App(root=root, resource_lib=LIB_PATH, env=CAPS,
                   window_size=(1363, 909), seed=20260101) as live:
        live.command("train.start", {"cash": 100000, "span_days": 120})
        live.wait_until(lambda: live.eval_js("JJS.state.phase") == "training", timeout=30)
        yield live


def _pin(app: uiapp.App, w: int, h: int) -> None:
    app.cdp.emulate_device(device_scale_factor=DPR, width=w, height=h)
    app.wait_until(lambda: app.eval_js("[innerWidth, innerHeight]") == [w, h], timeout=15)


def _probe(app: uiapp.App) -> dict:
    return dict(app.eval_js(PROBE_JS + "\n;__jjsProbe({hitMin: 48})") or {})


def _show(app: uiapp.App, screen: str) -> None:
    app.eval_js("JJS.setScreen(%s)" % json.dumps(screen))
    app.settle(0.3)


@pytest.mark.parametrize("name,w,h,fit", PROFILES)
def test_no_small_targets_in_any_viewport(app, name, w, h, fit):
    """四个真机视口、两屏（首页 / 实战）：没有 <48 命中，也没有「够不着」。"""
    _pin(app, w, h)
    for screen in ("live", "home"):
        _show(app, screen)
        probe = _probe(app)
        bad = contract.failures(probe, allow_small=set(), require_fit=fit,
                                require_chart=(screen == "live"),
                                require_scale=(screen == "live"),
                                require_bar_in_view=(screen == "live" and fit))
        assert bad == [], "%s/%s：%s" % (name, screen, bad)
        notes = contract.notes(probe, allow_small=set())
        assert not any("欠账" in line for line in notes), (name, screen, notes)
        assert not any("可以从表里删" in line for line in notes), (name, screen, notes)


def test_start_button_is_68_high_and_settle_buttons_follow_the_same_rule(app):
    """`docs/02` §2 平板列的操作按钮：高 68 / 宽 ≥104。"""
    _pin(app, 1363, 909)
    _show(app, "home")
    box = app.bounding_box("train.start")
    assert box["height"] >= 68 - 0.6, box
    assert box["width"] >= 104 - 0.6, box
    got = app.eval_js("""(function(){
      var ids = ["settle.replay", "settle.again", "settle.csv"];
      return ids.map(function(id){
        var el = document.querySelector('[data-id="' + id + '"]');
        if (!el) return null;
        var cs = getComputedStyle(el);
        return [id, cs.minHeight, cs.minWidth];
      });})()""")
    assert all(row for row in got), got
    for _id, min_h, min_w in got:
        assert min_h == "68px" and min_w == "104px", (_id, min_h, min_w)

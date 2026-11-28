# -*- coding: utf-8 -*-
"""平板契约的判据本身能不能红（**不需要浏览器**，快车道）。

为什么要这一份：`analysis/tablet_contract.py` 是「平板 OK 不 OK」的唯一判据。判据自己若不红，
两个环再准时也只是盖章 —— 评审清单第 1 条「判据必须能红」的机械版就在这里。

做法：拿一份**合规的探针返回**当基线，逐项破坏一处，断言破坏点被点名。
不碰内核、不碰浏览器，毫秒级。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis import tablet_contract as contract

#: 层声明（`docs/05` §4）：不碰内核、不碰浏览器，属「门自己的轻用例」= `gate` 层，
#: 因此跟着 `--lane fast` 一起跑 —— 判据本身能不能红，不能等到跑 ui 才验。
pytestmark = pytest.mark.gate

ALLOWLIST = Path(__file__).resolve().parents[1] / "tablet_allowlist.json"
PROBE_JS = Path(__file__).resolve().parents[1] / "tablet_probe.js"


def _probe(**over) -> dict:
    """一份**恰好合规**的探针返回（1363×909 平板全屏，训练屏）。"""
    base = {
        "vp": {"w": 1363, "h": 909, "dpr": 2.5, "vvw": 1363, "vvh": 909},
        "doc": {"sw": 1363, "cw": 1363, "sh": 909, "ch": 909},
        "screen": {"name": "LIVE", "scrollH": 909, "clientH": 909, "scrollTop": 0,
                   "bottom": 909},
        "panes": {"main": 400.0, "vol": 80.0, "sub": 160.0},
        "axis": {"top": 880.0, "bottom": 900.0},
        "chart": {"top": 100, "bottom": 900, "left": 0, "right": 1363,
                  "width": 1363, "height": 800},
        "chartRegion": {"top": 100, "bottom": 830, "left": 0, "right": 1363,
                        "width": 1363, "height": 730},
        "chartMinH": 486.0,
        "css": {"mainMin": 280.0, "subMin": 96.0, "volMin": 44.0, "minH": 486.0,
                "btnMinW": 86.0, "btnH": 56.0},
        "topbar": {"top": 0, "bottom": 56, "left": 0, "right": 1363,
                   "width": 1363, "height": 56},
        "actionBar": {"top": 825, "bottom": 909, "left": 0, "right": 1363,
                      "width": 1363, "height": 84},
        "touch": "true",
        "renderScale": "2",
        "bars": "313",
        "fonts": {"body": 15.0, "act": 16.0, "start": 16.0},
        "targets": [
            {"id": "replay.next", "w": 118, "h": 68, "inView": True, "hit": "ok",
             "inBar": True, "small": False, "tag": "button"},
            {"id": "session.finish", "w": 148, "h": 68, "inView": True, "hit": "ok",
             "inBar": True, "small": False, "tag": "button"},
            {"id": "chart.zoom.in", "w": 24, "h": 20, "inView": True, "hit": "ok",
             "inBar": False, "small": True, "tag": "button"},
        ],
        "hitMin": 48,
    }
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = {**base[key], **value}
        else:
            base[key] = value
    return base


def test_baseline_is_green():
    """基线必须零红：不然下面所有「破坏后变红」都不成立。"""
    assert contract.failures(_probe(), allow_small={"chart.zoom.in"}) == []


@pytest.mark.parametrize("pane,value,expect", [
    ("main", 200.0, "主图"),
    ("vol", 20.0, "量窗"),
    ("sub", 60.0, "副图"),
])
def test_floor_breaks_are_named(pane, value, expect):
    bad = contract.failures(_probe(panes={pane: value}), allow_small={"chart.zoom.in"})
    assert bad and expect in bad[0], "破坏了 %s 却没有点名：%s" % (pane, bad)


def test_floor_from_css_not_hardcoded():
    """下限从 CSS 读：把 `--chart-main-min` 调到 500，400 的主图必须当场不合格。"""
    probe = _probe(css={"mainMin": 500.0})
    bad = contract.failures(probe, allow_small={"chart.zoom.in"})
    assert any("主图" in line for line in bad), bad


def test_missing_css_floor_is_a_failure_not_a_pass():
    bad = contract.failures(_probe(css={"subMin": None}), allow_small={"chart.zoom.in"})
    assert any("读不到" in line for line in bad), bad


def test_axis_outside_viewport():
    bad = contract.failures(_probe(axis={"top": 900.0, "bottom": 960.0}),
                            allow_small={"chart.zoom.in"})
    assert any("日期轴" in line for line in bad), bad


def test_page_overflow_when_fit_required():
    probe = _probe(doc={"sh": 1000, "ch": 909})
    assert any("溢出" in line for line in
               contract.failures(probe, allow_small={"chart.zoom.in"}))


def test_overflow_is_allowed_when_fit_not_required():
    """放不下三级下限的层允许滚动（`docs/02` §2.1 最后一行）：这时整页溢出不算红。"""
    probe = _probe(doc={"sh": 1000, "ch": 909})
    assert contract.failures(probe, allow_small={"chart.zoom.in"},
                             require_fit=False) == []


def test_sideways_overflow_always_red():
    probe = _probe(doc={"sw": 1400, "cw": 1363})
    assert any("横向溢出" in line for line in
               contract.failures(probe, allow_small={"chart.zoom.in"}))


def test_action_button_below_68_is_red():
    probe = _probe()
    probe["targets"][0].update({"w": 88, "h": 56, "small": True})
    bad = contract.failures(probe, allow_small={"chart.zoom.in"})
    assert any("replay.next" in line and "68" in line for line in bad), bad


def test_action_button_covered_is_red():
    probe = _probe()
    probe["targets"][1].update({"hit": "covered:app.toast"})
    bad = contract.failures(probe, allow_small={"chart.zoom.in"})
    assert any("session.finish" in line and "点不准" in line for line in bad), bad


def test_action_button_offview_is_red():
    probe = _probe()
    probe["targets"][1].update({"inView": False, "hit": "offview"})
    bad = contract.failures(probe, allow_small={"chart.zoom.in"})
    assert any("不在视口" in line for line in bad), bad


def test_unregistered_small_target_is_red_and_registered_is_not():
    """棘轮：登记过的小控件只报告，新冒出来的直接红。"""
    unregistered = contract.failures(_probe(), allow_small=())
    assert any("chart.zoom.in" in line and "未登记" in line for line in unregistered)
    registered = contract.failures(_probe(), allow_small={"chart.zoom.in"})
    assert registered == []


def test_dpr_cap_is_enforced():
    bad = contract.failures(_probe(renderScale="1"), allow_small={"chart.zoom.in"})
    assert any("光栅比例" in line for line in bad), bad
    ok = contract.failures(_probe(vp={"dpr": 2.0}, renderScale="2"),
                           allow_small={"chart.zoom.in"})
    assert ok == []


def test_missing_render_scale_is_red():
    bad = contract.failures(_probe(renderScale=None), allow_small={"chart.zoom.in"})
    assert any("data-render-scale" in line for line in bad), bad


def test_notes_flag_allowlist_entries_that_disappeared():
    note = contract.notes(_probe(), allow_small={"chart.zoom.in", "train.start"})
    assert any("train.start" in line for line in note), note


def test_allowlist_file_is_wellformed():
    """欠账表的**结构**要对：每条有理由与归属；P2 之后允许（并且期望）是空的。

    空表不是「被误删」，是完工判据（`docs/05` §12.5）：清空那天 `entries` 与 `deferred`
    只剩 `_doc`。所以这里只验形状与口径，空不空交给 `test_tablet_hit_targets.py` 与
    真机/模拟两环去判 —— 把「必须非空」写成硬断言，就成了「不许还清」。
    """
    data = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    entries = data["entries"]
    assert isinstance(entries, dict), entries
    for name, item in entries.items():
        assert item.get("why"), "%s 没写理由" % name
        assert item.get("size"), "%s 没记录实测尺寸" % name
    deferred = data.get("deferred") or {}
    assert isinstance(deferred, dict), deferred
    for name, item in deferred.items():
        assert item.get("why"), "%s 没写理由" % name
        assert item.get("ticket"), "%s 没写票号" % name
    assert int(data["_hit_min"]) == int(contract.HIT_MIN)


def test_probe_js_is_a_single_measurement_source():
    """两个环读的是同一个文件：它得存在、得定义 `__jjsProbe`、阈值从参数来。"""
    text = PROBE_JS.read_text(encoding="utf-8")
    assert "window.__jjsProbe" in text
    assert "opts.hitMin" in text, "命中阈值必须由调用方传，别在 JS 里写死"
    for var in ("--chart-main-min", "--chart-sub-min", "--chart-vol-min"):
        assert var in text, "CSS 下限 %s 要从页面读回来" % var

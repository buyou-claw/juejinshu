# -*- coding: utf-8 -*-
"""体验基线棘轮（`analysis/ux/baseline.py`）与探针工具函数的纯逻辑单测（ADR-0032）。"""
from __future__ import annotations

import pytest

from analysis.ux import baseline, probe

pytestmark = pytest.mark.domain


def test_fingerprint_strips_numbers_and_quotes_for_cross_run_stability():
    a = {"probe": "color.contrast", "scene": "desktop_live_day", "where": "status.progress",
         "detail": "对比度不足 4.37:1 < 4.5:1（'第 4 / 313 个交易日'，rgb(105,116,127)）"}
    b = {"probe": "color.contrast", "scene": "desktop_live_day", "where": "status.progress",
         "detail": "对比度不足 4.35:1 < 4.5:1（'第 99 / 313 个交易日'，rgb(105,116,127)）"}
    assert baseline.fingerprint(a) == baseline.fingerprint(b)


def test_ratchet_separates_new_still_fixed_and_advisory(tmp_path):
    f_known = {"probe": "hit.small", "scene": "desktop_live_day", "where": "chart.zoom.in",
               "severity": "medium", "detail": "可点面积 26x22，最小边 22px < 24px"}
    f_fixed = {"probe": "text.clip", "scene": "desktop_settle_day", "where": "settle.csv_path",
               "severity": "medium", "detail": "文字被裁：'abc'"}
    f_new = {"probe": "ui.occluded", "scene": "desktop_live_day", "where": "order.buy",
             "severity": "high", "detail": "可点按钮中心被 toast 遮挡"}
    f_adv = {"probe": "expect.slow", "scene": "desktop_live_day", "where": "status.price",
             "severity": "medium", "detail": "expect_text 等了 520 ms"}

    saved = baseline.save([f_known, f_fixed, f_adv], profile="sample", base_dir=tmp_path)
    assert len(saved["findings"]) == 2, "建议类 expect.slow 不得写入基线"

    loaded = baseline.load(profile="sample", base_dir=tmp_path)
    res = baseline.diff([f_known, f_new, f_adv], loaded)
    assert len(res["still"]) == 1 and res["still"][0]["where"] == "chart.zoom.in"
    assert len(res["new"]) == 1 and res["new"][0]["where"] == "order.buy"
    assert len(res["fixed"]) == 1 and "settle.csv_path" in res["fixed"][0]
    assert len(res["advisory"]) == 1 and res["advisory"][0]["probe"] == "expect.slow"


def test_load_missing_baseline_returns_empty_shape(tmp_path):
    loaded = baseline.load(profile="missing_profile", base_dir=tmp_path)
    assert loaded["findings"] == []
    assert loaded["profile"] == "missing_profile"


def test_probe_exports_all_twelve_plus_dimensions():
    required = {
        "js.error", "layout.overflow", "hit.small", "hit.overlap", "ui.occluded",
        "text.clip", "text.overlap", "font.too_small", "color.contrast",
        "color.semantic", "ui.unlabeled_control", "svg.text", "dead.control",
        "motion.reduced",
    }
    assert required <= set(probe.ALL_PROBE_IDS)

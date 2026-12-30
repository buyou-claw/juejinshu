# -*- coding: utf-8 -*-
"""15 维定量与语义体验探针的 16 条实时 DOM 变异金丝雀与端到端审计回归（ADR-0032）。

遵循 `docs/agents/review-checklist.md` §1「判据必须能红」：
在真实 headless Edge + 真实内核上，对 16 类体验与防假绿缺陷逐一注入坏 DOM 并验证对应探针必抓红。
"""
from __future__ import annotations

import time

import pytest

from analysis import uiapp
from analysis.accept_v0 import DEFAULT_SEED, resolve_resource_lib
from analysis.ux import audit

pytestmark = pytest.mark.ui


def test_all_thirteen_ux_probe_canaries_catch_injected_defects():
    try:
        lib = resolve_resource_lib(None)
    except SystemExit:
        pytest.skip("本机缺少行情资源库")

    with uiapp.App(resource_lib=lib, seed=DEFAULT_SEED, window_size=(1440, 900),
                   timeout=60.0, headless=True) as app:
        app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=15.0)
        app.wait_until(lambda: not app.eval_js("document.querySelector('[data-id=\"train.start\"]').disabled"),
                       timeout=15.0)
        app.click("train.start")
        app.wait_ui_phase("training", screen="live", timeout=15.0)
        app.click("replay.next")
        time.sleep(0.3)

        results = audit.run_canaries(app)
        assert len(results) == 16
        missed = [c for c in results if not c["caught"]]
        assert not missed, f"以下金丝雀探针失明未抓红：{missed}"

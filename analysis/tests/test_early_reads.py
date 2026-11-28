# -*- coding: utf-8 -*-
"""读早了要判红（`docs/05` §6）。

这半年三条 flake 的共同形状是「发完动作不到 50 ms 就读 DOM」，2026-11-28 收口阶段六处红
全是它。守卫早就在（`uiapp._guard_dom_read` 记账 + 告警），缺的是判决：这里给两处判决
各上一条牙齿。

* 门那一侧：`accept_v0.decide()` 是纯函数，直接测四态；
* 用例那一侧：`uiapp._guard_dom_read` 既记账到实例、也记账到进程级 `EARLY_READS`，
  `conftest` 的收尾钩子读后者。
"""
from __future__ import annotations

import time

import pytest

from analysis import accept_v0, uiapp

# 这一层测的是「门自己判得对不对」（判决函数 + 守卫记账），不是产品行为。
pytestmark = pytest.mark.gate


# ---------------------------------------------------------------- 门的三态判决

def test_clean_run_is_green():
    assert accept_v0.decide(product_missing=[], env_keys=set(), fatal=None,
                            early_reads=[]) == (True, "green")


def test_a_missing_product_key_is_red():
    assert accept_v0.decide(product_missing=["order.buy"], env_keys=set(), fatal=None,
                            early_reads=[]) == (False, "red")


def test_read_too_early_is_red_even_when_nothing_else_failed():
    early = [{"read": "text", "id": "status.progress", "gap_ms": 18.9}]
    assert accept_v0.decide(product_missing=[], env_keys=set(), fatal=None,
                            early_reads=early) == (False, "red")


def test_read_too_early_outranks_an_env_failure():
    """环境缺东西还能说「下次再跑」，读早了说明断言本身不可信，所以判红不判 env。"""
    early = [{"read": "value", "id": "theme.color.accent", "gap_ms": 5.0}]
    assert accept_v0.decide(product_missing=[], env_keys={"x"}, fatal=None,
                            early_reads=early) == (False, "red")


def test_a_pure_env_failure_stays_env():
    assert accept_v0.decide(product_missing=[], env_keys={"x"}, fatal=None,
                            early_reads=[]) == (False, "env")


def test_a_fatal_error_is_red():
    assert accept_v0.decide(product_missing=[], env_keys=set(), fatal="AppError: 内核没起来",
                            early_reads=[]) == (False, "red")


# ---------------------------------------------------------------- 守卫记账

class _FakeApp:
    """只借 `_guard_dom_read` 与它读的两个字段，不真起浏览器。"""

    page = None
    _in_wait = False
    READ_TOO_SOON = uiapp.App.READ_TOO_SOON

    def __init__(self, gap: float) -> None:
        self.dom_read_alerts = []
        self._last_action_at = time.monotonic() - gap


def test_a_read_inside_fifty_ms_is_recorded_and_warned(monkeypatch):
    # 这条用例故意制造一次读早了；换一份进程级账本，别让 conftest 的收尾钩子把
    # 这条用例自己判红（那说明钩子在工作，但也说明这里在污染账本）。
    monkeypatch.setattr(uiapp, "EARLY_READS", list(uiapp.EARLY_READS))
    start = len(uiapp.EARLY_READS)
    app = _FakeApp(gap=0.01)
    with pytest.warns(UserWarning, match="就读"):
        uiapp.App._guard_dom_read(app, "text", "status.progress")
    assert app.dom_read_alerts and app.dom_read_alerts[0]["id"] == "status.progress"
    assert len(uiapp.EARLY_READS) > start, "进程级账本没记到：conftest 的收尾钩子就读不到"


def test_a_read_after_a_frame_is_quiet():
    app = _FakeApp(gap=0.5)
    uiapp.App._guard_dom_read(app, "text", "status.progress")
    assert app.dom_read_alerts == []


def test_a_stubbed_page_is_never_flagged():
    app = _FakeApp(gap=0.01)
    app.page = "file:///tmp/x.html"
    uiapp.App._guard_dom_read(app, "text", "status.progress")
    assert app.dom_read_alerts == []


def test_reads_inside_a_wait_are_never_flagged():
    app = _FakeApp(gap=0.01)
    app._in_wait = True
    uiapp.App._guard_dom_read(app, "text", "status.progress")
    assert app.dom_read_alerts == []

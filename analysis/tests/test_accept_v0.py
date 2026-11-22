# -*- coding: utf-8 -*-
"""票 14 · `accept_v0` 的**形状**与**花名册**（不跑真项目的那一半）。

判据（票面 2、4）：
* 报告必须有 `ok/version/started_at/duration_ms/seed/resource_lib/git/steps/coverage/artifacts`；
* `coverage` 必须逐字列出 `docs/03` §14 的 31 个行键 + 8 个流程键，外加 `docs/01` §4
  的「画线工具不给入口」那一条（共 40）——**缺键即红**；
* 每一步都要有 `{key, status, detail, ms}`，`detail` 不许空（判据要能落到「控件编号 + 期望/实际」）；
* 步骤之间声明的依赖必须都是花名册里的键（写错键名 = 依赖悄悄失效）。

真跑一遍门的那条在 `test_accept_run.py`（慢层）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from analysis import accept_v0

ROOT = Path(__file__).resolve().parents[2]

#: `docs/03` §14 表里的 31 行（逐字，顺序同文档）
DOC_ROWS = (
    "start.entry", "start.params", "start.span", "start.blind",
    "chart.daily", "chart.periods", "chart.indicators",
    "trade.four_way", "live.position", "replay.play", "chart.zoom",
    "session.expiry", "session.finish", "nav.back", "note.reason",
    "menu.annotation", "menu.rulers", "menu.stop", "menu.indicator_params",
    "menu.overlay", "menu.chart_settings", "csv.export",
    "tools.trade_history", "settle.summary", "tools.journal", "archive.list",
    "tools.orig_detail", "review.open", "archive.delete", "settings.four",
    "shell.route",
)
#: `docs/00` §6 的流程键（§14 的下半张表）
DOC_FLOWS = (
    "flow.random_start", "settle.full_stats", "settle.jump",
    "archive.snapshot", "archive.pack", "theme.daynight", "theme.persist",
    "ui.tablet_buttons",
)


def test_roster_is_exactly_the_documented_31_rows_plus_flows():
    """31 行 + 8 流程 = 39；再加 `docs/01` §4 的「画线」判据 = 40。"""
    assert len(DOC_ROWS) == 31, "docs/01 §1/§2/§3 是 15+7+9=31 行"
    assert len(DOC_FLOWS) == 8, "§14 的下半张表有 8 个流程键"
    assert accept_v0.COVERAGE_KEYS == DOC_ROWS, "31 个行键必须与 docs/03 §14 逐字一致"
    assert accept_v0.FLOW_KEYS == DOC_FLOWS, "流程键必须与 docs/03 §14 逐字一致"
    assert accept_v0.ALL_KEYS == DOC_ROWS + DOC_FLOWS + ("menu.no_linetool",)
    assert len(accept_v0.ALL_KEYS) == 40
    assert len(set(accept_v0.ALL_KEYS)) == 40, "花名册里有重复键"


def test_the_fourth_flow_is_review_not_resume():
    """第 4 步验的是复盘（`review.open`），续训的键与步骤都不在门里（`adr/0010`）。"""
    keys = [key for key, _fn, _needs in accept_v0.SEQUENCE]
    assert "archive.resume" not in keys
    assert keys.index("archive.snapshot") < keys.index("review.open"), \
        "快照那一步要在复盘之前（先存快照，再去复盘）"
    assert keys.index("review.open") < keys.index("archive.pack")
    assert callable(accept_v0.step_archive_snapshot)
    assert callable(accept_v0.step_review_open)


def test_every_key_has_exactly_one_step_and_no_extra_steps():
    """一个键一个步骤；步骤列表里不许出现花名册外的键（防止改名后「缺键」被漏掉）。"""
    sequence_keys = [key for key, _fn, _needs in accept_v0.SEQUENCE]
    assert sorted(sequence_keys) == sorted(accept_v0.ALL_KEYS), (
        "步骤列表与花名册不匹配：少了 %r，多了 %r" % (
            sorted(set(accept_v0.ALL_KEYS) - set(sequence_keys)),
            sorted(set(sequence_keys) - set(accept_v0.ALL_KEYS))))
    assert len(sequence_keys) == len(set(sequence_keys)), "同一个键被跑了两次"


def test_step_dependencies_point_at_real_keys():
    """`needs` 里写错一个键名，依赖就悄悄失效（前置失败也会照跑）—— 这里挡住。"""
    known = set(accept_v0.ALL_KEYS)
    for key, _fn, needs in accept_v0.SEQUENCE:
        unknown = [dep for dep in needs if dep not in known]
        assert not unknown, "%s 声明了不存在的依赖：%r" % (key, unknown)
        assert key not in needs, "%s 依赖了自己" % key


def test_selfcheck_helper_is_wired_to_a_real_step():
    """`--selfcheck` 必须真的改坏一条**存在的**断言（不是空跑一遍）。"""
    source = (ROOT / "analysis" / "accept_v0.py").read_text(encoding="utf-8")
    assert "def selfcheck(" in source
    assert "only_until=\"chart.daily\"" in source, (
        "selfcheck 应该只跑到被判的那一步（否则要白等两分钟）")
    assert "status.price" in source and "close + 1.0" in source, (
        "selfcheck 改坏的断言应该还是 `status.price` 期望 +1")
    assert "step_chart_daily" in source


def test_report_shape_helper_fields_are_declared():
    """报告字段名是契约（判据 4）：这些键名不许改名。"""
    source = (ROOT / "analysis" / "accept_v0.py").read_text(encoding="utf-8")
    for field in ('"ok"', '"version"', '"started_at"', '"duration_ms"', '"seed"',
                  '"resource_lib"', '"git"', '"steps"', '"coverage"', '"artifacts"'):
        assert field in source, "报告缺字段 %s" % field
    for field in ('"key"', '"status"', '"detail"', '"ms"'):
        assert field in source, "步骤记录缺字段 %s" % field


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

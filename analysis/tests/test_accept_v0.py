# -*- coding: utf-8 -*-
"""票 14 · `accept_v0` 的**形状**与**花名册**（只真跑 6 步的那一半）。

判据（票面 2、4）：
* 报告必须有 `ok/version/started_at/duration_ms/seed/resource_lib/git/steps/coverage/artifacts`；
* `coverage` 必须逐字列出 `docs/03` §14 的 32 个行键 + 7 个流程键，外加 `docs/01` §4
  画线那条**正向**判据 `menu.draw`（票 11 换掉了 `menu.no_linetool`，共 40）——**缺键即红**；
* 每一步都要有 `{key, status, detail, ms}`，`detail` 不许空（判据要能落到「控件编号 + 期望/实际」）；
* 步骤之间声明的依赖必须都是花名册里的键（写错键名 = 依赖悄悄失效）。

报告形状那一条真的跑一遍门（`only_until="chart.daily"`，4–5 s，带 `slow` + `requires_lib`）：
判据必须与**当次改动**挂钩，而不是读一份入库的旧报告 —— 那是评审 R1 §6 的正题。
整局 40 步的那条在 `test_accept_run.py`（`slow` + `heavy` 层）。
"""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import pytest

import juejinshu
from analysis import accept_v0

from v1_golden import requires_lib

pytestmark = pytest.mark.gate

ROOT = Path(__file__).resolve().parents[2]

#: `docs/03` §14 表里的 32 行（逐字，顺序同文档）
DOC_ROWS = (
    "start.entry", "start.params", "start.span", "start.blind",
    "chart.daily", "chart.periods", "chart.indicators",
    "trade.four_way", "live.position", "replay.play", "chart.zoom",
    "session.expiry", "session.finish", "nav.back", "note.reason",
    "trade.exrights",
    "menu.annotation", "menu.rulers", "menu.stop", "menu.indicator_params",
    "menu.overlay", "menu.chart_settings", "csv.export",
    "tools.trade_history", "settle.summary", "tools.journal", "archive.list",
    "tools.orig_detail", "archive.resume", "archive.delete", "settings.four",
    "shell.route",
)
#: `docs/00` §6 的流程键（§14 的下半张表）
DOC_FLOWS = (
    "flow.random_start", "settle.full_stats", "settle.jump",
    "archive.pack", "theme.daynight", "theme.persist", "ui.tablet_buttons",
)


def test_roster_is_exactly_the_documented_32_rows_plus_flows():
    """32 行 + 7 流程 = 39；再加 `docs/01` §4 的画线判据 `menu.draw` = 40。"""
    assert len(DOC_ROWS) == 32, "docs/01 §1/§2/§3 是 16+7+9=32 行"
    assert len(DOC_FLOWS) == 7, "§14 的下半张表有 7 个流程键"
    assert accept_v0.COVERAGE_KEYS == DOC_ROWS, "32 个行键必须与 docs/03 §14 逐字一致"
    assert accept_v0.FLOW_KEYS == DOC_FLOWS, "流程键必须与 docs/03 §14 逐字一致"
    assert accept_v0.ALL_KEYS == DOC_ROWS + DOC_FLOWS + ("menu.draw",)
    assert len(accept_v0.ALL_KEYS) == 40
    assert len(set(accept_v0.ALL_KEYS)) == 40, "花名册里有重复键"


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
    """`--selfcheck` 必须真的改坏一条**存在的**断言（不是空跑一遍）。

    判据走**运行时对象**，不读源码文本（`docs/agents/review-checklist.md` §6）：`mutate=` 与
    `only_until=` 是 selfcheck 的两个接点，`chart.daily` 必须在花名册里、且挂着一个可调用的
    步骤函数 —— 改坏一条不存在的断言，门当然还是绿的。

    「改坏就真的红」那一半由 `--lane teeth`（`accept_v0 --selfcheck` 双向实测）与
    `test_accept_run.py` 的 slow 用例真跑一遍门来守，不在这里拿源码字面当替身。
    """
    params = inspect.signature(accept_v0.run_gate).parameters
    for name in ("mutate", "only_until"):
        assert name in params, (
            "selfcheck 的接点 `%s=` 没了：改坏一条断言之后就没法只跑那一步" % name)
    steps = {key: fn for key, fn, _needs in accept_v0.SEQUENCE}
    assert "chart.daily" in steps, "selfcheck 盯的那一步不在花名册里"
    assert callable(steps["chart.daily"]), "`chart.daily` 没挂步骤函数"


@pytest.mark.slow
@requires_lib
def test_report_shape_is_read_from_a_run_the_test_itself_made(tmp_path):
    """报告字段名是契约（判据 4）：这些键名不许改名。

    判据读的是**这一条用例刚刚真跑出来的那份报告**（`run_gate(only_until=…, json_path=…)`，
    跑到 `chart.daily` 就收工，4–5 s），不是 `accept_v0.py` 的源码文本，也不是入库的旧产物
    （`docs/agents/review-checklist.md` §6）：改一次字段名，这一跑当次就红 —— 而读
    `analysis/reports/accept_v0.json` 时，改代码不会红，要等下一次重跑 e2e 覆盖了那份报告才红，
    于是「判据」与「改动」之间隔了一次别人跑的 e2e。

    `only_until` 让报告小一号，但它与真门走的是同一条 `run_gate`、同一个 `report` 字典 ——
    字段集合就是那一份（`partial` / `only_until` 两个键正是「这一跑是分段跑」的标记，
    也在下面钉着：读到的必须是这一趟写的，不是上一趟留下的）。
    """
    target = tmp_path / "accept-shape.json"
    code, returned = accept_v0.run_gate(seed=20260101, keep=False, json_path=str(target),
                                        quiet=True, only_until="chart.daily")
    assert target.is_file(), "门没把报告写到 --json 指的落点"
    report = json.loads(target.read_text(encoding="utf-8"))

    for field in ("ok", "version", "started_at", "duration_ms", "seed",
                  "resource_lib", "git", "steps", "coverage", "artifacts"):
        assert field in report, "报告缺字段 %s" % field
    assert report["partial"] is True and report["only_until"] == "chart.daily", (
        "读到的不是这一趟（分段跑）写的报告：partial=%r only_until=%r"
        % (report.get("partial"), report.get("only_until")))
    assert report["seed"] == 20260101 and report["version"] == juejinshu.__version__

    steps = report["steps"]
    assert steps, "报告里一步都没有"
    for step in steps:
        missing = {"key", "status", "detail", "ms"} - set(step)
        assert not missing, "步骤记录 %r 缺字段 %r" % (step.get("key"), sorted(missing))
    assert code in (0, 1), "分段跑的退出码只该是「全绿」或「有红」：%r" % (code,)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

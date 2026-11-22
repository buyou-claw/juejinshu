# -*- coding: utf-8 -*-
"""`analysis/gate.py` 的选择器 / 判决 / 报告形状（设计 2a 的单测）。

这些用例**不起浏览器、不跑全量**：选择与判决都是纯函数，只有一条真跑 `--lane docs`
（0.7 s）用来证明入口真的通。慢层留给 `--lane e2e` / `--lane fast`。

口径见 `docs/05-测试框架.md`，设计与验收判据见 `.scratch/gate/design.md` §4 第 2 步。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from analysis import gate

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- 选：--lane

def test_default_lane_is_fast():
    assert gate.selection_of(None).lanes == frozenset({"fast"})


def test_lane_list_parses_and_trims():
    sel = gate.selection_of(" docs , fast ")
    assert sel.lanes == frozenset({"docs", "fast"})


def test_unknown_lane_is_a_usage_error():
    with pytest.raises(ValueError) as caught:
        gate.selection_of("fast,ui2")
    assert "未知车道" in str(caught.value)


def test_unknown_key_is_a_usage_error():
    with pytest.raises(ValueError) as caught:
        gate.selection_of("fast", keys=["start.nope"])
    assert "未知键" in str(caught.value)


def test_every_doc_key_is_accepted():
    """40 个键全部可解析（唯一来源 accept_v0.ALL_KEYS，不抄第二份）。"""
    sel = gate.selection_of("fast", keys=list(gate.ALL_KEYS))
    assert len(sel.keys) == 40 == len(set(gate.ALL_KEYS))


# --------------------------------------------------------------------------- 选：--changed（八条映射）

@pytest.mark.parametrize("path,lane,markers,files,forced", [
    ("docs/05-测试框架.md", {"docs"}, set(), (), None),                        # 1 文档
    ("juejinshu/domain/trading.py", {"docs", "fast"}, {"domain", "kernel"}, (), None),  # 2 口径
    ("juejinshu/kernel/providers/live.py", {"docs", "fast", "ui"}, {"kernel", "ui"}, (), None),  # 3 协议
    ("juejinshu/ui/screens.live.js", {"docs", "ui"}, set(), (), None),         # 4 界面
    ("analysis/tests/test_core_state.py", {"files"}, set(),
     ("analysis/tests/test_core_state.py",), None),                            # 5 测试本身
    ("analysis/gate.py", {"teeth", "e2e"}, set(), (), None),                   # 6 门自己
    ("docs/01-功能对照表.md", {"full"}, set(), (), "full"),                     # 7 功能表
    ("README.md", {"fast"}, set(), (), None),                                  # 8 其他
])
def test_changed_mapping(path, lane, markers, files, forced):
    sel = gate.selection_from_changed([path])
    assert lane == set(sel.lanes), (path, sel.lanes)
    assert markers <= set(sel.markers), (path, sel.markers)
    assert sel.files == files
    assert sel.forced == forced


def test_changed_docs01_forces_full_even_when_lane_narrows():
    sel = gate.selection_from_changed(["docs/01-功能对照表.md"], lane_spec="fast")
    assert sel.lanes == frozenset({"full"})
    assert any("强制 full" in note for note in gate.plan(sel).notes)


def test_changed_clean_tree_falls_back_to_fast_with_a_note():
    sel = gate.selection_from_changed([])
    assert sel.lanes == frozenset({"fast"})
    assert any("没有可归类" in note for note in gate.plan(sel).notes)


def test_changed_intersects_with_lane_and_can_be_empty():
    sel = gate.selection_from_changed(["juejinshu/ui/app.js"], lane_spec="fast")
    assert sel.lanes == frozenset()
    assert gate.plan(sel).steps == ()


def test_changed_reads_untracked_files(tmp_path):
    """`docs/05` 当初就是未跟踪的：只读 `git diff` 会漏掉它（单测用 tmp git 仓库）。"""
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t"] + list(args),
                       cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git("add", "a.txt")
    git("commit", "-qm", "init")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")        # 已跟踪、改过
    (repo / "b.txt").write_text("new\n", encoding="utf-8")        # 未跟踪

    paths = gate.changed_paths(repo)
    assert "a.txt" in paths and "b.txt" in paths, paths

    # 非 ASCII 名字必须原样出现：git 默认把中文路径写成 "\346\226\207..."（core.quotepath）
    (repo / "文档.md").write_text("x", encoding="utf-8")
    assert "文档.md" in gate.changed_paths(repo)


# --------------------------------------------------------------------------- plan

def test_plan_fast_is_one_pytest_step_with_the_lane_expression():
    steps = gate.plan(gate.selection_of("fast")).steps
    assert [step.kind for step in steps] == ["pytest"]
    assert steps[0].expr == gate.FAST_EXPR
    assert steps[0].fallback == "fast_ignores"


def test_plan_fast_narrows_by_markers_from_changed():
    sel = gate.selection_from_changed(["juejinshu/domain/trading.py"])
    step = gate.plan(sel).steps[-1]
    assert step.lane == "fast"
    assert "and (domain or kernel)" in step.expr


def test_plan_full_expands_to_docs_all_tests_and_gate():
    steps = gate.plan(gate.selection_of("full")).steps
    assert [step.kind for step in steps] == ["docs", "pytest", "accept"]
    assert steps[1].expr == "", "full 的 pytest 步不许带 -m（1000 条一条不少）"


def test_plan_soak_repeats_inner_lane():
    steps = gate.plan(gate.selection_of("soak", repeat=3)).steps
    assert [step.lane for step in steps] == ["soak[1]", "soak[2]", "soak[3]"]
    assert all(step.expr == "ui" for step in steps)


def test_plan_docs_only():
    steps = gate.plan(gate.selection_of("docs")).steps
    assert len(steps) == 1 and steps[0].kind == "docs"
    assert gate._step_argv(steps[0]) == (sys.executable, gate.CHECKS)


def test_plan_accept_and_teeth_argv():
    accept, teeth = gate.plan(gate.selection_of("e2e,teeth")).steps
    assert gate._step_argv(accept) == (sys.executable, gate.GATE)
    assert gate._step_argv(teeth) == (sys.executable, gate.GATE, "--selfcheck")


# --------------------------------------------------------------------------- 判

@pytest.mark.parametrize("lanes,stale,fatal,expect", [
    ([{"failed": 0, "errors": 0}], False, None, (True, 0, "green")),
    ([{"failed": 2, "errors": 0}], False, None, (False, 1, "red")),
    ([{"failed": 0, "errors": 1}], False, None, (False, 1, "red")),
    ([{"failed": 0, "env_reason": "CDP 掉线"}], False, None, (False, 2, "env")),
    ([{"failed": 0}], True, None, (False, 2, "stale")),
    ([{"failed": 1, "env_reason": "也掉线了"}], False, None, (False, 1, "red")),   # red 优先
    ([{"failed": 0}], True, None, (False, 2, "stale")),
    ([{"failed": 0}], False, "pytest 崩了", (False, 2, "crash")),
])
def test_verdict_table(lanes, stale, fatal, expect):
    assert gate.verdict(lanes, stale=stale, fatal=fatal) == expect


def test_parse_pytest_counts_and_failed_ids():
    text = (
        "analysis/tests/test_x.py::test_a PASSED\n"
        "analysis/tests/test_x.py::test_b FAILED\n"
        "FAILED analysis/tests/test_x.py::test_b - AssertionError: 期望 home，实际 live\n"
        "1 failed, 2 passed, 1 skipped in 69.41s\n"
    )
    counts = gate.parse_pytest(text)
    assert counts["passed"] == 2 and counts["failed"] == 1 and counts["skipped"] == 1
    assert counts["failed_ids"] == ["analysis/tests/test_x.py::test_b"]


def test_parse_pytest_takes_the_last_summary_line():
    text = "1 passed in 0.1s\n\n2 failed, 3 passed in 1.2s\n"
    counts = gate.parse_pytest(text)
    assert (counts["passed"], counts["failed"]) == (3, 2)


def test_tail_line_is_one_readable_row():
    report = {"lane": "fast", "verdict": "green", "ok": True, "exit": 0, "duration_ms": 69400,
              "lanes": [{"passed": 896, "failed": 0, "skipped": 0}],
              "git": {"head": "2a57f33", "dirty": "1"}, "stale": False}
    line = gate.tail_line(report)
    assert "lane=fast" in line and "verdict=green" in line and "896 passed" in line
    assert "HEAD=2a57f33" in line


# --------------------------------------------------------------------------- 入口（真跑，0.7 s）

def test_lane_docs_end_to_end_writes_a_report(tmp_path):
    target = tmp_path / "gate.json"
    report = gate.run(gate.plan(gate.selection_of("docs")), json_path=target, quiet=True)
    saved = json.loads(target.read_text(encoding="utf-8"))

    for field in ("version", "lane", "ok", "exit", "verdict", "started_at", "finished_at",
                  "duration_ms", "git", "stale", "seed", "repeat", "timeout_s", "filters",
                  "lanes", "failures", "artifacts_failed", "notes", "host"):
        assert field in saved, "gate.json 缺字段 %s" % field
    assert saved["version"] == "1.0"
    docs_lane = saved["lanes"][0]
    assert docs_lane["kind"] == "docs"
    assert docs_lane["retries"] is None, "docs 车道不产重试计数，必须是 null 不是 0"
    assert set(saved["git"]) >= {"branch", "head", "dirty", "head_after"}
    # 门只如实转述 check_docs：它绿则绿，它红则红（现在 docs 领先代码，红是正常的）
    assert saved["exit"] == (0 if docs_lane["exit"] == 0 else 1)
    assert saved["verdict"] == ("green" if docs_lane["exit"] == 0 else "red")
    assert report["exit"] == saved["exit"]


def test_nonzero_docs_step_counts_as_product_red(monkeypatch):
    """回归：`check_docs` 退出 1 时曾被算成绿（`failed` 没记账）。"""
    step = gate.PlannedStep("docs", "docs", 30)
    monkeypatch.setattr(gate, "_step_argv",
                        lambda _step: (sys.executable, "-c", "raise SystemExit(1)"))
    result = gate._run_step(step, dict(os.environ), markers_ready=True)
    assert result["exit"] == 1
    assert result["failed"] == 1, "docs 红必须记成产品红"
    assert gate.verdict([result])[:2] == (False, 1)


def test_main_rejects_key_until_it_lands(capsys):
    """2c 没落地：`--key` 必须拒绝，不静默跑全量。"""
    assert gate.main(["--key", "start.span"]) == 2
    assert "--key 还没落地" in capsys.readouterr().out


def test_main_rejects_unknown_lane(capsys):
    assert gate.main(["--lane", "nope"]) == 2
    assert "用法错误" in capsys.readouterr().out


def test_marker_lane_is_not_landed_yet():
    """守卫生效的前提：第 1 步 marker 化之前 `-m ui` 必须命中 0 条。"""
    assert gate.marker_count("ui") == 0


def test_fallback_ignores_are_expanded_to_real_paths():
    """回归：`--ignore` 不吃通配符。直接传 `test_*_ui.py` 会静默不忽略，
    `--lane fast` 就变成 1031 条 / 258 s（实测过一次）。"""
    expanded = gate._expand(gate.FAST_FALLBACK)
    assert "analysis/tests/test_live_ui.py" in expanded
    assert "analysis/tests/test_accept_v0.py" in expanded
    # 数字不写死：`*_ui.py` 的真实个数 + 门本体两个文件（每次加 ui 用例都得改数字，
    # 那种断言只会教人把它改成当前的数 —— 评审点名过这个「14/15/16 各说一套」）
    ui_files = gate._expand(["analysis/tests/test_*_ui.py"])
    assert len(expanded) == len(ui_files) + 2, (
        "FAST_FALLBACK 展开成 %d 个，期望 %d 个 `*_ui.py` + 门本体 2 个"
        % (len(expanded), len(ui_files)))
    assert all("*" not in path for path in expanded)

    assert "analysis/tests/test_menu_ui.py" in ui_files
    assert "analysis/tests/test_core_state.py" not in ui_files

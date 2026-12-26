# -*- coding: utf-8 -*-
"""接线（票 04）：两条**已建好但没人强制跑**的高速检查进车道。

* 体验冒烟 `tools/exp.py --check --all`（7 个场景各起一次内核 → 快照 → 需要的再开局，约 4 s）
  → **快速车道**（`--lane fast` 的第一步）与 `full`；
* 公开面扫描 `analysis/tools_scan_public.py`（行情数据 / 凭据 / 私人绝对路径，约 2 s）
  → **文档车道**（`--lane docs` 的第二步）与 `full`。

这个文件钉的是**接线契约**，不是那两个工具本身（它们各自的判据在自己那儿）：

1. `plan()` 选了哪两步、排在哪（冒烟在 pytest 前面：内核起不来时 4 s 就知道，
   不必等一千六百条用例一条条红）；
2. `_step_argv()` 起的是什么（冒烟要带「缺库就跳过」的开关 + 一份报告落点）；
3. `_run_step()` 把这两种「不是 pytest」的退出码翻译成**可读读数**：
   冒烟是「7/7 场景」，扫描是「哪个文件哪一行、什么类别、怎么处理」——
   都不许落进 pytest 的 `parse_pytest` 分支（那里会把一句人话读成 0 条用例）；
4. **缺资源库 → 跳过 + 说明，退出 0**：跳过不是绿也不是红（与票 01 的施工标记相容：
   施工期门在入口就退 2，走不到这里；缺库是另一码事）。

真跑那两个工具的用例不在这里：`--lane docs` / `--lane fast` 每次提交都跑它们。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from analysis import gate
from tools import exp

pytestmark = pytest.mark.gate


# --------------------------------------------------------------------------- plan：哪两步进哪条车道

def test_docs_lane_runs_the_public_scan_after_the_docs_check():
    """扫描进文档车道：它查的是「会进仓库的文件」，与 `check_docs` 同一批读者（提交前）。"""
    steps = gate.plan(gate.selection_of("docs")).steps
    assert [step.kind for step in steps] == ["docs", "scan"]


def test_fast_lane_runs_the_smoke_before_the_suite():
    """冒烟进快速车道，且排在 pytest **前面**：它是最便宜的一条判据（4 s、7 次内核启动）。

    内核起不来时，先红的应该是它，不是一千六百条用例各自失败一次 ——
    那种红要读十分钟才知道「全是同一个原因」。
    """
    steps = gate.plan(gate.selection_of("fast")).steps
    assert [step.kind for step in steps] == ["smoke", "pytest"], (
        "冒烟必须与 pytest 分开成一步：混进去就没有自己的读数，也点不出「内核起不来」")
    assert steps[0].timeout_s <= 300, "冒烟要有自己的卡死兜底（7 个场景 × 25 s 起内核的上限）"


def test_full_carries_both_cheap_checks():
    """`full` 是收口那一趟：hook 跑的两条检查它也得跑，否则「收口比提交验得少」。"""
    kinds = [step.kind for step in gate.plan(gate.selection_of("full")).steps]
    assert kinds == ["docs", "scan", "smoke", "seeds", "pytest", "pytest", "accept",
                     "journey", "tablet_journey"]


def test_pytest_lane_stays_the_suite_only():
    """`--lane pytest` 只问「全量用例绿不绿」：两条高速检查不跟车（票 05 的口径不变）。"""
    kinds = [step.kind for step in gate.plan(gate.selection_of("pytest")).steps]
    assert kinds == ["pytest", "pytest"]


# --------------------------------------------------------------------------- argv：起的是什么

def test_smoke_argv_asks_for_the_skip_switch_and_a_runtime_report():
    step = gate.plan(gate.selection_of("fast")).steps[0]
    argv = gate._step_argv(step)
    assert argv[:2] == (sys.executable, gate.EXP)
    assert "--check" in argv and "--all" in argv, "7 个场景一个都不许漏"
    assert "--skip-missing-lib" in argv, (
        "缺资源库时不许把冒烟打成假红：这条开关让它跳过并说明（缺库不是产品缺陷）")
    assert argv[argv.index("--report") + 1] == gate.SMOKE_REPORT
    assert gate.SMOKE_REPORT.startswith("cache/"), (
        "冒烟报告是运行期读数，不进库（AGENTS T4）：`cache/` 已忽略，工作树不许被写脏")


def test_scan_argv_is_the_public_scan():
    step = gate.plan(gate.selection_of("docs")).steps[1]
    assert gate._step_argv(step) == (sys.executable, gate.SCAN_PUBLIC)


# --------------------------------------------------------------------------- 读数：冒烟（7 个场景）

def _smoke_rows(red: tuple[str, ...] = (), *, detail: str = "开局失败：RESOURCE_MISSING"):
    names = ("onboard", "train", "night", "pro", "long", "quick", "empty")
    return [{"scenario": name, "ok": name not in red, "code": 0 if name not in red else 1,
             "skipped": False, "detail": "OK" if name not in red else detail,
             "seconds": 0.6} for name in names]


def test_smoke_readings_green_is_seven_of_seven():
    readings = gate.smoke_readings({"skipped": False, "planned": 7, "scenarios": 7,
                                    "passed": 7, "failed": 0, "rows": _smoke_rows()})
    assert (readings["passed"], readings["failed"], readings["skipped"]) == (7, 0, 0)
    assert readings["failed_ids"] == [] and readings["skipped_note"] is None


def test_smoke_readings_red_names_the_scenario_and_keeps_its_detail():
    readings = gate.smoke_readings({
        "skipped": False, "planned": 7, "scenarios": 7, "passed": 6, "failed": 1,
        "rows": _smoke_rows(("quick",), detail="开局失败：RESOURCE_MISSING")})
    assert (readings["passed"], readings["failed"]) == (6, 1)
    assert readings["failed_ids"] == ["exp:quick"], "红了要点名是哪个场景，不是只说「冒烟红」"
    assert "RESOURCE_MISSING" in readings["failure_details"]["exp:quick"]


def test_smoke_readings_skipped_says_why_and_counts_nothing():
    """缺库那一趟：不是绿（没验过），也不是红（不是产品缺陷）。"""
    readings = gate.smoke_readings({
        "skipped": True, "reason": "没有资源库（四跳都没有 coverage.db）：7 个场景都没跑",
        "planned": 7, "scenarios": 0, "passed": 0, "failed": 0, "rows": []})
    assert (readings["passed"], readings["failed"], readings["skipped"]) == (0, 0, 1)
    assert "没有资源库" in readings["skipped_note"]


# --------------------------------------------------------------------------- 读数：公开面扫描

_SCAN_RED = (
    "[scan] 仓库：X\n"
    "[scan] 扫描文件：464 个（已跟踪 + 未被忽略的新文件）\n"
    "[scan] 原始命中：绝对路径 3\n"
    "[scan] 未豁免命中：2 处\n"
    "  [绝对路径] docs/05-测试框架.md:12  E:\\ai_project  ← 改成相对路径 / 环境变量；"
    "改不动就进 POLICY 并写理由\n"
    "  [凭据文件] deploy/release.pem  deploy/release.pem  ← 立刻删掉它（凭据绝不入库）\n"
    "[scan] 结论：有未豁免命中（退出 1）\n"
)
_SCAN_GREEN = (
    "[scan] 仓库：X\n"
    "[scan] 扫描文件：464 个（已跟踪 + 未被忽略的新文件）\n"
    "[scan] 原始命中：绝对路径 129\n"
    "[scan] 已登记豁免：129 处（理由见 --list-policy）\n"
    "  - 绝对路径：129 处\n"
    "[scan] 未豁免命中：0 处\n"
    "[scan] 结论：0 处未豁免（退出 0）\n"
)


def test_parse_scan_findings_reads_only_the_unexempt_block():
    findings = gate.parse_scan_findings(_SCAN_RED)
    assert [item["id"] for item in findings] == ["docs/05-测试框架.md:12", "deploy/release.pem"]
    assert [item["kind"] for item in findings] == ["绝对路径", "凭据文件"]
    assert all(item["fix"] for item in findings), "每条命中都要带「怎么处理」"
    assert gate.parse_scan_findings(_SCAN_GREEN) == [], "豁免那段（`  - 绝对路径：129 处`）不是命中"


def _fake_step(monkeypatch, *, code: int, text: str, step: gate.PlannedStep | None = None):
    def fake_exec(argv, **_kwargs):
        return code, text

    monkeypatch.setattr(gate, "_exec_logged", fake_exec)
    return gate._run_step(step or gate.PlannedStep("scan", "scan", 120), dict(os.environ))


def test_scan_step_names_every_finding_and_carries_the_fix(monkeypatch):
    result = _fake_step(monkeypatch, code=1, text=_SCAN_RED)
    assert result["exit"] == 1
    assert result["failed"] == 2, "两处未豁免命中就是两处：不是笼统的「一红」"
    assert result["failed_ids"] == ["docs/05-测试框架.md:12", "deploy/release.pem"]
    assert "POLICY" in result["failure_details"]["docs/05-测试框架.md:12"], (
        "红了的文案要说清「怎么处理」：删掉，或进豁免表并写理由")
    assert gate.verdict([result])[:2] == (False, 1)


def test_scan_step_green_is_one_readable_reading(monkeypatch):
    result = _fake_step(monkeypatch, code=0, text=_SCAN_GREEN)
    assert (result["exit"], result["failed"], result["passed"]) == (0, 0, 1)
    assert "464" in result["selector"], "绿也要有读数：扫了多少个文件"
    assert gate.verdict([result])[:2] == (True, 0)


def test_scan_step_env_exit_is_not_a_product_red(monkeypatch):
    result = _fake_step(monkeypatch, code=2, text="[scan] 环境不合格：不是 git 仓库\n")
    assert result["failed"] == 0, "退 2 是环境，不是产品红（与门的三态同口径）"
    assert gate.verdict([result])[1] == 2


def test_smoke_step_never_takes_its_counts_from_pytest_output(monkeypatch):
    """冒烟的输出里就算出现 pytest 的汇总行，也不许被 `parse_pytest` 读走。"""
    result = _fake_step(monkeypatch, code=0, text="9 passed, 3 failed in 1.00s\n",
                        step=gate.PlannedStep("smoke", "smoke", 120))
    assert (result["passed"], result["failed"]) == (0, 0), (
        "冒烟的计数只从它自己的报告里来（`smoke_readings`），不从 stdout 猜")


# --------------------------------------------------------------------------- 缺库：跳过，不制造假红

def test_skipped_smoke_is_a_note_not_a_red(monkeypatch, tmp_path):
    """没有资源库 → 退 0 + 一句说明；不是假红，也不是绿（`skipped` 记 1）。"""
    probe = tmp_path / "smoke.json"
    monkeypatch.setattr(gate, "SMOKE_REPORT", str(probe))

    def fake_exec(argv, **_kwargs):
        probe.write_text(json.dumps({
            "version": "1.0", "ok": True, "skipped": True,
            "reason": "没有资源库（四跳都没有 coverage.db）：7 个场景都没跑",
            "planned": 7, "scenarios": 0, "passed": 0, "failed": 0, "rows": [],
            "elapsed": 0.01}, ensure_ascii=False), encoding="utf-8")
        return 0, "[exp] 跳过\n"

    monkeypatch.setattr(gate, "_exec_logged", fake_exec)
    plan_obj = gate.Plan(gate.selection_of("fast"),
                         (gate.PlannedStep("smoke", "smoke", 120),))
    report = gate.run(plan_obj, json_path=tmp_path / "gate.json", quiet=True)

    lane = report["lanes"][0]
    assert (report["exit"], report["ok"]) == (0, True), "缺库不是产品缺陷，不许退 1"
    assert (lane["passed"], lane["failed"], lane["skipped"]) == (0, 0, 1)
    assert any("冒烟跳过" in note and "没有资源库" in note for note in report["notes"]), (
        "跳过必须说明：读报告的人要能在 notes 里看到「这一趟没验过」")


def test_smoke_red_reaches_the_report_with_the_scenario_name(monkeypatch, tmp_path):
    probe = tmp_path / "smoke.json"
    monkeypatch.setattr(gate, "SMOKE_REPORT", str(probe))

    def fake_exec(argv, **_kwargs):
        probe.write_text(json.dumps({
            "version": "1.0", "ok": False, "skipped": False, "reason": None,
            "planned": 7, "scenarios": 7, "passed": 6, "failed": 1,
            "rows": _smoke_rows(("quick",)), "elapsed": 4.1}, ensure_ascii=False),
            encoding="utf-8")
        return 1, ""

    monkeypatch.setattr(gate, "_exec_logged", fake_exec)
    plan_obj = gate.Plan(gate.selection_of("fast"),
                         (gate.PlannedStep("smoke", "smoke", 120),))
    report = gate.run(plan_obj, json_path=tmp_path / "gate.json", quiet=True)

    assert report["exit"] == 1 and report["verdict"] == "red"
    assert [item["test"] for item in report["failures"]] == ["exp:quick"]


# --------------------------------------------------------------------------- exp.py：缺库开关与报告

def test_exp_summarize_green_and_red():
    green = exp.summarize(_smoke_rows(), 4.2)
    assert (green["ok"], green["passed"], green["failed"], green["skipped"]) == (True, 7, 0, False)

    red = exp.summarize(_smoke_rows(("empty",)), 4.0)
    assert (red["ok"], red["passed"], red["failed"]) == (False, 6, 1)


def test_exp_summarize_skipped_is_ok_and_says_why():
    skipped = exp.summarize([], 0.01, skipped_reason="没有资源库（四跳都没有 coverage.db）")
    assert skipped["skipped"] is True and skipped["ok"] is True
    assert (skipped["passed"], skipped["failed"]) == (0, 0)
    assert "没有资源库" in skipped["reason"]


def test_exp_check_without_a_library_skips_instead_of_failing(monkeypatch, tmp_path):
    """缺库那一趟：退 0、报告里 `skipped: true` + 原因，**一个内核都不起**。"""
    monkeypatch.setattr(exp, "find_lib", lambda root, explicit=None: (
        None, "四跳都没有 coverage.db（试过：YF_RESOURCE_LIB、数据根、仓库、v1 仓库）"))

    def boom(*_args, **_kwargs):
        raise AssertionError("缺库时不该起内核")

    monkeypatch.setattr(exp, "Kernel", boom)
    target = tmp_path / "smoke.json"
    code = exp.main(["--check", "--all", "--skip-missing-lib", "--report", str(target)])

    assert code == 0, "缺库不许退 1：那会把「这台机器没有资源库」读成产品缺陷"
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["skipped"] is True and payload["rows"] == []
    assert "没有资源库" in payload["reason"]


def test_exp_check_with_a_broken_explicit_lib_is_still_an_env_error(monkeypatch, tmp_path):
    """`--lib` 指错是**人打错了路径**：那是环境错（退 2），不许被缺库开关静默成跳过。"""
    monkeypatch.setattr(exp, "find_lib", lambda root, explicit=None: (
        None, "--lib 指到 nope，但那底下没有 coverage.db"))
    code = exp.main(["--check", "--all", "--skip-missing-lib", "--lib", "nope",
                     "--report", str(tmp_path / "smoke.json")])
    assert code == 2


def test_run_step_writes_live_log_file_under_cache_gate(tmp_path, monkeypatch):
    """长跑车道把输出实时 tee 到 `cache/.gate/<lane>-<kind>.log`，避免多步车道互覆。"""
    monkeypatch.setattr(gate, "LOG_DIR", tmp_path / "logs")
    step = gate.PlannedStep(lane="teeth", kind="selfcheck", timeout_s=30)
    step2 = gate.PlannedStep(lane="teeth", kind="pytest", timeout_s=30)
    monkeypatch.setattr(gate, "_step_argv",
                        lambda s: (sys.executable, "-c", f"print('line-{s.kind}')"))
    res1 = gate._run_step(step, dict(os.environ))
    res2 = gate._run_step(step2, dict(os.environ))
    assert res1["ok"] is True and res2["ok"] is True
    assert "line-selfcheck" in (tmp_path / "logs" / "teeth-selfcheck.log").read_text(encoding="utf-8")
    assert "line-pytest" in (tmp_path / "logs" / "teeth-pytest.log").read_text(encoding="utf-8")


def test_exec_logged_timeout_appends_notice_and_kills_tree(tmp_path, monkeypatch):
    """超时提示追加在尾部（防止被 `output_tail = text[-2000:]` 截掉），Windows 先收子树。"""
    log_path = tmp_path / "big.log"
    calls: list[list[str]] = []

    class _SlowProc:
        pid = 9876

        def wait(self, timeout=0.5):
            if timeout == 5:
                return -1
            raise subprocess.TimeoutExpired("slow", timeout)

        def kill(self):
            calls.append(["kill"])

    def fake_popen(argv, stdout=None, **_kwargs):
        stdout.write(b"x" * 3000)
        stdout.flush()
        return _SlowProc()

    def fake_run(argv, **_kwargs):
        calls.append(list(argv))

    monkeypatch.setattr(gate.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    monkeypatch.setattr(gate.os, "name", "nt")
    code, text = gate._exec_logged(["slow"], env={}, timeout_s=0.0,
                                   lane="ui", log_path=log_path, quiet=True)
    assert code == gate.EXIT_ENV
    assert "超时" in text[-2000:]
    assert calls[0] == ["taskkill", "/F", "/T", "/PID", "9876"]

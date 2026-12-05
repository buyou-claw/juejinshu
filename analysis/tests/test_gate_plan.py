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

pytestmark = pytest.mark.domain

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
    from analysis.accept_v0 import ALL_KEYS        # 唯一来源；gate 里是迟到导入（钩子不为它付 0.43 s）
    sel = gate.selection_of("fast", keys=list(ALL_KEYS))
    assert len(sel.keys) == 40 == len(set(ALL_KEYS))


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

    # 从钩子（pre-commit）里跑这条用例时，外层 `git commit` 会导出 `GIT_INDEX_FILE` /
    # `GIT_DIR` 之类的变量；不清掉它们，这里的 `git init` 会把**外层仓库**当成目标，
    # 结果把已经 staged 的改动卷进一个 `init` 提交里（2026-11-28 真踩过：
    # 钩子升级成 docs,fast 之后，第一次真提交变成了 `ca2e821 init`，还多出一个 a.txt）。
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t"] + list(args),
                       cwd=repo, check=True, capture_output=True, env=clean_env)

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

def test_plan_fast_is_the_smoke_then_one_pytest_step_with_the_lane_expression():
    """`fast` = 体验冒烟 + 一条 pytest（票 04 把 7 个场景的冒烟接进来了）。

    冒烟排在前：它是最便宜的一条判据（4–5 s），红的意思是「内核起不来」。
    """
    steps = gate.plan(gate.selection_of("fast")).steps
    assert [step.kind for step in steps] == ["smoke", "pytest"]
    assert steps[-1].expr == gate.FAST_EXPR


def test_plan_fast_narrows_by_markers_from_changed():
    sel = gate.selection_from_changed(["juejinshu/domain/trading.py"])
    step = gate.plan(sel).steps[-1]
    assert step.lane == "fast"
    assert "and (domain or kernel)" in step.expr


def test_plan_full_expands_to_docs_all_tests_and_gate():
    steps = gate.plan(gate.selection_of("full")).steps
    assert [step.kind for step in steps] == ["docs", "scan", "smoke", "seeds", "pytest",
                                             "pytest", "accept", "journey", "tablet_journey"], (
        "full 收工前还要过体验旅程（docs/07）：功能在不在问 accept，顺不顺手问 journey；"
        "平板 780 那一档的画线旅程也是 full 的一部分（909 的 sim 环会把它挡住）；"
        "两条 pytest 步是票 05 的拆分：全量减 heavy + heavy（合起来一条不少）；"
        "seeds 是票 03 的种子矩阵：排在 docs 后面，整条车道里最便宜的一条判据（7 s、只起内核）；"
        "scan / smoke 是票 04 接进来的两条高速检查 —— 钩子跑的两条车道它一条不许少")
    assert (steps[4].expr, steps[5].expr) == (gate.FULL_EXPR, gate.HEAVY_EXPR)
    assert (gate.FULL_EXPR, gate.HEAVY_EXPR) == ("not heavy", "heavy"), (
        "重的一条不许被拆丢：两个表达式必须是同一个 marker 的正反两面")
    assert steps[4].lane != steps[5].lane, "两步同名会把 gate.json 与诊断包目录混成一份"


def test_plan_pytest_lane_is_the_whole_suite_and_nothing_else():
    """`--lane pytest`：只跑全量 `analysis/tests` —— 一条不落，不跑别的步（票 05）。

    两步（`not heavy` + `heavy`）合起来就是全量：它拆的是**进程分组**，不是判据 ——
    满载敏感的那条在 1665 条的尾巴上会抖红（2026-11-30 实测，单跑 21.8 s 绿）。
    """
    steps = gate.plan(gate.selection_of("pytest")).steps
    assert [step.kind for step in steps] == ["pytest", "pytest"]
    assert [step.expr for step in steps] == [gate.FULL_EXPR, gate.HEAVY_EXPR]
    assert (gate.FULL_EXPR, gate.HEAVY_EXPR) == ("not heavy", "heavy"), (
        "两个表达式必须是同一个 marker 的正反两面：合起来才是全量")
    assert steps[0].lane != steps[1].lane, "两步同名会把 gate.json 与诊断包目录混成一份"
    for step in steps:
        assert step.files == (), "全量车道不许改成文件清单"
        assert gate._step_argv(step)[:3] == (sys.executable, "-m", "pytest")
        assert gate.TESTS in gate._step_argv(step)


def test_pytest_lane_gives_the_k_filter_to_the_light_step_only():
    """`--k` 只给 `not heavy` 一步（评审 R1 §9）：否则 `--lane pytest --k <普通用例>` 必假红。

    两步是「全量减 heavy」+「heavy」。`-k` 命中的用例几乎必然在第一千八百条那一步里，
    另一步于是 0 条 —— `_run_step` 把「no tests ran」判成环境红（exit=2），
    一条探针命令就变成一次假红。只给第一步之后：`heavy` 那一步照旧跑它的两条判据，
    探针也不会被自己的过滤条件顶红。
    """
    light, heavy = gate.plan(gate.selection_of("pytest", k="bundle")).steps
    assert light.k == "bundle", "`--k` 要落在 not heavy 那一步上"
    assert heavy.k == "", "heavy 那一步不许再带 -k（它只收两条，必然被过滤成 0 条）"
    assert heavy.expr == gate.HEAVY_EXPR and light.expr == gate.FULL_EXPR
    assert "-k" not in gate._step_argv(heavy), "argv 里也不许出现 -k：%r" % (
        gate._step_argv(heavy),)
    assert gate._step_argv(light)[-2:] == ("-k", "bundle")


def test_pytest_lane_deadlock_guard_is_looser_than_the_default():
    """全量车道的卡死兜底要放宽（票 05）：600 s 的默认值在满载时会把它掐死。

    2026-11-30 实测过一次：`--lane pytest` 第一步撞在 600.0 s 上，一条用例都没跑完 ——
    那不是「卡死」，是「长车道配了个短兜底」。兜底放大到 1800 s，仍然拦得住真卡死。
    """
    assert gate.PYTEST_LANE_TIMEOUT_S >= 1200
    steps = gate.plan(gate.selection_of("pytest")).steps
    assert all(step.timeout_s == gate.PYTEST_LANE_TIMEOUT_S for step in steps)
    louder = gate.plan(gate.selection_of("pytest"), timeout_s=3600).steps
    assert all(step.timeout_s == 3600 for step in louder), "显式 --timeout 更大时以它为准"


def test_plan_doctor_is_its_own_lane_and_never_rides_along():
    """doctor 只在 `--lane doctor` 里出现（票 02）：别的车道一条都不许带它。"""
    steps = gate.plan(gate.selection_of("doctor")).steps
    assert [step.kind for step in steps] == ["doctor"]
    assert gate._step_argv(steps[0]) == (), "体检在门自己的进程里查，不是子进程"

    for lane in gate.VALID_LANES:
        if lane == "doctor":
            continue
        kinds = [step.kind for step in gate.plan(gate.selection_of(lane, repeat=1)).steps]
        assert "doctor" not in kinds, "`--lane %s` 把体检带上了：每次迭代都白付一次" % lane

    combined = gate.plan(gate.selection_of("doctor,docs")).steps
    assert [step.kind for step in combined] == ["doctor", "docs", "scan"], (
        "体检排在最前（环境先看）；后面是文档车道的两步（`check_docs` + 公开面扫描）")


def test_plan_soak_repeats_inner_lane():
    steps = gate.plan(gate.selection_of("soak", repeat=3)).steps
    assert [step.lane for step in steps] == ["soak[1]", "soak[2]", "soak[3]"]
    assert all(step.expr == "ui" for step in steps)


def test_plan_docs_only():
    steps = gate.plan(gate.selection_of("docs")).steps
    assert [step.kind for step in steps] == ["docs", "scan"], (
        "文档车道两步：`check_docs`（文档↔代码）+ 公开面扫描（会进仓库的文件里有没有"
        "行情数据 / 凭据 / 私人绝对路径）")
    assert gate._step_argv(steps[0]) == (sys.executable, gate.CHECKS)
    assert gate._step_argv(steps[1]) == (sys.executable, gate.SCAN_PUBLIC)


def test_plan_accept_and_teeth_argv():
    accept, selfcheck, gate_layer = gate.plan(gate.selection_of("e2e,teeth")).steps
    assert gate._step_argv(accept) == (sys.executable, gate.GATE)
    assert gate._step_argv(selfcheck) == (sys.executable, gate.GATE, "--selfcheck")
    assert gate_layer.kind == "pytest" and gate_layer.expr == "gate and not slow", (
        "牙齿还跑门那一层的轻用例；真起窗口的那两条带 slow，不在这里陪跑")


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
    # 门只如实转述它自己的每一步：`docs` 之后还有公开面扫描（票 04），
    # 所以整趟的结论由**所有步**合起来判（`verdict` 是唯一口径），不是拿 docs 一步代表。
    assert [lane["kind"] for lane in saved["lanes"]] == ["docs", "scan"]
    assert (saved["ok"], saved["exit"], saved["verdict"]) == gate.verdict(saved["lanes"])
    assert report["exit"] == saved["exit"]


def test_nonzero_docs_step_counts_as_product_red(monkeypatch):
    """回归：`check_docs` 退出 1 时曾被算成绿（`failed` 没记账）。"""
    step = gate.PlannedStep("docs", "docs", 30)
    monkeypatch.setattr(gate, "_step_argv",
                        lambda _step: (sys.executable, "-c", "raise SystemExit(1)"))
    result = gate._run_step(step, dict(os.environ))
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


def _collected(*selectors: str) -> set[str]:
    """`pytest --collect-only -q <选择器…>` 收进来的文件名集合（运行时，不读源码文本）。"""
    done = subprocess.run([gate.PY, "-m", "pytest", gate.TESTS, "--collect-only", "-q",
                           *selectors],
                          cwd=str(gate.ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)
    return {line.split("::")[0].rsplit("/", 1)[-1]
            for line in done.stdout.splitlines() if "::" in line}


def test_the_documented_l3_files_are_on_the_ui_side_at_runtime():
    """`docs/05` §4 点名的那 5 个「名字里没有 `_ui` 但真起浏览器」的文件，运行时必须在 ui 一侧。

    判据两边都是 pytest **真收集**的结果（评审 R1 §6）：这些文件必须被 `-m ui` 收走，并且
    不被 `-m "not ui"` 收走 —— 掉到后者就是「快车道里真起浏览器」，也就是 §4 记录的原始事故
    （`test_uiapp_smoke` / `test_data_home_section` / `test_tools_window` / `test_accept_host` /
    `test_cdp_smoke` 五个文件合计 30 条用例、16 次浏览器启停 ≈ 26 s 曾经全在快车道里）。

    这条以前是拿源码文本判的（文件里出现构造 uiapp 宿主的那一句就算碰浏览器，再与 `-m ui`
    的集合比）。那种判据两边都能骗过：在注释里写一句「导入浏览器宿主」就红，
    把 `pytestmark` 换成别的写法却照样绿。
    「哪个文件算碰浏览器」的真源只有一处 —— `check_docs` 第 7 条（`docs` 车道，每次提交都跑），
    这里不抄第二份，只钉运行时收集的结果。
    """
    ui = _collected("-m", "ui")
    rest = _collected("-m", "not ui")
    documented = {"test_uiapp_smoke.py", "test_data_home_section.py", "test_tools_window.py",
                  "test_accept_host.py", "test_cdp_smoke.py"}

    assert ui, "`-m ui` 一条都没收到：marker 或 pytest.ini 出问题了"
    assert not (documented - ui), ("这些 L3 文件没进 ui 车道（快车道会真的起浏览器）：%r"
                                   % sorted(documented - ui))
    assert not (documented & rest), "这些文件同时被 `-m \"not ui\"` 收走：%r" % sorted(
        documented & rest)


def test_step_env_carries_the_lane_name(monkeypatch):
    """回归：`JJS_LANE` 曾被写成一句人话理由（`selection.reason`），conftest 的车道守卫
    认不出来，于是 `--lane fast` 照旧起浏览器。"""
    seen: dict[str, str] = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs["env"])
        return subprocess.CompletedProcess(argv, 0, "1 passed in 0.01s", "")

    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    gate._run_step(gate.PlannedStep("pytest", "fast", 30, expr="ui"),
                   {"JJS_LANE": "显式 --lane"})
    assert seen["JJS_LANE"] == "fast", "子进程拿到的车道名必须是 `fast`，不是一句理由"


def test_gate_selects_by_marker_only():
    """降级路径删掉之后（设计 3a-1），gate 只剩 `-m` 一套选择口径。

    钉三件事：`PlannedStep` 没有 `fallback`/`ignores` 字段；`_step_argv` 不产出 `--ignore`；
    `--lane fast` 的 **pytest 那一步**以 `-m <表达式>` 收尾（`-k` 只是在它后面追一条过滤）。
    冒烟是另一个步（票 04），它自己不带 marker —— 所以看的是最后一步。"""
    assert set(gate.PlannedStep.__dataclass_fields__) == {"kind", "lane", "timeout_s",
                                                          "expr", "files", "k"}
    argv = gate._step_argv(gate.plan(gate.selection_of("fast")).steps[-1])
    assert "--ignore" not in argv, "还有第二套选择口径：%r" % (argv,)
    assert argv[-2:] == ("-m", gate.FAST_EXPR), "fast 车道该以 `-m <表达式>` 收尾"

    narrowed = gate._step_argv(gate.plan(gate.selection_of("fast", k="bundle")).steps[-1])
    assert narrowed[-4:] == ("-m", gate.FAST_EXPR, "-k", "bundle"), "--k 只追一条 -k"

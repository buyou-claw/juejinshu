# -*- coding: utf-8 -*-
r"""`analysis/gate.py` —— 唯一入口：**选 → 跑 → 判 → 写报告**。

```powershell
python analysis\gate.py --lane docs          # 提交前（0.7 s）
python analysis\gate.py --lane fast          # 默认迭代门（今天 69 s）
python analysis\gate.py --lane ui            # 改了界面
python analysis\gate.py --lane e2e           # 只问 39 键（约 75 s）
python analysis\gate.py --lane teeth         # 证明门有牙齿
python analysis\gate.py --lane full          # 收工（约 6 min）
python analysis\gate.py --lane soak --repeat 3
python analysis\gate.py --changed            # 按 git diff 选车道
```

退出码只有三种：`0` 全绿 / `1` 产品红 / `2` 环境或用法错误（重跑 / 改命令）。
口径见 `docs/05-测试框架.md` §1，设计见 `.scratch/gate/design.md`。

这一版是**骨架**（设计第 2 步的 2a）：选车道、跑子进程、判退出码、写 `gate.json` 都已可用；
两件事按设计故意留到后面：

* `--key` 要 conftest 的 `--jjs-key` 与 39 键打标（2c），没落地前直接拒绝，不静默跑全量；
* 诊断包（`fail/<lane>-<stamp>/`）是第 3 步 3c，现在 `failures[].bundle` 一律 `null`。

**marker 降级**：`pytest.ini` 已注册五个层，但测试文件还没标（第 1 步没做）。此时 `-m ui`
命中 0 条 —— 直接跑会把 `fast` 静默跑成全量 1000 条。所以 `run()` 先数一遍 marker：
命中 0 就退回旧的文件 glob（与今天 `run_tests.py --fast` 等价），并在报告 `notes` 里写明。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8")          # AGENTS T1：控制台是 GBK

from analysis.accept_v0 import ALL_KEYS, git_info  # noqa: E402  唯一来源，不抄第二份
from juejinshu.core.store import write_json_atomic  # noqa: E402  T6：替换要重试

PY = sys.executable
TESTS = "analysis/tests"
CHECKS = "analysis/check_docs.py"
GATE = "analysis/accept_v0.py"
REPORT_DEFAULT = ROOT / "analysis" / "reports" / "gate.json"

EXIT_OK, EXIT_RED, EXIT_ENV = 0, 1, 2
VALID_LANES = ("docs", "fast", "ui", "e2e", "teeth", "full", "soak")
#: `fast` 车道排掉的三层；`gate` 只在 `teeth` / `full` 里跑（它们在验"门会不会红"）
FAST_EXPR = "not ui and not gate and not slow"
#: marker 还没落地时的等价物（就是今天 `run_tests.py --fast` 的 FAST_SKIP_GLOBS）
FAST_FALLBACK = (
    "analysis/tests/test_accept_run.py",
    "analysis/tests/test_accept_v0.py",
    "analysis/tests/test_*_ui.py",
)
#: 名字里没有 `_ui` 却真起 Edge 的文件（docs/05 §4）：marker 化之后它们归 `ui` 层
UI_LEAKS = (
    "analysis/tests/test_uiapp_smoke.py",
    "analysis/tests/test_data_home_section.py",
    "analysis/tests/test_tools_window.py",
    "analysis/tests/test_accept_host.py",
    "analysis/tests/test_cdp_smoke.py",
)


# --------------------------------------------------------------------------- 值对象

@dataclass(frozen=True)
class Selection:
    """「跑什么」的纯值。空 `lanes` 是合法的，`main` 会把它当用法错误（退出 2）。"""

    lanes: frozenset[str] = frozenset({"fast"})
    markers: frozenset[str] = frozenset()      # 只收窄 `fast` 车道
    files: tuple[str, ...] = ()                # 只给「改了 analysis/tests/**」
    keys: tuple[str, ...] = ()
    repeat: int = 1
    changed: tuple[str, ...] = ()
    forced: str | None = None
    reason: str = ""
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlannedStep:
    kind: str                                  # docs | pytest | accept | selfcheck
    lane: str
    timeout_s: int = 600
    expr: str = ""                             # pytest -m
    files: tuple[str, ...] = ()
    fallback: str = ""                         # "" | "fast_ignores" | "ui_files"
    ignores: tuple[str, ...] = ()


@dataclass(frozen=True)
class Plan:
    selection: Selection
    steps: tuple[PlannedStep, ...]
    notes: tuple[str, ...] = ()


# --------------------------------------------------------------------------- 选（纯函数）

def selection_of(lane_spec: str | None = None, *, keys: Sequence[str] = (),
                 repeat: int = 1, reason: str = "显式 --lane") -> Selection:
    """把 `--lane a,b` 解析成 `Selection`。未知车道 / 未知键一律抛 `ValueError`。"""
    if lane_spec is None or not lane_spec.strip():
        lanes = ("fast",)
    else:
        lanes = tuple(part.strip() for part in lane_spec.split(",") if part.strip())
    unknown = [lane for lane in lanes if lane not in VALID_LANES]
    if unknown:
        raise ValueError("未知车道 %s（可选：%s）" % (unknown, " / ".join(VALID_LANES)))
    picked = tuple(keys)
    bad = [key for key in picked if key not in ALL_KEYS]
    if bad:
        raise ValueError("未知键 %s（39 个键的唯一来源是 accept_v0.ALL_KEYS，见 docs/03 §14）" % bad)
    return Selection(lanes=frozenset(lanes), keys=picked, repeat=max(1, int(repeat)),
                     reason=reason)


def selection_from_changed(paths: Sequence[str], *, lane_spec: str | None = None,
                           keys: Sequence[str] = (), repeat: int = 3) -> Selection:
    """`docs/05` §7 的八条映射。纯函数：只吃路径，不碰磁盘。"""
    lanes: set[str] = set()
    markers: set[str] = set()
    files: list[str] = []
    forced: str | None = None
    notes: list[str] = []
    norm = [str(p).replace("\\", "/") for p in paths]

    for path in norm:
        if path.startswith("docs/01"):
            forced = "full"
            notes.append("docs/01 改过 → 强制 full（39 个键的清单可能对不上）")
        elif path.startswith("docs/"):
            lanes.add("docs")
        elif path.startswith(("juejinshu/core/", "juejinshu/domain/", "juejinshu/data/")):
            lanes |= {"docs", "fast"}
            markers |= {"domain", "kernel"}      # 口径变了两层都要看
        elif path.startswith("juejinshu/kernel/") or "/providers/" in path:
            lanes |= {"docs", "fast", "ui"}
            markers |= {"kernel", "ui"}          # 协议变了两边都要看
        elif path.startswith("juejinshu/ui/"):
            lanes |= {"docs", "ui"}
        elif path.startswith("analysis/tests/"):
            files.append(path)
        elif path in ("analysis/gate.py", "analysis/accept_v0.py",
                      "analysis/uiapp.py", "analysis/cdp.py"):
            lanes |= {"teeth", "e2e"}            # 门自己改过 → 必须证明还能变红
        else:
            lanes.add("fast")

    if not lanes and not files and forced is None:
        lanes.add("fast")
        notes.append("工作树没有可归类的改动 → 跑 fast（不是「没有东西要跑」）")
    if files:
        lanes.add("files")

    if forced is not None:
        lanes = {forced}
    elif lane_spec is not None and lane_spec.strip():
        requested = set(selection_of(lane_spec, keys=keys, repeat=repeat).lanes)
        kept = lanes & requested
        if files:
            kept |= {"files"}
        if not (kept - {"files"}):
            notes.append("--lane %s 与 --changed 的推导没有交集 → 选择为空" % lane_spec)
        lanes = kept

    return Selection(lanes=frozenset(lanes), markers=frozenset(markers),
                     files=tuple(files), keys=tuple(keys), repeat=max(1, int(repeat)),
                     changed=tuple(norm), forced=forced, notes=tuple(notes),
                     reason="changed:%s" % ("full" if forced == "full" else ",".join(sorted(lanes))))


def plan(sel: Selection, *, timeout_s: int = 600) -> Plan:
    """把 `Selection` 变成一串要跑的子进程。纯函数：不读 marker、不碰磁盘。"""
    notes = ([sel.reason] if sel.reason else []) + list(sel.notes)
    lanes = set(sel.lanes)

    if "full" in lanes or sel.forced == "full":
        return Plan(sel, (
            PlannedStep("docs", "docs", 120),
            PlannedStep("pytest", "full", timeout_s),             # 不过滤 = 1000 条
            PlannedStep("accept", "e2e", 300),
        ), tuple(notes))

    steps: list[PlannedStep] = []
    if "docs" in lanes:
        steps.append(PlannedStep("docs", "docs", 120))
    if "fast" in lanes:
        expr = FAST_EXPR
        if sel.markers:
            expr += " and (%s)" % " or ".join(sorted(sel.markers))
        steps.append(PlannedStep("pytest", "fast", timeout_s, expr=expr,
                                 fallback="fast_ignores", ignores=FAST_FALLBACK))
    if "files" in lanes and sel.files:
        steps.append(PlannedStep("pytest", "files", timeout_s, files=sel.files))
    if "ui" in lanes:
        steps.append(PlannedStep("pytest", "ui", timeout_s, expr="ui",
                                 fallback="ui_files", files=UI_LEAKS))
    if "e2e" in lanes:
        steps.append(PlannedStep("accept", "e2e", 300))
    if "teeth" in lanes:
        steps.append(PlannedStep("selfcheck", "teeth", 300))
    if "soak" in lanes:
        for index in range(max(1, sel.repeat)):
            steps.append(PlannedStep("pytest", "soak[%d]" % (index + 1), timeout_s,
                                     expr="ui", fallback="ui_files", files=UI_LEAKS))
    return Plan(sel, tuple(steps), tuple(notes))


# --------------------------------------------------------------------------- 跑

def changed_paths(cwd: Path | None = None) -> list[str]:
    """`git diff --name-only HEAD` + 未跟踪文件（今天 `docs/05` 就是未跟踪的）。

    `cwd` 只为单测服务：真跑时永远是仓库根。
    """
    where = str(cwd or ROOT)
    out: list[str] = []
    for argv in (["diff", "--name-only", "HEAD"], ["ls-files", "--others", "--exclude-standard"]):
        try:
            done = subprocess.run(["git", "-c", "core.quotepath=false"] + argv, cwd=where,
                                  capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=20)
        except Exception:                                        # noqa: BLE001
            continue
        out += [line.strip() for line in done.stdout.splitlines() if line.strip()]
    return sorted(set(out))


def marker_count(expr: str) -> int:
    """`-m <expr> --collect-only` 命中多少条。用来判断 marker 是否已经落地。"""
    try:
        done = subprocess.run(
            [PY, "-m", "pytest", TESTS, "--collect-only", "-q", "-m", expr],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180)
    except Exception:                                            # noqa: BLE001
        return 0
    return sum(1 for line in done.stdout.splitlines() if "::" in line)


def _step_argv(step: PlannedStep) -> tuple[str, ...]:
    if step.kind == "docs":
        return (PY, CHECKS)
    if step.kind == "accept":
        return (PY, GATE)
    if step.kind == "selfcheck":
        return (PY, GATE, "--selfcheck")
    argv: list[str] = [PY, "-m", "pytest"]
    argv += list(step.files) if step.files else [TESTS]
    argv += ["-q", "--tb=short"]
    if step.expr:
        argv += ["-m", step.expr]
    return tuple(argv)


def _expand(patterns: Sequence[str]) -> list[str]:
    """把 glob 展开成真路径。**`--ignore` 只吃路径、不吃通配符** ——
    直接传 `test_*_ui.py` 会被当成一个不存在的文件名，静默不忽略（实测：`--lane fast`
    因此跑了 1031 条 / 258 s，而不是 896 条 / 69 s）。"""
    found: list[str] = []
    for pattern in patterns:
        for path in sorted(ROOT.glob(pattern)):
            found.append(path.relative_to(ROOT).as_posix())
    return found


def _ui_files(extra: Sequence[str] = ()) -> list[str]:
    """界面层的文件清单（marker 没落地时的降级用）：`test_*_ui.py` + 漏网的那几个。"""
    found = [p.relative_to(ROOT).as_posix()
             for p in sorted((ROOT / TESTS).glob("test_*_ui.py"))]
    return found + [name for name in extra if name not in found]


def _run_step(step: PlannedStep, env: dict[str, str], *,
              markers_ready: bool = True) -> dict[str, Any]:
    argv = list(_step_argv(step))
    selector = step.kind if step.kind != "pytest" else " ".join(argv[3:])
    if step.kind == "pytest" and step.fallback and not markers_ready:
        # marker 没落地：退回文件层选择（与今天 `run_tests.py --fast` 等价），并记进 selector
        if step.fallback == "fast_ignores":
            argv = [PY, "-m", "pytest", TESTS, "-q", "--tb=short"]
            for path in _expand(step.ignores):
                argv += ["--ignore", path]
        else:
            argv = [PY, "-m", "pytest"] + _ui_files(step.files) + ["-q", "--tb=short"]
        selector = " ".join(argv[3:])

    started = time.perf_counter()
    try:
        done = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=step.timeout_s, env=env)
        code, text = int(done.returncode), (done.stdout or "") + (done.stderr or "")
    except subprocess.TimeoutExpired as exc:
        code = EXIT_ENV
        text = "超时 %d s（卡死兜底）：%s" % (step.timeout_s, exc)
    duration = int((time.perf_counter() - started) * 1000)

    result: dict[str, Any] = {
        "name": step.lane, "kind": step.kind, "ok": code == EXIT_OK, "exit": code,
        "duration_ms": duration, "passed": 0, "failed": 0, "skipped": 0, "errors": 0,
        "retries": None, "instances": None, "selector": selector, "report": None,
        "env_reason": None,
    }
    if step.kind == "pytest":
        counts = parse_pytest(text)
        result.update(passed=counts["passed"], failed=counts["failed"],
                      skipped=counts["skipped"], errors=counts["errors"])
        result["failed_ids"] = counts["failed_ids"]
        if "no tests ran" in text:
            result.update(ok=False, exit=EXIT_ENV,
                          env_reason="选择为空（0 条用例）：marker 或 --ignore 没生效")
    elif step.kind == "selfcheck":
        # `--selfcheck` 返回 0 = 门确实变红了（牙齿有效），返回非 0 才是假门
        if code == EXIT_OK:
            result["ok"] = True
        elif code == EXIT_ENV:
            result.update(env_reason="selfcheck 环境失败")
        result["failed"] = 0 if code == EXIT_OK else 1
    else:
        if code == EXIT_ENV:
            result.update(env_reason="check_docs / accept_v0 判为环境失败")
        elif code != EXIT_OK:
            # docs 红 = 文档与代码对不上；accept 红 = 39 键里有红的。都算产品红
            result["failed"] = 1
    result["output_tail"] = text[-2000:]
    return result


def _run_accept_report() -> dict[str, Any] | None:
    path = ROOT / "analysis" / "reports" / "accept_v0.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return None


def run(plan_obj: Plan, *, json_path: str | Path | None = None, keep: bool = False,
        quiet: bool = False, seed: int | None = None) -> dict[str, Any]:
    """按 plan 跑，写 `gate.json`，返回整份报告（`report["exit"]` 是结论）。"""
    started_at = datetime.now().astimezone()
    git = dict(git_info())
    env = dict(os.environ)
    env["JJS_LANE"] = plan_obj.selection.reason
    if seed is not None:
        env["JJS_SEED"] = str(seed)
    env.setdefault("PYTHONIOENCODING", "utf-8")

    notes = list(plan_obj.notes)
    markers_ready = True
    if any(step.kind == "pytest" and step.fallback for step in plan_obj.steps):
        markers_ready = marker_count("ui") > 0
        if not markers_ready:
            notes.append("marker 未落地（-m ui 命中 0 条）→ 快车道与界面层按文件 glob 跑；"
                         "第 1 步 marker 化之后自动切回 -m")

    lanes: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    clock = time.perf_counter()
    fatal: str | None = None
    for step in plan_obj.steps:
        result = _run_step(step, env, markers_ready=markers_ready)
        if step.kind == "accept":
            report = _run_accept_report()
            result["report"] = "analysis/reports/accept_v0.json"
            if report is not None:
                if not report.get("ok"):
                    result["failed"] = result["failed"] or 1
                if report.get("stale"):
                    result["env_reason"] = "accept_v0 报告 stale（跑的过程中工作树被改写）"
                result["passed"] = len((report.get("coverage") or {}).get("covered") or [])
                result["skipped"] = len((report.get("coverage") or {}).get("missing") or [])
        lanes.append(result)
        if result["exit"] > EXIT_RED and result["kind"] == "pytest":
            fatal = "pytest 无法完成（退出码 %d）：%s" % (result["exit"], result["selector"])
        for test_id in result.get("failed_ids") or []:
            lane_key = test_id.split("::")[0]
            failures.append({"lane": result["name"], "test": test_id, "key": None,
                             "status": "fail", "retries": 0, "bundle": None,
                             "detail": "见 %s 的输出尾 2000 字符" % lane_key})
        if not quiet:
            print("[gate] %-9s %-7s exit=%d %5.1fs  %s" % (
                result["name"], result["kind"], result["exit"],
                result["duration_ms"] / 1000.0, result["selector"][:90]), flush=True)

    head_after = git_info().get("head")
    stale = bool(git.get("head") and head_after and git["head"] != head_after)
    ok, code, label = verdict(lanes, stale=stale, fatal=fatal)
    finished_at = datetime.now().astimezone()

    report: dict[str, Any] = {
        "version": "1.0",
        "lane": plan_obj.selection.reason or "",
        "ok": ok,
        "exit": code,
        "verdict": label,
        "started_at": started_at.isoformat(timespec="seconds"),
        "finished_at": finished_at.isoformat(timespec="seconds"),
        "duration_ms": int((time.perf_counter() - clock) * 1000),
        "git": {**git, "head_after": head_after},
        "stale": stale,
        "seed": seed,
        "repeat": plan_obj.selection.repeat,
        "timeout_s": max((step.timeout_s for step in plan_obj.steps), default=0),
        "filters": {
            "lane_spec": ",".join(sorted(plan_obj.selection.lanes)),
            "markers": sorted(plan_obj.selection.markers),
            "files": list(plan_obj.selection.files),
            "keys": list(plan_obj.selection.keys),
            "changed": list(plan_obj.selection.changed),
            "forced": plan_obj.selection.forced,
            "reason": plan_obj.selection.reason,
        },
        "lanes": lanes,
        "failures": failures,
        "artifacts_failed": 0,
        "notes": notes + ([fatal] if fatal else []) +
                 (["keep=%s" % keep] if keep else []),
        "host": {"python": "%d.%d.%d" % sys.version_info[:3],
                 "os": sys.platform, "lane_env": env.get("JJS_LANE")},
    }
    write_report(report, json_path or REPORT_DEFAULT)
    if not quiet:
        print(tail_line(report), flush=True)
    return report


# --------------------------------------------------------------------------- 判（纯函数）

_SUMMARY = re.compile(r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed)")


def parse_pytest(text: str) -> dict[str, Any]:
    """从 pytest 输出里取计数与失败用例 id。取**最后一行**含 ` in ` 的汇总行。"""
    passed = failed = skipped = errors = 0
    for line in text.splitlines():
        if " in " not in line:
            continue
        hits = _SUMMARY.findall(line)
        if not hits:
            continue
        passed = failed = skipped = errors = 0
        for number, kind in hits:
            if kind == "passed":
                passed = int(number)
            elif kind == "failed":
                failed = int(number)
            elif kind == "skipped":
                skipped = int(number)
            else:
                errors = int(number)
    failed_ids = [line.split(" ", 1)[1].strip().split(" - ", 1)[0].strip()
                  for line in text.splitlines()
                  if line.startswith("FAILED ") and " " in line]
    return {"passed": passed, "failed": failed, "skipped": skipped,
            "errors": errors, "failed_ids": failed_ids}


def verdict(lanes: Sequence[dict[str, Any]], *, stale: bool = False,
            fatal: str | None = None) -> tuple[bool, int, str]:
    """退出码只由这里推一次。`red` 优先于 `env`（确定的事实先报）。"""
    if fatal:
        return False, EXIT_ENV, "crash"
    red = any((lane.get("failed") or 0) > 0 or (lane.get("errors") or 0) > 0
              for lane in lanes)
    if red:
        return False, EXIT_RED, "red"
    if stale:
        return False, EXIT_ENV, "stale"
    if any(lane.get("env_reason") for lane in lanes):
        return False, EXIT_ENV, "env"
    return True, EXIT_OK, "green"


def write_report(report: dict[str, Any], path: str | Path) -> None:
    write_json_atomic(path, report)


def tail_line(report: dict[str, Any]) -> str:
    passed = sum(int(lane.get("passed") or 0) for lane in report.get("lanes", []))
    failed = sum(int(lane.get("failed") or 0) for lane in report.get("lanes", []))
    skipped = sum(int(lane.get("skipped") or 0) for lane in report.get("lanes", []))
    git = report.get("git") or {}
    return "[gate] lane=%s verdict=%s ok=%d exit=%d %d passed %d failed %d skipped %.1fs HEAD=%s dirty=%s%s" % (
        report.get("lane"), report.get("verdict"), 1 if report.get("ok") else 0,
        int(report.get("exit", 2)), passed, failed, skipped,
        int(report.get("duration_ms", 0)) / 1000.0, git.get("head"), git.get("dirty"),
        "  [stale]" if report.get("stale") else "")


# --------------------------------------------------------------------------- 入口

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gate", description="车道入口：选 → 跑 → 判 → 写 analysis/reports/gate.json")
    parser.add_argument("--lane", default=None,
                        help="docs / fast / ui / e2e / teeth / full / soak，逗号并列")
    parser.add_argument("--changed", action="store_true", help="按 git diff 选车道（docs/05 §7）")
    parser.add_argument("--key", action="append", default=[],
                        help="按 docs/03 §14 的覆盖键选用例（2c 未落地，现在会拒绝）")
    parser.add_argument("--repeat", type=int, default=3, help="soak 连跑次数")
    parser.add_argument("--seed", type=int, default=None, help="透传 JJS_SEED")
    parser.add_argument("--json", default=str(REPORT_DEFAULT), help="报告落点")
    parser.add_argument("--keep", action="store_true", help="保留全部诊断包（第 3 步）")
    parser.add_argument("--timeout", type=int, default=600, help="单步卡死兜底秒数")
    parser.add_argument("--quiet", action="store_true", help="只打尾行判决")
    args = parser.parse_args(argv)

    if args.key:
        print("[gate] 退出 2：--key 还没落地（设计 2c：conftest 的 --jjs-key + 39 键打标）。\n"
              "        先做第 1 步 marker 化，再按 docs/05 §9 给用例打 key；现在跑全量没有意义。")
        return EXIT_ENV

    try:
        if args.changed:
            selection = selection_from_changed(changed_paths(), lane_spec=args.lane,
                                               keys=args.key, repeat=args.repeat)
        else:
            selection = selection_of(args.lane, keys=args.key, repeat=args.repeat)
    except ValueError as exc:
        print("[gate] 用法错误：%s" % exc)
        return EXIT_ENV

    plan_obj = plan(selection, timeout_s=args.timeout)
    if not plan_obj.steps:
        print("[gate] 退出 2：选择为空（--lane 与 --changed 没有交集）。")
        return EXIT_ENV
    report = run(plan_obj, json_path=args.json, keep=args.keep,
                 quiet=args.quiet, seed=args.seed)
    return int(report["exit"])


if __name__ == "__main__":
    raise SystemExit(main())

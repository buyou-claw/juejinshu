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

**只有一套选择口径**：`-m`。第 1 步 marker 化之前这里还留着一条「`-m ui` 命中 0 条就退回
文件 glob」的降级路径，marker 落地后它永远不可达，已删（设计 3a-1：快慢由 marker 说了算，
不再有第二个真值）。`selector` 里也不会再出现 `--ignore`。
"""
from __future__ import annotations

import argparse
import dataclasses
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

from juejinshu.core.store import write_json_atomic  # noqa: E402  T6：替换要重试

from analysis import bundles                        # noqa: E402  诊断包目录规则（与 conftest 共用）


def _accept_v0():
    """`accept_v0` 的 39 键与 SHA 戳只从这里来（不抄第二份）。

    迟到导入：`accept_v0` 会拖进 `uiapp` 与 `cdp`（0.43 s 实测），而 `--lane docs`
    是提交钩子要跑的那条车道 —— 它一条浏览器用例都不跑，不该为这份 import 图付钱。
    """
    from analysis import accept_v0      # noqa: PLC0415
    return accept_v0

PY = sys.executable
TESTS = "analysis/tests"
CHECKS = "analysis/check_docs.py"
GATE = "analysis/accept_v0.py"
JOURNEY = "analysis/journey.py"
TABLET_JOURNEY = "analysis/tablet_journey.py"
#: 780 那一档的平板旅程报告：与 909 的 sim 报告分开落盘，两条档位互不覆盖。
TABLET_780_JSON = "analysis/reports/tablet-journey-780.json"
REPORT_DEFAULT = ROOT / "analysis" / "reports" / "gate.json"

EXIT_OK, EXIT_RED, EXIT_ENV = 0, 1, 2
VALID_LANES = ("docs", "fast", "ui", "e2e", "teeth", "journey", "full", "soak")

#: 体验旅程的**卡死兜底**，不是性能判据（每条旅程自己的 `budget.seconds` 才是：`full_cycle`
#: 420 s、`intraday` 180 s…）。六条旅程里 `full_cycle` 要连点 299 下，机器冷或忙时单按成本
#: 从 90 ms 涨到 700 ms，一趟就从 55 s 拉到 4 分钟 —— 240 s 会把它误判成卡死（2026-11-28
#: 的 `--lane full` 就这么红过一次，同代码单跑 51 s）。兜底放到 600 s，与 pytest 同一口径。
JOURNEY_TIMEOUT_S = 600
#: `fast` 车道排掉的两层：真起浏览器的（`ui`）与真跑门/整局的（`slow`）。
#: `gate` 层不再被排除：门自己的**轻**用例（花名册、报告形状、诊断包目录规则）本来就是纯逻辑，
#: 排掉它们只是让 fast 少验一块；真正要几分钟的那几条自己带 `slow`（`test_accept_run.py` 里真跑
#: 门与 selfcheck 的两条），排的仍是它们。`teeth` 跑的是同一层里**不带 slow** 的那一半。
FAST_EXPR = "not ui and not slow"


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
    k: str = ""                                # `-k` 表达式：造一次失败只要几秒


@dataclass(frozen=True)
class PlannedStep:
    kind: str                                  # docs | pytest | accept | selfcheck
    lane: str
    timeout_s: int = 600
    expr: str = ""                             # pytest -m（唯一的选择口径）
    files: tuple[str, ...] = ()                # 只给「改了 analysis/tests/**」用
    k: str = ""                                # pytest -k（`--k` 透传）


@dataclass(frozen=True)
class Plan:
    selection: Selection
    steps: tuple[PlannedStep, ...]
    notes: tuple[str, ...] = ()


# --------------------------------------------------------------------------- 选（纯函数）

def selection_of(lane_spec: str | None = None, *, keys: Sequence[str] = (),
                 repeat: int = 1, reason: str = "显式 --lane", k: str = "") -> Selection:
    """把 `--lane a,b` 解析成 `Selection`。未知车道 / 未知键一律抛 `ValueError`。"""
    if lane_spec is None or not lane_spec.strip():
        lanes = ("fast",)
    else:
        lanes = tuple(part.strip() for part in lane_spec.split(",") if part.strip())
    unknown = [lane for lane in lanes if lane not in VALID_LANES]
    if unknown:
        raise ValueError("未知车道 %s（可选：%s）" % (unknown, " / ".join(VALID_LANES)))
    picked = tuple(keys)
    bad = [key for key in picked if key not in _accept_v0().ALL_KEYS]
    if bad:
        raise ValueError("未知键 %s（39 个键的唯一来源是 accept_v0.ALL_KEYS，见 docs/03 §14）" % bad)
    return Selection(lanes=frozenset(lanes), keys=picked, repeat=max(1, int(repeat)),
                     reason=reason, k=str(k or "").strip())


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
            PlannedStep("journey", "journey", JOURNEY_TIMEOUT_S),  # 六条旅程，见下
            PlannedStep("tablet_journey", "tablet780", 240),       # 平板 780 那一档的画线旅程
        ), tuple(notes))

    steps: list[PlannedStep] = []
    if "docs" in lanes:
        steps.append(PlannedStep("docs", "docs", 120))
    if "fast" in lanes:
        expr = FAST_EXPR
        if sel.markers:
            expr += " and (%s)" % " or ".join(sorted(sel.markers))
        steps.append(PlannedStep("pytest", "fast", timeout_s, expr=expr, k=sel.k))
    if "files" in lanes and sel.files:
        steps.append(PlannedStep("pytest", "files", timeout_s, files=sel.files, k=sel.k))
    if "ui" in lanes:
        # 迭代门里的 `ui` 不跑 `slow`（评审 S7）：`test_ui_idle_redraw.py` 的 30 s 静止档带
        # `slow`，它属于 `soak`（下面那条表达式仍是 `ui`，所以三趟 soak 才会跑它）。
        steps.append(PlannedStep("pytest", "ui", timeout_s, expr="ui and not slow", k=sel.k))
    if "e2e" in lanes:
        steps.append(PlannedStep("accept", "e2e", 300))
    if "journey" in lanes:
        # 体验旅程：真人路径 + 探针，判红只看 high。和 e2e 分开成一条车道，
        # 因为「功能在不在」与「顺不顺手」是两件事（docs/07）。
        steps.append(PlannedStep("journey", "journey", JOURNEY_TIMEOUT_S))
        # 平板 780 档（真机 Edge 标签态的形状）：只跑画线那条。909 的 sim 环把它挡住了，
        # 而 780 下浮动条会撞上「上方放不下」的钳位 —— 2026-11-29 就是这么漏过一条真缺陷的。
        steps.append(PlannedStep("tablet_journey", "tablet780", 240))
    if "teeth" in lanes:
        # 牙齿 = selfcheck（改坏一条断言必须红）+ 门那一层的轻用例（花名册 / 报告形状 /
        # 诊断包规则）。真跑门的两条带 `slow`，不在这里陪跑，否则 `teeth` 从 5 s 变成 5 分钟。
        steps.append(PlannedStep("selfcheck", "teeth", 300))
        steps.append(PlannedStep("pytest", "teeth", timeout_s, expr="gate and not slow"))
    if "soak" in lanes:
        # soak 跑整个 ui 层（**含** `slow`）：30 s 静止档、整局这类长用例只在 soak/full 里出现
        # （评审 S7），迭代门的 `ui` 已把它排掉。
        for index in range(max(1, sel.repeat)):
            steps.append(PlannedStep("pytest", "soak[%d]" % (index + 1), timeout_s,
                                     expr="ui", k=sel.k))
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


def _step_argv(step: PlannedStep) -> tuple[str, ...]:
    if step.kind == "docs":
        return (PY, CHECKS)
    if step.kind == "accept":
        return (PY, GATE)
    if step.kind == "selfcheck":
        return (PY, GATE, "--selfcheck")
    if step.kind == "journey":
        return (PY, JOURNEY)
    if step.kind == "tablet_journey":
        # 只跑一条、钉 780：真机那台平板的浏览器标签态就是这个高度（`docs/05` §12.2 `tab`）。
        return (PY, TABLET_JOURNEY, "--mode", "sim", "--only", "drawings_touch",
                "--viewport", "1363x780", "--json", TABLET_780_JSON)
    argv: list[str] = [PY, "-m", "pytest"]
    argv += list(step.files) if step.files else [TESTS]
    argv += ["-q", "--tb=short"]
    if step.expr:
        argv += ["-m", step.expr]
    if step.k:
        argv += ["-k", step.k]
    return tuple(argv)


def _run_step(step: PlannedStep, env: dict[str, str]) -> dict[str, Any]:
    # 每条车道自己说清楚是哪条：conftest 的车道守卫读 `JJS_LANE`（docs/05 §4），
    # 传一句人话理由进去它认不出来。
    env = {**env, "JJS_LANE": step.lane}
    argv = list(_step_argv(step))
    selector = step.kind if step.kind != "pytest" else " ".join(argv[3:])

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


def _rel(path: Path | None) -> str | None:
    """报告里的路径一律相对仓库根（换台机器也读得懂）。"""
    if path is None:
        return None
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def _collect_bundle(run: Path, test_id: str,
                    result: dict[str, Any]) -> Path | None:
    """把这一步的失败接到 conftest 落的现场上，返回那个目录（没有现场就 None）。

    **只有 `ui` 失败才有现场**：`conftest` 在失败那一刻建 `<run>/NN-<slug>/` 并写四件 +
    `step.txt`（没有注册的 App 就什么都不建）。gate 按同一份规则（`bundles.find_case`）找过去，
    补 `pytest.txt`。纯逻辑的失败不落空壳 —— `fail/` 里每一份都得是能读的现场
    （`--lane fast` 那 5 条既有红因此一个目录都不新增）。
    """
    case = bundles.find_case(run, test_id)
    if case is None:
        return None
    try:
        (case / "pytest.txt").write_text(
            (result.get("output_tail") or "") + "\n", encoding="utf-8")
    except OSError as exc:                       # 盘写不动不该拖垮判决
        print("[gate] 诊断包写不进去（%s）：%s" % (case, exc), flush=True)
    return case


def _run_accept_report() -> dict[str, Any] | None:
    """读门刚写的那份报告（只读，不替它做主）。"""
    path = ROOT / "analysis" / "reports" / "accept_v0.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return None


def _run_journey_report(since: float | None = None) -> dict[str, Any] | None:
    """读体验旅程刚写的那份报告（`analysis/reports/journey.json`）。

    `since` 是这一步的开跑时刻：文件比它还老就说明是**上一次**跑留下的，
    宁可返回 None，也不把上一轮的结论当成这一轮的（实测踩过：21:45 的报告被
    21:48 的车道当成自己的结果读走）。
    """
    path = ROOT / "analysis" / "reports" / "journey.json"
    try:
        if since is not None and path.stat().st_mtime + 0.5 < since:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return None


def run(plan_obj: Plan, *, json_path: str | Path | None = None, keep: bool = False,
        quiet: bool = False, seed: int | None = None) -> dict[str, Any]:
    """按 plan 跑，写 `gate.json`，返回整份报告（`report["exit"]` 是结论）。"""
    started_at = datetime.now().astimezone()
    git = dict(_accept_v0().git_info())
    env = dict(os.environ)
    env["JJS_LANE"] = ",".join(sorted(plan_obj.selection.lanes))
    if seed is not None:
        env["JJS_SEED"] = str(seed)
    env.setdefault("PYTHONIOENCODING", "utf-8")

    notes = list(plan_obj.notes)

    lanes: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    artifacts_failed = 0
    created_bundles: list[Path] = []
    clock = time.perf_counter()
    fatal: str | None = None
    for step in plan_obj.steps:
        step_env = dict(env)
        bundle_at = bundles.run_dir(ROOT, step.lane, started_at)
        if step.kind == "pytest":
            # 目录**不预建**：绿的一步一个目录都不许留（conftest 只在失败时 mkdir）
            step_env["JJS_BUNDLE_DIR"] = str(bundle_at)
        step_wall = time.time()          # 这一步的开跑时刻：读报告时用来分「这一轮的」与「上一轮的」
        result = _run_step(step, step_env)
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
        elif step.kind == "journey":
            report = _run_journey_report(step_wall)
            result["report"] = "analysis/reports/journey.json"
            if report is not None:
                summary = report.get("summary") or {}
                if not report.get("ok"):
                    result["failed"] = result["failed"] or 1
                if report.get("stale"):
                    result["env_reason"] = "journey 报告 stale（跑的过程中工作树被改写）"
                result["passed"] = int(summary.get("passed") or 0)
                result["skipped"] = int(summary.get("journeys") or 0) - result["passed"]
                result["high"] = int(summary.get("high") or 0)
        lanes.append(result)
        if result["exit"] > EXIT_RED and result["kind"] == "pytest":
            fatal = "pytest 无法完成（退出码 %d）：%s" % (result["exit"], result["selector"])
        failed_ids = list(result.get("failed_ids") or [])
        for test_id in failed_ids:
            bundle = _collect_bundle(bundle_at, test_id, result)
            if bundle is not None:
                if bundle_at not in created_bundles:
                    created_bundles.append(bundle_at)
                if not list(bundle.glob("shot-*.png")):
                    artifacts_failed += 1        # 截图失败只记账，不判红（docs/05 §6）
            failures.append({"lane": result["name"], "test": test_id, "key": None,
                             "status": "fail", "retries": 0,
                             "bundle": _rel(bundle),
                             "detail": ("见该 bundle 的 step.txt / pytest.txt" if bundle
                                        else "没有浏览器现场（纯逻辑失败）：见该车道输出尾")})
        if not quiet:
            print("[gate] %-9s %-7s exit=%d %5.1fs  %s" % (
                result["name"], result["kind"], result["exit"],
                result["duration_ms"] / 1000.0, result["selector"][:90]), flush=True)
            # 红的时候把人话尾巴带出来：`check_docs` 的「修法：改哪个文件」全在这几行里，
            # 钩子只跑 `--lane docs` 时不许把它扣在 gate.json 里（提交的人看不到报告）。
            if result["exit"] != EXIT_OK:
                tail = [line for line in (result.get("output_tail") or "").splitlines()
                        if line.strip()][-12:]
                for line in tail:
                    print("[gate]   | " + line[:160], flush=True)

    head_after = _accept_v0().git_info().get("head")
    stale = bool(git.get("head") and head_after and git["head"] != head_after)
    ok, code, label = verdict(lanes, stale=stale, fatal=fatal)
    finished_at = datetime.now().astimezone()
    pruned = [] if keep else bundles.prune(ROOT, bundles.KEEP_DEFAULT)

    report: dict[str, Any] = {
        "version": "1.0",
        "lane": ",".join(sorted(plan_obj.selection.lanes)),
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
            "lane_spec": plan_obj.selection.reason,
            "markers": sorted(plan_obj.selection.markers),
            "files": list(plan_obj.selection.files),
            "keys": list(plan_obj.selection.keys),
            "changed": list(plan_obj.selection.changed),
            "forced": plan_obj.selection.forced,
            "reason": plan_obj.selection.reason,
            "k": plan_obj.selection.k,
        },
        "lanes": lanes,
        "failures": failures,
        "artifacts_failed": artifacts_failed,
        "notes": notes + ([fatal] if fatal else []) +
                 (["keep：诊断包一份不删"] if keep else []) +
                 (["滚动删了 %d 份旧诊断包：%s" % (
                     len(pruned), "、".join(path.name for path in pruned))] if pruned else []),
        "host": {"python": "%d.%d.%d" % sys.version_info[:3],
                 "os": sys.platform, "lane_env": env.get("JJS_LANE")},
    }
    write_report(report, json_path or REPORT_DEFAULT)
    if not quiet:
        if created_bundles and not keep:
            print("[gate] 诊断包 %d 份，滚动留 %d 份（--keep 可全留）"
                  % (len(created_bundles), bundles.KEEP_DEFAULT), flush=True)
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
    parser.add_argument("--k", default="", help="pytest -k 表达式（造一次失败只要几秒）")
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
    if args.k:
        selection = dataclasses.replace(selection, k=args.k.strip())

    plan_obj = plan(selection, timeout_s=args.timeout)
    if not plan_obj.steps:
        print("[gate] 退出 2：选择为空（--lane 与 --changed 没有交集）。")
        return EXIT_ENV
    report = run(plan_obj, json_path=args.json, keep=args.keep,
                 quiet=args.quiet, seed=args.seed)
    return int(report["exit"])


if __name__ == "__main__":
    raise SystemExit(main())

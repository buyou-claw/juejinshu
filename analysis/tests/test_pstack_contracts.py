# -*- coding: utf-8 -*-
"""pstack `/correct` 结构性护栏与技能地图契约回归（ADR-0032）。

把本轮抓出并修复的架构/并发/体验缺陷固化为快速静态与运行时结构守卫，防止回归：
1. `server.py` 读快照与写命令必须持 `bridge._LOCK`；
2. `app.js` 的 `theme` 写操作必须走统一串行队列、`holdRender` 必须经 `stagePendingSnap`、
   相位切换清空 `navStack` 且 `goBack` 禁入无会话 `live`；
3. `styles.css` 严守双主题单一布局与零裸色字面量；
4. `verify-juejinshu`（12 份功能地图）与 `verify-juejinshu-formal` 技能及 TLA+ 规约齐全；
5. `gate.py` 暴露 `ux` 与 `formal` 两条独立车道，不破坏既有 11 条车道。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from analysis import gate

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]


def test_server_snapshot_and_command_hold_bridge_lock():
    src = (ROOT / "juejinshu" / "kernel" / "server.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    snap_fn = next(n for n in ast.walk(tree)
                   if isinstance(n, ast.FunctionDef) and n.name == "snapshot_payload")
    has_with = any(isinstance(n, ast.With) for n in ast.walk(snap_fn))
    assert has_with, "snapshot_payload 必须持 bridge._LOCK 防并发撕裂读"
    assert "with bridge._LOCK:" in src


def test_app_js_serializes_theme_ops_and_guards_nav_and_pending_snap():
    src = (ROOT / "juejinshu" / "ui" / "app.js").read_text(encoding="utf-8")
    assert "function enqueueThemeOp(" in src, "主题落盘必须经统一串行队列"
    assert "function stagePendingSnap(" in src, "holdRender 必须按单调 seq 暂存 pendingSnap"
    assert "navStack.length = 0;" in src, "相位变更必须清空残留 navStack"
    assert 'target === "live" && state.phase === "idle"' in src, "idle 态 goBack 必须拦截死屏 live"
    # cycleFontScale 不得绕过串行队列直接发裸 send("theme.set")
    m = re.search(r"function cycleFontScale\(\)\s*\{(.*?)\n  \}", src, re.S)
    assert m, "未找到 cycleFontScale"
    assert 'send("theme.set"' not in m.group(1), "cycleFontScale 不得重复直发 theme.set"


def test_styles_css_keeps_color_literals_strictly_inside_token_declarations():
    """`AGENTS.md` 硬规矩 5 + `styles.css` 顶注：颜色字面量只允许出现在 `--*:` 声明行。"""
    lines = (ROOT / "juejinshu" / "ui" / "styles.css").read_text(encoding="utf-8").splitlines()
    bad = []
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("--") or stripped.startswith("/*") or stripped.startswith("*"):
            continue
        if re.search(r"#[0-9a-fA-F]{3,8}\b", stripped):
            bad.append((lineno, stripped[:80]))
    assert not bad, f"styles.css 在 token 声明外出现裸十六进制颜色字面量：{bad}"


def test_verify_skills_feature_maps_and_formal_specs_are_complete():
    skill_dir = ROOT / ".agents" / "skills" / "verify-juejinshu"
    assert (skill_dir / "SKILL.md").is_file()
    feat_dir = skill_dir / "features"
    maps = sorted(p.name for p in feat_dir.glob("*.md") if p.name != "README.md")
    assert len(maps) >= 12, f"期望至少 12 份功能地图，实际 {len(maps)}: {maps}"

    formal_skill = ROOT / ".agents" / "skills" / "verify-juejinshu-formal" / "SKILL.md"
    assert formal_skill.is_file()
    for name in (
        "UiPhasePinAndPoll.tla",
        "UiPhasePinAndPoll.cfg",
        "ThemePersistAndSnapshotLock.tla",
        "ThemePersistAndSnapshotLock.cfg",
        "verify_formal.py",
    ):
        assert (ROOT / "analysis" / "formal" / name).is_file(), f"缺失形式化文件：{name}"


def test_gate_wires_ux_and_formal_lanes_without_mutating_existing_lanes():
    assert "ux" in gate.VALID_LANES and "formal" in gate.VALID_LANES
    ux_steps = gate.plan(gate.selection_of("ux")).steps
    formal_steps = gate.plan(gate.selection_of("formal")).steps
    assert [s.kind for s in ux_steps] == ["ux"]
    assert [s.kind for s in formal_steps] == ["formal"]
    assert gate.UX_AUDIT in gate._step_argv(ux_steps[0])
    assert gate.FORMAL_VERIFY in gate._step_argv(formal_steps[0])


def test_anti_false_green_error_hygiene_and_semantic_probes_wired():
    """防假绿永久护栏：HTTP 边界必须脱敏 INTERNAL/坏 JSON，且 UX 探针包含语义与错误面防泄露。"""
    server_src = (ROOT / "juejinshu" / "kernel" / "server.py").read_text(encoding="utf-8")
    assert "def _client_error(" in server_src, "server.py 缺失 HTTP 边界错误脱敏函数"
    assert 'f"请求体不是 JSON：{exc}"' not in server_src
    probe_src = (ROOT / "analysis" / "ux" / "probe.py").read_text(encoding="utf-8")
    for token in ("semantic.placeholder_text", "semantic.error_hygiene", "semantic.domain_integrity"):
        assert token in probe_src, f"probe.py 缺失语义防假绿探针：{token}"

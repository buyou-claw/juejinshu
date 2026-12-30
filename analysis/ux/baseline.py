# -*- coding: utf-8 -*-
"""体验基线棘轮（ADR-0032，移植自 v1 `trader-pratice/analysis/ux/baseline.py` 口径）。

把「已知体验债（STILL）」「新引入回归（NEW）」「已修复待销账（FIXED）」分开：
- `findings`：已知体验条目的稳定指纹（去数字、去引号/方括号变动段）。
  * 落在里面 = `STILL`（记账不重复报警）；
  * 不在里面 = `NEW`（`high` 或非建议类新回归阻断）；
  * 基里有、本次没出现 = `FIXED`（修好即提醒刷新基线销账）。
- 建议类前缀（`expect.` / `feedback.` / `resp.`）受机器负载波动影响，
  照常写入报告，但不参与棘轮判红，防止沦为机器负载噪音报警器。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parent / "baselines"

#: 建议类前缀：依赖本机负载/时序抖动，不进基线棘轮，不单独翻红。
ADVISORY_PREFIXES = ("expect.", "feedback.", "resp.", "data.")


def is_advisory(finding: Mapping[str, Any]) -> bool:
    probe = str(finding.get("probe") or finding.get("id") or "")
    return any(probe.startswith(prefix) for prefix in ADVISORY_PREFIXES)


def path_for(profile: str = "audit") -> Path:
    return BASE_DIR / f"{profile}.json"


def normalize(text: Any) -> str:
    """指纹稳定化：抹去数字与易变引号/方括号段，确保跨轮次、跨随机标的稳定。"""
    s = str(text or "")
    s = re.sub(r"'[^']*'", "'…'", s)
    s = re.sub(r'"[^"]*"', '"…"', s)
    s = re.sub(r"\[[^\]]*\]", "[…]", s)
    return "".join(ch for ch in s if not ch.isdigit()).strip()


def fingerprint(finding: Mapping[str, Any]) -> str:
    """稳定指纹：`probe | scene | where | detail(归一化前32字符)`。"""
    probe = str(finding.get("probe") or finding.get("id") or "")
    scene = str(finding.get("scene") or "")
    where = normalize(finding.get("where") or finding.get("widget") or "")
    detail = normalize(finding.get("detail") or finding.get("symptom") or "")[:32]
    if scene:
        return f"{probe}|{scene}|{where}|{detail}"
    return f"{probe}|{where}|{detail}"


def load(profile: str = "audit", base_dir: Path | None = None) -> dict[str, Any]:
    path = (base_dir or BASE_DIR) / f"{profile}.json"
    if not path.is_file():
        return {"version": "1.0", "profile": profile, "findings": [], "note": "尚未建立基线"}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    data.setdefault("version", "1.0")
    data.setdefault("profile", profile)
    data.setdefault("findings", [])
    return data


def save(findings: Sequence[Mapping[str, Any]], profile: str = "audit", *,
         base_dir: Path | None = None, note: str = "") -> dict[str, Any]:
    target_dir = base_dir or BASE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{profile}.json"
    stable = [f for f in findings if not is_advisory(f)]
    payload = {
        "version": "1.0",
        "profile": profile,
        "note": note or "由 analysis/ux/audit.py --update-baseline 生成；条目修好后须重跑刷新销账",
        "findings": sorted({fingerprint(f) for f in stable}),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def diff(findings: Sequence[Mapping[str, Any]], baseline: Mapping[str, Any]) -> dict[str, Any]:
    """把本轮实测 `findings` 与基线比对，拆成 `new` / `still` / `fixed` / `advisory`。"""
    known = set(baseline.get("findings") or [])
    advisory: list[dict[str, Any]] = []
    current: dict[str, dict[str, Any]] = {}
    for item in findings:
        row = dict(item)
        if is_advisory(row):
            advisory.append(row)
            continue
        fp = fingerprint(row)
        row["fingerprint"] = fp
        current.setdefault(fp, row)
    new_items = [current[fp] for fp in sorted(current) if fp not in known]
    still_items = [current[fp] for fp in sorted(current) if fp in known]
    fixed_fps = sorted(known - set(current))
    return {
        "new": new_items,
        "still": still_items,
        "fixed": fixed_fps,
        "advisory": advisory,
    }

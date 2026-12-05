# -*- coding: utf-8 -*-
"""票 03：门与合并钩子钉 seed（纯逻辑，`--lane fast` 与 `--lane teeth` 都跑）。

钉四件事：

1. **一个数只有一个落点**：钉的 seed 写在 `accept_v0.DEFAULT_SEED`，`gate` 与 `pre_merge`
   读的都是它 —— 两处各抄一个数，迟早有一处没跟上；
2. **解析顺序**：`--seed` > `$JJS_SEED` > 钉的常量（**默认不再掷骰子**：2026-12-05 之前
   `accept_v0` 缺省走 `SystemRandom`，合并钩子被随机撞红过两次）；
3. **报告与失败行**：`gate.json` 记的是**真正用的那个** seed，尾行判决行上也带着它；
4. **合并钩子补跑的车道**显式带同一个 seed（`>>> gate --lane e2e --seed …`）。

反过来钉的赌注（`--random-seed`）保留给人工探索，见 `docs/05` §3.1。
"""
from __future__ import annotations

import json

import pytest

from analysis import accept_v0, gate, pre_merge

pytestmark = pytest.mark.gate


# --------------------------------------------------------------------------- 一个数一个落点

def test_the_pinned_seed_has_a_single_source():
    """`gate` 算出来的默认值必须就是 `accept_v0` 那个常量（不许第二份）。"""
    assert gate.effective_seed(None, {})[0] == accept_v0.DEFAULT_SEED
    assert isinstance(accept_v0.DEFAULT_SEED, int) and accept_v0.DEFAULT_SEED > 0


def test_the_pin_is_not_a_small_unremarkable_number():
    """钉的数是「这一批的日子」，不是为了好记而挑的 42 —— 42 在 `soak` 里已有别的用处。"""
    assert accept_v0.DEFAULT_SEED != 42
    assert len(str(accept_v0.DEFAULT_SEED)) == 8


# --------------------------------------------------------------------------- 解析顺序

def test_explicit_flag_wins_over_env_and_pin():
    assert accept_v0.resolve_seed(7, {"JJS_SEED": "42"}) == 7
    assert gate.effective_seed(7, {"JJS_SEED": "42"}) == (7, "--seed")


def test_env_seed_is_used_when_the_flag_is_absent():
    """`gate --seed 42` 以前只往 env 塞 `JJS_SEED`，门自己不读 → 那一局根本没被钉住。"""
    assert accept_v0.resolve_seed(None, {"JJS_SEED": "42"}) == 42
    assert gate.effective_seed(None, {"JJS_SEED": "42"}) == (42, "$JJS_SEED")


def test_no_flag_and_no_env_gives_the_same_window_every_time():
    """同一条命令跑两次拿到同一局：默认值必须是常量，不是掷骰子。"""
    assert accept_v0.resolve_seed(None, {}) == accept_v0.DEFAULT_SEED
    assert accept_v0.resolve_seed(None, {}) == accept_v0.resolve_seed(None, {})
    assert gate.effective_seed(None, {}) == (accept_v0.DEFAULT_SEED, "pinned")


def test_a_broken_env_value_falls_back_to_the_pin_instead_of_crashing():
    """坏值（`JJS_SEED=abc`）按「没设」处理 —— 与内核 `_env_seed()` 同一口径。"""
    assert accept_v0.resolve_seed(None, {"JJS_SEED": "abc"}) == accept_v0.DEFAULT_SEED
    assert gate.effective_seed(None, {"JJS_SEED": " ± "}) == (accept_v0.DEFAULT_SEED, "pinned")


def test_random_seed_is_an_explicit_opt_in_for_human_exploration():
    """随机不是取消，是挪到能复现的地方（`docs/05` §3.1）：只有显式要才掷骰子。"""
    picked = {accept_v0.random_seed() for _ in range(20)}
    assert len(picked) > 1, "`random_seed()` 应当是每次不同（人工探索用）"
    assert all(1 <= value <= 2 ** 31 - 1 for value in picked)


# --------------------------------------------------------------------------- 报告与失败行

def _fake_step(step, env, seen):
    seen.update(env)
    return {"name": step.lane, "kind": step.kind, "ok": True, "exit": 0, "duration_ms": 0,
            "passed": 39, "failed": 0, "skipped": 0, "errors": 0, "retries": None,
            "instances": None, "selector": step.kind, "report": None, "env_reason": None}


def test_the_gate_hands_the_pinned_seed_to_the_step(monkeypatch, tmp_path):
    """端到端那一步的子进程 env 里必须有 `JJS_SEED` = 钉的那个数（这就是「钉住」的实现面）。"""
    seen: dict[str, str] = {}
    monkeypatch.setattr(gate, "_run_step",
                        lambda step, env: _fake_step(step, env, seen))
    monkeypatch.delenv("JJS_SEED", raising=False)
    target = tmp_path / "gate.json"
    report = gate.run(gate.plan(gate.selection_of("e2e")), json_path=target, quiet=True)

    assert seen.get("JJS_SEED") == str(accept_v0.DEFAULT_SEED)
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["seed"] == accept_v0.DEFAULT_SEED, "报告里要记真正用的那个 seed"
    assert saved["seed_source"] == "pinned"
    assert saved["seed_applied"] is True, "这一跑里有 accept 步，seed 是真被用上的"


def test_the_report_says_whether_the_seed_was_used_at_all():
    """`--lane docs` 这一跑没有随机步：记 seed 可以，但必须标明没被用上。"""
    docs = gate.seed_fields(gate.plan(gate.selection_of("docs")), None, {})
    assert docs == {"seed": accept_v0.DEFAULT_SEED, "seed_source": "pinned",
                    "seed_applied": False}
    e2e = gate.seed_fields(gate.plan(gate.selection_of("e2e")), 99, {})
    assert e2e == {"seed": 99, "seed_source": "--seed", "seed_applied": True}


def test_the_verdict_line_carries_the_seed():
    """红了要能一眼说清「哪一局」：seed 打在尾行判决行上（`gate.py` 的 `tail_line`）。"""
    report = {"lane": "e2e", "verdict": "red", "ok": False, "exit": 1, "duration_ms": 90000,
              "lanes": [{"passed": 38, "failed": 1, "skipped": 0}],
              "git": {"head": "abc1234", "dirty": "0"}, "stale": False,
              "seed": accept_v0.DEFAULT_SEED}
    assert "seed=%d" % accept_v0.DEFAULT_SEED in gate.tail_line(report)
    quiet = dict(report)
    quiet.pop("seed")
    assert "seed=" not in gate.tail_line(quiet), "没记 seed 的报告不该凭空印一个"


def test_an_accept_failure_is_recorded_with_the_seed(monkeypatch, tmp_path):
    """红的 accept 步：`failures[]` 里那条要带 seed（人从 gate.json 就能复现那一局）。"""
    def failed_step(step, env):
        result = _fake_step(step, env, {})
        result.update(ok=False, exit=1, passed=38, failed=1)
        return result

    monkeypatch.setattr(gate, "_run_step", failed_step)
    monkeypatch.delenv("JJS_SEED", raising=False)
    report = gate.run(gate.plan(gate.selection_of("e2e")), json_path=tmp_path / "g.json",
                      quiet=True)
    assert report["exit"] == 1
    rows = [row for row in report["failures"] if row["lane"] == "e2e"]
    assert rows, "accept 红了却没有 failure 记录：%r" % (report["failures"],)
    assert rows[0]["seed"] == accept_v0.DEFAULT_SEED
    assert rows[0]["detail"], "failure 要有能读的一句（别只留一个 null）"


# --------------------------------------------------------------------------- 合并钩子

def test_the_merge_hook_passes_the_same_seed_to_the_gate():
    """`pre_merge` 补跑的车道与门用的是同一个数（以前是 `gate --lane e2e`，一个 seed 都不传）。"""
    argv = pre_merge.lane_argv("e2e")
    assert list(argv[-2:]) == ["--seed", str(accept_v0.DEFAULT_SEED)], argv
    assert argv[1] == str(pre_merge.GATE) and "--lane" in argv
    assert "e2e" in argv


def test_the_merge_hook_keeps_the_cheap_lane_cheap():
    """`docs` 车道也带上同一个 seed（一条规则、不分叉）：它没有随机步，`seed_applied` 说没用到。"""
    docs_argv = pre_merge.lane_argv("docs")
    assert list(docs_argv[-2:]) == ["--seed", str(accept_v0.DEFAULT_SEED)]

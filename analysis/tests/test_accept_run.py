# -*- coding: utf-8 -*-
"""票 14 · 真的跑一遍门（慢层，两次真窗口）。

两条判据：

1. **报告形状 + 覆盖齐全**：跑一次真门，报告里每个花名册键都有 `pass`/`fail` 的实测
   结果，`coverage.covered ∪ coverage.missing` 正好等于 39 个键，且退出码与 `ok` 一致；
2. **门有牙齿**：`--selfcheck` 把一条断言故意改坏（`status.price` 期望 +1），
   门必须变红、退出码 1。

慢：一次真门约 2–4 分钟（含推 311 根到期、两次关内核重起、一个平板实例）。
`ACCEPT_V0_SKIP_SLOW=1` 可跳过（收工前的那一次集成分支验证请在**不**跳过的前提下跑）。

仓库没注册 `slow` 这个 pytest mark（`pytest.ini` 不归本票），所以没用 `@pytest.mark.slow`：
慢层开关就是上面这个环境变量，等价于「`-m "not slow"`」的效果，也不给别的用例添警告。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from analysis import accept_v0

from v1_golden import requires_lib

ROOT = Path(__file__).resolve().parents[2]
SKIP_SLOW = os.environ.get("ACCEPT_V0_SKIP_SLOW", "").strip() not in ("", "0")
SLOW = pytest.mark.skipif(SKIP_SLOW, reason="ACCEPT_V0_SKIP_SLOW=1：慢层跳过")

#: 判据 2 花名册里**任何一步**失败都允许，但失败必须有具体 detail（不是空话）
FIELDS = ("key", "status", "detail", "ms")


class _ShotBoomApp:
    """只用来打 `Gate.shot()` 的假 app：截图必崩（真窗口留给慢层）。"""

    _root = "."

    def __init__(self) -> None:
        self.calls = 0

    def shot(self, name: str) -> str:            # noqa: ARG002
        self.calls += 1
        raise RuntimeError("截图崩了（假 app）")


def test_shot_failure_is_counted_and_printed_not_silent(capsys):
    """评审 N6：截图是副证据，失败**不判红**，但不许静默 —— 计数进报告、控制台打一行。"""
    app = _ShotBoomApp()
    gate = accept_v0.Gate(app, 20260101, "C:/fake/lib")
    assert gate.shot("t04-live-day") is None
    assert app.calls == 1
    assert gate.artifacts_failed == 1, "失败次数没记账"
    assert gate.artifacts == [], "失败的不许混进 artifacts（那里只放真的落了盘的）"
    out = capsys.readouterr().out
    assert "[accept_v0] 截图失败" in out, out
    assert "截图崩了" in out and "RuntimeError" in out, out
    assert "t04-live-day" in out, "要指名是哪一张"


@SLOW
@requires_lib
def test_gate_report_has_every_key_and_matching_exit_code(tmp_path):
    """真跑一遍：报告形状 + 39 个键一个不缺 + 退出码即结论。"""
    target = tmp_path / "accept_v0.json"
    code, report = accept_v0.run_gate(seed=20260101, keep=False,
                                      json_path=str(target), quiet=True)
    saved = json.loads(target.read_text(encoding="utf-8"))

    # 形状（判据 4）；`artifacts_failed` 是评审 N6 加的计数，形状里也要在
    for field in ("ok", "version", "started_at", "duration_ms", "seed",
                  "resource_lib", "git", "steps", "coverage", "artifacts",
                  "artifacts_failed"):
        assert field in saved, "报告缺字段 %s" % field
    assert int(saved["artifacts_failed"]) >= 0
    assert saved["version"] == "2.0.0"
    assert saved["seed"] == 20260101
    assert int(saved["duration_ms"]) > 0
    assert saved["resource_lib"] and Path(saved["resource_lib"]).is_dir()
    assert set(saved["git"]) >= {"branch", "head"}

    # 每一步都要有实测记录，detail 不许空（判据：失败要指到控件编号 + 期望/实际）
    keys = [step["key"] for step in saved["steps"]]
    assert keys == [key for key, _fn, _needs in accept_v0.SEQUENCE], "步骤顺序被改过"
    for step in saved["steps"]:
        assert set(FIELDS) <= set(step), "步骤记录缺字段：%r" % step
        assert step["status"] in ("pass", "fail")
        assert step["detail"].strip(), "%s 的 detail 是空的" % step["key"]
        assert int(step["ms"]) >= 0

    # 覆盖：39 个键一个不缺，pass/fail 都要有（判据 2）
    covered, missing = saved["coverage"]["covered"], saved["coverage"]["missing"]
    assert sorted(covered + missing) == sorted(accept_v0.ALL_KEYS), "覆盖清单与花名册不一致"
    assert not (set(covered) & set(missing)), "同一个键既 covered 又 missing"
    assert saved["total_keys"] == 39

    # 退出码即结论
    assert saved["ok"] is (not missing)
    assert code == (0 if saved["ok"] else 1)

    # 票 10（理由 / CSV / 日志）还没合入时，这三条必须是「实测红了」，不许被跳过或摘掉
    statuses = {step["key"]: step["status"] for step in saved["steps"]}
    for key in ("note.reason", "csv.export", "tools.journal"):
        assert key in statuses, "%s 没有实测结果（被判据漏掉了）" % key
        if key in missing:
            assert statuses[key] == "fail"

    print("[accept_v0] 退出码 %d｜覆盖 %d/39｜耗时 %d ms｜seed %d" % (
        code, len(covered), saved["duration_ms"], saved["seed"]), file=sys.stderr)
    if missing:
        print("[accept_v0] 还红着：%s" % "、".join(missing), file=sys.stderr)


@SLOW
@requires_lib
def test_selfcheck_turns_the_gate_red_when_an_assertion_is_purposefully_broken(capsys):
    """判据 5：改坏一条断言，门必须变红、退出码 1（selfcheck 自己则返回 0 = 牙齿有效）。"""
    code = accept_v0.selfcheck()
    out = capsys.readouterr()
    text = out.out + out.err
    assert code == 0, "selfcheck 没证明门有牙齿：\n" + text
    assert "退出码 1" in text, "selfcheck 没报告门的退出码：\n" + text
    assert "chart.daily" in text, "selfcheck 没把红的那一步点出来：\n" + text
    assert "门有牙齿" in text


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

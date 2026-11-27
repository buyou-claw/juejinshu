# -*- coding: utf-8 -*-
"""`analysis/check_docs.py` 的两件事：今天全绿，以及**它真的会咬人**。

这条检查存在的理由见文件头：v0 收尾时「代码跑在文档前面」犯了三次，全靠人肉评审才发现。
所以它自己也要有反证 —— 改坏一处，它必须变红并指出改哪个文件。
"""
from __future__ import annotations

import sys
from textwrap import dedent

import pytest

from analysis import check_docs
from juejinshu.domain import archive

pytestmark = pytest.mark.domain

sys.stdout.reconfigure(encoding="utf-8")


def test_docs_and_code_are_aligned():
    assert check_docs.main() == 0


def test_it_catches_a_key_the_docs_never_mention(monkeypatch, capsys):
    """凭空多一个存档键 → 必须红，并且说清「在哪补」。"""
    monkeypatch.setattr(archive, "INI_KEYS",
                        archive.INI_KEYS + ("NothingWritesMe",), raising=True)
    assert check_docs.main() == 1
    out = capsys.readouterr().out
    assert "NothingWritesMe" in out
    assert "docs/04" in out, "修法里要点名改哪个文件"


def test_it_catches_a_step_key_the_gate_does_not_run(monkeypatch, capsys):
    """文档里写了一个门不跑的步骤键 → 必须红。

    这里改的是门那边的 `ALL_KEYS`（门多了一个键、文档没有），正是「门加了步骤忘了写文档」
    的那个方向。
    """
    from analysis import accept_v0

    monkeypatch.setattr(accept_v0, "ALL_KEYS",
                        tuple(accept_v0.ALL_KEYS) + ("ghost.step",), raising=True)
    assert check_docs.main() == 1
    out = capsys.readouterr().out
    assert "ghost.step" in out


def test_it_catches_tracked_temp_files(monkeypatch, capsys):
    """`.tmp/` 进了库 → 必须红（T4/仓库卫生）。"""
    real_run = check_docs.subprocess.run

    class Fake:
        stdout = "juejinshu/core/store.py\n.tmp/scratch.py\n"

    def fake_run(*args, **kwargs):                      # noqa: ANN002, ANN003
        return Fake()

    monkeypatch.setattr(check_docs.subprocess, "run", fake_run)
    try:
        assert check_docs.main() == 1
        assert ".tmp/" in capsys.readouterr().out
    finally:
        check_docs.subprocess.run = real_run


def test_a_gate_calling_test_without_slow_is_named():
    """调真门却没带 `slow` → 必须点名（第 11 条）。

    漏标的代价不是红，是**没有信号**：`fast` 只看 `slow`，一条 `run_gate` 就能把它从 42 s
    顶到两分钟，而所有红绿灯全绿。
    """
    source = dedent('''
        from analysis import accept_v0


        def test_runs_the_gate(tmp_path):
            accept_v0.run_gate(json_path=str(tmp_path / "x.json"))
    ''')
    called, unslow = check_docs.scan_gate_calls(source)
    assert called == ["test_runs_the_gate"]
    assert unslow == ["test_runs_the_gate"], "没带 slow 的那条必须被点名"


def test_a_gate_calling_test_with_slow_is_clean():
    """带了 `slow` 就绿；不调门的用例永远不点名（防误报）。"""
    decorated = dedent('''
        import pytest
        from analysis import accept_v0
        from analysis.accept_v0 import selfcheck


        @pytest.mark.slow
        def test_selfcheck_is_green():
            assert selfcheck() == 0


        def test_shot_failure_is_only_counted():
            gate = accept_v0.Gate(app, 20260101, "C:/fake/lib")
            gate.shot("t04-live-day")
    ''')
    called, unslow = check_docs.scan_gate_calls(decorated)
    assert called == ["test_selfcheck_is_green"], "只认真门的入口：`Gate()` / `shot()` 不算"
    assert unslow == []

    module_level = dedent('''
        import pytest
        from analysis import accept_v0 as av

        pytestmark = [pytest.mark.gate, pytest.mark.slow]


        def test_runs_the_gate():
            av.run_gate()
    ''')
    assert check_docs.scan_gate_calls(module_level) == (["test_runs_the_gate"], [])

    alias = dedent('''
        import pytest
        from analysis import accept_v0

        SLOW = pytest.mark.slow


        @SLOW
        def test_runs_the_gate():
            accept_v0.run_gate()
    ''')
    assert check_docs.scan_gate_calls(alias) == (["test_runs_the_gate"], [])

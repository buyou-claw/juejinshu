# -*- coding: utf-8 -*-
"""`analysis/check_docs.py` 的两件事：今天全绿，以及**它真的会咬人**。

这条检查存在的理由见文件头：v0 收尾时「代码跑在文档前面」犯了三次，全靠人肉评审才发现。
所以它自己也要有反证 —— 改坏一处，它必须变红并指出改哪个文件。
"""
from __future__ import annotations

import sys

import pytest

from analysis import check_docs
from juejinshu.domain import archive

sys.stdout.reconfigure(encoding="utf-8")

#: 票 05 收票之后这张表**是空的**：文档与代码一条差异都不许有。
#: （票 01 曾用它挡「文档先行、代码在后」的票 02–05 待办；那些待办都落地了，表随之清空。）
PENDING_TICKETS: tuple[str, ...] = ()


def _problems(out: str) -> list[str]:
    """从 `check_docs` 的输出里取每条差异的标签（`[NO] <label> → 修法：…`）。"""
    found = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("[NO] "):
            continue
        found.append(line[len("[NO] "):].split(" → 修法")[0])
    return found


def test_docs_and_code_are_aligned(capsys):
    """严格 0 差异：`check_docs` 退出码 0、输出里一条 `[NO]` 都没有。"""
    code = check_docs.main()
    out = capsys.readouterr().out
    problems = _problems(out)
    assert code == 0, "文档与代码对不上：%r\n%s" % (problems, out)
    assert problems == []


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

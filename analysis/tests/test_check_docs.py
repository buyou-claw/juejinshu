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

#: **文档先行、代码在后**：这几条差异属于票 02–05（存档复盘 / 删续训），票 01 收不了。
#: 这张表只允许「还有哪些红」，任何**表外**的差异都必须让上面那条断言变红；
#: 票 05 收齐后它们全绿，本表随之变空（删掉即可）。
PENDING_TICKETS = (
    "命令 archive.resume 在 docs/03 有登记",         # 05：删命令
    "控件 archive.resume 在 docs/03 有登记",         # 05：删控件
    "步骤键 archive.resume 在 docs/03 §14 有行",     # 05：门第 4 步改写
    "docs/03 §14 的 archive.snapshot 在门里存在",     # 04/05：快照判据
    "docs/03 §14 的 review.open 在门里存在",         # 02–05：复盘判据
)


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
    """要么 0 条差异（票 05 之后），要么**只剩**票 02–05 的那几条。"""
    code = check_docs.main()
    out = capsys.readouterr().out
    problems = _problems(out)
    unexpected = [item for item in problems if item not in PENDING_TICKETS]
    assert not unexpected, "出现本票范围外的文档/代码差异：%r\n%s" % (unexpected, out)
    if code == 0:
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

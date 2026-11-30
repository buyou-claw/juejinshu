# -*- coding: utf-8 -*-
"""`check_docs` 第 13 条的牙齿：批次票据的 `spec.md` 与 `issues/` 必须成对。

为什么单独立一个文件、而不是塞进 `test_check_docs.py`：那份文件整模块声明 `domain` 层
（纯口径），第 13 条判的却是**门的文档侧判据**，按 `docs/05` §4「层由行为定」属于 `gate`
层（`teeth` 车道跑 `-m "gate and not slow"`）。这里全是不起内核、不起浏览器的纯逻辑，
在 `tmp_path` 里造批次，不碰真仓库。

判据是「成对」而不是「必有」：干净 clone 没有 `.scratch/`、`.scratch/gate/` 这种运行期
目录（只有 design.md）都不许判红 —— 一条天天红的检查最后一定被人关掉；但空转也不许静默
（输出里要能读到「没扫到批次，跳过」），否则一条永远绿的检查等于没有。
"""
from __future__ import annotations

import sys

import pytest

from analysis import check_docs

pytestmark = pytest.mark.gate

sys.stdout.reconfigure(encoding="utf-8")


def _batch(root, name, *, spec=True, issues=("01-a.md",)):
    """在 `root/.scratch/<name>/` 下造一个批次：`spec` 要不要 `spec.md`，`issues` 造哪几张票。"""
    base = root / ".scratch" / name
    base.mkdir(parents=True, exist_ok=True)
    if spec:
        (base / "spec.md").write_text("# 规格\n", encoding="utf-8")
    if issues:
        (base / "issues").mkdir(exist_ok=True)
        for filename in issues:
            (base / "issues" / filename).write_text("# 票\n", encoding="utf-8")
    return base


@pytest.fixture()
def fresh_counts(monkeypatch):
    """把模块级的 `problems` / `checked` 换成本用例私有的，跑完自动换回去。"""
    monkeypatch.setattr(check_docs, "problems", [])
    monkeypatch.setattr(check_docs, "checked", 0)


# ---- 纯函数：哪算批次、哪算半套 -------------------------------------------


def test_a_whole_batch_is_clean(tmp_path):
    """本批的形状：`spec.md` + `issues/01..10` —— 认出批次、零缺口。"""
    _batch(tmp_path, "retro-2026-11-30", spec=True, issues=("01-a.md", "02-b.md"))
    batches, gaps = check_docs.scan_batches(tmp_path)
    assert batches == ["retro-2026-11-30"]
    assert gaps == []


def test_a_batch_without_a_spec_is_named(tmp_path):
    """只有票没有规格：规格写了没拆票的反面 —— 票从哪儿来的没人知道。"""
    _batch(tmp_path, "b1", spec=False, issues=("01-a.md",))
    batches, gaps = check_docs.scan_batches(tmp_path)
    assert batches == ["b1"]
    assert len(gaps) == 1
    assert ".scratch/b1/" in gaps[0], "必须指名路径"
    assert "issues/" in gaps[0] and "spec.md" in gaps[0]


def test_a_batch_without_issues_is_named(tmp_path):
    """只有规格没有票：规格写了没拆票。"""
    _batch(tmp_path, "b2", spec=True, issues=())
    batches, gaps = check_docs.scan_batches(tmp_path)
    assert batches == ["b2"]
    assert len(gaps) == 1
    assert ".scratch/b2/" in gaps[0]
    assert "spec.md" in gaps[0] and "issues/" in gaps[0]


def test_a_runtime_dir_is_not_a_batch(tmp_path):
    """`.scratch/gate/`（只有 design.md）不是批次，`.scratch/README.md` 更不是。"""
    runtime = tmp_path / ".scratch" / "gate"
    runtime.mkdir(parents=True)
    (runtime / "design.md").write_text("# 设计\n", encoding="utf-8")
    (tmp_path / ".scratch" / "README.md").write_text("# 说明\n", encoding="utf-8")
    assert check_docs.scan_batches(tmp_path) == ([], [])


def test_a_runtime_dir_next_to_a_real_batch_is_still_ignored(tmp_path):
    """运行期目录和真批次挨着时也不许误判成「缺 spec.md」。"""
    _batch(tmp_path, "b1", spec=True, issues=("01-a.md",))
    runtime = tmp_path / ".scratch" / "gate"
    runtime.mkdir(parents=True)
    (runtime / "design.md").write_text("# 设计\n", encoding="utf-8")
    batches, gaps = check_docs.scan_batches(tmp_path)
    assert batches == ["b1"]
    assert gaps == []


def test_no_scratch_at_all_is_not_a_gap(tmp_path):
    """干净 clone 没有 `.scratch/`：不是红，只是这条判据空转。"""
    assert check_docs.scan_batches(tmp_path) == ([], [])


def test_a_dir_with_neither_half_is_not_a_batch(tmp_path):
    """两个都缺的目录不是批次 ——「两个都缺」不许被读成「缺一半」（假红的主要来源）。"""
    empty = tmp_path / ".scratch" / "b3"
    empty.mkdir(parents=True)
    (empty / "notes.md").write_text("x\n", encoding="utf-8")
    assert check_docs.scan_batches(tmp_path) == ([], [])


def test_two_half_batches_are_both_named(tmp_path):
    """一半在左、一半在右：两条都点名，顺序按目录名稳定。"""
    _batch(tmp_path, "b1", spec=False, issues=("01-a.md",))
    _batch(tmp_path, "b2", spec=True, issues=())
    batches, gaps = check_docs.scan_batches(tmp_path)
    assert batches == ["b1", "b2"]
    assert len(gaps) == 2
    assert ".scratch/b1/" in gaps[0] and ".scratch/b2/" in gaps[1]


# ---- 判据接线：缺口要变成 problems，空转要留下话 --------------------------


def test_a_half_batch_becomes_a_problem_naming_path_and_fix(tmp_path, fresh_counts):
    """真造一个半套批次 → `problems` 里出现一条，路径与修法都在。"""
    _batch(tmp_path, "b1", spec=False, issues=("01-a.md",))
    check_docs.check_batches(tmp_path)
    assert len(check_docs.problems) == 1
    item = check_docs.problems[0]
    assert ".scratch/b1/" in item, "点名路径"
    assert "修法" in item, "给出改法（bad() 的固定形状）"
    assert "spec.md" in item


def test_a_whole_batch_passes_with_one_check(tmp_path, fresh_counts):
    """正常批次：零 problems，记一条通过（条数结算要能数到它）。"""
    _batch(tmp_path, "b1", spec=True, issues=("01-a.md",))
    check_docs.check_batches(tmp_path)
    assert check_docs.problems == []
    assert check_docs.checked == 1, "一个批次结算成一条检查"


def test_no_batch_is_green_and_says_it_skipped(tmp_path, fresh_counts, capsys):
    """空转不许静默：退出不算红，但输出里要能读到「没扫到批次，跳过」。"""
    check_docs.check_batches(tmp_path)
    assert check_docs.problems == []
    assert check_docs.checked == 1
    out = capsys.readouterr().out
    assert "没扫到批次" in out
    assert "跳过" in out

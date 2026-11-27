# -*- coding: utf-8 -*-
"""`analysis/bundles.py` 的目录规则（`docs/05` §6）。

这一份是 `gate` 与 `conftest` 的**共用**约定：conftest 按 `case_dir()` 建目录，gate 按
`find_case()` 回去找那个目录补 `pytest.txt`。以前它两份各写一套（gate 猜名字、conftest 拼名字），
规则一改现场就断；现在只有一份实现，这里钉住它的三条对外行为：

1. slug 稳定，且把 `::` / `.` / 路径分隔符一起吃掉 —— 否则 Windows 上建不出目录；
2. `case_dir` 与 `find_case` 是同一条规则 —— 两侧必须互相找得到；
3. `prune` 按**写入时间**判新旧，不按目录名 —— 2026-11-23 那次 soak 的现场全被按名删光，
   就是因为 `soak[1]-…` 的 `s` 排在 `ui-…` 的 `u` 前面。

纯 stdlib + `tmp_path`：不碰浏览器，不碰真报告目录（`analysis/reports/fail` 是运行期状态）。
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from analysis import bundles

pytestmark = pytest.mark.gate

NODEID = "analysis/tests/test_note_ui.py::test_clicking_the_marker_again[1]"


def _made(path: Path, mtime: float) -> Path:
    """建一个目录并把写入时间钉死：`prune` 判的就是这个数。"""
    path.mkdir(parents=True, exist_ok=True)
    os.utime(path, (mtime, mtime))
    return path


def _names(base: Path) -> list[str]:
    return sorted(path.name for path in base.iterdir() if path.is_dir())


# --------------------------------------------------------------------------- slug

def test_slug_is_stable_and_eats_the_separators():
    got = bundles.slug(NODEID)
    assert got == "test-note-ui-py-test-clicking-the-marker-again-1"
    assert got == bundles.slug(NODEID), "同一个 nodeid 两次必须同一个 slug（包名要能复现）"
    for bad in ("::", "/", "\\", ".", "[", "]", ":"):
        assert bad not in got, "slug 里留了 %r，Windows 上建不出这个目录" % bad

    long_one = bundles.slug("analysis/tests/test_x.py::test_" + "a" * 300)
    assert len(long_one) <= 60, "超长 nodeid 必须截断，不然路径撞 260 上限"
    assert bundles.slug("") == "case", "空 nodeid 也得给个能建目录的名字"


# --------------------------------------------------------------------------- 两侧互找

def test_case_dir_and_find_case_are_the_same_rule(tmp_path):
    run = tmp_path / "ui-20261124-090000"
    case = bundles.case_dir(run, 1, NODEID)
    case.mkdir(parents=True)

    assert bundles.find_case(run, NODEID) == case, "conftest 建的目录，gate 必须照着找回来"

    # 编号是 conftest 定的（`03-` 也可能是 `12-`），gate 不猜编号，只按 slug 找
    other_nodeid = "analysis/tests/test_shell_ui.py::test_home_numbers"
    other = bundles.case_dir(run, 12, other_nodeid)
    other.mkdir()
    assert bundles.find_case(run, other_nodeid) == other

    assert bundles.find_case(run, "analysis/tests/test_x.py::test_not_run") is None, (
        "没失败过的用例不许凭空找到一个目录")


# --------------------------------------------------------------------------- 滚动保留

def test_prune_keeps_the_five_newest_and_returns_the_two_oldest(tmp_path):
    base = bundles.root(tmp_path)
    made = [_made(base / ("ui-20261124-0900%02d" % index), 1_700_000_000 + index)
            for index in range(7)]

    deleted = bundles.prune(tmp_path)               # 不给 keep：默认 5

    assert deleted == made[:2], "删的必须是最旧的两份，且按顺序返回（报告里要念出来）"
    assert _names(base) == [path.name for path in made[2:]], "该留的 5 份一份都不许少"


def test_prune_keeps_everything_when_keep_is_zero(tmp_path):
    base = bundles.root(tmp_path)
    made = [_made(base / ("fast-20261124-0900%02d" % index), 1_700_000_000 + index)
            for index in range(3)]

    assert bundles.prune(tmp_path, 0) == [], "`--keep` 是 keep=0，一份都不删"
    assert bundles.prune(tmp_path, -1) == [], "负数也不许当成「全删」"
    assert _names(base) == [path.name for path in made]


def test_prune_orders_by_write_time_not_by_directory_name(tmp_path):
    """回归：2026-11-23 那一轮 soak 失败两次，`fail/` 里只多出两个空目录。

    按目录名排序删旧的，`soak[1]-…`（`s`）排在 `ui-…`（`u`）前面，刚写的现场被当成最旧的
    立刻删掉。这里把两种排序的结论故意掰开：名字小的那份**更新**。
    """
    base = bundles.root(tmp_path)
    older_by_name_newer_by_time = _made(base / "soak[1]-20261122-230812", 1_700_000_900)
    newer_by_name_older_by_time = _made(base / "ui-20261122-204921", 1_700_000_100)

    deleted = bundles.prune(tmp_path, 1)

    assert deleted == [newer_by_name_older_by_time], (
        "按目录名排序会留下 ui-…；必须按写入时间留下更新那份")
    assert older_by_name_newer_by_time.is_dir(), "刚写的 soak 包被自己删掉了（就是那个 bug）"


def test_prune_is_a_noop_before_anyone_has_failed(tmp_path):
    base = bundles.root(tmp_path)
    assert not base.is_dir()

    assert bundles.prune(tmp_path) == [], "还没有 fail/ 目录时，prune 什么都不做"
    assert not base.is_dir(), "prune 不许顺手把 report 目录建出来（绿的一步一个目录都不留）"


# --------------------------------------------------------------------------- run 目录

def test_run_dir_sits_under_the_reports_fail_directory(tmp_path):
    run = bundles.run_dir(tmp_path, "ui", when=datetime(2026, 11, 24, 9, 0, 0))

    assert run.parent == tmp_path / "analysis" / "reports" / "fail"
    assert run.parent == bundles.root(tmp_path)
    assert run.name == "ui-20261124-090000", "车道名在前、时间戳在后（给人看的顺序）"
    assert bundles.run_dir(tmp_path, "soak[1]").name.startswith("soak[1]-")

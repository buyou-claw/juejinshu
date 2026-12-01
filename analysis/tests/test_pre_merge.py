# -*- coding: utf-8 -*-
"""票 03 · 生成物恢复的**纯逻辑**（`analysis/pre_merge.py --restore-generated` 背后那份）。

现场（`retro-2026-11-30` 复盘第 4 条）：这一批四个合并撞了四次
`error: Your local changes to the following files would be overwritten by merge`。
`merge=ours` 只决定「合并时内容取谁」，决定不了「工作树脏了能不能开工」；而拒绝发生在
`pre-merge-commit` **之前**，所以恢复逻辑放在 `restore_generated()` 里，由合并那条命令
（`tools/jmerge.py`）先调它。

这里的四条判据（都不起真仓库：`run=` 换成替身，读它收到的 argv 与 output）：

1. 只碰 `analysis/reports/**` —— 送给 git 的路径永远是 `GENERATED_PATHS`，argv 里没有
   `-A` / `.` / 别的路径；
2. `--keep-dirty` 的落点 = `.tmp_dirty/reports-<stamp>/`，按相对路径保结构，路径会打出来；
3. 没有脏文件时**一次写盘都不做**，也不建 `.tmp_dirty/`（干净的树上合并不该留空壳）；
4. index 里也暂存了生成物时要先 `reset` 再 `checkout`（只 checkout 会把工作树恢复成
   **暂存版**，`git merge` 照样被挡 —— 2026-11-30 的探针实测）。

真仓库那条路（脏生成物挡住 merge → 恢复 → 一次成功）在 `test_pre_merge_git.py`。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from analysis import pre_merge

pytestmark = pytest.mark.gate

sys.stdout.reconfigure(encoding="utf-8")


class FakeGit:
    """git 替身：`status` 回给定的 `--porcelain -z` 输出，其余子命令只记账。"""

    def __init__(self, status: str = ""):
        self.status = status
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], root: Path) -> subprocess.CompletedProcess:
        self.calls.append(list(args))
        stdout = self.status if args and args[0] == "status" else ""
        return subprocess.CompletedProcess(args=["git", *args], returncode=0,
                                           stdout=stdout, stderr="")


def _dirty_row(rel: str, code: str = " M") -> str:
    """`git status --porcelain -z` 里的一条记录（NUL 分隔，不是换行）。"""
    return "%s %s\0" % (code, rel)


def test_git_env_drops_the_locator_variables(monkeypatch):
    """判据 0（纯逻辑）：仓库位置只由 `cwd` 说，环境变量说了不算。

    2026-11-30 的现场：合并钩子里 `GIT_DIR` / `GIT_INDEX_FILE` 指向真实仓库，于是
    `restore_generated(root=临时仓库)` 读到了真实仓库的一长串脏报告。这条是那次事故的牙齿。
    """
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
                "GIT_CEILING_DIRECTORIES"):
        monkeypatch.setenv(key, "X:/别处")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "无害的变量")
    env = pre_merge.git_env()

    assert [key for key in env if key in pre_merge.ENV_LOCATORS] == []
    assert env["GIT_AUTHOR_NAME"] == "无害的变量", "只剥定位变量，别的一律不动"


def test_staged_files_uses_the_same_git_env(monkeypatch):
    """`staged_files()` 的两次 git 调用也必须剥定位变量（评审 R1 §6：同一函数两套口径）。

    `_git()` 早就走 `git_env()`，`staged_files()` 却裸跑 `subprocess.run` —— 钩子里
    （`GIT_DIR` 指向真实仓库）它会读出**别人仓库**的改动面，于是「合并门该跑哪几条车道」
    按另一个仓库的改动算：要么白跑，要么该跑的没跑。
    """
    for key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
        monkeypatch.setenv(key, "X:/别处")
    seen: list[dict[str, str] | None] = []          # None = 这次调用**没传 env**（就是漏了）

    def fake_run(argv, **kwargs):
        seen.append(kwargs.get("env"))
        return subprocess.CompletedProcess(argv, 0, "analysis/gate.py\n", "")

    monkeypatch.setattr(pre_merge.subprocess, "run", fake_run)
    assert pre_merge.staged_files() == ["analysis/gate.py"]
    assert len(seen) == 1, "读到文件就不该再退成 `diff HEAD`"
    assert seen[0] is not None, "staged_files 没给子进程传 env —— 那就是漏了 git_env()"
    assert [key for key in seen[0] if key in pre_merge.ENV_LOCATORS] == [], (
        "staged_files 漏了 git_env()：%r" % sorted(seen[0]))

    seen.clear()
    monkeypatch.setattr(pre_merge.subprocess, "run",
                        lambda argv, **kwargs: (seen.append(kwargs.get("env")),
                                                subprocess.CompletedProcess(argv, 0, "", ""))[1])
    assert pre_merge.staged_files() == []
    assert len(seen) == 2, "index 空时要退成 `diff --name-only HEAD`（同样得剥环境）"
    for env in seen:
        assert env is not None and [key for key in env if key in pre_merge.ENV_LOCATORS] == [], (
            "staged_files 的兜底那条也漏了 git_env()：%r" % (sorted(env) if env else None,))


# ---------------------------------------------------------------- 解析（纯）


@pytest.mark.parametrize("raw,dirty,staged,untracked", [
    ("", [], [], []),
    (_dirty_row("analysis/reports/gate.json"), ["analysis/reports/gate.json"], [], []),
    (_dirty_row("analysis/reports/gate.json", "M "), [], ["analysis/reports/gate.json"], []),
    (_dirty_row("analysis/reports/gate.json", "MM"),
     ["analysis/reports/gate.json"], ["analysis/reports/gate.json"], []),
    (_dirty_row("analysis/reports/gate.json", " D"), ["analysis/reports/gate.json"], [], []),
    (_dirty_row("analysis/reports/new.json", "??"), [], [], ["analysis/reports/new.json"]),
])
def test_parse_status_z_splits_the_three_kinds(raw, dirty, staged, untracked):
    """X（index）与 Y（工作树）两列各归各的；`??` 单独一类（它不该被删）。"""
    assert pre_merge.parse_status_z(raw) == (dirty, staged, untracked)


def test_parse_status_z_skips_the_original_path_of_a_rename():
    """重命名后面那条「原路径」不是一条独立记录，跳错了会把原路径读成脏文件。"""
    raw = "R  analysis/reports/b.json\0analysis/reports/a.json\0"
    dirty, staged, untracked = pre_merge.parse_status_z(raw)
    assert (dirty, untracked) == ([], [])
    assert staged == ["analysis/reports/b.json"], "只有新路径算一条"


# ---------------------------------------------------------------- 只碰这一组


def test_restore_only_ever_names_the_generated_paths():
    """判据 1：argv 里只有 `analysis/reports`，没有 `-A`、没有 `.`、没有别的路径。"""
    fake = FakeGit(_dirty_row("analysis/reports/gate.json"))
    result = pre_merge.restore_generated(root=Path("."), run=fake)

    assert result.plan.paths == ("analysis/reports",)
    checkout = [call for call in fake.calls if call[0] == "checkout"]
    assert checkout == [["checkout", "--", "analysis/reports"]], checkout
    for call in fake.calls:
        assert "-A" not in call and "." not in call, "别把整棵树扫进来：%r" % (call,)
        assert call[-1] == "analysis/reports", call


def test_restore_does_not_reset_when_nothing_is_staged():
    """只有工作树脏时不该动 index（`reset` 会把别人暂存的东西撤出去）。"""
    fake = FakeGit(_dirty_row("analysis/reports/gate.json"))
    pre_merge.restore_generated(root=Path("."), run=fake)
    assert [call[0] for call in fake.calls] == ["status", "checkout"]


def test_a_staged_report_is_unstaged_before_checkout():
    """判据 4：暂存的生成物先 `reset` 再 `checkout`，顺序反了会留着暂存版。"""
    fake = FakeGit(_dirty_row("analysis/reports/gate.json", "M "))
    pre_merge.restore_generated(root=Path("."), run=fake)
    assert [call[0] for call in fake.calls] == ["status", "reset", "checkout"]
    assert fake.calls[1] == ["reset", "-q", "--", "analysis/reports"]


# ---------------------------------------------------------------- 备份落点


def test_keep_dirty_lands_under_tmp_dirty_and_says_the_path(tmp_path, capsys):
    """判据 2：被覆盖的脏副本按相对路径留在 `.tmp_dirty/reports-<stamp>/`，路径打出来。"""
    src = tmp_path / "analysis" / "reports" / "gate.json"
    src.parent.mkdir(parents=True)
    src.write_text('{"v": "DIRTY"}\n', encoding="utf-8")

    fake = FakeGit(_dirty_row("analysis/reports/gate.json"))
    result = pre_merge.restore_generated(root=tmp_path, run=fake, keep_dirty=True,
                                        stamp="20261130-231600")

    kept = tmp_path / ".tmp_dirty" / "reports-20261130-231600" / "analysis" / "reports" / "gate.json"
    assert result.plan.backup_dir == tmp_path / ".tmp_dirty" / "reports-20261130-231600"
    assert kept.is_file(), "脏副本要按相对路径留一份（贴回/对着看都要它）"
    assert kept.read_text(encoding="utf-8") == '{"v": "DIRTY"}\n'
    assert result.copied == ("analysis/reports/gate.json",)

    pre_merge.print_restore(result)
    out = capsys.readouterr().out
    assert "reports-20261130-231600" in out, "留了就要把路径打出来（否则备份没人看）"
    assert "脏副本已留" in out


def test_the_dirty_copy_is_not_kept_unless_asked(tmp_path):
    """不带 `--keep-dirty` 就不留副本：合并不是什么都要备份的场合。"""
    src = tmp_path / "analysis" / "reports" / "gate.json"
    src.parent.mkdir(parents=True)
    src.write_text("{}\n", encoding="utf-8")
    fake = FakeGit(_dirty_row("analysis/reports/gate.json"))
    result = pre_merge.restore_generated(root=tmp_path, run=fake)
    assert result.plan.backup_dir is None
    assert not (tmp_path / ".tmp_dirty").exists()


def test_a_deleted_report_is_restored_but_cannot_be_backed_up(tmp_path):
    """工作树里被删的生成物：`checkout` 会拿回来，但没有内容可留 —— 如实记下来。"""
    fake = FakeGit(_dirty_row("analysis/reports/gate.json", " D"))
    result = pre_merge.restore_generated(root=tmp_path, run=fake, keep_dirty=True,
                                        stamp="s1")
    assert result.copied == ()
    assert result.missing == ("analysis/reports/gate.json",)
    assert [call[0] for call in fake.calls] == ["status", "checkout"]


# ---------------------------------------------------------------- 干净的树


def test_clean_tree_writes_nothing_and_creates_no_directory(tmp_path):
    """判据 3：没有脏文件 → 只问一次 status，不写盘、不建 `.tmp_dirty/`。"""
    fake = FakeGit("")
    result = pre_merge.restore_generated(root=tmp_path, run=fake, keep_dirty=True)

    assert result.plan.changed is False
    assert [call[0] for call in fake.calls] == ["status"], "干净就不该调 checkout/reset"
    assert not (tmp_path / ".tmp_dirty").exists(), "干净的树上合并不该留下空目录"
    assert list(tmp_path.iterdir()) == []


def test_untracked_reports_are_reported_not_deleted(tmp_path):
    """未跟踪的新报告（设备环刚出的那一份）不在恢复范围：只提一句，不删。"""
    fake = FakeGit(_dirty_row("analysis/reports/tablet-device.json", "??"))
    result = pre_merge.restore_generated(root=tmp_path, run=fake)
    assert result.plan.untracked == ("analysis/reports/tablet-device.json",)
    assert result.plan.changed is False
    assert [call[0] for call in fake.calls] == ["status"]


def test_dry_run_decides_without_writing(tmp_path, capsys):
    fake = FakeGit(_dirty_row("analysis/reports/gate.json"))
    result = pre_merge.restore_generated(root=tmp_path, run=fake, keep_dirty=True,
                                        dry_run=True)
    assert result.plan.changed is True and result.dry_run is True
    assert [call[0] for call in fake.calls] == ["status"], "--dry-run 不写盘"
    assert not (tmp_path / ".tmp_dirty").exists()
    pre_merge.print_restore(result)
    out = capsys.readouterr().out
    assert "--dry-run" in out and "reports-" in out


# ---------------------------------------------------------------- 失败分类


def test_git_failure_is_env_not_a_red_product(tmp_path):
    """git 自己失败了 → `GitError`，CLI 退 2（环境），不要伪装成「合并红了」。"""

    def boom(args, root):                        # noqa: ANN001, ANN202
        return subprocess.CompletedProcess(args=["git", *args], returncode=128,
                                           stdout="", stderr="fatal: not a git repository")

    with pytest.raises(pre_merge.GitError):
        pre_merge.restore_generated(root=tmp_path, run=boom)


def test_restore_cli_says_2_when_git_fails(tmp_path, monkeypatch, capsys):
    """`--restore-generated` 的壳：git 挂了退 2，并说清是哪条命令（不静默当成功）。"""
    monkeypatch.setattr(pre_merge, "_default_run",
                        lambda args, root: subprocess.CompletedProcess(
                            args=["git", *args], returncode=128, stdout="",
                            stderr="fatal: not a git repository"))
    assert pre_merge.main(["--restore-generated"]) == 2
    assert "git status" in capsys.readouterr().out


def test_restore_cli_is_green_on_a_clean_tree(monkeypatch, capsys):
    """CLI 干净树上退 0（`tools/jmerge.py` 靠这个退出码决定要不要合并）。"""
    monkeypatch.setattr(pre_merge, "_default_run",
                        lambda args, root: subprocess.CompletedProcess(
                            args=["git", *args], returncode=0, stdout="", stderr=""))
    assert pre_merge.main(["--restore-generated"]) == 0
    assert "生成物干净" in capsys.readouterr().out

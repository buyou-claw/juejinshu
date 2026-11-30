# -*- coding: utf-8 -*-
"""票 03 · 真仓库那一条：脏生成物挡住合并，恢复之后**一次成功**。

`test_pre_merge.py` 用替身钉「决定」；这里钉「git 自己的判决」—— 票 03 的现场就是它的
原话：`error: Your local changes to the following files would be overwritten by merge`。
替身替不出这句话，所以在 `tmp_path` 里起一个一次性仓库（两条提交 + 一条合并），把
「挡」与「通了」都真跑一遍。

四条判据：

1. 脏的 `analysis/reports/gate.json` 让 `git merge` 退 1 且点名它（**复现**）；
2. `restore_generated()` 之后同一条 merge 退出 0，并且被合并方的内容不丢（样例文件在）；
3. 别的本地改动一个字节不动（`notes.txt` / 未跟踪文件）；
4. index 里暂存过的生成物也能治好（只 `checkout` 治不了，见探针）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from analysis import pre_merge

pytestmark = pytest.mark.gate

sys.stdout.reconfigure(encoding="utf-8")

#: 一次性仓库的每条命令都钉住身份与「不跑任何钩子」：那台机器上的 `core.hooksPath`
#: 是**本仓库**的本地配置，但别指望机器上别的模板/全局配置不跟进来。
BASE = ["-c", "user.name=ticket03", "-c", "user.email=ticket03@example.invalid",
        "-c", "core.hooksPath=.no-hooks", "-c", "commit.gpgsign=false"]


def child_env() -> dict[str, str]:
    """子进程的环境：**剥掉外面那套 `GIT_*`**。

    这条不是洁癖，是这张票里唯一真咬到人的坑：`.githooks/*` 里的钩子跑本用例时，git 会给钩子
    导出 `GIT_DIR` / `GIT_INDEX_FILE=.git/index` / `GIT_PREFIX=` 等。继承下来之后 `git init`
    会**把外层仓库当成目标**，于是 `git add -A` / `git commit -m base` / `git checkout -b incoming`
    全都打在真实工作树上 —— 2026-11-30 实测：一次提交钩子把 `ticket/r03-generated-files` 推到了一个
    `base` 提交、把 `main` 也带走了，工作树里还多出临时仓库的文件。

    同一个坑 `test_gate_plan.py::test_changed_reads_untracked_files` 在 2026-11-28 踩过一次
    （"第一次真提交变成了 `ca2e821 init`"）。两处都靠同一招：把 `GIT_*` 从子进程环境里剔掉。
    """
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _raw(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *BASE, *args], cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=child_env())


def _state(root: Path) -> str:
    """红的时候把现场摊开（不然只有一句「nothing to commit」，查不动）。"""
    if not root.exists():
        return "仓库目录不存在：%s" % root
    top = _raw(root, "rev-parse", "--show-toplevel").stdout.strip()
    head = _raw(root, "rev-parse", "--verify", "-q", "HEAD").stdout.strip()
    log = _raw(root, "log", "--oneline", "-3").stdout.strip()
    status = _raw(root, "status", "--porcelain").stdout.strip()
    files = sorted(p.name for p in root.iterdir())
    return ("目录=%s | toplevel=%r | HEAD=%r | log=%r | status=%r | 顶层条目=%r | %s"
            % (root, top, head, log, status, files,
               "GIT_*=" + repr(sorted(k for k in os.environ if k.upper().startswith("GIT_")))))


def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    done = _raw(root, *args)
    if check and done.returncode != 0:
        raise AssertionError("git %s 失败（exit=%d）：%s\n  现场：%s"
                             % (" ".join(args), done.returncode,
                                (done.stdout or "") + (done.stderr or ""), _state(root)))
    return done


def _report(root: Path) -> Path:
    return root / "analysis" / "reports" / "gate.json"


def _repo(tmp_path: Path) -> Path:
    """base 上有一份生成物；`incoming` 上改了它并加一个新文件（= 要并进来的那条分支）。"""
    root = tmp_path / "repo"
    shutil.rmtree(root, ignore_errors=True)      # 同一个 `tmp_path` 被复用时要真的从零开始
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    # 闸门：`init` 之后、任何写操作之前，先证明这个仓库**就是**临时目录里那个。
    # 少了这一句，`GIT_*` 一旦漏进子进程（见 `child_env`），后面的 `add -A` / `commit` /
    # `checkout -b` 会静悄悄打在真实工作树上 —— 2026-11-30 真的发生过一次。
    top = Path(git(root, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
    assert top == root.resolve(), ("`git init` 打到了别的仓库（%s ≠ %s）：GIT_* 没剥干净，"
                                   "停在这里，别让下一句 add/commit 打在外层工作树上"
                                   % (top, root.resolve()))
    _report(root).parent.mkdir(parents=True)
    _report(root).write_text('{"v": "A"}\n', encoding="utf-8")
    (root / "notes.txt").write_text("keep me\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")

    git(root, "checkout", "-q", "-b", "incoming")
    _report(root).write_text('{"v": "B"}\n', encoding="utf-8")
    (root / "incoming.txt").write_text("from incoming\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "incoming")
    git(root, "checkout", "-q", "main")
    return root


def _merge(root: Path, message: str = "merge: 03 生成物不再挡住合并") -> subprocess.CompletedProcess:
    return git(root, "merge", "-m", message, "incoming", check=False)


# ---------------------------------------------------------------- 0 事故的唯一入口


def test_child_env_drops_the_outer_git_variables(monkeypatch):
    """判据 0：外层 `GIT_*` 一个都不许漏进一次性仓库（2026-11-30 那次事故的唯一入口）。

    这条用例是上面 `_repo` 那句 `show-toplevel` 闸门的牙齿：谁把过滤拿掉，这里先红，
    不必等到某个提交钩子里把真实工作树改坏。留下的两个是**我们自己显式设的**（机器级配置
    不进、提示不进），而不是从外面继承的定位变量。
    """
    monkeypatch.setenv("GIT_DIR", str(Path.cwd() / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", ".git/index")
    monkeypatch.setenv("GIT_WORK_TREE", str(Path.cwd()))
    env = child_env()

    ours = {"GIT_CONFIG_NOSYSTEM", "GIT_TERMINAL_PROMPT"}
    leaked = sorted(key for key in env if key.upper().startswith("GIT_") and key not in ours)
    assert leaked == [], "这些漏进去了：%r" % leaked
    for key in ours:
        assert env[key], "我们自己设的那两个要在（%s）" % key


def test_restore_ignores_the_callers_git_dir(tmp_path, monkeypatch):
    """判据 5：外层 `GIT_DIR` / `GIT_INDEX_FILE` 不许把恢复打到别的仓库上。

    2026-11-30 的现场：合并钩子里 `GIT_DIR` 指向真实仓库，`restore_generated(root=临时仓库)`
    于是读到**真实仓库**的一长串脏报告，用例红在一句莫名其妙的话上（"脏 20 多份"）。
    恢复的仓库位置只认 `root`，不认环境。
    """
    root = _repo(tmp_path)
    _report(root).write_text('{"v": "DIRTY"}\n', encoding="utf-8")
    monkeypatch.setenv("GIT_DIR", str(Path.cwd() / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", ".git/index")

    result = pre_merge.restore_generated(root=root)
    assert result.plan.dirty == ("analysis/reports/gate.json",), "读到的必须是临时仓库那一份"
    assert _report(root).read_text(encoding="utf-8") == '{"v": "A"}\n'


# ---------------------------------------------------------------- 1 挡


def test_dirty_report_blocks_the_merge_before_any_hook(tmp_path):
    """判据 1：复现票 03 那句话 —— 拒绝发生在 git 自己那里，钩子还没被叫到。"""
    root = _repo(tmp_path)
    _report(root).write_text('{"v": "DIRTY"}\n', encoding="utf-8")

    blocked = _merge(root)
    text = (blocked.stdout or "") + (blocked.stderr or "")
    assert blocked.returncode != 0
    assert "would be overwritten" in text, "这就是票 03 的现场：%r" % text
    assert "analysis/reports/gate.json" in text, "要点名是哪一份生成物"


# ---------------------------------------------------------------- 2 通了


def test_restore_then_merge_succeeds_and_keeps_the_incoming_side(tmp_path):
    """判据 2：恢复之后同一条 merge 退出 0，被合并方的文件与内容都在。"""
    root = _repo(tmp_path)
    _report(root).write_text('{"v": "DIRTY"}\n', encoding="utf-8")
    assert _merge(root).returncode != 0, "前置：先被挡住"

    result = pre_merge.restore_generated(root=root)
    assert result.plan.dirty == ("analysis/reports/gate.json",)
    assert _report(root).read_text(encoding="utf-8") == '{"v": "A"}\n', "工作树回到 HEAD"

    merged = _merge(root)
    assert merged.returncode == 0, (merged.stdout or "") + (merged.stderr or "")
    assert (root / "incoming.txt").read_text(encoding="utf-8") == "from incoming\n"
    assert _report(root).read_text(encoding="utf-8") == '{"v": "B"}\n', "合并取的是被合并方那份"


# ---------------------------------------------------------------- 3 别的不动


def test_restore_leaves_every_other_local_change_alone(tmp_path):
    """判据 3：只碰 `analysis/reports/**`。别人的半成品、未跟踪文件都不动。"""
    root = _repo(tmp_path)
    _report(root).write_text('{"v": "DIRTY"}\n', encoding="utf-8")
    (root / "notes.txt").write_text("我的本地改动\n", encoding="utf-8")
    (root / "scratch_patch.py").write_text("x = 1\n", encoding="utf-8")

    pre_merge.restore_generated(root=root)

    assert (root / "notes.txt").read_text(encoding="utf-8") == "我的本地改动\n"
    assert (root / "scratch_patch.py").read_text(encoding="utf-8") == "x = 1\n"
    assert _report(root).read_text(encoding="utf-8") == '{"v": "A"}\n'


# ---------------------------------------------------------------- 4 暂存过


def test_a_staged_report_is_cured_too(tmp_path):
    """判据 4：`git add` 过的生成物 —— 只 `checkout --` 治不好（探针实测），要 `reset`。"""
    root = _repo(tmp_path)
    _report(root).write_text('{"v": "DIRTY"}\n', encoding="utf-8")
    git(root, "add", "--", "analysis/reports")

    result = pre_merge.restore_generated(root=root)
    assert result.plan.staged == ("analysis/reports/gate.json",)
    assert git(root, "status", "--porcelain").stdout.strip() == "", "index 与工作树都该干净"
    assert _report(root).read_text(encoding="utf-8") == '{"v": "A"}\n'
    assert _merge(root).returncode == 0


# ---------------------------------------------------------------- keep-dirty


def test_keep_dirty_keeps_the_copy_that_was_overwritten(tmp_path, capsys):
    """`--keep-dirty`：被覆盖的脏副本按相对路径留一份，路径被打出来（备份要有人看）。"""
    root = _repo(tmp_path)
    _report(root).write_text('{"v": "DIRTY"}\n', encoding="utf-8")

    result = pre_merge.restore_generated(root=root, keep_dirty=True, stamp="selftest")
    kept = root / ".tmp_dirty" / "reports-selftest" / "analysis" / "reports" / "gate.json"
    assert kept.read_text(encoding="utf-8") == '{"v": "DIRTY"}\n'

    pre_merge.print_restore(result)
    assert "reports-selftest" in capsys.readouterr().out


def test_a_clean_tree_gets_no_backup_directory(tmp_path):
    """干净的树上合并（`--keep-dirty` 也一样）：不建 `.tmp_dirty/`，工作树不动。"""
    root = _repo(tmp_path)
    result = pre_merge.restore_generated(root=root, keep_dirty=True)
    assert result.plan.changed is False
    assert not (root / ".tmp_dirty").exists()
    assert git(root, "status", "--porcelain").stdout.strip() == ""

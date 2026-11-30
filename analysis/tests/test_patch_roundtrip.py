# -*- coding: utf-8 -*-
"""补丁往返（`tools/patch_roundtrip.py`，票 10）的判据：编码口径 + 一次**真**的往返。

这一票的事故是「`git diff -- x.py > .tmp\\x.patch` 在 PowerShell 5.1 上写出 UTF-16，`git apply` 读不了，
而那时改动已经被 `git checkout --` 撤掉」。所以判据分两段：

* **口径**（纯函数）：UTF-16 的三种形态都得认出来（BOM 两种、无 BOM 的）、整篇 CRLF 与「只有内容行
  带 CR's」必须分开处理、补丁里点名的文件要认得准（删除的那种 `+++ /dev/null` 也算）；
* **往返**（真 git，`tmp_path` 里一个一次性仓库）：`export` → 撤 → `apply` 之后文件回到导出时的样子；
  UTF-16 的补丁在**动工作树之前**就被挡掉（退 2），`--check-only` 一个字节都不写。

真 git 那几条自己设 `GIT_CONFIG_GLOBAL=/dev/null`：本机全局配置里有 `core.autocrlf`，
测试要的是「换行口径由这个工具决定」，不是「由这台机器的全局配置决定」。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools import patch_roundtrip as rt

pytestmark = pytest.mark.gate

ROOT = Path(__file__).resolve().parents[2]
UTF8_PATCH = (
    "diff --git a/a.txt b/a.txt\n"
    "--- a/a.txt\n"
    "+++ b/a.txt\n"
    "@@ -1 +1,2 @@\n"
    " one\n"
    "+two\n"
)


# --------------------------------------------------------------------- 工具（一次性仓库）

def _git_env() -> dict[str, str]:
    """给测试用的 git 环境：**摘掉 `GIT_*` 这一族**（从钩子里跑时会带着调用者仓库的 `GIT_DIR`），
    再把全局/系统配置关掉 —— 这几条一次性仓库的换行口径要由用例自己决定。"""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def _git(cwd: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git"] + list(args), cwd=str(cwd), input=stdin, env=_git_env(),
                          capture_output=True, timeout=60)


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    """一个一次性 git 仓库 + 干净的 git 配置（不受本机 `core.autocrlf` 影响）。"""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path / "repo"
    repo.mkdir()
    assert _git(repo, "init").returncode == 0
    _git(repo, "config", "core.autocrlf", "false")
    target = repo / "a.txt"
    target.write_bytes(b"one\n")
    assert _git(repo, "add", "a.txt").returncode == 0
    return repo, target


# --------------------------------------------------------------------- 1 UTF-16 的三种形态

def test_ps_written_patch_is_recognised_by_its_bom():
    """PowerShell 5.1 的 `>` 写出来的就是这一种：`FF FE` + 每行 CRLF。"""
    data = UTF8_PATCH.encode("utf-16")            # 带 BOM 的 UTF-16LE
    assert data.startswith(b"\xff\xfe")
    reason = rt.looks_utf16(data)
    assert reason is not None and "BOM" in reason and "16LE" in reason


def test_utf16_without_bom_is_recognised_by_the_nul_bytes():
    """没有 BOM 的 UTF-16 也得挡：靠「前几 KB 里成片的 0x00」这条兜底。"""
    data = UTF8_PATCH.encode("utf-16-le")
    assert not data.startswith(b"\xff\xfe")
    reason = rt.looks_utf16(data)
    assert reason is not None and "0x00" in reason


def test_an_ordinary_utf8_patch_is_not_mistaken_for_utf16():
    assert rt.looks_utf16(UTF8_PATCH.encode("utf-8")) is None
    assert rt.looks_utf16(b"") is None
    assert rt.looks_utf16("+++ b/中文.md\n".encode("utf-8")) is None


def test_decode_refuses_utf16_before_it_touches_anything_and_names_the_fix():
    with pytest.raises(rt.EnvProblem) as caught:
        rt.decode_patch(UTF8_PATCH.encode("utf-16"))
    message = str(caught.value)
    assert "UTF-16" in message and "Out-File -Encoding utf8" in message
    assert "git diff --output" in message


def test_decode_refuses_bytes_that_are_neither_utf8_nor_utf16():
    with pytest.raises(rt.EnvProblem) as caught:
        rt.decode_patch(b"diff --git a/x b/x\n\x80\x81\n")
    assert "不是 UTF-8" in str(caught.value)


# --------------------------------------------------------------------- 2 换行口径

def test_a_lf_patch_is_left_alone():
    data = UTF8_PATCH.encode("utf-8")
    normalised, mode = rt.normalise_patch(data)
    assert normalised == data and "LF" in mode and "原样" in mode


def test_a_utf8_bom_from_out_file_is_stripped():
    """PS 5.1 的 `Out-File -Encoding utf8` 写的是 UTF-8 **带 BOM**；`git apply` 不剥它。"""
    data = rt.UTF8_BOM + UTF8_PATCH.encode("utf-8")
    normalised, mode = rt.normalise_patch(data)
    assert normalised == UTF8_PATCH.encode("utf-8")
    assert "BOM" in mode
    assert rt.decode_patch(data) == UTF8_PATCH        # 文本里也不留 `\ufeff`


def test_a_whole_crlf_patch_is_flattened_to_lf():
    """PS 写的那种：连 `diff --git` / `---` / `@@` 这些信封行都以 CRLF 结尾 —— 整篇去掉 `\\r`。"""
    data = UTF8_PATCH.replace("\n", "\r\n").encode("utf-8")
    normalised, mode = rt.normalise_patch(data)
    assert normalised == UTF8_PATCH.encode("utf-8")
    assert "CRLF" in mode and "LF" in mode


def test_a_patch_whose_only_content_lines_end_with_cr_is_left_alone():
    """真·CRLF 文件的补丁：信封行仍是 LF、只有内容行带 `\\r` —— 动了就把文件内容改坏。"""
    data = ("diff --git a/win.txt b/win.txt\n"
            "--- a/win.txt\n"
            "+++ b/win.txt\n"
            "@@ -1 +1,2 @@\n"
            " one\r\n"
            "+two\r\n").encode("utf-8")
    normalised, mode = rt.normalise_patch(data)
    assert normalised == data
    assert "混合" in mode


# --------------------------------------------------------------------- 3 补丁里点名的文件

DIFF_WITH_THREE = """\
diff --git a/tools/x.py b/tools/x.py
--- a/tools/x.py
+++ b/tools/x.py
@@ -1,2 +1,3 @@
 one
+two
 three
diff --git a/new.py b/new.py
new file mode 100644
--- /dev/null
+++ b/new.py
@@ -0,0 +1 @@
+print(1)
diff --git a/gone.py b/gone.py
deleted file mode 100644
--- a/gone.py
+++ /dev/null
@@ -1 +0,0 @@
-print(2)
diff --git "a/中 文.md" "b/中 文.md"
--- "a/中 文.md"
+++ "b/中 文.md"
@@ -1 +1 @@
-a
+b
"""


def test_touched_paths_covers_modify_add_delete_and_quoted_names():
    assert rt.touched_paths(DIFF_WITH_THREE) == \
        ["tools/x.py", "new.py", "gone.py", "中 文.md"]


def test_patch_stats_counts_content_lines_not_the_headers():
    stats = rt.patch_stats(DIFF_WITH_THREE)
    assert stats == {"files": 4, "added": 3, "removed": 2}


# --------------------------------------------------------------------- 4 命令行

def test_export_requires_an_output_and_apply_requires_a_patch():
    with pytest.raises(rt.UsageError):
        rt.parse_args(["export"])
    with pytest.raises(rt.UsageError):
        rt.parse_args(["apply"])
    with pytest.raises(rt.UsageError):
        rt.parse_args(["--nope"])
    with pytest.raises(rt.UsageError):
        rt.parse_args([])


def test_paths_repeat_and_check_only_is_parsed():
    opts = rt.parse_args(["export", "--out", "p.patch", "--path", "tools/a.py",
                          "--path", "AGENTS.md", "--repo", "."])
    assert (opts.command, opts.out) == ("export", "p.patch")
    assert opts.paths == ["tools/a.py", "AGENTS.md"] and opts.repo == "."
    applied = rt.parse_args(["apply", "p.patch", "--check-only"])
    assert applied.command == "apply" and applied.patch == "p.patch" and applied.check_only


def test_help_names_the_two_compliant_ways_to_export(capsys):
    assert rt.main(["--help"]) == 0
    printed = capsys.readouterr().out
    assert "git diff --output" in printed and "Out-File -Encoding utf8" in printed
    assert "patch_roundtrip.py export" in printed and "apply" in printed


def test_main_without_a_subcommand_exits_2_with_the_usage_prefix(capsys):
    assert rt.main([]) == rt.EXIT_ENV == 2
    assert "[用法]" in capsys.readouterr().out


def test_a_plain_directory_is_not_a_repository(tmp_path):
    with pytest.raises(rt.EnvProblem):
        rt.repo_root(str(tmp_path))
    with pytest.raises(rt.EnvProblem):
        rt.repo_root(str(tmp_path / "没有这个目录"))


def test_default_patch_lands_under_the_tmp_prefix():
    path = rt.default_patch(stamp="20260101-000000")
    assert path == ROOT / ".tmp_x" / "20260101-000000.patch"
    assert ".tmp" in str(path)


# --------------------------------------------------------------------- 5 真往返（export → 撤 → apply）

def test_export_then_revert_then_apply_brings_the_change_back(sandbox, tmp_path, capsys):
    """票面前半段的机械证明：导出的补丁能把「撤掉的那几行」原样贴回来。"""
    repo, target = sandbox
    target.write_bytes(b"one\ntwo\n")                     # 工作树比索引多一行
    patch = tmp_path / "p.patch"
    assert rt.main(["export", "--out", str(patch), "--repo", str(repo)]) == 0
    exported = patch.read_bytes()
    assert exported.startswith(b"diff --git")
    assert not exported.startswith(b"\xff\xfe")           # 不是 UTF-16
    assert b"\r\n" not in exported                        # 换行是 LF（git 自己写的）
    assert rt.touched_paths(exported.decode("utf-8")) == ["a.txt"]
    assert "+two" in exported.decode("utf-8")
    printed = capsys.readouterr().out
    assert "git checkout -- a.txt" in printed             # 撤改动的命令由工具给出

    assert _git(repo, "checkout", "--", "a.txt").returncode == 0
    assert target.read_bytes() == b"one\n"                # 撤回到索引那一份

    assert rt.main(["apply", str(patch), "--repo", str(repo)]) == 0
    assert target.read_bytes() == b"one\ntwo\n"           # 贴回来了
    assert "git apply --check 通过" in capsys.readouterr().out


def test_apply_refuses_a_utf16_patch_and_leaves_the_worktree_alone(sandbox, tmp_path, capsys):
    """事故那一刻的机械防线：坏补丁在 `git apply` 之前就被挡掉，工作树一个字节都不动。"""
    repo, target = sandbox
    target.write_bytes(b"one\ntwo\n")
    patch = tmp_path / "p.patch"
    assert rt.main(["export", "--out", str(patch), "--repo", str(repo)]) == 0
    bad = tmp_path / "ps.patch"
    bad.write_bytes(patch.read_bytes().replace(b"\n", b"\r\n").decode("utf-8").encode("utf-16"))
    assert _git(repo, "checkout", "--", "a.txt").returncode == 0

    assert rt.main(["apply", str(bad), "--repo", str(repo)]) == rt.EXIT_ENV == 2
    printed = capsys.readouterr().out
    assert "[环境]" in printed and "UTF-16" in printed
    assert target.read_bytes() == b"one\n"                # 没被贴、也没被改


def test_check_only_proves_the_patch_fits_without_touching_anything(sandbox, tmp_path, capsys):
    repo, target = sandbox
    target.write_bytes(b"one\ntwo\n")
    patch = tmp_path / "p.patch"
    assert rt.main(["export", "--out", str(patch), "--repo", str(repo)]) == 0
    assert _git(repo, "checkout", "--", "a.txt").returncode == 0
    before = target.read_bytes()

    assert rt.main(["apply", str(patch), "--check-only", "--repo", str(repo)]) == 0
    assert target.read_bytes() == before
    assert "--check-only" in capsys.readouterr().out


def test_inherited_git_dir_does_not_hijack_the_target_repository(sandbox, monkeypatch):
    """从 git 钩子里被调用时，环境里带着调用者的 `GIT_DIR` / `GIT_INDEX_FILE`。

    不摘掉它们，`--repo <别的目录>` 会被钉回调用者的仓库（实测：临时仓库里 `git apply` 报
    `error: tools/probe_device.py: No such file or directory`，读的其实是本仓库的索引）。
    """
    repo, _target = sandbox
    monkeypatch.setenv("GIT_DIR", str(ROOT / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(ROOT / ".git" / "index"))
    monkeypatch.setenv("GIT_WORK_TREE", str(ROOT))
    assert rt.repo_root(str(repo)) == repo


def test_export_with_nothing_to_say_exits_1_and_leaves_no_patch(sandbox, tmp_path, capsys):
    repo, _target = sandbox
    patch = tmp_path / "empty.patch"
    assert rt.main(["export", "--out", str(patch), "--repo", str(repo)]) == rt.EXIT_BAD_PATCH == 1
    assert not patch.exists()                            # 空补丁只会误导下一个人
    assert "没有可导出的改动" in capsys.readouterr().out


def test_apply_accepts_the_out_file_repair_of_a_ps_written_patch(sandbox, tmp_path, capsys):
    """修法②真的能贴回：`Out-File -Encoding utf8` 转出来的那份带 BOM，本工具剥掉后照样打得上。"""
    repo, target = sandbox
    target.write_bytes(b"one\ntwo\n")
    patch = tmp_path / "p.patch"
    assert rt.main(["export", "--out", str(patch), "--repo", str(repo)]) == 0
    assert _git(repo, "checkout", "--", "a.txt").returncode == 0
    repaired = tmp_path / "repaired.patch"
    repaired.write_bytes(rt.UTF8_BOM + patch.read_text(encoding="utf-8").encode("utf-8"))

    assert rt.main(["apply", str(repaired), "--repo", str(repo)]) == 0
    assert target.read_bytes() == b"one\ntwo\n"
    assert "BOM" in capsys.readouterr().out


def test_apply_refuses_a_patch_that_does_not_fit(sandbox, tmp_path, capsys):
    repo, target = sandbox
    target.write_bytes(b"one\ntwo\n")
    patch = tmp_path / "p.patch"
    assert rt.main(["export", "--out", str(patch), "--repo", str(repo)]) == 0
    assert _git(repo, "checkout", "--", "a.txt").returncode == 0
    target.write_bytes(b"something else\n")              # 工作树已经被别人改了

    assert rt.main(["apply", str(patch), "--repo", str(repo)]) == rt.EXIT_BAD_PATCH == 1
    printed = capsys.readouterr().out
    assert "[没成]" in printed and "打不上" in printed
    assert target.read_bytes() == b"something else\n"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

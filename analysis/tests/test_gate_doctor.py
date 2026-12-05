# -*- coding: utf-8 -*-
"""`gate.py --lane doctor` 的五条体检（票 02）+ 钩子解释器的护栏。

体检的四件事：解释器版本与 `.python-version` 一致、依赖齐（pytest / websockets / numpy）、
`core.hooksPath` 指向 `.githooks`、资源库四跳能找到。这里全是**纯逻辑**：
外部世界（版本 / 能 import 的包 / hooksPath / 库探测）都能注入，所以用例不起子进程、
也不依赖本机装了什么 —— 判据要能在任何一棵工作树、任何一台机器上跑。

为什么不写「跑一次 `--lane doctor` 必须绿」：`core.hooksPath` 是**机器本地配置**，
新 clone 上本来就没有；把「本机的配置」写成断言，等于让门在别人的机器上红。

口径见 `docs/05-测试框架.md` §2/§3。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from analysis import gate

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- 解释器版本

@pytest.mark.parametrize("actual,pin,ok", [
    ("3.12.14", "3.12", True),        # `.python-version` 只写次版本是常规写法
    ("3.12.0", "3.12", True),
    ("3.12.14", "3.12.14", True),
    ("3.14.0", "3.12", False),        # 本机 PATH 上那个：钩子曾经就这么跑门
    ("3.1.14", "3.12", False),        # 按「段」比，不是按字符串前缀（3.1 ≠ 3.12）
    ("3.120.1", "3.12", False),
    ("3.12.14", "", False),           # 仓库没有 pin：说不上「一致」
    ("", "3.12", False),
])
def test_python_version_matches(actual, pin, ok):
    assert gate.python_version_matches(actual, pin) is ok


# --------------------------------------------------------------------------- 依赖

def test_pyproject_declares_the_three_deps_the_gate_needs():
    """票 02 的回归点：`numpy` 不在 `pyproject.toml` 里时，干净 venv 跑 `--lane fast` 是 96 条假红。

    `test_indicators_v1` 要 import v1 的 `yifei_clone.indicators`，那一句 `import numpy as np`
    就是唯一缺口（scipy 是 try/except 的可选）。这条读的是**仓库里写的那份**清单，
    不是「我这台机器装了什么」——「本机有、仓库没写」正是干净环境必红的原因。
    """
    declared = gate.declared_dist_names((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert set(gate.DOCTOR_DEPS) <= set(declared), (
        "pyproject.toml 少了 %s" % sorted(set(gate.DOCTOR_DEPS) - set(declared)))
    assert gate.DOCTOR_DEPS == ("pytest", "websockets", "numpy")


def test_declared_dist_names_reads_specifiers_extras_and_markers():
    text = (
        "[project]\n"
        'dependencies = ["numpy>=2.0", "pytest ; python_version >= \'3.12\'",\n'
        '                "websockets[test]==12.*", "Typing_Extensions"]\n'
    )
    assert gate.declared_dist_names(text) == ("numpy", "pytest", "websockets",
                                              "typing-extensions")


def test_declared_dist_names_survives_broken_toml():
    assert gate.declared_dist_names("this is not toml [[[") == ()


def test_missing_modules_is_the_set_difference():
    assert gate.missing_modules(("pytest", "numpy"), ("pytest",)) == ("numpy",)
    assert gate.missing_modules(("pytest",), ("numpy", "pytest")) == ()


# --------------------------------------------------------------------------- hooksPath

@pytest.mark.parametrize("raw,ok", [
    (".githooks", True),                                  # 相对路径：按仓库根解析
    (".githooks/", True),
    ("{root}/.githooks", True),                           # 绝对路径：这是本仓库那一份
    (None, False),                                        # 没配：等于没有提交门
    ("", False),
    (".git/hooks", False),                                # 默认目录：装没装钩子看不出来，等于没装
    ("hooks", False),
    ("{tmp}/other-repo/.githooks", False),                # 别的仓库的 .githooks：评审 §8 的假绿
    ("{root}/.git/hooks", False),
])
def test_hooks_path_matches(raw, ok, tmp_path):
    """判据是**绝对路径相等**（评审 R1 §8）：只比末段 `.githooks` 时，指到别人仓库那份也绿。"""
    root = tmp_path / "repo"
    (root / ".githooks").mkdir(parents=True)
    (tmp_path / "other-repo" / ".githooks").mkdir(parents=True)
    if raw is not None:
        raw = raw.format(root=str(root).replace("\\", "/"), tmp=str(tmp_path).replace("\\", "/"))
    assert gate.hooks_path_matches(raw, root) is ok


def test_hooks_path_matches_reads_relative_to_the_repo_not_the_cwd(tmp_path):
    """相对路径按**仓库根**解析（git 的口径）；绝对路径则必须指向**这个**仓库。

    后半句是评审 R1 §8 的正题：`A/.githooks` 的绝对路径拿 `B` 当仓库根时必须是红。
    """
    root = tmp_path / "repo"
    (root / ".githooks").mkdir(parents=True)
    other = tmp_path / "another"
    (other / ".githooks").mkdir(parents=True)
    assert gate.hooks_path_matches(".githooks", root) is True
    assert gate.hooks_path_matches(str(root / ".githooks"), root) is True
    assert gate.hooks_path_matches(str(root / ".githooks"), other) is False


# --------------------------------------------------------------------------- 资源库四跳

def test_resource_lib_hops_are_the_gate_four(monkeypatch, tmp_path):
    """四跳 = **门**的那份（`accept_v0.resolve_resource_lib`），不是产品那份。

    产品那四跳（`core.paths.resource_lib_candidates()`：YF → JJS → `<data_root>` → 仓库旁）
    **没有** v1 主 clone，所以 `python -m juejinshu` 首屏会说「找不到行情资源库」（AGENTS T2）；
    体检问的是「门能不能跑」，所以跟门走。测试钉的是顺序与标签，不是路径本身。
    """
    monkeypatch.setenv("YF_RESOURCE_LIB", str(tmp_path / "yf"))
    monkeypatch.setenv("JJS_RESOURCE_LIB", str(tmp_path / "jjs"))
    monkeypatch.setenv("JJS_V1_ROOT", str(tmp_path / "v1"))

    hops = gate.resource_lib_hops(root=tmp_path / "repo")
    assert [label for label, _path in hops] == list(gate.LIB_HOPS)
    assert [path for _label, path in hops] == [
        tmp_path / "yf",
        tmp_path / "jjs",
        tmp_path / "v1" / "resource_lib",
        tmp_path / "repo" / "resource_lib",
    ]
    assert gate.LIB_V1_DEFAULT and gate.LIB_HOPS[2] == "v1 主 clone"


def test_resource_lib_hops_drop_the_env_hops_that_are_not_set(monkeypatch, tmp_path):
    for name in ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB", "JJS_V1_ROOT"):
        monkeypatch.delenv(name, raising=False)
    hops = gate.resource_lib_hops(root=tmp_path / "repo")
    assert [label for label, _path in hops] == [gate.LIB_HOPS[2], gate.LIB_HOPS[3]]
    assert hops[0][1] == Path(gate.LIB_V1_DEFAULT) / "resource_lib"


def test_first_usable_lib_takes_the_first_hop_that_answers(tmp_path):
    hops = (("A", tmp_path / "a"), ("B", tmp_path / "b"), ("C", tmp_path / "c"))
    answering = {tmp_path / "b", tmp_path / "c"}
    assert gate.first_usable_lib(hops, lambda path: path in answering) == ("B", tmp_path / "b")
    assert gate.first_usable_lib(hops, lambda path: False) is None


def test_lib_usable_needs_a_non_empty_dir(tmp_path):
    """空目录不算（`resource_lib` 建了没填时，门不许当成「有库」）。"""
    assert gate.lib_usable(tmp_path / "nope") is False
    assert gate.lib_usable(tmp_path) is False
    (tmp_path / "coverage.db").write_text("x", encoding="utf-8")
    assert gate.lib_usable(tmp_path) is True


# --------------------------------------------------------------------------- 五条体检

def _fake_root(tmp_path: Path, *, pin: str = "3.12", deps: str | None = None) -> Path:
    """造一棵「像仓库」的小树：只要 `.python-version` 与 `pyproject.toml` 两件。"""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".python-version").write_text(pin + "\n", encoding="utf-8")
    wanted = deps if deps is not None else (
        '["pytest>=8.0", "websockets>=12.0", "numpy>=2.0"]')
    (root / "pyproject.toml").write_text(
        '[project]\nname = "x"\ndependencies = %s\n' % wanted, encoding="utf-8")
    return root


def test_doctor_all_green_when_everything_is_there(tmp_path):
    root = _fake_root(tmp_path)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "coverage.db").write_text("x", encoding="utf-8")
    checks = gate.doctor_checks(root, env={"YF_RESOURCE_LIB": str(lib)}, version=(3, 12, 14),
                               available=gate.DOCTOR_DEPS, hooks_path=".githooks",
                               resolve=lambda: lib)
    assert [item.name for item in checks] == ["解释器版本", "依赖声明", "依赖可 import",
                                             "core.hooksPath", "资源库四跳"]
    assert all(item.ok for item in checks), [item for item in checks if not item.ok]
    assert gate.doctor_exit(checks) == 0


def test_doctor_names_each_missing_piece_and_exits_2(tmp_path):
    """每一条不通过都要说清「缺什么 + 怎么补」，退出码 2（环境，不是产品红）。"""
    root = _fake_root(tmp_path, pin="3.13", deps='["pytest>=8.0"]')
    checks = gate.doctor_checks(root, env={}, version=(3, 12, 14), available=("pytest",),
                                hooks_path="", usable=lambda path: False,
                                resolve=lambda: None)
    bad = {item.name: item.detail for item in checks if not item.ok}
    assert set(bad) == {"解释器版本", "依赖声明", "依赖可 import", "core.hooksPath",
                        "资源库四跳"}, bad
    assert "3.13" in bad["解释器版本"] and "3.12.14" in bad["解释器版本"]
    assert "numpy" in bad["依赖声明"] and "websockets" in bad["依赖声明"]
    assert "numpy" in bad["依赖可 import"] and "websockets" in bad["依赖可 import"]
    assert "core.hooksPath .githooks" in bad["core.hooksPath"]
    assert "YF_RESOURCE_LIB" in bad["资源库四跳"]
    for name, detail in bad.items():
        assert detail.strip(), "%s 的说明是空的" % name
    assert gate.doctor_exit(checks) == 2


def test_doctor_reports_the_hop_that_hit(tmp_path):
    root = _fake_root(tmp_path)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "coverage.db").write_text("x", encoding="utf-8")
    checks = gate.doctor_checks(root, env={"JJS_RESOURCE_LIB": str(lib)}, version=(3, 12, 14),
                               available=gate.DOCTOR_DEPS, hooks_path=".githooks",
                               resolve=lambda: lib)
    lib_check = [item for item in checks if item.name == "资源库四跳"][0]
    assert lib_check.ok and str(lib) in lib_check.detail
    assert "分叉" not in lib_check.detail, "两处解析同意时不该喊分叉"


def test_doctor_says_it_out_loud_when_the_two_resolvers_disagree(tmp_path):
    """体检自己那份四跳与门那份一旦分叉，要把这句话说出来（假绿比缺失更糟）。"""
    root = _fake_root(tmp_path)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "coverage.db").write_text("x", encoding="utf-8")
    other = tmp_path / "another-lib"
    checks = gate.doctor_checks(root, env={"YF_RESOURCE_LIB": str(lib)}, version=(3, 12, 14),
                               available=gate.DOCTOR_DEPS, hooks_path=".githooks",
                               resolve=lambda: other)
    lib_check = [item for item in checks if item.name == "资源库四跳"][0]
    assert lib_check.ok, "门那份找到就算找到"
    assert "分叉" in lib_check.detail and str(other) in lib_check.detail


# --------------------------------------------------------------------------- 钩子护栏（运行时）
#
# 2026-12-01 评审（§6）：这一段原来是**对着源码文本**判红绿 —— `text.index()` 比解析顺序、
# `"exit 2" in text`、扫文本找裸 `python`。那种判据的毛病是双向的：把注释里的一句话改掉就红，
# 把实现改成「先试 `.venv` 再试 `$JJS_PYTHON`」却照样绿。现在全部真跑：
#
# * `_python.sh --print`（票 R1 新增的只打印模式）在三种环境里各跑一次；
# * 三条钩子各跑一次：解释器给一个**记录器**，钩子必须通过 `$JJS_PY` 调它（记下 argv）；
#   再给一个**指错的** `$JJS_PYTHON`，三条都必须退 2 —— 那正是「绝不退回系统 python」的判据。

#: 只在测试里用的记录器：被当成解释器调用时把 argv 逐行写进 `$JJS_RECORD`。
#: 带 shebang 是必须的：MSYS 的 `access(X_OK)` 认 shebang，不认 `chmod +x`（2026-12-01 实测）。
RECORDER = "#!/bin/sh\nprintf '%s\\n' \"$@\" >> \"$JJS_RECORD\"\n"


def _hook_sh() -> Path:
    """跑钩子的 POSIX `sh`：git 自带的那个（本机 PATH 上只有 WSL 的 bash，不是它）。

    找不到就跳过 —— 钩子是 sh 脚本，这台机器上真要有人提交，git 一定会带 sh 来跑它们。
    """
    found = shutil.which("sh")
    if found and "System32" not in found:
        return Path(found)
    candidates: list[Path] = []
    try:
        done = subprocess.run(["git", "--exec-path"], capture_output=True, text=True,
                              timeout=20, encoding="utf-8", errors="replace")
        exec_path = Path((done.stdout or "").strip())
        candidates += [exec_path.parents[2] / "usr" / "bin" / "sh.exe",   # <git>/mingw64/libexec/git-core
                       exec_path.parents[1] / "bin" / "sh.exe"]
    except Exception:                                        # noqa: BLE001
        pass
    git = shutil.which("git")
    if git:
        candidates.append(Path(git).resolve().parent.parent / "usr" / "bin" / "sh.exe")
    for path in candidates:
        if path.is_file():
            return path
    pytest.skip("这台机器上没有可用的 POSIX sh（钩子是 sh 脚本）", allow_module_level=True)


SH = _hook_sh()


def _sh(argv: list[str], *, cwd: Path, extra_env: dict[str, str] | None = None):
    """跑一次 `sh <argv…>`：环境剥掉 `GIT_*` / `JJS_*`，PATH 补上 sh 自己的目录。

    剥 `GIT_*` 是因为这些用例会在提交钩子里被跑（外层 git 会导出 `GIT_DIR` 等）；
    补 PATH 是因为 `_python.sh` 的兜底分支用 `dirname` / `cat`，而它们住在 git 的 `/usr/bin`，
    钩子被 git 调起时天然在 PATH 上、被我们用 Windows 路径调起时不在。
    """
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("GIT_", "JJS_"))}
    env.update(extra_env or {})
    # PATH 一定要带上 sh 自己的目录（`dirname` / `cat` 住在那儿），`extra_env` 给的 PATH 也一样。
    env["PATH"] = str(SH.parent) + os.pathsep + env.get("PATH", "")
    return subprocess.run([str(SH), *argv], cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, env=env)


def _helper() -> Path:
    return ROOT / ".githooks" / "_python.sh"


def test_helper_print_mode_prints_the_explicit_override():
    """`$JJS_PYTHON` 指对了：打印它本身（第一条跳，优先级最高）。"""
    done = _sh([str(_helper()), "--print"], cwd=ROOT,
               extra_env={"JJS_PYTHON": sys.executable})
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == sys.executable


def test_helper_print_mode_prefers_the_tree_venv_over_path_python(tmp_path):
    """树内有 `.venv` 时打印树内那个 —— 即使 PATH 上还站着一个别的 `python`。"""
    root = tmp_path / "repo"
    venv = root / ".venv" / "Scripts"
    venv.mkdir(parents=True)
    (root / ".githooks").mkdir()
    shutil.copy2(_helper(), root / ".githooks" / "_python.sh")
    shutil.copy2(sys.executable, venv / "python.exe")      # 真 · 可执行（空文件过不了 `[ -x ]`）
    (root / ".python-version").write_text("3.12\n", encoding="utf-8")

    decoy = root / "decoy-bin"
    decoy.mkdir()
    (decoy / "python").write_text(RECORDER, encoding="utf-8")   # PATH 上的诱饵

    done = _sh([str(root / ".githooks" / "_python.sh"), "--print"], cwd=root,
               extra_env={"PATH": str(decoy) + os.pathsep + os.environ.get("PATH", "")})
    assert done.returncode == 0, done.stderr
    out = done.stdout.strip()
    assert out.endswith(".venv/Scripts/python.exe"), out
    assert "decoy-bin" not in out, "退回了 PATH 上的 python（树内优先被改过）：%r" % out


def test_helper_print_mode_exits_2_and_says_how_to_install(tmp_path):
    """都没有：退 **2**，stderr 说清怎么装（`uv sync` / `$JJS_PYTHON`），stdout 一个字都不给。"""
    root = tmp_path / "bare"
    (root / ".githooks").mkdir(parents=True)
    shutil.copy2(_helper(), root / ".githooks" / "_python.sh")   # 只有钩子的副本
    (root / ".python-version").write_text("3.12\n", encoding="utf-8")

    done = _sh([str(root / ".githooks" / "_python.sh"), "--print"], cwd=root)
    assert done.returncode == 2, (done.stdout, done.stderr)
    assert done.stdout.strip() == "", "解析不到时不许往 stdout 打一个假的解释器"
    assert "uv sync" in done.stderr and "JJS_PYTHON" in done.stderr, done.stderr
    assert "3.12" in done.stderr, "要说清仓库 pin 的是哪个版本"


HOOKS = ("pre-commit", "commit-msg", "pre-merge-commit")


def _hook_argv(hook: str, root: Path) -> list[str]:
    """跑这条钩子的 argv。`commit-msg` 要一个提交信息文件（第一行是合法前缀）。"""
    argv = [str(root / ".githooks" / hook)]
    if hook == "commit-msg":
        message = root / ".tmp_msg"
        message.write_text("99: 用例跑的提交信息\n", encoding="utf-8")
        argv.append(str(message))
    return argv


@pytest.mark.parametrize("hook", HOOKS)
def test_every_hook_refuses_to_run_without_the_repo_interpreter(hook, tmp_path):
    """三条钩子对「解释器在哪」必须给同一个答案：指错了 → 退 2，不静默往下跑。

    这就是原来那句「扫文本找裸 `python`」的运行时版本：真写了裸 `python` 的话，这里会
    拿系统解释器跑起来（本机是 3.14）而不是退 2。
    """
    done = _sh(_hook_argv(hook, ROOT), cwd=ROOT,
               extra_env={"JJS_PYTHON": str(tmp_path / "nowhere" / "python.exe")})
    assert done.returncode == 2, (done.stdout, done.stderr)
    assert "JJS_PYTHON" in done.stderr and ".venv" in done.stderr, done.stderr
    assert "_python.sh" in done.stderr, "要说清是哪个文件在解析解释器：%s" % done.stderr


@pytest.mark.parametrize("hook,scripts", [
    # 票 08 起 `pre-commit` 先问分类器（`hook_gate.py`：暂存路径 NUL 分隔读入），再跑门。
    # 两个脚本都必须经 `$JJS_PY`——记录器只看得到「解释器那一格被它占住了」的那几次调用。
    ("pre-commit", ("analysis/hook_gate.py", "analysis/gate.py")),
    ("pre-merge-commit", ("analysis/pre_merge.py",)),
])
def test_every_hook_gets_its_interpreter_from_the_helper(hook, scripts, tmp_path):
    """解释器由 `.githooks/_python.sh` 给：钩子真跑，`$JJS_PY` 必须是我们放进去的记录器。

    记录器记下的每一行是一个 argv 元素：解释器那一格被记录器占住了，说明钩子调的是
    `"$JJS_PY"`，不是裸 `python`（裸 `python` 会把真门跑起来，记录器一个字都收不到）。
    """
    recorder = tmp_path / "recorder.sh"
    recorder.write_text(RECORDER, encoding="utf-8")
    record = tmp_path / "record.txt"

    done = _sh(_hook_argv(hook, ROOT), cwd=ROOT,
               extra_env={"JJS_PYTHON": str(recorder), "JJS_RECORD": str(record)})
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert record.is_file(), "钩子没通过 $JJS_PY 调任何东西（裸 python？）\n%s" % done.stdout
    lines = record.read_text(encoding="utf-8").splitlines()
    assert lines and lines[0] == scripts[0], lines
    for script in scripts:
        assert script in lines, "钩子没调 %s：%s" % (script, lines)


def test_commit_msg_runs_no_python_at_all(tmp_path):
    """`commit-msg` 只读第一行：给个合法前缀直接放行，一次子进程都不起（记录器收不到东西）。"""
    recorder = tmp_path / "recorder.sh"
    recorder.write_text(RECORDER, encoding="utf-8")
    record = tmp_path / "record.txt"

    done = _sh(_hook_argv("commit-msg", ROOT), cwd=ROOT,
               extra_env={"JJS_PYTHON": str(recorder), "JJS_RECORD": str(record)})
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert not record.exists(), "commit-msg 不该起 python（也不该起 $JJS_PY）"


def test_doctor_reds_when_the_lib_is_found_but_the_env_var_is_missing(tmp_path):
    """库能找到 ≠ 门里的**子进程**能找到（2026-12-01 `--lane full` 的那次红）。

    `analysis/tests/conftest.py` 在 `YF_RESOURCE_LIB` 没设时会从 `v1_golden.LIB_PATH` 桥接一份
    —— 那只对 **pytest 进程**生效。`--lane e2e` / `journey` / `full` 起的是子进程（`accept_v0.py`、
    `journey.py`），它们只看环境变量。于是体检五条全绿、而 `full` 红在 4 步 + 6 skipped。

    判据：解析到库、但两个环境变量都没设 → 第 5 条**红**，并把要敲的那条命令给出来。
    """
    root = _fake_root(tmp_path)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "coverage.db").write_text("x", encoding="utf-8")
    checks = gate.doctor_checks(root, env={}, version=(3, 12, 14), available=gate.DOCTOR_DEPS,
                                hooks_path=".githooks", resolve=lambda: lib)
    last = checks[-1]
    assert last.name == "资源库四跳"
    assert last.ok is False, last.detail
    assert "YF_RESOURCE_LIB" in last.detail and str(lib) in last.detail
    assert "子进程" in last.detail
    assert gate.doctor_exit(checks) == 2

    # 设了环境变量就是绿（同一条解析，只是「子进程也能看见」）
    ok_checks = gate.doctor_checks(root, env={"YF_RESOURCE_LIB": str(lib)}, version=(3, 12, 14),
                                   available=gate.DOCTOR_DEPS, hooks_path=".githooks",
                                   resolve=lambda: lib)
    assert ok_checks[-1].ok is True
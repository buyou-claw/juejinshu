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
    (".githooks", True),
    (".githooks/", True),
    ("E:\\ai_project\\juejinshu-wt\\t02\\.githooks", True),
    ("/home/u/repo/.githooks", True),
    (None, False),
    ("", False),
    (".git/hooks", False),            # 默认目录：装没装钩子看不出来，等于没装
    ("hooks", False),
])
def test_hooks_path_matches(raw, ok):
    assert gate.hooks_path_matches(raw) is ok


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


# --------------------------------------------------------------------------- 钩子护栏

def test_every_hook_resolves_the_interpreter_through_the_helper():
    """票 02 的护栏：三条钩子里的解释器只能来自 `.githooks/_python.sh`。

    判据是文本不是执行：把裸 `python analysis/...` 写回钩子，本机就会拿 3.14 去跑门 ——
    那一类事故的症状不是「找不到 python」，而是「红得莫名其妙」（本机 PATH 是 3.14）。
    """
    hooks = [path for path in sorted((ROOT / ".githooks").iterdir())
             if path.is_file() and path.name != "_python.sh"]
    assert {path.name for path in hooks} >= {"pre-commit", "commit-msg", "pre-merge-commit"}
    for path in hooks:
        text = path.read_text(encoding="utf-8")
        assert "_python.sh" in text, "%s 没走 `.githooks/_python.sh`（票 02）" % path.name
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            assert not stripped.startswith(("python ", "python3 ")), (
                "%s 里又写了裸 python：%r" % (path.name, stripped))


def test_helper_resolution_order_and_no_system_python_fallback():
    """解析顺序：`$JJS_PYTHON` → 树内 `.venv/Scripts` → 树内 `.venv/bin`，然后退出 2。"""
    text = (ROOT / ".githooks" / "_python.sh").read_text(encoding="utf-8")
    positions = [text.index(token) for token in
                 ("${JJS_PYTHON:-}", ".venv/Scripts/python.exe", ".venv/bin/python")]
    assert positions == sorted(positions), "解析顺序被改过（$JJS_PYTHON 必须最先）"
    assert "exit 2" in text, "解析不到时要退出 2，不是静默往下跑"
    assert "JJS_PY=python" not in text.replace(" ", ""), "不许退回系统解释器"
    assert "uv sync" in text, "退出前要说清怎么装（uv sync）"

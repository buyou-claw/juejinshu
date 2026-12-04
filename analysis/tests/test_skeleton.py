"""骨架契约：`docs/03` §2 的模块都在、版本号对、依赖方向单向。

这条测试是「包骨架」这张票的判据：少一个模块红，多一条反向 import 也红。
"""
from __future__ import annotations

import ast
import importlib
import pathlib

import pytest

pytestmark = pytest.mark.domain

ROOT = pathlib.Path(__file__).resolve().parents[2]
PKG = ROOT / "juejinshu"

EXPECTED_MODULES = [
    "juejinshu",
    "juejinshu.__main__",
    "juejinshu.core",
    "juejinshu.core.errors",
    "juejinshu.core.state",
    "juejinshu.core.config",
    "juejinshu.core.store",
    "juejinshu.core.theme",
    "juejinshu.core.ids",
    "juejinshu.core.paths",
    "juejinshu.domain",
    "juejinshu.domain.trading",
    "juejinshu.domain.session",
    "juejinshu.domain.statistics",
    "juejinshu.domain.indicators",
    "juejinshu.domain.periods",
    "juejinshu.domain.blind",
    "juejinshu.domain.archive",
    "juejinshu.domain.csvio",
    "juejinshu.domain.settlement",
    "juejinshu.data",
    "juejinshu.data.calendar",
    "juejinshu.data.resource",
    "juejinshu.data.pack",
    "juejinshu.data.filepack",
    "juejinshu.kernel",
    "juejinshu.kernel.server",
    "juejinshu.kernel.api",
    "juejinshu.kernel.bridge",
    "juejinshu.kernel.providers",
    "juejinshu.kernel.providers.home",
    "juejinshu.kernel.providers.live",
    "juejinshu.kernel.providers.settle",
    "juejinshu.kernel.providers.settings",
    "juejinshu.kernel.providers.tools",
]


@pytest.mark.parametrize("name", EXPECTED_MODULES)
def test_module_imports(name):
    importlib.import_module(name)


def test_version_is_1_0_0():
    """对外发布号是 1.0.0（内部代号 v2 不是版本号）。

    这里**允许**出现产品版本的字面量，而且是全仓库唯一一处：它是「这一版发的是 1.0.0」
    的发布断言。四处引用（健康检查 / 快照 / 关于页 / `--version`）不写死数字，
    它们与真值的同步机制由 `test_version_single_truth.py` 验。
    """
    import juejinshu

    assert juejinshu.__version__ == "1.0.0"
    assert juejinshu.version() == juejinshu.__version__


# ---- 依赖方向（docs/03 §2）：ui → kernel → domain → core/data ----
# ui 是 HTML/JS，Python 侧没有 ui 包；这里只卡 Python 的四个层。

ALLOWED = {
    "core": {"core"},
    "data": {"core", "data"},
    "domain": {"core", "data", "domain"},
    "kernel": {"core", "data", "domain", "kernel"},
}


def _layers_imported(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parts = path.relative_to(PKG).with_suffix("").parts
    pkg = ("juejinshu",) + parts[:-1]
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bits = alias.name.split(".")
                if bits[:1] == ["juejinshu"] and len(bits) > 1:
                    out.add(bits[1])
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = list(pkg)
                # level=1 指当前包，level=2 指上一层；与 importlib 的语义一致
                trim = node.level - 1
                if trim:
                    base = base[:-trim] if trim <= len(base) else []
                if node.module:
                    base.extend(node.module.split("."))
                if base[:1] == ["juejinshu"] and len(base) > 1:
                    out.add(base[1])
            elif node.module:
                bits = node.module.split(".")
                if bits[:1] == ["juejinshu"] and len(bits) > 1:
                    out.add(bits[1])
    return out


def test_import_direction_is_one_way():
    violations = []
    for path in sorted(PKG.rglob("*.py")):
        layer = path.relative_to(PKG).parts[0] if len(path.relative_to(PKG).parts) > 1 else ""
        if layer not in ALLOWED:
            continue
        imported = _layers_imported(path)
        illegal = {x for x in imported if x in ALLOWED and x not in ALLOWED[layer]}
        illegal |= imported & {"ui"}
        if illegal:
            violations.append(f"{path.relative_to(ROOT)} -> {sorted(illegal)}")
    assert violations == [], "依赖方向反了：\n" + "\n".join(violations)

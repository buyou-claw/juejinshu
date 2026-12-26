# -*- coding: utf-8 -*-
"""静态语法守卫：用 `node --check` 扫 `juejinshu/ui/*.js`（快车道，秒级拦语法错）。"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.kernel

ROOT = Path(__file__).resolve().parents[2]
UI_DIR = ROOT / "juejinshu" / "ui"


def test_ui_javascript_files_pass_node_syntax_check():
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机未安装 node，跳过 JS 语法检查")
    scripts = sorted(UI_DIR.glob("*.js"))
    assert scripts, f"{UI_DIR} 下没有找到 JS 文件"
    for path in scripts:
        done = subprocess.run([node, "--check", str(path)],
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=15)
        assert done.returncode == 0, f"{path.name} 语法检查失败：\n{done.stderr or done.stdout}"

# -*- coding: utf-8 -*-
"""两份**生成物脚本**的落盘路径（评审 A7）：忙等重试 + 把「写不动」与「缺库」分开。

现场：`tools/pool_build.py` 与 `tools/smoke_build.py` 各自手写了一遍
`tmp.write_text(...) + os.replace(...)`，**没有**照 `core/store.write_json_atomic` 那套忙等
重试（`AGENTS.md` T6）。更糟的是归错类：两个脚本的帮助都写着「退出码 2 = 找不到资源库
（或库不可用）」，于是一次 `WinError 5 拒绝访问`（目标文件正被杀软/索引器/门禁读着）
会被报成「资源库不可用」，下一个人照着去查库。目标正是 `cache\\pool.json` /
`cache\\smoke.json`，最容易撞上共享冲突的那两个位置。

判据（4 条，全部能跑）：

1. `store.write_text_atomic` 撞上 `WinError 5` 会退避重试，最终写成；
2. 一直占用（重试用完）就抛，不吞；
3. `pool_build.py` 写不动 → 退 **3**（不是 2），缺库 → 退 **2**；
4. `smoke_build.py` 写不动 → 退 **3**，读不到 `pool.json` → 退 **2**。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

from juejinshu.core import store

pytestmark = pytest.mark.gate

ROOT = Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding="utf-8")


def _load(tool: str):
    """按文件路径把 `tools/<tool>.py` 当模块装进来（`tools/` 不是包，但脚本里会自己塞 ROOT）。"""
    path = ROOT / "tools" / (tool + ".py")
    spec = importlib.util.spec_from_file_location("jjs_tools_" + tool, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _busy(src, dst):
    """Windows 上「目标文件正被别人开着」那一下：`WinError 5 拒绝访问`。"""
    raise PermissionError(13, "拒绝访问", str(dst))


# ---------------------------------------------------------------- 1/2 落盘本身


def test_write_text_atomic_retries_past_a_busy_target(tmp_path):
    """前两次「被占用」，第三次成功：内容对、临时文件不留下。"""
    target = tmp_path / "cache" / "pool.json"
    calls = {"n": 0}
    real = os.replace

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] <= 2:
            _busy(src, dst)
        return real(src, dst)

    original = store.os.replace
    store.os.replace = flaky
    try:
        store.write_text_atomic(target, '{\n "codes": []\n}\n')
    finally:
        store.os.replace = original

    assert calls["n"] == 3, "应当重试到成功为止（实际 %d 次）" % calls["n"]
    assert target.read_text(encoding="utf-8") == '{\n "codes": []\n}\n'
    assert not target.with_name("pool.json.tmp").exists(), "临时文件不该留下"


def test_write_text_atomic_gives_up_after_the_retries(tmp_path, monkeypatch):
    """一直被占用就抛出去（调用方才有机会把它归成「写不动」，而不是默默成功）。"""
    monkeypatch.setattr(store.os, "replace", _busy)
    with pytest.raises(PermissionError):
        store.write_text_atomic(tmp_path / "smoke.json", "{}\n")


# ---------------------------------------------------------------- 3/4 退出码分类


def _pool_build(tmp_path, monkeypatch):
    tool = _load("pool_build")
    monkeypatch.setattr(tool, "_find_lib", lambda explicit: _FakeLib())
    monkeypatch.setattr(tool.pool, "build_pool",
                        lambda lib: {"built_at": "", "latest_trade_day": 20260227,
                                     "codes": [{"code": "sh600000", "name": "浦发银行",
                                                "minute": [19991230, 20260227],
                                                "daily": [19991230, 20260227]}],
                                     "excluded": []})
    return tool


class _FakeLib:
    """够 `_report()` 用（只读 `.path`）。"""

    path = "（替身资源库）"


def test_pool_build_says_3_when_the_file_will_not_be_replaced(tmp_path, monkeypatch):
    tool = _pool_build(tmp_path, monkeypatch)
    monkeypatch.setattr(tool, "write_text_atomic", _busy)
    out = tmp_path / "cache" / "pool.json"
    code = tool.main(["--out", str(out), "--lib", str(tmp_path)])
    assert code == tool.EXIT_WRITE == 3, "写不动要退 3（退 2 会把人引去查资源库）"


def test_pool_build_still_says_2_when_the_library_is_missing(tmp_path, monkeypatch, capsys):
    tool = _load("pool_build")
    monkeypatch.setattr(tool, "_find_lib", lambda explicit: None)
    code = tool.main(["--lib", str(tmp_path / "没有这个目录")])
    assert code == 2, "缺库才是 2"
    text = capsys.readouterr().out
    assert "coverage.db" in text, "缺库的判据要写在提示里（没有 coverage.db）"
    assert "写不动" not in text


def test_smoke_build_says_3_when_the_file_will_not_be_replaced(tmp_path, monkeypatch):
    tool = _load("smoke_build")
    monkeypatch.setattr(tool, "write_text_atomic", _busy)
    source = tmp_path / "pool.json"
    source.write_text('{"codes": [{"code": "sh600000"}]}', encoding="utf-8")
    code = tool.main(["--pool", str(source), "--out", str(tmp_path / "cache" / "smoke.json")])
    assert code == tool.EXIT_WRITE == 3, "写不动要退 3"


def test_smoke_build_says_2_when_the_pool_is_missing(tmp_path, capsys):
    tool = _load("smoke_build")
    code = tool.main(["--pool", str(tmp_path / "没有 pool.json")])
    assert code == 2, "读不到池子才是 2"
    assert "pool_build" in capsys.readouterr().out, "要指回生成池子那一步"

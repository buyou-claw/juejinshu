# -*- coding: utf-8 -*-
"""`store.write_json_atomic` 在 Windows 上的忙等重试（评审复跑时抓到的那条）。

现场：门每 50 ms 读一次 `theme.json`，而 `os.replace` 要求目标文件此刻没人开着 ——
Windows 上这会给 `WinError 5 拒绝访问`，于是「调色没落盘」。真实用户那边同样的事由
杀软扫描/索引器造成，所以修在**产品**这一侧：替换失败就退避重试，别把偶发的共享冲突
当成永久失败。
"""
from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from juejinshu.core import store

pytestmark = pytest.mark.kernel

sys.stdout.reconfigure(encoding="utf-8")


def test_replace_retries_while_the_target_is_open(tmp_path):
    """目标被打开着 → 前两次替换抛 `WinError 5`，第三次成功，内容正确。"""
    target = tmp_path / "theme.json"
    target.write_text('{"old": 1}', encoding="utf-8")
    calls = {"n": 0}
    real = os.replace

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(13, "拒绝访问", str(dst))
        return real(src, dst)

    real_replace = store.os.replace
    store.os.replace = flaky
    try:
        store.write_json_atomic(target, {"day": {"accent": "#123456"}})
    finally:
        store.os.replace = real_replace

    assert calls["n"] == 3, "应当重试到成功为止"
    assert "#123456" in target.read_text(encoding="utf-8")
    assert not (tmp_path / "theme.json.tmp").exists(), "临时文件不该留下"


def test_replace_gives_up_on_a_real_permission_error(tmp_path, monkeypatch):
    """一直拒绝（真的没权限）就抛出去 —— 不能把错误吞掉。"""
    target = tmp_path / "theme.json"

    def always(src, dst):
        raise PermissionError(13, "拒绝访问", str(dst))

    monkeypatch.setattr(store.os, "replace", always)
    with pytest.raises(PermissionError):
        store.write_json_atomic(target, {"a": 1})


def test_concurrent_writes_to_same_target_do_not_collide(tmp_path):
    """多线程并发写同一个 JSON（如快切配置项）：不撞同一个 `.tmp` 导致 `WinError 2`。"""
    target = tmp_path / "config.json"
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda i: store.write_json_atomic(target, {"seq": i}), range(40)))
    assert isinstance(store.read_json(target)["seq"], int)
    assert list(tmp_path.glob("*.tmp")) == []

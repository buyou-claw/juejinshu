# -*- coding: utf-8 -*-
"""票 06 · APK 内嵌内核的启动器（`android/app/src/main/python/jjsboot.py`）。

判据只有一条**外部可观察**的缝：`jjsboot.start(root, ui_dir, pack_path)` 返回端口，
从这个端口上取 `/`、`/api/health`、`/api/snapshot` 得到的东西，与容器要的三件事一致 ——

1. **端口由内核挑**（`127.0.0.1:0` → 实际端口回给调用方）。写死端口是 P3a 的形态
   （`adb reverse` 那条路，缺省 9866），自足形态不许再有一条固定端口；
2. **界面来自传进来的目录**（APK 里解出来的那份），不是包里的 `juejinshu/ui`；
3. **数据源说的是容器给的那个包**：给了包 → `data.source == "pack"`；没给 → `"none"`
   并且落到 05 的空态（`data.ready === false`），起不来才是错。

另外两条容器判据：根目录落在传进来的 `root` 下（存档/设置/日志都在里面；快照里
`home.records_dir` 是它派生出来的）、起不来时给**一句话**（Java 拿它贴错误页）。

`jjsboot.py` 不进 `juejinshu/`（它是容器的入口，跟 `MainActivity` 一起放在
`android/app/src/main/python/`），所以这里按文件加载，不 `sys.path.insert` 那个目录 ——
那个目录里还有 Gradle 生成的 `juejinshu/` 副本，插进来会挡住仓库里的真身。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BOOT_PY = ROOT / "android" / "app" / "src" / "main" / "python" / "jjsboot.py"

pytestmark = pytest.mark.kernel


def _jjsboot():
    """按文件加载启动器（不去污染 `sys.path`；见模块文档）。"""
    spec = importlib.util.spec_from_file_location("jjsboot", BOOT_PY)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _ui(tmp_path: Path) -> Path:
    """一份「解出来的界面」：只要 index.html（内核按目录读静态文件）。"""
    ui = tmp_path / "ui"
    ui.mkdir(parents=True, exist_ok=True)
    (ui / "index.html").write_text(
        "<!doctype html><meta charset='utf-8'><body>"
        "<button data-id='train.start'>开始训练</button></body>", encoding="utf-8")
    return ui


def _get(port: int, path: str) -> tuple[int, bytes]:
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 headers={"Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.read()


def _snapshot(port: int) -> dict:
    status, raw = _get(port, "/api/snapshot")
    assert status == 200
    return json.loads(raw.decode("utf-8"))


def _wait_ready(port: int, timeout: float = 20.0) -> dict:
    """包摘要的探测在后台线程里跑（`home._probe`）：等到 `data.ready` 为真。"""
    deadline = time.time() + timeout
    snap = _snapshot(port)
    while time.time() < deadline:
        snap = _snapshot(port)
        if snap.get("data", {}).get("ready"):
            return snap
        time.sleep(0.2)
    return snap


@pytest.fixture
def booted(tmp_path):
    boot = _jjsboot()
    root = tmp_path / "jjs-root"
    port = boot.start(root, _ui(tmp_path), None)
    try:
        yield boot, port, root
    finally:
        boot.stop()


# ---------------------------------------------------------------- 1 端口与界面

def test_the_kernel_picks_the_port_and_serves_the_extracted_ui(booted):
    """端口是内核挑的；`/` 回的是传进来的那份界面（不是包里另一份）。"""
    _boot, port, _root = booted
    assert isinstance(port, int) and 0 < port < 65536
    status, body = _get(port, "/")
    assert status == 200
    assert b"data-id='train.start'" in body, body[:200]
    status, body = _get(port, "/api/health")
    assert status == 200 and json.loads(body)["ok"] is True


def test_two_boots_do_not_share_a_port(tmp_path):
    """不许写死：同进程同时起两个，端口必须不同（P3a 的 9866 是 `adb reverse` 那条路用的）。"""
    boot = _jjsboot()
    a, b = tmp_path / "a", tmp_path / "b"
    try:
        first = boot.start(a / "jjs-root", _ui(a), None)
        second = boot.start(b / "jjs-root", _ui(b), None)
        assert first != second, "两次起内核落在同一个端口上（像写死的）"
        assert 9866 not in (first, second), "端口还是 P3a 那个固定值"
        assert _get(first, "/api/health")[0] == 200
        assert _get(second, "/api/health")[0] == 200
    finally:
        boot.stop()


# ---------------------------------------------------------------- 2 数据源

def test_without_a_pack_it_is_the_empty_state_not_a_crash(tmp_path, monkeypatch):
    """没包 = 05 的空态（首页照常、`data.ready === false`），不是起不来。

    **开发机上要先把库藏起来**：`YF_RESOURCE_LIB` 在那台机器上是有的，不藏的话内核会
    走目录模式（`data.source == "directory"`），测的就不是「平板上没装数据」这一档了。
    私有目录里的 `resource_lib` 本来就落在 `tmp_path` 下，天然不存在。
    """
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    boot = _jjsboot()
    port = boot.start(tmp_path / "jjs-root", _ui(tmp_path), None)
    try:
        snap = _snapshot(port)
        data = snap["data"]
        assert data["source"] == "none", data
        assert data["ready"] is False
        assert data["pack_path"] is None
        assert data["error"]["title"] == "还没有行情数据", data["error"]
        assert snap["phase"] == "idle"
    finally:
        boot.stop()


def test_a_pack_on_disk_becomes_the_source(tmp_path):
    """给了包 → `data.source == "pack"`，票数与覆盖从包里读（`JJS_PACK` 的接线）。"""
    from test_pack_periods import _build, _wide_lib

    pack = _build(_wide_lib(), tmp_path / "one.jjspack")
    boot = _jjsboot()
    port = boot.start(tmp_path / "jjs-root", _ui(tmp_path), pack)
    try:
        snap = _wait_ready(port)
        data = snap["data"]
        assert data["source"] == "pack", data
        assert data["pack_path"] == str(pack)
        assert data["ready"] is True, data
        assert data["symbols"] == 1, data
        assert data["daily_start"] and data["daily_end"], data
    finally:
        boot.stop()


def test_a_broken_pack_refuses_to_boot_with_one_sentence(tmp_path, monkeypatch):
    """坏包当场拒（不静默回落目录）：抛一句话，Java 把它贴到错误页上。

    同时钉住「起不来**不许污染进程环境**」：容器会把 `JJS_ROOT` / `JJS_PACK` /
    `JJS_CAPABILITIES` 写进 `os.environ`（内核每次构造 `KernelContext` 都读它），
    一次失败的启动如果不还原，同一个进程里的下一次启动就会读到上一个根目录与上一个包
    —— 2026-11-30 实测：就是漏了这一句，`--lane fast` 220 条红。
    """
    boot = _jjsboot()
    broken = tmp_path / "broken.jjspack"
    broken.write_bytes(b"not a pack" * 64)
    before = {key: os.environ.get(key) for key in boot.ENV_KEYS}
    with pytest.raises(boot.BootError) as caught:
        boot.start(tmp_path / "jjs-root", _ui(tmp_path), broken)
    message = str(caught.value)
    assert "数据包" in message or "pack" in message.lower(), message
    assert "Traceback" not in message
    after = {key: os.environ.get(key) for key in boot.ENV_KEYS}
    assert after == before, "起不来时把环境改坏了：%s" % (after,)


# ---------------------------------------------------------------- 3 根目录

def test_the_root_holds_state_logs_and_the_boot_receipt(booted):
    """`root` = 存档/设置/主题/日志的落点；另写一份 `boot.json`（真机上取证据靠它）。"""
    _boot, port, root = booted
    snap = _snapshot(port)
    assert Path(snap["home"]["records_dir"]) == root / "records"
    receipt = json.loads((root / "boot.json").read_text(encoding="utf-8"))
    assert receipt["port"] == port
    assert receipt["url"] == "http://127.0.0.1:%d/" % port
    assert receipt["ui_dir"]
    assert receipt["pack"] is None
    assert receipt["pid"] > 0
    assert (root / "logs").is_dir()


def test_a_missing_ui_says_what_to_do_instead_of_a_white_screen(tmp_path):
    """解出失败（目录里没有 index.html）→ 一句话说清缺什么，别让 WebView 白屏。"""
    boot = _jjsboot()
    empty = tmp_path / "ui"
    empty.mkdir()
    with pytest.raises(boot.BootError) as caught:
        boot.start(tmp_path / "jjs-root", empty, None)
    message = str(caught.value)
    assert "index.html" in message, message
    assert str(empty) in message, message


def test_stop_releases_the_port(tmp_path):
    """收摊之后端口不再接受连接（Activity 退出时不留孤儿监听）。"""
    boot = _jjsboot()
    port = boot.start(tmp_path / "jjs-root", _ui(tmp_path), None)
    assert _get(port, "/api/health")[0] == 200
    boot.stop()
    with pytest.raises(OSError):
        _get(port, "/api/health")

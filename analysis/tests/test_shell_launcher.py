# -*- coding: utf-8 -*-
"""票 02 · PC 容器（`juejinshu/launcher.py`）的门。

断言的是"双击之后用户会遇到什么"：内核就位时能起、拿得到端口、关窗后收摊；
内核不在时给中文说明而不是堆栈；窗口尺寸与居中位置照 `docs/03` §1。
真正开窗那一步在这里被替换掉（headless 机器上弹窗没意义），其余全走真进程。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from juejinshu import launcher  # noqa: E402

pytestmark = pytest.mark.kernel


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_cli(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "juejinshu" / "launcher.py")] + args,
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=_env(), timeout=90,
    )


def test_missing_kernel_explains_itself(monkeypatch, capsys):
    """内核不在（还没合进来）时：一句中文说明 + 退出码 2，不抛栈。"""
    monkeypatch.setattr(launcher, "kernel_main", lambda: Path("Z:/nope/__main__.py"))
    assert launcher.main([]) == 2
    out = capsys.readouterr().out
    assert "内核还没就位" in out
    assert "design" in out  # 给出了先看原型的路
    assert "Traceback" not in out


def test_print_plan_reports_what_it_would_do():
    done = _run_cli(["--print-plan"])
    assert done.returncode == 0, done.stdout + done.stderr
    assert "1440x900" in done.stdout
    assert str(launcher.ui_dir()) in done.stdout
    assert "juejinshu serve --port 0" in done.stdout
    assert done.stderr.strip() == ""


def test_center_position_keeps_window_inside_screen():
    assert launcher.center_position((1920, 1080), (1440, 900)) == (240, 90)
    assert launcher.center_position((2560, 1440), (1440, 900)) == (560, 270)
    # 屏幕比窗口还小：贴 0，别把标题栏推到屏幕外
    assert launcher.center_position((1024, 600), (1440, 900)) == (0, 0)


def test_ready_port_reads_what_the_kernel_writes(tmp_path):
    """内核写的是 `{"port":N,...}`（01 的 server.py），也容忍纯数字。"""
    plain = tmp_path / "port.txt"
    plain.write_text("54321\n", encoding="utf-8")
    assert launcher.read_ready_port(plain) == 54321

    as_json = tmp_path / "ready.json"
    as_json.write_text(json.dumps({"port": 1234, "url": "http://127.0.0.1:1234/"}),
                       encoding="utf-8")
    assert launcher.read_ready_port(as_json) == 1234

    broken = tmp_path / "broken.txt"
    broken.write_text("not-a-port", encoding="utf-8")
    assert launcher.read_ready_port(broken) is None
    assert launcher.read_ready_port(tmp_path / "missing.txt") is None


def test_browser_args_are_an_app_window_of_the_right_size(tmp_path):
    args = launcher.build_browser_args(
        Path(r"C:\Edge\msedge.exe"), "http://127.0.0.1:9999/", (240, 90), tmp_path
    )
    assert args[0] == r"C:\Edge\msedge.exe"
    assert "--app=http://127.0.0.1:9999/" in args
    assert "--window-size=1440,900" in args
    assert "--window-position=240,90" in args
    assert any(a.startswith("--user-data-dir=") for a in args)


def test_kernel_env_uses_ready_file_and_random_port(tmp_path):
    env = launcher.kernel_env(tmp_path / "port.txt")
    assert env["JJS_READY_FILE"] == str(tmp_path / "port.txt")
    assert env["JJS_PORT"] == "0"
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_wait_ready_gives_up_when_kernel_dies(tmp_path):
    class Dead:
        def poll(self):
            return 1

    assert launcher.wait_ready(tmp_path / "never.txt", Dead(), timeout=0.2) is None


def test_wait_ready_picks_up_port_when_it_appears(tmp_path):
    ready = tmp_path / "port.txt"

    class Alive:
        def poll(self):
            return None

    threading.Timer(0.1, lambda: ready.write_text("41234", encoding="utf-8")).start()
    assert launcher.wait_ready(ready, Alive(), timeout=3.0) == 41234


@pytest.mark.skipif(not launcher.kernel_available(), reason="内核（01 号票）还没合进来")
def test_run_starts_kernel_and_tidies_up_when_window_closes(monkeypatch):
    """容器全链路：真起内核 → 拿到端口 → 交给开窗那一步 → 关窗后内核收摊（等到端口关掉）。"""
    opened: dict[str, str] = {}

    def fake_open(url: str) -> int:
        opened["url"] = url
        return 0

    monkeypatch.setattr(launcher, "open_window", fake_open)
    assert launcher.run(timeout=30) == 0
    assert opened["url"].startswith("http://127.0.0.1:"), opened
    port = urlsplit(opened["url"]).port
    assert port and port > 0
    # 收摊是"等它关"（票 03）：内核从收到终止信号到真的释放端口之间有窗口期，机器忙时更长。
    # 在 5 s 预算内等到连不上即通过；预算耗尽才红，红时能读到端口与最后一次连上的时刻。
    watch = launcher.wait_port_closed(port)
    assert watch.closed, watch.describe()


@pytest.mark.skipif(not launcher.kernel_available(), reason="内核（01 号票）还没合进来")
def test_no_browser_flag_serves_the_ui():
    """`python -m juejinshu --no-browser`：只起内核，界面能取到。"""
    proc = subprocess.Popen(
        [sys.executable, "-m", "juejinshu", "--no-browser"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=_env(),
    )
    url = ""
    deadline = time.time() + 40
    try:
        while time.time() < deadline:
            line = proc.stdout.readline() if proc.stdout else ""
            if not line:
                break
            if "http://127.0.0.1:" in line:
                url = line.split("内核就绪：")[-1].split("（")[0].strip()
                break
        assert url.startswith("http://127.0.0.1:"), "没打印内核地址"
        import urllib.request

        with urllib.request.urlopen(url, timeout=10) as resp:
            html = resp.read().decode("utf-8")
        assert 'data-id="train.start"' in html, "内核没有把产品界面发出来"
    finally:
        _kill_launcher_tree(proc)


def _kill_launcher_tree(proc: subprocess.Popen) -> None:
    """收 launcher 时连子进程一起收：内核是它的子进程，只 terminate 父进程会留孤儿监听端口
    （实测：一轮全量测试漏一个 `python -m juejinshu serve --port 0`）。"""
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, text=True)
        else:
            proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()

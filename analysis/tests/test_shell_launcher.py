# -*- coding: utf-8 -*-
"""票 02 · PC 容器（`juejinshu/launcher.py`）的门。

断言的是"双击之后用户会遇到什么"，不是内部实现：
内核就位时能起窗口、内核不在时给中文说明而不是堆栈、窗口尺寸与居中位置符合
`docs/03` §1。窗口本身不在这里开（会弹窗），用 `--print-plan` 与纯函数覆盖。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from juejinshu import launcher  # noqa: E402


def _run(args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(ROOT / "juejinshu" / "launcher.py")] + args,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=60,
    )


def test_no_kernel_prints_chinese_hint_without_traceback():
    """内核还没合进来时：一句中文说明 + 退出码 2，不抛栈。"""
    if launcher.kernel_available():
        pytest.skip("内核已就位（01 号票已合入），本用例只覆盖缺内核的路径")
    done = _run([])
    assert done.returncode == 2, done.stdout + done.stderr
    assert "内核还没就位" in done.stdout
    assert "design" in done.stdout  # 给出了先看原型的路
    assert "Traceback" not in (done.stdout + done.stderr)
    assert done.stderr.strip() == "", "不该往 stderr 丢东西：%r" % done.stderr


def test_print_plan_reports_what_it_would_do():
    done = _run(["--print-plan"])
    assert done.returncode == 0, done.stdout + done.stderr
    assert "1440x900" in done.stdout
    assert str(launcher.ui_dir()) in done.stdout
    assert "juejinshu serve --port 0" in done.stdout


def test_center_position_keeps_window_inside_screen():
    assert launcher.center_position((1920, 1080), (1440, 900)) == (240, 90)
    assert launcher.center_position((2560, 1440), (1440, 900)) == (560, 270)
    # 屏幕比窗口还小：贴 0，不要把标题栏推到屏幕外
    assert launcher.center_position((1024, 600), (1440, 900)) == (0, 0)


def test_ready_port_reads_what_kernel_writes(tmp_path):
    plain = tmp_path / "port.txt"
    plain.write_text("54321\n", encoding="utf-8")
    assert launcher.read_ready_port(plain) == 54321

    as_json = tmp_path / "port.json"
    as_json.write_text(json.dumps({"port": 1234}), encoding="utf-8")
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
    # 不能带地址栏/现代化界面参数，--app 才是无地址栏窗口
    assert not any("--start-maximized" in a for a in args)


def test_kernel_env_uses_ready_file_and_random_port(tmp_path):
    env = launcher.kernel_env(tmp_path / "port.txt")
    assert env["JJS_READY_FILE"] == str(tmp_path / "port.txt")
    assert env["JJS_PORT"] == "0"
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_wait_ready_returns_none_when_kernel_dies(tmp_path):
    class Dead:
        def poll(self):
            return 1

    assert launcher.wait_ready(tmp_path / "never.txt", Dead(), timeout=0.2) is None
    ready = tmp_path / "never.txt"
    assert launcher.wait_ready(ready, Dead(), timeout=0.1) is None


def test_wait_ready_picks_up_port(tmp_path):
    ready = tmp_path / "port.txt"

    class Alive:
        def poll(self):
            return None

    if not launcher.kernel_available():
        # 桩：先没有文件，中途出现端口
        import threading

        threading.Timer(0.1, lambda: ready.write_text("41234", encoding="utf-8")).start()
        assert launcher.wait_ready(ready, Alive(), timeout=2.0) == 41234
    else:  # pragma: no cover - 01 合入后走真实内核
        pytest.skip("真实内核路径由 accept_v0 覆盖")

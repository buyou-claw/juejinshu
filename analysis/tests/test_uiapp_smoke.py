"""`analysis/uiapp.py`：门宿主（真内核 + 真浏览器 + 真点击）。

UI 还没建（票 02 的地盘），所以这里用一张临时 HTML 页证明宿主本身是通的：
起 `python -m juejinshu serve` → 读 ready 文件拿端口 → 起 headless Edge →
按 `data-id` 点、按 `data-test` 读、直接打 `/api/snapshot` 与 `/api/command`。
"""
from __future__ import annotations

import pathlib

import pytest

import juejinshu
from analysis import uiapp

pytestmark = pytest.mark.ui

PAGE = """<!doctype html>
<meta charset="utf-8">
<title>uiapp smoke</title>
<button data-id="train.start"
        onclick="document.getElementById('s').textContent = 'started'">开始训练</button>
<div data-test="state" id="s">wait</div>
"""


def _page(tmp_path: pathlib.Path) -> pathlib.Path:
    path = tmp_path / "page.html"
    path.write_text(PAGE, encoding="utf-8")
    return path


def test_host_starts_kernel_and_drives_real_clicks(tmp_path):
    page = _page(tmp_path)
    with uiapp.App(root=tmp_path / "run", page=page) as app:
        assert app.port > 0
        snap = app.snapshot()
        assert snap["version"] == juejinshu.__version__
        assert snap["phase"] == "idle"
        assert app.text("state") == "wait"
        app.click("train.start")
        assert app.text("state") == "started"
        assert app.wait_until(lambda: app.text("state") == "started", timeout=5)


def test_host_surfaces_command_errors(tmp_path):
    page = _page(tmp_path)
    with uiapp.App(root=tmp_path / "run", page=page) as app:
        body = app.command("does.not.exist")
        assert body["ok"] is False
        assert body["error"]["code"] == "UNKNOWN_CMD"
        assert body["snapshot"]["phase"] == "idle"


def test_host_takes_screenshot(tmp_path):
    page = _page(tmp_path)
    with uiapp.App(root=tmp_path / "run", page=page) as app:
        shot = app.shot("smoke")
        assert shot.is_file() and shot.suffix == ".png"
        assert shot.parent.name == "screenshots"


def test_host_cleans_up_process(tmp_path):
    page = _page(tmp_path)
    app = uiapp.App(root=tmp_path / "run", page=page)
    with app:
        pid = app.pid
        assert pid > 0
    assert app.pid == 0 or not app.alive(), "退出后内核进程还活着"


def test_host_reads_kernel_snapshot_without_page(tmp_path, monkeypatch):
    # 没有 page 时导航到内核根；此时 UI 还没建，404 是可接受的，但内核必须活着
    # 「没有 page」也意味着没有资源库可用；`YF_RESOURCE_LIB` 优先级最高，先摘掉才谈得上缺库。
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    with uiapp.App(root=tmp_path / "run") as app:
        assert app.snapshot()["data"]["ready"] is False

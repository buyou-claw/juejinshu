# -*- coding: utf-8 -*-
"""票 14 · 门宿主的能力（`analysis/uiapp.py` 新增的那几个「真实输入」口）。

门本身要按方向键缩放、要滚轮、要右键出菜单、要给 `input[type=file]` 选文件、
要改滑杆/取色器、要「关内核重起」—— 这些都不是 `click()` 能干的事。
这个文件只验它们**真的作用在真窗口上**（不靠坐标猜、不靠 `element.click()`），
这样 `accept_v0` 变红时能一眼分清「产品坏了」还是「门的手坏了」。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-host")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=30)
        yield instance


@requires_lib
def test_enter_and_escape_really_reach_the_page(app):
    """键盘事件真进 DOM（门用 Enter/Esc/↑↓ 驱动产品，不是调 `JJS.trigger`）。"""
    app.eval_js("window.__seen = []")
    app.eval_js("document.addEventListener('keydown', function (e) {"
                " window.__seen.push(e.key); })")
    app.press("Enter")
    app.press("Escape")
    seen = app.eval_js("window.__seen")
    assert seen == ["Enter", "Escape"], seen


@requires_lib
def test_right_click_fires_the_page_contextmenu(app):
    """右键 → 浏览器自己合成 `contextmenu`（实战屏的图菜单就挂在它上面）。"""
    app.eval_js("window.__ctx = 0")
    app.eval_js("document.querySelector('[data-id=\"train.start\"]')"
                ".addEventListener('contextmenu', function (e) {"
                " window.__ctx += 1; e.preventDefault(); })")
    app.right_click("train.start")
    assert app.eval_js("window.__ctx") == 1


@requires_lib
def test_wheel_reaches_the_page_with_a_delta(app):
    """滚轮事件带着 deltaY 到达页面（缩放那一半靠它）。"""
    app.eval_js("window.__dy = 0")
    app.eval_js("document.querySelector('[data-id=\"train.start\"]')"
                ".addEventListener('wheel', function (e) { window.__dy += e.deltaY; })")
    app.wheel("train.start", -120)
    assert app.eval_js("window.__dy") == -120


@requires_lib
def test_commit_value_lands_as_input_plus_change(app):
    """滑杆/取色器：设值 + 两发事件，界面靠 `input`/`change` 收值（`app.js`）。"""
    app.eval_js("window.__ev = []")
    app.eval_js("document.querySelector('[data-id=\"train.span.input\"]')"
                ".addEventListener('input', function (e) { window.__ev.push('in:' + e.target.value); })")
    app.eval_js("document.querySelector('[data-id=\"train.span.input\"]')"
                ".addEventListener('change', function (e) { window.__ev.push('ch:' + e.target.value); })")
    app.commit_value("train.span.input", "321")
    assert app.eval_js("window.__ev") == ["in:321", "ch:321"]
    assert app.expect(lambda: app.value("train.span.input"),
                      lambda got: got == "321", what="滑杆的值") == "321"


@requires_lib
def test_set_files_fills_a_file_input_from_disk(app, tmp_path):
    """`input[type=file]` 能被门选上一个真文件（存档包导入那一步靠它）。

    注意：界面读完文件会 `input.value = ""`（`app.js` 的 `importArchiveFile`），
    所以「读完之后 `files.length` 还是 1」不是判据 —— 判据是**我们这一发 change
    发生时**框里有那个真文件，且文件名/内容都对。
    """
    sample = tmp_path / "sample.zip"
    sample.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    app.eval_js("window.__picked = null")
    app.eval_js(
        "document.getElementById('archive-import-file').addEventListener('change',"
        " function (ev) { const f = ev.target.files[0];"
        " window.__picked = f ? [f.name, f.size, f.type] : null; });")
    app.set_files("#archive-import-file", sample)
    picked = app.eval_js("window.__picked")
    assert picked and picked[0] == "sample.zip", picked
    assert picked[1] == sample.stat().st_size, picked
    assert picked[2] == "application/zip", picked


@requires_lib
def test_restart_kernel_keeps_the_root_and_reloads_the_page(app):
    """重启内核：同一个 `JJS_ROOT`、端口可能变、页面重新加载到首页。"""
    before = app.port
    root_before = app.snapshot()["data"]["resource_path"]
    app.restart_kernel()
    assert app.wait_for("train.start", timeout=30)
    assert app.eval_js("document.body.dataset.screen") == "home"
    assert app.snapshot()["phase"] == "idle"
    assert app.snapshot()["data"]["resource_path"] == root_before
    print("[host] 重启内核：port {} → {}（同一 JJS_ROOT）".format(before, app.port),
          file=sys.stderr)


@requires_lib
def test_boxes_returns_real_geometry_for_every_listed_id(app):
    """平板那一关按盒子判尺寸：一次 eval 拿 12 个按钮的宽高。"""
    boxes = app.boxes("[data-id]")
    assert len(boxes) > 20
    ids = {box["id"] for box in boxes}
    assert "train.start" in ids
    start = next(box for box in boxes if box["id"] == "train.start")
    assert start["w"] > 40 and start["h"] > 20


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

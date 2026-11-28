"""`analysis/cdp.py` 冒烟：真 Edge + 真鼠标事件，点一个按钮把文字改掉。

这条测试是门禁的底座：门按 `data-id` 点击、按 `data-test` 读数，
所以必须证明「点击真的产生了鼠标事件、坐标落在元素中心」。
"""
from __future__ import annotations

import os
import subprocess
import time

import pytest

from analysis import cdp

pytestmark = pytest.mark.ui

PAGE = """<!doctype html>
<meta charset="utf-8">
<title>cdp smoke</title>
<style>
  body { margin: 0; font-family: sans-serif; }
  #hit { position: absolute; left: 120px; top: 80px; width: 200px; height: 60px; }
</style>
<button id="hit" data-id="hit"
        onmousedown="mark(event)"
        onclick="document.getElementById('out').textContent = 'clicked'">点我</button>
<input id="box" data-id="box" oninput="document.getElementById('echo').textContent = this.value">
<div id="out" data-test="out" style="position:absolute;top:200px">no</div>
<div id="echo" data-test="echo" style="position:absolute;top:240px"></div>
<div id="coords" data-test="coords" style="position:absolute;top:280px"></div>
<script>
  function mark(event) {
    document.getElementById('coords').textContent =
      event.clientX + ',' + event.clientY;
  }
</script>
"""


@pytest.fixture(scope="module")
def page_url(tmp_path_factory):
    path = tmp_path_factory.mktemp("cdp") / "page.html"
    path.write_text(PAGE, encoding="utf-8")
    return path.as_uri()


@pytest.fixture(scope="module")
def browser(request, page_url):
    b = cdp.CDP(headless=True, window_size=(1024, 768))
    b.launch()
    b.navigate(page_url)
    yield b
    b.close()


def test_page_loaded_with_eval(browser):
    assert browser.eval_js("document.title") == "cdp smoke"


def test_click_sends_real_mouse_event_at_element_center(browser):
    assert browser.text('[data-test="out"]') == "no"
    box = browser.bounding_box('[data-id="hit"]')
    assert box is not None and box["width"] == pytest.approx(200, abs=2)
    browser.click('[data-id="hit"]')
    assert browser.text('[data-test="out"]') == "clicked"
    # mousedown 的 clientX/clientY 必须落在元素中心（不是 0,0，也不是盲点）
    coords = browser.text('[data-test="coords"]')
    assert coords, "没有收到 mousedown —— 说明没走真实鼠标事件"
    x, y = (float(v) for v in coords.split(","))
    assert abs(x - (box["x"] + box["width"] / 2)) <= 2
    assert abs(y - (box["y"] + box["height"] / 2)) <= 2


def test_type_text_updates_input(browser):
    browser.type_text('[data-id="box"]', "沪深300")
    assert browser.eval_js("document.querySelector('[data-id=box]').value") == "沪深300"
    assert browser.text('[data-test="echo"]') == "沪深300"


def test_wait_for_reports_missing_and_present(browser):
    assert browser.wait_for('[data-id="hit"]', timeout=2) is True
    assert browser.wait_for('[data-id="nope"]', timeout=0.3) is False


def test_screenshot_writes_png(browser, tmp_path):
    path = browser.screenshot(tmp_path / "shot.png")
    assert path.is_file() and path.stat().st_size > 100
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_missing_element_raises(browser):
    with pytest.raises(cdp.CDPError):
        browser.click('[data-id="nope"]')
    with pytest.raises(cdp.CDPError):
        browser.text('[data-id="nope"]')


def test_launch_accepts_overrides(page_url):
    """票面签名：`launch(edge_headless=True, window_size=..., user_data_dir=None)`。"""
    b = cdp.CDP()
    b.launch(edge_headless=True, window_size=(800, 600))
    try:
        b.navigate(page_url)
        assert abs(b.eval_js("window.innerWidth") - 800) <= 40  # 视口随窗口，不抠像素
    finally:
        b.close()


def _edge_count() -> int:
    """本机 msedge.exe 的进程数；非 Windows 返回 -1（这条用例只在 Windows 上判）。"""
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq msedge.exe", "/FO", "CSV"],
                         capture_output=True, text=True).stdout
    return sum(1 for line in out.splitlines() if line.lower().startswith('"msedge.exe"'))


@pytest.mark.skipif(os.name != "nt", reason="孤儿进程统计只在 Windows 上做")
def test_closing_the_browser_kills_the_whole_process_tree(page_url):
    """关浏览器要连子进程一起收（票 17）。

    实测：`terminate()` 只打死浏览器主进程，GPU / renderer / utility 会留下来；一轮
    `--lane full` 攒下 16 个 msedge 孤儿之后，下一段的启动从 55 s 胀到 240 s 超时。
    这条用例就是那个现场的牙齿：关掉之后进程数必须回到开之前的基线。
    """
    before = _edge_count()
    for round_no in range(1, 6):
        b = cdp.CDP(headless=True, window_size=(1024, 768))
        b.launch()
        b.navigate(page_url)
        assert _edge_count() > before, "第 %d 轮：浏览器没真的起进程，这条判据无意义" % round_no
        b.close()
        deadline = time.time() + 10
        while time.time() < deadline and _edge_count() > before:
            time.sleep(0.2)
        left = _edge_count() - before
        assert left <= 0, "第 %d 轮关掉之后还剩 %d 个 msedge 孤儿" % (round_no, left)

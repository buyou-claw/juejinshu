"""`analysis/cdp.py` 冒烟：真 Edge + 真鼠标事件，点一个按钮把文字改掉。

这条测试是门禁的底座：门按 `data-id` 点击、按 `data-test` 读数，
所以必须证明「点击真的产生了鼠标事件、坐标落在元素中心」。
"""
from __future__ import annotations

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

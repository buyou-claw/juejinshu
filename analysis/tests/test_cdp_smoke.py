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


def _profile_processes(profile) -> int:
    """命令行里带这个 profile 目录的 msedge 进程数（只认自己起的，别人的浏览器不掺和）。"""
    if profile is None:
        return 0
    script = ("(Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\")"
              ".CommandLine")
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True).stdout
    needle = str(profile).lower()
    return sum(1 for line in out.splitlines() if needle in line.lower())


@pytest.mark.heavy
@pytest.mark.skipif(os.name != "nt", reason="进程树统计只在 Windows 上做")
def test_closing_the_browser_kills_the_whole_process_tree(page_url):
    """关浏览器要连子进程一起收（票 17）。

    实测：`terminate()` 只打死浏览器主进程，GPU / renderer / utility 会留下来；一轮
    `--lane full` 攒下 16 个 msedge 孤儿之后，下一段的启动从 55 s 胀到 240 s 超时。

    判据按**这个 profile 目录**数进程，不数全机 msedge：机器上同时跑别的浏览器时，
    全机计数既会误判也会漏判（2026-11-28 的 `--lane full` 里就这么红过一次）。

    **坦白一句**：把 taskkill 关掉再跑，这条在本机也过（`terminate` 之后子进程多数会跟着退），
    所以它不是那个坑的确定性复现，只是**回归护栏**：哪次关闭真把子进程留在盘上，它能看见。
    那个坑的真实现场是 `--lane full` 连跑攒到 16 个孤儿、journey 从 51 s 涨到 240 s。

    挂 `heavy`（票 05）：它起关五轮浏览器并数进程，满载时那一两个进程的进出会被别的树挤歪。
    `--lane full` 因此把它和 `test_accept_run` 的整局一起单列一步（`-m heavy`），
    `--lane pytest` 仍是全量。
    """
    for round_no in range(1, 6):
        b = cdp.CDP(headless=True, window_size=(1024, 768))
        b.launch()
        b.navigate(page_url)
        profile = b.profile_dir
        assert _profile_processes(profile) > 0, "第 %d 轮：浏览器没真的起进程" % round_no
        b.close()
        # 30 s（原来 10 s）：满载时一轮要收 GPU / renderer / utility 好几个进程，而每次计数本身
        # 要起一次 `wmic`（机器忙时一次就 1–2 s），10 s 只够采样几次 —— 2026-12-01 的 `--lane full`
        # 在 `full-heavy` 这一步上就是这么红的（单跑 22 s 绿）。判据不变，只把「等多久」放宽。
        deadline = time.time() + 30
        while time.time() < deadline and _profile_processes(profile) > 0:
            time.sleep(0.3)
        left = _profile_processes(profile)
        assert left == 0, "第 %d 轮关掉之后这个 profile 还剩 %d 个进程（等了 30 s）" % (round_no, left)

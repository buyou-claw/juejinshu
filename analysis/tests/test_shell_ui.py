# -*- coding: utf-8 -*-
"""票 02 · 界面门（真实窗口 + 真实输入）。

被测对象：`juejinshu/ui/**` 在浏览器里的行为，以及它和内核之间的 JSON 契约
（`docs/03` §4 / §6 / §7 / §11）。

**宿主层**：`analysis/uiapp.py`（起内核 + 开 Edge + 按 `data-id` 点/读/截图）由 01 号票提供。
它进分支之前，本文件自带最小替身：`_StubKernel`（同一份 HTTP 契约的桩内核）+ `_Edge`/`_CDP`
（headless Edge 的 DevTools 协议客户端）。01 合入后只替换 `Host` 这个装配点里的两处构造，
断言一条都不用改；届时删掉 `_StubKernel`/`_Edge`/`_CDP`，不留两套。

桩内核只做本票需要的事：给快照、翻转主题、记命令日志、按模式造"资源库缺失 / 无存档"。
它不实现任何训练口径（04/09 号票的事）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "juejinshu" / "ui"
REPORTS = ROOT / "analysis" / "reports"
EDGE_CANDIDATES = [
    Path(os.environ.get("JJS_EDGE", "") or "."),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
]

CAPABILITIES = {"touch": False, "file_import": True, "window_controls": True, "dpi": 1.0}

# `docs/02` §10 的默认 token（桩内核照发；真实内核由 12 号票的 core/theme.py 给）。
DEFAULT_TOKENS = {
    "day": {
        "bg": "#f3f5f9", "panel": "#ffffff", "fg": "#0e1726", "accent": "#e8467c",
        "up": "#ea3b3b", "down": "#18a05a", "line": "#e3e8f0", "muted": "#69747f",
        "radius": 14, "fontScale": 1.0,
    },
    "night": {
        "bg": "#0b1220", "panel": "#111a2b", "fg": "#e9eef7", "accent": "#ff5c8a",
        "up": "#ff5a5a", "down": "#2fbf74", "line": "#1e2a40", "muted": "#8b97ad",
        "radius": 14, "fontScale": 1.0,
    },
}

ARCHIVES = [
    {"id": "a-001", "time": "2026-11-21 14:02", "span": 313, "return_pct": 2.31,
     "win_rate": 60.0, "symbol": None},
    {"id": "a-002", "time": "2026-11-20 22:41", "span": 500, "return_pct": -0.86,
     "win_rate": 40.0, "symbol": None},
]


# --------------------------------------------------------------- 桩内核


class QuietServer(ThreadingHTTPServer):
    """浏览器刷新/关连接会 reset 桩内核的连接；那是正常现象，不该刷屏。"""

    daemon_threads = True

    def handle_error(self, request, client_address):  # pragma: no cover
        pass


class StubKernel:
    """同一份 `/api/*` 契约的桩：够让界面跑起来，不碰任何训练口径。"""

    def __init__(self, workdir: Path) -> None:
        self.workdir = workdir
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.theme_path = workdir / "theme.json"
        self.commands: list[dict] = []
        self.fail_cmds: set[str] = set()
        self.mode = "normal"  # normal | missing | empty
        self._httpd: ThreadingHTTPServer | None = None
        self.base_url = ""

    # -- 生命周期 ------------------------------------------------------
    def start(self) -> "StubKernel":
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                owner._handle(self, "GET")

            def do_POST(self):  # noqa: N802
                owner._handle(self, "POST")

        self._httpd = QuietServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        return self

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    # -- 状态 ----------------------------------------------------------
    def theme(self) -> str:
        try:
            return json.loads(self.theme_path.read_text(encoding="utf-8"))["theme"]
        except Exception:
            return "day"

    def save_theme(self, name: str) -> None:
        tmp = self.theme_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"schema": 1, "theme": name}), encoding="utf-8")
        os.replace(tmp, self.theme_path)

    def snapshot(self) -> dict:
        missing = self.mode == "missing"
        empty = self.mode == "empty"
        home = None
        if not missing:
            home = {
                "stats": (
                    {"sessions": 0, "win_rate": 0.0, "cum_return": 0.0, "max_drawdown": 0.0}
                    if empty
                    else {"sessions": 3, "win_rate": 66.7, "cum_return": 4.51, "max_drawdown": 2.4}
                ),
                "archives": [] if empty else list(ARCHIVES),
            }
        return {
            "version": "2.0.0",
            "phase": "idle",
            "capabilities": dict(CAPABILITIES),
            "data": {
                "ready": not missing,
                "error": (
                    {
                        "code": "RESOURCE_MISSING",
                        "title": "找不到行情资源库",
                        "hint": "设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁",
                    }
                    if missing
                    else None
                ),
                "resource_path": "" if missing else r"E:\ai_project\juejinshu\resource_lib",
                "symbols": 0 if missing else 3808,
                "daily_start": "" if missing else "2005-01-04",
                "daily_end": "" if missing else "2026-11-20",
                "minute_pack": {"state": "none", "path": None, "years": 0},
            },
            "home": home,
            "start": {
                "cash": 100000.0, "span_days": 313, "allow_short": False,
                "hide_date": True, "hide_name": True, "random_pick": True, "advanced": {},
            },
            "session": None,
            "account": None,
            "chart": None,
            "trades": [],
            "settlement": None,
            "theme": {"theme": self.theme(), "tokens": DEFAULT_TOKENS},
            "settings": None,
            "dialogs": {"order": None, "note": None, "confirm": None},
            "tools": {"open": None, "trade_history": [], "journal": [], "orig_detail": None},
            "ui": {"toast": None},
        }

    def command(self, cmd: str, args: dict) -> tuple[bool, dict | None]:
        self.commands.append({"cmd": cmd, "args": args})
        if cmd in self.fail_cmds:
            return False, {"code": "STUB_FAIL", "text": f"桩内核拒绝：{cmd}"}
        if cmd == "theme.toggle":
            self.save_theme("night" if self.theme() == "day" else "day")
            return True, None
        if cmd == "theme.set":
            tokens = args.get("tokens") or {}
            name = args.get("theme") or self.theme()
            if isinstance(tokens, dict) and tokens:
                all_tokens = json.loads(json.dumps(DEFAULT_TOKENS))
                all_tokens.setdefault(name, {}).update(tokens)
                (self.workdir / "tokens.json").write_text(
                    json.dumps(all_tokens, ensure_ascii=False), encoding="utf-8"
                )
            self.save_theme(name)
            return True, None
        if cmd == "ui.dismiss":
            return True, None
        if cmd == "train.start":
            return False, {"code": "UNAVAILABLE", "text": "训练内核未就绪（04 号票接入）"}
        return False, {"code": "NOT_IMPLEMENTED", "text": f"命令未实现：{cmd}"}

    # -- 路由 ----------------------------------------------------------
    def _handle(self, h: BaseHTTPRequestHandler, method: str) -> None:
        path = urlparse(h.path).path
        try:
            if method == "GET" and path in ("/", "/index.html"):
                self._send(h, 200, _read(UI / "index.html"), "text/html; charset=utf-8")
            elif method == "GET" and path.startswith("/ui/"):
                target = (UI / path[len("/ui/"):]).resolve()
                if UI.resolve() not in target.parents:
                    self._send(h, 403, b"forbidden", "text/plain")
                elif not target.is_file():
                    self._send(h, 404, b"missing", "text/plain")
                else:
                    self._send(h, 200, target.read_bytes(), _mime(target))
            elif method == "GET" and path == "/api/snapshot":
                self._send_json(h, 200, self.snapshot())
            elif method == "GET" and path == "/api/health":
                self._send_json(h, 200, {"ok": True, "version": "2.0.0"})
            elif method == "POST" and path == "/api/command":
                length = int(h.headers.get("Content-Length") or 0)
                body = json.loads(h.rfile.read(length) or b"{}")
                ok, err = self.command(body.get("cmd", ""), body.get("args") or {})
                payload = {"ok": ok, "snapshot": self.snapshot()}
                if not ok:
                    payload["error"] = err
                self._send_json(h, 200, payload)
            else:
                self._send(h, 404, b"not found", "text/plain")
        except Exception as exc:  # 桩自己坏了要说清楚，别伪装成界面失败
            self._send_json(h, 500, {"ok": False, "error": {"code": "STUB", "text": repr(exc)}})

    @staticmethod
    def _send(h, status: int, body: bytes, ctype: str) -> None:
        h.send_response(status)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        h.wfile.write(body)

    def _send_json(self, h, status: int, obj) -> None:
        self._send(h, status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")


def _read(path: Path) -> bytes:
    if not path.is_file():
        raise FileNotFoundError(path)
    return path.read_bytes()


def _mime(path: Path) -> str:
    return {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".png": "image/png",
        ".svg": "image/svg+xml",
    }.get(path.suffix.lower(), "application/octet-stream")


# ------------------------------------------------------------ CDP 客户端


class _CDP:
    """最小的 DevTools 协议客户端：够点、读、量、截图。"""

    def __init__(self, ws_url: str) -> None:
        from websockets.sync.client import connect

        self.ws = connect(ws_url, max_size=None, open_timeout=15)
        self._id = 0

    def send(self, method: str, params: dict | None = None, timeout: float = 15):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise TimeoutError(f"CDP {method} 超时")
            msg = json.loads(self.ws.recv(timeout=left))
            if msg.get("id") != mid:
                continue
            if "error" in msg:
                raise RuntimeError(f"CDP {method} 失败：{msg['error']}")
            return msg.get("result", {})

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass

    # -- 便捷方法 ------------------------------------------------------
    def eval(self, expression: str, timeout: float = 15):
        r = self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": False},
            timeout=timeout,
        )
        if r.get("exceptionDetails"):
            raise RuntimeError(
                "页面脚本报错：%s" % json.dumps(r["exceptionDetails"], ensure_ascii=False)[:800]
            )
        return r.get("result", {}).get("value")

    def wait_js(self, expression: str, timeout: float = 5.0, interval: float = 0.05):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            last = self.eval(expression)
            if last:
                return last
            time.sleep(interval)
        raise AssertionError(f"等待条件超时 {timeout}s：{expression}（最后一次={last!r}）")

    def click(self, selector: str) -> None:
        """按 `data-id` 命中后派发真实鼠标事件（`adr/0007`：不靠坐标写死）。"""
        box = self.eval(
            """(()=>{const el=document.querySelector(%s);if(!el)return null;
            el.scrollIntoView({block:'center',inline:'center'});
            const r=el.getBoundingClientRect();
            const x=r.left+r.width/2,y=r.top+r.height/2;
            const hit=document.elementFromPoint(x,y);
            return {x,y,w:r.width,h:r.height,
                    label:(hit&&hit.getAttribute&&hit.getAttribute('data-id'))||(hit&&hit.tagName)||null,
                    hit:!!hit&&(hit===el||el.contains(hit))};})()"""
            % json.dumps(selector)
        )
        assert box, f"页面上找不到 {selector}"
        assert box["hit"], f"{selector} 被别的元素挡住（命中 {box['label']}）"
        assert box["w"] > 0 and box["h"] > 0, f"{selector} 尺寸为 0"
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.send(
                "Input.dispatchMouseEvent",
                {
                    "type": kind,
                    "x": box["x"],
                    "y": box["y"],
                    "button": "left",
                    "buttons": 1 if kind != "mouseReleased" else 0,
                    "clickCount": 1,
                },
            )

    def text(self, selector: str):
        return self.eval(
            "(()=>{const el=document.querySelector(%s);"
            "return el?el.textContent.replace(/\\s+/g,' ').trim():null;})()" % json.dumps(selector)
        )

    def count(self, selector: str) -> int:
        return int(self.eval("document.querySelectorAll(%s).length" % json.dumps(selector)) or 0)

    def rect(self, selector: str) -> dict:
        r = self.eval(
            """(()=>{const el=document.querySelector(%s);if(!el)return null;
            const b=el.getBoundingClientRect();return {w:b.width,h:b.height,x:b.left,y:b.top};})()"""
            % json.dumps(selector)
        )
        assert r, f"页面上找不到 {selector}"
        return r

    def style(self, selector: str, prop: str):
        return self.eval(
            "(()=>{const el=document.querySelector(%s);"
            "return el?getComputedStyle(el).getPropertyValue(%s).trim():null;})()"
            % (json.dumps(selector), json.dumps(prop))
        )

    def var(self, name: str, sel: str = "body"):
        return self.eval(
            "getComputedStyle(document.querySelector(%s)).getPropertyValue(%s).trim()"
            % (json.dumps(sel), json.dumps(name))
        )

    def screenshot(self, path: Path) -> Path:
        r = self.send("Page.captureScreenshot", {"format": "png"})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(r["data"]))
        return path


class _Edge:
    """headless Edge：起浏览器、拿页面 target 的 ws 地址。"""

    def __init__(self, exe: Path, profile: Path, size: tuple[int, int] = (1440, 900)) -> None:
        self.exe = exe
        self.profile = profile
        self.size = size
        self.proc: subprocess.Popen | None = None
        self.port = 0

    def start(self) -> "_Edge":
        self.profile.mkdir(parents=True, exist_ok=True)
        args = [
            str(self.exe),
            "--headless=new",
            "--remote-debugging-port=0",
            f"--user-data-dir={self.profile}",
            f"--window-size={self.size[0]},{self.size[1]}",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "about:blank",
        ]
        self.proc = subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        port_file = self.profile / "DevToolsActivePort"
        deadline = time.time() + 25
        while time.time() < deadline:
            if port_file.is_file():
                lines = port_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                if lines and lines[0].strip().isdigit():
                    self.port = int(lines[0].strip())
                    break
            if self.proc.poll() is not None:
                raise RuntimeError("Edge 启动即退出")
            time.sleep(0.1)
        if not self.port:
            raise RuntimeError("拿不到 DevTools 端口")
        return self

    def page_ws(self, timeout: float = 25) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/json/list", timeout=2
                ) as r:
                    targets = json.loads(r.read())
            except Exception:
                targets = []
            for t in targets:
                if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                    return t["webSocketDebuggerUrl"]
            time.sleep(0.1)
        raise RuntimeError("Edge 没有可用的页面 target")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()


# ----------------------------------------------------------------- 宿主


class Host:
    """装配点：桩内核 + headless Edge + CDP。01 的 `uiapp.py` 合入后只换这里。"""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.kernel = StubKernel(tmp / "kernel").start()
        exe = next((p for p in EDGE_CANDIDATES if p.is_file()), None)
        if exe is None:
            raise RuntimeError("找不到 msedge.exe（可用 JJS_EDGE 指定）")
        self.edge = _Edge(exe, tmp / "edge-profile").start()
        self.cdp = _CDP(self.edge.page_ws())
        self.cdp.send("Page.enable")
        self.cdp.send("Runtime.enable")

    @property
    def url(self) -> str:
        return self.kernel.base_url + "/"

    def load(self, clear_storage: bool = True, wait_home: float = 6.0, kernel_theme: str = "day") -> None:
        """从已知状态起步：清掉界面层记忆，并把内核侧主题也拉回 `kernel_theme`。

        顺序有讲究：先导航（这时可能带着上一轮的 localStorage），再清存储、重置内核，
        最后重载——重载后界面会跟随内核主题，于是每个测试都从同一屏开始。
        """
        self.cdp.send("Page.navigate", {"url": self.url})
        self.cdp.wait_js("document.readyState==='complete'", timeout=10)
        if clear_storage:
            self.cdp.eval("localStorage.clear();sessionStorage.clear();")
        if kernel_theme:
            self.kernel.save_theme(kernel_theme)
        if clear_storage or kernel_theme:
            self.cdp.send("Page.reload", {"ignoreCache": True})
            self.cdp.wait_js("document.readyState==='complete'", timeout=10)
        self.cdp.wait_js("!!document.querySelector('[data-id=\"train.start\"]')", timeout=wait_home)

    def reload(self, wait_home: float = 6.0) -> None:
        self.cdp.send("Page.reload", {"ignoreCache": True})
        self.cdp.wait_js("document.readyState==='complete'", timeout=10)
        self.cdp.wait_js("!!document.querySelector('[data-id=\"train.start\"]')", timeout=wait_home)

    def stop(self) -> None:
        self.cdp.close()
        self.edge.stop()
        self.kernel.stop()


@pytest.fixture(scope="session")
def host():
    tmp = Path(tempfile.mkdtemp(prefix="jjs-shell-"))
    h = Host(tmp)
    try:
        yield h
    finally:
        h.stop()
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture()
def page(host):
    """每个测试都从干净状态起步：清 localStorage + 桩内核回到日间/正常模式。"""
    host.kernel.mode = "normal"
    host.kernel.commands.clear()
    host.kernel.fail_cmds.clear()
    host.kernel.save_theme("day")
    host.load(clear_storage=True)
    return host


# --------------------------------------------------------------- 测试


def test_home_visible_within_three_seconds(page):
    """双击启动 → 3 秒内首页可见，且主按钮已可点。"""
    started = time.perf_counter()
    page.cdp.send("Page.navigate", {"url": page.url})
    seen = None
    while time.perf_counter() - started < 3.0:
        if page.cdp.eval("!!document.querySelector('[data-id=\"train.start\"]')"):
            seen = time.perf_counter() - started
            break
        time.sleep(0.04)
    assert seen is not None, "首页 3 秒内没出现（train.start 不在 DOM）"
    print(f"[shell] 首页可见耗时 {seen*1000:.0f} ms", file=sys.stderr)

    assert page.cdp.text('[data-id="train.start"]').startswith("开始训练")
    assert "掘金鼠" in (page.cdp.text(".brand") or "")
    assert page.cdp.text('[data-test="home.stat.sessions"]') == "3 局"
    assert page.cdp.text('[data-test="home.stat.winrate"]') == "66.7%"
    # 开始卡：副标题与 5 个 chip
    assert "隐藏日期与名称" in (page.cdp.text('[data-screen="home"] .start-card .sub') or "")
    for chip in ("cash", "span", "short", "hide", "random"):
        assert page.cdp.count(f'[data-id="train.chip.{chip}"]') == 1
    # 存档 4 列 + 行数（列表只在家首页出现一次，抽屉里不复制行）
    assert page.cdp.count('[data-id="home.archive.row"]') == 2
    assert page.cdp.count('[data-screen="home"] .arch-head > span') == 4


def test_theme_toggle_applies_and_survives_reload(page):
    """`theme.toggle` 即时生效、写回内核、重载后仍保持（`docs/02` §3 / §10）。"""
    assert page.cdp.eval("document.body.dataset.theme") == "day"
    page.cdp.click('[data-id="theme.toggle"]')
    page.cdp.wait_js("document.body.dataset.theme==='night'", timeout=3)
    page.cdp.wait_js(
        "document.querySelector('[data-id=\"theme.toggle\"]').textContent.trim()==='日间'", timeout=3
    )
    deadline = time.time() + 4
    while time.time() < deadline and not any(c["cmd"] == "theme.toggle" for c in page.kernel.commands):
        time.sleep(0.05)
    assert any(c["cmd"] == "theme.toggle" for c in page.kernel.commands), (
        "点主题按钮没有把 theme.toggle 发给内核：%r" % (page.kernel.commands,)
    )
    assert page.kernel.theme() == "night", "内核侧没收到主题（重启后就不会保持）"

    page.reload()
    assert page.cdp.eval("document.body.dataset.theme") == "night", "重载后主题丢了"
    assert page.cdp.var("--bg") == "#0b1220", "夜间底色 token 没生效"


def test_theme_toggle_survives_kernel_rejection(page):
    """内核写失败时界面层也要记住（本票兜底；内核持久化那一半等 12 号票）。"""
    page.kernel.fail_cmds.add("theme.toggle")
    page.cdp.click('[data-id="theme.toggle"]')
    page.cdp.wait_js("document.body.dataset.theme==='night'", timeout=3)
    page.reload()
    page.cdp.wait_js("document.body.dataset.theme==='night'", timeout=4)
    assert page.kernel.theme() == "day", "桩内核本该没写进去"


def test_tweaks_panel_opens_and_changes_accent(page):
    """`theme.tweaks` 打开调色面板；改一个颜色 → 用户看到的颜色跟着变，重载后仍记得。"""
    page.cdp.click('[data-id="nav.settings"]')
    page.cdp.wait_js("document.body.dataset.screen==='settings'", timeout=3)
    page.cdp.click('[data-id="theme.tweaks"]')
    page.cdp.wait_js("document.getElementById('tw-panel').hidden===false", timeout=3)
    cta = '[data-id="train.start"]'
    before = page.cdp.style(cta, "background-color")
    assert before.startswith("rgb("), f"开始按钮没有底色：{before!r}"
    page.cdp.eval(
        """(()=>{const el=document.querySelector('[data-id="theme.color.accent"]');
        el.value='#22cc88';el.dispatchEvent(new Event('input',{bubbles:true}));return true;})()"""
    )
    page.cdp.wait_js(
        "getComputedStyle(document.querySelector('%s')).backgroundColor==='rgb(34, 204, 136)'" % cta,
        timeout=3,
    )
    assert page.cdp.var("--accent") == "#22cc88"
    assert page.cdp.count('[data-id="theme.radius"]') == 1
    assert page.cdp.count('[data-id="theme.fontScale"]') == 1
    page.reload()
    assert page.cdp.style(cta, "background-color") == "rgb(34, 204, 136)", (
        "重载后调色丢了（界面层兜底没生效）"
    )
    page.cdp.eval("localStorage.clear()")


def test_radius_and_font_scale_are_live(page):
    """圆角与字号也走 token：改一处，卡片圆角与正文字号跟着变（`adr/0003`）。"""
    page.cdp.eval("JJS.openTweaks(true)")
    page.cdp.eval(
        """(()=>{const el=document.querySelector('[data-id="theme.radius"]');
        el.value='6';el.dispatchEvent(new Event('input',{bubbles:true}));return true;})()"""
    )
    page.cdp.wait_js(
        "getComputedStyle(document.querySelector('.panel-card')).borderTopLeftRadius==='6px'",
        timeout=3,
    )
    assert page.cdp.var("--r-card") == "6px"
    page.cdp.eval(
        """(()=>{const el=document.querySelector('[data-id="theme.fontScale"]');
        el.value='1.15';el.dispatchEvent(new Event('input',{bubbles:true}));return true;})()"""
    )
    page.cdp.wait_js(
        "Math.abs(parseFloat(getComputedStyle(document.body).fontSize)-16.1)<0.2", timeout=3
    )
    assert page.cdp.text('[data-test="theme.fontScale"]') == "1.15"
    page.cdp.eval("localStorage.clear();JJS.openTweaks(false)")


def test_resource_missing_shows_error_state_not_crash(page):
    """资源库缺失 → 四态里的 error（文案照 `docs/03` §11），不崩屏。"""
    page.kernel.mode = "missing"
    page.load(clear_storage=True)
    page.cdp.wait_js("document.querySelector('[data-id=\"state.error\"]').hidden===false", timeout=5)
    body_text = page.cdp.eval("document.body.innerText") or ""
    assert "找不到行情资源库" in body_text
    assert "设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁" in body_text
    assert page.cdp.eval(
        "document.querySelector('[data-id=\"state.error.retry\"]').offsetParent!==null"
    ), "error 态没有重试按钮"
    assert page.cdp.eval("document.querySelector('[data-id=\"train.start\"]').disabled") is True
    assert "找不到行情资源库" in (
        page.cdp.eval("document.querySelector('[data-id=\"train.start\"]').title") or ""
    )
    assert page.cdp.text('[data-test="data.summary"]').startswith("资源库未就绪")
    assert page.cdp.text('[data-test="home.stat.sessions"]') == "—"


def test_empty_archives_show_empty_state(page):
    """无存档 → 空态文案（`docs/02` §3 / §9）。"""
    page.kernel.mode = "empty"
    page.load(clear_storage=True)
    page.cdp.wait_js("document.querySelector('[data-id=\"state.empty\"]').hidden===false", timeout=5)
    assert "还没有训练记录，开始第一局" in (
        page.cdp.eval("document.querySelector('[data-id=\"state.empty\"]').innerText") or ""
    )
    assert page.cdp.count('[data-id="home.archive.row"]') == 0
    assert page.cdp.text('[data-test="home.stat.sessions"]') == "0 局"


def test_screens_route_by_nav(page):
    """四屏切换 + 设置四段 tab。"""
    assert page.cdp.eval("document.body.dataset.screen") == "home"
    page.cdp.click('[data-id="nav.settings"]')
    page.cdp.wait_js("document.body.dataset.screen==='settings'", timeout=3)
    assert page.cdp.eval("document.querySelector('[data-screen=\"settings\"]').hidden") is False
    assert page.cdp.eval("document.querySelector('[data-screen=\"home\"]').hidden") is True
    page.cdp.click('[data-id="nav.back"]')
    page.cdp.wait_js("document.body.dataset.screen==='home'", timeout=3)

    page.cdp.click('[data-id="nav.settings"]')
    for tab in ("appearance", "training", "data", "about"):
        page.cdp.click(f'[data-id="settings.tab.{tab}"]')
        page.cdp.wait_js(
            "document.querySelector('[data-id=\"settings.tab.%s\"]').getAttribute('aria-selected')==='true'"
            % tab,
            timeout=3,
        )
        assert page.cdp.eval(f"document.querySelector('[data-pane=\"{tab}\"]').hidden===false"), (
            f"{tab} 段没显示"
        )
        assert page.cdp.eval(
            f"document.querySelectorAll('[data-pane]:not([hidden])').length===1"
        ), "同时露出多个设置段"


def test_idle_to_live_route_follows_phase(page):
    """phase 决定主屏：训练中 → 实战屏，复盘 → 结算屏（本票只做路由）。"""
    page.cdp.eval("JJS.applySnapshot(Object.assign({}, JJS.state.snap, {phase:'training'}))")
    page.cdp.wait_js("document.body.dataset.screen==='live'", timeout=3)
    page.cdp.eval("JJS.applySnapshot(Object.assign({}, JJS.state.snap, {phase:'reviewing'}))")
    page.cdp.wait_js("document.body.dataset.screen==='settle'", timeout=3)
    page.cdp.eval("JJS.applySnapshot(Object.assign({}, JJS.state.snap, {phase:'idle'}))")
    page.cdp.wait_js("document.body.dataset.screen==='home'", timeout=3)


def test_layout_metrics_and_no_horizontal_overflow(page):
    """`docs/02` §2：顶部 48 / 工具条 34 / 操作条 72 / 按钮 56×86；1200/1280/1440 都不横向溢出。"""
    for w, h in ((1440, 900), (1280, 800), (1200, 800)):
        page.cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False},
        )
        page.cdp.wait_js("document.body.dataset.screen==='home'", timeout=3)
        overflow = page.cdp.eval(
            "document.documentElement.scrollWidth-document.documentElement.clientWidth"
        )
        assert overflow <= 1, f"{w}×{h} 下横向溢出 {overflow}px"
        assert abs(page.cdp.rect(".topbar")["h"] - 48) <= 0.6, f"{w} 宽时顶部条不是 48px"
        page.cdp.eval("JJS.setScreen('live')")
        assert abs(page.cdp.rect(".chart-toolbar")["h"] - 34) <= 0.6, f"{w} 宽时工具条不是 34px"
        assert abs(page.cdp.rect(".action-bar")["h"] - 72) <= 0.6, f"{w} 宽时操作条不是 72px"
        btn = page.cdp.rect('[data-id="order.buy"]')
        assert abs(btn["h"] - 56) <= 0.6, f"{w} 宽时操作按钮高 {btn['h']}（应 56）"
        assert btn["w"] >= 85.4, f"{w} 宽时操作按钮宽 {btn['w']}（应 ≥86）"
        page.cdp.eval("JJS.setScreen('home')")
    page.cdp.send("Emulation.clearDeviceMetricsOverride")


def test_short_badge_follows_capabilities(page):
    """键位角标由 `capabilities.touch` 决定（`docs/02` §12）。"""
    assert page.cdp.eval("document.body.dataset.touch") == "false"
    assert page.cdp.eval(
        "getComputedStyle(document.querySelector('[data-id=\"order.buy\"] kbd')).display!=='none'"
    )
    page.cdp.eval("JJS.applyCapabilities({touch:true})")
    assert page.cdp.eval(
        "getComputedStyle(document.querySelector('[data-id=\"order.buy\"] kbd')).display==='none'"
    )
    page.cdp.eval("JJS.applyCapabilities({touch:false})")


def test_disabled_controls_explain_themselves(page):
    """实战/结算里别的票的控件先置灰，并写明原因（`docs/03` §11）。"""
    page.cdp.eval("JJS.setScreen('live')")
    for sid in ("order.short", "order.cover"):
        assert page.cdp.eval(f"document.querySelector('[data-id=\"{sid}\"]').disabled") is True
        assert "允许做空" in (
            page.cdp.eval(f"document.querySelector('[data-id=\"{sid}\"]').title") or ""
        )
    assert page.cdp.eval("document.querySelector('[data-id=\"order.buy\"]').disabled") is False
    for sid in ("chart.period.5m", "chart.zoom.in", "chart.indicator.menu"):
        assert page.cdp.eval(f"document.querySelector('[data-id=\"{sid}\"]').disabled") is True
        assert (page.cdp.eval(f"document.querySelector('[data-id=\"{sid}\"]').title") or "").strip()
    page.cdp.eval("JJS.setScreen('settle')")
    for sid in ("settle.replay", "settle.csv"):
        assert page.cdp.eval(f"document.querySelector('[data-id=\"{sid}\"]').disabled") is True
        assert (page.cdp.eval(f"document.querySelector('[data-id=\"{sid}\"]').title") or "").strip()
    # 结算屏的买卖点行是模板（数据归 09），模板内容里必须带 data-seq 与 data-id
    assert page.cdp.eval(
        "(()=>{const t=document.getElementById('tpl-settle-row');"
        "return !!t && !!t.content.querySelector('[data-id=\"settle.marker.row\"][data-seq]');})()"
    )
    page.cdp.eval("JJS.setScreen('home')")


def test_toast_carries_text_and_dismisses(page):
    """命令失败 → toast（`app.toast` / `toast.text`），点掉时发 `ui.dismiss`。"""
    page.cdp.click('[data-id="train.start"]')
    page.cdp.wait_js("document.querySelector('[data-id=\"app.toast\"]').hidden===false", timeout=4)
    text = page.cdp.text('[data-test="toast.text"]')
    assert text and "未就绪" in text, f"toast 文案不对：{text!r}"
    assert any(c["cmd"] == "train.start" for c in page.kernel.commands), "没发 train.start"
    assert page.kernel.commands[-1]["args"].get("span_days") == 313
    page.cdp.click('[data-id="app.toast"]')
    page.cdp.wait_js("document.querySelector('[data-id=\"app.toast\"]').hidden===true", timeout=3)
    assert any(c["cmd"] == "ui.dismiss" for c in page.kernel.commands), "点 toast 没发 ui.dismiss"


def test_chip_opens_options_without_leaving_page(page):
    """chip 点击就地展开选项（不跳页）；跨度三选一 + 300–500 输入框。"""
    page.cdp.click('[data-id="train.chip.span"]')
    page.cdp.wait_js("document.getElementById('chip-panel').hidden===false", timeout=3)
    assert page.cdp.eval("document.body.dataset.screen") == "home"
    for opt in ("313", "custom", "unlimited", "input"):
        assert page.cdp.eval(
            "document.querySelector('[data-id=\"train.span.%s\"]').offsetParent!==null" % opt
        ), f"跨度选项 train.span.{opt} 没露出来"
    page.cdp.click('[data-id="train.span.custom"]')
    page.cdp.wait_js("document.querySelector('[data-id=\"train.span.input\"]').disabled===false",
                     timeout=3)
    # 两个主题下都能看清：文字与卡片底色的对比度
    for theme in ("day", "night"):
        page.cdp.eval(f"JJS.applyThemeName('{theme}')")
        fg = page.cdp.style('#chip-panel [data-id="train.span.input"]', "color")
        bg = page.cdp.style('#chip-panel [data-id="train.span.input"]', "background-color")
        assert fg and bg and fg != bg, f"{theme} 下跨度输入框看不清（fg={fg} bg={bg}）"
    page.cdp.click('[data-id="train.span.custom"]')
    page.cdp.eval("JJS.applyThemeName('day')")


def test_screenshots_for_visual_review(page):
    """留证：1200×800 与 1440×900 各一张（`.gitignore` 已忽略 png）。"""
    page.cdp.eval("JJS.applyThemeName('day')")
    page.cdp.send("Emulation.setDeviceMetricsOverride",
                  {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    page.cdp.eval("JJS.setScreen('home')")
    time.sleep(0.4)
    page.cdp.screenshot(REPORTS / "t02-home-day-1440x900.png")
    page.cdp.eval("JJS.applyThemeName('night')")
    time.sleep(0.4)
    page.cdp.screenshot(REPORTS / "t02-home-night-1440x900.png")
    page.cdp.eval("JJS.setScreen('live')")
    time.sleep(0.2)
    page.cdp.screenshot(REPORTS / "t02-live-night-1440x900.png")
    page.cdp.eval("JJS.setScreen('settle')")
    time.sleep(0.2)
    page.cdp.screenshot(REPORTS / "t02-settle-night-1440x900.png")
    page.cdp.send("Emulation.setDeviceMetricsOverride",
                  {"width": 1200, "height": 800, "deviceScaleFactor": 1, "mobile": False})
    page.cdp.eval("JJS.applyThemeName('day');JJS.setScreen('home')")
    time.sleep(0.4)
    page.cdp.screenshot(REPORTS / "t02-home-day-1200x800.png")
    page.cdp.eval("JJS.setScreen('settings')")
    time.sleep(0.2)
    page.cdp.screenshot(REPORTS / "t02-settings-day-1200x800.png")
    page.cdp.send("Emulation.clearDeviceMetricsOverride")
    page.cdp.eval("JJS.applyThemeName('day');JJS.setScreen('home')")
    for name in (
        "t02-home-day-1440x900.png",
        "t02-home-night-1440x900.png",
        "t02-live-night-1440x900.png",
        "t02-settle-night-1440x900.png",
        "t02-home-day-1200x800.png",
        "t02-settings-day-1200x800.png",
    ):
        assert (REPORTS / name).stat().st_size > 8000, f"{name} 是空图"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

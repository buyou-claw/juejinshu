"""迷你 CDP 客户端：headless Edge + `websockets`，只做门需要的那几件事。

门的规矩（`adr/0007`）：按 `data-id` 点击、按 `data-test` 读屏，**不靠坐标**。
所以这里所有动作都先问 DOM 要元素盒，再把真实鼠标/键盘事件派到元素中心
（`Input.dispatchMouseEvent` / `Input.insertText`）—— 不是 `element.click()`，
因为门要证明的是「用户能点到」，不是「JS 能调到」。

依赖：标准库 + `websockets`（门用，产品运行期零第三方依赖）。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Sequence

try:  # websockets >= 12 才有同步客户端
    from websockets.sync.client import connect as _ws_connect
except Exception:  # pragma: no cover - 只在本机没装 websockets 时触发
    _ws_connect = None  # type: ignore[assignment]

EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


class CDPError(RuntimeError):
    """CDP 层的失败：元素找不到、JS 抛错、浏览器没起来。"""


def find_edge() -> str:
    for candidate in EDGE_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    found = shutil.which("msedge")
    if found:
        return found
    raise CDPError("找不到 msedge.exe（Edge 没装？）")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class CDP:
    """一个 headless 浏览器标签页。`launch()` 之后才能动。"""

    def __init__(
        self,
        edge_path: str | None = None,
        headless: bool = True,
        window_size: tuple[int, int] = (1440, 900),
        user_data_dir: str | Path | None = None,
        port: int | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.edge_path = edge_path or find_edge()
        self.headless = headless
        self.window_size = window_size
        self.timeout = timeout
        self.port = port or free_port()
        self._user_data_dir = Path(user_data_dir) if user_data_dir else None
        self._owns_profile = user_data_dir is None
        self._proc: subprocess.Popen | None = None
        self._ws: Any = None
        self._next_id = 0
        #: 连接断掉的原因（`None` = 还活着）；门据此把「环境失败」和「产品红」分开报
        self.broken: str | None = None

    # -- 生命周期 ---------------------------------------------------
    def launch(
        self,
        edge_headless: bool | None = None,
        window_size: tuple[int, int] | None = None,
        user_data_dir: str | Path | None = None,
    ) -> "CDP":
        """起 Edge 并连上 CDP。三个参数是构造参数的覆盖口（票面签名）。"""
        if edge_headless is not None:
            self.headless = edge_headless
        if window_size is not None:
            self.window_size = window_size
        if user_data_dir is not None:
            self._user_data_dir = Path(user_data_dir)
            self._owns_profile = False
        if _ws_connect is None:
            raise CDPError("缺 websockets（pip install websockets）")
        if self._user_data_dir is None:
            self._user_data_dir = Path(tempfile.mkdtemp(prefix="jjs-cdp-"))
        width, height = self.window_size
        args = [
            self.edge_path,
            "--headless=new" if self.headless else "--start-maximized",
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self._user_data_dir}",
            f"--window-size={width},{height}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-gpu",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            "about:blank",
        ]
        self._proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
        ws_url = self._wait_for_target()
        self._ws = _ws_connect(ws_url, max_size=None, open_timeout=self.timeout)
        self._send("Page.enable")
        self._send("Runtime.enable")
        return self

    def close(self) -> None:
        try:
            if self._ws is not None:
                self._ws.close()
        except Exception:
            pass
        self._ws = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._owns_profile and self._user_data_dir is not None:
            shutil.rmtree(self._user_data_dir, ignore_errors=True)
            self._user_data_dir = None

    def __enter__(self) -> "CDP":
        return self.launch()

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -- 协议 -------------------------------------------------------
    def _wait_for_target(self) -> str:
        deadline = time.monotonic() + self.timeout
        url = f"http://127.0.0.1:{self.port}/json/list"
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                raise CDPError(f"Edge 起来就退了（exit={self._proc.returncode}）")
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                for target in targets:
                    if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                        return str(target["webSocketDebuggerUrl"])
            except (urllib.error.URLError, OSError, ValueError):
                pass
            time.sleep(0.05)
        raise CDPError(f"{self.timeout}s 内没等到 CDP 端点（port={self.port}）")

    def _send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._ws is None:
            raise CDPError("浏览器还没 launch()")
        self._next_id += 1
        msg_id = self._next_id
        try:
            self._ws.send(json.dumps({"id": msg_id, "method": method,
                                      "params": params or {}}))
        except Exception as exc:  # noqa: BLE001 — 断开要报成人话，别漏 websockets 的异常类型
            self.broken = f"{type(exc).__name__}: {exc}"
            raise CDPError(f"浏览器连接断了（{exc}）：headless Edge 掉线，重跑一次") from None
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                raw = self._ws.recv(timeout=remaining)
            except Exception as exc:  # noqa: BLE001 — 断开的写法随 websockets 版本变
                self.broken = f"{type(exc).__name__}: {exc}"
                raise CDPError(f"浏览器连接断了（{exc}）：headless Edge 掉线，重跑一次") from None
            message = json.loads(raw)
            if message.get("id") != msg_id:
                continue  # 事件通知，跳过
            if "error" in message:
                raise CDPError(f"{method} 失败：{message['error']}")
            return dict(message.get("result") or {})
        raise CDPError(f"{method} 超时（{self.timeout}s）")

    # -- 页面 -------------------------------------------------------
    def navigate(self, url: str) -> None:
        self._send("Page.navigate", {"url": url})
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                if self.eval_js("document.readyState") == "complete":
                    return
            except CDPError:
                pass
            time.sleep(0.03)
        raise CDPError(f"页面没在 {self.timeout}s 内加载完：{url}")

    def eval_js(self, expression: str) -> Any:
        result = self._send("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        })
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            desc = (details.get("exception") or {}).get("description") or str(details)
            raise CDPError(f"JS 抛错：{desc}")
        return (result.get("result") or {}).get("value")

    # -- 元素 -------------------------------------------------------
    def _rect(self, selector: str) -> dict[str, float]:
        script = f"""(() => {{
            const el = document.querySelector({json.dumps(selector)});
            if (!el) return null;
            el.scrollIntoView({{block: "center", inline: "center"}});
            const r = el.getBoundingClientRect();
            return {{x: r.left, y: r.top, width: r.width, height: r.height}};
        }})()"""
        rect = self.eval_js(script)
        if not rect or rect.get("width") == 0 or rect.get("height") == 0:
            raise CDPError(f"找不到可见元素：{selector}")
        return rect

    def bounding_box(self, selector: str) -> dict[str, float] | None:
        try:
            rect = self._rect(selector)
        except CDPError:
            return None
        return {"x": float(rect["x"]), "y": float(rect["y"]),
                "width": float(rect["width"]), "height": float(rect["height"])}

    def _hold(self, on: bool) -> None:
        """按住/松开页面的重绘闸（`app.js` 的 `JJS.holdRender`）。

        没有闸的时候，4 Hz 的整屏重绘会在「读到元素坐标」与「按下鼠标」之间把目标挪走 ——
        评审 B2 在 `chart.marker` 上实测到过：鼠标按下落在空处，用例单跑必过、跑批偶红。
        闸只管渲染时机，不动数据；页面没有这个钩子（比如静态原型）就静默跳过。
        """
        try:
            self.eval_js("(function(){ if (window.JJS && JJS.holdRender) JJS.holdRender(%s); })()"
                         % ("true" if on else "false"))
        except CDPError:
            pass

    def click(self, selector: str) -> None:
        """在元素中心派发一次真点击。

        两道保险（评审 B2）：① 派发期间按住重绘（`_hold`），免得 4 Hz 重画把目标挪走；
        ② 目标可能还没画出来（刚发的命令还在路上），所以「读不到 / 两次读到的位置不一致」
        时重试几次 —— 三次读不到才报错。
        """
        last: Exception | None = None
        for attempt in range(3):
            self._hold(True)
            try:
                rect = self._rect(selector)
                if attempt:
                    again = self._rect(selector)
                    if abs(again["x"] - rect["x"]) > 1 or abs(again["y"] - rect["y"]) > 1:
                        continue
                x = round(rect["x"] + rect["width"] / 2, 2)
                y = round(rect["y"] + rect["height"] / 2, 2)
                self._send("Input.dispatchMouseEvent",
                           {"type": "mouseMoved", "x": x, "y": y, "button": "none"})
                self._send("Input.dispatchMouseEvent",
                           {"type": "mousePressed", "x": x, "y": y, "button": "left",
                            "buttons": 1, "clickCount": 1})
                self._send("Input.dispatchMouseEvent",
                           {"type": "mouseReleased", "x": x, "y": y, "button": "left",
                            "buttons": 0, "clickCount": 1})
                return
            except CDPError as exc:
                last = exc
                import time

                time.sleep(0.15 * (attempt + 1))
            finally:
                self._hold(False)
        if last is not None:
            raise last

    def type_text(self, selector: str, text: str) -> None:
        self._rect(selector)  # 不存在就报错
        self.eval_js(f"document.querySelector({json.dumps(selector)}).focus()")
        self._send("Input.insertText", {"text": text})

    def text(self, selector: str) -> str:
        self._rect(selector)  # 不存在就报错
        value = self.eval_js(
            f"(document.querySelector({json.dumps(selector)}) || {{}}).textContent")
        return "" if value is None else str(value).strip()

    def wait_for(self, selector: str, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        script = f"document.querySelector({json.dumps(selector)}) !== null"
        while time.monotonic() < deadline:
            try:
                if self.eval_js(script):
                    return True
            except CDPError:
                pass
            time.sleep(0.05)
        return False

    def screenshot(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = self._send("Page.captureScreenshot", {"format": "png"})
        target.write_bytes(base64.b64decode(data["data"]))
        return target

    # 便捷批量动作 --------------------------------------------------
    def text_all(self, selectors: Sequence[str]) -> list[str]:
        return [self.text(selector) for selector in selectors]

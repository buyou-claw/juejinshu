"""迷你 CDP 客户端：headless Edge + `websockets`，只做门需要的那几件事。

门的规矩（`adr/0007`）：按 `data-id` 点击、按 `data-test` 读屏，**不靠坐标**。
所以这里所有动作都先问 DOM 要元素盒，再把真实鼠标/键盘事件派到元素中心
（`Input.dispatchMouseEvent` / `Input.insertText`）—— 不是 `element.click()`，
因为门要证明的是「用户能点到」，不是「JS 能调到」。

依赖：标准库 + `websockets`（门用，产品运行期零第三方依赖）。
"""
from __future__ import annotations

import base64
import inspect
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


def _open_ws(ws_url: str, *, timeout: float) -> Any:
    """打开同步 CDP WebSocket；新版 websockets 传 `legacy=True` 消除弃用告警。"""
    if _ws_connect is None:
        raise CDPError("缺 websockets（pip install websockets）")
    kwargs: dict[str, Any] = {"max_size": None, "open_timeout": float(timeout)}
    if "legacy" in inspect.signature(_ws_connect).parameters:
        kwargs["legacy"] = True
    return _ws_connect(ws_url, **kwargs)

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
        allowed_ports: Sequence[int] = (),
    ) -> None:
        self.edge_path = edge_path or find_edge()
        self.headless = headless
        self.window_size = window_size
        self.timeout = timeout
        self.port = port or free_port()
        self.allowed_ports = tuple(int(p) for p in allowed_ports)
        self._user_data_dir = Path(user_data_dir) if user_data_dir else None
        self._owns_profile = user_data_dir is None
        self._proc: subprocess.Popen | None = None
        self._ws: Any = None
        self._next_id = 0
        #: `Performance.enable` 只发一次（重复开没有副作用，但会白占一次往返）
        self._perf_enabled = False
        #: 真机上打开它：`click()` 会派发**触摸**而不是鼠标（`_dispatch_at`）。
        #: PC 上保持 False —— 门量的是 PC 用户，那边是鼠标（`docs/05` §12.7）。
        self.touch_mode = False
        #: 连接断掉的原因（`None` = 还活着）；门据此把「环境失败」和「产品红」分开报
        self.broken: str | None = None
        #: 最近一次命中层检查的结论（`ok` 或「谁在上面」），点歪时写进报错与诊断包
        self.last_hit = "ok"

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
        if self.allowed_ports:
            # Chromium 把一批端口当「不安全」直接拒载（`ERR_UNSAFE_PORT`）：5061（SIP-TLS）、
            # 6000（X11）、6665-6669（IRC）…… 本机的动态端口范围是 1024 起（`netsh int ipv4
            # show dynamicport tcp`），内核拿到的随机端口完全可能撞上其中某个。
            # 2026-11-23 的 soak 就这么红过一次（`test_resource_missing…` 读到 ERR_UNSAFE_PORT）。
            # 内核端口是浏览器**之后**才起的，所以在这里按真实端口放行，不靠猜。
            args.insert(1, "--explicitly-allowed-ports="
                        + ",".join(str(port) for port in self.allowed_ports))
        self._proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
        ws_url = self._wait_for_target()
        self._ws = _open_ws(ws_url, timeout=self.timeout)
        self._send("Page.enable")
        self._send("Runtime.enable")
        return self

    @classmethod
    def attach(cls, ws_url: str, *, timeout: float = 30.0) -> "CDP":
        """连到**已经在跑**的一个页（真机环：`adb forward` 之后拿到的 `webSocketDebuggerUrl`）。

        与 `launch()` 的差别只有三处：不拉进程、不建 profile、`close()` 不杀任何人
        （`_proc` 是 `None`、`_owns_profile` 是 `False`，`close()` 里那两个分支自动跳过）。
        同一个 `CDP` 类因此同时服务「PC 上我自己开一个浏览器」与「平板上那个浏览器」，
        真机环不必再写第二套 CDP 客户端。
        """
        if _ws_connect is None:
            raise CDPError("缺 websockets（pip install websockets）")
        obj = cls.__new__(cls)
        obj.edge_path = ""
        obj.headless = False
        obj.window_size = (0, 0)
        obj.timeout = float(timeout)
        obj.port = 0
        obj.allowed_ports = ()
        obj._user_data_dir = None
        obj._owns_profile = False
        obj._proc = None
        obj._next_id = 0
        obj._perf_enabled = False
        obj.touch_mode = False
        obj.broken = None
        obj.last_hit = "ok"
        obj._ws = _open_ws(ws_url, timeout=float(timeout))
        obj._send("Page.enable")
        obj._send("Runtime.enable")
        return obj

    @property
    def profile_dir(self) -> Path | None:
        """这条连接用的浏览器 profile 目录（门里判「有没有残留进程」用）。"""
        return self._user_data_dir

    def close(self) -> None:
        try:
            if self._ws is not None:
                self._ws.close()
        except Exception:
            pass
        self._ws = None
        if self._proc is not None:
            proc = self._proc
            self._proc = None
            # Windows 上 `terminate()` 只打死浏览器主进程，GPU / renderer / utility 子进程会留下来。
            # 实测：关一次浏览器留 2 个孤儿，一轮 `--lane full` 攒到 16 个，随后把下一段的启动
            # 拖慢到 4 倍（journey 从 55 s 胀到 240 s 撞超时）。
            # 收法：**趁进程还活着**用 `taskkill /T` 连子树一起收。顺序不能反 —— 先 terminate
            # 再 taskkill 会踩到 PID 复用（第一次就是这么把隔壁测试的内核打死了，三个
            # `test_replay_ui` 报 ConnectionRefused）。
            if proc.poll() is None and os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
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

    # -- 性能指标 ---------------------------------------------------
    def metrics(self) -> dict[str, float]:
        """`Performance.getMetrics` 的一次读数（`name → value`）。

        `LayoutCount` / `RecalcStyleCount` 是「这一帧到底重没重排/重算样式」的唯一可观察判据
        （`tablet-p1` 票 04）。两个都是**累计值**：判增量由调用方前后各取一次相减，
        这里不替它记基线 —— 省一次往返，也免得两次读数之间混进别的动作。
        """
        if not self._perf_enabled:
            self._send("Performance.enable")
            self._perf_enabled = True
        payload = self._send("Performance.getMetrics")
        out: dict[str, float] = {}
        for item in payload.get("metrics") or []:
            try:
                out[str(item["name"])] = float(item["value"])
            except (KeyError, TypeError, ValueError):
                continue
        return out

    # -- 模拟另一块屏（票 05：2.5 倍屏 / 换视口）----------------------
    def emulate_device(self, *, device_scale_factor: float | None = None,
                       width: int | None = None,
                       height: int | None = None) -> dict[str, Any]:
        """`Emulation.setDeviceMetricsOverride`：改 CSS 视口与 `window.devicePixelRatio`。

        为什么 DPR 只能从这里来：`window.devicePixelRatio` 是**浏览器**的设备比例，
        内核的 `JJS_CAPABILITIES=dpi=2.5` 只是上报的能力值（`app.js` 的 `applyCapabilities`
        只认 `touch`），动不了它。所以「2.5 倍屏」要在浏览器这一侧模拟。

        缺省的宽高取当前布局视口（`documentElement.clientWidth/clientHeight`），
        这样「只换 DPR、不换视口」与「只换视口、不换 DPR」两种动作可以分开考 ——
        前者是换屏/浏览器缩放，后者是旋转/地址栏收起。
        """
        if width is None or height is None:
            size = self.eval_js(
                "({w: document.documentElement.clientWidth,"
                "  h: document.documentElement.clientHeight})") or {}
            if width is None:
                width = int(size.get("w") or 0)
            if height is None:
                height = int(size.get("h") or 0)
        if device_scale_factor is None:
            device_scale_factor = float(self.eval_js("window.devicePixelRatio") or 1)
        self._send("Emulation.setDeviceMetricsOverride",
                   {"width": int(width), "height": int(height), "mobile": False,
                    "deviceScaleFactor": float(device_scale_factor)})
        return {"width": int(width), "height": int(height),
                "device_scale_factor": float(device_scale_factor)}

    def clear_emulation(self) -> None:
        """撤掉 `emulate_device` 的覆盖（回到窗口自己的视口与 DPR）。"""
        self._send("Emulation.clearDeviceMetricsOverride")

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
    def _rect(self, selector: str, *, hit: bool = False) -> dict[str, float]:
        """元素盒（一次 eval 拿全）。`hit=True` 时同一拍里再问一次真实命中层。

        命中层为什么跟盒子挤在同一次 eval 里：分两次读会多一次往返（`click` 是热路径），
        而且两次读数之间会重绘 —— 盒子和命中层必须是同一帧的。
        """
        script = """(() => {
            const sel = %s;
            const el = document.querySelector(sel);
            if (!el) return null;
            el.scrollIntoView({block: "center", inline: "center"});
            const r = el.getBoundingClientRect();
            const out = {x: r.left, y: r.top, width: r.width, height: r.height};
            if (%s) {
                const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
                const top = document.elementFromPoint(cx, cy);
                out.hit = "ok";
                if (top) {
                    const inside = top === el || el.contains(top) || top.contains(el);
                    const same = top.matches(sel) || !!top.closest(sel);
                    if (!inside && !same) {
                        out.hit = "ok";
                        for (let cur = top; cur && cur !== document.body;
                             cur = cur.parentElement) {
                            const cs = getComputedStyle(cur);
                            const overlay = cs.position === "fixed" || cs.position === "sticky";
                            if (overlay && !cur.contains(el)) {
                                out.hit = String(cur.getAttribute("data-id")
                                                 || cur.className || cur.tagName);
                                break;
                            }
                        }
                    }
                }
            }
            return out;
        })()""" % (json.dumps(selector), "true" if hit else "false")
        rect = self.eval_js(script)
        self.last_rect_raw = rect
        if not rect or rect.get("width") == 0 or rect.get("height") == 0:
            raise CDPError(f"找不到可见元素：{selector}（读到 {rect!r}）")
        return rect

    def bounding_box(self, selector: str) -> dict[str, float] | None:
        try:
            rect = self.settle(selector)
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

    def settle(self, selector: str, timeout: float = 5.0, *, hit: bool = False) -> dict[str, float]:
        """元素盒：**唯一一处**「等到可见、且位置在两次读数之间不动」。

        为什么只有一处：4 Hz 整屏重绘（T5）让「相位已经切了、DOM 还没画完」成为常态，
        那一刻 `_rect` 会读到一个 0×0 的盒子。原来 `click` 自己一套三次重试、`aim`
        自己一套四次、`text`/`type_text` 一次都不重试 —— 三份策略、三个失败面。
        2026-11-22 的 soak 里 `chart.canvas` 的 `CDPError` 就是「只读一次」那一份漏的。

        等多久用**时间预算**而不是次数：机器一卡，布局一拍就是几百毫秒，按次数算等于
        在慢机上把耐心一起砍掉（2026-11-23 那次 `chart.canvas` 就是这么红的：`visible`
        刚成真，紧接着四次读数都在 1.5 s 里没等到）。走得通的那条路只读一次，
        预算不花在顺路上。

        `hit=True` 时同一拍里再问一次真实命中层：被浮层盖住那种失败**重试没用**，
        立刻抛（`last_hit` 记着谁在上面，交给 `uiapp._overlay_retry` 收浮层后重来）。
        """
        last: Exception | None = None
        deadline = time.monotonic() + max(0.0, float(timeout))
        attempt = 0
        self.last_hit = "ok"
        while True:
            try:
                rect = self._rect(selector, hit=hit)
                if hit:
                    self.last_hit = str(rect.get("hit") or "ok")
                    if self.last_hit not in ("ok", "no-element"):
                        raise CDPError("点在别的东西上：%s（上是 %s）"
                                       % (selector, self.last_hit))
                if attempt:
                    again = self._rect(selector)
                    if (abs(again["x"] - rect["x"]) > 1
                            or abs(again["y"] - rect["y"]) > 1):
                        last = CDPError(f"元素坐标在两次读数之间挪了：{selector}")
                        rect = None
                if rect is not None:
                    return rect
            except CDPError as exc:
                last = exc
                if hit and self.last_hit not in ("ok", "no-element"):
                    raise last from None        # 浮层挡着：等不会让它让开
            if time.monotonic() >= deadline:
                if last is not None:
                    raise CDPError("%s；%s" % (last, self.why_missing(selector)))
                raise CDPError(f"取不到元素坐标：{selector}")
            attempt += 1
            time.sleep(min(0.15 * attempt, 0.4))

    def _centre(self, rect: dict[str, float]) -> tuple[float, float]:
        return (round(rect["x"] + rect["width"] / 2, 2),
                round(rect["y"] + rect["height"] / 2, 2))

    def why_missing(self, selector: str) -> str:
        """元素读不到时的现场：节点在不在、谁把它藏了、屏是什么（一句话）。"""
        script = """(() => {
            const nodes = Array.from(document.querySelectorAll(%s));
            if (!nodes.length) return '节点不在 DOM 里；屏=' + (document.body.dataset.screen||'');
            const el = nodes[0];
            const r = el.getBoundingClientRect();
            const cs = getComputedStyle(el);
            const chain = [];
            for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
                const s = getComputedStyle(cur);
                if (s.display === 'none' || s.visibility === 'hidden' || cur.hidden) {
                    chain.push((cur.getAttribute('data-id') || cur.className || cur.tagName)
                               + ':' + (cur.hidden ? 'hidden' : s.display));
                    break;
                }
            }
            return '节点 ' + nodes.length + ' 个；首个 ' + Math.round(r.width) + 'x'
                   + Math.round(r.height) + '；display=' + cs.display
                   + '；屏=' + (document.body.dataset.screen || '')
                   + (chain.length ? '；被 ' + chain[0] + ' 藏了' : '');
        })()""" % json.dumps(selector)
        try:
            return str(self.eval_js(script))
        except CDPError as exc:
            return "探针也读不到：%s" % exc

    def aim(self, selector: str, timeout: float = 5.0, *, hit: bool = True) -> tuple[float, float]:
        """元素中心的视口坐标（右键 / 滚轮 / 双击先读坐标再派发时用）。

        `hit=True`：这三条也是「打在真目标上才算点到了」，被提示条 / 菜单 / 下单框盖住
        就抛（2026-11-22 的 `chart.canvas` 右键就是这么被吞的）。
        """
        return self._centre(self.settle(selector, timeout=timeout, hit=hit))

    def click(self, selector: str, timeout: float = 5.0) -> None:
        """在元素中心派发一次真点击。

        三道保险，缺一条都会变成「点了没反应」：
        ① 派发期间按住重绘（`_hold`）：4 Hz 整屏重画会把目标从鼠标底下挪走（评审 B2）；
        ② 派发之前问一次真实命中层：提示条 / 菜单 / 下单框压在目标上时，事件被它吃掉 ——
           2026-11-22 的 `settle.again` 就是这么红的（`state.sent` 里出现的是 `ui.dismiss`）；
        ③ 盒子还没画出来就一直等到时间预算用完（`settle`）。

        「等可见」的那份耐心在 `settle`（读口径共用）；这里的是「按住 + 打在真目标上」，
        两件事分开，各只有一处。
        """
        self._hold(True)
        try:
            rect = self.settle(selector, timeout=timeout, hit=True)
            x, y = self._centre(rect)
            self._dispatch_at(x, y)
        finally:
            self._hold(False)

    def _dispatch_at(self, x: float, y: float, count: int = 1) -> None:
        """在视口坐标 `(x, y)` 派发真点击（`count=2` 派真双击）。**不**动重绘闸。

        调用方负责按住：`click` / `click_at` 都会，别直接调它。

        `touch_mode=True` 时改派触摸（真机环）：平板上用户用手指，
        连续点两下就是两下 `tap`，没有「双击」这个手势。
        """
        if self.touch_mode:
            for _ in range(max(1, int(count))):
                self.tap_at(x, y)
            return
        self._send("Input.dispatchMouseEvent",
                   {"type": "mouseMoved", "x": x, "y": y, "button": "none"})
        for step in range(1, max(1, int(count)) + 1):
            self._send("Input.dispatchMouseEvent",
                       {"type": "mousePressed", "x": x, "y": y, "button": "left",
                        "buttons": 1, "clickCount": step})
            self._send("Input.dispatchMouseEvent",
                       {"type": "mouseReleased", "x": x, "y": y, "button": "left",
                        "buttons": 0, "clickCount": step})

    def tap(self, selector: str, timeout: float = 5.0) -> None:
        """在元素中心派发一次**触摸**（`Input.dispatchTouchEvent`），不是鼠标。

        真机环用它：平板上的用户用手指，`click` 那种鼠标事件在那台设备上不是真实输入
        （Chromium 会把触摸合成为 `click`，所以页面上的 `document.addEventListener("click")`
        照样收到 —— 2026-11-28 在 M367FC 上实测：夜间切换按钮被触摸点中并生效）。
        同样按住重绘，理由与 `click` 一模一样。

        **落点要复核**（2026-11-29 真机红的那一条）：Edge 的地址栏在连续快速点击时收起/展开，
        视觉视口整体位移，而触摸坐标按视觉视口解释 —— 读到（或刚刚还对的）坐标可能已经偏了
        129 px。所以派发前隔一拍再读一次盒子：还在动就继续等（最多三次），落定之后才派发，
        并用带触摸半径的采样确认落点归属（`_landing`）。慢 30 ms/次，只在触摸路径上付。
        """
        self._hold(True)
        try:
            rect = self.settle(selector, timeout=timeout, hit=True)
            for attempt in range(3):
                x, y = self._centre(rect)
                time.sleep(0.03)                       # 让「地址栏收起 / 滚动落定」先发生
                again = self._rect(selector)            # 只读盒子：复核「还在动吗」不必再走一遍 settle
                ax, ay = self._centre(again)
                if abs(ax - x) <= 1 and abs(ay - y) <= 1:
                    x, y = ax, ay
                    break
                rect = again
            else:
                raise CDPError("落点在读与派发之间一直在动：%s" % selector)
            stolen = self._landing(selector, x, y)
            if stolen:
                raise CDPError("落点被 %s 占着：%s @ (%.1f, %.1f)" % (stolen, selector, x, y))
            self.tap_at(x, y)
        finally:
            self._hold(False)

    def _landing(self, selector: str, x: float, y: float, radius: float = 8.0) -> str:
        """`(x, y)` 这个触点归谁：空串 = 就是目标，否则返回「谁在上面」。

        采样**带半径**：Chromium 的触摸命中按触点圆盘算，`elementFromPoint` 的点命中会漏掉
        「按钮边离触点 1.7 px」这种贴边情形（2026-11-29 在 780 高的视口上实测：DOM 说
        `rect`，派发出去的 `pointerdown` 落在 `draw.sel.delete` 上）。
        """
        script = """(() => {
            const el = document.querySelector(%s);
            if (!el) return 'selector-missing';
            const pts = [[%f,%f],[%f,%f],[%f,%f],[%f,%f],[%f,%f]];
            for (const [x, y] of pts) {
                const top = document.elementFromPoint(x, y);
                if (!top) return 'viewport-outside';
                if (top === el || el.contains(top)) continue;
                const own = top.closest && top.closest('[data-id]');
                return own ? (own.getAttribute('data-id') || own.tagName) : top.tagName;
            }
            return '';
        })()""" % (json.dumps(selector),
                    x, y, x, y - radius, x, y + radius, x - radius, y, x + radius, y)
        try:
            return str(self.eval_js(script) or "")
        except CDPError:
            return ""                                  # 读不到就不挡：`settle(hit=True)` 已经查过点命中了

    def tap_at(self, x: float, y: float) -> None:
        """按视口坐标触摸一下（`touchStart` + `touchEnd`）。**不动**重绘闸。"""
        self.touch_enable()
        point = [{"x": float(x), "y": float(y), "radiusX": 8, "radiusY": 8, "force": 1}]
        self._send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": point})
        self._send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

    # ── P2：一次完整的手势（按下 → 移动 → 抬起 / 双指捏合 / 长按）──────────
    # 单点 `tap_at` 只能证明「点得中」；手势要的是一串事件。这一组只负责派发，
    # 「按住重绘 / 等终态」仍由调用方（`uiapp.App` 的封装）负责。
    def touch_enable(self, *, points: int = 5) -> None:
        """打开浏览器的触摸仿真（模拟环必须有：合成触摸要让页面收到 `pointerType=touch`）。"""
        if getattr(self, "_touch_ready", False):
            return
        try:
            self._send("Emulation.setTouchEmulationEnabled",
                       {"enabled": True, "maxTouchPoints": int(points)})
        except CDPError:
            pass
        self._touch_ready = True

    @staticmethod
    def _touch_point(x: float, y: float, ident: int = 0) -> dict[str, float]:
        return {"x": float(x), "y": float(y), "id": int(ident),
                "radiusX": 8, "radiusY": 8, "force": 1}

    def touch_press(self, x: float, y: float) -> None:
        self.touch_enable()
        self._send("Input.dispatchTouchEvent",
                   {"type": "touchStart", "touchPoints": [self._touch_point(x, y)]})

    def touch_move(self, x: float, y: float) -> None:
        self._send("Input.dispatchTouchEvent",
                   {"type": "touchMove", "touchPoints": [self._touch_point(x, y)]})

    def touch_release(self) -> None:
        self._send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

    def touch_drag(self, x0: float, y0: float, x1: float, y1: float,
                   *, steps: int = 8) -> None:
        """单指从 `(x0,y0)` 拖到 `(x1,y1)`：按下 → 若干中点 → 抬起。"""
        self.touch_press(x0, y0)
        for step in range(1, max(1, int(steps)) + 1):
            ratio = step / float(max(1, int(steps)))
            self.touch_move(x0 + (x1 - x0) * ratio, y0 + (y1 - y0) * ratio)
        self.touch_release()

    def touch_long_press(self, x: float, y: float, *, ms: int = 700) -> None:
        """按住不动 `ms` 毫秒再抬起（长按 600ms 的判据要靠这个）。"""
        self.touch_press(x, y)
        time.sleep(max(0, int(ms)) / 1000.0)
        self.touch_release()

    def touch_pinch(self, cx: float, cy: float, d0: float, d1: float,
                    *, steps: int = 8) -> None:
        """双指以 `(cx,cy)` 为中点，指间距从 `d0` 变到 `d1`（变大 = 放大）。"""
        self.touch_enable()
        half0 = max(2.0, float(d0) / 2.0)
        pts = [self._touch_point(cx - half0, cy, 1), self._touch_point(cx + half0, cy, 2)]
        self._send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": pts})
        for step in range(1, max(1, int(steps)) + 1):
            half = half0 + (max(2.0, float(d1) / 2.0) - half0) * (step / float(max(1, int(steps))))
            pts = [self._touch_point(cx - half, cy, 1), self._touch_point(cx + half, cy, 2)]
            self._send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": pts})
        self._send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

    def click_at(self, x: float, y: float, count: int = 1) -> None:
        """按视口坐标点一下（画布取点用）。**派发期间按住重绘**，与 `click` 同一条保险。

        为什么非按住不可（2026-11-28 实测，`.tmp` 探针）：`chart.js` 每次真重画都是
        `svg.innerHTML = ...` —— 按下时命中的是旧的背景 `<rect>`，抬起前那一拍重画把它
        换成新节点，浏览器就**一个 `click` 都不合成**（挂在 svg / `.chart-wrap` /
        document 上的监听器全都收不到，40/40 丢）。而 `chart.drawings` 一变就必然重画一次，
        紧接着门就要点下一个点 —— 相位正好撞上。按住重绘，节点就不会在按下与抬起之间被换掉。
        """
        self._hold(True)
        try:
            self._dispatch_at(x, y, count=count)
        finally:
            self._hold(False)

    def type_text(self, selector: str, text: str) -> None:
        self.settle(selector)  # 不存在 / 还没画出来就等到重试用完再报错
        self.eval_js(f"document.querySelector({json.dumps(selector)}).focus()")
        self._send("Input.insertText", {"text": text})

    def text(self, selector: str) -> str:
        self.settle(selector)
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
        # 一张 3408×2190 的 PNG 在 WebView 的 socket 上比 Edge 慢一个量级（数 MB 走 base64）：
        # 只截可见面 + 编码优先速度，并把这一发的等待预算放宽（2026-11-29 实测 30 s 会断）。
        budget = self.timeout
        self.timeout = max(budget, 90.0)
        try:
            try:
                data = self._send("Page.captureScreenshot",
                                  {"format": "png", "fromSurface": False,
                                   "optimizeForSpeed": True,
                                   "captureBeyondViewport": False})
            except CDPError:
                data = self._send("Page.captureScreenshot", {"format": "png"})
        finally:
            self.timeout = budget
        target.write_bytes(base64.b64decode(data["data"]))
        return target

    # 便捷批量动作 --------------------------------------------------
    def text_all(self, selectors: Sequence[str]) -> list[str]:
        return [self.text(selector) for selector in selectors]

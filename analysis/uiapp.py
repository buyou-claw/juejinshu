"""门的宿主：起真内核 + 真浏览器，按 `data-id` 点击、按 `data-test` 读数。

用法：

```python
with App(root=r"D:\\tmp\\run", resource_lib=r"D:\\lib\\resource_lib") as app:
    app.click("train.start")
    app.wait_until(lambda: app.snapshot()["phase"] == "training")
    assert app.text("status.price")
    app.shot("after_start")
```

- 内核用子进程 `python -m juejinshu serve`，`JJS_PORT=0` + `JJS_READY_FILE` 拿端口；
- 浏览器用 `analysis.cdp`（headless Edge）；
- 业务断言走真实内核与真实 DOM（`adr/0007` §5：测试替身只有这一层）。

票 14 在这里**只加能力、不改既有语义**：`press` / `wheel` / `right_click` / `click_xy` /
`commit_value` / `set_files` / `restart_kernel` / `boxes` 等，都是端到端门需要、
而 `click()` 表达不了的真实输入。
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import cdp


class AppError(RuntimeError):
    """门宿主自己的失败：内核没起来、页面没加载。"""


class App:
    def __init__(
        self,
        root: str | Path | None = None,
        resource_lib: str | Path | None = None,
        seed: int | None = None,
        page: str | Path | None = None,
        headless: bool = True,
        window_size: tuple[int, int] = (1440, 900),
        timeout: float = 30.0,
        keep: bool = False,
        env: dict[str, str] | None = None,
    ) -> None:
        self._given_root = root is not None
        self._root = Path(root) if root is not None else Path(tempfile.mkdtemp(prefix="jjs-app-"))
        self.resource_lib = Path(resource_lib) if resource_lib is not None else None
        self.seed = seed
        self.page = str(page) if page is not None else None
        self.headless = headless
        self.window_size = window_size
        self.timeout = timeout
        self.keep = keep
        # 额外的内核环境变量（门用它演平板：`JJS_CAPABILITIES=touch=1,dpi=2`）
        self.env = dict(env or {})
        self.port = 0
        self.pid = 0
        self.cdp: cdp.CDP | None = None
        self._proc: subprocess.Popen | None = None
        self._log_handles: list[Any] = []

    # -- 生命周期 ---------------------------------------------------
    def __enter__(self) -> "App":
        # 任何一步抛异常都要把已经拉起来的内核收掉：UI fixture 出错/超时路径上
        # 原来会漏下 `python -m juejinshu serve` 孤儿进程，攒够了会把后面整批测试拖成假红
        # （2026-11-21 实测一次跑批漏 18 个）。
        try:
            self._start_kernel()
            self._start_browser()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def _start_kernel(self) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        ready = self._root / "ready.json"
        if ready.exists():
            ready.unlink()
        logs = self._root / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["JJS_ROOT"] = str(self._root)
        env["JJS_PORT"] = "0"
        env["JJS_READY_FILE"] = str(ready)
        env["PYTHONIOENCODING"] = "utf-8"
        env.pop("JJS_DATA_ROOT", None)
        if self.resource_lib is not None:
            env["JJS_RESOURCE_LIB"] = str(self.resource_lib)
        if self.seed is not None:
            env["JJS_SEED"] = str(self.seed)
        env.update({str(key): str(value) for key, value in self.env.items()})
        out = open(logs / "kernel.out.log", "wb")
        err = open(logs / "kernel.err.log", "wb")
        self._log_handles = [out, err]
        cmd = [sys.executable, "-m", "juejinshu", "serve"]
        self._proc = subprocess.Popen(cmd, cwd=str(REPO_ROOT), env=env,
                                      stdout=out, stderr=err)
        self.pid = self._proc.pid
        self.port = self._wait_ready(ready)

    def _wait_ready(self, ready: Path) -> int:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if ready.is_file():
                try:
                    payload = json.loads(ready.read_text(encoding="utf-8"))
                    return int(payload["port"])
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            if self._proc is not None and self._proc.poll() is not None:
                raise AppError(f"内核启动即退出（exit={self._proc.returncode}）：\n"
                               f"{self._kernel_log_tail()}")
            time.sleep(0.05)
        raise AppError(f"{self.timeout}s 内没等到 ready 文件：{ready}\n"
                       f"{self._kernel_log_tail()}")

    def _kernel_log_tail(self, limit: int = 4000) -> str:
        text = ""
        for name in ("kernel.err.log", "kernel.out.log"):
            path = self._root / "logs" / name
            if path.is_file():
                text += f"--- {name} ---\n" + path.read_text(encoding="utf-8",
                                                            errors="replace")[-limit:]
        return text

    def _start_browser(self) -> None:
        self.cdp = cdp.CDP(headless=self.headless, window_size=self.window_size,
                           timeout=self.timeout)
        self.cdp.launch()
        self.cdp.navigate(self._page_url())

    def _page_url(self) -> str:
        if self.page is None:
            return self.url
        if self.page.startswith(("http://", "https://", "file:", "data:")):
            return self.page
        return Path(self.page).resolve().as_uri()

    def close(self) -> None:
        if self.cdp is not None:
            self.cdp.close()
            self.cdp = None
        self._kill_kernel()
        for handle in self._log_handles:
            try:
                handle.close()
            except Exception:
                pass
        self._log_handles = []
        if not self._given_root and not self.keep:
            import shutil

            shutil.rmtree(self._root, ignore_errors=True)

    def _kill_kernel(self) -> None:
        """收内核：先 terminate，超时就 taskkill /T /F（Windows）再 kill，最后确认进程没了。"""
        proc = self._proc
        self._proc = None
        self.pid = 0
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)
            return
        except Exception:
            pass
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                )
            except Exception:
                pass
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def restart_kernel(self) -> None:
        """关内核 → 用**同一个** `JJS_ROOT` 重起 → 页面重新加载。

        门用它验「重启后还在」的东西（主题持久化、存档续训）。浏览器不重起：
        要重起的是产品那一半，正好把「进程内状态全丢」这件事测出来。
        """
        self._kill_kernel()
        for handle in self._log_handles:
            try:
                handle.close()
            except Exception:
                pass
        self._log_handles = []
        self._start_kernel()
        if self.cdp is not None:
            self.cdp.navigate(self._page_url())

    # -- 地址 -------------------------------------------------------
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    # -- 内核 API ---------------------------------------------------
    def _get_json(self, path: str) -> dict[str, Any]:
        with urllib.request.urlopen(self.url + path.lstrip("/"), timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def snapshot(self) -> dict[str, Any]:
        return self._get_json("/api/snapshot")

    def health(self) -> dict[str, Any]:
        return self._get_json("/api/health")

    def command(self, cmd: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = json.dumps({"cmd": cmd, "args": args or {}}).encode("utf-8")
        request = urllib.request.Request(
            self.url + "api/command", data=payload, method="POST",
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return json.loads(exc.read() or b"{}")

    # -- 界面动作 ---------------------------------------------------
    def click(self, data_id: str) -> None:
        self._need_cdp().click(_pick(data_id))

    def text(self, test_key: str) -> str:
        return self._need_cdp().text(_test_sel(test_key))

    def bounding_box(self, data_id: str) -> dict[str, float] | None:
        return self._need_cdp().bounding_box(_pick(data_id))

    def type_text(self, data_id: str, text: str) -> None:
        self._need_cdp().type_text(_pick(data_id), text)

    def wait_for(self, data_id: str, timeout: float = 10.0) -> bool:
        return self._need_cdp().wait_for(_pick(data_id), timeout)

    def wait_until(self, pred: Callable[[], bool], timeout: float = 10.0,
                   interval: float = 0.05) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if pred():
                    return True
            except Exception:
                pass
            time.sleep(interval)
        return False

    def shot(self, name: str) -> Path:
        target = self._root / "screenshots" / f"{name}.png"
        return self._need_cdp().screenshot(target)

    def eval_js(self, expression: str) -> Any:
        return self._need_cdp().eval_js(expression)

    @contextlib.contextmanager
    def _frozen(self):
        """派发真实输入时不重绘（`JJS.holdRender`，见 `cdp.CDP._hold` 的说明）。

        4 Hz 整屏重绘会在「读到坐标」与「按下」之间挪动目标；评审 B2 在标记上实测到过。
        这里只是把渲染按住一小段，不动数据，页面上没有这个钩子就静默跳过。
        """
        try:
            self._need_cdp()._hold(True)
        except Exception:  # noqa: BLE001 — 没有钩子/页面还没起，照常派发
            pass
        try:
            yield
        finally:
            try:
                self._need_cdp()._hold(False)
            except Exception:  # noqa: BLE001
                pass

    # -- 更多真实输入（票 14 加；`cdp.CDP` 的口只在这里转一层）-------------
    def exists(self, data_id: str) -> bool:
        """元素在不在 DOM 里（不看可见性）。"""
        return bool(self._need_cdp().eval_js(
            "document.querySelector(%s) !== null" % json.dumps(_pick(data_id))))

    def visible(self, data_id: str) -> bool:
        """元素**可见**（有盒子、没被 `hidden`/`display:none` 藏起来）。"""
        return bool(self._need_cdp().eval_js(
            "(() => { const el = document.querySelector(%s);"
            " if (!el) return false;"
            " if (el.hidden) return false;"
            " const r = el.getBoundingClientRect();"
            " return r.width > 0 && r.height > 0; })()" % json.dumps(_pick(data_id))))

    def value(self, data_id: str) -> str:
        """输入控件的 `value`（`text()` 读的是 textContent，对 input 没用）。"""
        raw = self._need_cdp().eval_js(
            "(document.querySelector(%s) || {}).value" % json.dumps(_pick(data_id)))
        return "" if raw is None else str(raw)

    def attr(self, data_id: str, name: str) -> Any:
        return self._need_cdp().eval_js(
            "(document.querySelector(%s) || {}).getAttribute(%s)"
            % (json.dumps(_pick(data_id)), json.dumps(name)))

    def body_text(self) -> str:
        return str(self._need_cdp().eval_js("document.body.innerText") or "")

    def press(self, key: str, times: int = 1, modifiers: int = 0) -> None:
        """真键盘事件（`Input.dispatchKeyEvent`）：方向键、Enter、Esc、Ctrl+A 都走这条。

        `modifiers` 是 CDP 的位掩码：Alt=1 / Ctrl=2 / Meta=4 / Shift=8。
        带修饰键时按 `rawKeyDown` 发（**不带 `text`**）：否则 Chromium 会把 `text`
        当字符插进焦点元素里 —— `Ctrl+A` 会在 textarea 里先打进一个 `a`
        （实测把理由写成了「a跌破均线减仓」）。
        """
        spec = _KEY_SPECS.get(key)
        if spec is None:
            if len(key) != 1:
                raise AppError(f"门里没登记这个键：{key}")
            spec = {"key": key, "code": "Key" + key.upper(),
                    "windowsVirtualKeyCode": ord(key.upper()),
                    "nativeVirtualKeyCode": ord(key.upper()),
                    "text": key, "unmodifiedText": key}
        conn = self._need_cdp()
        for _ in range(max(1, int(times))):
            if modifiers:
                payload = {k: v for k, v in spec.items()
                           if k not in ("text", "unmodifiedText")}
                payload["type"] = "rawKeyDown"
            else:
                payload = dict(spec, type="keyDown")
            conn._send("Input.dispatchKeyEvent", dict(payload, modifiers=int(modifiers)))
            conn._send("Input.dispatchKeyEvent",
                       dict({k: v for k, v in spec.items() if k != "text"},
                            type="keyUp", modifiers=int(modifiers)))

    def fill(self, data_id: str, text: str) -> None:
        """把输入框清空后换成 `text`：点进去 → Ctrl+A → 打字（与用户手改一致）。"""
        self._need_cdp()._rect(_pick(data_id))
        self._need_cdp().eval_js(
            "document.querySelector(%s).focus()" % json.dumps(_pick(data_id)))
        self.press("a", modifiers=2)
        self.type_text(data_id, text)

    def wheel(self, data_id: str, delta: int = -120) -> None:
        """真滚轮：派到元素中心（`Input.dispatchMouseEvent` type=mouseWheel）。"""
        with self._frozen():
            self._wheel_unfrozen(data_id, delta)

    def _wheel_unfrozen(self, data_id: str, delta: int) -> None:
        rect = self._need_cdp()._rect(_pick(data_id))
        x = round(rect["x"] + rect["width"] / 2, 2)
        y = round(rect["y"] + rect["height"] / 2, 2)
        self._need_cdp()._send("Input.dispatchMouseEvent", {
            "type": "mouseWheel", "x": x, "y": y,
            "deltaX": 0, "deltaY": int(delta), "button": "none", "buttons": 0,
        })

    def right_click(self, data_id: str) -> None:
        """真右键：按下/抬起都在元素中心，浏览器自己合成 `contextmenu`。"""
        with self._frozen():
            self._right_click_unfrozen(data_id)

    def _right_click_unfrozen(self, data_id: str) -> None:
        rect = self._need_cdp()._rect(_pick(data_id))
        x = round(rect["x"] + rect["width"] / 2, 2)
        y = round(rect["y"] + rect["height"] / 2, 2)
        send = self._need_cdp()._send
        send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y,
                                          "button": "none"})
        send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y,
                                          "button": "right", "buttons": 2,
                                          "clickCount": 1})
        send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y,
                                          "button": "right", "buttons": 0,
                                          "clickCount": 1})

    def click_xy(self, x: float, y: float, count: int = 1) -> None:
        """按视口坐标点一下（图表取点用：标注/尺子/止损要点在画布的具体位置）。

        `count=2` 派的是**真双击**（第二下带 `clickCount=2`，浏览器才会合成 `dblclick`）——
        理由气泡的「看点 / 双击进编辑」两态就靠它（`docs/02` §7.2）。
        """
        send = self._need_cdp()._send
        send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y,
                                          "button": "none"})
        for step in range(1, max(1, int(count)) + 1):
            send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y,
                                              "button": "left", "buttons": 1,
                                              "clickCount": step})
            send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y,
                                              "button": "left", "buttons": 0,
                                              "clickCount": step})

    def double_click(self, selector_or_id: str) -> None:
        """在元素中心双击（`click_xy(count=2)` 的便捷写法）。"""
        with self._frozen():
            self._double_click_unfrozen(selector_or_id)

    def _double_click_unfrozen(self, selector_or_id: str) -> None:
        rect = self._need_cdp()._rect(_pick(selector_or_id))
        x = round(rect["x"] + rect["width"] / 2, 2)
        y = round(rect["y"] + rect["height"] / 2, 2)
        self.click_xy(x, y, count=2)

    def commit_value(self, data_id: str, value: str) -> None:
        """给 `input[type=range|color]` 这类**不可打字**的控件设值并提交。

        真实用户在系统取色盘/滑杆上给出的结果就是「一次 input + 一次 change」；
        界面自己也是靠 `input`/`change` 两个监听收值的（`app.js`）。
        """
        self._need_cdp().eval_js(
            "(() => { const el = document.querySelector(%s);"
            " if (!el) return false;"
            " el.focus();"
            " el.value = %s;"
            " el.dispatchEvent(new Event('input', {bubbles: true}));"
            " el.dispatchEvent(new Event('change', {bubbles: true}));"
            " return true; })()" % (json.dumps(_pick(data_id)), json.dumps(str(value))))

    def intercept_file_chooser(self) -> None:
        """把系统的文件选择框截在 CDP 这一层（不开原生框、不打断页面）。

        门点 `input[type=file]` 时产品会 `input.click()` 拉起系统对话框；headless 里
        这个框没有界面，它的「取消」还可能晚到一步、把我们刚塞进去的 `files` 清掉
        （实测 1/3 概率）。开着拦截就没有这一步：框不出、页面照跑，`set_files` 说了算。
        """
        self._need_cdp()._send("Page.setInterceptFileChooserDialog", {"enabled": True})

    def set_files(self, target: str, path: str | Path) -> None:
        """把盘上的一个文件「选」进 `input[type=file]`，并让界面自己收到 `change`。

        做法：把文件字节读进来、在页面里拼一个真的 `File`（名字/类型/内容都对），
        塞进 `input.files` 再派一发 `change` —— 这**就是**用户在系统对话框里选完文件后
        输入框与页面之间发生的事。`DOM.setFileInputFiles` 在本机 headless Edge 上
        返回成功但 `input.files` 一直是空的（实测，见 14 号票证据），所以不用它。

        `target` 默认按 `data-id` 认；以 `#` / `[` / `.` 开头时当 CSS 选择器用
        （`#archive-import-file` 这类没有 `data-id` 的控件走这条）。
        """
        source = Path(path)
        selector = _pick(target)
        payload = base64.b64encode(source.read_bytes()).decode("ascii")
        mime = ("application/zip" if source.suffix.lower() == ".zip"
                else "application/octet-stream")
        receipt = self._need_cdp().eval_js(
            "(() => { const el = document.querySelector(%s);"
            " if (!el) return 'no-element';"
            " const raw = atob(%s);"
            " const bytes = new Uint8Array(raw.length);"
            " for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);"
            " const file = new File([bytes], %s, {type: %s});"
            " const dt = new DataTransfer();"
            " dt.items.add(file);"
            " el.files = dt.files;"
            " el.dispatchEvent(new Event('change', {bubbles: true}));"
            " return String(el.files.length); })()"
            % (json.dumps(selector), json.dumps(payload), json.dumps(source.name),
               json.dumps(mime)))
        if receipt != "1":
            raise AppError(f"文件没进输入框：{selector}（回执 {receipt!r}）")

    def count(self, selector: str) -> int:
        return int(self._need_cdp().eval_js(
            "document.querySelectorAll(%s).length" % json.dumps(selector)) or 0)

    def boxes(self, selector: str) -> list[dict[str, Any]]:
        """一批元素的盒子 + `data-id`（平板尺寸检查用，一次 eval 拿全）。"""
        raw = self._need_cdp().eval_js(
            "Array.from(document.querySelectorAll(%s)).map(function (el) {"
            " const r = el.getBoundingClientRect();"
            " return {id: el.getAttribute('data-id'),"
            "   w: r.width, h: r.height, x: r.left, y: r.top,"
            "   hidden: !!el.hidden,"
            "   disabled: !!el.disabled}; })" % json.dumps(selector))
        return [dict(item) for item in (raw or [])]

    def _need_cdp(self) -> cdp.CDP:
        if self.cdp is None:
            raise AppError("浏览器没起来（先 with App(...)）")
        return self.cdp


REPO_ROOT = Path(__file__).resolve().parents[1]


def _sel(data_id: str) -> str:
    """`data-id` → 选择器。控件编号不含引号（`docs/03` §6 的字符集），直接拼。"""
    return f'[data-id="{data_id}"]'


def _test_sel(key: str) -> str:
    """`data-test` → 选择器。"""
    return f'[data-test="{key}"]'


def _pick(target: str) -> str:
    """门的动作口接受两种写法：`data-id`（如 `order.buy`）或显式 CSS 选择器。

    判别式是首字符：控件编号的字符集是 `[A-Za-z0-9_.]`（`docs/03` §6），
    **不可能**以 `#` / `[` / `.` 开头，所以这条规则对既有调用完全等价。
    """
    return target if target[:1] in "#[." else _sel(target)


# 门的键位表：`docs/02` §7.4 用到的几个（方向键是缩放的另一半）
_KEY_SPECS: dict[str, dict[str, Any]] = {
    "ArrowUp": {"key": "ArrowUp", "code": "ArrowUp", "windowsVirtualKeyCode": 38,
                "nativeVirtualKeyCode": 38},
    "ArrowDown": {"key": "ArrowDown", "code": "ArrowDown", "windowsVirtualKeyCode": 40,
                  "nativeVirtualKeyCode": 40},
    "Enter": {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13,
              "nativeVirtualKeyCode": 13, "text": "\r", "unmodifiedText": "\r"},
    "Escape": {"key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27,
               "nativeVirtualKeyCode": 27},
    "Tab": {"key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9,
            "nativeVirtualKeyCode": 9},
}

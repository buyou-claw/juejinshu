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
"""
from __future__ import annotations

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
        self._need_cdp().click(f'[data-id="{data_id}"]')

    def text(self, test_key: str) -> str:
        return self._need_cdp().text(f'[data-test="{test_key}"]')

    def bounding_box(self, data_id: str) -> dict[str, float] | None:
        return self._need_cdp().bounding_box(f'[data-id="{data_id}"]')

    def type_text(self, data_id: str, text: str) -> None:
        self._need_cdp().type_text(f'[data-id="{data_id}"]', text)

    def wait_for(self, data_id: str, timeout: float = 10.0) -> bool:
        return self._need_cdp().wait_for(f'[data-id="{data_id}"]', timeout)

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

    def _need_cdp(self) -> cdp.CDP:
        if self.cdp is None:
            raise AppError("浏览器没起来（先 with App(...)）")
        return self.cdp


REPO_ROOT = Path(__file__).resolve().parents[1]

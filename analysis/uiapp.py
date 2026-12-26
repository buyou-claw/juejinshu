"""门的宿主：起真内核 + 真浏览器，按 `data-id` 点击、按 `data-test` 读数。

用法：

```python
with App(root="<临时目录>", resource_lib="<资源库目录>") as app:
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
import dataclasses
import gzip
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import warnings
from pathlib import Path
from typing import Any, Callable

from . import cdp


#: 进程里所有 `App` 攒下的「读早了」，一条不落（诊断包与 pytest 收尾都读它）。
#: 每个 `App` 自己也留一份（`App.dom_read_alerts`），这里留全量是为了让测试那一侧
#: 不必拿到实例也能判红：`conftest` 的收尾钩子只看这个列表的增量。
EARLY_READS: list[dict[str, Any]] = []

#: `App.settle()` 等的那一拍：界面每 250 ms 轮询一次内核（`docs/05` §6）。
SETTLE_SECONDS = 0.25


class AppError(RuntimeError):
    """门宿主自己的失败：内核没起来、页面没加载。"""


@dataclasses.dataclass(frozen=True)
class SnapshotWire:
    """一次 `/api/snapshot` 的**线上字节**（`tablet-p1` 票 02/03 的量尺）。

    体积、编码、压缩比只能问线上字节：解析成 dict 再看就丢掉了「17 位浮点」与 gzip 的差别，
    而那正是要收敛的东西（票 02/03 的判据要求里写死了这一条）。
    """

    status: int
    headers: dict[str, str]
    wire: bytes
    elapsed_ms: float

    @property
    def content_encoding(self) -> str:
        return (self.headers.get("content-encoding") or "").strip().lower()

    @property
    def length(self) -> int:
        """线上字节数：压缩过就是压缩后的大小。"""
        return len(self.wire)

    def body(self) -> bytes:
        """解压后的字节：认 `Content-Encoding: gzip`，其他编码原样回。"""
        if self.content_encoding == "gzip":
            return gzip.decompress(self.wire)
        return self.wire

    def text(self) -> str:
        """解压后的 JSON 文本（正则扫小数位、逐字节比对都用它）。"""
        return self.body().decode("utf-8")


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
        #: 诊断用：最近 50 个真实动作（`{"verb","id","ts"}`），`docs/05` §6 的 `step.txt` 靠它
        self.last_action: list[dict[str, Any]] = []
        #: 「输入没送达」的重试次数（`docs/05` §8：同一处持续重试 = 疑似产品竞态）
        self.retries = 0
        #: 最近一次「发出去的东西」（命令或真实输入）的时刻：`docs/05` §6 的读早了告警用它
        self._last_action_at: float | None = None
        #: 是否正处在 `wait_until` / `expect` 的多拍轮询里（那时读 DOM 本来就是等）
        self._in_wait = False
        #: 刚刚发完东西就去读 DOM 的次数（`docs/05` §6；告警之外还计数，好让诊断包带上）
        self.dom_read_alerts: list[dict[str, Any]] = []
    # -- 生命周期 ---------------------------------------------------
    @property
    def early_reads(self) -> list[dict[str, Any]]:
        """这一局里「发完动作不到 50 ms 就读 DOM」的记录（`docs/05` §6）。"""
        return list(self.dom_read_alerts)

    @property
    def touch_mode(self) -> bool:
        """这一发输入是**手指**还是鼠标（真机环把它打开；模拟环/PC 默认关）。

        `journey.run_step` 用这一位决定「右键菜单」是右键还是长按 —— 同一条旅程
        在两种宿主上走同一条用户路径，差别只在这一下输入是鼠标还是手指。
        """
        return bool(self.cdp is not None and getattr(self.cdp, "touch_mode", False))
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
        # 注册进活体名单：失败时诊断包（`docs/05` §6）只能问它要现场。
        # 放在生命周期里而不是每个 fixture 里 —— 15 个 ui 文件、24 处构造，漏一处就没现场。
        register_app(self)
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
                           timeout=self.timeout, allowed_ports=[self.port])
        self.cdp.launch()
        self.cdp.navigate(self._page_url())

    def _page_url(self) -> str:
        if self.page is None:
            return self.url
        if self.page.startswith(("http://", "https://", "file:", "data:")):
            return self.page
        return Path(self.page).resolve().as_uri()

    def close(self) -> None:
        unregister_app(self)                 # 先从诊断注册表摘下来，再收进程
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
        """收内核：Windows 趁父桩进程活着先 `taskkill /F /T` 收整棵子树，防孤儿进程占着日志。"""
        proc = self._proc
        self._proc = None
        self.pid = 0
        if proc is None:
            return
        if os.name == "nt" and proc.poll() is None:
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
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)
            return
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

    def start_kernel_only(self) -> int:
        """只起内核、**不起浏览器**，返回端口（真机环用：浏览器在那台平板上）。

        `uiapp.App` 是门与两个平板环共用的唯一缝（`tablet-p1` spec §「唯一缝」）。
        真机环要的正是「内核在 PC、浏览器在平板」这一半，所以这里把内核那一半单独开个口，
        不去复制 `_start_kernel` 的 25 行环境变量拼装（抄一份就多一个漂移点）。
        """
        self._start_kernel()
        return self.port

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
        self._last_action_at = time.monotonic()
        payload = json.dumps({"cmd": cmd, "args": args or {}}).encode("utf-8")
        request = urllib.request.Request(
            self.url + "api/command", data=payload, method="POST",
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return json.loads(exc.read() or b"{}")

    def snapshot_wire(self, accept_encoding: str | None = "gzip") -> SnapshotWire:
        """按指定 `Accept-Encoding` 拉一次 `/api/snapshot`：线上字节 + 响应头 + 耗时。

        `accept_encoding=None` = 一个 `Accept-Encoding` 头都不带，拿「改动前那一份」的基线字节
        （票 03 的回归断言、票 02 的体积对比都从这一条取）。压缩与否由响应头说话，
        这里不猜：要看解压后的东西就调 `SnapshotWire.body()/text()`。
        """
        headers = {} if accept_encoding is None else {"Accept-Encoding": accept_encoding}
        request = urllib.request.Request(self.url + "api/snapshot", headers=headers)
        started = time.monotonic()
        with urllib.request.urlopen(request, timeout=10) as resp:
            wire = resp.read()
            elapsed_ms = (time.monotonic() - started) * 1000.0
            got = {str(key).lower(): str(value) for key, value in resp.headers.items()}
            return SnapshotWire(status=int(resp.status), headers=got, wire=wire,
                                elapsed_ms=elapsed_ms)

    def cdp_metrics(self) -> dict[str, float]:
        """`Performance.getMetrics` 的读数（`LayoutCount` / `RecalcStyleCount` 等）。

        全是**累计值**：判「这一秒有没有重画」= 前后各取一次相减（票 04）。不在这里记基线，
        免得两次读数之间混进别的动作还说成是轮询的锅。
        """
        return self._need_cdp().metrics()

    def emulate_device(self, **kwargs: Any) -> dict[str, Any]:
        """模拟另一块屏：改 CSS 视口与 `devicePixelRatio`（票 05 的 2.5 倍屏）。

        转一层 `cdp.CDP.emulate_device`（`Emulation.setDeviceMetricsOverride`）；
        为什么不能靠内核的 `JJS_CAPABILITIES=dpi=2.5`，见那边的说明。
        """
        return self._need_cdp().emulate_device(**kwargs)

    def clear_emulation(self) -> None:
        """撤掉 `emulate_device` 的覆盖（回到窗口自己的视口与 DPR）。"""
        self._need_cdp().clear_emulation()

    # -- 界面动作 ---------------------------------------------------
    # -- 界面动作 ---------------------------------------------------
    #: 发完东西不到这么久就读 DOM = 「读早了」的形状（一次 4 Hz 轮询往返的量级）
    READ_TOO_SOON = 0.05

    def _guard_dom_read(self, verb: str, ident: str) -> None:
        """刚发完命令/输入不足 50 ms 就读 DOM：记一笔并告警（`docs/05` §6 的便宜守卫）。

        一次告警不等于这次一定错（同步改内核的命令，DOM 可能已经对），但它是三条 flake
        的共同形状，所以**判红交给上层**：`accept_v0` 把它写进报告并据此判红，pytest 侧由
        `conftest` 的收尾钩子判红。这里的告警只是让人在日志里一眼看到是哪一行。

        两类不告警：① 桩页面（`page=` 传了静态 HTML，没有 4 Hz 轮询，读完就是真值）；
        ② 正在 `wait_until` / `expect` 的多拍轮询里（那本来就是等）。
        """
        if self.page is not None or self._in_wait or self._last_action_at is None:
            return
        gap = time.monotonic() - self._last_action_at
        if gap >= self.READ_TOO_SOON:
            return
        self.dom_read_alerts.append({"read": verb, "id": ident,
                                     "gap_ms": round(gap * 1000, 1)})
        EARLY_READS.append(self.dom_read_alerts[-1])
        warnings.warn("发完动作 %.0f ms 就读 %s(%s)：改用 expect() 等终态（docs/05 §6）"
                      % (gap * 1000, verb, ident), UserWarning, stacklevel=3)

    def _note(self, verb: str, ident: str) -> None:
        """记一笔真实动作。只留尾部 50 条，够诊断包说清「最后动的是谁」。"""
        self.last_action.append({"verb": verb, "id": ident, "ts": round(time.time(), 3)})
        del self.last_action[:-50]
        self._last_action_at = time.monotonic()

    def _overlay_retry(self, action: Callable[[], None]) -> None:
        """跑一次真实输入；被浮层盖住就先收掉那一层，再跑一次（用户也是这么做的）。

        不这么做，那一下会打在浮层上，看着像「点了没反应」：2026-11-22 的
        `settle.again`（提示条）与 `chart.canvas`（右键被提示条吞掉）都是这一条。
        收哪一层由 `cdp.last_hit` 说了算，收法只有 `_OVERLAY_CLOSER` 一份。
        """
        try:
            action()
        except cdp.CDPError:
            closer = _OVERLAY_CLOSER.get(getattr(self.cdp, "last_hit", ""))
            if closer is None:
                raise
            self.retries += 1
            self._safe_click(closer[1], verb=closer[0])
            action()

    def click(self, data_id: str, timeout: float = 5.0) -> None:
        self._note("click", data_id)
        self._overlay_retry(lambda: self._need_cdp().click(_pick(data_id), timeout=timeout))

    def text(self, test_key: str) -> str:
        self._guard_dom_read("text", test_key)
        return self._need_cdp().text(_test_sel(test_key))

    def bounding_box(self, data_id: str) -> dict[str, float] | None:
        return self._need_cdp().bounding_box(_pick(data_id))

    def type_text(self, data_id: str, text: str) -> None:
        self._note("type", data_id)
        self._need_cdp().type_text(_pick(data_id), text)

    def wait_for(self, data_id: str, timeout: float = 10.0) -> bool:
        return self._need_cdp().wait_for(_pick(data_id), timeout)

    def wait_ui_phase(self, phase: str, *, screen: str | None = None,
                      timeout: float = 8.0) -> bool:
        """等待浏览器侧 `JJS.state.snap.phase`（及可选 `dataset.screen`）落定，避免抢跑 4 Hz 轮询。"""
        checks = [
            "!!(window.JJS && JJS.state && JJS.state.snap)",
            "JJS.state.snap.phase === %s" % json.dumps(str(phase)),
        ]
        if screen is not None:
            checks.append("document.body.dataset.screen === %s" % json.dumps(str(screen)))
        expr = " && ".join(checks)
        return self.wait_until(lambda: bool(self.eval_js(expr)), timeout=timeout)

    def wait_until(self, pred: Callable[[], bool], timeout: float = 10.0,
                   interval: float = 0.05) -> bool:
        deadline = time.monotonic() + timeout
        previous, self._in_wait = self._in_wait, True
        try:
            while time.monotonic() < deadline:
                try:
                    if pred():
                        return True
                except Exception:
                    pass
                time.sleep(interval)
            return False
        finally:
            self._in_wait = previous

    def settle(self, timeout: float = 3.0) -> None:
        """等界面走过一拍（4 Hz 轮询一轮，250 ms）。

        `docs/05` §6 的正解是等**可观测终态**（`expect()` / `wait_until`）。少数场合压根没有
        终态可等：例如「先读当前取色值，再决定往哪个颜色改」，读到的值本身就是下一步的输入。
        这时用这一条：等一拍再读，读到的就是界面自己的真值，不是上一帧的残影。
        它只等一次，不重试断言；不要拿它替代 `expect()`。
        """
        started = time.monotonic()
        self.wait_until(lambda: time.monotonic() - started >= SETTLE_SECONDS, timeout=timeout)

    def shot(self, name: str) -> Path:
        target = self._root / "screenshots" / f"{name}.png"
        return self._need_cdp().screenshot(target)

    # -- 等终态再读（`docs/05` §6：读 DOM / 照界面缓存动手之前的唯一入口）--------
    def expect(self, read: Callable[[], Any], pred: Callable[[Any], bool] | None = None,
               *, timeout: float = 8.0, what: str = "") -> Any:
        """反复调 `read()` 直到 `pred(值)` 成真，返回那个值；超时抛 `AppError` 带期望与实得。

        为什么要有这一层：界面每 250 ms 才轮询一次内核（T5），而界面自己也是**照它手里
        那份快照做决定**的（`menu.js` 的 `toggleNote` 看 `dialogs.note`）。所以「内核已经
        是某一态」离「界面画出来 / 界面知道」还差一次往返：

        * 读早一拍 → 读到上一局的文字（`chart.ruler` 的图例）；
        * 动手早一拍 → 把上一局的气泡收起来（`note.close`），而不是开出这一局的。

        2026-11-22 soak 的三条 flake 都是这一条（`docs/05` §10）。原来各用例自己写
        `sleep` / 自己的重试循环；现在读数与谓词由调用方给，等待只有这一份。
        """
        label = what or getattr(read, "__name__", "read")
        check = pred or bool
        deadline = time.monotonic() + timeout
        last: Any = None
        previous, self._in_wait = self._in_wait, True
        try:
            while True:
                try:
                    last = read()
                except Exception as exc:                     # noqa: BLE001
                    last = "%s: %s" % (type(exc).__name__, exc)   # 读不到 = 还没到终态
                else:
                    if check(last):
                        return last
                if time.monotonic() >= deadline:
                    raise AppError("%s：%.1fs 内没到终态，实得 %r" % (label, timeout, last))
                time.sleep(0.05)
        finally:
            self._in_wait = previous

    def page_snap(self, path: str) -> Any:
        """界面**手里那份快照**的一个字段（`JJS.state.snap`，点分路径，一次 eval 取回）。

        与 `snapshot()` 的分工：`snapshot()` 是内核真值（HTTP），这个是界面缓存 ——
        最多落后一次轮询、加上界面自己那条命令的一次往返。用户点下去时界面照的是缓存，
        所以门要能动它、就得两边一致再动。
        """
        keys = str(path).split(".")
        script = ("(function(){ var cur = (window.JJS && JJS.state && JJS.state.snap) || {};"
                  " var keys = %s;" % json.dumps(keys) +
                  " for (var i = 0; i < keys.length; i += 1) {"
                  "   if (cur == null) return null; cur = cur[keys[i]]; }"
                  " return cur === undefined ? null : cur; })()")
        return self.eval_js(script)

    def sync_page(self, *paths: str, timeout: float = 8.0) -> tuple[Any, ...]:
        """等界面缓存追上内核（按 `paths` 逐字段比），返回追上那一刻的界面值。

        用在「刚换了局 / 刚换了一屏，马上要按界面缓存动手」的地方：`dialogs.note` 没追平
        就点标记，会收掉上一局的气泡。
        """
        kernel = self.snapshot()
        want = tuple(_dig(kernel, path) for path in paths)
        return self.expect(lambda: tuple(self.page_snap(path) for path in paths),
                           lambda got: got == want, timeout=timeout,
                           what="界面缓存 vs 内核 %s" % (list(paths),))

    def diagnostics(self, where: str | Path, *, shot: str = "failure") -> list[Path]:
        """落一个诊断包的前四件，返回**真写成**的文件（`docs/05` §6）。

        | 文件 | 内容 |
        |---|---|
        | `snapshot.json` | 失败瞬间的 `GET /api/snapshot`（内核真值，不是页面缓存） |
        | `state.sent` | 界面发过的命令尾部（`JJS.state.sent`，最多 50 条） |
        | `kernel.log.tail` | `<JJS_ROOT>/logs/app.log` 尾部 200 行，缺了退 `kernel.err.log` |
        | `shot-<shot>.png` | 当前窗口 |
        | `dom.json` | 界面这一侧的状态：屏 / 浮层 / 关键宿主元素的节点数与盒子 |

        `dom.json` 是 2026-11-23 加的：`chart.canvas` 那次「`visible` 刚成真、下一次读
        就说找不到」—— 没有界面侧的现场，只能猜是重绘还是屏换了。现在失败瞬间
        节点数、盒子、`hold` 计数、pin 全在里头。

        单件失败不抛也不判红：诊断包是证据，不是判据（`docs/05` §6）。
        """
        target = Path(where)
        target.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []

        def put(path: Path, text: str) -> None:
            path.write_text(text, encoding="utf-8")
            written.append(path)

        try:
            put(target / "snapshot.json",
                json.dumps(self.snapshot(), ensure_ascii=False, indent=2) + "\n")
        except Exception:                                        # noqa: BLE001
            pass
        try:
            sent = self.eval_js("JSON.stringify((window.JJS && JJS.state"
                                " && JJS.state.sent) || [])")
            put(target / "state.sent", str(sent or "[]") + "\n")
        except Exception:                                        # noqa: BLE001
            pass
        try:
            put(target / "kernel.log.tail", self._log_tail())
        except Exception:                                        # noqa: BLE001
            pass
        try:
            put(target / "dom.json",
                json.dumps(self._dom_state(), ensure_ascii=False, indent=2) + "\n")
        except Exception:                                        # noqa: BLE001
            pass
        try:
            written.append(self._need_cdp().screenshot(target / ("shot-%s.png" % shot)))
        except Exception:                                        # noqa: BLE001
            pass
        return written

    #: `dom.json` 里逐个报的宿主元素：画布 / 右键菜单 / 气泡 / 下单框 / 提示条
    _DOM_PROBES = ("chart.canvas", "chart.menu", "note.bubble", "order.dialog", "app.toast")

    def _dom_state(self) -> dict[str, Any]:
        """界面这一侧的状态（一次 eval 拿全；`diagnostics` 的 `dom.json` 用它）。"""
        script = ("(function(){ var ids = %s; var out = {ids: {}}; ids.forEach(function (id) {"
                  "  var nodes = Array.from(document.querySelectorAll('[data-id=\"'+id+'\"]'));"
                  "  out.ids[id] = nodes.map(function (el) {"
                  "    var r = el.getBoundingClientRect();"
                  "    return {w: Math.round(r.width), h: Math.round(r.height),"
                  "            hidden: !!el.hidden, connected: el.isConnected}; }); });"
                  "  var s = (window.JJS && JJS.state) || {};"
                  "  out.screen = document.body.dataset.screen || '';"
                  "  out.pinned = s.pinned === undefined ? null : s.pinned;"
                  "  out.hold = Number(s.hold || 0);"
                  "  out.focus = String((document.activeElement && "
                  "    (document.activeElement.getAttribute('data-id') || "
                  "     document.activeElement.tagName)) || '');"
                  "  out.last_action = %s;"
                  "  out.read_too_soon = %s;"
                  "  return JSON.stringify(out); })()"
                  % (json.dumps(list(self._DOM_PROBES)),
                     json.dumps(self.last_action[-6:]),
                     json.dumps(self.dom_read_alerts[-5:])))
        return json.loads(self.eval_js(script) or "{}")

    def _log_tail(self, lines: int = 200) -> str:
        """内核日志尾部：`app.log` 优先（产品自己那份），没有就退 `kernel.err.log`。"""
        for name in ("app.log", "kernel.err.log"):
            path = self._root / "logs" / name
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                return "\n".join(text.splitlines()[-lines:]) + "\n"
        return self._kernel_log_tail()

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
        self._guard_dom_read("value", data_id)
        raw = self._need_cdp().eval_js(
            "(document.querySelector(%s) || {}).value" % json.dumps(_pick(data_id)))
        return "" if raw is None else str(raw)

    def attr(self, data_id: str, name: str) -> Any:
        self._guard_dom_read("attr", data_id)
        return self._need_cdp().eval_js(
            "(document.querySelector(%s) || {}).getAttribute(%s)"
            % (json.dumps(_pick(data_id)), json.dumps(name)))

    def body_text(self) -> str:
        self._guard_dom_read("body_text", "body")
        return str(self._need_cdp().eval_js("document.body.innerText") or "")

    def press(self, key: str, times: int = 1, modifiers: int = 0) -> None:
        """真键盘事件（`Input.dispatchKeyEvent`）：方向键、Enter、Esc、Ctrl+A 都走这条。

        `modifiers` 是 CDP 的位掩码：Alt=1 / Ctrl=2 / Meta=4 / Shift=8。
        带修饰键时按 `rawKeyDown` 发（**不带 `text`**）：否则 Chromium 会把 `text`
        当字符插进焦点元素里 —— `Ctrl+A` 会在 textarea 里先打进一个 `a`
        （实测把理由写成了「a跌破均线减仓」）。
        """
        self._note("press", key)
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
        """把输入框清空后换成 `text`：点进去 → Ctrl+A → 打字（与用户手改一致）。

        真平板（Android Edge）不认 `Ctrl+A`：`modifiers=2` 被忽略，输入框里原有内容留在前面，
        `insertText` 只能追加。2026-11-28 在 M367FC 上实测一次：数量框从 `2900` 变成 `2900100`，
        下单被内核判超量、界面顺手把对话框关掉，于是看起来像「点了提交没反应」。
        所以这里先看选区是否真的全选，没选上就按真实退格键删干净（还是键盘，不是改 `.value`）。
        """
        selector = _pick(data_id)
        conn = self._need_cdp()
        conn.settle(selector)
        conn.eval_js("document.querySelector(%s).focus()" % json.dumps(selector))
        self.press("a", modifiers=2)
        selected = conn.eval_js(
            "(function(){var el=document.querySelector(%s);"
            "if(!el) return true;"
            "var n=(el.value===undefined?'':String(el.value)).length;"
            "return n===0 || (el.selectionStart===0 && el.selectionEnd===n);})()"
            % json.dumps(selector))
        if not selected:
            current = conn.eval_js(
                "(function(){var el=document.querySelector(%s);"
                "return el && el.value!==undefined ? String(el.value).length : 0;})()"
                % json.dumps(selector))
            self.press("Backspace", times=int(current or 0))
        self.type_text(data_id, text)
        # 打完字把焦点放掉（等于用户点了一下别处 / 按了「完成」）。
        # 为什么必须做：真平板上输入框一聚焦就弹软键盘，**可视视口**比布局视口矮
        # （2026-11-28 实测 innerH 780 / visualViewport.height 726），而
        # `Input.dispatchTouchEvent` 的坐标是按可视视口解释的 —— 键盘还开着时，
        # 按布局坐标算出「提交」的点击会偏 54 px 落到背景上，界面把对话框关掉（送了 order.cancel），
        # 看起来就是「点了提交没反应」。PC 上没有软键盘，这一步是空转。
        conn.eval_js("(function(){var el=document.activeElement; if(el&&el.blur) el.blur();"
                     "return null})()")
        self.settle(0.2)

    def wheel(self, data_id: str, delta: int = -120) -> None:
        """真滚轮：派到元素中心（`Input.dispatchMouseEvent` type=mouseWheel）。"""
        self._note("wheel", data_id)
        with self._frozen():
            self._overlay_retry(lambda: self._wheel_unfrozen(data_id, delta))

    def _wheel_unfrozen(self, data_id: str, delta: int) -> None:
        x, y = self._need_cdp().aim(_pick(data_id))
        self._need_cdp()._send("Input.dispatchMouseEvent", {
            "type": "mouseWheel", "x": x, "y": y,
            "deltaX": 0, "deltaY": int(delta), "button": "none", "buttons": 0,
        })

    def right_click(self, data_id: str) -> None:
        """真右键：按下/抬起都在元素中心，浏览器自己合成 `contextmenu`。"""
        self._note("right_click", data_id)
        with self._frozen():
            self._overlay_retry(lambda: self._right_click_unfrozen(data_id))

    def _right_click_unfrozen(self, data_id: str) -> None:
        x, y = self._need_cdp().aim(_pick(data_id))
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

        派发期间按住重绘（`cdp.click_at`）：`chart.js` 的重画是 `svg.innerHTML = ...`，
        按下与抬起之间被换掉一次，浏览器就一个 `click` 都不合成（2026-11-28 的
        `test_draw_ui` 全量偶发就是这么丢的点，见 `docs/05` §10）。
        """
        self._note("click_xy", "%s,%s" % (round(x, 1), round(y, 1)))
        self._need_cdp().click_at(x, y, count=count)

    def double_click(self, selector_or_id: str) -> None:
        """在元素中心双击（`click_xy(count=2)` 的便捷写法）。"""
        with self._frozen():
            self._overlay_retry(lambda: self._double_click_unfrozen(selector_or_id))

    # ── P2：触摸手势（模拟环用；真机环走同一个 `cdp` 接口，只是没有合成这一步）──
    # 一条手势 = 一串 `Input.dispatchTouchEvent`。整套都**按住重绘**：4 Hz 重绘会在
    # 「按下」与「抬起」之间换掉 `svg.chart-svg` 的 innerHTML，pointerup 就丢了
    # （`cdp.click_at` 的注释记着鼠标那次的 40/40 丢）。手势层把捕获挂在宿主上，
    # 这里再按住一道，两处一起保证「一次拖拽从头到尾是一串连续事件」。
    def touch_press(self, x: float, y: float) -> None:
        """按住（`touchStart`）。与 `touch_move`/`touch_release` 配套：读「按住时的准星读数」要用它。"""
        self._note("touch_press", "%s,%s" % (round(x, 1), round(y, 1)))
        page = self._need_cdp()
        page._hold(True)
        try:
            page.touch_press(x, y)
        except Exception:
            page._hold(False)
            raise

    def touch_move(self, x: float, y: float) -> None:
        """按住时移动（`touchMove`）。"""
        self._need_cdp().touch_move(x, y)

    def touch_release(self) -> None:
        """抬起（`touchEnd`）并把重绘闸松开（松开那一拍会补画一帧）。"""
        page = self._need_cdp()
        try:
            page.touch_release()
        finally:
            page._hold(False)

    def touch_tap_at(self, x: float, y: float) -> None:
        """在视口坐标轻点一下（真触摸，不是鼠标）。"""
        self._note("touch_tap", "%s,%s" % (round(x, 1), round(y, 1)))
        page = self._need_cdp()
        page._hold(True)
        try:
            page.tap_at(x, y)
        finally:
            page._hold(False)

    def touch_drag(self, x0: float, y0: float, x1: float, y1: float, *, steps: int = 8) -> None:
        """单指从 `(x0,y0)` 拖到 `(x1,y1)`（平移 / 画线取点 / 拖手柄都用它）。"""
        self._note("touch_drag", "%s,%s→%s,%s" % (round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)))
        page = self._need_cdp()
        page._hold(True)
        try:
            page.touch_drag(x0, y0, x1, y1, steps=steps)
        finally:
            page._hold(False)

    def touch_pinch(self, cx: float, cy: float, d0: float, d1: float, *, steps: int = 8) -> None:
        """双指以 `(cx,cy)` 为中点，指间距 `d0 → d1`（变大 = 放大）。"""
        self._note("touch_pinch", "%s,%s %s→%s" % (round(cx, 1), round(cy, 1), d0, d1))
        page = self._need_cdp()
        page._hold(True)
        try:
            page.touch_pinch(cx, cy, d0, d1, steps=steps)
        finally:
            page._hold(False)

    def touch_long_press(self, x: float, y: float, *, ms: int = 700) -> None:
        """按住不动 `ms` 毫秒（长按 600ms 那条判据）。"""
        self._note("touch_long", "%s,%s %sms" % (round(x, 1), round(y, 1), ms))
        page = self._need_cdp()
        page._hold(True)
        try:
            page.touch_long_press(x, y, ms=ms)
        finally:
            page._hold(False)

    def _double_click_unfrozen(self, selector_or_id: str) -> None:
        x, y = self._need_cdp().aim(_pick(selector_or_id))
        self.click_xy(x, y, count=2)

    def commit_value(self, data_id: str, value: str) -> None:
        """给滑杆/取色器（或 `accept_v0` 等既有宿主测试）设值并提交 `input` + `change`。"""
        sel = _pick(data_id)
        self._note("commit", data_id)
        ok = self._need_cdp().eval_js(
            "(() => { const el = document.querySelector(%s);"
            " if (!el) return false;"
            " el.focus();"
            " el.value = %s;"
            " el.dispatchEvent(new Event('input', {bubbles: true}));"
            " el.dispatchEvent(new Event('change', {bubbles: true}));"
            " return true; })()" % (json.dumps(sel), json.dumps(str(value))))
        if not ok:
            raise RuntimeError("commit_value 找不到目标元素：%s" % data_id)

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

    # -- 会话复位（`docs/05` §5：进入 ui 用例之前必须回到「能开下一局」的首页）-----
    def reset_to_home(self, *, timeout: float = 20.0, tries: int = 3) -> None:
        """回到 `phase=idle` + `screen=home` + `pinned=null`。全程真点击。

        三条终态互相牵着，顺序不能换（`app.js` 的 `setScreen` / `applySnapshot`）：

        * `nav.home` **只切屏**，而且默认会把 `state.pinned` 置成 `"home"`；
        * `pinned` 只在相位变化时回落 null（`applySnapshot` 里的 `if (changed)`），
          或者由 `nav.back`（`goBack`）在落回相位屏时清掉；
        * `phase` 只有内核改得动 —— 训练中走「结束并结算 → 放弃」，复盘中走「再来一局」，
          两者都是真按钮（`session.finish` / `settle.again`）。

        所以顺序是：收浮层 → 清 pin → 结束这一局 → 对齐屏幕。失败抛 `AppError` 并带现场。
        """
        last: dict[str, Any] = {}
        for _attempt in range(max(1, int(tries))):
            self._close_overlays()
            state = self._home_state()
            if state["phase"] is None:
                self.wait_until(lambda: self._home_state()["phase"] is not None,
                                timeout=min(10.0, timeout))
                state = self._home_state()
            if state["ok"]:
                return
            last = state

            if state["pinned"] is not None:                   # 挂别的屏上：退回相位屏
                self._safe_click("nav.back")
                state = self._home_state()
                if state["ok"]:
                    return

            if state["phase"] == "training":
                self._end_training(timeout=timeout)
            elif state["phase"] == "reviewing":
                self._safe_click("settle.again")
                self.wait_until(lambda: self._home_state()["phase"] == "idle", timeout=timeout)

            state = self._home_state()
            if state["ok"]:
                return
            if state["screen"] != "home":
                if not (self._safe_click("nav.home")
                        and self.wait_until(lambda: self._home_state()["screen"] == "home",
                                            timeout=timeout)):
                    self._safe_click("nav.back")
                    self.wait_until(lambda: self._home_state()["screen"] == "home", timeout=timeout)
                if self._home_state()["pinned"] is not None:
                    self._safe_click("nav.back")
            last = self._home_state()
            if last["ok"]:
                return

        raise AppError("回首页失败：%s；最近动作 %s"
                       % (_describe_home(last), self.last_action[-6:]))

    def click_until(self, data_id: str, pred: Callable[[], bool], *,
                    tries: int = 3, per: float = 8.0) -> bool:
        """点一下、等 `pred` 成真；没成真就再来一次（最多 `tries` 次），返回成没成。

        只重试**输入没送达**：按下的那一帧目标被浮层/重绘挪走了，界面看起来「点了没反应」
        （T5）。断言不在重试范围内 —— 谓词不真就是没送到，不拿放宽谓词换绿（`docs/05` §8）。
        每多试一次记一笔 `self.retries`。
        """
        for attempt in range(max(1, int(tries))):
            try:
                self.click(data_id, timeout=1.5)
            except cdp.CDPError:                 # 这一帧读不到可见盒子：当输入没送达
                self.retries += 1
                continue
            if self.wait_until(pred, timeout=per):
                return True
            if attempt + 1 < max(1, int(tries)):
                self.retries += 1
        return False

    def _home_state(self) -> dict[str, Any]:
        """一次 eval 拿全三条终态 + 还开着哪些浮层（分两次读会被 4 Hz 重绘换掉，T5）。"""
        raw = self.eval_js(_HOME_PROBE) or {}
        phase, screen, pinned = raw.get("phase"), raw.get("screen"), raw.get("pinned")
        return {"phase": phase, "screen": screen, "pinned": pinned,
                "overlays": list(raw.get("overlays") or []),
                "ok": phase == "idle" and screen == "home" and pinned is None}

    def _close_overlays(self, *, timeout: float = 10.0) -> list[str]:
        """收掉挡在前面的浮层，返回真收掉的。判据取自 `_home_state` 的同一次读数。"""
        closed: list[str] = []
        for ident in self._home_state()["overlays"]:
            verb, target = _OVERLAY_CLOSER[ident]
            if self._safe_click(target, verb=verb):
                closed.append(ident)
                self.wait_until(lambda name=ident: name not in self._home_state()["overlays"],
                                timeout=timeout)
        return closed

    def _end_training(self, *, timeout: float = 20.0) -> None:
        """训练中结束这一局：`session.finish` → 三选一 → `confirm.abandon`。"""
        if not self.click_until("session.finish", lambda: self._dialog_open("confirm.dialog"),
                                tries=3, per=5.0):
            return
        self._safe_click("confirm.abandon")
        self.wait_until(lambda: self._home_state()["phase"] == "idle", timeout=timeout)

    def _dialog_open(self, data_id: str) -> bool:
        return bool(self.eval_js(
            "(() => { const el = document.querySelector(%s);"
            " if (!el || el.hidden) return false;"
            " const r = el.getBoundingClientRect();"
            " return r.width > 0 && r.height > 0; })()" % json.dumps(_sel(data_id))))

    def _safe_click(self, target: str, *, verb: str = "click",
                    timeout: float = 0.6) -> bool:
        """点一下，把「这一帧读不到/点不动」当常态返回 False，不抛。

        预算故意给得短：`_OVERLAY_CLOSER` 里那些按钮有一半在当下这一屏上并不存在
        （「退回上一屏」在首页没有），拿默认的 5 秒去等一个本来就不该出现的按钮，
        `reset_to_home` 会白等好几秒。
        """
        try:
            if verb == "press":
                self.press(target)
            else:
                self.click(target, timeout=timeout)
            return True
        except (AppError, cdp.CDPError):
            self.retries += 1
            return False


REPO_ROOT = Path(__file__).resolve().parents[1]

#: 活着的宿主实例（`docs/05` §6：失败时诊断包要问最近一个还活着的 App 要现场）。
#: 放在这里而不是 `conftest` 里：pytest 按 basename 加载 conftest，测试文件若 `from
#: analysis.tests import conftest` 会拿到**第二个**模块对象，注册表就分家了（实测踩过）。
_LIVE_APPS: list["App"] = []


def register_app(app: "App") -> None:
    """fixture 起来时注册。共享实例（3b）也走这一条。"""
    if app not in _LIVE_APPS:
        _LIVE_APPS.append(app)


def unregister_app(app: "App") -> None:
    try:
        _LIVE_APPS.remove(app)
    except ValueError:
        pass


def current_app() -> "App | None":
    return _LIVE_APPS[-1] if _LIVE_APPS else None

#: 浮层 → 收掉它的那一下。键同时是 `_HOME_PROBE` 的探针清单（不另抄一份）。
#: 收法照 `accept_v0.ensure_clean` 的真实按钮走（那套是在门的四十步里磨出来的）。
_OVERLAY_CLOSER: dict[str, tuple[str, str]] = {
    "app.toast": ("click", "app.toast"),          # 提示条盖住操作条：点它自己就收了
    "archive.detail": ("click", "archive.close"),
    "tools.window": ("click", "tools.close"),
    "chart.settings.panel": ("click", "chart.settings.close"),
    "mark.editor.panel": ("click", "mark.cancel"),
    "chart.indicator.panel": ("click", "chart.indicator.menu"),
    "order.dialog": ("click", "order.cancel"),
    "theme.tweaks": ("click", "theme.tweaks.close"),
    "chart.menu": ("press", "Escape"),
}

#: 三条终态 + 还开着哪些浮层，**一次 eval 拿全**（T5：分两次读会被 4 Hz 重绘换掉）
_HOME_PROBE = """(() => {
  const ids = %s;
  const s = (window.JJS && JJS.state) || {};
  const snap = s.snap || {};
  const open = ids.filter(function (id) {
    const el = document.querySelector('[data-id="' + id + '"]');
    if (!el || el.hidden) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  });
  return {phase: snap.phase === undefined ? null : snap.phase,
          screen: document.body.dataset.screen || null,
          pinned: s.pinned === undefined ? null : s.pinned,
          overlays: open};
})()""" % json.dumps(sorted(_OVERLAY_CLOSER))


def _describe_home(state: dict[str, Any]) -> str:
    """`reset_to_home` 失败时的现场：三条终态各是多少、谁还开着。"""
    return "phase=%r screen=%r pinned=%r 还开着=%r" % (
        state.get("phase"), state.get("screen"), state.get("pinned"),
        state.get("overlays") or [])


def _sel(data_id: str) -> str:
    """`data-id` → 选择器。控件编号不含引号（`docs/03` §6 的字符集），直接拼。"""
    return f'[data-id="{data_id}"]'


def _dig(source: Any, path: str) -> Any:
    """快照里按点分路径取值（`dialogs.note` / `chart.ruler`），取不到给 `None`。"""
    cur: Any = source
    for key in str(path).split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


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
    # P2：`← →` 是平移（`docs/02` §7.4 / §7.1）。以前只登记了上下，横向两键按不了 ——
    # 门里要证明「平板单指拖」与「PC 按 ←」走的是同一个渲染偏移。
    "ArrowLeft": {"key": "ArrowLeft", "code": "ArrowLeft", "windowsVirtualKeyCode": 37,
                  "nativeVirtualKeyCode": 37},
    "ArrowRight": {"key": "ArrowRight", "code": "ArrowRight", "windowsVirtualKeyCode": 39,
                   "nativeVirtualKeyCode": 39},
    "Enter": {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13,
              "nativeVirtualKeyCode": 13, "text": "\r", "unmodifiedText": "\r"},
    "Escape": {"key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27,
               "nativeVirtualKeyCode": 27},
    "Tab": {"key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9,
            "nativeVirtualKeyCode": 9},
    " ": {"key": " ", "code": "Space", "windowsVirtualKeyCode": 32,
          "nativeVirtualKeyCode": 32, "text": " ", "unmodifiedText": " "},
    # 真平板清空输入框用（Android 不认 Ctrl+A，见 `fill` 的说明）
    "Backspace": {"key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8,
                  "nativeVirtualKeyCode": 8},
}

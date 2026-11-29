# -*- coding: utf-8 -*-
"""PC 容器：起内核 → 开 Edge 应用窗口 → 关窗收摊（docs/03 §1 / §3）。

两种启动方式（都能用）：

    python juejinshu\\launcher.py          # 直接跑文件（不依赖包结构）
    python -m juejinshu                    # 由 __main__ 转进来（内核合入后可用）

做四件事：

1. 起内核：子进程 `python -m juejinshu serve --port 0`，环境变量里塞 `JJS_READY_FILE`；
2. 等端口：轮询那个文件，最多 `--timeout` 秒（内核写的是实际端口，端口 0 = 随机）；
3. 开窗口：`msedge.exe --app=<url> --window-size=1440,900`，位置按屏幕居中；
4. 收摊：窗口关掉（Edge 进程退出）→ 终止内核；Ctrl+C 同样走收摊。

`wait_port_closed(port, budget=5.0)` 是收摊的确认口径：在预算内**等**端口连不上（后台进程退出
本来就该等），预算耗尽才失败 —— 别在 `run()` 返回后立刻连一次来赌窗口期（票 03）。

内核还没进分支时（找不到 `juejinshu\\__main__.py`）给一句中文说明，不抛栈。
界面文件在 `juejinshu/ui/`，容器不碰界面代码，也不读界面数据。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

WINDOW_SIZE = (1440, 900)  # docs/03 §1：PC 容器固定窗口尺寸
READY_TIMEOUT = 20.0
BROWSER_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)
NO_KERNEL_TEXT = (
    "内核还没就位：找不到 {main}。\n"
    "界面已经做好了，在 {ui}。等内核（01 号票）合进分支后，这里会自动接上。\n"
    "想先看界面：直接打开原型 design\\ui-lab\\index.html。"
)


# --------------------------------------------------------------- 路径与环境


def repo_root() -> Path:
    """仓库根：本文件在 <root>/juejinshu/launcher.py。"""
    return Path(__file__).resolve().parent.parent


def ui_dir() -> Path:
    return repo_root() / "juejinshu" / "ui"


def kernel_main() -> Path:
    return repo_root() / "juejinshu" / "__main__.py"


def jjs_root() -> Path:
    """运行期数据根（docs/03 §3）：JJS_ROOT 或 <仓库>\\cache。"""
    env = os.environ.get("JJS_ROOT")
    root = Path(env) if env else repo_root() / "cache"
    root.mkdir(parents=True, exist_ok=True)
    return root


def kernel_env(ready_file: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["JJS_READY_FILE"] = str(ready_file)
    env["JJS_PORT"] = "0"
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


# --------------------------------------------------------------- 内核子进程


def kernel_available() -> bool:
    return kernel_main().is_file()


def spawn_kernel(ready_file: Path, log_file: Path, port: int | None = 0) -> subprocess.Popen:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log = log_file.open("w", encoding="utf-8", errors="replace")
    return subprocess.Popen(
        [sys.executable, "-m", "juejinshu", "serve", "--port", str(0 if port is None else port)],
        cwd=str(repo_root()),
        env=kernel_env(ready_file),
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def read_ready_port(ready_file: Path) -> int | None:
    """`JJS_READY_FILE` 里写的是内核实际监听的端口。写坏了就当没就绪。"""
    try:
        text = ready_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text:
        return None
    if text.startswith("{"):
        try:
            port = int(json.loads(text).get("port"))
        except (ValueError, TypeError, json.JSONDecodeError):
            return None
        return port if port > 0 else None
    try:
        port = int(text.split()[0])
    except (ValueError, IndexError):
        return None
    return port if port > 0 else None


def wait_ready(ready_file: Path, proc: subprocess.Popen, timeout: float = READY_TIMEOUT) -> int | None:
    """等内核报端口。内核先退出的话立刻返回 None（不用干等到超时）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        port = read_ready_port(ready_file)
        if port:
            return port
        if proc.poll() is not None:
            return None
        time.sleep(0.05)
    return None


def stop_kernel(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


# --------------------------------------------------------------- 收摊确认


PORT_CLOSE_BUDGET = 5.0  # 票 03：收摊是「等它关」，不是「断言已经关了」
CLOSE_POLL_INTERVAL = 0.05


@dataclass(frozen=True)
class PortWatch:
    """一次「等端口关掉」的读数：关没关、等了多久、最后一次连上是哪一刻。

    `last_alive_at` 是 epoch 秒（`None` = 一次都没连上）：成功时是关掉前最后一次连上，
    失败时就是「还在监听」的那一刻 —— 判红的人凭它分辨「没关掉」和「关得慢」；
    `polls` 是连了几次，`waited` 是从开始等到判定那一刻的秒数。
    """

    port: int
    closed: bool
    waited: float
    last_alive_at: float | None
    polls: int

    def _last_alive_text(self) -> str:
        if self.last_alive_at is None:
            return "一次都没连上"
        stamp = time.strftime("%H:%M:%S", time.localtime(self.last_alive_at))
        return "{}.{:03d}".format(stamp, int((self.last_alive_at % 1) * 1000))

    def describe(self) -> str:
        """给看判红的人一句话：端口、等了多久、最后一次连上（docs/05 §8 的「带上最后读到的值」）。"""
        if self.closed:
            return "端口 {} 在 {:.2f} s 后连不上了（轮询 {} 次；最后一次连上 {}）".format(
                self.port, self.waited, self.polls, self._last_alive_text()
            )
        return (
            "端口 {} 等了 {:.1f} s 还是连得上（预算耗尽；轮询 {} 次；最后一次连上 {}）"
            "—— 内核没关掉，或者关得比预算慢".format(
                self.port, self.waited, self.polls, self._last_alive_text()
            )
        )


def wait_port_closed(
    port: int,
    budget: float = PORT_CLOSE_BUDGET,
    host: str = "127.0.0.1",
    interval: float = CLOSE_POLL_INTERVAL,
) -> PortWatch:
    """在 `budget` 秒内等 `port` 变成连不上（票 03 的去抖；docs/05 §8 的「等状态到达」）。

    收摊本来就是一个后台进程退出：`run()` 返回后立刻连一次，是在赌「信号到释放端口」的窗口期，
    机器忙时窗口期变长，于是与改动无关地红。这里改成等待 ——

    - 连不上即返回 `closed=True`，带上「多久之后关的」；
    - 预算耗尽返回 `closed=False`，带上端口与最后一次连接成功的时刻。

    预算固定 5 s，**不是「永远够」**：耗尽仍然要红，那才是真的没关掉内核。
    """
    started = time.monotonic()
    deadline = started + max(0.0, budget)
    last_alive_at: float | None = None
    polls = 0
    while True:
        polls += 1
        left = deadline - time.monotonic()
        # 单次尝试不能吃掉整个预算：预算越紧，超时越短（真监听时握手是 0 秒，不用等）。
        attempt = min(0.2, left) if left > 0 else 0.02
        try:
            conn = socket.create_connection((host, port), timeout=max(0.02, attempt))
        except OSError:
            # 连不上就说明它不再服务：本机上「没人监听」是 SYN 被丢掉后超时（= OSError），
            # 别处可能直接拒绝（也是 OSError），两种都算关。能证明还在监听的只有「连上了」。
            return PortWatch(port, True, time.monotonic() - started, last_alive_at, polls)
        conn.close()
        last_alive_at = time.time()
        left = deadline - time.monotonic()
        if left <= 0:
            return PortWatch(port, False, time.monotonic() - started, last_alive_at, polls)
        time.sleep(min(interval, left))


# ------------------------------------------------------------------ 窗口


def screen_size() -> tuple[int, int]:
    try:
        import ctypes

        user32 = ctypes.windll.user32
        width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        if width > 0 and height > 0:
            return width, height
    except Exception:
        pass
    return 1920, 1080


def center_position(
    screen: tuple[int, int] = (1920, 1080), size: tuple[int, int] = WINDOW_SIZE
) -> tuple[int, int]:
    """窗口居中；屏幕比窗口还小时贴左上角，别把标题栏顶到屏幕外。"""
    x = max(0, (screen[0] - size[0]) // 2)
    y = max(0, (screen[1] - size[1]) // 2)
    return x, y


def pick_browser() -> Path | None:
    env = os.environ.get("JJS_BROWSER")
    if env and Path(env).is_file():
        return Path(env)
    for candidate in BROWSER_CANDIDATES:
        if Path(candidate).is_file():
            return Path(candidate)
    return None


def build_browser_args(
    browser: Path, url: str, position: tuple[int, int] = (0, 0), profile: Path | None = None
) -> list[str]:
    args = [
        str(browser),
        f"--app={url}",
        f"--window-size={WINDOW_SIZE[0]},{WINDOW_SIZE[1]}",
        f"--window-position={position[0]},{position[1]}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate,msEdgeIdentity",
    ]
    if profile is not None:
        args.append(f"--user-data-dir={profile}")
    return args


def open_window(url: str) -> int:
    """开应用窗口并等它关掉；返回进程退出码。"""
    browser = pick_browser()
    if browser is None:
        print(
            "找不到 Microsoft Edge（msedge.exe）。\n"
            "装了 Edge 就能直接开窗；也可以用环境变量 JJS_BROWSER 指定浏览器路径。\n"
            f"界面地址是 {url} —— 可以先手动在浏览器里打开它。",
            flush=True,
        )
        return 1
    profile = jjs_root() / "container" / "edge-profile"
    profile.mkdir(parents=True, exist_ok=True)
    args = build_browser_args(browser, url, center_position(screen_size()), profile)
    proc = subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return proc.wait()


# ------------------------------------------------------------------ 主流程


def fail_no_kernel() -> int:
    print(
        NO_KERNEL_TEXT.format(main=kernel_main(), ui=ui_dir()),
        flush=True,
    )
    return 2


def tail(path: Path, lines: int = 12) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(text[-lines:])


def run(timeout: float = READY_TIMEOUT, port: int | None = None, open_browser: bool = True) -> int:
    """起内核 → 开窗 → 收摊。`__main__` 的 `run` 子命令转到这里（`--no-browser` 只起内核）。"""
    if not kernel_available():
        return fail_no_kernel()

    ready_file = Path(tempfile.mkdtemp(prefix="jjs-ready-")) / "port.txt"
    log_file = jjs_root() / "logs" / "kernel-stdout.log"
    proc = None
    try:
        proc = spawn_kernel(ready_file, log_file, port)
        actual = wait_ready(ready_file, proc, timeout)
        if not actual:
            print("内核没起来：{} 秒内没拿到端口。".format(int(timeout)), flush=True)
            print("日志：{}".format(log_file), flush=True)
            snippet = tail(log_file)
            if snippet:
                print("最后几行：\n" + snippet, flush=True)
            return 1
        url = "http://127.0.0.1:{}/".format(actual)
        print("内核就绪：{}（进程 {}）".format(url, proc.pid), flush=True)
        if not open_browser:
            print("按 --no-browser 只起内核；Ctrl+C 收摊。", flush=True)
            proc.wait()
            return 0
        open_window(url)
        return 0  # 关窗就是正常收摊，不算失败
    except KeyboardInterrupt:
        return 0
    finally:
        stop_kernel(proc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="juejinshu", description="掘金鼠双盲测试 · PC 容器")
    parser.add_argument("--timeout", type=float, default=READY_TIMEOUT, help="等内核报端口的秒数")
    parser.add_argument("--port", type=int, default=None, help="内核端口，0=随机（默认）")
    parser.add_argument("--no-browser", action="store_true", help="只起内核，不开窗口")
    parser.add_argument("--print-plan", action="store_true", help="只打印将要做什么，不起进程")
    args = parser.parse_args(argv)

    if args.print_plan:
        ready = Path(tempfile.gettempdir()) / "jjs-ready-plan" / "port.txt"
        print("内核可用：{}".format(kernel_available()))
        print("内核命令：{} -m juejinshu serve --port {}".format(
            sys.executable, 0 if args.port is None else args.port))
        print("就绪文件：{}".format(ready))
        browser = pick_browser()
        print("浏览器：{}".format(browser or "（没找到 msedge.exe）"))
        screen = screen_size()
        print("窗口：{}x{} 位置 {}".format(WINDOW_SIZE[0], WINDOW_SIZE[1], center_position(screen)))
        print("界面目录：{}".format(ui_dir()))
        return 0

    return run(args.timeout, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())

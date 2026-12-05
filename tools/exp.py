# -*- coding: utf-8 -*-
"""体验启动器：一条命令把「掘金鼠双盲测试」跑起来，带场景预设与自检（不入产品包）。

为什么需要它
------------
产品自己的入口 `python -m juejinshu`（= `juejinshu/launcher.py`）只做三件事：起内核、
开 Edge、关窗收摊。但它**不认资源库在哪**：四跳探测（`docs/03` §3）只看环境变量与
`<数据根>\\resource_lib`、`<仓库>\\resource_lib`，而本机 7 GB 的资源库在 v1 主 clone
`<v1 仓库>\\resource_lib` 里 —— 于是直接跑出来的首屏是「找不到行情
资源库」错误态，体验验证从第一步就卡住。

本脚本在容器外面补三件事，产品代码一行不改：

1. **定位资源库**：`--lib` → `YF_RESOURCE_LIB`/`JJS_RESOURCE_LIB` → `<根>\\resource_lib`
   → `<仓库>\\resource_lib` → v1 仓库（`JJS_V1_ROOT` 或 `<v1 仓库>` 默认位置），
   判据与内核一致（目录里有 `coverage.db`）。找到就把 `JJS_RESOURCE_LIB` 传给内核。
2. **场景预设**：一组 `config.json` + `theme.json` 的取值（跨度/资金/做空/主题），
   外加「起完内核自动 `train.start`」——省掉每次体验都要手点 5 个参数卡。
3. **自检**：`--check` 起内核 → 读 `/api/health`、`/api/snapshot` → 需要开局的场景再发
   一条 `train.start` → 打印一张表，退出码即结论（`0` 可用 / `1` 产品问题 / `2` 环境问题）。

用法
----
```
python tools\\exp.py                       # 默认场景 onboard：首页参数卡，日间
python tools\\exp.py train                 # 直接进训练屏
python tools\\exp.py night --fresh         # 夜间 + 清掉 config/theme/records 重来
python tools\\exp.py quick --root .tmp\\q  # 40 天短局，运行期数据落在隔离目录
python tools\\exp.py --check --all         # 7 个场景逐个起一遍，一张表给结论
python tools\\exp.py --check --all --skip-missing-lib --report cache\\.gate\\smoke.json
                                           # 接线用法（`gate.py --lane fast` 的第一步）：
                                           # 缺库时跳过并说明（退 0），结论落一份给门读
python tools\\exp.py --print-plan          # 只看探测结果与将要做的事，不起进程
```

约定
----
* 只用标准库；T1（控制台 GBK）靠模块顶部 `sys.stdout.reconfigure`。
* 运行期数据仍走产品自己的 `JJS_ROOT`（默认 `<仓库>\\cache`），`--root` 只是换一个根，
  两个根可以同时开（各自的 config/theme/records 互不影响）。
* 不写产品代码、不改 `docs/03` 契约；窗口复用 `juejinshu/launcher.py` 的同一套参数，
  容器改了尺寸这里自动跟着改。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 控制台三件在 `tools/_console.py`（评审 R1 §10）：`exp` / `patch_roundtrip` / `probe_device`
# 各抄过一份，连分隔线默认宽度都不一样（64 / 68 / 72）。
from tools._console import rule, say, utf8_console, width   # noqa: E402

utf8_console()

from juejinshu import launcher as container          # noqa: E402 — 复用窗口/进程工具
from juejinshu.core import config as config_mod      # noqa: E402
from juejinshu.core import theme as theme_mod        # noqa: E402
from juejinshu.data import resource as resource_mod  # noqa: E402

VERSION = "1.0"
DEFAULT_SCENARIO = "onboard"
DEFAULT_ROOT = ROOT / "cache"
#: v1 主 clone 的默认位置（与 `analysis/tests/v1_golden.py` 的 `DEFAULT_V1_ROOT` 同一个）
DEFAULT_V1_ROOT = Path(r"E:\ai_project\trader-pratice")
LIB_MARKER = "coverage.db"
READY_TIMEOUT = 25.0
PROBE_TIMEOUT = 6.0
HTTP_TIMEOUT = 30.0


# --------------------------------------------------------------------- 场景

@dataclass(frozen=True)
class Scenario:
    """一组体验预设。`settings` 只放 `core/config.py` 的 15 项里的名字。"""

    name: str
    title: str
    detail: str
    settings: dict[str, Any] = field(default_factory=dict)
    theme: str = "day"
    autostart: bool = False      #: 起完内核先发 `train.start`，开窗即训练屏
    hide_lib: bool = False       #: 故意不把资源库交给内核（验降级态）


SCENARIOS: dict[str, Scenario] = {
    "onboard": Scenario(
        "onboard", "首页参数卡（默认）",
        "日间、跨度 313、10 万、隐藏日期与名称；看首屏四态与参数卡"),
    "train": Scenario(
        "train", "训练屏",
        "同上参数，起完内核自动开局；直接看 K 线、状态条、操作条",
        autostart=True),
    "night": Scenario(
        "night", "夜间训练屏",
        "夜间 token + 自动开局；验双主题只换颜色",
        theme="night", autostart=True),
    "pro": Scenario(
        "pro", "做空 + T+0 + 120 天",
        "打开做空与 T+0，跨度 120；验四向下单与平仓路径",
        settings={"allow_short": True, "allow_t0": True, "span_days": 120},
        autostart=True),
    "long": Scenario(
        "long", "整条历史（跨度不限）",
        "span_days=-1，已揭示 1776 根（本机实测）；验缩放、周期聚合、性能",
        settings={"span_days": -1}, autostart=True),
    "quick": Scenario(
        "quick", "40 天短局",
        "跨度 40，按「下一根」39 步就到期；验到期锁存、结束结算、复盘",
        settings={"span_days": 40}, autostart=True),
    "empty": Scenario(
        "empty", "无资源库（降级态）",
        "故意不传资源库；首屏应是「未就绪」提示而不是崩",
        hide_lib=True),
}

GUIDE = (
    ("首页", "参数卡：初始资金 / 跨度 / 做空 / 隐藏 / 随机选股；Enter 开局"),
    ("训练", "空格推进、双击播放、↑↓ 缩放、右键菜单、下单框、理由气泡"),
    ("结束", "「结束并结算」→ 三选一（结算 / 放弃 / 继续）→ 结算屏统计 14 项"),
    ("复盘", "结算后可翻页、批注、导出 CSV（`cache/` 或 `--root` 下）"),
    ("存档", "首页「存档」列表；重启后仍在（`<根>/records/`）"),
)


# --------------------------------------------------------------------- 输出

def pad(text: Any, size: int = 10) -> str:
    text = str(text)
    return text + " " * max(0, size - width(text))


# ------------------------------------------------------------------ 路径/探测

def resolve_root(raw: str | None) -> Path:
    """运行期数据根：`--root` → 默认 `<仓库>\\cache`。相对路径按仓库根解析。"""
    if not raw:
        return DEFAULT_ROOT
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (ROOT / path).resolve()
    return path


def _as_lib(path: Path | None) -> Path | None:
    if path is None:
        return None
    try:
        return path if (path / LIB_MARKER).is_file() else None
    except OSError:
        return None


def lib_candidates(root: Path) -> list[tuple[str, Path]]:
    """资源库探测顺序（标签, 路径）。标签用于启动卡里说明「从哪一跳找到的」。"""
    out: list[tuple[str, Path]] = []
    for name in ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB"):
        raw = os.environ.get(name, "").strip()
        if raw:
            out.append((name, Path(raw).expanduser()))
    out.append(("数据根", root / "resource_lib"))
    out.append(("仓库", ROOT / "resource_lib"))
    v1_raw = os.environ.get("JJS_V1_ROOT", "").strip()
    v1 = Path(v1_raw).expanduser() if v1_raw else DEFAULT_V1_ROOT
    out.append(("v1 仓库", v1 / "resource_lib"))
    return out


def find_lib(root: Path, explicit: str | None = None) -> tuple[Path | None, str]:
    """返回 (资源库路径, 命中来源说明)。找不到时第二项是给人看的排查提示。"""
    if explicit:
        path = _as_lib(Path(explicit).expanduser())
        if path is not None:
            return path, "--lib"
        return None, f"--lib 指到 {explicit}，但那底下没有 {LIB_MARKER}"
    for label, path in lib_candidates(root):
        hit = _as_lib(path)
        if hit is not None:
            return hit, label
    tried = "、".join(f"{label}={path}" for label, path in lib_candidates(root))
    return None, (f"四跳都没有 {LIB_MARKER}（试过：{tried}）；"
                  f"用 --lib 指到含 {LIB_MARKER} 的目录，或设 YF_RESOURCE_LIB")


def lib_brief(lib: Path | None) -> str:
    """一行摘要：只数 + 日线范围。读不到就给路径本身。"""
    if lib is None:
        return "（未找到）"
    try:
        found = resource_mod.find_resource_lib(path=lib)
        if found is None:
            return str(lib)
        summary = found.summary()
        return (f"{summary.get('symbols', 0)} 只 · "
                f"{summary.get('daily_start')} ~ {summary.get('daily_end')}")
    except (OSError, ValueError, KeyError, TypeError):
        return str(lib)


# ------------------------------------------------------------------ 场景落盘

def apply_scenario(root: Path, scenario: Scenario) -> list[str]:
    """把场景写进 `<root>/config.json` 与 `<root>/theme.json`，返回一句句说明。"""
    notes: list[str] = []
    root.mkdir(parents=True, exist_ok=True)

    target = root / "config.json"
    current = config_mod.load(target)
    data = current.to_dict()
    wanted = dict(scenario.settings)
    changed = {name: value for name, value in wanted.items()
               if data.get(name) != value}
    if changed:
        data.update(wanted)
        config_mod.save(config_mod.Settings.from_dict(data), target)
        notes.append("设置 " + "、".join(f"{k}={v}" for k, v in changed.items())
                     + f" → {target}")

    theme_target = root / "theme.json"
    # 文件不存在时别走 `theme.load()`：它会给一条「schema=None；用默认主题」的 WARN，
    # 而这里本来就是「没有就按默认」，没必要在 app.log 里留噪声。
    theme = (theme_mod.load(theme_target) if theme_target.is_file()
             else theme_mod.default_theme())
    if theme.get("theme") != scenario.theme:
        theme["theme"] = scenario.theme
        theme_mod.save(theme, theme_target)
        notes.append(f"主题 {scenario.theme} → {theme_target}")
    return notes


def clean_root(root: Path) -> list[str]:
    """`--fresh`：删 config/theme/records，保留 logs（排障要看）。"""
    notes: list[str] = []
    for name in ("config.json", "theme.json"):
        path = root / name
        if path.is_file():
            try:
                path.unlink()
                notes.append(f"删除 {path}")
            except OSError as exc:
                notes.append(f"删不掉 {path}（{exc}）")
    records = root / "records"
    if records.is_dir():
        try:
            shutil.rmtree(records)
            notes.append(f"清空 {records}")
        except OSError as exc:
            notes.append(f"清不掉 {records}（{exc}）")
    return notes


# ------------------------------------------------------------------ 内核进程

class Kernel:
    """子进程内核：起、等端口、HTTP、收摊。"""

    def __init__(self, root: Path, lib: Path | None, seed: int | None,
                 port: int | None = None, log_name: str = "kernel") -> None:
        self.root = root
        self.lib = lib
        self.port = port
        self.ready_file = Path(tempfile.mkdtemp(prefix="jjs-exp-")) / "port.txt"
        self.log_path = root / "logs" / f"{log_name}.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open("w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "juejinshu", "serve", "--port", str(0 if port is None else port)],
            cwd=str(ROOT),
            env=self._env(seed),
            stdout=self._log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.base = ""
        self.actual_port: int | None = None

    def _env(self, seed: int | None) -> dict[str, str]:
        env = dict(os.environ)
        # 先清掉可能存在的资源库变量：本脚本自己决定交不交库（`empty` 场景要它缺席）
        env.pop("YF_RESOURCE_LIB", None)
        env.pop("JJS_RESOURCE_LIB", None)
        env.pop("JJS_SEED", None)
        env["JJS_ROOT"] = str(self.root)
        env["JJS_READY_FILE"] = str(self.ready_file)
        env["JJS_PORT"] = str(0 if self.port is None else self.port)
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        if self.lib is not None:
            env["JJS_RESOURCE_LIB"] = str(self.lib)
        if seed is not None:
            env["JJS_SEED"] = str(seed)
        return env

    def wait_port(self, timeout: float = READY_TIMEOUT) -> int | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data = json.loads(self.ready_file.read_text(encoding="utf-8"))
                port = int(data["port"])
                if port > 0:
                    self.actual_port = port
                    self.base = f"http://127.0.0.1:{port}"
                    return port
            except (OSError, ValueError, KeyError, TypeError):
                pass
            if self.proc.poll() is not None:
                return None
            time.sleep(0.05)
        return None

    def tail(self, lines: int = 8) -> str:
        try:
            return "\n".join(self.log_path.read_text(
                encoding="utf-8", errors="replace").splitlines()[-lines:])
        except OSError:
            return ""

    def get(self, path: str) -> dict[str, Any]:
        req = urllib.request.Request(self.base + path, method="GET")
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def command(self, cmd: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = json.dumps({"cmd": cmd, "args": args or {}}).encode("utf-8")
        req = urllib.request.Request(self.base + "/api/command", data=payload,
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def wait_data_ready(self, timeout: float = PROBE_TIMEOUT) -> dict[str, Any]:
        """等后台探测把 `data.state` 从 probing 走开（`docs/03` §7 的 ResourceProbe）。"""
        deadline = time.time() + timeout
        snap = self.get("/api/snapshot")
        while time.time() < deadline and (snap.get("data") or {}).get("state") == "probing":
            time.sleep(0.05)
            snap = self.get("/api/snapshot")
        return snap

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        try:
            self._log.close()
        except OSError:
            pass


# --------------------------------------------------------------------- 启动卡

def print_card(scenario: Scenario, kernel: Kernel, root: Path, lib: Path | None,
               lib_from: str, seed: int | None, wrote: list[str]) -> None:
    rule(f"掘金鼠双盲测试 · 体验启动（{scenario.name}）")
    say(f"场景    {scenario.title} —— {scenario.detail}")
    say(f"内核    {kernel.base}/   （进程 {kernel.proc.pid}）")
    if lib is not None:
        say(f"资源库  {lib}  [{lib_from}]  {lib_brief(lib)}")
    else:
        say(f"资源库  没有 —— {lib_from}")
        say("        首屏会停在「未就绪」错误态（这不是崩溃，是 empty 场景要看的降级）")
    say(f"运行根  {root}")
    say(f"窗口    Edge --app= {container.WINDOW_SIZE[0]}x{container.WINDOW_SIZE[1]} 居中"
        "（关掉窗口即收摊）")
    say(f"种子    {seed if seed is not None else '随机（换一局就换股票）'}")
    for note in wrote:
        say(f"写入    {note}")
    say(f"日志    {kernel.log_path}")
    rule("上手顺序")
    for stage, text in GUIDE:
        say(f"  {pad(stage, 5)}{text}")
    rule("下一次")
    say(f"  再开一局    python tools\\exp.py {scenario.name} --fresh")
    say(f"  只做自检    python tools\\exp.py --check {scenario.name}")
    rule()


def open_window(url: str, root: Path) -> tuple[int, bool]:
    """开 Edge 应用窗口并等它关掉。返回 (退出码, 是否秒退)。

    秒退通常是「同 profile 的 Edge 已经在跑，这个新进程只是把 URL 递过去」——
    产品容器的 profile 是 `container/edge-profile`，这里特意换一个 `-exp`，
    两个容器可以同时开。
    """
    browser = container.pick_browser()
    if browser is None:
        say("找不到 Microsoft Edge（msedge.exe）；地址已经打在上面，可以手动粘贴到浏览器。")
        return 1, False
    profile = root / "container" / "edge-profile-exp"
    profile.mkdir(parents=True, exist_ok=True)
    args = container.build_browser_args(
        browser, url, container.center_position(container.screen_size()), profile)
    started = time.time()
    proc = subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    code = proc.wait()
    return code, (time.time() - started) < 2.0


# ------------------------------------------------------------------- 正常启动

def run_normal(args: argparse.Namespace) -> int:
    scenario = SCENARIOS[args.scenario]
    root = resolve_root(args.root)
    lib, lib_from = find_lib(root, args.lib)
    if scenario.hide_lib:
        lib, lib_from = None, "empty 场景故意不交库"

    if args.print_plan:
        rule(f"计划（{scenario.name}）")
        say(f"场景    {scenario.title} —— {scenario.detail}")
        say(f"资源库  {lib or '（不交）'}  [{lib_from}]")
        if lib is not None:
            say(f"        {lib_brief(lib)}")
        say(f"运行根  {root}")
        say(f"设置    {scenario.settings or '（不动）'}")
        say(f"主题    {scenario.theme}")
        say(f"开局    {'自动 train.start' if scenario.autostart else '停在首页'}")
        say(f"种子    {args.seed if args.seed is not None else '随机'}")
        say(f"Fresh   {'清 config/theme/records' if args.fresh else '不动'}")
        say(f"命令    {sys.executable} -m juejinshu serve --port {args.port or 0}")
        rule()
        return 0

    root.mkdir(parents=True, exist_ok=True)
    wrote: list[str] = []
    if args.fresh:
        wrote.extend(clean_root(root))
    wrote.extend(apply_scenario(root, scenario))

    kernel = Kernel(root, lib, args.seed, args.port,
                    log_name="exp-kernel" if args.no_browser else "kernel")
    try:
        if kernel.wait_port() is None:
            say("内核没起来：25 秒内没拿到端口。")
            say(f"日志：{kernel.log_path}")
            snippet = kernel.tail()
            if snippet:
                say("最后几行：\n" + snippet)
            return 2

        snap = kernel.wait_data_ready() if scenario.autostart else kernel.get("/api/snapshot")
        error_text = ""
        if scenario.autostart:
            result = kernel.command("train.start")
            if not result.get("ok"):
                error_text = str((result.get("error") or {}).get("text") or result.get("error"))
            else:
                snap = result["snapshot"]
        phase = snap.get("phase", "?")
        data = snap.get("data") or {}
        if not scenario.autostart and data.get("state") == "probing":
            snap = kernel.wait_data_ready()
            data = snap.get("data") or {}

        url = kernel.base + "/"
        (root / "exp-last-url.txt").write_text(url, encoding="utf-8")
        print_card(scenario, kernel, root, lib, lib_from, args.seed, wrote)

        if error_text:
            say(f"自动开局失败：{error_text}")
            say("（内核还在，地址在上面；可以先手动点「开始训练」看提示）")

        if args.no_browser:
            say("`--no-browser`：内核保持运行，Ctrl+C 收摊。")
            try:
                kernel.proc.wait()
            except KeyboardInterrupt:
                pass
            return 0

        code, fast = open_window(url, root)
        if fast and code != 0:
            say("窗口没留住（多半是 Edge 把 URL 交给了已有的实例）。")
            say(f"地址仍可用：{url}")
            say("Ctrl+C 收摊；或再用 `--root` 换个隔离根重开。")
            try:
                kernel.proc.wait()
            except KeyboardInterrupt:
                pass
        return 0
    finally:
        kernel.stop()


# --------------------------------------------------------------------- 自检

def check_one(scenario: Scenario, root: Path, seed: int | None, lib_override: str | None) -> dict[str, Any]:
    """起一个内核把场景走一遍，返回一行结论。"""
    started = time.time()
    lib, lib_from = find_lib(root, lib_override)
    if scenario.hide_lib:
        lib, lib_from = None, "empty 场景"
    row: dict[str, Any] = {"scenario": scenario.name, "ok": False, "code": 2,
                           "data": "-", "theme": scenario.theme, "phase": "-",
                           "detail": "", "seconds": 0.0}
    root.mkdir(parents=True, exist_ok=True)
    apply_scenario(root, scenario)
    kernel = Kernel(root, lib, seed, None, log_name=f"check-{scenario.name}")
    try:
        if kernel.wait_port() is None:
            row["detail"] = "内核没起来（看 logs/check-*.log）"
            return row
        snap = kernel.wait_data_ready()
        data = snap.get("data") or {}
        ready = bool(data.get("ready"))
        state = str(data.get("state") or "?")
        symbols = int(data.get("symbols") or 0)
        if scenario.hide_lib:
            if not ready and state == "missing":
                row["detail"] = "降级态正确（未就绪）"
            else:
                row["code"] = 1
                row["detail"] = f"预期缺库，却拿到 ready={ready} state={state}"
                return row
        else:
            if not ready or state != "ready":
                row["detail"] = f"资源库没就绪：ready={ready} state={state}（{lib_from}）"
                return row
            row["data"] = f"{symbols} 只"

            if scenario.autostart:
                result = kernel.command("train.start")
                if not result.get("ok"):
                    row["code"] = 1
                    row["detail"] = "开局失败：" + str(
                        (result.get("error") or {}).get("text") or result.get("error"))
                    return row
                snap = result["snapshot"]
                session = snap.get("session") or {}
                total = int(session.get("total") or 0)
                if snap.get("phase") != "training" or total <= 0:
                    row["code"] = 1
                    row["detail"] = f"开局后 phase={snap.get('phase')} total={total}"
                    return row
                row["data"] = f"{symbols} 只 / {total} 根"

        row["phase"] = str(snap.get("phase"))
        row["ok"] = True
        row["code"] = 0
        row["detail"] = "OK"
        return row
    except (urllib.error.URLError, OSError, ValueError) as exc:
        row["detail"] = f"HTTP/读文件失败：{exc}"
        return row
    finally:
        row["seconds"] = round(time.time() - started, 2)
        kernel.stop()


def summarize(rows: list[dict[str, Any]], elapsed: float, *,
              skipped_reason: str | None = None,
              planned: int | None = None) -> dict[str, Any]:
    """一次自检的**机器可读结论**（`--json` 打印、`--report` 落盘、门的读数都读这一份）。

    「跳过」与「绿」在 `ok` 上都是真，但 `skipped` 分开记：缺资源库那一趟一个场景都没验过，
    把它读成绿就是拿「没跑」冒充「跑过且对」。`planned` 是本来要跑的个数（跳过时 `rows` 是空的，
    没有它就读不出「跳过了几个」）。
    """
    passed = sum(1 for row in rows if row.get("ok"))
    skipped = skipped_reason is not None
    return {
        "version": VERSION,
        # 缺库跳过时 `ok` 也是真（与 `seed_matrix` 的 `_empty_report` 同一个约定），
        # 但 `skipped: true` 是给读者的唯一提醒：这一份**没验过任何场景**。
        "ok": skipped or passed == len(rows),
        "skipped": skipped,
        "reason": skipped_reason,
        "elapsed": round(elapsed, 1),
        "planned": len(rows) if planned is None else planned,
        "scenarios": len(rows),
        "passed": passed,
        "failed": 0 if skipped else len(rows) - passed,
        "rows": list(rows),
    }


def exit_code(summary: dict[str, Any]) -> int:
    """`0` 可用（含「缺库跳过」）/ `1` 产品问题 / `2` 环境问题 —— 与整族的退出码同口径。"""
    if summary["skipped"] or summary["failed"] == 0:
        return 0
    return 2 if any(row.get("code") == 2 for row in summary["rows"]) else 1


def write_report(summary: dict[str, Any], path: str | Path) -> None:
    """把结论落一份（门的接线读它；`cache/` 下这类运行期读数不进库）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _cleanup_check_root(root: Path, attempts: int = 20, pause: float = 0.1) -> bool:
    """把 `--check` 的运行根删干净；删不掉就重试几拍，返回最后是否真没了。

    为什么要重试（AGENTS T6 的同一条）：刚收掉的那个内核进程还没完全放手
    `logs/check-*.log`，`shutil.rmtree(..., ignore_errors=True)` 会在**最后一次**上静默失败
    —— 实测每次都留下 `.check/empty/logs/check-empty.log`（47 B），于是「默认清掉」这句话
    只对前六个场景成立。`--keep-check` 才是「留着」，别让清理失败冒充满意。
    """
    for _ in range(max(1, attempts)):
        shutil.rmtree(root, ignore_errors=True)
        if not root.exists():
            return True
        time.sleep(pause)
    return not root.exists()


def run_check(args: argparse.Namespace) -> int:
    names = list(SCENARIOS) if args.all else [args.scenario]
    seed = 42 if args.seed is None else args.seed
    base_root = resolve_root(args.root)
    rows: list[dict[str, Any]] = []
    started = time.time()

    rule(f"体验自检 · {len(names)} 个场景（seed={seed}）")

    # 缺资源库 → 跳过（票 04 判据 4）：`--skip-missing-lib` 只给**接线**用（门 / 钩子）。
    # 拿不到库时六个场景必然报「资源库没就绪」，那不是产品缺陷 —— 但也不许装成跑过：
    # 报告 `skipped: true` + 一句原因、退出 0。人手动跑（不带这个开关）仍看到逐行 FAIL，
    # 那才是他想要的排查起点。**显式 `--lib` 指错不算缺库**：人打错了路径要给环境错（见下）。
    if args.skip_missing_lib:
        lib, lib_from = find_lib(base_root, args.lib)
        explicit = bool(args.lib and str(args.lib).strip())
        if lib is None and not explicit:
            reason = f"没有资源库（{lib_from}）：{len(names)} 个场景都没跑"
            say(f"[冒烟] 没有资源库，冒烟跳过：{reason}")
            summary = summarize([], time.time() - started,
                                skipped_reason=reason, planned=len(names))
            if args.report:
                write_report(summary, args.report)
            if args.json:
                say(json.dumps(summary, ensure_ascii=False, indent=2))
            return exit_code(summary)

    say(f"{pad('场景', 9)} {pad('数据', 22)}{pad('主题', 8)} {pad('阶段', 12)}结论")
    for name in names:
        scenario = SCENARIOS[name]
        row_root = base_root / ".check" / name
        row = check_one(scenario, row_root, seed, args.lib)
        rows.append(row)
        say(f"{pad(name, 9)} {pad(row['data'], 22)}{pad(row['theme'], 8)} "
            f"{pad(row['phase'], 12)}{'PASS' if row['ok'] else 'FAIL'}  {row['detail']}"
            f"  ({row['seconds']}s)")
    summary = summarize(rows, time.time() - started, planned=len(names))
    rule(f"合计 {summary['passed']}/{len(rows)} 通过（{summary['elapsed']} s）")

    if args.keep_check:
        say(f"检查用的运行根保留在：{base_root / '.check'}")
    elif not _cleanup_check_root(base_root / ".check"):
        # 删不掉不判红（那是环境，不是产品），但**不许静默**：说清哪一份留下了。
        say(f"[冒烟] 运行根没删干净，下次可以手动删：{base_root / '.check'}")

    if args.report:
        write_report(summary, args.report)
    if args.json:
        say(json.dumps(summary, ensure_ascii=False, indent=2))
    return exit_code(summary)


# --------------------------------------------------------------------- 入口

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="exp.py",
        description="掘金鼠双盲测试 · 体验启动器（定位资源库 + 场景预设 + 自检）",
        epilog="场景：" + "、".join(SCENARIOS) + "；不带场景 = onboard",
    )
    parser.add_argument("scenario", nargs="?", default=DEFAULT_SCENARIO,
                        help=f"体验场景，默认 {DEFAULT_SCENARIO}（--list 看全部）")
    parser.add_argument("--root", default=None,
                        help="运行期数据根（config/theme/records/logs），默认 <仓库>\\cache；"
                             "相对路径按仓库根解析")
    parser.add_argument("--lib", default=None, help="资源库目录（默认按五跳探测）")
    parser.add_argument("--seed", type=int, default=None, help="固定选股种子（可复现）")
    parser.add_argument("--port", type=int, default=None, help="内核端口，默认 0=随机")
    parser.add_argument("--fresh", action="store_true",
                        help="先删掉 --root 下的 config.json/theme.json/records 再起")
    parser.add_argument("--no-browser", action="store_true", help="只起内核，不开窗口")
    parser.add_argument("--print-plan", action="store_true", help="只打印计划，不起进程、不写盘")
    parser.add_argument("--list", action="store_true", help="列出场景与说明")
    parser.add_argument("--check", action="store_true", help="自检：起内核 → 快照 → 开局 → 结论")
    parser.add_argument("--all", action="store_true", help="配合 --check：全部场景逐个跑")
    parser.add_argument("--json", action="store_true", help="配合 --check：额外打印 JSON 结论")
    parser.add_argument("--report", default=None,
                        help="配合 --check：把同一份结论写进这个文件（门的接线读它）")
    parser.add_argument("--skip-missing-lib", action="store_true",
                        help="配合 --check：找不到资源库时跳过并说明（退 0），不制造假红")
    parser.add_argument("--keep-check", action="store_true", help="配合 --check：保留 .check 运行根")
    parser.add_argument("--version", action="version", version=f"exp.py {VERSION}")
    args = parser.parse_args(argv)

    if args.scenario not in SCENARIOS:
        say(f"没有这个场景：{args.scenario}")
        say("可用场景：" + "、".join(SCENARIOS))
        return 1

    if sys.version_info < (3, 10):
        say(f"需要 Python 3.10+（当前 {sys.version.split()[0]}）")
        return 2

    if args.list:
        rule("可用场景")
        for scenario in SCENARIOS.values():
            say(f"  {pad(scenario.name, 9)}{pad(scenario.title, 22)}{scenario.detail}")
        rule()
        return 0

    if args.check:
        return run_check(args)
    return run_normal(args)


if __name__ == "__main__":
    raise SystemExit(main())

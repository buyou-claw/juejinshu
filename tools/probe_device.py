# -*- coding: utf-8 -*-
"""设备探针：在平板上问一个问题，然后把答案原样打出来（`retro-2026-11-30` 票 07）。

**它不替代环，只用来问一个问题。** 39 步验收、平板几何环、旅程环各有入口（`accept_v0 --device` /
`tablet_lab --apk` / `tablet_journey --mode device`），它们判红判绿；本工具**一条判据都不判**：
起壳 → 接管同一条 CDP → 执行你给的那几个动作 → 打印读数 → 收摊。这一批为了看清 `DeviceApp` 的
四个坑写了四个 `.tmp_probe_*.py` —— 每个都是一次性、每次都要重写同样的 20 行（起壳 → `eval_js`
→ 打印 → 关壳），忘了收摊还会在平板上留一个壳、在 PC 上留一条 `adb forward`。这里把那 20 行做成
一条命令，把「问设备一句话」的成本压到一次调用。

四个入口（**按命令行上的顺序**执行，可任意串联）
------------------------------------------------
```
python tools\\probe_device.py --js "document.body.dataset.screen"
python tools\\probe_device.py --snapshot                       # 快照里二十来个关键路径
python tools\\probe_device.py --click nav.settings --js "document.querySelector('[data-id=\\"nav.settings\\"]').getAttribute('aria-selected')"
python tools\\probe_device.py --wait "!!document.querySelector('[data-id=\\"chart.canvas\\"]')" --timeout 30
```
* `--js <表达式>`：`eval_js` 一个表达式，打印结果（字符串原样、其余按 JSON）；
* `--snapshot`：打印 `GET /api/snapshot` 的关键路径（`data.source` / `session.index` / `chart.period` …）
  外加 DOM 的 `data-screen`；路径表见 `SNAPSHOT_PATHS`（口径照 `docs/03` §7 的快照契约）；
* `--click <data-id>`：点一下（`DeviceApp.click`，含真机上的元素 click 兜底），顺手报这一点的
  `screen` / `aria-selected`；
* `--wait <谓词>`：把**同一个**表达式轮询到 JS 为真（`js_truthy`，`[]` / `{}` 算真 —— JS 的口径，
  不是 Python 的），超时打印最后一次读到的值。
`--shot` 在所有动作之后截一张图（设备侧 `screencap`，0.2 s 量级）。

两条路由（谁在跑那个页面）
--------------------------
* 缺省 = **平板上的内嵌壳**（`analysis.device_app.DeviceApp`）：壳自己起 CPython 内核，页面与数据
  都在平板上，PC 只经 `adb forward` 接管 CDP 与内核 HTTP。这条路**不需要资源库**（数据来自
  `files/pack/*.jjspack`），也不需要 `adb reverse`，而且**不清设备**（构造时恒传 `keep=True`：
  票 06 的「干净一跑」是三条**环**的语义，探针问一句「设备上有几局」不该先把答案清成 0）。
  `accept_v0 --device` 与 `tablet_journey --apk --embedded` 走的就是这个适配器 ——
  所以这里问到的读数与那两条环**同源**。
* `--edge` = **平板 Edge + PC 内核**（P3a 调试回路，`tablet_lab.open_window(apk=False)`）：`am start
  -a VIEW -d <PC 内核地址>` + `adb reverse`，这条路**要资源库**（`YF_RESOURCE_LIB` 或 `--lib`），
  缺了就是环境不合格（退 2）。

退出码（与门同口径，但**不要**把它当门）
----------------------------------------
* `0` 问题答上了（`--snapshot` 打出读数、`--js` 求值成功、`--wait` 等到了）；
* `1` 问题没答上：`--wait` 超时、`--click` 元素点不到、`--js` 的表达式抛错 —— 这一档是**这一次
  问答**的红，不是产品红；
* `2` 环境不合格（`tablet_lab.EnvError` 同一口径）：没有 `adb`、没有已授权设备、`--serial` 指错、
  壳起不来（`boot.json` / devtools socket 超时）、`adb` 卡死或 CDP 链路断掉、`--edge` 缺资源库。
  用法错也退 2，但前缀是 `[用法]`，与 `[环境]` 分开念。

收摊
----
缺省跑完就收：关壳（`--keep` 时不 force-stop）、拆本工具建的 `adb forward`（`--edge` 还撤
`adb reverse`）、删镜像目录。`--keep` 保留镜像与截图并把路径打出来（它隐含 `--shot`：票面那句
是「保留镜像**与截图**」）；壳也不关，方便紧接着再问一句。
镜像缺省落 `<仓库>\\.tmp_probe\\<时间戳>\\`（`.gitignore` 的 `.tmp*` 覆盖，不入库）。
**设备侧的东西一个字节都不删**：探针只读页面与快照（存档、主题、设置、数据包都留在原处）。

约定
----
* 只用标准库 + 仓库里现成的 `analysis.{device_app,tablet_lab,uiapp,cdp}`：**不另写 adb 封装**，
  `EnvError` 的口径、`Adb` 的超时、`open_window` 的接管全用它们那一份；T1（控制台 GBK）靠模块
  顶部 `sys.stdout.reconfigure`。
* `--wait` 轮询的是**页面里的表达式**（`eval_js`）。要等设备上的**文件**（存档包之类）用
  `accept_v0 --device` / `tablet_lab` 那一侧 —— 那边才有 `DeviceApp` 的镜像同步。
* 不写产品代码、不改 `analysis/**`：本工具只读页面与快照。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import unicodedata
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

sys.stdout.reconfigure(encoding="utf-8")


def _utf8_console() -> None:
    """Windows 控制台默认代码页 936：把 UTF-8 字节直接打出去会整屏乱码（T1 的另一半）。

    只在**输出是终端**时切代码页；被管道/文件捕获时不动（那种场合由调用方按 utf-8 解）。
    """
    if os.name != "nt":
        return
    try:
        if not sys.stdout.isatty():
            return
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
    except Exception:            # 没有控制台（pythonw）或 API 不可用都不该影响启动
        pass


_utf8_console()

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis import cdp as cdp_mod            # noqa: E402
from analysis import device_app as device_mod  # noqa: E402
from analysis import tablet_lab as lab         # noqa: E402
from analysis import uiapp                     # noqa: E402

VERSION = "1.0"

EXIT_OK = 0
#: 这一次问答没成（`--wait` 超时 / `--click` 点不到 / `--js` 抛错）—— 不是产品红
EXIT_RED = 1
#: 环境不合格（没 adb / 没设备 / 壳起不来 / 链路断 / `--edge` 缺库 / 用法错）
EXIT_ENV = 2

#: `--wait` 的缺省预算与轮询间隔（WebView 的 CDP 比浏览器慢一个量级，别按 20 Hz 打）
DEFAULT_TIMEOUT = 10.0
DEFAULT_INTERVAL = 0.15
#: 镜像根：`<仓库>\.tmp_probe\<时间戳>\`（`.tmp*` 被 `.gitignore` 覆盖）
MIRROR_PREFIX = ".tmp_probe"
#: 平板 Edge 的包名（`tablet_lab` 关窗时用的同一个；那边写成字符串字面量，这里给它一个名字）
EDGE_PKG = "com.microsoft.emmx"

#: `--snapshot` 打的那几条：全部是 `docs/03` §7 契约里的字段（只读一遍，不新造字段）。
#: `chart.bars` / `trades` 这类列表打条数，不把几百行倒到屏幕上。
SNAPSHOT_PATHS: tuple[str, ...] = (
    "phase",
    "data.ready", "data.source", "data.symbols", "data.daily_start", "data.daily_end",
    "data.minute_pack.state",
    "session.symbol", "session.symbol_label", "session.span_days",
    "session.index", "session.total", "session.expired",
    "chart.period", "chart.zoom.visible", "chart.zoom.total",
    "chart.bars", "chart.drawings",
    "account.cash", "account.equity",
    "trades",
    "home.stats.sessions", "home.archives",
    "settings.initial_cash", "settings.span_days",
)

#: 字符串结果截断到这个长度（`--js` 读到 `body.innerText` 时别把整屏倒出来）
MAX_TEXT = 400

USAGE = ("python tools\\probe_device.py [--js <表达式>] [--snapshot] [--click <data-id>] "
         "[--wait <谓词>] [--timeout 秒] [--keep] [--shot] [--edge]")

HELP = """\
设备探针：在平板上问一个问题（不是门）

用法
  %s

四个入口（按命令行顺序执行，可串联）
  --js <表达式>         eval_js 一个表达式并打印结果
  --snapshot            打印快照的关键路径（data.source / session.index / chart.period …）
  --click <data-id>     点一下，顺手报 screen / aria-selected
  --wait <谓词>         把同一个表达式轮询到 JS 为真（[] 与 {} 算真，跟 JS 一致）

其它
  --timeout <秒>        --wait 的预算，缺省 %.0f
  --adb <路径>          adb 可执行文件（缺省 $ADB 或 PATH）
  --serial <序列号>     设备（缺省 $ADB_SERIAL 或唯一一台）
  --lib <目录>          --edge 用的资源库（缺省 $YF_RESOURCE_LIB 或 v1 仓库那一跳）
  --mirror <目录>       镜像/截图落点，缺省 <仓库>\\.tmp_probe\\<时间戳>
  --keep                收摊时不关壳、不删镜像，并顺手截一张图（两样路径都打出来）
  --shot                动作跑完之后截一张图（`--keep` 已经隐含它）
  --edge                平板 Edge + PC 内核（P3a 调试回路，**要资源库**）；
                        缺省是平板上的内嵌壳（壳自己起内核，不要资源库）
  --version / --help

退出码
  0 答上了 / 1 这一次没答上（--wait 超时、--click 点不到、--js 抛错）/ 2 环境不合格（含用法错）
""" % (USAGE, DEFAULT_TIMEOUT)


# --------------------------------------------------------------------- 异常

class ProbeError(RuntimeError):
    """本工具的基类异常。"""


class UsageError(ProbeError):
    """命令行用法不对（退 2，前缀 `[用法]`）。"""


class EnvProblem(ProbeError):
    """本工具自己判出来的环境不合格（退 2，前缀 `[环境]`）；`lab.EnvError` 走同一条出口。"""


# --------------------------------------------------------------------- 输出

def width(text: str) -> int:
    """显示宽度：中文/全角算 2，其余算 1（表格对齐用；与 `tools/exp.py` 同一条口径）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in str(text))


def pad(text: Any, size: int = 10) -> str:
    text = str(text)
    return text + " " * max(0, size - width(text))


def say(*parts: Any) -> None:
    print(*parts, flush=True)


def rule(title: str = "", size: int = 72) -> None:
    if not title:
        say("-" * size)
        return
    head = f"- {title} "
    say(head + "-" * max(0, size - width(head)))


def format_value(value: Any) -> str:
    """一个读数的显示形态：字符串原样（太长截断）、列表报条数、字典压一行 JSON。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        if value == "":
            return '""'
        if len(value) > MAX_TEXT:
            return "%s…（共 %d 字）" % (value[:MAX_TEXT], len(value))
        return value
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, (list, tuple)):
        return "[%d 条]" % len(value)
    if isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        return text if len(text) <= MAX_TEXT else "%s…（共 %d 字段）" % (text[:MAX_TEXT], len(value))
    return repr(value)


def js_truthy(value: Any) -> bool:
    """JS 的真假：`null` / `false` / `0` / `""` / `NaN` 是假，**`[]` 与 `{}` 是真**。

    为什么不用 Python 的真假：`--wait "[]"` 在 JS 里为真、在 Python 里为假 —— 照 Python 判
    会让一条本来成立的谓词永远等不到，而且看起来像产品不动。
    """
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return value != ""
    return True


def dig(source: Any, path: str) -> Any:
    """按点分路径取快照里的一个字段（`data.minute_pack.state`）；取不到给 `None`。"""
    current: Any = source
    for key in str(path).split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def snapshot_readings(snapshot: Any, screen: Any = None) -> list[tuple[str, Any]]:
    """`--snapshot` 的那张表：`screen`（DOM）在前，其余按 `SNAPSHOT_PATHS` 的顺序。"""
    rows: list[tuple[str, Any]] = [("screen（DOM）", screen)]
    for path in SNAPSHOT_PATHS:
        rows.append((path, dig(snapshot, path)))
    return rows


def print_readings(snapshot: Any, screen: Any = None, out: Callable[..., None] = say) -> None:
    """打一张对齐的表：路径 + 值。读不到就写 `null`（**不猜**）。"""
    rows = snapshot_readings(snapshot, screen)
    name = max(width(label) for label, _ in rows) + 2
    for label, value in rows:
        out("   %s%s" % (label + " " * max(0, name - width(label)), format_value(value)))


# --------------------------------------------------------------------- 命令行

@dataclass(frozen=True)
class Action:
    """一个入口动作：`kind` ∈ js / snapshot / click / wait，`value` 是表达式或 `data-id`。"""

    kind: str
    value: str | None = None

    def __str__(self) -> str:                       # 报告与测试里要能一眼认出来
        return self.kind if self.value is None else "%s %r" % (self.kind, self.value)


@dataclass
class Options:
    """一条命令的全部输入。动作**保序**（`--click a --js b` 与 `--js b --click a` 不是一件事）。"""

    actions: list[Action] = field(default_factory=list)
    adb: str | None = None
    serial: str | None = None
    mirror: str | None = None
    lib: str | None = None
    timeout: float = DEFAULT_TIMEOUT
    interval: float = DEFAULT_INTERVAL
    keep: bool = False
    shot: bool = False
    edge: bool = False
    help: bool = False
    version: bool = False


#: 带一个值的环境参数（`--adb <路径>`）
_VALUE_FLAGS = {"--adb": "adb", "--serial": "serial", "--mirror": "mirror", "--lib": "lib",
                "--timeout": "timeout", "--interval": "interval"}
#: 带一个值的**动作**（顺序照命令行）
_ACTION_VALUE_FLAGS = {"--js": "js", "--click": "click", "--wait": "wait"}
#: 不带值的动作
_ACTION_FLAGS = {"--snapshot": "snapshot"}
#: 开关
_BOOL_FLAGS = {"--keep": "keep", "--shot": "shot", "--edge": "edge",
               "-h": "help", "--help": "help", "--version": "version"}


def parse_args(argv: Sequence[str] | None = None) -> Options:
    """手写的保序解析（argparse 会把动作的顺序丢掉，而顺序恰恰是这套组合的语义）。

    `--help` / `--version` 一旦出现就不再要求动作 —— 那时只打印、不碰设备。
    """
    tokens = list(sys.argv[1:] if argv is None else argv)
    opts = Options()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _VALUE_FLAGS:
            field_name = _VALUE_FLAGS[token]
            index += 1
            if index >= len(tokens):
                raise UsageError("`%s` 后面要跟一个值（%s）" % (token, USAGE))
            raw = tokens[index]
            if field_name in ("timeout", "interval"):
                try:
                    number = float(raw)
                except (TypeError, ValueError):
                    raise UsageError("`%s` 要一个数字，收到 %r" % (token, raw)) from None
                if number <= 0:
                    raise UsageError("`%s` 要正数，收到 %r" % (token, raw))
                setattr(opts, field_name, number)
            else:
                setattr(opts, field_name, raw)
        elif token in _ACTION_VALUE_FLAGS:
            kind = _ACTION_VALUE_FLAGS[token]
            index += 1
            if index >= len(tokens):
                raise UsageError("`%s` 后面要跟一个%s（%s）"
                                 % (token, "表达式" if kind != "click" else " data-id", USAGE))
            opts.actions.append(Action(kind, tokens[index]))
        elif token in _ACTION_FLAGS:
            opts.actions.append(Action(_ACTION_FLAGS[token]))
        elif token in _BOOL_FLAGS:
            setattr(opts, _BOOL_FLAGS[token], True)
        else:
            raise UsageError("不认识的参数 %r（%s）" % (token, USAGE))
        index += 1
    if not opts.actions and not opts.help and not opts.version:
        raise UsageError("至少给一个入口：--js / --snapshot / --click / --wait（%s）" % USAGE)
    return opts


def default_mirror(stamp: str | None = None) -> Path:
    """镜像/截图的缺省落点：`<仓库>\\.tmp_probe\\<时间戳>\\`。"""
    name = stamp or time.strftime("%Y%m%d-%H%M%S")
    return ROOT / MIRROR_PREFIX / name


def should_shoot(opts: Options) -> bool:
    """这一趟截不截图：`--shot` 直接要；`--keep` 隐含它（票面那句是「保留镜像**与截图**」）。"""
    return bool(opts.shot or opts.keep)


# --------------------------------------------------------------------- 主机（谁在跑那个页面）

class Host:
    """四个入口用到的最小宿主面；两条路由各实现一份，动作执行那份只认这个面。

    `eval_js` / `click` / `snapshot` / `screen` 之外不需要别的 —— 这样加一条路由就是加一个类，
    不是复制一遍动作执行逻辑。
    """

    route = "?"

    def eval_js(self, expression: str) -> Any:            # pragma: no cover - 由子类实现
        raise NotImplementedError

    def click(self, data_id: str) -> None:                 # pragma: no cover
        raise NotImplementedError

    def snapshot(self) -> dict[str, Any]:                  # pragma: no cover
        raise NotImplementedError

    def shot(self, name: str) -> Path | None:              # pragma: no cover
        return None

    # -- 共用的小件 -------------------------------------------------
    def screen(self) -> Any:
        """当前屏（DOM 的 `data-screen`）——快照里没有这个字段，它属于页面状态。"""
        return self.eval_js("(document.body && document.body.dataset.screen) || null")

    def click_report(self, data_id: str) -> dict[str, Any]:
        """点完之后这一点的三个读数：`screen` / `aria-selected` / 元素在不在。

        为什么要这三样：这一批问设备的典型问题是「点一次 `nav.settings` 之后 `aria-selected`
        是不是 true」——把它做成点击的附带读数，就不必再记住一次选择器拼法。
        """
        script = ("(function(){var el=document.querySelector(%s);"
                  "var out={screen:(document.body&&document.body.dataset.screen)||null};"
                  "if(!el){out.element=false;return out;}"
                  "out.element=true;"
                  "out.selected=el.getAttribute('aria-selected');"
                  "out.hidden=!!el.hidden;"
                  "return out;})()" % json.dumps(uiapp._pick(data_id)))
        return dict(self.eval_js(script) or {})


class DeviceHost(Host):
    """平板上的内嵌壳（`DeviceApp`）：页面与内核都在设备上，PC 只接管 CDP 与 HTTP。"""

    route = "平板内嵌壳（DeviceApp）"

    def __init__(self, app: "device_mod.DeviceApp") -> None:
        self.app = app

    def eval_js(self, expression: str) -> Any:
        return self.app.eval_js(expression)

    def click(self, data_id: str) -> None:
        self.app.click(data_id)

    def snapshot(self) -> dict[str, Any]:
        return self.app.snapshot()

    def shot(self, name: str) -> Path | None:
        return Path(self.app.shot(name))


class EdgeHost(Host):
    """平板 Edge + PC 内核（P3a 调试回路）：页面在平板上，内核的端口是 PC 这边的。"""

    route = "平板 Edge + PC 内核"

    def __init__(self, page: "cdp_mod.CDP", base: str, mirror: Path) -> None:
        self.page = page
        self.base = base.rstrip("/")
        self.mirror = Path(mirror)

    def eval_js(self, expression: str) -> Any:
        return self.page.eval_js(expression)

    def click(self, data_id: str) -> None:
        # 平板上手指就是手指：`tap` 派触摸（与 `tablet_lab` 的 Edge 环同一条输入）
        self.page.tap(uiapp._pick(data_id))

    def snapshot(self) -> dict[str, Any]:
        with urllib.request.urlopen(self.base + "/api/snapshot", timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def shot(self, name: str) -> Path | None:
        target = self.mirror / "screenshots" / ("%s.png" % name)
        return Path(self.page.screenshot(target))


# --------------------------------------------------------------------- 会话（起、用、收）

@dataclass
class Session:
    """一次问答的全部现场：宿主、设备、镜像，以及收摊时要撤掉的那几条。"""

    host: Host
    adb: Any
    mirror: Path
    keep: bool
    kind: str = "device"                      # device / edge
    forward_port: int = 0
    reverse_port: int = 0
    kernel: Any = None                        # `--edge` 的 PC 内核（`uiapp.App`）
    page: Any = None                          # `--edge` 的 CDP 会话
    notes: list[str] = field(default_factory=list)

    def display(self, *parts: Any) -> None:
        say(" ".join(str(part) for part in parts))

    def close(self) -> None:
        """收摊：先撤链路再关进程，最后才删镜像（顺序反了会把日志也删掉、排查时没现场）。"""
        for port, flag in ((self.forward_port, "forward"), (self.reverse_port, "reverse")):
            if not port:
                continue
            try:
                self.adb.run(flag, "--remove", "tcp:%d" % port, check=False)
            except lab.EnvError as exc:               # 收拾得慢不是判据
                self.notes.append("撤 %s tcp:%d 没做完（%s）" % (flag, port, exc))
        if self.page is not None:
            try:
                self.page.close()
            except Exception:                          # noqa: BLE001 — 收摊失败不算判据
                pass
        if self.kernel is not None:
            try:
                self.kernel.close()
            except Exception:                          # noqa: BLE001
                pass
        if self.kind == "device" and self.host is not None:
            try:
                self.host.app.close()                  # 恒 keep=True 的 DeviceApp：自己不 force-stop
            except Exception:                          # noqa: BLE001
                pass
            if not self.keep:
                # 关壳这一步由本工具做（`DeviceApp` 收的是 keep=True，它不会替我们关）
                try:
                    self.adb.shell("am force-stop %s" % lab.APK_PKG, check=False)
                except lab.EnvError as exc:
                    self.notes.append("关壳没做完（%s）" % exc)
        if self.kind == "edge" and not self.keep:
            try:
                self.adb.shell("am force-stop %s" % EDGE_PKG, check=False)
            except lab.EnvError as exc:
                self.notes.append("关平板 Edge 没做完（%s）" % exc)
        if not self.keep:
            shutil.rmtree(self.mirror, ignore_errors=True)


def open_adb(opts: Options) -> Any:
    """找 adb + 挑一台设备。缺哪样说哪样（都是 `EnvError` → 退 2）。"""
    adb = lab.Adb(lab.find_adb(opts.adb))
    adb.serial = lab.pick_device(adb, opts.serial)
    return adb


def device_label(adb: Any) -> str:
    """一行身份读数：型号 / Android 版本（**不碰 `dumpsys`** —— 那一条在这台机器上会卡死，T11）。"""
    try:
        raw = adb.shell("getprop ro.product.model; getprop ro.build.version.release",
                        check=False, timeout=15.0) or ""
    except lab.EnvError as exc:
        return "（读不到型号：%s）" % exc
    parts = [line.strip() for line in raw.splitlines() if line.strip()]
    if not parts:
        return "（读不到型号）"
    model = parts[0]
    version = parts[1] if len(parts) > 1 else "?"
    return "%s / Android %s" % (model, version)


def resolve_lib(explicit: str | None) -> Path:
    """`--edge` 那条路的资源库：`--lib` → `$YF_RESOURCE_LIB` / `$JJS_RESOURCE_LIB` → v1 仓库那一跳。

    判据与产品一致（目录里有 `coverage.db`），探测顺序直接用 `tablet_lab.resolve_lib()` 那一份。
    """
    if explicit:
        path = Path(explicit).expanduser()
        if (path / "coverage.db").is_file():
            return path
        raise EnvProblem("`--lib` 指到 %s，但那底下没有 coverage.db（资源库的标记文件）" % path)
    found = lab.resolve_lib()
    if found is None:
        raise EnvProblem(
            "找不到行情资源库（`YF_RESOURCE_LIB` / `JJS_RESOURCE_LIB` / v1 仓库都没有 coverage.db）。"
            "--edge 这条路的内核在 PC 上，必须有库：设 YF_RESOURCE_LIB，或 `--lib <目录>`。"
            "（要问设备上的内嵌壳就不用库：去掉 --edge）")
    return Path(found)


def open_device_session(opts: Options, adb: Any, mirror: Path) -> Session:
    """缺省路由：让平板上的壳自己起内核，接管它的 CDP 与内核转发。"""
    # **不继承票 06 的「干净一跑」**：`DeviceApp.start()` 默认会先把设备根清成「本趟的第一局」
    # （records / config / theme / annotations 全删）。那是三条**环**的语义（`first_run` 断言
    # `0 局`、`accept_v0` 断言主指标是 MA），探针不能要：问一句「设备上有几局 / 主题是什么」
    # 不该先把答案清成 0，更不该删掉存档。所以构造时恒传 `keep=True`（= `DeviceApp` 的「不清」档，
    # 报告里记 `clean=skipped(keep)`），收摊时由本工具按 `--keep` 决定关不关壳。
    app = device_mod.DeviceApp(adb, mirror, keep=True, timeout=90.0, boot_timeout=60.0)
    try:
        app.start()          # pin_awake → am start（不带 -e url）→ pid → socket → CDP → boot.json
    except BaseException:
        app.close()
        raise
    session = Session(host=DeviceHost(app), adb=adb, mirror=mirror, keep=opts.keep,
                      kind="device", forward_port=app.forward_port)
    boot = dict(getattr(app, "boot", {}) or {})
    session.display("路由    %s（壳自己起 CPython；PC 只接管 CDP 与内核 HTTP）"
                    % DeviceHost.route)
    session.display("设备    %s  %s" % (adb.serial or "?", device_label(adb)))
    session.display("页面    %s（设备端口 %s → PC forward tcp:%s）"
                    % (boot.get("url") or "http://127.0.0.1:<port>/", boot.get("port"),
                       app.port))
    session.display("设备根  %s" % (app.device_root or "（boot.json 没给 root）"))
    session.display("镜像    %s" % mirror)
    session.display("启动    boot_ms=%s / python=%s / pack=%s"
                    % (boot.get("boot_ms"), boot.get("python"), boot.get("pack")))
    if not boot.get("pack"):
        # 不是环境不合格：空态本身也是能问的问题（`embedded_evidence --counter-proof` 就问它）。
        # 但要把「怎么把包装上去」说清楚，否则下一个人会以为是产物坏了。
        session.notes.append(
            "设备上没有数据包（`files/pack/*.jjspack` 空）：界面停在 05 空态、`data.source` 会是 "
            "`none`。要装包：`adb push <包> /data/local/tmp/x.jjspack` + "
            "`adb shell run-as %s cp /data/local/tmp/x.jjspack files/pack/`" % lab.APK_PKG)
    return session


def open_edge_session(opts: Options, adb: Any, mirror: Path) -> Session:
    """P3a 调试回路：PC 起内核 → `adb reverse` → 平板 Edge 打开 → `adb forward` 接管 CDP。"""
    lib = resolve_lib(opts.lib)
    kernel = uiapp.App(root=mirror / "kernel", resource_lib=lib, seed=None,
                       env={"JJS_CAPABILITIES": lab.CAPS}, timeout=60.0)
    page = None
    forward_port = 0
    try:
        port = kernel.start_kernel_only()          # 只起内核，浏览器在平板上
        adb.run("reverse", "tcp:%d" % port, "tcp:%d" % port)
        adb.shell("input keyevent KEYCODE_WAKEUP", check=False)   # 锁屏时触摸不 ack（T10）
        url = "http://127.0.0.1:%d/" % port
        forward_port, _target, page = lab.open_window(adb, url, apk=False)
    except BaseException:
        if page is not None:
            try:
                page.close()
            except Exception:                       # noqa: BLE001
                pass
        if forward_port:
            try:
                adb.run("forward", "--remove", "tcp:%d" % forward_port, check=False)
            except lab.EnvError:
                pass
        kernel.close()
        raise
    session = Session(host=EdgeHost(page, url, mirror), adb=adb, mirror=mirror,
                      keep=opts.keep, kind="edge", forward_port=forward_port,
                      reverse_port=port, kernel=kernel, page=page)
    session.display("路由    %s（内核在 PC，页面在平板 Edge）" % EdgeHost.route)
    session.display("设备    %s  %s" % (adb.serial or "?", device_label(adb)))
    session.display("页面    %s（PC 内核 %d → adb reverse；CDP forward tcp:%d）"
                    % (url, port, forward_port))
    session.display("资源库  %s" % lib)
    session.display("镜像    %s" % mirror)
    return session


# --------------------------------------------------------------------- 动作

@dataclass
class Poll:
    """一次 `--wait` 的结果：成没成、轮询了几次、花了多久、最后一次读到什么。"""

    ok: bool
    value: Any
    polls: int
    ms: float


def poll_js(host: Host, expression: str, *, timeout: float = DEFAULT_TIMEOUT,
            interval: float = DEFAULT_INTERVAL) -> Poll:
    """把同一个表达式轮询到 **JS 为真**；超时返回最后一次读到的值（判红交给调用方）。

    不做「读不到就算还没到」的吞异常：谓词本身写错（JS 抛错）时应当立刻说出来 —— 那是一条
    要改的谓词，不是「产品还没到那一帧」。链路断掉照旧抛（上层 `classify` 归环境不合格）。
    """
    started = time.monotonic()
    deadline = started + max(0.0, float(timeout))
    polls = 0
    last: Any = None
    while True:
        polls += 1
        last = host.eval_js(expression)
        if js_truthy(last):
            return Poll(True, last, polls, (time.monotonic() - started) * 1000.0)
        if time.monotonic() >= deadline:
            return Poll(False, last, polls, (time.monotonic() - started) * 1000.0)
        time.sleep(max(0.0, float(interval)))


def run_actions(host: Host, actions: Sequence[Action], *, timeout: float = DEFAULT_TIMEOUT,
                interval: float = DEFAULT_INTERVAL,
                out: Callable[..., None] = say) -> int:
    """按顺序跑那几个入口，返回退出码（`0` 全成 / `1` 有一条没成）。

    一条没成**不**中断后面的动作：问设备常常是「这个没到，但另一个读数我还要」，把剩下的读完
    比立刻退出有用；退出码取最坏的那一条。
    """
    code = EXIT_OK
    for action in actions:
        if action.kind == "js":
            value = host.eval_js(str(action.value))
            out("→ js  %s" % action.value)
            out("   =  %s" % format_value(value))
        elif action.kind == "snapshot":
            out("→ snapshot  ⇒  GET /api/snapshot（内核真值）；screen 来自 DOM")
            print_readings(host.snapshot(), host.screen(), out=out)
        elif action.kind == "click":
            data_id = str(action.value)
            host.click(data_id)
            report = host.click_report(data_id)
            extra = []
            if report.get("element") is False:
                extra.append("元素不在页面上")
            else:
                extra.append("aria-selected=%s" % format_value(report.get("selected")))
                extra.append("hidden=%s" % format_value(report.get("hidden")))
            out("→ click  %s  ⇒  screen=%s  %s"
                % (data_id, format_value(report.get("screen")), "  ".join(extra)))
        elif action.kind == "wait":
            got = poll_js(host, str(action.value), timeout=timeout, interval=interval)
            if got.ok:
                out("→ wait  %s  ⇒ 真（%d 次轮询 / %.0f ms，读到 %s）"
                    % (action.value, got.polls, got.ms, format_value(got.value)))
            else:
                out("→ wait  %s  ⇒ 超时（%.1f s / %d 次轮询，最后读到 %s）"
                    % (action.value, timeout, got.polls, format_value(got.value)))
                code = EXIT_RED
        else:                                     # pragma: no cover - parse_args 只产出这四种
            raise UsageError("不认识的动作 %r" % (action.kind,))
    return code


# --------------------------------------------------------------------- 失败分类

def is_transport_error(text: str) -> bool:
    """这条错是「链路断了」还是「页面上没有那个东西」。

    链路断了（WebView 的 renderer 不 ack、`forward` 掉了、壳被锁屏盖住）是**环境**不合格
    （`docs/05` §12 与陷阱 T10 的口径，退 2）；页面上找不到元素是**这一次问答**的红（退 1）。
    判据只用 `analysis/cdp.py` 自己那几句原话，不猜。
    """
    haystack = str(text or "")
    for needle in ("连接断了", "timed out", "浏览器连接", "WebSocket", "转发没了",
                   "Transport", "transport"):
        if needle in haystack:
            return True
    return False


def classify(exc: BaseException) -> tuple[int, str]:
    """异常 → (退出码, 前缀)。`EnvError` 与链路断掉都归环境；其余归「这次没答上」。"""
    if isinstance(exc, EnvProblem):
        return EXIT_ENV, "[环境]"
    if isinstance(exc, lab.EnvError):
        return EXIT_ENV, "[环境]"
    if isinstance(exc, UsageError):
        return EXIT_ENV, "[用法]"
    if isinstance(exc, (cdp_mod.CDPError, uiapp.AppError)):
        return (EXIT_ENV, "[环境]") if is_transport_error(str(exc)) else (EXIT_RED, "[没答上]")
    return EXIT_RED, "[没答上]"


HINTS = {
    "[环境]": "（链路/设备那一侧的现场：先 `adb devices` 看设备在不在、屏幕是否解锁（T10）、"
              "必要时 `adb kill-server` 后重连）",
    "[没答上]": "（这是这一次问答没成，不是产品红：换个表达式或先 `--snapshot` 看屏幕上是什么）",
}


# --------------------------------------------------------------------- 一次问答

def run(opts: Options) -> int:
    """起会话 → 跑动作 → 收摊。返回退出码。

    会话起不来时也要收摊（镜像目录已经建了、`adb forward` 可能也建了一条）：
    `Session` 只有在成功之后才存在，所以这里自己兜一层。
    """
    mirror = Path(opts.mirror).expanduser() if opts.mirror else default_mirror()
    if not mirror.is_absolute():
        mirror = (ROOT / mirror).resolve()
    rule("设备探针" + ("（--edge：平板 Edge + PC 内核）" if opts.edge else ""))
    say("动作    " + " → ".join(str(action) for action in opts.actions))
    adb = open_adb(opts)
    try:
        session = (open_edge_session if opts.edge else open_device_session)(opts, adb, mirror)
    except BaseException:
        if not opts.keep:
            shutil.rmtree(mirror, ignore_errors=True)
        raise
    code = EXIT_OK
    try:
        code = run_actions(session.host, opts.actions, timeout=opts.timeout,
                           interval=opts.interval)
        if should_shoot(opts):
            name = "%s-%s" % (time.strftime("%H%M%S"), session.kind)
            path = session.host.shot(name)
            say("→ shot   %s" % (path or "（这一条路由拿不到图）"))
        if session.notes:
            say("读数    " + "；".join(session.notes))
    finally:
        session.close()
        if opts.keep:
            rule("保留（--keep）")
            say("镜像    %s" % mirror)
            shots = mirror / "screenshots"
            if shots.is_dir():
                say("截图    %s" % shots)
            say("壳      %s"
                % ("没关（--keep）：页面还在平板上" if session.kind == "device"
                   else "没关（--keep）：平板 Edge 还开着"))
            say("再问一次  python tools\\probe_device.py --snapshot --mirror \"%s\"" % mirror)
        else:
            say("已收摊：撤 forward%s、%s、删镜像 %s"
                % ("+reverse" if session.kind == "edge" else "",
                   "关平板 Edge" if session.kind == "edge" else "关壳（force-stop）",
                   mirror))
    if code == EXIT_RED:
        rule("问题没答上（1）—— 不是产品红")
    else:
        rule("答上了（0）")
    return code


def main(argv: Sequence[str] | None = None) -> int:
    try:
        opts = parse_args(argv)
    except UsageError as exc:
        say("[用法] " + str(exc))
        return EXIT_ENV
    if opts.help:
        print(HELP, end="", flush=True)
        return EXIT_OK
    if opts.version:
        say("probe_device.py %s" % VERSION)
        return EXIT_OK
    try:
        return run(opts)
    except KeyboardInterrupt:
        say("（Ctrl+C：已收摊）")
        return EXIT_ENV
    except Exception as exc:                        # noqa: BLE001 — 分类见 `classify`
        code, prefix = classify(exc)
        say("%s %s: %s" % (prefix, type(exc).__name__, exc))
        hint = HINTS.get(prefix)
        if hint:
            say(hint)
        return code


if __name__ == "__main__":
    raise SystemExit(main())

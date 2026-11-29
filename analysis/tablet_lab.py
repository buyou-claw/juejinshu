# -*- coding: utf-8 -*-
"""平板契约 · device 环：把同一批判据跑在**真平板**上（ADB + 平板自己的 Edge）。

为什么要有这一环（`tablet-p1` 复盘）：P1 的所有数字都是 PC 上「钉视口 + 假 touch」量出来的，
而复盘里两条待人确认项（标签模式 96px 裁切、真机旋转）PC 上复现不了。这一环把它们变成可复跑的命令。

链路（每一步都实测过，2026-11-28，Xiaomi M367FC / Android 17 / 2272×3408 / 400 dpi）：

1. PC 起内核（`uiapp.App.start_kernel_only()`，带资源库与 `JJS_CAPABILITIES=touch=1,dpi=2.5`）；
2. `adb reverse tcp:PORT tcp:PORT` —— 平板于是能访问 `http://127.0.0.1:PORT/`（不碰防火墙、不依赖同网段）；
3. `am start --windowingMode 1 -a VIEW -d URL` —— 强制全屏窗口模式（分屏下量到的是 1222×764，不是基线）；
4. `adb forward tcp:P localabstract:chrome_devtools_remote` —— 平板 Edge（Chromium）把 DevTools 开在抽象
   socket 上，转发之后 PC 这边拿到的就是**同一条 CDP**，`analysis/cdp.py` 直接 `attach`；
5. 跑 `analysis/tablet_probe.js`，判据走 `analysis/tablet_contract.py`（与 sim 环同一份）；
6. 旋转到竖屏再量一次，收尾还原旋转、撤 reverse、关内核。

退出码与门同口径：`0` 全绿 / `1` 产品不合格 / `2` 环境不合格（没 adb、没设备、浏览器没开出来…）。

用法：

    set ADB=E:\\ai_project\\redmik20\\tools\\scrcpy-win64-v5.0.1\\adb.exe
    python analysis\\tablet_lab.py                  # 全流程
    python analysis\\tablet_lab.py --no-rotate      # 不旋转（平板正被占用时）
    python analysis\\tablet_lab.py --shots .tmp_tablet   # 顺带留图（默认不留）
    python analysis\\tablet_lab.py --apk --window   # 壳的六条窗口语义（几何环跑完之后追加）
    python analysis\\tablet_lab.py --apk --container # 壳的四条触摸行为（容器复核）

`--window` 与 `--container` **互斥**：两个开关同时给直接退出 2 —— 窗口环密集 `uiautomator dump`
（这台机器每次都打 `[writeDump] write ERROR: Broken pipe`）会让 adb 整条卡死（`AGENTS.md` T11）。
分开跑，各留各的报告。

`--window` 只和 `--apk` 一起成立：沉浸 / 旋转 / 返回键 / 系统栏 / 错误页都是**调试壳**的语义，
Edge 里没有这些。它跑在几何环之后（那时界面在训练屏、`session.index` 已经推过三根，正好当
「页面没重载」的标尺），只读外部可观察量 —— 探针视口 / `data-screen` / `session.index` /
`uiautomator dump` 的文本与 bounds / `dumpsys window` 的 `visible=` / `pidof`；不比像素、
不读 class 名。默认路径（Edge 几何环）一个字节都不动：那一条是票 04 的现场证据。

`--container`（票 02）同样只和 `--apk` 一起成立，量的是**宿主抢在前面**的那四件事：
长按弹系统「复制/搜索」、双击放大、软键盘顶走坐标、边缘下拉刷新。四条判据各一条，
报告另落 `analysis/reports/tablet-device-container.json`（独立文件，不盖几何环那份），
但这四条的红照样汇进主报告与退出码 —— 换个文件写不等于换个标准。

**术语**：这里的 container = **宿主容器（调试壳）**（WebView + PC 上已经在跑的内核，不嵌
CPython）；交付形态的「容器」（WebView + 内嵌 CPython）见 `GLOSSARY.md`。开关名不改
（票面叫「容器复核」，`AGENTS.md` 与 `docs/05` 都按它写），只在 help 与本节把这个词说清。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Sequence

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
for _extra in (str(REPO), str(REPO / "analysis")):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

#: 本机控制台是 GBK：不重设的话中文报告在管道里全是乱码（`AGENTS.md` T1 的机械要求）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

from analysis import cdp as cdp_mod          # noqa: E402
from analysis import journey as journey_mod  # noqa: E402
from analysis import tablet_contract as contract  # noqa: E402
from analysis import uiapp                   # noqa: E402
from analysis.ux import probe as probe_mod   # noqa: E402

PROBE_JS = (HERE / "tablet_probe.js").read_text(encoding="utf-8")
ALLOWLIST_PATH = HERE / "tablet_allowlist.json"
SIM_REPORT = HERE / "reports" / "tablet-sim.json"
DEVICE_REPORT = HERE / "reports" / "tablet-device.json"

#: `JJS_CAPABILITIES` 的同一条值：内核在 PC 上，它看不见客户端是不是触摸屏（`docs/03` §5）。
CAPS = "touch=1,dpi=2.5"
#: 与 `analysis/tests/v1_golden.py` 同一条兜底路径（资源库四跳的最后一步）。
DEFAULT_V1_ROOT = r"E:\ai_project\trader-pratice"
LIB_ENV_VARS = ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB")


class EnvError(RuntimeError):
    """环境不合格（退出 2）：没 adb、没设备、浏览器没开出来。与「产品红」严格分开。"""


# --------------------------------------------------------------------------- ADB

def find_adb(explicit: str | None = None) -> str:
    for candidate in (explicit, os.environ.get("ADB"), shutil.which("adb")):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise EnvError("找不到 adb：用 `--adb <路径>` 或先 `set ADB=...`"
                   "（本机常见位置：redmik20\\tools\\scrcpy-win64-*\\adb.exe）")


class Adb:
    #: 单条 adb 命令的上限（`adr/0016` 决定 8 的口径：调用一律带超时）。
    #: 这台平板实测会整台卡住（`dumpsys` 拿着锁、adbd 不应答），没有超时就是无限等 ——
    #: 卡死必须落成「环境不合格（退出 2）」，不能把一次跑批挂成僵尸进程。
    TIMEOUT = 30.0

    def __init__(self, path: str, serial: str | None = None, timeout: float | None = None) -> None:
        self.path = path
        self.serial = serial
        self.timeout = float(timeout if timeout is not None else self.TIMEOUT)

    def run(self, *args: str, check: bool = True, timeout: float | None = None) -> str:
        cmd = [self.path] + (["-s", self.serial] if self.serial else []) + list(args)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=float(timeout or self.timeout))
        except subprocess.TimeoutExpired:
            raise EnvError("adb %s 超过 %.0f s 没回：adbd 卡住了（`adb kill-server` 后重连再跑）"
                           % (" ".join(args), float(timeout or self.timeout))) from None
        if check and proc.returncode != 0:
            raise EnvError("adb %s 失败（%d）：%s" % (" ".join(args), proc.returncode,
                                                     (proc.stderr or proc.stdout).strip()))
        return proc.stdout

    def shell(self, command: str, check: bool = True, timeout: float | None = None) -> str:
        return self.run("shell", command, check=check, timeout=timeout)

    def devices(self) -> list[str]:
        """已授权的设备序列号。mDNS 别名（`adb-XXXX-...._adb-tls-connect._tcp`）剔掉：
        它是**同一个设备**的第二条传输，跟着 `ip:5555` 那条一起出现（本机实测 3 条 = 2 台）。
        留着它只会让「连着几台」这个判断永远大于 1。"""
        out = self.run("devices")
        found = []
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device" and "_adb-tls-connect._tcp" not in parts[0]:
                found.append(parts[0])
        return found


def pick_device(adb: Adb, wanted: str | None) -> str:
    if wanted:
        return wanted
    env = os.environ.get("ADB_SERIAL", "").strip()
    if env:
        return env
    found = adb.devices()
    if not found:
        raise EnvError("没有已授权的 adb 设备（平板没连？`adb connect <ip>:5555` 或插 USB）")
    if len(found) > 1:
        raise EnvError("连着 %d 台设备，用 `--serial` 指定一台：%s"
                       % (len(found), " / ".join(found)))
    return found[0]


def device_facts(adb: Adb) -> dict[str, Any]:
    """平板当前形状：物理尺寸、密度、旋转、是否分屏、窗口边界。报告里留证。"""
    raw = adb.shell("wm size; wm density; settings get system user_rotation; "
                    "settings get system accelerometer_rotation; "
                    "dumpsys activity activities | grep -m1 -o 'mInSplitScreen=[a-z]*'; "
                    "dumpsys activity activities | grep -m1 -o 'mAppBounds=Rect([^)]*)'; "
                    "getprop ro.product.model; getprop ro.build.version.release")
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    facts: dict[str, Any] = {"raw": lines}
    for line in lines:
        if line.startswith("Physical size:"):
            facts["size"] = line.split(":", 1)[1].strip()
        elif line.startswith("Physical density:"):
            facts["density"] = line.split(":", 1)[1].strip()
        elif line.startswith("mInSplitScreen="):
            facts["split"] = line.split("=", 1)[1] == "true"
        elif line.startswith("mAppBounds="):
            facts["app_bounds"] = line
        elif line.startswith("ro.") or line.isdigit():
            pass
    facts["model"] = lines[-2] if len(lines) >= 2 else None
    facts["android"] = lines[-1] if lines else None
    facts["user_rotation"] = lines[2] if len(lines) > 2 else None
    return facts


# --------------------------------------------------------------------------- 内核

def resolve_lib() -> Path | None:
    candidates = [os.environ.get(name, "").strip() for name in LIB_ENV_VARS]
    candidates.append(str(Path(DEFAULT_V1_ROOT) / "resource_lib"))
    for raw in candidates:
        if raw and (Path(raw) / "coverage.db").is_file():
            return Path(raw)
    return None


# --------------------------------------------------------------------------- CDP

def cdp_targets(port: int) -> list[dict[str, Any]]:
    with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def am_start_command(embedded: bool, url: str | None = None) -> str:
    """壳的启动命令：**嵌入形态不带 `-e url`**。

    这两种形态的差别只有这一行（`MainActivity.urlFrom` 读的就是这个 extra）：
    - `-e url …` → P3a 的调试回路：内核在 PC 上，壳只当浏览器；
    - 不带 → 内嵌形态：壳自己解界面、找包、起 CPython（`adr/0016` 决定 1 的交付形态）。
    P3b 票 07 的「自足证据」全靠这一行没有 extra —— 带上了，PC 还在链路里。
    """
    if embedded:
        return "am start -n %s" % APK_ACT
    return "am start -n %s -e url '%s'" % (APK_ACT, url or "")


def run_as(adb: "Adb", *args: str, check: bool = False) -> str:
    """在壳的私有目录里跑一条命令（debug 包 `run-as` 可用；`files/**` 只有它能读）。"""
    import shlex

    return adb.shell("run-as %s %s" % (APK_PKG, " ".join(shlex.quote(part) for part in args)),
                     check=check)


def read_boot(adb: "Adb", timeout: float = 20.0, pid: str | None = None) -> dict[str, Any]:
    """等 `boot.json` 出现并属于**当前**这个进程，返回收据。

    为什么要认 pid：上一次跑留下的 `boot.json` 还在原地，只看「文件在」会读到上一轮的端口
    （真机上那端口早没人监听了），接着整条 CDP 链路都接在一个不存在的地址上。
    """
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        text = run_as(adb, "cat", BOOT_RECEIPT)
        if text.strip().startswith("{"):
            try:
                payload = json.loads(text)
            except ValueError:
                payload = None
            if payload:
                if pid is None or str(payload.get("pid") or "") == str(pid):
                    return dict(payload)
                last = "pid %s != %s" % (payload.get("pid"), pid)
        time.sleep(0.25)
    raise EnvError("%.0fs 内没读到 %s（%s）：壳起来了吗？`run-as %s ls files/` 看一眼"
                   % (timeout, BOOT_RECEIPT, last or "文件不在", APK_PKG))


def wait_target(port: int, url: str, timeout: float = 30.0, *,
                any_page: bool = False) -> dict[str, Any]:
    """等 CDP 里出现那个页面。

    `any_page=True` 只认「有页面」，不认地址 —— 错误页是用 `loadDataWithBaseURL(null, …)`
    写进去的，它的 URL 是 `data:text/html,…`，拿原地址永远等不到（窗口语义票 06 那一格）。
    默认 `False`：Edge 与壳的常规接管仍然按地址对号，行为一个字节没变。
    """
    deadline = time.monotonic() + timeout
    last: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        try:
            last = cdp_targets(port)
            for target in last:
                if target.get("type") != "page":
                    continue
                if any_page or url.rstrip("/") in str(target.get("url", "")):
                    return target
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(0.4)
    titles = [t.get("url") for t in last]
    raise EnvError("%.0fs 内平板上没出现 %s（当前标签：%s）" % (timeout, url, titles))


def probe(page: cdp_mod.CDP, hit_min: float) -> dict[str, Any]:
    return dict(page.eval_js(PROBE_JS + "\n;__jjsProbe({hitMin: %s})" % hit_min) or {})


# --------------------------------------------------------------------------- 调试壳（P3a）

#: 调试壳的包名与启动组件。壳只装一个 WebView，界面指向 PC 上的内核（`adr/0016` 决定 1 的开发形态）。
APK_PKG = "com.juejinshu.shell"
APK_ACT = "com.juejinshu.shell/.MainActivity"
#: WebView 的 devtools socket 名：`@webview_devtools_remote_<pid>`（Edge 那条叫 `chrome_devtools_remote`）
APK_SOCKET_RE = r"@(webview_devtools_remote_\d+)"
#: 嵌入形态（P3b 票 06/07）：壳自己起内核，端口是它自己挑的，PC 不知道。
#: 等页面时只认这个前缀 —— **不能** `any_page`：启动过渡页是 `about:blank`，
#: 抓它等于把「正在启动内核…」当成产品页去量（几何全 0）。
EMBEDDED_PAGE_PREFIX = "http://127.0.0.1:"
#: 壳写在根目录的那张收据（`jjsboot._write_receipt`）：端口 / 界面 / 包 / boot_ms。
BOOT_RECEIPT = "files/jjs-root/boot.json"


def app_pid(adb: Adb, timeout: float = 10.0) -> str:
    """等壳的进程起来，返回 pid（空 = 没起来）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pid = (adb.shell("pidof %s" % APK_PKG, check=False) or "").strip()
        if pid:
            return pid.split()[0]
        time.sleep(0.2)
    return ""


def wait_webview_socket(adb: Adb, timeout: float = 30.0, pid: str | None = None) -> str:
    """等壳把 WebView 的 devtools socket 开出来，返回不带 `@` 的名字。

    壳里 `setWebContentsDebuggingEnabled(true)` 之后 /proc/net/unix 才有这一条；
    读不到只有三种原因：APK 没装、进程没起来、调试开关没开。

    `pid` 给了就**只认这个 pid 的 socket**：`/proc/net/unix` 里别的应用（WebView 壳多得很，
    这台平板上就有）也会挂 `webview_devtools_remote_<它的 pid>`，挑第一行会接到别人家去
    —— 那样 `/json/list` 要么空、要么是别人的页面。
    """
    pattern = (r"@(webview_devtools_remote_%s)(?!\d)" % pid) if pid else APK_SOCKET_RE
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hit = re.search(pattern, adb.shell("cat /proc/net/unix", check=False) or "")
        if hit:
            return hit.group(1)
        time.sleep(0.4)
    raise EnvError("%.0fs 内没等到 %s：APK 装了吗（`adb install -r` 那个 app-debug.apk）？"
                   "壳起来了吗（`am start -n %s`）？" % (timeout, pattern, APK_ACT))


def open_window(adb: Adb, url: str, *, apk: bool = False, embedded: bool = False,
                timeout: float = 30.0,
                any_page: bool = False) -> tuple[int, dict[str, Any], cdp_mod.CDP]:
    """把窗口开出来并接管 CDP，返回 `(forward_port, target, page)`。

    三条路的**唯一**区别是「谁在跑那个页面」：
    - Edge：`am start -a VIEW -d URL` → `localabstract:chrome_devtools_remote`；
    - 调试壳：`am start -n PKG/.MainActivity -e url URL` → `localabstract:webview_devtools_remote_<pid>`；
    - 调试壳 + `embedded=True`（P3b 票 07）：`am start -n PKG/.MainActivity`（**不带 `-e url`**）
      → 同一个 socket；壳自己起内核，PC 不知道端口，所以按「本机地址」前缀等页面。
    `adb forward` / `CDP.attach` 一模一样 —— 所以设备环换容器、换形态都不用换驱动。

    `any_page=True` 透传给 `wait_target`：只有错误页那一格用（它的 URL 是 `data:`，见那里的注释）。
    嵌入形态**不许**用它：`about:blank` 的启动过渡页会先出现，抓它就量错了页。
    """
    if apk:
        adb.shell("am force-stop " + APK_PKG, check=False)
        adb.shell(am_start_command(embedded, url))
        sock = wait_webview_socket(adb, timeout=timeout, pid=app_pid(adb, timeout=timeout))
    else:
        adb.shell("am start --windowingMode 1 -a android.intent.action.VIEW -d '%s'" % url)
        sock = "chrome_devtools_remote"
    forward_port = cdp_mod.free_port()
    adb.run("forward", "tcp:%d" % forward_port, "localabstract:%s" % sock)
    match = EMBEDDED_PAGE_PREFIX if (apk and embedded) else url
    target = wait_target(forward_port, match, timeout=timeout, any_page=any_page)
    page = cdp_mod.CDP.attach(str(target["webSocketDebuggerUrl"]), timeout=30)
    page.touch_mode = True                 # 平板上手指就是手指：点击一律派发成触摸
    return forward_port, target, page


def wait_live(page: cdp_mod.CDP, timeout: float = 40.0) -> bool:
    """等训练屏出现。`data-screen` 的值是小写 `live`（`test_shell_tablet_layout.py` 里的
    `"LIVE"` 是模板占位符，别照抄成字面量 —— 这一行最初就抄错，导致「点了没进训练屏」的假红）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if page.eval_js("(function(){var s=document.querySelector('.screen:not([hidden])');"
                        "return !!s && s.getAttribute('data-screen') === 'live'})()"):
            return True
        time.sleep(0.25)
    return False


# --------------------------------------------------------------------------- 窗口语义（P3 票 01）

#: 沉浸态横屏的基线视口（`adr/0016` 决定 3：**只有全屏/沉浸才拿得到**，浏览器里永远差 129 px）。
WINDOW_VIEWPORT = (1363, 909)
#: 返回键对话框的三句文本（`android/app/src/main/res/values/strings.xml`）。
#: 判据比**文本**不比像素：那是系统 AlertDialog，字号与字体随系统设置变。
BACK_BUSY = "这一局还在进行"
BACK_FINISH = "结束并结算"
BACK_KEEP = "继续训练"
#: 错误页（`MainActivity.errorPage`）三样缺一不可：标题、地址（判据里拼端口）、怎么办。
ERROR_TITLE = "内核没连上"
ERROR_HOWTO = "adb reverse"
#: 首页统计的局数读数（`juejinshu/ui/index.html` 的 `data-test="home.stat.sessions"`）。
SESSIONS_TEST = "home.stat.sessions"
#: `uiautomator dump` 的落盘点（只在设备上，不入库）。
UI_DUMP = "/sdcard/_jjs_window.xml"

#: 一次读完的外部可观察量：当前屏 / 相位 / 交易游标 / 首页局数 / 持仓数量。
#: 持仓的两个读数都留：`qty` 是快照里的 `account.long.qty + account.short.qty`（内核算的），
#: `qty_test` 是界面上 `data-test="account.qty"` 那格字（人看到的）。`account` 分区里没有
#: 顶层的 `qty`（`domain/session.py` 的 `account()`：cash/equity/long/short/stop_price），
#: 审这格时要按两本账加，别去取一个不存在的字段。
STATE_JS = (
    "(function(){var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
    "var d=(document.body&&document.body.dataset)||{};"
    "var n=document.querySelector('[data-test=\"" + SESSIONS_TEST + "\"]');"
    "var a=s.account||{};var lg=(a.long||{}).qty,sh=(a.short||{}).qty;"
    "var qt=document.querySelector('[data-test=\"account.qty\"]');"
    "return {screen:d.screen||null,phase:s.phase||null,"
    "index:(s.session&&s.session.index!=null)?s.session.index:null,"
    "sessions:n?String(n.textContent||'').trim():null,"
    "qty:(lg==null&&sh==null)?null:(Number(lg||0)+Number(sh||0)),"
    "qty_test:qt?String(qt.textContent||'').trim():null,"
    "trades:Array.isArray(s.trades)?s.trades.length:null};})()")

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
#: `uiautomator dump` 的属性值是转义过的（`&amp;` / `&quot;` / `&#10;`）：判据要比人读到的字。
_XML_ENTITIES = (("&quot;", '"'), ("&lt;", "<"), ("&gt;", ">"),
                 ("&#10;", "\n"), ("&#13;", "\r"), ("&amp;", "&"))
#: `dumpsys window` 里两种写法都认：新版本 `visible=true`，老一点的是 `isVisible=true`。
_STATUS_VISIBLE_RE = re.compile(r"visible=(true|false)", re.IGNORECASE)
#: 退一步的兜底：窗口可见性位（0=VISIBLE，4=INVISIBLE，8=GONE）。
_STATUS_VIEW_RE = re.compile(r"mViewVisibility=0x([0-9a-fA-F]+)")


def _unescape(text: str) -> str:
    for raw, cooked in _XML_ENTITIES:
        text = text.replace(raw, cooked)
    return text


def parse_ui_nodes(xml_text: str) -> list[dict[str, Any]]:
    """`uiautomator dump` 的 XML → **有文本**的节点（`text` / `bounds` / `center`）。

    用正则而不是 XML 解析器：dump 的 `text` 属性里常有未转义的引号与换行，解析器会整棵树
    报废；正则只报废那一条。空文本的容器节点一律丢掉 —— 判据要的是「屏幕上写了什么」。
    """
    nodes: list[dict[str, Any]] = []
    for tag in re.finditer(r"<node\b[^>]*>", xml_text or ""):
        raw = re.search(r'\btext="([^"]*)"', tag.group(0))
        if not raw:
            continue
        value = _unescape(raw.group(1)).strip()
        if not value:
            continue
        hit = _BOUNDS_RE.search(tag.group(0))
        box = tuple(int(part) for part in hit.groups()) if hit else None
        nodes.append({"text": value, "bounds": box,
                      "center": [(box[0] + box[2]) // 2, (box[1] + box[3]) // 2] if box else None})
    return nodes


def texts_of(nodes: Sequence[dict[str, Any]]) -> list[str]:
    return [str(node.get("text")) for node in nodes or []]


def find_text(nodes: Sequence[dict[str, Any]], needle: str) -> dict[str, Any] | None:
    """找一句话：**先认完全相等，再退回包含**。

    顺序不能反：返回键对话框的正文里同时写着「结束并结算」和「继续训练」两个按钮名
    （`MainActivity.askFinish` 的 message），先认包含就会点到正文上，点完什么也不会发生。
    """
    if not needle:
        return None
    for node in nodes or []:
        if str(node.get("text") or "").strip() == needle:
            return node
    for node in nodes or []:
        if needle in str(node.get("text") or ""):
            return node
    return None


def parse_status_bars(text: str) -> dict[str, Any]:
    """从 `dumpsys window` 里读系统栏（statusBars）的可见性。

    只认「提到 statusbar 的行」——那是系统栏自己的窗口/InsetsSource。`shown` = 至少一行
    `visible=true`；`hidden` = 读到了行、但一行 true 都没有。都没读到 `visible=` 时退一步看
    `mViewVisibility=0x0`（`0` 是 VISIBLE）。

    **绝对的真/假在这儿不够用**：这台平板上壳根本没在前台时，那些 source 也照样报
    `visible=true`（2026-11-29 实测，lead 复核）。所以窗口语义那一格用的是**差分**：
    沉浸时先量一次基线，唤出后比基线多、2.5 s 后又回到基线（见 `WindowRing.system_bars`）。
    """
    lines = [line.strip() for line in (text or "").splitlines() if "statusbar" in line.lower()]
    flags = [hit.group(1).lower() == "true"
             for line in lines for hit in _STATUS_VISIBLE_RE.finditer(line)]
    if not flags:
        flags = [hit.group(1).lower().lstrip("0") == ""
                 for line in lines for hit in _STATUS_VIEW_RE.finditer(line)]
    return {"lines": lines[:6], "visible": flags, "count": sum(1 for flag in flags if flag),
            "found": bool(lines), "shown": any(flags),
            "hidden": bool(lines) and not any(flags)}


def systemui_count(xml_text: str) -> int:
    """`uiautomator dump` 里 `com.android.systemui` 的节点数（系统栏/通知栏那块）。

    沉浸时通常 0；从边缘摸出来的那 2 s 里才进树。它是 `dumpsys` 那几行的**第二个**证人：
    只有两边说法不一致时才需要人看（读数都留在报告里）。
    """
    return len(re.findall(r'package="com\.android\.systemui"', xml_text or ""))


def logical_size(physical: str, rotation: int | str) -> tuple[int, int] | None:
    """`wm size` 的物理尺寸 + 当前旋转 → 屏幕**逻辑**尺寸（`input` 用的就是这一套坐标）。

    旋转 1 / 3（90° / 270°）宽高对调。`wm size` 有覆盖时它还会多打一行 `Override size:`——
    认「Physical size」那一行（`input` 的坐标系是**屏幕**，不是应用可用的那块）。读不到就 `None`。
    """
    hit = re.search(r"Physical size:\s*(\d+)\s*x\s*(\d+)", physical or "")
    if not hit:
        hit = re.search(r"(\d+)\s*x\s*(\d+)", physical or "")
    if not hit:
        return None
    try:
        quarter = int(str(rotation).strip()) % 4
    except (TypeError, ValueError):
        return None
    width, height = int(hit.group(1)), int(hit.group(2))
    return (height, width) if quarter in (1, 3) else (width, height)


def sessions_count(text: Any) -> int | None:
    """`home.stat.sessions` 的文本（`"3 局"` / `"—"`）→ 局数。读不到就是 `None`。"""
    hit = re.search(r"\d+", str(text or ""))
    return int(hit.group(0)) if hit else None


def _exit_note(readout: dict[str, Any]) -> str:
    """「为什么不算退出」那句话：**读空**与**还在壳里**要分开说（测量失败 ≠ 判据失败）。"""
    if not readout.get("focus_read"):
        return "焦点读不到（`dumpsys window` 没打出 `mCurrentFocus`）：这一条没验到"
    return "焦点还在壳里（%s）" % (readout.get("focus") or "-")


def rotation_failures(portrait_vp: dict[str, Any], after_vp: dict[str, Any],
                      screen_before: str | None, screen_after: str | None,
                      index_before: Any, index_after: Any,
                      *, want: tuple[int, int] = WINDOW_VIEWPORT) -> list[str]:
    """旋转判据：转一圈回到横屏——视口回基线、当前屏不变、交易游标不动（= 页面没重载）。

    竖屏那一次只当**前提**判（视口必须真的是竖的，否则是旋转设置没生效），不当基线：
    竖屏是「能用」不是「好用」（`adr/0016` 决定 3）。
    """
    out: list[str] = []
    width, height = portrait_vp.get("w"), portrait_vp.get("h")
    if not (isinstance(width, int) and isinstance(height, int) and height > width):
        out.append("竖屏那一步视口没变成竖的（%sx%s）：旋转设置没生效？" % (width, height))
    width, height = after_vp.get("w"), after_vp.get("h")
    if (width, height) != tuple(want):
        out.append("转回横屏视口是 %sx%s，不是 %dx%d（沉浸态没拿回来？）"
                   % (width, height, want[0], want[1]))
    if screen_before != screen_after:
        out.append("旋转把当前屏换了：%s → %s" % (screen_before, screen_after))
    if index_before != index_after:
        out.append("交易游标动了 %r → %r：旋转把页面重载了"
                   "（`configChanges` 没覆盖方向，或壳被重建了）" % (index_before, index_after))
    return out


def error_page_failures(text: str, port: int) -> list[str]:
    """错误页判据：标题 + 地址 + 怎么办，三样缺一不可（缺一样人都修不好它）。"""
    body = text or ""
    out: list[str] = []
    if ERROR_TITLE not in body:
        out.append("错误页上没有「%s」（读到 %d 字：%s）"
                   % (ERROR_TITLE, len(body), body[:60].replace("\n", " ") or "空"))
    if ("127.0.0.1:%d" % port) not in body:
        out.append("错误页上没写地址 127.0.0.1:%d" % port)
    if ERROR_HOWTO not in body:
        out.append("错误页上没写怎么办（找不到「%s」）" % ERROR_HOWTO)
    return out


def visible_js(selector: str) -> str:
    """元素此刻是否**真的**显示着（`hidden` / 零盒 / 布局外都不算）。"""
    return ("(function(){var el=document.querySelector(%s);"
            "if(!el||el.hidden||!el.getClientRects().length) return false;"
            "var r=el.getBoundingClientRect();return r.width>0&&r.height>0;})()"
            % json.dumps(selector))


# --------------------------------------------------------------------------- 容器复核（P3 票 02）

#: 容器复核的基线视口：与窗口语义同一个数（`adr/0016` 决定 3 的 1363×909，只有沉浸态拿得到）。
CONTAINER_VIEWPORT = WINDOW_VIEWPORT
#: 壳里菜单项的**真值**来自 `juejinshu/ui/index.html`：`[data-id^="menu."]` 一共 19 个。
#: 拆开看是 **8 + 11** —— 第一列 8 项（标注 / 波段尺 / 量度尺 / 止损 / 指标参数 / 大盘对照 /
#: 图表设置 / 导出 CSV），第二列 11 项（画线八项 + 删除 + 撤销）。评据钉的是「19 项菜单」，
#: 所以选择器必须是 `menu.` 而不是 `menu.draw.`：按后者数只有 11，是**选择器写窄了**，
#: 不是菜单少了 8 项（票面那句 `[data-id^="menu.draw."]` 就是这条窄口径，别照着它把 19 改成 11）。
MENU_SELECTOR = '[data-id^="menu."]'
MENU_DRAW_SELECTOR = '[data-id^="menu.draw."]'
MENU_COUNT = 19
MENU_DRAW_COUNT = 11
#: 票面「点中其中一项」用的那一个（水平线：一点就成，最不容易被别的状态干扰）。
MENU_ITEM = "menu.draw.horizontal"
#: 长按那一档：`docs/02` §7.3 / `adr/0018` 决定 2 —— 600 ms 起菜单。
LONG_PRESS_MS = 600
#: 双击的两次触摸间隔上限（票面 `<300 ms`）。取 90 ms：真手指连点大约就是这个量级，
#: 而它离 300 ms 的判据上限还留 3 倍余量 —— 判据红了就是真红了，不是「我点得不够快」。
DOUBLE_TAP_GAP_MS = 90
#: 软键盘的读数（票面：`dumpsys input_method | grep -m1 mInputShown`）。
IME_CMD = "dumpsys input_method | grep -m1 mInputShown"
#: 软键盘出现在/消失的等待上限。WebView 上 IME 的 ack 比 Edge 慢一个量级（`docs/02` §12）。
IME_TIMEOUT = 12.0
#: 容器复核的报告落点：**独立文件**，不盖几何环的 `tablet-device.json`
#: （那张是票 04 的 Edge 780 现场证据；`--window` 的六条也另有 `tablet-device-window.json`）。
CONTAINER_REPORT = HERE / "reports" / "tablet-device-container.json"
#: 窗口语义（票 01）的落点，同样独立。
WINDOW_REPORT = HERE / "reports" / "tablet-device-window.json"
#: 嵌入形态（P3b 票 07）几何环的落点：与 Edge 780 那张、调试壳那张都不许互相覆盖。
EMBEDDED_REPORT = HERE / "reports" / "tablet-device-embedded.json"
#: 嵌入形态两条计时的落点（冷启动 / 开局，各三遍取中位）。
TIMING_REPORT = HERE / "reports" / "embedded-timing.json"
#: 菜单项的真值从这一份 HTML 里读（`index.html` 是菜单定义的唯一出处）。
INDEX_HTML = REPO / "juejinshu" / "ui" / "index.html"

_MENU_ID_RE = re.compile(r'data-id="(menu\.[A-Za-z0-9_.]+)"')
#: `mInputShown=true` / `mInputShown=false`；老一点的分支打 `InputShown`。
_IME_SHOWN_RE = re.compile(r"\b(?:mInputShown|InputShown)\s*=\s*(true|false)", re.IGNORECASE)


def parse_menu_ids(html: str) -> list[str]:
    """`index.html` → 菜单项的 `data-id`（去重、保序）。

    保序是为了报告好读（第一列 8 项在前、画线那群在后）；判据只用**个数**。
    只认 `menu.` 开头的：`chart.menu` 是那个容器的 id，不属于菜单项。
    """
    out: list[str] = []
    for hit in _MENU_ID_RE.finditer(html or ""):
        ident = hit.group(1)
        if ident not in out:
            out.append(ident)
    return out


def parse_ime_shown(text: str) -> bool | None:
    """`dumpsys input_method` 的一行 → 软键盘在不在。读不出来是 `None`（不许当成「不在」）。

    为什么不用「`mInputShown` 出现就算在」：这个字段在壳里就是 `mInputShown=false` 一路打过来的，
    出现过 ≠ 弹出过。只认 `=true` / `=false`，其余一律 `None` 交给判据去说「读不到」。
    """
    hit = _IME_SHOWN_RE.search(text or "")
    if not hit:
        return None
    return hit.group(1).strip().lower() == "true"


def dispatch_point(rect: dict[str, float], vp: dict[str, Any]) -> tuple[float, float]:
    """元素的**布局**盒子中心 → `Input.dispatchTouchEvent` 认的那个点。

    真机上这两个坐标系不是同一个：`getBoundingClientRect()` 给的是**布局视口**坐标，
    而 CDP 的触摸按**可视视口**解释（`docs/05` §13.3 第 3 条：软键盘一弹，
    按布局坐标算出的「提交」中心偏 54 px，落到背景上）。缩放大于 1 时还要按 `scale` 折算。
    可视视口就是把布局视口平移了 `offsetLeft/offsetTop` 再按 `scale` 缩放 —— 这里只做平移与缩放，
    不做别的（`documentElement` 自身不滚，容器里滚动的是 `.screen`，它已经算在 `rect` 里了）。
    """
    x = float(rect["x"]) + float(rect["width"]) / 2.0
    y = float(rect["y"]) + float(rect["height"]) / 2.0
    scale = float(vp.get("scale") or 1.0) or 1.0
    return ((x - float(vp.get("offX") or 0.0)) / scale,
            (y - float(vp.get("offY") or 0.0)) / scale)


def menu_failures(*, in_page: int, expected: int, draw_items: int,
                  pressed: str, armed_tool: str | None, menu_hidden: bool) -> list[str]:
    """长按菜单判据：19 项数得对、点得中、点完菜单收起来且工具真的装上了。

    「系统长按把我们的菜单顶掉」在这个判据里是**自然红**：系统菜单（复制/搜索）冒出来时，
    我们的 `chart.menu` 根本不会变成可见，第一句就点了；即便它出来了，系统菜单也会挡住那一项，
    于是 `armedTool` 读不到 —— 两处都会红，不必单独去认系统菜单长什么样。
    """
    out: list[str] = []
    if in_page != expected:
        out.append("长按之后页面里的菜单项是 %d 个，index.html 定义的是 %d 个（%s 数出来 %d 个）"
                   % (in_page, expected, MENU_DRAW_SELECTOR, draw_items))
    if armed_tool != pressed.rsplit(".", 1)[-1]:
        out.append("点了 %s 之后 `JJS.draw.armedTool()` 是 %r，不是 %r："
                   "这一下没落到我们的菜单项上（系统长按菜单顶上来了？）"
                   % (pressed, armed_tool, pressed.rsplit(".", 1)[-1]))
    if not menu_hidden:
        out.append("点了 %s 之后菜单还开着（`chart.menu` 没 hidden）" % pressed)
    return out


def zoom_failures(*, scale_before: Any, scale_after: Any,
                  doc_before: dict[str, Any], doc_after: dict[str, Any]) -> list[str]:
    """双击判据：`visualViewport.scale` 仍是 1，页面文档宽高一个像素都没变。

    两个都判：壳里双击放大有时只放大视觉视口（`scale` 变、`scrollWidth` 不变），
    有时反过来（布局被撑开）。任一变了都不是「不缩放」。
    """
    out: list[str] = []
    try:
        zoomed = abs(float(scale_after) - 1.0) > 1e-3
    except (TypeError, ValueError):
        out.append("双击之后读不到 `visualViewport.scale`（%r）" % (scale_after,))
        zoomed = False
    else:
        if zoomed:
            out.append("双击图上空白把页面放大了：`visualViewport.scale` %r → %r（应为 1）"
                       % (scale_before, scale_after))
    for key, label in (("sw", "宽"), ("sh", "高")):
        before, after = doc_before.get(key), doc_after.get(key)
        if before is None or after is None:
            out.append("双击前后读不到页面文档%s（%r → %r）" % (label, before, after))
        elif abs(float(after) - float(before)) > 1.0:
            out.append("双击之后页面文档%s变了：%r → %r" % (label, before, after))
    return out


def pinch_failures(*, scale_after_pinch: Any, scale_restored: Any,
                   where: str = "图表区之外") -> list[str]:
    """捏合那一条：**缩放这条路还活着，而且收得回去**。

    `scale_after_pinch != 1` 才叫「捏合是活的缩放通道」；收不回来（`scale_restored != 1`）
    就是把页面留在一个被放大的状态里 —— 后面每一步的点坐标都会跟着漂，必须红。

    `where` 写清这一记捏在哪儿：图表区是 `touch-action:none`，那里捏不动是**设计**，
    所以断言放在图表区**之外**（2026-11-29 实测：顶栏捏合能到 5 倍再收回到 1）。
    """
    out: list[str] = []
    try:
        zoomed = abs(float(scale_after_pinch) - 1.0) > 1e-3
        back = abs(float(scale_restored) - 1.0) <= 1e-3
    except (TypeError, ValueError):
        return ["捏合之后读不到 `visualViewport.scale`（%r → %r）"
                % (scale_after_pinch, scale_restored)]
    if not zoomed:
        out.append("%s双指捏合没有改变 `visualViewport.scale`（仍是 %r）："
                   "「缩放只能靠捏合」这句话就没被证到 —— 整页的缩放通道也关了？"
                   % (where, scale_after_pinch))
    if not back:
        out.append("%s捏合后反向收回，`visualViewport.scale` 是 %r 不是 1："
                   "页面被留在放大态，后面的坐标全会漂" % (where, scale_restored))
    return out


def keyboard_failures(*, ime_shown: bool | None, submit_before: dict[str, float] | None,
                      qty_before: Any, qty_after: Any, dialog_open: bool) -> list[str]:
    """软键盘判据：键盘真的弹出来了、提交按钮量得到、点了真的成交。

    `submit_before` 是键盘弹出那一刻的盒子，**只用来算触点坐标**（`dispatch_point`），
    不再和「点之前再量一次」比：两次读数背靠背、中间没有任何动作，那个差恒为 0 —— 是条
    恒等断言（评审第 4 条：旧报告里两次都是 608.8 / 566.75）。判红判的是「成交」。
    """
    out: list[str] = []
    if ime_shown is None:
        out.append("读不到软键盘状态（`%s` 没给出 true/false）：这一条考的是坐标被键盘顶跑，"
                   "没有键盘就没考" % IME_CMD)
    elif not ime_shown:
        out.append("点了数量框软键盘没弹出来（`%s` = false）：坐标没被顶跑这件事不算验过"
                   % IME_CMD)
    if submit_before is None:
        out.append("键盘弹出时读不到 `order.submit` 的 `getBoundingClientRect()`")
    if dialog_open:
        out.append("点了提交之后下单框还开着：坐标落空了（键盘把按钮顶跑了）")
    elif qty_before is None or qty_after is None:
        out.append("读不到持仓数量 `account.qty`（%r → %r）" % (qty_before, qty_after))
    elif float(qty_after) <= float(qty_before):
        out.append("点了提交之后 `account.qty` 没变（%r → %r）：这一单没成交"
                   % (qty_before, qty_after))
    return out


def overscroll_failures(*, doc: dict[str, Any], vp: dict[str, Any],
                        url_before: str | None, url_after: str | None,
                        screen_before: str | None, screen_after: str | None,
                        index_before: Any, index_after: Any,
                        on_home: dict[str, bool]) -> list[str]:
    """overscroll 判据：页面的文档滚动条一动不动、文档高度不因手势增长、没有下拉刷新。

    「下拉刷新」在 WebView 里的表现是**页面重载**（URL 不变但重启一遍），所以用两样东西认它：
    `train.start` 还在不在（重载会回到首页），以及当前屏与交易游标有没有跳。
    """
    out: list[str] = []
    top = doc.get("seTop")
    if top is None:
        out.append("读不到 `document.scrollingElement.scrollTop`")
    elif abs(float(top)) > 0.5:
        out.append("图表区拖动把 `scrollingElement.scrollTop` 滚到 %r（应为 0）" % (top,))
    sh, ih = doc.get("seSH"), vp.get("h")
    if sh is None or ih is None:
        out.append("读不到页面文档高度或视口高度（seSH=%r innerH=%r）" % (sh, ih))
    elif float(sh) > float(ih) + 1.0:
        out.append("拖完之后页面文档高度 %r > 视口 %r + 1：文档因手势长高了（overscroll 漏到了页面）"
                   % (sh, ih))
    if url_before != url_after:
        out.append("拖动把地址换了：%r → %r（下拉刷新 / 误触链接）" % (url_before, url_after))
    if screen_before != screen_after:
        out.append("拖动把当前屏换了：%r → %r（下拉刷新把页面重载了？）"
                   % (screen_before, screen_after))
    if index_before != index_after:
        out.append("拖动把交易游标动了 %r → %r（下拉刷新把页面重载了？"
                   "或者这一拖被图表当成了取点）" % (index_before, index_after))
    # `train.start` **出现**才是重载：训练屏上本来没有它，拖动把首页拉回来 = 页面重载过。
    if on_home.get("after") and not on_home.get("before"):
        out.append("拖动之后首页的 `train.start` 出现了：页面被重载回首页（下拉刷新）")
    return out


def keyguard_locked(text: str) -> bool:
    """`dumpsys window` 里设备是不是在**锁屏**上（`mDreamingLockscreen=true`）。

    为什么要判它：壳的 Activity 照样起得来、页面照样加载、JS 照样读得到 —— 但锁屏盖在前面时
    WebView 的 renderer **不 ack `Input.dispatchTouchEvent`**，第一下触摸就是 30 s 超时
    （2026-11-29 实测：跑 `--apk` 时平板自己睡了一觉，表象与「headless Edge 掉线」一模一样）。
    这是环境问题，按既有口径走退出 2；读不到就返回 `False`（不猜，让超时那条自己说话）。
    """
    hit = re.search(r"(?:mDreamingLockscreen|mShowingLockscreen)=(true|false)", text or "")
    return bool(hit) and hit.group(1).lower() == "true"


def report_path_for(json_path: str, *, embedded: bool = False, window: bool = False,
                    container: bool = False) -> str:
    """三个附加形态（`--embedded` / `--window` / `--container`）的报告落点裁决。

    `tablet-device.json` 装着票 04 的 Edge 780 现场，**不许被任何一环覆盖**：没显式给 `--json`
    （也就是还指着默认那个路径）时就换成本环自己的落点；给了就听给的那个
    （票 01 的证据命令就是显式给 `--json`）。三环**互斥**（`main()` 先拦了同给的情况，T11），
    所以这里只按「开的是哪一个」取名，不存在两个一起开时的优先级。
    """
    if Path(json_path).resolve() != Path(DEVICE_REPORT).resolve():
        return json_path
    if embedded:
        return str(EMBEDDED_REPORT)
    if window or container:
        return str(CONTAINER_REPORT if container else WINDOW_REPORT)
    return json_path


def ring_report_path(json_path: str, *, window: bool, container: bool) -> str:
    """兼容旧调用（窗口环 / 容器环各一条命令）：等价于 `report_path_for(..., embedded=False)`。"""
    return report_path_for(json_path, embedded=False, window=window, container=container)


def pin_awake(adb: Adb, report: dict[str, Any]) -> dict[str, str]:
    """把屏幕钉住几分钟，返回**原值**（收尾用 `unpin_awake` 原样还回去）。

    这台平板不认 `screen_off_timeout`（设 1 h 也照睡）：唤醒后 8 s 就 Dozing → Asleep。
    屏幕一灭，WebView 的 renderer 就不再 ack `Input.dispatchTouchEvent` —— 页面照样加载、
    探针照样读得到，可**第一下 tap 直接 30 s 超时**（2026-11-29 两次实跑都挂在这里）。
    所以 `--window` 开跑前临时假装插着电 + `svc power stayon`（`stay_on` 只在「插着电」时生效）。
    这不是产品行为，是环境的坑；只影响 `--window`，默认路径一次都不调。
    """
    prev = {"stay_on": adb.shell("settings get global stay_on_while_plugged_in",
                                 check=False).strip(),
            "screen_off": adb.shell("settings get system screen_off_timeout",
                                    check=False).strip()}
    adb.shell("dumpsys battery set ac 1", check=False)
    adb.shell("svc power stayon true", check=False)
    # 唤醒与抹锁屏放在**开窗之前**：实测在页面已经跑起来之后调 `wm dismiss-keyguard`，
    # 那一下会把 CDP 会话打断（转发还在、页面重载），判据就分不清是链路抖了还是产品红了。
    adb.shell("input keyevent KEYCODE_WAKEUP", check=False)
    adb.shell("wm dismiss-keyguard", check=False)
    time.sleep(0.6)
    report.setdefault("window", {})["device_prep"] = {
        "stay_on_was": prev.get("stay_on"), "screen_off_was": prev.get("screen_off"),
        "action": "dumpsys battery set ac 1 + svc power stayon true（收尾还原）"}
    return prev


def unpin_awake(adb: Adb, prev: dict[str, str]) -> None:
    adb.shell("svc power stayon false", check=False)
    adb.shell("dumpsys battery reset", check=False)
    for key, table in (("stay_on", "global"), ("screen_off", "system")):
        value = str(prev.get(key) or "")
        if value.isdigit():
            adb.shell("settings put %s %s %s" % (table, key, value), check=False)


class _PageApp:
    """把平板上的那一条 `cdp.CDP` 会话包成 `journey.run_step` 认的最小面。

    为什么要有它：容器复核的两条手势要**走 `journey.run_step`**（票 P3-02 的 Testing
    Decisions：「判据仍走 `journey.run_step`」），而那个入口本该接 `uiapp.App`。壳里没有
    `uiapp.App` —— 只有一条 CDP 会话。所以这里只包它真会用到的方法（`eval_js` /
    `touch_long_press` / `touch_drag`）：薄到一眼看得完，也不假装自己是内核宿主。
    """

    #: `journey.run_step` 用这一位决定「右键菜单」是右键还是长按 —— 壳里就是手指。
    touch_mode = True
    #: 壳里没有 `uiapp.App` 的点击重试计数，旅程只读它、不要求它存在。
    retries = 0

    def __init__(self, page: cdp_mod.CDP) -> None:
        self.page = page

    def eval_js(self, expression: str) -> Any:
        return self.page.eval_js(expression)

    def touch_long_press(self, x: float, y: float, *, ms: int = 700) -> None:
        self.page.touch_long_press(x, y, ms=ms)

    def touch_drag(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.page.touch_drag(x0, y0, x1, y1)


class _ShellRing:
    """两个壳环（窗口语义 / 容器复核）共用的一层：CDP 重接、等待、读数与步骤登记。

    为什么要有基类（评审第 7 条）：`WindowRing` 与 `ContainerRing` 各抄过一份
    `_call / _reattach / _wait_js / _step`，抄完就漂了 —— 壳版少了 `_wait_transport`、
    重接失败时不留现场、`cdp` 读数也不进报告。共用的那几样只留一份：**读数与重接的口径
    必须同一个**，否则「这条判据看到的是不是脏数据」会有两份答案。

    子类只做三件事：`TAG` / `STEP_PREFIX` 两个名字、自己的几步判据、以及 `_record`
    往哪本报告里写（窗口环只有一本，容器环两本：主报告 + 独立文件）。
    """

    #: 打印前缀（`[窗口]` / `[容器]`）：两条命令分开跑，人一眼认出是哪一环。
    TAG = "壳"
    #: 步骤名前缀（`window.*` / `container.*`）：报告里两环的 `at` 不撞名。
    STEP_PREFIX = "shell"

    def __init__(self, adb: Adb, page: cdp_mod.CDP, port: int, report: dict[str, Any], *,
                 kernel_url: str) -> None:
        self.adb = adb
        self.page = page
        self.port = port
        self.report = report
        self.kernel_url = kernel_url
        #: 本环自己加的 `adb reverse`（错误页那个没人监听的端口），收尾要撤掉。
        self.reverses: list[int] = []
        #: CDP 断线重接的次数（链路抖了要留读数，别让它静默）。
        self.reattaches = 0
        #: 最近一次重接的现场（pid / socket / 异常）：报告里要说得清是壳没了还是 devtools 不应答。
        self.reattach_note = ""
        #: 最近一次 `uiautomator dump` 的原始 XML（按包名数 systemui 节点用）。
        self.last_dump = ""
        #: adb 卡死/断开记在这里（环境不合格 → 退 2），与产品红分两栏。
        self.env_failures: list[str] = []

    # -- 跑 ---------------------------------------------------------
    def _run_steps(self, steps: Sequence[Any]) -> None:
        """一步一个方法跑：产品红只登记，adb 卡死/断开走环境不合格（退出 2）。

        两类异常必须分开（评审第 2 条）：`Adb.run` 已经把「超时 / 非零退出」抛成
        `EnvError`，那是**环境**不合格（T11：这台平板的 adbd 会整条卡住）。落进 `failures`
        就会被读成「产品红了」，退出码从 2 变成 1 —— 下一次真红就没人信了。
        """
        for step in steps:
            at = "%s.%s" % (self.STEP_PREFIX, step.__name__.replace("_", "-"))
            try:
                print("[%s] → %s" % (self.TAG, step.__name__), flush=True)
                step()
            except EnvError as exc:
                self._env_step(at, exc)
            except Exception as exc:              # noqa: BLE001 — 设备抖动要变成读数，不是 traceback
                self._step(at, failures=["这一步没跑完（%s: %s）" % (type(exc).__name__, exc)])

    def _env_step(self, at: str, exc: BaseException) -> None:
        """环境不合格的一步：留一行读数、把原因汇进主报告的 `env_failures`（→ 退出 2）。"""
        line = "%s：%s" % (at, exc)
        self.env_failures.append(line)
        self.report.setdefault("env_failures", []).append(line)
        self._record(at, {"at": at, "env": str(exc), "failures": [], "ok": None})
        print("[%s] %-28s 环境不合格，不算产品红（%s）" % (self.TAG, at, exc), flush=True)

    def _close_reverses(self) -> None:
        """撤本环自己加的 reverse。收拾得慢不是判据：超时只打印，不改判决。"""
        for port in self.reverses:
            try:
                self.adb.run("reverse", "--remove", "tcp:%d" % port, check=False)
            except EnvError as exc:
                print("[%s] 撤 reverse tcp:%d 没做完（%s）" % (self.TAG, port, exc), flush=True)

    # -- 读数与动作 -------------------------------------------------
    def _call(self, work: Any, *args: Any) -> Any:
        """跑一次 CDP 调用；连接断了就先重接再跑（见 `_reattach`）。

        为什么允许重接：这台平板上 adb 的转发会掉（transport 一抖 `forward` 全没了；
        2026-11-29 实测每次都在开跑约 40 s 处掉一次），表现是 CDP 抛「连接断了」。
        **页面本身没动**，重接之后 `session.index` / `phase` 还在 —— 所以重接不降低判据：
        它只把「链路抖了」和「产品红了」分开。重接不上就把原来的错抛出去，那才是红。
        """
        last: Exception | None = None
        for _attempt in range(3):
            try:
                return work(*args)
            except cdp_mod.CDPError as exc:
                last = exc
                if not self._reattach():
                    time.sleep(2.0)
        raise last if last is not None else cdp_mod.CDPError("CDP 调用没跑成")

    def _wait_transport(self, timeout: float = 20.0) -> bool:
        """等这台设备重新出现在 `adb devices` 里（WiFi 抖一下 adb 会整条断掉）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                out = self.adb.run("devices", check=False, timeout=8.0)
                if self.adb.serial and self.adb.serial in out and "device" in out:
                    return True
                if self.adb.serial and ":" in self.adb.serial:
                    # WiFi 的 adb 断线不会自己回来：`adb connect` 是唯一的重连动作
                    self.adb.run("connect", self.adb.serial, check=False, timeout=10.0)
            except EnvError:
                pass
            time.sleep(1.0)
        return False

    def _reattach(self) -> bool:
        """重开 `adb forward` 并接到同一条页面上（不重启壳、不重载页面）。

        先等设备回到 `adb devices`（transport 掉了要先回来），再撤旧规则、建新规则：
        旧规则常在，`adb forward` 会报 `already in use`，重接就成了「永远接不上」。
        接不上时把现场（pid / socket / 异常）记进 `self.reattach_note`，报告里才说得清
        是「壳没了」还是「链路断了」。
        """
        try:
            if not self._wait_transport():
                raise EnvError("设备没回到 adb devices（transport 断了）")
            pid = (self.adb.shell("pidof %s" % APK_PKG, check=False, timeout=10.0) or "").strip()
            if not pid:
                raise EnvError("壳的进程不在了（pidof 空）")
            sock = wait_webview_socket(self.adb, timeout=6.0, pid=pid)
            self.adb.run("forward", "--remove", "tcp:%d" % self.port, check=False)
            self.adb.run("forward", "tcp:%d" % self.port, "localabstract:%s" % sock)
            target = wait_target(self.port, "", timeout=6.0, any_page=True)
            fresh = cdp_mod.CDP.attach(str(target["webSocketDebuggerUrl"]), timeout=30)
            fresh.touch_mode = True
            old, self.page = self.page, fresh
            try:
                old.close()
            except Exception:                     # noqa: BLE001
                pass
            self.reattaches += 1
            self.reattach_note = "pid=%s sock=%s target=%s" % (pid, sock, target.get("url"))
            print("[%s] ↻ 连接断了，重接第 %d 次（%s）" % (self.TAG, self.reattaches, sock),
                  flush=True)
            return True
        except Exception as exc:                  # noqa: BLE001 — 重接不上就是真红
            self.reattach_note = "重接失败（%s: %s）" % (type(exc).__name__, exc)
            return False

    def _state(self) -> dict[str, Any]:
        return dict(self._call(self.page.eval_js, STATE_JS) or {})

    def _probe(self) -> dict[str, Any]:
        return (self._call(probe, self.page, contract.HIT_MIN) or {})

    def _vp(self) -> dict[str, Any]:
        got = (self._probe().get("vp") or {})
        return {"w": got.get("w"), "h": got.get("h"), "dpr": got.get("dpr")}

    def _wait_screen(self, name: str, timeout: float = 25.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if self._state().get("screen") == name:
                    return True
            except Exception:                     # noqa: BLE001 — 页面正在导航，等下一拍
                pass
            time.sleep(0.25)
        return False

    def _wait_js(self, expression: str, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if self._call(self.page.eval_js, expression):
                    return True
            except Exception:                     # noqa: BLE001 — 页面正在导航，等下一拍
                pass
            time.sleep(0.2)
        return False

    def _open(self, url: str, *, any_page: bool = False) -> None:
        """换一扇壳窗口。`open_window` 仍是设备环的**唯一**入口 —— 这里只负责收掉上一扇。"""
        old_page, old_port = self.page, self.port
        port, _target, page = open_window(self.adb, url, apk=True, any_page=any_page)
        if old_port and old_port != port:
            self.adb.run("forward", "--remove", "tcp:%d" % old_port, check=False)
        try:
            old_page.close()
        except Exception:                         # noqa: BLE001 — 关旧会话失败不该把判据带红
            pass
        self.page, self.port = page, port

    def _step(self, at: str, **fields: Any) -> dict[str, Any]:
        """写一行读数：`failures` 空就是绿；红的那几条自己说人话。"""
        failures = [line for line in (fields.pop("failures", None) or []) if line]
        entry: dict[str, Any] = {"at": at}
        entry.update(fields)
        entry["failures"] = failures
        entry["ok"] = not failures
        if self.reattach_note:
            entry["cdp"] = self.reattach_note
        self._record(at, entry)
        print("[%s] %-28s %s" % (self.TAG, at, "绿" if not failures else "红 %d 条" % len(failures)),
              flush=True)
        return entry

    def _record(self, at: str, entry: dict[str, Any]) -> None:
        """这一行写到哪本报告：窗口环只有主报告，容器环另有一本独立文件（覆盖这个方法）。"""
        self.report["steps"].append(entry)


class WindowRing(_ShellRing):
    """壳的六条窗口语义判据：旋转 / 返回键两分支 / 别处退出 / 系统栏 / 错误页。

    跑在几何环**之后**：那时界面停在训练屏、`session.index` 已经推过三根，正好当
    「页面没重载」的标尺。判据只读外部可观察量 —— 探针视口、`data-screen`、`session.index`、
    `uiautomator dump` 的文本与 bounds、`dumpsys window` 的 `visible=`、`pidof`。
    不比像素（DPR 2.5 下字体回退必漂），不读 class 名（那是实现），不查函数有没有被调用。

    每一步都往 `report["steps"]` 写一行（带读数），失败进那一行的 `failures`——主流程的
    `finally` 会把它们汇进 `report["failures"]`（与几何环同一套口径，别另开一口）。
    adb 卡死/断开不在这里：它走 `_ShellRing._run_steps` 的环境不合格那一档（退 2）。
    """

    TAG = "窗口"
    STEP_PREFIX = "window"

    def __init__(self, adb: Adb, page: cdp_mod.CDP, port: int, report: dict[str, Any], *,
                 kernel_url: str, resource_lib: Path) -> None:
        super().__init__(adb, page, port, report, kernel_url=kernel_url)
        self.resource_lib = resource_lib
        #: 结算屏那一刻的首页局数：第四步「重开壳回首页」拿它当对账线。
        self.settled_sessions: int | None = None

    # -- 跑 ---------------------------------------------------------
    def run(self) -> None:
        """六步按票的顺序跑。一步炸了只登记，不拖累后面的 —— 红要成串才好定位。"""
        self._run_steps((self.rotate, self.back_keep, self.back_settle,
                         self.exit_elsewhere, self.system_bars, self.error_page))
        # 撤 reverse 也是「收拾」，不是判据：adb 卡住时它超时，判决不许跟着变。
        self._close_reverses()
        self.report.setdefault("window", {})["reattaches"] = self.reattaches

    def _wake(self) -> None:
        """先唤醒、抹掉非安全锁屏（只在开窗**之前**调：见 `pin_awake` 的注释）。"""
        self.adb.shell("input keyevent KEYCODE_WAKEUP", check=False)
        self.adb.shell("wm dismiss-keyguard", check=False)
        time.sleep(0.4)

    # -- 1 旋转 -----------------------------------------------------
    def rotate(self) -> None:
        before = self._state()
        before_vp = self._vp()
        self.adb.shell("settings put system user_rotation 0")
        time.sleep(2.5)
        portrait_vp = self._vp()
        self.adb.shell("settings put system user_rotation 1")
        time.sleep(2.0)
        after_vp = self._vp()
        after = self._state()
        self._step("window.rotate",
                   viewport={"before": before_vp, "portrait": portrait_vp, "after": after_vp},
                   screen={"before": before.get("screen"), "after": after.get("screen")},
                   index={"before": before.get("index"), "after": after.get("index")},
                   failures=rotation_failures(portrait_vp, after_vp,
                                              before.get("screen"), after.get("screen"),
                                              before.get("index"), after.get("index")))

    # -- 2 返回 · 继续 ----------------------------------------------
    def back_keep(self) -> None:
        before = self._state()
        self.adb.shell("input keyevent KEYCODE_BACK")
        nodes = self._wait_text(BACK_BUSY, timeout=8.0)
        dialog = find_text(nodes, BACK_BUSY)
        keep = find_text(nodes, BACK_KEEP)
        failures: list[str] = []
        if dialog is None:
            failures.append("训练中按返回没出现「%s」对话框（dump 读到：%s）"
                            % (BACK_BUSY, "｜".join(texts_of(nodes)[:5]) or "空"))
        elif keep is None or not keep.get("center"):
            failures.append("对话框里读不到「%s」按钮的 bounds（dump：%s）"
                            % (BACK_KEEP, "｜".join(texts_of(nodes)[:5])))
        else:
            self._tap(keep["center"])
        time.sleep(1.5)
        after = self._state()
        still = find_text(self._dump(), BACK_BUSY)
        if still is not None:
            failures.append("点了「%s」对话框还挂着（%s）" % (BACK_KEEP, still.get("text")))
        if after.get("index") != before.get("index"):
            failures.append("「%s」之后交易游标动了 %r → %r"
                            % (BACK_KEEP, before.get("index"), after.get("index")))
        if after.get("phase") != "training":
            failures.append("「%s」之后相位是 %r，不是 training" % (BACK_KEEP, after.get("phase")))
        self._step("window.back-keep",
                   dialog=texts_of(nodes)[:6],
                   index={"before": before.get("index"), "after": after.get("index")},
                   phase_after=after.get("phase"), screen_after=after.get("screen"),
                   failures=failures)

    # -- 3 返回 · 结算 ----------------------------------------------
    def back_settle(self) -> None:
        before = self._state()
        self.adb.shell("input keyevent KEYCODE_BACK")
        nodes = self._wait_text(BACK_BUSY, timeout=8.0)
        finish = find_text(nodes, BACK_FINISH)
        failures: list[str] = []
        reached_settle = False
        if find_text(nodes, BACK_BUSY) is None:
            failures.append("结算前按返回没出现「%s」对话框（dump：%s）"
                            % (BACK_BUSY, "｜".join(texts_of(nodes)[:5]) or "空"))
        elif finish is None or not finish.get("center"):
            failures.append("对话框里读不到「%s」按钮的 bounds" % BACK_FINISH)
        else:
            # 壳的「结束并结算」点的是页面上的同一个按钮（`session.finish`）→ 内核回一组
            # 三选一 → 界面自己弹 `confirm.dialog`。所以第二步是点页面里的「结算」。
            self._tap(finish["center"])
            if not self._wait_js(visible_js('[data-id="confirm.dialog"]'), timeout=15.0):
                failures.append("点「结束并结算」之后页面没弹出确认框（confirm.dialog）")
            else:
                self._call(self.page.tap, '[data-id="confirm.settle"]')
                reached_settle = self._wait_screen("settle", timeout=30.0)
                if not reached_settle:
                    failures.append("点了「结算」之后 30 s 内没到结算屏（当前 %r）"
                                    % self._state().get("screen"))
        time.sleep(1.0)
        after = self._state()
        count_before = sessions_count(before.get("sessions"))
        count_after = sessions_count(after.get("sessions"))
        self.settled_sessions = count_after
        if after.get("screen") != "settle":
            failures.append("结算后当前屏是 %r，不是 settle" % after.get("screen"))
        if count_before is None or count_after is None:
            failures.append("读不到首页局数（%r → %r）"
                            % (before.get("sessions"), after.get("sessions")))
        elif count_after != count_before + 1:
            failures.append("这一局没进存档：首页局数 %d → %d（应 +1）"
                            % (count_before, count_after))
        self._step("window.back-settle",
                   dialog=texts_of(nodes)[:6],
                   screen_after=after.get("screen"), phase_after=after.get("phase"),
                   sessions={"before": before.get("sessions"), "after": after.get("sessions")},
                   reached_settle=reached_settle, failures=failures)

    # -- 4 别处退出 -------------------------------------------------
    def exit_elsewhere(self) -> None:
        """首页与结算屏按返回：壳不在前台了，且**不弹**任何对话框。

        「退出了」的硬判据是**焦点读到、且不在壳的 Activity 里**（评审第 3 条）：
        - 焦点读空（`dumpsys window` 那一拍没打出 `mCurrentFocus`）不算退出 —— 读空是
          「没读到」，不是「离开了壳」，判它退出等于把没验过判成验过；
        - `pid` / `cached_process` 只当读数：`finish()` 之后进程被系统留成缓存态是 Android
          13+ 的常态（这台 MIUI 也一样），**进程缓存不判红**。
        """
        out: dict[str, Any] = {}
        failures: list[str] = []
        # (a) 结算屏（第三步停在这里）按返回 → 直接退出
        before = self._state()
        if before.get("screen") != "settle":
            failures.append("退出判据的起点不是结算屏（当前 %r）" % before.get("screen"))
        self.adb.shell("input keyevent KEYCODE_BACK")
        settled = self._exited()
        asked = find_text(self._dump(), BACK_BUSY)
        settled["dialog"] = asked.get("text") if asked else None
        out["settle"] = settled
        if not settled["exited"]:
            failures.append("结算屏按返回没退出：%s" % _exit_note(settled))
        if asked is not None:
            failures.append("结算屏按返回弹了对话框：%s" % asked.get("text"))
        # (b) 首页：重开一扇窗（同一台内核）。内核这会儿是 reviewing，壳重新加载会**直接落在
        # 结算屏**（`screenForPhase`：reviewing → settle），所以先点「再来一局」回首页再试返回。
        self._open(self.kernel_url)
        if self._wait_screen("settle", timeout=25.0):
            self._call(self.page.tap, '[data-id="settle.again"]')
        if not self._wait_screen("home", timeout=25.0):
            failures.append("重开壳之后没回到首页（当前 %r）" % self._state().get("screen"))
        sessions_home = self._state().get("sessions")
        self.adb.shell("input keyevent KEYCODE_BACK")
        home = self._exited()
        asked_home = find_text(self._dump(), BACK_BUSY)
        home["dialog"] = asked_home.get("text") if asked_home else None
        home["sessions"] = sessions_home
        out["home"] = home
        if not home["exited"]:
            failures.append("首页按返回没退出：%s" % _exit_note(home))
        if asked_home is not None:
            failures.append("首页按返回弹了对话框：%s" % asked_home.get("text"))
        count = sessions_count(sessions_home)
        if self.settled_sessions is not None and count is not None \
                and count != self.settled_sessions:
            failures.append("重开壳回首页读到 %d 局，结算那一刻是 %d 局：存档没落盘？"
                            % (count, self.settled_sessions))
        self._step("window.exit-elsewhere", readouts=out, failures=failures)

    # -- 5 系统栏 ---------------------------------------------------
    def system_bars(self) -> None:
        """从顶边摸一下 → 系统栏临时出现 → 2.5 s 自己缩回、视口回基线。

        判据用**差分**（`dumpsys window` 里 statusBars 那几行的 `visible=true` 条数）：
        沉浸时量基线 → 摸一下再看 → 2.5 s 后再看必须回到基线。绝对值不可靠 —— 这台平板上
        壳不在前台时那些 source 也照样报 true（2026-11-29 lead 复核）。
        `uiautomator dump` 里 `com.android.systemui` 的节点数当第二个证人：它看得见时
        （任一次 > 0）就用同一条阶梯判；看不见就只当读数留在报告里。
        """
        self._open(self.kernel_url)
        self._wait_screen("home", timeout=45.0)
        self.adb.shell("cmd statusbar collapse", check=False)   # 先把可能开着的通知栏收掉
        time.sleep(1.2)
        size_raw = self.adb.shell("wm size")
        rotation = self.adb.shell("settings get system user_rotation").strip()
        logical = logical_size(size_raw, rotation) or (3408, 2272)
        self.last_dump = ""
        baseline = self._status_bars()
        base_dump = self._dump()
        base_sys = systemui_count(self.last_dump)
        # 「摸一下」而不是「拉下来」：5% 屏高的一次短划换来系统栏**临时**出现（~2 s 自己缩回）；
        # 划太长会直接拉开通知栏，那不是本判据要的形态，也不是用户要的。
        x = logical[0] // 2
        end_y = max(24, int(logical[1] * 0.05))
        swipe = "input swipe %d 1 %d %d 250" % (x, x, end_y)
        self.adb.shell(swipe)
        time.sleep(0.6)
        shown = self._status_bars()
        shown_dump = self._dump()
        shown_sys = systemui_count(self.last_dump)
        time.sleep(2.5)
        hidden = self._status_bars()
        hidden_dump = self._dump()
        hidden_sys = systemui_count(self.last_dump)
        vp = self._vp()
        failures: list[str] = []
        if not shown.get("found"):
            failures.append("下滑之后 `dumpsys window` 里读不到 statusBars（%s）"
                            % shown.get("cmd"))
        elif shown.get("count", 0) <= baseline.get("count", 0):
            failures.append("下滑之后系统栏没有比沉浸基线更「出现」：visible=true 行数 %d → %d"
                            "（读到：%s）" % (baseline.get("count", 0), shown.get("count", 0),
                                             "｜".join(shown.get("lines") or []) or "空"))
        if hidden.get("count", 0) != baseline.get("count", 0):
            failures.append("等 2.5 s 后没回到沉浸基线：visible=true 行数 %d，基线 %d"
                            % (hidden.get("count", 0), baseline.get("count", 0)))
        if max(base_sys, shown_sys, hidden_sys) > 0:
            if shown_sys <= base_sys:
                failures.append("dump 里 com.android.systemui 的节点数没变（%d → %d）："
                                "系统栏没被摸出来" % (base_sys, shown_sys))
            if hidden_sys != base_sys:
                failures.append("dump 里 systemui 节点 2.5 s 后还在（%d，基线 %d）"
                                % (hidden_sys, base_sys))
        if (vp.get("w"), vp.get("h")) != WINDOW_VIEWPORT:
            failures.append("系统栏缩回后视口是 %sx%s，不是 %dx%d"
                            % (vp.get("w"), vp.get("h"), WINDOW_VIEWPORT[0], WINDOW_VIEWPORT[1]))
        self._step("window.system-bars",
                   swipe=swipe, logical=list(logical), rotation=rotation,
                   bars={"baseline": baseline.get("count"), "after_swipe": shown.get("count"),
                         "after_wait": hidden.get("count")},
                   systemui={"baseline": base_sys, "after_swipe": shown_sys,
                             "after_wait": hidden_sys},
                   lines={"shown": shown.get("lines"), "hidden": hidden.get("lines")},
                   texts={"shown": texts_of(shown_dump)[:4], "wait": texts_of(hidden_dump)[:4],
                          "baseline": texts_of(base_dump)[:4]},
                   viewport=vp, failures=failures)

    # -- 6 错误页 ---------------------------------------------------
    def error_page(self) -> None:
        dead = cdp_mod.free_port()
        dead_url = "http://127.0.0.1:%d/" % dead
        self.adb.run("reverse", "tcp:%d" % dead, "tcp:%d" % dead)
        self.reverses.append(dead)
        self._open(dead_url, any_page=True)
        nodes = self._wait_text(ERROR_TITLE, timeout=25.0)
        dumped = "\n".join(texts_of(nodes))
        dom = str(self._call(self.page.eval_js,
                             "(document.body&&document.body.innerText)||''") or "")
        failures: list[str] = error_page_failures(dumped + "\n" + dom, dead)
        kernel: uiapp.App | None = None
        tapped = None
        mounted = False
        try:
            # 同一个端口起内核：`uiapp.App` 的 `JJS_PORT` 是「指定端口」那一档
            # （`_start_kernel` 先写 0、再用 `env` 覆盖），ready 文件里回的就是它。
            root = Path(os.environ.get("TEMP", ".")) / ("jjs-window-kernel-%d" % int(time.time()))
            kernel = uiapp.App(root=root, resource_lib=self.resource_lib, seed=20260101,
                               env={"JJS_PORT": str(dead), "JJS_CAPABILITIES": CAPS}, timeout=60)
            port = kernel.start_kernel_only()
            if port != dead:
                failures.append("内核没起在 %d 上（ready 文件里是 %d）" % (dead, port))
            retry = find_text(self._wait_text("重试", timeout=8.0), "重试")
            if retry and retry.get("center"):
                self._tap(retry["center"])
                tapped = "dump"
            else:
                # WebView 的文本不一定进 dump：退一步点页面里那条链接，并把这个退路记进读数。
                self._call(self.page.eval_js,
                           "(function(){var a=document.querySelector('a[href]');"
                           "if(!a) return 'missing';a.click();return 'ok';})()")
                tapped = "js"
            mounted = self._wait_js(
                "document.querySelector('[data-id=\"train.start\"]') !== null", timeout=60.0)
            if not mounted:
                failures.append("点了「重试」之后页面没挂上（DOM 里没有 train.start）")
        finally:
            if kernel is not None:
                kernel.close()
        self._step("window.error-page", url=dead_url, tapped=tapped, mounted=mounted,
                   texts={"dump": texts_of(nodes)[:6], "dom": dom[:400]},
                   failures=failures)

    # -- 读数与动作 -------------------------------------------------
    def _dump(self) -> list[dict[str, Any]]:
        """`uiautomator dump` → 有文本的节点。三次都空就给空表（判据自己会说读不到）。

        原始 XML 顺手留在 `self.last_dump`：`com.android.systemui` 的节点多半没有文本，
        要按包名数它（`systemui_count`）。
        """
        text = ""
        for _ in range(3):
            self.adb.shell("uiautomator dump %s" % UI_DUMP, check=False, timeout=60.0)
            text = self.adb.shell("cat %s" % UI_DUMP, check=False, timeout=60.0) or ""
            self.last_dump = text
            nodes = parse_ui_nodes(text)
            if nodes:
                return nodes
            time.sleep(0.4)
        return parse_ui_nodes(text)

    def _wait_text(self, needle: str, timeout: float = 8.0) -> list[dict[str, Any]]:
        deadline = time.monotonic() + timeout
        nodes: list[dict[str, Any]] = []
        while time.monotonic() < deadline:
            nodes = self._dump()
            if find_text(nodes, needle):
                return nodes
            time.sleep(0.3)
        return nodes

    def _status_bars(self) -> dict[str, Any]:
        """系统栏那几行。票里钉的是 `grep -i "type=statusBars"`；读不到就按 `statusbar`
        全捞一遍（同一份文本、同一个解析器，只是放宽了行筛选）。"""
        text = ""
        for command in ("dumpsys window | grep -i 'type=statusBars'",
                        "dumpsys window | grep -i statusbar"):
            text = self.adb.shell(command, check=False) or ""
            parsed = parse_status_bars(text)
            if parsed.get("found"):
                parsed["cmd"] = command
                return parsed
        parsed = parse_status_bars(text)
        parsed["cmd"] = "dumpsys window | grep -i statusbar"
        return parsed

    def _tap(self, point: Sequence[Any]) -> None:
        self.adb.shell("input tap %d %d" % (int(point[0]), int(point[1])))

    def _pid(self) -> str:
        return (self.adb.shell("pidof %s" % APK_PKG, check=False) or "").strip()

    def _focus(self) -> str:
        """当前焦点窗口（`mCurrentFocus=Window{…}`）。壳不在前台时这里换人。"""
        return (self.adb.shell("dumpsys window | grep -o 'mCurrentFocus=[^}]*}'",
                               check=False) or "").strip()

    def _exited(self, timeout: float = 8.0) -> dict[str, Any]:
        """按返回之后「退出了」的读数：**焦点读到且不在壳里**才算退（评审第 3 条）。

        改前两个坑：焦点**读空**也判过（`APK_PKG not in ""` 恒真），而 `pidof` 又只当加分项
        写在注释里、字段叫 `task_lines`，读报告的人看不出「进程缓存不判红」这个口径。
        改后：`focus` / `focus_read` / `pid` / `cached_process` 四个字段，判据只看前两个。
        """
        deadline = time.monotonic() + timeout
        focus = ""
        while time.monotonic() < deadline:
            focus = self._focus()
            if focus and APK_PKG not in focus:
                break
            time.sleep(0.3)
        read = bool(focus)
        return {"exited": read and APK_PKG not in focus, "focus": focus or None,
                "focus_read": read, "pid": self._pid(),
                "cached_process": self._cached_process()}

    def _cached_process(self) -> int:
        """`dumpsys activity activities` 里提到 `juejinshu` 的行数 —— **读数，不判红**。

        `finish()` 之后任务记录仍留几行（Android 13+ 的常态），所以它只进报告；
        判据只看焦点（见 `_exited`）。
        """
        out = self.adb.shell("dumpsys activity activities | grep -c juejinshu", check=False) or "0"
        try:
            return int(str(out).strip().splitlines()[0])
        except (ValueError, IndexError):
            return -1


class ContainerRing(_ShellRing):
    """壳里的四条触摸行为判据：长按菜单 / 双击不缩放 / 软键盘 / overscroll（P3 票 02）。

    P2 把这些行为只在 **Edge** 上量过；壳是另一个宿主，系统会抢在前面（长按弹「复制/搜索」、
    双击放大、软键盘顶走坐标、边缘下拉刷新）。这一组四条各一条判据，判据口径与 `--window`
    完全一致：只读外部可观察量 —— 探针（`tablet_probe.js`）的视口/缩放/文档尺寸、
    `getBoundingClientRect`、`dumpsys input_method` 的键盘状态、快照字段（`session.index`）、
    `JJS.draw.armedTool()`（界面自己报的「哪个工具装上了」，与门读的是同一个公开面）。
    不比像素、不读 class 名、不查函数有没有被调用。

    **不新写量尺**：菜单项的真值从 `index.html` 读（`parse_menu_ids`），其余读数全在既有探针里
    （这一票只给探针加了 `vp.scale` / `vp.offX/Y` / `doc.seTop/seSH` 四个「只增不改」的字段），
    人路径全部走既有旅程（`drawings` 的右键/长按菜单、`first_run` 的下单与键盘）。

    跑在几何环之后。四条的红照样汇进主报告的 `container` 块（与 `WindowRing` 的 `window`
    块同一个形状）与 `report["failures"]` → 退出码 —— 换个文件写不等于换个标准。

    **与 `--window` 互斥**（`main()` 拦成退出 2）：两环同跑会让 adb 卡死（`AGENTS.md` T11），
    所以「重开壳回训练屏」那条路径（`_ensure_live`）在正式命令里永远走不到 —— 报告里记
    `ensure_live_verified = False`，别把它读成验过。

    **术语**：这里的 container = **宿主容器（调试壳）**；交付形态的「容器」见 `GLOSSARY.md`。
    """

    TAG = "容器"
    STEP_PREFIX = "container"

    def __init__(self, adb: Adb, page: cdp_mod.CDP, port: int, report: dict[str, Any], *,
                 kernel_url: str, index_html: Path | None = None) -> None:
        super().__init__(adb, page, port, report, kernel_url=kernel_url)
        #: 本环自己的报告（独立文件）：四条 + 读数 + 判决。
        self.out: dict[str, Any] = {"kind": "tablet-device-container", "steps": [],
                                    "failures": [], "env": {}, "menu": {}}
        #: 菜单项真值（`index.html` 是定义处；读不到就是空表，判据会说「按票面的 19 判」）。
        source = Path(index_html) if index_html is not None else INDEX_HTML
        self.menu_error = ""
        try:
            self.menu_ids = parse_menu_ids(source.read_text(encoding="utf-8"))
        except OSError as exc:
            self.menu_ids = []
            self.menu_error = str(exc)

    # -- 跑 ---------------------------------------------------------
    def run(self) -> None:
        """四步按票的顺序跑。一步炸了只登记，不拖累后面的（adb 卡死走环境不合格，退 2）。"""
        self.out["menu"] = {"source": str(INDEX_HTML.relative_to(REPO)),
                            "items": self.menu_ids, "items_count": len(self.menu_ids),
                            "draw_count": sum(1 for i in self.menu_ids
                                              if i.startswith("menu.draw.")),
                            "selector": MENU_SELECTOR, "draw_selector": MENU_DRAW_SELECTOR}
        if self.menu_error:
            self.out["menu"]["read_error"] = self.menu_error
        # 这四样只是**读数**（证据里要能说清当时的 IME / 锁屏 / 钉屏状态），不是判据。
        # 它们读不到（这台 adb 会整条卡死：`dumpsys` 拿着锁时 30 s 不回）不许把四条判据一起
        # 拖成「一条都没跑」—— 记进 `env.read_error`，让每一步自己红在自己那条上。
        try:
            self.out["env"] = {
                "ime_cmd": IME_CMD,
                "keyguard_locked": keyguard_locked(
                    self.adb.shell("dumpsys window", check=False) or ""),
                "stay_on": (self.adb.shell("settings get global "
                                           "stay_on_while_plugged_in",
                                           check=False) or "").strip(),
                "default_ime": (self.adb.shell("settings get secure default_input_method",
                                               check=False) or "").strip()}
        except EnvError as exc:
            self.out["env"] = {"ime_cmd": IME_CMD, "read_error": str(exc)}
        # 重开壳那条路径只在两环同跑时才会走到，而那条组合已被拦（T11）：**没有真机读数**。
        # 报告里点名，别让后来的人把它当成「验过的分支」。
        self.report["ensure_live_verified"] = False
        self._run_steps((self.long_press_menu, self.double_tap, self.soft_keyboard,
                         self.overscroll))
        self.finalize()

    def finalize(self) -> dict[str, Any]:
        """把四条汇成主报告的 `container` 块（与 `WindowRing` 的 `window` 块同一个形状）。

        判决只算一遍：`out["failures"]` 来自四个 step 行，`report["container"]` 带上同一个
        `ok` —— 四条的红也会由主流程汇进 `report["failures"]` → 退出码，
        所以不存在「这个块绿了就算绿」。adb 卡死那类走 `out["env_failures"]`（退 2）。
        """
        env_failures = list(getattr(self, "env_failures", []) or [])
        self.out["reattaches"] = self.reattaches
        self.out["failures"] = [line for entry in self.out["steps"]
                                for line in entry.get("failures") or []]
        self.out["env_failures"] = env_failures
        self.out["verdict"] = ("env" if env_failures else
                               ("fail" if self.out["failures"] else "pass"))
        block = self.report.setdefault("container", {})
        block.update({"enabled": True, "shell": APK_PKG,
                      "expect_viewport": list(CONTAINER_VIEWPORT),
                      "menu": self.out.get("menu"), "env": self.out.get("env"),
                      "steps": [entry.get("at") for entry in self.out["steps"]],
                      "failures": list(self.out["failures"]),
                      "env_failures": env_failures,
                      "ensure_live_verified": False,
                      "ok": self.out["verdict"] == "pass",
                      "reattaches": self.reattaches})
        return block

    # -- 1 长按菜单 --------------------------------------------------
    def long_press_menu(self) -> None:
        """真触摸长按图表空白 600 ms → 我们那 19 项菜单 → 点「水平线」→ 菜单收起、工具装上。

        手势**走 `journey.run_step`**（票 P3-02 的 Testing Decisions：判据仍走同一条旅程
        入口）：`{"op": "long_press", ...}`，与 sim / 真机旅程是同一份派发逻辑，不是容器环
        另写一套触摸。落点仍由 `_blank_point()` 算（`chart.canvas` + `elementFromPoint`
        复核空白），再折算成 `svg.chart-svg` 的 `rx/ry` 交给旅程 —— 坐标一个像素都没挪。

        这一条同时证明**系统的长按（复制/搜索）没把我们的菜单顶掉**：系统菜单在的时候
        `chart.menu` 不会可见，那一项也点不中，`armedTool` 读不到 —— 判据自然红。
        """
        self._ensure_live()
        point = self._blank_point()
        ratio = self._chart_ratio(point)
        gesture = self._gesture("long_press", rx=ratio[0], ry=ratio[1], hold_ms=LONG_PRESS_MS)
        shown = self._wait_js(visible_js('[data-id="chart.menu"]'), timeout=10.0)
        got = self._menu_state()
        pressed = MENU_ITEM
        armed_tool = None
        menu_hidden = not shown
        if shown:
            self._call(self.page.tap, '[data-id="%s"]' % pressed)
            menu_hidden = self._wait_js("(function(){var el=document.querySelector"
                                       "('[data-id=\"chart.menu\"]');"
                                       "return !!el && !!el.hidden})()", timeout=8.0)
            armed_tool = self._armed_tool()
        failures = ["长按 %.0f ms 之后我们的菜单（chart.menu）没出来："
                    "系统长按（复制/搜索）把它顶掉了？" % LONG_PRESS_MS] if not shown else []
        # 真值来自 `index.html`：定义变了就以定义为准、同时把「票面钉的是 19」说出来，
        # 不悄悄跟着菜单走（那等于把「菜单少了 8 项」判成绿）。
        expected = len(self.menu_ids) or MENU_COUNT
        if self.menu_ids and expected != MENU_COUNT:
            failures.append("`index.html` 里的菜单项从 %d 变成 %d：票面与文档的「19 项」要跟着改"
                            % (MENU_COUNT, expected))
        failures += menu_failures(in_page=int(got.get("items") or 0),
                                  expected=expected,
                                  draw_items=int(got.get("draw_items") or 0),
                                  pressed=pressed, armed_tool=armed_tool,
                                  menu_hidden=menu_hidden)
        # 收装填：点我们自己那条提示条上的「取消」（用户手上也是这一下），不用 JS 调 disarm。
        if armed_tool:
            try:
                self._call(self.page.tap, '[data-id="mark.hint.cancel"]')
                self._wait_js("(function(){return !(window.JJS&&JJS.draw&&JJS.draw.isArmed&&"
                              "JJS.draw.isArmed())})()", timeout=5.0)
            except cdp_mod.CDPError:
                pass
        self._step("container.long-press-menu", point=[round(point[0], 1), round(point[1], 1)],
                   rxry=[ratio[0], ratio[1]], gesture=gesture,
                   hold_ms=LONG_PRESS_MS, menu_shown=shown, pressed=pressed,
                   items_in_page=got.get("items"), items_in_html=len(self.menu_ids),
                   draw_items_in_page=got.get("draw_items"), armed_tool=armed_tool,
                   menu_hidden_after=menu_hidden, failures=failures)

    # -- 2 双击不缩放 / 捏合 --------------------------------
    def double_tap(self) -> None:
        """双击图上空白（两次 <300 ms）→ `visualViewport.scale` 仍是 1、文档尺寸不变。
        再捏合一次（`cdp.touch_pinch`）证明缩放只走那条路，然后收回原状。

        **保留手写派发**：`journey.run_step` 里没有「90 ms 两连击」与「真 IME」对应的 op
        （`long_press` / `touch_drag` / `pinch` 有，两连击与 IME 没有），所以这两条留在本文件；
        判据仍是纯函数（`zoom_failures` / `pinch_failures` / `keyboard_failures`），
        与前面两条同一条口径 —— 手势派发走了旅程，判据从来没走两套。
        """
        self._ensure_live()
        before = self._probe()
        point = self._blank_point()
        x, y = point

        def two_taps() -> None:
            """两次触摸之间只隔 `gap` 毫秒：**中间不许夹别的 CDP 往返**（那会把间隔拖过 300 ms）。"""
            self.page.tap_at(x, y)
            time.sleep(DOUBLE_TAP_GAP_MS / 1000.0)
            self.page.tap_at(x, y)

        self._call(two_taps)
        time.sleep(1.2)
        after = self._probe()
        zfail = zoom_failures(scale_before=(before.get("vp") or {}).get("scale"),
                              scale_after=(after.get("vp") or {}).get("scale"),
                              doc_before=before.get("doc") or {},
                              doc_after=after.get("doc") or {})
        # ── 双指捏合 · 图表区：`touch-action:none` 把浏览器手势关在这里 —— 只记账，不断言
        #    （2026-11-29 实测：图表区捏合 scale 一直是 1；顶栏捏合能到 5.0）。
        self._call(lambda: self.page.touch_pinch(x, y, 120.0, 320.0))
        time.sleep(1.0)
        chart_pinch = self._probe()
        self._call(lambda: self.page.touch_pinch(x, y, 320.0, 120.0))
        time.sleep(1.0)
        # ── 双指捏合 · 图表区之外（顶栏）：证明「缩放这条路还在，而且只有它」。
        top = self._box('.topbar') or {"x": 0.0, "y": 0.0, "width": 1363.0, "height": 56.0}
        tx = float(top["x"]) + float(top["width"]) * 0.5
        ty = float(top["y"]) + float(top["height"]) * 0.5
        self._call(lambda: self.page.touch_pinch(tx, ty, 120.0, 320.0))
        time.sleep(1.2)
        zoomed = self._probe()
        self._call(lambda: self.page.touch_pinch(tx, ty, 320.0, 120.0))
        time.sleep(1.4)
        restored = self._probe()
        pinch_bad = pinch_failures(
            scale_after_pinch=(zoomed.get("vp") or {}).get("scale"),
            scale_restored=(restored.get("vp") or {}).get("scale"),
            where="顶栏")
        # 兜底：收不回来就把页面重载一遍 —— 判决已经红了，但不能让后面两步带着放大态跑。
        reloaded = False
        if pinch_bad and abs(float((restored.get("vp") or {}).get("scale") or 1.0) - 1.0) > 1e-3:
            try:
                self._call(lambda: self.page._send("Page.reload", {"ignoreCache": False}))
                time.sleep(3.0)
                reloaded = True
            except Exception:                     # noqa: BLE001 — 兜底失败不额外判红
                pass
        self._step("container.double-tap", gap_ms=DOUBLE_TAP_GAP_MS,
                   point=[round(x, 1), round(y, 1)],
                   scale={"before": (before.get("vp") or {}).get("scale"),
                          "after_double": (after.get("vp") or {}).get("scale"),
                          "chart_pinch": (chart_pinch.get("vp") or {}).get("scale"),
                          "topbar_pinch": (zoomed.get("vp") or {}).get("scale"),
                          "restored": (restored.get("vp") or {}).get("scale")},
                   visual_viewport={"offY_before": (before.get("vp") or {}).get("offY"),
                                    "offY_after": (after.get("vp") or {}).get("offY"),
                                    "vvh_before": (before.get("vp") or {}).get("vvh"),
                                    "vvh_after": (after.get("vp") or {}).get("vvh")},
                   doc={"before": before.get("doc"), "after": after.get("doc")},
                   pinch_at="顶栏（图表区 `touch-action:none`，那里捏不动是设计）",
                   reloaded_after_zoom=reloaded,
                   failures=zfail + pinch_bad)

    # -- 3 软键盘 ----------------------------------------------------
    def soft_keyboard(self) -> None:
        """开下单框 → 真触摸点数量/价格框 → 键盘真的弹出来 → 把键盘开着时的 `order.submit`
        盒子量下来并**直接触摸点它** → 持仓变了、成交了 → 收键盘 → 视口回 1363×909。

        「不用 JS `.click()`」是这一条的全部意义：JS 点击绕过了触摸坐标，
        而键盘把可视视口顶矮之后，按布局坐标算出来的触点会偏（`docs/05` §13.3 第 3 条）。
        `order.submit` 的盒子**只量一次**（键盘弹出那一刻，算触点用）—— 旧版在点之前又量了
        一次、拿两次的差当判据，可中间没有任何动作，那个差恒为 0（评审第 4 条）。

        **保留手写派发**：`journey.run_step` 里没有「90 ms 两连击」与「真 IME」对应的 op
        （手势 op 只有 `long_press` / `touch_drag` / `pinch`），所以本步自己派发；
        判据仍是纯函数 `keyboard_failures`。
        """
        self._ensure_live()
        vp_before = self._probe().get("vp") or {}
        state_before = self._state()
        self._call(self.page.tap, '[data-id="order.buy"]')
        opened = self._wait_js(visible_js('[data-id="order.dialog"]'), timeout=15.0)
        failures: list[str] = [] if opened else ["点了 order.buy 之后下单框没开（order.dialog 不显示）"]
        qty_before = state_before.get("qty")
        trades_before = state_before.get("trades")
        ime = None
        submit_box = None
        vp_ime: dict[str, Any] = {}
        dialog_open = False
        qty_after = None
        try:
            if opened:
                price = self._call(lambda: self.page.settle('[data-id="order.price"]', 8.0,
                                                            hit=True))
                px, py = dispatch_point(price, self._probe().get("vp") or {})
                self._call(self.page.tap_at, px, py)      # 真触摸：让 IME 真弹出来
                ime = self._wait_ime(True, timeout=IME_TIMEOUT)
                picked = self._probe()
                vp_ime = picked.get("vp") or {}
                submit_box = self._box('[data-id="order.submit"]')
                if submit_box is not None:
                    sx, sy = dispatch_point(submit_box, vp_ime)
                    self._call(self.page.tap_at, sx, sy)  # 真触摸，不是 JS click
                else:
                    failures.append("键盘弹出时读不到 order.submit 的盒子")
                filled = self._wait_js(
                    "(function(){var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
                    "var a=s.account||{};var lg=(a.long||{}).qty,sh=(a.short||{}).qty;"
                    "if(lg==null&&sh==null) return false;"
                    "return (Number(lg||0)+Number(sh||0))>%s;})()"
                    % int(qty_before or 0), timeout=20.0)
                time.sleep(1.2)
                state_after = self._state()
                qty_after = state_after.get("qty")
                dialog_open = bool(self._call(self.page.eval_js, visible_js(
                    '[data-id="order.dialog"]')))
                if not filled:
                    failures.append("键盘开着时点了 order.submit，20 s 内持仓没变（没成交）")
                failures += keyboard_failures(
                    ime_shown=ime, submit_before=submit_box,
                    qty_before=qty_before, qty_after=qty_after, dialog_open=dialog_open)
        finally:
            # 收键盘：键盘还开着就按一次返回（系统是「先收键盘」那一档）；再量视口。
            ime_now = parse_ime_shown(self.adb.shell(IME_CMD, check=False) or "")
            if ime_now:
                self.adb.shell("input keyevent KEYCODE_BACK", check=False)
                time.sleep(1.2)
        # `still_shown` = 按了一次返回、键盘**还开着**（旧名 `settled` 读起来像「收好了」，
        # 实际值是反的：评审第 5 条）。
        still_shown = self._wait_ime(False, timeout=8.0)
        vp_after = self._probe().get("vp") or {}
        if still_shown:
            failures.append("按了一次返回，软键盘还开着（%s 仍为 true）" % IME_CMD)
        want = tuple(CONTAINER_VIEWPORT)
        if (vp_after.get("w"), vp_after.get("h")) != want:
            failures.append("收键盘之后视口是 %sx%s，不是 %dx%d"
                            % (vp_after.get("w"), vp_after.get("h"), want[0], want[1]))
        state_final = self._state()
        self._step("container.soft-keyboard",
                   ime={"shown_after_tap": ime, "still_shown_after_back": still_shown,
                        "hidden_after_submit": still_shown is False},
                   viewport={"before": vp_before, "after": vp_after, "with_ime": vp_ime},
                   submit_box=submit_box,
                   qty={"before": qty_before, "after": qty_after,
                        "test_before": state_before.get("qty_test"),
                        "test_after": state_final.get("qty_test")},
                   trades={"before": trades_before, "after": state_final.get("trades")},
                   dialog_open_after_submit=dialog_open, failures=failures)

    # -- 4 overscroll ------------------------------------------------
    def overscroll(self) -> None:
        """在图表区用真手指上下拖 → 页面文档不滚、文档高度不长、没有下拉刷新。

        三下都走 `journey.run_step` 的 `{"op": "touch_drag", ...}`（与 sim / 真机旅程同一条
        入口）。起点是 `_blank_point()` 那个复核过的空白点，后两下接上一动的终点：
        `journey` 的 `dy` 是**相对 `rx/ry` 那个点**、`dy1` 是**相对起点**，所以这里把「绝对
        位移」折成相对量（起 +120 / −160 / +40，止 −160 / +260 / +420）—— 落点与手写版逐点相同。
        中间采样点数用旅程默认的 8（手写版是 10/12/12）：判据看的是文档有没有滚/重载，
        不是中间派发了几个采样点。

        「下拉刷新」在 WebView 里的表现是页面重载：`train.start` 会回来（训练屏消失）、
        `session.index` 归零。所以判据同时读这三样，不只读 `scrollTop`。
        """
        self._ensure_live()
        before = self._probe()
        state_before = self._state()
        url_before = str(self._call(self.page.eval_js, "location.href") or "")
        home_before = bool(self._call(self.page.eval_js,
                                      "!!document.querySelector('[data-id=\"train.start\"]')"))
        point = self._blank_point()
        ratio = self._chart_ratio(point)
        gestures: list[str] = []
        # 上划、下划、再狠狠往下拉一把（下拉刷新那一划），三下都用真手指
        for start_dy, end_dy, wait in ((120.0, -160.0, 0.6), (-160.0, 260.0, 0.6),
                                       (40.0, 420.0, 1.4)):
            gestures.append(self._gesture("touch_drag", rx=ratio[0], ry=ratio[1],
                                          dy=start_dy, dy1=end_dy - start_dy))
            time.sleep(wait)
        after = self._probe()
        state_after = self._state()
        url_after = str(self._call(self.page.eval_js, "location.href") or "")
        home_after = bool(self._call(self.page.eval_js,
                                     "!!document.querySelector('[data-id=\"train.start\"]')"))
        failures = overscroll_failures(
            doc=after.get("doc") or {}, vp=after.get("vp") or {},
            url_before=url_before, url_after=url_after,
            screen_before=state_before.get("screen"), screen_after=state_after.get("screen"),
            index_before=state_before.get("index"), index_after=state_after.get("index"),
            on_home={"before": home_before, "after": home_after})
        self._step("container.overscroll",
                   rxry=[ratio[0], ratio[1]], gestures=gestures,
                   scroll={"seTop_before": (before.get("doc") or {}).get("seTop"),
                           "seTop_after": (after.get("doc") or {}).get("seTop"),
                           "seSH_before": (before.get("doc") or {}).get("seSH"),
                           "seSH_after": (after.get("doc") or {}).get("seSH"),
                           "innerH": (after.get("vp") or {}).get("h")},
                   url={"before": url_before, "after": url_after},
                   screen={"before": state_before.get("screen"),
                           "after": state_after.get("screen")},
                   index={"before": state_before.get("index"),
                          "after": state_after.get("index")},
                   failures=failures)

    # -- 读数与动作 -------------------------------------------------
    def _gesture(self, op: str, **fields: Any) -> str:
        """把一次手势交给 `journey.run_step`（与 sim / 真机旅程同一个入口）。

        `probes` 每次新建：容器环不产体验探针（那是 `tablet_journey` 的事），
        但 `run_step` 的签名要它；`long_press` / `touch_drag` 两条 op 不读探针，
        探针装不装得上都不影响判据。
        """
        app = _PageApp(self.page)
        step = dict(fields)
        step["op"] = op
        return str(journey_mod.run_step(app, probe_mod.Probes(app), step, {"clicks": 0}))

    def _chart_ratio(self, point: Sequence[float]) -> tuple[float, float]:
        """视口坐标 → `svg.chart-svg` 里的比例（`journey` 的 `rx/ry` 口径）。

        `_blank_point` 用的是 `chart.canvas` + `elementFromPoint` 复核（空白点），
        这里只把它折算成旅程认得的那对比例；`run_step` 会按同一只盒子把点算回来，
        所以落点不变。读不到那只盒子时回落到整块视口 —— 那样 `run_step` 自己红在
        「找不到 svg.chart-svg」上，不用在两条路上各判一次。
        """
        box = self._call(self.page.eval_js,
                         "(() => {const svg = document.querySelector('svg.chart-svg');"
                         " if (!svg) return null; const r = svg.getBoundingClientRect();"
                         " return {x: r.left, y: r.top, w: r.width, h: r.height}; })()")
        if not box:
            vp = self._probe().get("vp") or {}
            box = {"x": 0.0, "y": 0.0, "w": vp.get("w") or 1363.0, "h": vp.get("h") or 909.0}
        width, height = float(box.get("w") or 0.0), float(box.get("h") or 0.0)
        if width <= 0 or height <= 0:
            return 0.5, 0.30
        return (round((float(point[0]) - float(box.get("x") or 0.0)) / width, 6),
                round((float(point[1]) - float(box.get("y") or 0.0)) / height, 6))

    def _record(self, at: str, entry: dict[str, Any]) -> None:
        """容器环写两本：主报告（→ 退出码）与本环的独立文件（→ `tablet-device-container.json`）。"""
        self.out["steps"].append(entry)
        self.report["steps"].append(dict(entry))

    def _menu_state(self) -> dict[str, Any]:
        """页面里此刻有几个菜单项（两个选择器各数一遍，报告里说得清是「窄了」还是「少了」）。"""
        script = ("(function(){var d=function(s){return document.querySelectorAll(s).length;};"
                  "return {items:d(%s),draw_items:d(%s)};})()"
                  % (json.dumps(MENU_SELECTOR), json.dumps(MENU_DRAW_SELECTOR)))
        return dict(self._call(self.page.eval_js, script) or {})

    def _armed_tool(self) -> str | None:
        """`JJS.draw.armedTool()` —— 界面自己报的「哪个画线工具装上了」。"""
        got = self._call(self.page.eval_js,
                         "(function(){return (window.JJS&&JJS.draw&&JJS.draw.armedTool)"
                         "?JJS.draw.armedTool():null;})()")
        return None if got is None else str(got)

    def _box(self, selector: str) -> dict[str, float] | None:
        got = self._call(self.page.eval_js,
                         "(function(){var el=document.querySelector(%s);"
                         "if(!el||el.hidden||!el.getClientRects().length) return null;"
                         "var r=el.getBoundingClientRect();"
                         "return {x:+r.left.toFixed(2),y:+r.top.toFixed(2),"
                         "width:+r.width.toFixed(2),height:+r.height.toFixed(2)};})()"
                         % json.dumps(selector))
        return dict(got) if got else None

    def _blank_point(self) -> tuple[float, float]:
        """图表区里一块**空白**的视口坐标（不落在任何控件上）。

        取 `chart.canvas` 的横向中点、纵向 30%：那里是主图，不压操作条、不压日期轴。
        再用 `elementFromPoint` 复核一次「落点归图表自己」——落到了菜单/浮层上就往上挪，
        挪三次还不行就用原始点（判据自己会说点不到）。
        """
        rect = self._call(self.page.settle, '[data-id="chart.canvas"]')
        x = float(rect["x"]) + float(rect["width"]) * 0.5
        y = float(rect["y"]) + float(rect["height"]) * 0.30
        for shift in (0.0, -0.10, -0.20, 0.10):
            probe_y = y + float(rect["height"]) * shift
            owner = self._call(self.page.eval_js,
                               "(function(){var el=document.elementFromPoint(%f,%f);"
                               "if(!el) return null;var own=el.closest&&el.closest('[data-id]');"
                               "return own?own.getAttribute('data-id'):el.tagName;})()"
                               % (x, probe_y))
            if str(owner) in ("chart.canvas", "chart-svg", "svg"):
                return (x, probe_y)
        return (x, y)

    def _wait_ime(self, want: bool, timeout: float = 10.0) -> bool | None:
        """等软键盘到 `want`。返回最后读到的状态（读不到就是 `None`）。

        `dumpsys` 一次要 1~2 s，所以轮询间隔给 0.5 s —— 别把它当成高频读数。
        """
        deadline = time.monotonic() + timeout
        last: bool | None = None
        while time.monotonic() < deadline:
            last = parse_ime_shown(self.adb.shell(IME_CMD, check=False) or "")
            if last is want:
                return last
            time.sleep(0.5)
        return last

    def _ensure_live(self) -> None:
        """把界面弄到**训练屏、当前这局**上（上一条命令可能停在别的内核上）。

        先看现在是不是 `data-screen=live`；不是就 `_open` 重开一扇壳窗口（设备环的唯一入口），
        点「开始训练」，等训练屏。已经在训练屏就一个字节都不动。

        **这条重开路径未验证（无真机读数）**：它只在 `--window` 与 `--container` 同跑时才会
        真的动手，而那条组合已被 `main()` 拦成退出 2（T11：窗口环密集 `uiautomator dump` 会让
        adb 卡死）—— 本文件没有任何一次真机跑走到过这里。报告里记
        `ensure_live_verified = False`，别把它读成「验过」。
        """
        if self._state().get("screen") == "live":
            return
        self._open(self.kernel_url)
        self._wait_js("(function(){return !!document.querySelector('[data-id=\"train.start\"]')})()",
                      timeout=45.0)
        self._call(self.page.tap, '[data-id="train.start"]')
        if not wait_live(self.page, timeout=40.0):
            raise EnvError("容器复核进不了训练屏（train.start 点了没反应）")
        time.sleep(1.5)


# --------------------------------------------------------------------------- 主流程

def _allow() -> set[str]:
    return set(json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))["entries"])


def _deferred() -> set[str]:
    """登记过的「够不着」欠账（`analysis/tablet_allowlist.json` 的 `deferred` 段）。"""
    data = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))
    return set(data.get("deferred") or {})


def _compare_with_sim(probe_now: dict[str, Any]) -> dict[str, Any]:
    """sim 报告里同一视口那一行的面板高度 vs 真机 —— 「PC 上模拟得像不像」的证据。"""
    if not SIM_REPORT.is_file():
        return {"status": "no-sim-report", "hint": "先跑 --lane ui 生成 analysis/reports/tablet-sim.json"}
    data = json.loads(SIM_REPORT.read_text(encoding="utf-8"))
    vp = probe_now.get("vp") or {}
    for row in data.get("rows", []):
        if row.get("screen") != "live":
            continue
        got = row.get("summary", {}).get("viewport", {})
        if got.get("w") == vp.get("w") and got.get("h") == vp.get("h"):
            sim_panes = row["summary"].get("panes") or {}
            dev_panes = probe_now.get("panes") or {}
            deltas = {k: round(float(dev_panes.get(k) or 0) - float(sim_panes.get(k) or 0), 2)
                      for k in ("main", "vol", "sub")}
            worst = max(abs(v) for v in deltas.values()) if deltas else 0.0
            return {"status": "compared", "viewport": got, "sim": sim_panes,
                    "device": dev_panes, "delta": deltas, "worst_px": worst,
                    "agree": worst <= 12.0}
    return {"status": "no-row", "viewport": vp}


def doctor(args: argparse.Namespace) -> int:
    """只读自检：这台机器现在值不值得驱动真机环。退出 0 = 值得，2 = 不值得（附原因）。

    判的是「能不能开跑」，不是「跑得绿」：解释器、资源库、Edge、websockets、adb、设备、
    平板的尺寸与窗口模式。跑绿与否是 `--ring` 的事，别混。
    """
    checks: list[tuple[str, bool, str]] = []
    py = "%d.%d.%d" % sys.version_info[:3]
    want = (REPO / ".python-version").read_text(encoding="utf-8").strip() \
        if (REPO / ".python-version").is_file() else "?"
    checks.append(("python", py.split(".")[:2] == want.split(".")[:2], "%s（.python-version %s）" % (py, want)))
    lib = resolve_lib()
    checks.append(("行情资源库", lib is not None, str(lib) if lib else "没找到（设 YF_RESOURCE_LIB）"))
    try:
        edge = cdp_mod.find_edge()
        checks.append(("Edge", True, edge))
    except Exception as exc:                       # noqa: BLE001
        checks.append(("Edge", False, str(exc)))
    checks.append(("websockets", cdp_mod._ws_connect is not None, "已装" if cdp_mod._ws_connect else "缺"))
    adb = None
    try:
        adb = Adb(find_adb(args.adb))
        adb.serial = pick_device(adb, args.serial)
        checks.append(("adb", True, "%s → %s" % (adb.path, adb.serial)))
    except EnvError as exc:
        checks.append(("adb", False, str(exc)))
    if adb is not None:
        try:
            facts = device_facts(adb)
            ok = not facts.get("split")
            checks.append(("平板窗口", ok,
                           "%s / Android %s / %s / %sdpi / %s"
                           % (facts.get("model"), facts.get("android"), facts.get("size"),
                              facts.get("density"),
                              "分屏（量到的不是基线）" if facts.get("split") else "全屏")))
        except Exception as exc:                   # noqa: BLE001
            checks.append(("平板窗口", False, str(exc)))
    bad = [name for name, ok, _ in checks if not ok]
    for name, ok, detail in checks:
        print("[doctor] %s %-8s %s" % ("✓" if ok else "✗", name, detail))
    print("[doctor] 结论：%s" % ("可以驱动真机环" if not bad else "先修 %s" % "、".join(bad)))
    return 0 if not bad else 2


# --------------------------------------------------------------------------- 两条计时（P3b 票 07）

#: 产品口径（`docs/02` §12「手感」）：冷启动到首页可点 ≤5 s，开局到第一根 K 线 ≤3 s。
COLD_BUDGET_MS = 5000
FIRST_BAR_BUDGET_MS = 3000
#: 「首页可点」的判据：三个条件同时成立才算 —— 入口在、内核说 `data.ready === true`、屏是首页。
#: 只判 `!disabled` 不够：空态下按钮也是 `disabled`，但数据没就绪时按钮可能先被画出来。
HOME_READY_JS = (
    "(function(){var b=document.querySelector('[data-id=\"train.start\"]');"
    "var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
    "return !!(b && b.disabled===false && s.data && s.data.ready===true"
    " && document.body.dataset.screen==='home');})()")
#: 「第一根 K 线」的判据：快照里有 bar **且** SVG 里真的画出了蜡烛（`rect`）。
#: 两个都记：`chart.bars` 是内核说的，`rect` 是用户眼睛看到的；差一个都说明这一拍还没画完。
FIRST_BAR_JS = (
    "(function(){var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
    "var b=(s.chart&&s.chart.bars)||[];"
    "return {bars:b.length, rects:document.querySelectorAll('svg.chart-svg rect').length,"
    " phase:s.phase||null, index:(s.session&&s.session.index!=null)?s.session.index:null};})()")


def _parse_total_time(raw: str) -> int | None:
    hit = re.search(r"TotalTime:\s*(\d+)", raw or "")
    return int(hit.group(1)) if hit else None


def _start_w(adb: Adb) -> tuple[float, str]:
    """`am start -W`：返回 (墙钟 ms, 原始输出)。`-W` 会等 Activity 画出第一帧。"""
    started = time.monotonic()
    raw = adb.shell("am start -W -n %s" % APK_ACT, check=False, timeout=90)
    return (time.monotonic() - started) * 1000.0, raw


def _attach_embedded(adb: Adb, timeout: float = 60.0) -> tuple[cdp_mod.CDP, int, dict[str, Any]]:
    """等壳把页面挂上并接管 CDP：socket → forward → 等本机地址 → attach。返回 (page, fwd, target)。"""
    pid = app_pid(adb, timeout=timeout)
    sock = wait_webview_socket(adb, timeout=timeout, pid=pid)
    fwd = cdp_mod.free_port()
    adb.run("forward", "tcp:%d" % fwd, "localabstract:%s" % sock)
    target = wait_target(fwd, EMBEDDED_PAGE_PREFIX, timeout=timeout)
    page = cdp_mod.CDP.attach(str(target["webSocketDebuggerUrl"]), timeout=30)
    page.touch_mode = True
    return page, fwd, target


def _wait_home_ready(page: cdp_mod.CDP, timeout: float = 40.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if page.eval_js(HOME_READY_JS):
                return True
        except cdp_mod.CDPError:
            pass
        time.sleep(0.05)
    return False


def _cold_run(adb: Adb) -> dict[str, Any]:
    """一次冷启动：force-stop → `am start -W` → 接管 → 等首页可点。

    计时口径（别把两件事混成一个数）：
    - `am_total_ms`：`am start -W` 自己报的 `TotalTime`（Activity 首帧，壳那一页是「正在启动内核…」）；
    - `attach_ms`：从按下启动到 CDP 接管完成的墙钟（含 WebView devtools socket 出现）；
    - `tail_ms`：接管之后到 `train.start` 可点的墙钟（内核起完 + 界面轮询到快照）；
    - **`ready_ms` = 冷启动**：从按下启动到首页可点，等于 `attach_ms + tail_ms`，也等于
      `am_total_ms + （am start 返回后的接管与等待）`。两个口径都留在报告里。
    """
    adb.shell("am force-stop " + APK_PKG, check=False)
    time.sleep(1.0)
    t0 = time.monotonic()
    wall_ms, raw = _start_w(adb)
    t_start = time.monotonic()
    page, fwd, target = _attach_embedded(adb)
    t_attach = time.monotonic()
    ready = _wait_home_ready(page)
    t_ready = time.monotonic()
    row = {"am_total_ms": _parse_total_time(raw), "am_wall_ms": round(wall_ms, 1),
           "start_ms": round((t_start - t0) * 1000.0, 1),
           "attach_ms": round((t_attach - t0) * 1000.0, 1),
           "tail_ms": round((t_ready - t_attach) * 1000.0, 1),
           "ready_ms": round((t_ready - t0) * 1000.0, 1),
           "ready": ready, "url": target.get("url")}
    page.close()
    adb.run("forward", "--remove", "tcp:%d" % fwd, check=False)
    if not ready:
        raise EnvError("冷启动没等到首页可点（`train.start` 三条件未同时成立）：%r" % row)
    return row


def _first_bar_run(adb: Adb) -> dict[str, Any]:
    """一次开局：重起壳 → 等首页可点（**不计时**）→ 点「开始训练」→ 第一根 K 线（计时）。"""
    row = _cold_run(adb)
    page, fwd, _target = _attach_embedded(adb)
    try:
        if not _wait_home_ready(page):
            raise EnvError("开局前首页没就绪：%r" % row)
        t0 = time.monotonic()
        page.tap('[data-id="train.start"]')
        got: dict[str, Any] = {}
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            got = dict(page.eval_js(FIRST_BAR_JS) or {})
            if int(got.get("bars") or 0) >= 1 and int(got.get("rects") or 0) >= 1:
                break
            time.sleep(0.025)
        spent = (time.monotonic() - t0) * 1000.0
        if int(got.get("bars") or 0) < 1 or int(got.get("rects") or 0) < 1:
            raise EnvError("30 s 内没画出第一根 K 线：%r" % got)
        return {"ms": round(spent, 1), "bars": got.get("bars"), "rects": got.get("rects"),
                "phase": got.get("phase"), "index": got.get("index")}
    finally:
        page.close()
        adb.run("forward", "--remove", "tcp:%d" % fwd, check=False)


def _median(values: Sequence[float]) -> float:
    ordered = sorted(float(value) for value in values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return round(ordered[middle], 1)
    return round((ordered[middle - 1] + ordered[middle]) / 2.0, 1)


def run_timing(args: argparse.Namespace) -> int:
    """`--apk --embedded --timing`：两条各三遍取中位，报告落 `embedded-timing.json`。"""
    started = time.time()
    report: dict[str, Any] = {
        "kind": "embedded-timing", "device": None, "adb": None,
        "definition": {
            "cold_start": "按下图标（`am start -W`）→ 首页 `train.start` 可点"
                          "（`disabled === false` 且 `data.ready === true` 且 `screen === home`）。"
                          "报告同时给 `am_total_ms`（Activity 首帧）、`attach_ms`（接管 CDP）、"
                          "`tail_ms`（接管后到可点）；**结论用 `ready_ms`**，不把两件事混成一个数。",
            "first_bar": "点「开始训练」→ 快照 `chart.bars ≥ 1` 且 SVG 里画出蜡烛（`rect ≥ 1`）",
            "repeat": "各三遍取中位（`median`）；每遍都先 `force-stop`，都是冷进程",
        },
        "budgets_ms": {"cold_start": COLD_BUDGET_MS, "first_bar": FIRST_BAR_BUDGET_MS},
        "cold_start": {"runs": [], "median_ms": None},
        "first_bar": {"runs": [], "median_ms": None},
        "env_failures": [], "notes": [],
    }
    adb: Adb | None = None
    rotation_before: tuple[str, str] | None = None
    awake_before: dict[str, str] | None = None
    code = 0
    try:
        adb = Adb(find_adb(args.adb))
        adb.serial = pick_device(adb, args.serial)
        report["adb"] = adb.path
        report["device"] = device_facts(adb)
        adb.shell("input keyevent KEYCODE_WAKEUP")
        rotation_before = (adb.shell("settings get system accelerometer_rotation").strip(),
                           adb.shell("settings get system user_rotation").strip())
        adb.shell("settings put system accelerometer_rotation 0")
        adb.shell("settings put system user_rotation 1")
        awake_before = pin_awake(adb, report)   # 6 次起停约 1 分钟：屏幕一灭 WebView 就不 ack
        for index in range(3):
            row = _cold_run(adb)
            row["run"] = index + 1
            report["cold_start"]["runs"].append(row)
            print("[timing] 冷启动 %d/3：ready %s ms（am TotalTime %s / 接管 %s / 尾部 %s）"
                  % (index + 1, row["ready_ms"], row["am_total_ms"],
                     row["attach_ms"], row["tail_ms"]), flush=True)
        for index in range(3):
            row = _first_bar_run(adb)
            row["run"] = index + 1
            report["first_bar"]["runs"].append(row)
            print("[timing] 开局 %d/3：%s ms（bars %s / rects %s）"
                  % (index + 1, row["ms"], row["bars"], row["rects"]), flush=True)
        cold_values = [row["ready_ms"] for row in report["cold_start"]["runs"]]
        bar_values = [row["ms"] for row in report["first_bar"]["runs"]]
        report["cold_start"]["median_ms"] = _median(cold_values)
        report["first_bar"]["median_ms"] = _median(bar_values)
        over = []
        if report["cold_start"]["median_ms"] > COLD_BUDGET_MS:
            over.append("冷启动中位 %s ms > %d ms" % (report["cold_start"]["median_ms"],
                                                      COLD_BUDGET_MS))
        if report["first_bar"]["median_ms"] > FIRST_BAR_BUDGET_MS:
            over.append("开局中位 %s ms > %d ms" % (report["first_bar"]["median_ms"],
                                                     FIRST_BAR_BUDGET_MS))
        report["verdict"] = "over-budget" if over else "pass"
        report["over_budget"] = over
        code = 1 if over else 0
    except (EnvError, cdp_mod.CDPError) as exc:
        report["env_failures"].append(str(exc))
        report["verdict"] = "env"
        code = 2
    finally:
        report["elapsed_s"] = round(time.time() - started, 1)
        target = Path(args.json)
        if target.resolve() == Path(DEVICE_REPORT).resolve():
            target = TIMING_REPORT
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        if adb is not None:
            try:
                adb.shell("am force-stop " + APK_PKG, check=False)
                if rotation_before:
                    adb.shell("settings put system accelerometer_rotation %s" % rotation_before[0],
                              check=False)
                    adb.shell("settings put system user_rotation %s" % rotation_before[1],
                              check=False)
                if awake_before:
                    unpin_awake(adb, awake_before)
            except EnvError as exc:
                print("[timing] 收尾没做完（%s）：读数不受影响" % exc)
        icon = {"pass": "绿", "over-budget": "超预算", "env": "环境不合格"}.get(
            report.get("verdict"), "?")
        print("[timing] %s（%.1f s）→ %s" % (icon, report["elapsed_s"], target))
        for line in report["env_failures"]:
            print("  [环境] " + line)
        for line in report.get("over_budget") or []:
            print("  [超预算] " + line)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="平板契约 · device 环（真平板 ADB + CDP）")
    parser.add_argument("--doctor", action="store_true",
                        help="只读自检：本机现在值不值得驱动真机环（退出 0/2）")
    parser.add_argument("--adb", default=None, help="adb 可执行文件（缺省 $ADB 或 PATH）")
    parser.add_argument("--serial", default=None, help="设备序列号（缺省 $ADB_SERIAL 或唯一一台）")
    parser.add_argument("--no-rotate", action="store_true", help="不旋转（平板正被占用时）")
    parser.add_argument("--shots", default=None, help="截图目录（缺省不留图）")
    parser.add_argument("--json", default=str(DEVICE_REPORT), help="报告路径")
    parser.add_argument("--keep", action="store_true", help="收尾不关平板上那个标签")
    parser.add_argument("--apk", action="store_true",
                        help="走调试壳（P3a）：`am start -n %s -e url …`，CDP 接 "
                             "`webview_devtools_remote_<pid>`；量到的视口应当是 1363×909（无地址栏）"
                             % APK_ACT)
    parser.add_argument("--embedded", action="store_true",
                        help="（P3b 票 07）嵌入形态：**必须配 --apk**。壳自己起内核，"
                             "启动命令**不带 `-e url`**，也不需要 `adb reverse` / 资源库 / PC 内核；"
                             "CDP 仍从 `webview_devtools_remote_<pid>` 接管，其余判据一条不改。"
                             "报告落 %s" % EMBEDDED_REPORT.name)
    parser.add_argument("--timing", action="store_true",
                        help="（P3b 票 07）嵌入形态的两条计时：冷启动（点图标 → 首页可点）与"
                             "开局（点开始训练 → 第一根 K 线）各跑三遍取中位，报告落 %s；"
                             "**必须配 --apk --embedded**，不跑几何环" % TIMING_REPORT.name)
    parser.add_argument("--window", action="store_true",
                        help="窗口语义（P3 票 01）：几何环跑完再量六步 —— 旋转回位 / 返回键两分支 / "
                             "别处退出 / 系统栏临时唤出 / 错误页。**必须配 --apk**（这些语义属于调试壳）；"
                             "与 --container 互斥（同给退出 2，T11）")
    parser.add_argument("--container", action="store_true",
                        help="容器复核（P3 票 02）：几何环跑完再量四条 —— 长按权限菜单 / 双击不缩放 / "
                             "软键盘顶坐标 / overscroll。**必须配 --apk**；与 --window 互斥（同给退出 2）；"
                             "这里的 container = **宿主容器（调试壳）**（WebView + PC 上的内核，"
                             "不嵌 CPython），交付形态的「容器」见 GLOSSARY.md；报告落 %s"
                             % CONTAINER_REPORT.name)
    args = parser.parse_args(argv)
    if args.doctor:
        return doctor(args)
    if args.embedded and not args.apk:
        print("[tablet] --embedded 必须配 --apk：嵌入形态是**调试壳**自己起内核（Edge 里没有内核可起）")
        return 2
    if args.embedded and (args.window or args.container):
        # 两个壳环按 `-e url` 那条调试回路写的（错误页要 PC 上没人监听的端口、返回键要 PC 内核的相位），
        # 嵌入形态这一票不接；同跑还会撞 T11（uiautomator dump 把 adb 卡死）。
        print("[tablet] --embedded 与 --window/--container 分开跑：那两个壳环量的是调试回路"
              "（内核在 PC），嵌入形态这一票不接")
        return 2
    if args.timing and not (args.apk and args.embedded):
        print("[tablet] --timing 只量嵌入形态：配 --apk --embedded（计时的是壳自己起内核那一路）")
        return 2
    if args.timing:
        return run_timing(args)
    if args.window and args.container:
        # 互斥不是洁癖：窗口环密集 `uiautomator dump` 会让 adb 整条卡死（T11），
        # 同跑的产物是一份「环境不合格」的报告，还得多花一次 reconnect。
        print("[tablet] --window 与 --container 分开跑：窗口环密集 uiautomator dump 会让 adb 卡死（T11）")
        return 2
    if args.window and not args.apk:
        print("[tablet] 窗口语义只属于调试壳：--window 必须配 --apk"
              "（Edge 里没有沉浸态、也没有返回键语义）")
        return 2
    if args.container and not args.apk:
        print("[tablet] 容器复核只在壳里成立：--container 必须配 --apk"
              "（系统长按菜单 / 双击缩放 / 软键盘 / 下拉刷新都是宿主行为，Edge 里量的不是壳的那一套）")
        return 2
    # 三个附加形态（`--embedded` / `--window` / `--container`）的报告**不许**落进
    # `tablet-device.json`：那张装着票 04 的 Edge 780 现场（见 `report_path_for`）。
    resolved = report_path_for(args.json, embedded=bool(args.embedded),
                               window=args.window, container=args.container)
    if resolved != args.json:
        args.json = resolved
        print("[tablet] 报告改落 %s（%s 留着票 04 的 Edge 780 现场）"
              % (Path(args.json).name, DEVICE_REPORT.name))

    started = time.time()
    report: dict[str, Any] = {"kind": "tablet-device", "adb": None, "device": None,
                              "steps": [], "failures": [], "env_failures": [],
                              "json_path": str(args.json),
                              "evidence_note": "截图落在 --shots 指定的目录（默认不入库、也不当判据）；"
                                               "判红只看几何与命中层，复跑同一条命令可重生成图。"}

    adb: Adb | None = None
    app: uiapp.App | None = None
    page: cdp_mod.CDP | None = None
    forward_port = 0
    rotation_before: tuple[str, str] | None = None
    awake_before: dict[str, str] | None = None
    try:
        adb = Adb(find_adb(args.adb))
        adb.serial = pick_device(adb, args.serial)
        report["adb"] = adb.path
        report["device"] = device_facts(adb)
        if report["device"].get("split") and not args.no_rotate:
            pass  # 下面用地 windowingMode 1 把它顶回全屏，不在这里报错
        if args.embedded:
            # 嵌入形态（P3b 票 07）：不 PC 内核、不 reverse、不要资源库 —— 这些正是
            # 「自足」要证明不在链路里的三样。页面地址由壳自己挑，接管之后从 boot.json 读。
            lib = None
            url = ""
            report["kernel"] = {"embedded": True, "host": "device",
                                "resource_lib": None,
                                "note": "壳自己起 CPython（assets 里的内核 + files/pack 的数据）；"
                                        "PC 只经 adb forward 接管 CDP，不参与页面"}
        else:
            lib = resolve_lib()
            if lib is None:
                raise EnvError("找不到行情资源库（设 YF_RESOURCE_LIB 指向含 coverage.db 的目录）")

            root = Path(os.environ.get("TEMP", ".")) / ("jjs-tablet-device-%d" % int(started))
            app = uiapp.App(root=root, resource_lib=lib, seed=20260101,
                            env={"JJS_CAPABILITIES": CAPS}, timeout=60)
            port = app.start_kernel_only()
            url = "http://127.0.0.1:%d/" % port
            report["kernel"] = {"port": port, "url": url, "resource_lib": str(lib)}

            adb.run("reverse", "tcp:%d" % port, "tcp:%d" % port)
        adb.shell("input keyevent KEYCODE_WAKEUP")
        rotation_before = (adb.shell("settings get system accelerometer_rotation").strip(),
                           adb.shell("settings get system user_rotation").strip())
        adb.shell("settings put system accelerometer_rotation 0")
        adb.shell("settings put system user_rotation 1")   # 横屏基线
        time.sleep(1.0)
        if args.window or args.container:
            # 判据要连着摸两三分钟，屏幕一灭 WebView 就不 ack 触摸（见 `pin_awake`）。
            # 只有 `--window` / `--container` 走这一步：默认路径（Edge 几何环）一次都不调。
            awake_before = pin_awake(adb, report)
        forward_port, target, page = open_window(adb, url, apk=bool(getattr(args, "apk", False)),
                                                 embedded=bool(args.embedded))
        if args.embedded:
            receipt = read_boot(adb, timeout=30, pid=app_pid(adb, timeout=10))
            report["kernel"].update({
                "device_port": receipt.get("port"), "url": receipt.get("url"),
                "root": receipt.get("root"), "pack": receipt.get("pack"),
                "boot_ms": receipt.get("boot_ms"), "python": receipt.get("python"),
                "page_url": target.get("url")})
            # 页面挂上（`train.start` 在 DOM 里）之后再量：取图形那一步会读到全 0
            page.wait_for('[data-id="train.start"]', timeout=40)

        # 设备侧的前提：全屏、2.5 倍、触摸。不成立就是环境问题，不是产品问题。
        facts = device_facts(adb)
        report["device"] = facts
        if facts.get("split"):
            report["env_failures"].append("平板还在分屏（mInSplitScreen=true）：量到的是分屏宽度，不是基线")
        if getattr(args, "apk", False):
            # 壳的专属前提：锁屏盖在前面时壳的 Activity 照样起、页面照样加载，可 renderer
            # **不 ack 触摸**（第一下 tap 就 30 s 超时）。只在 `--apk` 下判 —— Edge 那条路的
            # 行为一个字节都不动。
            locked = keyguard_locked(adb.shell("dumpsys window", check=False) or "")
            report["device"]["keyguard"] = locked
            if locked:
                report["env_failures"].append(
                    "平板在锁屏上（mDreamingLockscreen=true）：壳被盖在后面，WebView 不 ack 触摸"
                    "（实测第一下 tap 就 30 s 超时）。先用指纹/密码解锁——脚本不替你输密码。")
        time.sleep(2.0)
        geometry = probe(page, contract.HIT_MIN)
        vp = geometry.get("vp") or {}
        if abs(float(vp.get("dpr") or 0) - 2.5) > 0.01:
            report["env_failures"].append("devicePixelRatio=%s，与平板基线 2.5 不符" % vp.get("dpr"))
        if geometry.get("touch") != "true":
            report["env_failures"].append("data-touch=%r：内核没把平板能力报给界面" % geometry.get("touch"))
        if report["env_failures"]:
            raise EnvError("；".join(report["env_failures"]))

        # 首页
        report["steps"].append({"at": "home", "probe": contract.summary(geometry),
                                "failures": contract.failures(
                                    geometry, allow_small=_allow(), require_fit=True,
                                    require_chart=False, require_scale=False),
                                "notes": contract.notes(geometry, allow_small=_allow()),
                                "screenshot": _shot(adb, args.shots, "home")})

        # 开一局（用手指点，不是鼠标）
        page.tap('[data-id="train.start"]')
        entered = wait_live(page)
        if not entered:
            report["failures"].append("平板上点「开始训练」没进训练屏（触摸没送达或开局失败）")
        else:
            time.sleep(1.5)
            landscape_viewport = None
            live = probe(page, contract.HIT_MIN)
            landscape_viewport = (live.get("vp") or {})
            report["steps"].append({"at": "live", "probe": contract.summary(live),
                                    "failures": contract.failures(
                                        live, allow_small=_allow(), require_fit=True,
                                        require_scale=True),
                                    "notes": contract.notes(live, allow_small=_allow()),
                                    "screenshot": _shot(adb, args.shots, "live")})
            report["sim_agreement"] = _compare_with_sim(live)

            # 真的点得动：连点三次「下一根」
            # ① 三次之间留 350 ms：背靠背连点会让 Edge 的地址栏在三次之间收起，
            #    视觉视口位移 129 px，后两下按旧坐标落到别处（2026-11-29 实测）；
            # ② 判据读**交易游标**而不是 `.live-top` 的整段文本：文本比较说不出「丢了几下」。
            tap_index = ("(function(){var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
                         "return (s.session&&s.session.index!=null)?s.session.index:null})()")
            before = page.eval_js(tap_index)
            for _ in range(3):
                page.tap('[data-id="replay.next"]')
                time.sleep(0.35)
            time.sleep(0.4)
            after = page.eval_js(tap_index)
            played = (before is not None and after is not None
                      and int(after) - int(before) == 3)
            report["steps"].append({"at": "tap-next-x3", "ok": played,
                                    "index_before": before, "index_after": after})
            if not played:
                if before is None or after is None:
                    report["failures"].append(
                        "连点三次「下一根」读不到交易游标（%r → %r）：快照形状变了或页面没挂上"
                        % (before, after))
                else:
                    report["failures"].append(
                        "连点三次「下一根」只推进了 %d 根（应为 3）：触摸落点在那台平板上丢了"
                        % (int(after) - int(before)))

            if not args.no_rotate:
                adb.shell("settings put system user_rotation 0")
                time.sleep(2.5)
                portrait = probe(page, contract.HIT_MIN)
                # 竖屏非基线：操作条放不下时横向滚是合法退路，要求「划得出每个按钮」
                page.eval_js("(function(){var b=document.querySelector('.action-bar');"
                             "if(!b) return null; b.scrollLeft = b.scrollWidth;"
                             "return b.scrollLeft})()")
                time.sleep(0.3)
                portrait_end = probe(page, contract.HIT_MIN)
                gaps, gaps_deferred = contract.bar_reachable([portrait, portrait_end],
                                                             _deferred())
                portrait_bad = contract.failures(
                    portrait, allow_small=_allow(), require_fit=False,
                    require_scale=True, require_bar_in_view=False)
                portrait_bad += ["%sx%s：操作按钮 %s 划到头也点不到"
                                 % ((portrait.get("vp") or {}).get("w"),
                                    (portrait.get("vp") or {}).get("h"), tid)
                                 for tid in gaps]
                report["steps"].append({"at": "portrait", "probe": contract.summary(portrait),
                                        "bar_scroll": portrait.get("actionBarScroll"),
                                        "failures": portrait_bad,
                                        "deferred": ["%s（small-run#18 竖屏操作条裁切）" % tid
                                                     for tid in gaps_deferred],
                                        "notes": contract.notes(portrait, allow_small=_allow()),
                                        "screenshot": _shot(adb, args.shots, "portrait")})
                adb.shell("settings put system user_rotation 1")
                time.sleep(2.0)
                back = probe(page, contract.HIT_MIN)
                report["steps"].append({"at": "landscape-again",
                                        "probe": contract.summary(back),
                                        "failures": contract.failures(
                                            back, allow_small=_allow(), require_fit=True,
                                            require_scale=True)})
                if landscape_viewport and (back.get("vp") or {}).get("w") != landscape_viewport.get("w"):
                    report["failures"].append(
                        "旋转回来视口宽度变了：%s → %s" % (landscape_viewport.get("w"),
                                                       (back.get("vp") or {}).get("w")))

        # 窗口语义（P3 票 01）：几何环跑完之后追加六步，跑在训练屏上。
        # 只在 `--apk --window` 下发生 —— 默认路径（Edge 几何环）一个字节都不动。
        if args.window:
            report.setdefault("window", {}).update(
                {"enabled": True, "expect_viewport": list(WINDOW_VIEWPORT), "shell": APK_PKG})
            if not entered:
                report["failures"].append("窗口语义没跑：几何环没进训练屏，六条判据一条都量不到")
            else:
                ring = WindowRing(adb, page, forward_port, report,
                                  kernel_url=url, resource_lib=lib)
                ring.run()
                page, forward_port = ring.page, ring.port
        # 容器复核（P3 票 02）：几何环跑完之后追加四条，跑在训练屏上。
        # 与 `--window` **互斥**（`main()` 已拦；同跑会让 adb 卡死，T11）；只在
        # `--apk --container` 下发生 —— 默认路径（Edge 几何环）一个字节都不动。
        if args.container:
            ring = ContainerRing(adb, page, forward_port, report, kernel_url=url)
            if not entered:
                blocked = "容器复核没跑：几何环没进训练屏，四条判据一条都量不到"
                report["failures"].append(blocked)
                ring.out["failures"] = [blocked]
                ring.out["verdict"] = "fail"
                ring.finalize()
            else:
                ring.run()
                page, forward_port = ring.page, ring.port
        if not args.keep:
            adb.shell("am force-stop %s" % (APK_PKG if getattr(args, "apk", False)
                                            else "com.microsoft.emmx"), check=False)
    except (EnvError, cdp_mod.CDPError) as exc:
        # CDP 断链（renderer 不 ack、页面被锁屏盖住、转发掉了）是**环境**问题，按 `docs/05`
        # §12 的口径走退出 2，不是产品红；以前它会漏成一段 traceback，读的人分不清是哪一档。
        report["env_failures"].append(str(exc))
    finally:
        for entry in report["steps"]:
            for line in entry.get("failures") or []:
                report["failures"].append(line)
        if report.get("sim_agreement", {}).get("status") == "compared" and \
                not report["sim_agreement"].get("agree"):
            report["failures"].append(
                "sim 与真机在同一视口下差 %s px（>12）：PC 上那套模拟不可信了"
                % report["sim_agreement"].get("worst_px"))
        report["elapsed_s"] = round(time.time() - started, 1)
        report["verdict"] = ("env" if report["env_failures"] else
                             ("fail" if report["failures"] else "pass"))
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        if adb is not None:
            # 收尾一律不许改判决：判决与报告在上面已经落了。这台平板的 adb 在收摊时最容易卡
            # （`forward --remove` 超时实测三次），那属于「收拾得慢」，不是「产品红了」。
            try:
                if forward_port:
                    adb.run("forward", "--remove", "tcp:%d" % forward_port, check=False)
                if not args.embedded:
                    adb.run("reverse", "--remove",
                            "tcp:%d" % (report.get("kernel") or {}).get("port", 0), check=False)
                if rotation_before:
                    adb.shell("settings put system accelerometer_rotation %s" % rotation_before[0],
                              check=False)
                    adb.shell("settings put system user_rotation %s" % rotation_before[1],
                              check=False)
                if awake_before:
                    unpin_awake(adb, awake_before)
            except EnvError as exc:
                print("[tablet] 收尾没做完（%s）：判据与报告不受影响" % exc)
        if page is not None:
            page.close()
        if app is not None:
            app.close()

    icon = {"pass": "绿", "fail": "红", "env": "环境不合格"}.get(report["verdict"], "?")
    print("[tablet] %s（%.1f s）→ %s" % (icon, report["elapsed_s"], path))
    for line in report["env_failures"]:
        print("  [环境] " + line)
    for line in report["failures"]:
        print("  [红] " + line)
    for entry in report["steps"]:
        for line in entry.get("deferred") or []:
            print("  [欠账] " + line)
    agreement = report.get("sim_agreement") or {}
    if agreement.get("status") == "compared":
        print("  [对照] 视口 %s：真机 %s vs sim %s（最大差 %.2f px）"
              % (agreement["viewport"], agreement["device"], agreement["sim"],
                 agreement["worst_px"]))
    return 2 if report["env_failures"] else (1 if report["failures"] else 0)


def _shot(adb: Adb, shots: str | None, name: str) -> str | None:
    if not shots:
        return None
    folder = Path(shots)
    folder.mkdir(parents=True, exist_ok=True)
    remote = "/sdcard/_jjs_%s.png" % name
    adb.shell("screencap -p %s" % remote, check=False)
    local = folder / ("%s.png" % name)
    adb.run("pull", remote, str(local), check=False)
    adb.shell("rm %s" % remote, check=False)
    return str(local) if local.is_file() else None


if __name__ == "__main__":
    raise SystemExit(main())

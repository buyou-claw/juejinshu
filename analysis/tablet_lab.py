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
from analysis import tablet_contract as contract  # noqa: E402
from analysis import uiapp                   # noqa: E402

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
    def __init__(self, path: str, serial: str | None = None) -> None:
        self.path = path
        self.serial = serial

    def run(self, *args: str, check: bool = True) -> str:
        cmd = [self.path] + (["-s", self.serial] if self.serial else []) + list(args)
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        if check and proc.returncode != 0:
            raise EnvError("adb %s 失败（%d）：%s" % (" ".join(args), proc.returncode,
                                                     (proc.stderr or proc.stdout).strip()))
        return proc.stdout

    def shell(self, command: str, check: bool = True) -> str:
        return self.run("shell", command, check=check)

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


def wait_target(port: int, url: str, timeout: float = 30.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        try:
            last = cdp_targets(port)
            for target in last:
                if target.get("type") == "page" and url.rstrip("/") in str(target.get("url", "")):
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


def wait_webview_socket(adb: Adb, timeout: float = 30.0) -> str:
    """等壳把 WebView 的 devtools socket 开出来，返回不带 `@` 的名字。

    壳里 `setWebContentsDebuggingEnabled(true)` 之后 /proc/net/unix 才有这一条；
    读不到只有三种原因：APK 没装、进程没起来、调试开关没开。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hit = re.search(APK_SOCKET_RE, adb.shell("cat /proc/net/unix", check=False) or "")
        if hit:
            return hit.group(1)
        time.sleep(0.4)
    raise EnvError("%.0fs 内没等到 %s：APK 装了吗（`adb install -r` 那个 app-debug.apk）？"
                   "壳起来了吗（`am start -n %s`）？" % (timeout, APK_SOCKET_RE, APK_ACT))


def open_window(adb: Adb, url: str, *, apk: bool = False,
                timeout: float = 30.0) -> tuple[int, dict[str, Any], cdp_mod.CDP]:
    """把窗口开出来并接管 CDP，返回 `(forward_port, target, page)`。

    两条路的**唯一**区别是「谁在跑那个页面」：
    - Edge：`am start -a VIEW -d URL` → `localabstract:chrome_devtools_remote`；
    - 调试壳：`am start -n PKG/.MainActivity -e url URL` → `localabstract:webview_devtools_remote_<pid>`。
    `adb forward` / `wait_target` / `CDP.attach` 一模一样 —— 所以设备环换容器不用换驱动。
    """
    if apk:
        adb.shell("am force-stop " + APK_PKG, check=False)
        adb.shell("am start -n %s -e url '%s'" % (APK_ACT, url))
        sock = wait_webview_socket(adb, timeout=timeout)
    else:
        adb.shell("am start --windowingMode 1 -a android.intent.action.VIEW -d '%s'" % url)
        sock = "chrome_devtools_remote"
    forward_port = cdp_mod.free_port()
    adb.run("forward", "tcp:%d" % forward_port, "localabstract:%s" % sock)
    target = wait_target(forward_port, url, timeout=timeout)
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
    args = parser.parse_args(argv)
    if args.doctor:
        return doctor(args)

    started = time.time()
    report: dict[str, Any] = {"kind": "tablet-device", "adb": None, "device": None,
                              "steps": [], "failures": [], "env_failures": [],
                              "evidence_note": "截图落在 --shots 指定的目录（默认不入库、也不当判据）；"
                                               "判红只看几何与命中层，复跑同一条命令可重生成图。"}

    adb: Adb | None = None
    app: uiapp.App | None = None
    page: cdp_mod.CDP | None = None
    forward_port = 0
    rotation_before: tuple[str, str] | None = None
    try:
        adb = Adb(find_adb(args.adb))
        adb.serial = pick_device(adb, args.serial)
        report["adb"] = adb.path
        report["device"] = device_facts(adb)
        if report["device"].get("split") and not args.no_rotate:
            pass  # 下面用地 windowingMode 1 把它顶回全屏，不在这里报错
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
        forward_port, target, page = open_window(adb, url, apk=bool(getattr(args, "apk", False)))

        # 设备侧的前提：全屏、2.5 倍、触摸。不成立就是环境问题，不是产品问题。
        facts = device_facts(adb)
        report["device"] = facts
        if facts.get("split"):
            report["env_failures"].append("平板还在分屏（mInSplitScreen=true）：量到的是分屏宽度，不是基线")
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
        if not wait_live(page):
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
        if not args.keep:
            adb.shell("am force-stop %s" % (APK_PKG if getattr(args, "apk", False)
                                            else "com.microsoft.emmx"), check=False)
    except EnvError as exc:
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
            if forward_port:
                adb.run("forward", "--remove", "tcp:%d" % forward_port, check=False)
            adb.run("reverse", "--remove", "tcp:%d" % (report.get("kernel") or {}).get("port", 0),
                    check=False)
            if rotation_before:
                adb.shell("settings put system accelerometer_rotation %s" % rotation_before[0],
                          check=False)
                adb.shell("settings put system user_rotation %s" % rotation_before[1], check=False)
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

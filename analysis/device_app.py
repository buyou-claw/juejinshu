# -*- coding: utf-8 -*-
"""`uiapp.App` 的**同接口适配器**：页面跑在平板的调试壳里，内核也在平板里（P3b 票 06/07）。

为什么需要它：`accept_v0` 的 39 步是拿 `uiapp.App` 写死的（`app.click` / `app.eval_js` /
`app.snapshot` / `app.wait_until` / `app.restart_kernel` / `g.root` 读导出的文件……）。票 07 要
「39 步一步不改，只换谁在跑那个页面」，所以这里**只换宿主**：

| `uiapp.App`（PC） | `DeviceApp`（平板 + 内嵌内核） |
|---|---|
| `python -m juejinshu serve` + headless Edge | 壳自己起 CPython（`am start` **不带 `-e url`**）+ WebView |
| `snapshot()` 打本机内核端口 | `adb forward tcp:P tcp:<壳的端口>` 之后打同一个 API（`boot.json` 里读端口） |
| `restart_kernel()` 重起进程 | `am force-stop` + `am start` + 重新接管 CDP（存档与设置在同一份私有根里，天然还在） |
| `g.root` 是 PC 临时目录 | `g.root` 是**镜像目录**：设备上的导出物按需 pull 回来（见下） |
| 右键 / 滚轮 / 键盘 | 触摸：右键 → 长按（P2 的同一份菜单）；滚轮/↑↓ 先试真键，不动就捏合（都记账） |
| 每次起一个新进程（临时根，天然 0 局） | 根目录是**持久**的（覆盖安装不清存档）：开壳前把它清成「本趟的第一局」，清不掉就报环境不合格（见「干净一局」一节） |

**路径桥**（为什么必须有）：39 步里有三处直接读盘 —— `Path(toast里的路径).is_file()`、
`g.root/records/*.zip`、`g.root/theme.json`。页面在平板上，那些路径是
`/data/user/0/com.juejinshu.shell/files/jjs-root/...`，PC 上按字面读永远不存在。
适配器把**设备根前缀**映射到本地镜像，并在映射的那一刻把文件 `adb exec-out run-as cat` 回来
—— 断言一个字不改，改的是「文件在哪台机器上」。映射只认设备根下的路径，`/sdcard/...`
这种别人的路径一个字节都不动（有测试守着）。

**它不是什么**：不是第二个门（判据仍是 `accept_v0` 的 39 步与 `tablet_contract`），
也不是新缝（没有给产品加测试开关；内核只知道 `JJS_PACK` / `JJS_ROOT` 这两个环境变量）。
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
for _extra in (str(REPO), str(HERE)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

from analysis import cdp as cdp_mod            # noqa: E402
from analysis import tablet_lab as lab         # noqa: E402
from analysis import uiapp                     # noqa: E402
from juejinshu.core import store as store_mod  # noqa: E402 — 落盘重试只有那一处（T6）

#: 本机控制台是 GBK：不重设的话中文报告在管道里全是乱码（`AGENTS.md` T1 的机械要求）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

#: 设备路径后面允许跟着的字符（到空白 / 引号 / 中文标点为止）：`已导出：<路径>` 靠这条截断。
_PATH_TAIL = r"[^\s\"'<>，。；）(]*"
#: 镜像同步的最小间隔（秒）：`wait_until` 50 ms 一拍，不能每拍都起一个 adb。
SYNC_INTERVAL = 1.5
#: 「这个设备路径还不存在」的缓存时长（秒）：快照里有些路径是**导出后才会有**的
#: （`theme_export_default` 之类），4 Hz 的快照不能每帧都去 `run-as cat` 一次。
MISS_TTL = 5.0


# --------------------------------------------------------------------------- 干净一局
#
# 为什么要有这一节（2026-11-30 两次白跑）：平板上的 `files/jjs-root` 是**持久**的
# （「覆盖安装不清存档」正是它要的），于是第二趟跑起来时首页写着 `8 局`、主指标是上一趟存的
# `SAR` —— `first_run` 与 `accept_v0` 的 `chart.daily` 红的是「设备上有旧局」，不是产品行为。
# 语义定成「**这是本趟旅程的第一局**」：开壳之前清、清不掉就说「先清设备」并给出命令。
#
# 三档结论（「读到了」和「读不到」必须分开，否则一条没验过的前提会拦住整趟设备跑）：
#   * `ok`        —— 回读说四个目标都空了；
#   * `unreadable`—— `run-as` 被拒 / adb 那一拍没回话：**没证明**，记一条继续跑；
#   * `dirty`     —— 读到了、而且写着还有旧状态：`EnvError`（退 2）+ 「先清设备」+ 命令。
#
# 这一节全是纯逻辑（拼字符串 / 解析回读），不碰 adb，判据在 `analysis/tests/test_device_round.py`。

#: 要清的东西（`run-as` 的相对路径）。`records/` **只清内容、目录留着**（内核虽说会自己 mkdir，
#: 但首页的存档抽屉与 `home.records_dir` 都按「目录在」读，留一个空目录最不意外）；
#: 三个文件删掉。`files/jjs-root` 本身一个字节都不动 —— 那里还有内核日志、`boot.json`
#: 与数据包的引用，删整棵根目录等于把「这次是谁在跑」也一起抹了。
CLEAN_ROOT = "files/jjs-root"
CLEAN_RECORDS = "records"
CLEAN_FILES = ("config.json", "theme.json", "annotations.json")


def clean_script(root: str = CLEAN_ROOT) -> str:
    """清场脚本（`run-as <包> sh -c <它>` 的正文）：清 records 内容、删三个文件、不删根目录。"""
    base = str(root).rstrip("/")
    return ("rm -rf %(b)s/%(rec)s; mkdir -p %(b)s/%(rec)s; "
            "rm -f %(b)s/config.json %(b)s/theme.json %(b)s/annotations.json"
            % {"b": base, "rec": CLEAN_RECORDS})


def clean_probe_script(root: str = CLEAN_ROOT) -> str:
    """清场之后的**回读**脚本：每个目标一行 `名=值`（读不到就整段空 —— 那是「读不到」不是「干净」）。

    为什么要回读而不是相信 `rm`：`run-as` 在非 debug 包上会被拒（输出空、退出码照旧 0 的那套坑
    和 `_pull` 一样），只发不清会把「我清了」变成一句没人验过的话。
    """
    base = str(root).rstrip("/")
    files = " ".join(CLEAN_FILES)
    return (
        "r=%(b)s; "
        "if [ -d \"$r\" ]; then echo root=1; else echo root=0; fi; "
        "if [ -d \"$r/%(rec)s\" ]; then echo %(rec)s=$(ls -A \"$r/%(rec)s\" | wc -l); "
        "elif [ -e \"$r/%(rec)s\" ]; then echo %(rec)s=-1; else echo %(rec)s=0; fi; "
        "for f in %(files)s; do if [ -e \"$r/$f\" ]; then echo \"$f=1\"; else echo \"$f=0\"; fi; done"
        % {"b": base, "rec": CLEAN_RECORDS, "files": files})


def _run_as_line(pkg: str, script: str) -> str:
    """`run-as <包> sh -c '<脚本>'` —— 与 `lab.run_as` 同形；这边要的是**字符串**，不借 adb。"""
    return "run-as %s sh -c %s" % (pkg, shlex.quote(script))


def clean_commands(root: str = CLEAN_ROOT, *, pkg: str = lab.APK_PKG) -> list[str]:
    """两条 `adb shell` 的参数：**先清、再回读**（清没清干净由回读说，不猜）。

    与 `docs/05` §12.8 那条手工命令是同一条：第一句就是驱动真正发出去的那一行 ——
    报错里能直接复制、复制出来跑的就是它。
    """
    return [_run_as_line(pkg, clean_script(root)), _run_as_line(pkg, clean_probe_script(root))]


def clean_command_line(root: str = CLEAN_ROOT, *, pkg: str = lab.APK_PKG) -> str:
    """可直接粘到终端的那一行（`adb shell` + 驱动发的那条清场命令）。"""
    return "adb shell " + clean_commands(root, pkg=pkg)[0]


def clean_state(out: str) -> dict[str, Any]:
    """回读输出 → `{"root": bool|None, "records": int|None, "files": {名: bool|None}}`。

    `None` = 那一行没读到（= 读不到，**不是**「干净」）；`files` 的值是「还在吗」；
    `records` 是 `records/` 里**还剩几个**，`-1` 表示那个名字不是目录（上一版 `_pull` 写坏过）。
    """
    values: dict[str, str] = {}
    for line in str(out or "").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = value.strip()

    def flag(name: str) -> bool | None:
        raw = values.get(name)
        if raw is None:
            return None
        return raw not in ("0", "")

    count: int | None = None
    raw_records = values.get(CLEAN_RECORDS)
    if raw_records is not None:
        try:
            count = int(raw_records)
        except ValueError:
            count = None
    return {"root": flag("root"), "records": count,
            "files": {name: flag(name) for name in CLEAN_FILES}}


def clean_failures(state: dict[str, Any]) -> list[str]:
    """回读说「没清干净 / 读不到」的那几句人话（空表 = 干净，可以直接开跑）。"""
    root = state.get("root")
    if root is None:
        return ["读不到设备上的 `%s`（`run-as` 被拒？debug 包才有它；或者 adb shell 没回话）"
                % CLEAN_ROOT]
    if not root:
        # 根目录还没有 = 这一趟本来就是第一局。**不静默**：`clean_note` 会把这句话写进报告。
        return []
    out: list[str] = []
    count = state.get("records")
    if count is None:
        out.append("读不到 `%s/%s` 里还剩几个文件" % (CLEAN_ROOT, CLEAN_RECORDS))
    elif count < 0:
        out.append("`%s/%s` 不是目录（镜像侧同名文件那个坑，`_pull` 的注释里有）"
                   % (CLEAN_ROOT, CLEAN_RECORDS))
    elif count > 0:
        out.append("`%s/%s` 里还有 %d 个文件" % (CLEAN_ROOT, CLEAN_RECORDS, count))
    for name in CLEAN_FILES:
        present = (state.get("files") or {}).get(name)
        if present is None:
            out.append("读不到 `%s/%s` 在不在" % (CLEAN_ROOT, name))
        elif present:
            out.append("`%s/%s` 还在" % (CLEAN_ROOT, name))
    return out


def clean_dirty(state: dict[str, Any]) -> bool:
    """回读**证明了**设备上还有旧状态吗？`True` 才拦路（`EnvError`），`False` 就继续跑。

    为什么要分「证明脏」与「读不到」两档：「读不到」（`run-as` 被拒 / adb 那一拍没回话）
    什么也没证明，把一整趟设备跑判成环境不合格等于拿一个没验过的前提拦路；但也不能当干净 ——
    所以它记一条 `clean=unreadable(…)` 继续（报告里看得见，真红了能对上）。
    只有「读到了，而且写着还有东西」才是真的要先清设备。
    """
    if state.get("root") is not True:
        return False
    count = state.get("records")
    if count is not None and count != 0:
        return True
    return any(value is True for value in (state.get("files") or {}).values())


def clean_round(adb: Any, root: str = CLEAN_ROOT, *, pkg: str = lab.APK_PKG) -> dict[str, Any]:
    """发那两条命令并回读，返回读数（`ok` / `dirty` / `fatal` / `failures` / `state`）。

    `adb` 只要能 `shell(command, check=False)`（`lab.Adb` 与测试里的假 adb 都行）。
    adb 卡死/断开仍按 `lab.EnvError` 往上抛：那是环境不合格，与「清不掉」不是一回事。
    """
    commands = clean_commands(root, pkg=pkg)
    adb.shell(commands[0], check=False)         # 清场那条失败也照旧回读：回读才说得出「为什么」
    probe_error = ""
    text = ""
    try:
        text = str(adb.shell(commands[1], check=False) or "")   # 回读（唯一说「清干净了」的地方）
    except lab.EnvError as exc:                 # adb 卡住：也落成「读不到」，报错里带原因
        probe_error = str(exc)
    state = clean_state(text)
    failures = clean_failures(state)
    if probe_error and not failures:
        failures = ["读不到清场回读（%s）" % probe_error]
    dirty = clean_dirty(state)
    status = "ok" if not failures else ("dirty" if dirty else "unreadable")
    return {"root": str(root).rstrip("/"), "pkg": pkg, "commands": commands,
            "state": state, "failures": failures, "ok": not failures,
            "dirty": dirty, "fatal": dirty, "status": status}


def clean_note(readout: dict[str, Any], *, keep: bool = False) -> str:
    """一行读数（进 `notes` → `accept_v0` 报告的 `driver.notes`）：`clean=ok(…)`。"""
    if keep:
        return "clean=skipped(keep)"
    failures = list(readout.get("failures") or [])
    if failures:
        return "clean=%s(%s)" % (readout.get("status") or "dirty", "；".join(failures))
    if (readout.get("state") or {}).get("root") is False:
        return "clean=ok(设备上还没有 %s)" % CLEAN_ROOT
    return "clean=ok(%s/%s 空；%s 都不在)" % (CLEAN_ROOT, CLEAN_RECORDS,
                                          "/".join(CLEAN_FILES))


def clean_message(failures: Sequence[str], root: str = CLEAN_ROOT) -> str:
    """报错那一段：**指名「先清设备」**，并给出可直接复制的命令（不是一句「8 局」了事）。"""
    detail = "；".join(str(item) for item in failures) or "回读说还不干净"
    return "设备上还不是「干净一局」：%s。先清设备再跑：\n  %s" % (
        detail, clean_command_line(root))


class DeviceApp(uiapp.App):
    """把「平板上的壳 + 它自己的内核」包成 `uiapp.App` 的那个面。

    构造是**惰性**的（不碰 adb）：`__enter__` 才 `am start`。这样测试可以直接造一个对象
    验路径桥与输入翻译，不需要平板。
    """

    def __init__(self, adb: lab.Adb | None, mirror_root: str | Path, *,
                 timeout: float = 90.0, keep: bool = False, boot_timeout: float = 60.0) -> None:
        # **不**调 `uiapp.App.__init__`：`fast` / `docs` 车道的守卫拦的是「起浏览器」，
        # 而这里还没起；真起宿主是 `start()` 里的那一句（只在设备路径上跑，那两个车道不进）。
        # 下面这组字段与 `uiapp.App.__init__` 同步 —— 少一个，纯逻辑测试就会在 `_note` /
        # `wait_until` 上炸；drift 由 `test_tablet_embedded.py` 的接口面断言兜底。
        self._given_root = True
        self._root = Path(mirror_root)
        self.resource_lib = None
        self.seed = None
        self.page = None
        self.headless = True
        self.window_size = (1363, 909)
        self.timeout = float(timeout)
        self.keep = keep
        self.env: dict[str, str] = {}
        self.port = 0
        self.pid = 0
        self.cdp: cdp_mod.CDP | None = None
        self._proc = None
        self._log_handles: list[Any] = []
        self.last_action: list[dict[str, Any]] = []
        self.retries = 0
        self._last_action_at: float | None = None
        self._in_wait = False
        self.dom_read_alerts: list[dict[str, Any]] = []
        # -- 设备专属 -------------------------------------------------
        self.adb = adb
        self.mirror = Path(mirror_root)
        self.boot_timeout = float(boot_timeout)
        #: `pin_awake` 的现场（原 `stay_on` / `screen_off` 值），收尾原样还回去。
        self._awake_prev: dict[str, str] | None = None
        #: `pin_awake` / 报告要一个 dict（它自己往里写 `window.device_prep`）。
        self.prep: dict[str, Any] = {}
        #: 壳写在 `files/jjs-root/boot.json` 里的收据（端口 / 界面 / 包 / boot_ms）。
        self.boot: dict[str, Any] = {}
        #: 设备上的根目录（`/data/user/0/<pkg>/files/jjs-root`），路径桥的前缀。
        self.device_root = ""
        #: 本壳的页面转发端口（CDP）与内核 API 转发端口（`snapshot()` 用）。
        self.forward_port = 0
        #: 记录「哪一下输入换了形态」（右键→长按、滚轮→捏合…）：报告里要说得清。
        self.input_fallbacks: list[str] = []
        #: 其余值得留痕的事（比如 `Page.setInterceptFileChooserDialog` 不支持）。
        self.notes: list[str] = []
        self._pulled: set[str] = set()
        self._synced: dict[str, set[str]] = {}
        self._kinds: dict[str, bool] = {}
        self._misses: dict[str, float] = {}
        self._last_sync = 0.0
        #: 「干净一局」清过一次没有：`restart_kernel()` 会再走一遍 `start()`，那一步是
        #: 「存档续训 / 主题持久化」要的 —— 再清一次就把被测的行为也清掉了。
        self._cleaned = False

    # -- 生命周期 ---------------------------------------------------
    def __enter__(self) -> "DeviceApp":
        self.start()
        uiapp.register_app(self)
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def start(self) -> None:
        """起壳（内嵌形态）并接管：`am start -n PKG/.MainActivity`，**不带 `-e url`**。"""
        if self.adb is None:
            raise lab.EnvError("DeviceApp 没有 adb：先在 PC 上 `adb connect <ip>:5555`")
        # 到这里才把宿主状态初始化（`App.__init__` 只是铺字段，不起任何东西）。
        uiapp.App.__init__(self, root=self._root, resource_lib=None, seed=None,
                           window_size=(1363, 909), timeout=self.timeout, keep=self.keep)
        self.forward_port = 0
        self.cdp = None
        self.mirror.mkdir(parents=True, exist_ok=True)
        self.adb.shell("am force-stop " + lab.APK_PKG, check=False)
        time.sleep(0.4)
        # 「干净一局」：断言开始前把设备侧清掉。位置有讲究 —— 在 `am force-stop` **之后**
        # （没有内核在写）、`am start` **之前**（让内核直接在一份空根上开局）。
        self._clean_round()
        # 屏幕必须钉住（`tablet_lab.pin_awake` 的实测结论）：这台平板唤醒后 8 s 就 Dozing，
        # 屏幕一灭 WebView 的 renderer 就不再 ack 触摸、CDP 的 keepalive 也会断 ——
        # 2026-11-30 首次真机旅程就是这样挂的：前 3 步绿、第 4 步 90 s 超时、截图 90 s。
        # 钉屏放在 `am start` **之前**（在页面已经跑起来之后抹锁屏会打断 CDP 会话）。
        self._awake_prev = lab.pin_awake(self.adb, self.prep)
        self.adb.shell(lab.am_start_command(embedded=True))
        self._attach()

    def _clean_round(self) -> None:
        """「这是本趟旅程的第一局」：把设备侧清掉并回读确认（`keep` 时不代劳）。

        为什么要写在驱动里（2026-11-30 两次白跑）：`first_run` 断言 `home.stat.sessions = '0 局'`、
        `accept_v0` 的 `chart.daily` 断言主指标是 `MA`，而嵌入形态的根目录是**持久**的
        （「覆盖安装不清存档」正是它要的）—— 不清就红成「设备上有旧局」，而那句话读起来
        跟产品缺陷一模一样。清不掉时这里是 `EnvError`（退出 2，不是产品红）：**先清设备**
        这件事必须有人做，报错里带着能直接复制的命令。

        `--keep` 不清：那是「留着现场排障」，不是「复用上一次的脏状态」——报告里记
        `clean=skipped(keep)`，读报告的人知道这一趟不能当「第一局」的证据。

        三档读数：`clean=ok(…)` / `clean=skipped(keep)` / `clean=unreadable(…)`，
        以及**读到了且写着还有旧状态**时的 `clean=dirty(…)` + `EnvError`（唯一拦路的那档）。
        """
        if self._cleaned:                       # 一局只清一次（`restart_kernel` 不再清）
            return
        self._cleaned = True
        if self.keep:
            self.prep["clean"] = {"status": "skipped", "reason": "keep",
                                  "commands": clean_commands()}
            self.notes.append(clean_note({}, keep=True))
            print("[device] --keep：不清设备（留着上一次的现场排障）")
            return
        if self.adb is None:                    # 构造时就没 adb：`start()` 已经先拦了
            return
        readout = clean_round(self.adb)
        self.prep["clean"] = readout
        self.notes.append(clean_note(readout))
        if readout.get("fatal"):
            raise lab.EnvError(clean_message(readout["failures"]))
        if readout.get("failures"):
            # 「读不到」不是「脏」：没证明过的事不拦路，但也不许当干净（见 `clean_dirty`）。
            print("[device] 清场回读不到，这一趟不能当「第一局」的证据：%s"
                  % "；".join(readout["failures"]))
            return
        print("[device] 干净一局：%s" % clean_note(readout))

    def _attach(self) -> None:
        """等壳把页面挂上：pid → devtools socket → CDP → `boot.json` → 内核 API 的 forward。"""
        pid = lab.app_pid(self.adb, timeout=self.boot_timeout)
        sock = lab.wait_webview_socket(self.adb, timeout=self.boot_timeout, pid=pid)
        self.forward_port = cdp_mod.free_port()
        self.adb.run("forward", "tcp:%d" % self.forward_port, "localabstract:%s" % sock)
        target = lab.wait_target(self.forward_port, lab.EMBEDDED_PAGE_PREFIX,
                                 timeout=self.boot_timeout)
        page = cdp_mod.CDP.attach(str(target["webSocketDebuggerUrl"]), timeout=30)
        page.touch_mode = True
        self.cdp = page
        self.boot = lab.read_boot(self.adb, timeout=20, pid=pid)
        self.device_root = str(self.boot.get("root") or "")
        device_port = int(self.boot.get("port") or 0)
        if device_port <= 0:
            raise lab.EnvError("boot.json 里没有端口：%r" % self.boot)
        self.port = self._forward_kernel(device_port)
        self.notes.append("页面 %s（设备端口 %d → PC %d）；包 %r"
                          % (target.get("url"), device_port, self.port, self.boot.get("pack")))

    def _forward_kernel(self, device_port: int) -> int:
        """把设备内核的 HTTP API 转发到 PC 的一个空闲端口（`snapshot()` / `command()` 走它）。"""
        local = cdp_mod.free_port()
        self.adb.run("forward", "tcp:%d" % local, "tcp:%d" % device_port)
        return local

    def _teardown(self, *, stop_app: bool) -> None:
        page, self.cdp = self.cdp, None
        if page is not None:
            try:
                page.close()
            except Exception:                       # noqa: BLE001 — 收摊失败不算判据
                pass
        if self.adb is not None:
            for port in (self.forward_port, self.port):
                if port:
                    try:
                        self.adb.run("forward", "--remove", "tcp:%d" % port, check=False)
                    except lab.EnvError as exc:
                        print("[device] 撤 forward tcp:%d 没做完（%s）" % (port, exc))
            if stop_app and not self.keep:
                try:
                    self.adb.shell("am force-stop " + lab.APK_PKG, check=False)
                except lab.EnvError:
                    pass
            # 钉屏与「假装插着电」原样还回去（`pin_awake` 的约定）
            if self._awake_prev is not None:
                try:
                    lab.unpin_awake(self.adb, self._awake_prev)
                except Exception:               # noqa: BLE001 — 收摊失败不算判据
                    pass
                self._awake_prev = None
        self.forward_port = 0
        self.port = 0

    def close(self) -> None:
        self._teardown(stop_app=True)
        uiapp.unregister_app(self)

    def restart_kernel(self) -> None:
        """存档续训 / 主题持久化那两步要的「关掉重开」：平板上就是**重开 APP**。"""
        self._teardown(stop_app=True)
        time.sleep(0.5)
        self.start()

    # -- 内核 API：地址换成本地 forward，形状一行不改 -------------------
    def alive(self) -> bool:
        """壳还在不在：设备上的 pid 还活着，且转发到内核的 `/api/health` 有回应。

        为什么要覆盖：`uiapp.App.alive()` 判的是**PC 上的内核子进程**（`self._proc`），
        而嵌入形态根本没有那个进程 —— 不覆盖就恒 `False`，`journey._dead_reason` 会把
        每一次真失败都写成「内核进程已经退出」（2026-11-30 首次真机旅程就是这个误判：
        实际是屏幕睡了，页面 90 s 不响应）。
        """
        if self.adb is None or not self.port:
            return False
        try:
            pid = (lab.app_pid(self.adb, timeout=2.0) or "").strip()
        except lab.EnvError:
            return False
        if not pid:
            return False
        try:
            self.health()
        except Exception:                       # noqa: BLE001 — 连不上就是「没活着」
            return False
        return True

    def shot(self, name: str) -> Path:
        """截图走**设备侧** `screencap`（实测 0.2 s），不走 CDP `Page.captureScreenshot`。

        为什么换：CDP 那条在平板上要截 3408×2272 的 PNG 再走 adb 转发的 websocket，
        实测一张 **90 s**（旅程一跑就超时、还把 CDP 的 keepalive 拖断）。设备侧
        `screencap -p` 是本机渲染进程直接落盘，`exec-out` 取回只要几百毫秒。
        """
        target = self.mirror / "screenshots" / f"{name}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        if self.adb is None:
            return super().shot(name)
        try:
            proc = subprocess.run(self._adb_cmd() + ["exec-out", "screencap", "-p"],
                                  capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return super().shot(name)
        if proc.returncode != 0 or not proc.stdout.startswith(b"\x89PNG"):
            return super().shot(name)          # 拿不到就退回 CDP，别让截图把一步判红
        target.write_bytes(proc.stdout)
        return target

    def snapshot(self) -> dict[str, Any]:
        self._sync_files()
        return self._map_paths(super().snapshot())

    # -- 读数：设备路径 → 本地镜像 ------------------------------------
    def eval_js(self, expression: str) -> Any:
        return self._map_paths(super().eval_js(expression))

    def wait_until(self, pred: Callable[[], bool], timeout: float = 10.0,
                   interval: float = 0.05) -> bool:
        """与 `App.wait_until` 同语义，只多一件事：每拍之前把设备上的新导出物同步回来。

        `step_archive_pack` 的谓词只读本地 `g.root/records`（不经过 app），
        没有这一句就永远看不到新 zip —— 那不是产品红，是桥没动。
        """
        deadline = time.monotonic() + timeout
        previous, self._in_wait = self._in_wait, True
        try:
            while time.monotonic() < deadline:
                self._sync_files()
                try:
                    if pred():
                        return True
                except Exception:                   # noqa: BLE001 — 与 App 同语义：读不到就再等
                    pass
                time.sleep(interval)
            return False
        finally:
            self._in_wait = previous

    # -- 输入翻译（触摸屏上没有右键 / 滚轮 / 方向键）---------------------
    def right_click(self, data_id: str) -> None:
        """右键 → **长按**（`adr/0018`：同一份菜单、同一条用户路径）；长按没开出菜单才退回鼠标。"""
        self._note("right_click", data_id)
        page = self._need_cdp()
        x, y = page.aim(uiapp._pick(data_id))
        with self._frozen():
            page.touch_long_press(x, y, ms=700)
        if self.wait_until(lambda: self.visible("chart.menu"), timeout=2.0):
            return
        self.input_fallbacks.append("right_click(%s)→mouse" % data_id)
        with self._frozen():
            self._right_click_unfrozen(data_id)

    def fill(self, data_id: str, text: str) -> None:
        """输入框：直接设 `.value` 并派发 `input` + `change`（触摸屏上没有可靠的「全选+退格」）。

        为什么不是照抄 `uiapp.fill` 的键盘路线：WebView 在**没有 IME 会话**时
        `Input.insertText` 会静默丢字（2026-11-30 真机实测：跨度框打 396 没落地，
        摘要仍是默认的「400 个交易日」，于是 `accept_v0` 的 `start.span` 与后面 32 步全红）。
        设值 + 事件是这类输入框唯一稳定的驱动方式，用户的可见结果不变（框里就是他输的字）。
        """
        selector = uiapp._pick(data_id)
        page = self._need_cdp()
        page.settle(selector)
        with self._frozen():
            page.eval_js(
                "(function(){var el=document.querySelector(%s);"
                "if(!el){return 'missing';}"
                "el.focus();el.value=%s;"
                "el.dispatchEvent(new Event('input',{bubbles:true}));"
                "el.dispatchEvent(new Event('change',{bubbles:true}));"
                "return 'ok';})()" % (json.dumps(selector), json.dumps(str(text))))
        self._note("fill", data_id)

    def click(self, data_id: str, timeout: float = 5.0) -> None:
        """真指针点不动时补一次**元素 click**（触摸屏上没有「挪开浮层」这一步）。

        为什么需要：`uiapp.click` 的 `_overlay_retry` 只能在坐标层面重试；真机上存档抽屉
        这类浮层会**留下**（实测 `archive.delete` 之后 `archive.close` 的那一下没送达），
        于是下一步点 `nav.settings` 命中抽屉，报「点在别的东西上」并让整条 39 步红。
        `el.click()` 触发的是同一份 handler、同一份断言，只是不经过坐标命中层 ——
        与 `fill` / `right_click` 的翻译同一条道理（用户可见结果不变）。
        """
        try:
            super().click(data_id, timeout=timeout)
            return
        except cdp_mod.CDPError as exc:
            # 只兜「命中层被浮层挡住」这一种（`cdp` 的原话：点在别的东西上 / 找不到可见元素）。
            # 别的一律往上抛 —— 元素真不在、驱动自己坏了都该红，兜底不许把真红吞成绿。
            text = str(exc)
            if "点在别的东西上" not in text and "找不到可见元素" not in text:
                raise
            self.input_fallbacks.append("click(%s)→js: %s" % (data_id, text.split("：")[0][:40]))
        selector = uiapp._pick(data_id)
        page = self._need_cdp()
        with self._frozen():
            got = page.eval_js(
                "(function(){var el=document.querySelector(%s);if(!el){return 'missing';}"
                "el.click();return 'ok';})()" % json.dumps(selector))
        if got != "ok":                         # 元素真没有：把原本的红留给调用方
            raise uiapp.AppError("click(%s)：元素不在页面上（JS 兜底也没找到）" % data_id)

    def wheel(self, data_id: str, delta: int = -120) -> None:
        """滚轮 → 先派真滚轮；页面没换缩放就捏合（触摸屏上放大/缩小只有这一个手势）。"""
        before = self._zoom_visible()
        super().wheel(data_id, delta)
        if self.wait_until(lambda: self._zoom_visible() != before, timeout=1.5):
            return
        self.input_fallbacks.append("wheel(%s)→pinch" % delta)
        x, y = self._need_cdp().aim(uiapp._pick(data_id))
        page = self._need_cdp()
        page._hold(True)
        try:
            if delta < 0:
                page.touch_pinch(x, y, 120, 260)
            else:
                page.touch_pinch(x, y, 260, 120)
        finally:
            page._hold(False)

    def press(self, key: str, times: int = 1, modifiers: int = 0) -> None:
        """`Escape` 与 `↑/↓` 在触摸屏上没有实体键：先派真键，没效果就走产品自己的那条路。"""
        if key not in ("Escape", "ArrowUp", "ArrowDown"):
            return super().press(key, times, modifiers)
        if key == "Escape":
            super().press(key, times, modifiers)
            if not self._overlay_open():
                return
            self.input_fallbacks.append("Escape→document pointerdown")
            # 菜单的关闭路径是「点外面」（`menu.js` 的 document pointerdown）：
            # 派到 body 上，避开画布（画线工具武装着时点画布会落一个点）。
            self.eval_js("(function(){var ev=new PointerEvent('pointerdown',"
                         "{bubbles:true,clientX:2,clientY:2,pointerType:'touch'});"
                         "document.body.dispatchEvent(ev);return null;})()")
            return
        before = self._zoom_visible()
        super().press(key, times, modifiers)
        if self.wait_until(lambda: self._zoom_visible() != before, timeout=1.5):
            return
        self.input_fallbacks.append("%s→pinch" % key)
        page = self._need_cdp()
        x, y = page.aim('[data-id="chart.canvas"]')
        page._hold(True)
        try:
            if key == "ArrowUp":
                page.touch_pinch(x, y, 260, 120)      # 放大 = 可见更少
            else:
                page.touch_pinch(x, y, 120, 260)
        finally:
            page._hold(False)

    def double_click(self, selector_or_id: str) -> None:
        """双击（买卖点进编辑态）在触摸上先试两下真触摸；进不去就长按（P2 的同一入口）。"""
        super().double_click(selector_or_id)
        if str(selector_or_id) != "chart.marker":
            return
        if self.wait_until(lambda: str(self.attr("note.bubble", "data-editing")) == "1",
                           timeout=2.0):
            return
        self.input_fallbacks.append("double_click(chart.marker)→long_press")
        page = self._need_cdp()
        x, y = page.aim(uiapp._pick(selector_or_id))
        with self._frozen():
            page.touch_long_press(x, y, ms=700)

    def intercept_file_chooser(self) -> None:
        """壳没有 `WebChromeClient`，file input 的 click 本来就不弹系统框；CDP 不支持也不挡路。"""
        try:
            super().intercept_file_chooser()
            self.notes.append("Page.setInterceptFileChooserDialog 已开")
        except Exception as exc:                    # noqa: BLE001 — WebView 不实现这个域
            self.notes.append("Page.setInterceptFileChooserDialog 不支持（%s）；"
                              "壳没有 WebChromeClient，点 file input 不会弹框"
                              % type(exc).__name__)

    # -- 路径桥 -----------------------------------------------------
    def _map_paths(self, value: Any) -> Any:
        """把返回结构里所有「设备根下的绝对路径」换成本地镜像路径。"""
        if not self.device_root:
            return value
        if isinstance(value, str):
            return self._map_text(value)
        if isinstance(value, list):
            return [self._map_paths(item) for item in value]
        if isinstance(value, dict):
            return {key: self._map_paths(item) for key, item in value.items()}
        return value

    def _map_text(self, text: str) -> str:
        root = self.device_root
        if not root or root not in text:
            return text
        return re.sub(re.escape(root) + _PATH_TAIL, lambda hit: self._map_one(hit.group(0)), text)

    def _map_one(self, device_path: str) -> str:
        rel = device_path[len(self.device_root):].lstrip("/")
        local = self.mirror / rel if rel else self.mirror
        if local.is_dir():
            return str(local)
        if self._pull(device_path, local):
            return str(local)
        if self._is_dir(device_path):
            # 设备上是目录、镜像上可能是个**过期的同名文件**（`_pull` 早期版本把
            # `cat: … No such file or directory` 这行错误当内容写过一个文件，见 `_pull`）。
            # 不清掉它，`mkdir(exist_ok=True)` 在 Windows 上照样抛 FileExistsError ——
            # 2026-11-30 真机首次旅程第 14 步就是这么红的（`<镜像>\records` 是个 88 B 的文本）。
            if local.is_file():
                try:
                    local.unlink()
                except OSError:
                    return str(local)
            local.mkdir(parents=True, exist_ok=True)
            self._sync_dir(device_path.rstrip("/"), local)
            return str(local)
        # 文件还没写出来（或已经被删）：只给映射后的路径，**不建目录** —— 判据该红就红。
        return str(local)

    def _adb_cmd(self) -> list[str]:
        assert self.adb is not None
        return [self.adb.path] + (["-s", self.adb.serial] if self.adb.serial else [])

    def _pull(self, device_path: str, local: Path, *, force: bool = False) -> bool:
        """`adb exec-out run-as cat` 把设备上的一个文件拉回镜像（写盘照 T6 带重试）。"""
        key = str(local)
        if not force and key in self._pulled and local.is_file():
            return True
        if self.adb is None:
            return False
        if not force:
            miss_at = self._misses.get(device_path)
            if miss_at is not None and time.monotonic() - miss_at < MISS_TTL and not local.is_file():
                return False
        # 目录不是文件：`adb exec-out run-as cat <目录>` 在这台平板上**回退出码 0**，
        # 把 `cat: … No such file or directory` 那行当 stdout 递回来 —— 不挡就会把它
        # 当内容写成一个 88 B 的同名文件，然后 `<镜像>\records` 永远建不成目录（实测）。
        if self._is_dir(device_path):
            return False
        try:
            proc = subprocess.run(self._adb_cmd() + ["exec-out", "run-as", lab.APK_PKG,
                                                     "cat", device_path],
                                  capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self._misses[device_path] = time.monotonic()
            return False
        payload = proc.stdout or b""
        if proc.returncode != 0 or not payload:
            self._misses[device_path] = time.monotonic()
            return False
        head = payload[:200]
        if head.startswith(b"cat: ") or b"No such file or directory" in head \
                or b"Is a directory" in head:
            self._misses[device_path] = time.monotonic()
            return False
        self._misses.pop(device_path, None)
        local.parent.mkdir(parents=True, exist_ok=True)
        part = local.with_name(local.name + ".part")
        part.write_bytes(proc.stdout)
        # 落盘走共享那一条（`core/store.py::replace_with_retry`，评审 R1 · F2）：
        # Windows 上目标可能正被门/杀软读（T6），而「忙等重试」的判据与退避只该有一份 ——
        # 以前这里手抄了一个 5 次退避循环，退避参数改了就得在两个地方各改一遍。
        # 仍然「拉不动就返回 False」：这是路径桥的降级口，不把一次共享冲突升级成异常。
        try:
            store_mod.replace_with_retry(part, local)
        except OSError:
            return False
        self._pulled.add(key)
        return True

    def _is_dir(self, device_path: str) -> bool:
        if device_path in self._kinds:
            return self._kinds[device_path]
        if self.adb is None:
            return False
        out = lab.run_as(self.adb, "sh", "-c",
                         "if [ -d %s ]; then echo dir; else echo no; fi" % device_path)
        kind = "dir" in (out or "")
        self._kinds[device_path] = kind
        return kind

    def _sync_dir(self, device_dir: str, local_dir: Path) -> None:
        """目录里**新出现的**文件各拉一次（`records/*.zip` 靠这条在 30 s 轮询里出现）。"""
        if self.adb is None:
            return
        out = lab.run_as(self.adb, "ls", "-1", device_dir)
        if not out.strip():
            return
        seen = self._synced.setdefault(device_dir, set())
        for name in [line.strip() for line in out.splitlines() if line.strip()]:
            if name in (".", "..", "ls:") or "/" in name:
                continue
            if name in seen and (local_dir / name).exists():
                continue
            if self._pull(device_dir.rstrip("/") + "/" + name, local_dir / name):
                seen.add(name)

    def _sync_files(self, *, force: bool = False) -> None:
        """把 `records/` 与根下 `theme.json` 同步到镜像（限频，`wait_until` 每拍都会调）。"""
        if self.adb is None or not self.device_root:
            return
        now = time.monotonic()
        if not force and now - self._last_sync < SYNC_INTERVAL:
            return
        self._last_sync = now
        root = self.device_root.rstrip("/")
        self._sync_dir(root + "/records", self.mirror / "records")
        # 主题文件小、会变（调色后 180 ms 内落盘）：每次都覆盖拉一遍
        self._pull(root + "/theme.json", self.mirror / "theme.json", force=True)

    # -- 小工具 -----------------------------------------------------
    def _zoom_visible(self) -> Any:
        return self.eval_js(
            "(function(){var c=(window.JJS&&JJS.state&&JJS.state.snap&&JJS.state.snap.chart)||{};"
            "return (c.zoom&&c.zoom.visible!=null)?c.zoom.visible:null;})()")

    def _overlay_open(self) -> bool:
        for ident in ("chart.menu", "note.bubble", "mark.editor.panel", "order.dialog"):
            try:
                if self.visible(ident):
                    return True
            except Exception:                       # noqa: BLE001 — 页面没起时当它没开
                pass
        return False

# -*- coding: utf-8 -*-
"""嵌入形态的判据**自己会不会红**（不需要平板，跑在 `--lane fast`）。

票 07 的两条新入口（`tablet_lab --apk --embedded` / `accept_v0 --device`）只有真平板才跑得起来，
但有三件事**不用设备**就能判，而且正是这一票最容易悄悄做错的三处：

1. 起窗口的命令里**带不带 `-e url`** —— 带了就是 P3a 的调试回路（内核在 PC），
   嵌入形态必须不带；错一个字，整批「自足」证据就变成了「PC 还在旁边」；
2. 嵌入形态等页面时**不能按地址对号**（端口是壳自己挑的，PC 不知道），但**也不能 any_page**
   —— 启动过渡页 `about:blank` 会先出现，抓它等于把「正在启动内核…」那页当成产品页量；
3. 设备上的绝对路径（CSV / 存档包 / theme.json）要映射到 PC 镜像，否则 `accept_v0`
   那句 `Path(raw).is_file()` 永远红 —— 桥要能红：设备路径必须换成本地已存在的文件，
   别人的路径（`/sdcard/…`）一个字节都不许动。

判据只读**拼出来的命令、等待参数、映射结果**这三样，不碰 adb、不碰浏览器。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from analysis import accept_v0
from analysis import device_app
from analysis import tablet_lab as lab

#: 层声明（`docs/05` §4）：不碰内核、不碰浏览器 → 门自己的轻用例，跟 `--lane fast` 一起跑。
pytestmark = pytest.mark.gate


class _FakePage:
    """`cdp.CDP` 的最小替身：`open_window` 只设 `touch_mode`，然后交给调用方。"""

    def __init__(self) -> None:
        self.touch_mode = False
        self.closed = False

    def close(self) -> None:                       # pragma: no cover - 收尾路径
        self.closed = True


class _FakeAdb:
    """只记命令，不连设备。`shell` / `run` 的签名与 `tablet_lab.Adb` 一致。"""

    def __init__(self) -> None:
        self.path = "adb"
        self.serial = "fake:5555"
        self.calls: list[tuple[str, ...]] = []

    def shell(self, command: str, check: bool = True, timeout: float | None = None) -> str:
        self.calls.append(("shell", command))
        return ""

    def run(self, *args: str, check: bool = True, timeout: float | None = None) -> str:
        self.calls.append(("run",) + tuple(args))
        return ""

    def shells(self) -> list[str]:
        return [call[1] for call in self.calls if call[0] == "shell"]


# --------------------------------------------------------------------------- 起窗口

def _patch_open_window(monkeypatch) -> dict:
    """把 adb 之外的三个外部动作换掉：pid / socket / CDP。返回 `wait_target` 的入参。"""
    seen: dict = {}
    monkeypatch.setattr(lab, "app_pid", lambda adb, timeout=10.0: "4321")
    monkeypatch.setattr(lab, "wait_webview_socket",
                        lambda adb, timeout=30.0, pid=None: "webview_devtools_remote_%s" % pid)
    monkeypatch.setattr(lab.cdp_mod, "free_port", lambda: 9001)

    def fake_wait_target(port, url, timeout=30.0, *, any_page=False):
        seen.update({"port": port, "url": url, "any_page": any_page})
        return {"url": "http://127.0.0.1:39001/", "webSocketDebuggerUrl": "ws://fake"}

    monkeypatch.setattr(lab, "wait_target", fake_wait_target)
    monkeypatch.setattr(lab.cdp_mod.CDP, "attach",
                        classmethod(lambda cls, ws, timeout=30: _FakePage()))
    return seen


def test_embedded_start_command_has_no_url_extra():
    """嵌入形态的那一行**不许**带 `-e url`（带了就是 P3a 调试回路，内核还在 PC 上）。"""
    embedded = lab.am_start_command(embedded=True)
    assert embedded == "am start -n %s" % lab.APK_ACT
    assert "-e url" not in embedded
    debug = lab.am_start_command(embedded=False, url="http://127.0.0.1:9866/")
    assert debug == "am start -n %s -e url 'http://127.0.0.1:9866/'" % lab.APK_ACT


def test_open_window_embedded_waits_for_the_local_page_not_the_boot_page(monkeypatch):
    """等页面时按「本机地址」这个前缀认，**不** any_page（`about:blank` 是启动过渡页）。"""
    adb = _FakeAdb()
    seen = _patch_open_window(monkeypatch)
    port, target, page = lab.open_window(adb, "", apk=True, embedded=True)
    assert port == 9001 and target["url"].startswith("http://127.0.0.1:")
    assert page.touch_mode is True
    assert any("am start -n %s" % lab.APK_ACT == line.split("'")[0].strip()
               or line.startswith("am start -n " + lab.APK_ACT) for line in adb.shells())
    assert not any("-e url" in line for line in adb.shells()), adb.shells()
    assert seen["url"] == lab.EMBEDDED_PAGE_PREFIX
    assert seen["any_page"] is False


def test_open_window_debug_loop_still_passes_the_url(monkeypatch):
    """非嵌入那条路一个字节都不动：`-e url` 还在，等的是那个地址。"""
    adb = _FakeAdb()
    seen = _patch_open_window(monkeypatch)
    lab.open_window(adb, "http://127.0.0.1:9866/", apk=True)
    assert any("-e url 'http://127.0.0.1:9866/'" in line for line in adb.shells()), adb.shells()
    assert seen["url"] == "http://127.0.0.1:9866/"


# --------------------------------------------------------------------------- 入口

def test_embedded_requires_apk(capsys):
    assert lab.main(["--embedded"]) == 2
    assert "--embedded 必须配 --apk" in capsys.readouterr().out


def test_embedded_rejects_the_window_ring(capsys):
    """窗口语义属于调试壳，嵌入形态这一票不接（免得同跑的 uiautomator 把 adb 卡死，T11）。"""
    assert lab.main(["--apk", "--embedded", "--window"]) == 2
    assert "--window" in capsys.readouterr().out


def test_embedded_report_does_not_overwrite_the_edge_report():
    got = lab.report_path_for(str(lab.DEVICE_REPORT), embedded=True, window=False, container=False)
    assert Path(got).name == "tablet-device-embedded.json"
    plain = lab.report_path_for(str(lab.DEVICE_REPORT), embedded=False, window=False, container=False)
    assert Path(plain).name == lab.DEVICE_REPORT.name


# --------------------------------------------------------------------------- 两条计时

def test_am_start_total_time_is_parsed_from_the_shell_output():
    """`am start -W` 的 `TotalTime` 是冷启动四个数里的第一个；读错就整条计时是假的。"""
    raw = ("Starting: Intent { cmp=com.juejinshu.shell/.MainActivity }\n"
           "Status: ok\nLaunchState: COLD\nActivity: com.juejinshu.shell/.MainActivity\n"
           "TotalTime: 1234\nWaitTime: 1250\n")
    assert lab._parse_total_time(raw) == 1234
    assert lab._parse_total_time("Status: ok\nTotalTime: 87") == 87
    assert lab._parse_total_time("Warning: Activity not started") is None


def test_median_takes_the_middle_of_three_runs():
    """三遍取中位（不是均值）：一次抖动不该把结论拖走。"""
    assert lab._median([9.0, 5.0, 7.0]) == 7.0
    assert lab._median([1.0, 4.0]) == 2.5
    assert lab._median([3]) == 3.0


# --------------------------------------------------------------------------- 路径桥

DEVICE_ROOT = "/data/user/0/com.juejinshu.shell/files/jjs-root"


def _adapter(tmp_path: Path) -> device_app.DeviceApp:
    app = device_app.DeviceApp(adb=None, mirror_root=tmp_path)
    app.device_root = DEVICE_ROOT
    return app


def test_device_path_in_a_toast_is_mapped_to_a_local_file(tmp_path):
    """`已导出：<设备路径>` → 本地镜像里真的有一份（`Path(raw).is_file()` 才会绿）。"""
    app = _adapter(tmp_path)

    def fake_pull(device_path: str, local: Path) -> bool:
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_text("序号,代码\n1,sh000001\n", encoding="utf-8")
        return True

    app._pull = fake_pull                                  # type: ignore[assignment]
    device_file = DEVICE_ROOT + "/exports/交易记录-1.csv"
    out = app._map_text("已导出：" + device_file)
    local = tmp_path / "exports" / "交易记录-1.csv"
    assert out == "已导出：" + str(local)
    assert local.is_file()


def test_paths_outside_the_device_root_are_left_alone(tmp_path):
    app = _adapter(tmp_path)
    app._pull = lambda device_path, local: pytest.fail("不该去拉别人的路径：%s" % device_path)
    left = "/sdcard/Download/x.csv"
    assert app._map_text(left) == left
    assert app._map_paths({"a": [left, "纯文本"]}) == {"a": [left, "纯文本"]}


def test_snapshot_dicts_are_mapped_recursively(tmp_path):
    app = _adapter(tmp_path)

    def fake_pull(device_path: str, local: Path) -> bool:
        if device_path.endswith("/records"):
            return False                                   # 目录不是文件：拉失败才是对的
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_text("{}", encoding="utf-8")
        return True

    app._pull = fake_pull                                  # type: ignore[assignment]
    app._is_dir = lambda device_path: device_path.endswith("/records")   # type: ignore[assignment]
    app._sync_dir = lambda device_dir, local_dir: local_dir.mkdir(parents=True, exist_ok=True)  # type: ignore[assignment]
    got = app._map_paths({"settlement": {"csv_path": DEVICE_ROOT + "/exports/a.csv"},
                          "home": {"records_dir": DEVICE_ROOT + "/records"}})
    assert got["settlement"]["csv_path"] == str(tmp_path / "exports" / "a.csv")
    assert got["home"]["records_dir"] == str(tmp_path / "records")
    assert (tmp_path / "records").is_dir()


# --------------------------------------------------------------------------- accept_v0 驱动

def test_accept_v0_device_driver_has_the_same_surface(tmp_path):
    app = accept_v0.build_driver(root=tmp_path, resource_lib=None, seed=7, keep=False,
                                 device={"adb": _FakeAdb(), "serial": "x:5555"})
    assert isinstance(app, device_app.DeviceApp)
    for name in ("click", "fill", "eval_js", "shot", "wait_until", "snapshot", "right_click"):
        assert callable(getattr(app, name)), name
    assert Path(app._root) == tmp_path


def test_device_driver_right_click_is_a_long_press_on_touch(tmp_path):
    """触摸屏上没有右键：同一步走 P2 的长按（`journey.run_step` 用的是同一条分流）。"""
    app = _adapter(tmp_path)
    calls: list[tuple] = []

    class FakePage:
        touch_mode = True

        def aim(self, selector, timeout=5.0, hit=True):
            calls.append(("aim", selector))
            return (10.0, 20.0)

        def touch_long_press(self, x, y, ms=700):
            calls.append(("long", x, y, ms))

        def eval_js(self, expression):
            return True

        def _hold(self, flag):
            calls.append(("hold", flag))

    app.cdp = FakePage()                                   # type: ignore[assignment]
    app.right_click("chart.canvas")
    assert ("long", 10.0, 20.0, 700) in calls
    assert not any(call[0] == "mouse" for call in calls)


# --------------------------------------------------------------------------- 落盘（评审 R1 · F2）

def _fake_adb_subprocess(payload: bytes):
    """`_pull` 只碰 `subprocess.run` 一处：换成一个「设备上就是这段字节」的假进程。"""
    import subprocess
    import types

    class _Proc:
        returncode = 0
        stdout = payload

    return types.SimpleNamespace(run=lambda *a, **k: _Proc(),
                                 TimeoutExpired=subprocess.TimeoutExpired)


def test_pull_writes_the_mirror_through_the_shared_replace(tmp_path, monkeypatch):
    """镜像落盘走 `core/store.replace_with_retry`，不在这里手抄退避循环（评审 R1 · F2）。

    判据不是「文件落地了」（手抄的循环也落地），而是**那次 `os.replace` 由共享函数发出** ——
    `AGENTS.md` T6 的忙等判据（哪些 `winerror` 算共享冲突、退避多久、试几次）只有一份，
    `core/store.py` 的 docstring 写着「落盘逻辑只有这一处，别在调用点手抄一份重试循环」。

    红的样子（修前）：`analysis/device_app.py` 自己 `for attempt in range(5)` + `os.replace`，
    spy 一次都不会被叫到。
    """
    payload = "序号,代码\n1,sh000001\n".encode("utf-8")
    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    monkeypatch.setattr(device_app, "subprocess", _fake_adb_subprocess(payload))
    seen: list[tuple[str, str]] = []

    def spy(tmp_file, target, tries=6):
        seen.append((Path(tmp_file).name, str(target)))
        os.replace(tmp_file, target)          # 真落盘：断言不建立在「其实没写」的假绿上

    monkeypatch.setattr(device_app.store_mod, "replace_with_retry", spy)
    local = tmp_path / "mirror" / "records" / "history.ini"
    assert app._pull(DEVICE_ROOT + "/records/history.ini", local) is True
    assert seen == [("history.ini.part", str(local))], "镜像不是走共享那一条落的盘"
    assert local.read_bytes() == payload


def test_pull_reports_false_when_the_target_stays_busy(tmp_path, monkeypatch):
    """共享函数重试仍失败 → `_pull` 返回 False（路径桥的降级口），不把一次共享冲突升级成异常。"""
    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    monkeypatch.setattr(device_app, "subprocess", _fake_adb_subprocess(b"x"))

    def busy(tmp_file, target, tries=6):
        raise PermissionError(13, "拒绝访问", str(target))

    monkeypatch.setattr(device_app.store_mod, "replace_with_retry", busy)
    local = tmp_path / "mirror" / "records" / "history.ini"
    assert app._pull(DEVICE_ROOT + "/records/history.ini", local) is False
    assert not local.exists()

# --------------------------------------------------------------------------- 真机三处坑（2026-11-30 首次上平板）

def test_alive_checks_the_shell_pid_not_a_pc_kernel_process(tmp_path, monkeypatch):
    """`alive()` 判的是**设备上的壳**，不是 PC 上的内核子进程。

    红的样子（修前）：`DeviceApp` 继承 `uiapp.App.alive()`，它读 `self._proc is not None` ——
    嵌入形态根本没有那个进程，于是恒 `False`；`journey._dead_reason` 把每一次真失败都写成
    「内核进程已经退出」（2026-11-30 首次真机旅程的误判就是这么来的）。
    """
    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    app.port = 1234
    monkeypatch.setattr(lab, "app_pid", lambda adb, timeout=10.0: "4321")
    monkeypatch.setattr(device_app.DeviceApp, "health", lambda self: {"ok": True})
    assert app.alive() is True

    monkeypatch.setattr(lab, "app_pid", lambda adb, timeout=10.0: "")
    assert app.alive() is False, "壳的 pid 没了还报活着"

    app.port = 0
    assert app.alive() is False, "没有转发的内核端口就不算活着"


def test_shot_uses_the_device_screencap_instead_of_waiting_on_cdp(tmp_path, monkeypatch):
    """截图走设备侧 `screencap -p`（实测 0.2 s），不写 CDP `Page.captureScreenshot`。

    红的样子（修前）：继承 `App.shot()` → `cdp.screenshot()`，一张 3408×2272 的 PNG 走
    adb 转发的 websocket 要 **90 s**（首次真机旅程第 9 步就是这么超时的），还把 keepalive 拖断。
    """
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    monkeypatch.setattr(device_app, "subprocess", _fake_adb_subprocess(png))
    monkeypatch.setattr(device_app.uiapp.App, "shot",
                        lambda self, name: pytest.fail("截图不该走 CDP 那条"))

    path = app.shot("probe-1")
    assert path == tmp_path / "mirror" / "screenshots" / "probe-1.png"
    assert path.read_bytes() == png


def test_a_non_png_screencap_falls_back_to_cdp(tmp_path, monkeypatch):
    """拿不到 PNG（厂商 ROM 把它改了口径）就退回 CDP —— 截图只留证，不许把一步判红。"""
    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    monkeypatch.setattr(device_app, "subprocess", _fake_adb_subprocess(b"not a png"))
    called: list[str] = []
    monkeypatch.setattr(device_app.uiapp.App, "shot",
                        lambda self, name: called.append(name) or tmp_path / "fallback.png")
    assert app.shot("probe-2") == tmp_path / "fallback.png"
    assert called == ["probe-2"]


def test_the_screen_is_pinned_before_the_shell_starts(tmp_path, monkeypatch):
    """钉屏必须在 `am start` **之前**：这台平板唤醒后 8 s 就 Dozing，屏幕一灭 renderer 就不 ack。

    判据是**运行时行为**（`docs/agents/review-checklist.md` §6：源码文本不进红绿）：造一个只记
    命令的假 adb，真跑一遍 `DeviceApp.start()`，用**它下发的 adb 命令序列**回答两件事 ——
    「钉屏那一段在不在」与「它是不是整段都在 `am start` 之前」。改名、抽函数、加注释都不再影响它。

    红的样子（两种都实测过）：
    * `start()` 里那两行对调（先 `am start` 再钉屏）→ 「钉屏的命令跑到起壳之后了」；
    * 钉屏整段删掉 → 「start() 根本没调 pin_awake」。

    为什么非钉不可：2026-11-30 首次真机旅程前 3 步绿、第 4 步 90 s 超时、截图 90 s
    （屏幕一灭 WebView renderer 不再 ack 触摸，CDP keepalive 也断）。
    """
    adb = _FakeAdb()
    marks: dict[str, int] = {}
    real_pin = lab.pin_awake

    def spy_pin(a, report):
        """记下钉屏这一段在命令流里的起止，其余照跑真实现（不另造一个假 `pin_awake`）。"""
        marks["pin_at"] = len(a.calls)
        try:
            return real_pin(a, report)
        finally:
            marks["pin_end"] = len(a.calls)

    monkeypatch.setattr(lab, "pin_awake", spy_pin)
    # `fast` 车道的守卫不许构造 `uiapp.App`（`docs/05` §4），而这条判据要跑的正是 `start()` 的顺序：
    # 把「起宿主」与「接管 CDP」这两件与顺序无关的事换成空操作，顺序逻辑本身一个字不改。
    monkeypatch.setattr(device_app.uiapp.App, "__init__", lambda self, **kwargs: None)
    monkeypatch.setattr(device_app.DeviceApp, "_attach", lambda self: None)
    monkeypatch.setattr(device_app.time, "sleep", lambda seconds: None)   # 0.4 s + 钉屏那 0.6 s

    app = device_app.DeviceApp(adb=adb, mirror_root=tmp_path / "mirror")
    app.start()

    commands = adb.shells()
    launches = [index for index, line in enumerate(commands) if line.startswith("am start")]
    assert len(launches) == 1, "start() 应该只起一次壳：%r" % (commands,)
    assert "pin_at" in marks, "start() 根本没调 pin_awake（钉屏被删了？）"
    assert marks["pin_end"] > marks["pin_at"], "pin_awake 一条 adb 命令都没下发"
    assert marks["pin_end"] <= launches[0], (
        "钉屏的命令跑到起壳之后了（`am start` 是第 %d 条）：%r" % (launches[0], commands))
    assert any("stayon true" in line for line in commands[:launches[0]]), (
        "起壳之前没把屏幕钉住（`svc power stayon true` 不在 `am start` 前面）：%r" % (commands,))
    # 钉屏的现场要留给收尾（`_teardown` 拿 `_awake_prev` 调 `unpin_awake` 原样还回去）
    assert app._awake_prev is not None, "钉屏现场没留给收尾：屏幕会一直开着"


def test_a_pin_failure_is_not_silently_swallowed(tmp_path, monkeypatch):
    """钉屏那一步炸了，`start()` 就必须在起壳之前炸掉 —— 不许「屏幕没钉住但照样开跑」。

    红的样子（修前）：`pin_awake` 的异常被 `try/except` 吞掉，然后照样 `am start`：
    一趟 90 s 后挂在第 4 步，现场只剩「renderer 不 ack」，没人知道是钉屏没成功。
    """
    adb = _FakeAdb()

    def boom(a, report):
        raise lab.EnvError("这台机器不认 `dumpsys battery set ac 1`")

    monkeypatch.setattr(lab, "pin_awake", boom)
    monkeypatch.setattr(device_app.uiapp.App, "__init__", lambda self, **kwargs: None)
    monkeypatch.setattr(device_app.DeviceApp, "_attach", lambda self: None)
    monkeypatch.setattr(device_app.time, "sleep", lambda seconds: None)

    app = device_app.DeviceApp(adb=adb, mirror_root=tmp_path / "mirror")
    with pytest.raises(lab.EnvError):
        app.start()
    assert not any(line.startswith("am start") for line in adb.shells()), (
        "钉屏失败还是把壳起起来了：%r" % (adb.shells(),))


def test_pull_refuses_a_directory_path(tmp_path, monkeypatch):
    """目录不走 `_pull`：这台平板上 `exec-out run-as cat <目录>` 回**退出码 0** + 一行报错文本。

    红的样子（修前）：那行 `cat: … No such file or directory` 被当内容写成 88 B 的同名文件，
    于是 `<镜像>\records` 是个文件，后面 `mkdir(exist_ok=True)` 抛 `FileExistsError`
    （2026-11-30 真机首次旅程第 14 步）。
    """
    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    monkeypatch.setattr(lab, "run_as", lambda adb, *a, **k: "dir")     # `_is_dir` 说它是目录
    called: list[tuple] = []
    monkeypatch.setattr(device_app, "subprocess",
                        _fake_adb_subprocess(b"cat: x: No such file or directory\n"))
    local = tmp_path / "mirror" / "records"
    assert app._pull(DEVICE_ROOT + "/records", local) is False
    assert not local.exists(), "目录被当文件写出来了"


def test_pull_rejects_cat_error_text_as_content(tmp_path, monkeypatch):
    """退出码 0 但内容是 `cat:` 的报错 → 当「没有这个文件」，不落盘。"""
    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    monkeypatch.setattr(lab, "run_as", lambda adb, *a, **k: "no")
    monkeypatch.setattr(device_app, "subprocess",
                        _fake_adb_subprocess(b"cat: /x/records: No such file or directory\n"))
    local = tmp_path / "mirror" / "records"
    assert app._pull(DEVICE_ROOT + "/records", local) is False
    assert not local.exists()


def test_a_stale_file_at_a_directory_path_is_replaced(tmp_path, monkeypatch):
    """镜像上 `records` 是个过期文件（早期 `_pull` 写坏的）→ 换成目录并同步。"""
    mirror = tmp_path / "mirror"
    mirror.mkdir(parents=True)
    stale = mirror / "records"
    stale.write_bytes(b"cat: stale error text")
    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=mirror)
    app.device_root = DEVICE_ROOT
    monkeypatch.setattr(lab, "run_as", lambda adb, *a, **k: "dir")
    out = app._map_one(DEVICE_ROOT + "/records")
    assert Path(out) == stale
    assert Path(out).is_dir(), "过期文件没被换成目录"

def test_fill_sets_the_value_and_fires_input_events(tmp_path, monkeypatch):
    """`fill` 在设备上走「设值 + input/change」，不走没有 IME 会话的 `insertText`。

    红的样子（修前）：继承 `uiapp.fill` → `press("a", modifiers=2)` + `insertText`；
    WebView 没 IME 时静默丢字（2026-11-30 实测：跨度框打 396 没落地，摘要仍是默认 400，
    `accept_v0` 的 `start.span` 与后面 32 步连锁红）。
    """
    class _Page(_FakePage):
        def __init__(self):
            self.scripts: list[str] = []

        def settle(self, selector, timeout=8.0):
            return True

        def eval_js(self, expr):
            self.scripts.append(expr)
            return "ok"

    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    page = _Page()
    app.cdp = page
    app.fill("train.span.input", "396")
    joined = "\n".join(page.scripts)
    assert "el.value=" in joined and "396" in joined, "没把值写进框里"
    assert "new Event('input'" in joined, "没派发 input 事件（界面不会重算跨度）"
    assert "insertText" not in joined, "还在走 IME 那条路"


def test_click_falls_back_to_an_element_click_when_the_hit_layer_blocks(tmp_path, monkeypatch):
    """命中层被浮层挡住时用元素 click 兜一次（抽屉留在屏上那种，1-3 次实测都撞）。

    红的样子（修前）：`archive.delete` 之后 `archive.close` 没送达 → 抽屉还在 →
    下一步 `nav.settings` 报「点在别的东西上（上是 drawer）」→ `settings.four` 红、后续连锁。
    """
    class _Page(_FakePage):
        def __init__(self):
            self.scripts: list[str] = []

        def settle(self, selector, timeout=8.0):
            return True

        def eval_js(self, expr):
            self.scripts.append(expr)
            return "ok"

    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    app.cdp = _Page()

    def blocked(self, data_id, timeout=5.0):
        raise device_app.cdp_mod.CDPError("点在别的东西上：%r（上是 drawer）" % data_id)

    monkeypatch.setattr(device_app.uiapp.App, "click", blocked)
    app.click("nav.settings")
    assert any("el.click()" in s for s in app.cdp.scripts), "没走元素 click 兜底"
    assert app.input_fallbacks and app.input_fallbacks[-1].startswith("click(nav.settings)→js")



def test_click_does_not_swallow_a_real_cdp_error(tmp_path, monkeypatch):
    """只有「命中层被挡住」才兜底；元素真不在 / 驱动坏了一律往上抛（别把真红吞成绿）。"""
    class _Page(_FakePage):
        def settle(self, selector, timeout=8.0):
            return True

        def eval_js(self, expr):
            return "ok"

    app = device_app.DeviceApp(adb=_FakeAdb(), mirror_root=tmp_path / "mirror")
    app.cdp = _Page()

    def broken(self, data_id, timeout=5.0):
        raise device_app.cdp_mod.CDPError("浏览器连接断了（no close frame）")

    monkeypatch.setattr(device_app.uiapp.App, "click", broken)
    with pytest.raises(device_app.cdp_mod.CDPError):
        app.click("nav.settings")
    assert not any("nav.settings" in item for item in app.input_fallbacks)

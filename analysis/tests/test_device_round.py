# -*- coding: utf-8 -*-
"""「干净一局」与报告命名的判据（不需要平板，跑在 `--lane fast`）。

2026-11-30 那一批白跑了两次，两次都**不是产品红**：

1. `first_run` 卡在 `home.stat.sessions = '8 局'` —— 设备上的 `jjs-root` 是持久的（覆盖安装不清
   存档，这正是它要的），上一次跑的存档还在；
2. `accept_v0` 的 `chart.daily` 卡在主指标是 `SAR` —— 同一份根里的 `config.json` 还是旧的。

两次的报错都只说读数，不说「先清设备」。所以这一票把「这是本趟旅程的第一局」落到驱动里，
并且**清没清干净由回读说**（`rm` 说成功不算数：`run-as` 在非 debug 包上被拒时输出空、退出码照旧）。

另外，`tablet_journey` 的缺省报告名原来只按 `--mode` 起：先跑 `drawings_touch` 再跑 `first_run`
就把画线那份**覆盖**掉了，白丢一次证据。现在聚合那份（入库的证据，名字不许改）之外，每条旅程
各落一份 `-<旅程>.json`。

判据只读三样东西：**拼出来的命令**、**回读的解析结果**、**落盘的文件名与内容**。不碰 adb、
不碰浏览器、不起内核 —— 真机那两次连跑由集成方在本批收口时统一取证（这里只保证代码路径可判）。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import shlex
from pathlib import Path

import pytest

from analysis import device_app
from analysis import tablet_journey
from analysis import tablet_lab as lab

#: 层声明（`docs/05` §4）：拼命令 + 解析 + 文件名，纯逻辑 → 跟 `--lane fast` 一起跑。
pytestmark = pytest.mark.gate

#: 清完之后**干净**的回读（真机上的原样：keys 一行一个 `名=值`）。
CLEAN_OUT = "root=1\nrecords=0\nconfig.json=0\ntheme.json=0\nannotations.json=0\n"
#: 两次白跑里那次 `first_run` 的现场（8 局存档 + 旧 config）。
DIRTY_OUT = "root=1\nrecords=8\nconfig.json=1\ntheme.json=0\nannotations.json=1\n"


class _FakeAdb:
    """只记命令、只回答**给定的回读**。签名与 `tablet_lab.Adb` 一致（驱动只用到 shell）。"""

    def __init__(self, readback: str = CLEAN_OUT) -> None:
        self.path = "adb"
        self.serial = "fake:5555"
        self.readback = readback
        self.calls: list[tuple[str, ...]] = []

    def shell(self, command: str, check: bool = True, timeout: float | None = None) -> str:
        self.calls.append(("shell", command))
        return self.readback if "echo root=" in command else ""

    def run(self, *args: str, check: bool = True, timeout: float | None = None) -> str:
        self.calls.append(("run",) + tuple(args))
        return ""

    def shells(self) -> list[str]:
        return [call[1] for call in self.calls if call[0] == "shell"]


def _adapter(tmp_path: Path, adb: _FakeAdb, *, keep: bool = False) -> device_app.DeviceApp:
    """惰性构造（不碰 adb、不起壳）：判据只走 `_clean_round()` 那一条。"""
    return device_app.DeviceApp(adb=adb, mirror_root=tmp_path / "mirror", keep=keep)


# --------------------------------------------------------------------------- 清场命令

def test_the_clear_command_only_touches_the_four_targets():
    """清场只动 `records/` 的内容与三个文件：**整棵 `files/jjs-root` 一个字节都不动**。

    红的样子（想当然的写法）：`rm -rf files/jjs-root` —— 顺手把内核日志、`boot.json`、
    数据包的引用一起删了，下一次读报告的现场就没了。
    """
    clear = shlex.split(device_app.clean_commands()[0])
    assert clear[:3] == ["run-as", lab.APK_PKG, "sh"] and clear[3] == "-c"
    script = clear[4]
    targets = [hit.split()[2] for hit in
               (part for part in script.split(";") if part.strip().startswith("rm -rf"))]
    assert targets == ["%s/%s" % (device_app.CLEAN_ROOT, device_app.CLEAN_RECORDS)], script
    assert "%s/%s" % (device_app.CLEAN_ROOT, device_app.CLEAN_RECORDS) in script
    assert "mkdir -p" in script, "records 目录要留着（首页与存档抽屉都按「目录在」读）"
    for name in device_app.CLEAN_FILES:
        assert "%s/%s" % (device_app.CLEAN_ROOT, name) in script, name


def test_clearing_is_one_command_then_a_readback():
    """两条：先清、再回读。回读不是可选项 —— `rm` 说成功不算数（`run-as` 被拒时也回 0）。"""
    commands = device_app.clean_commands()
    assert len(commands) == 2
    assert "rm -rf" in commands[0] and "echo root=" not in commands[0]
    assert "echo root=" in commands[1] and "rm -rf" not in commands[1]


def test_the_command_line_in_the_error_is_what_the_driver_sends():
    """报错里给的那一行 = 驱动真发出去的那一条（复制出来跑的就是它，不是另写一版）。"""
    line = device_app.clean_command_line()
    assert line.startswith("adb shell ")
    assert line[len("adb shell "):] == device_app.clean_commands()[0]


def test_a_clean_readback_sends_nothing_else_and_records_the_state(tmp_path):
    adb = _FakeAdb(CLEAN_OUT)
    readout = device_app.clean_round(adb)
    assert [command for command in adb.shells()] == device_app.clean_commands()
    assert readout["ok"] is True and readout["failures"] == []
    assert readout["state"]["records"] == 0


# --------------------------------------------------------------------------- keep：不清

def test_keep_writes_a_skip_note_and_touches_nothing(tmp_path):
    """`--keep` 是「留着现场排障」，不是「复用上一次的脏状态」：不清，但要说出来。"""
    adb = _FakeAdb(DIRTY_OUT)
    app = _adapter(tmp_path, adb, keep=True)
    app._clean_round()
    assert adb.shells() == [], "`--keep` 还去发了清场命令"
    assert app.prep["clean"]["status"] == "skipped"
    assert any(note == "clean=skipped(keep)" for note in app.notes), app.notes


def test_the_clean_round_happens_once_per_app(tmp_path):
    """一局只清一次：`restart_kernel()` 会再走一遍 `start()`，那一步是「存档续训」要的。"""
    adb = _FakeAdb(CLEAN_OUT)
    app = _adapter(tmp_path, adb)
    app._clean_round()
    app._clean_round()
    app._clean_round()
    assert adb.shells() == device_app.clean_commands()


# --------------------------------------------------------------------------- 清不掉不静默

def test_a_dirty_readback_is_an_env_error_that_names_the_fix(tmp_path):
    """清不掉 → `EnvError`（退出 2，不是产品红），并且**指名「先清设备」+ 给出命令**。

    红的样子（2026-11-30 的两次白跑）：报的是 `home.stat.sessions 实际 8 局` /
    `主指标是 SAR` —— 读起来像产品缺陷，而真正要做的只是清一次设备。
    """
    app = _adapter(tmp_path, _FakeAdb(DIRTY_OUT))
    with pytest.raises(lab.EnvError) as caught:
        app._clean_round()
    message = str(caught.value)
    assert "先清设备" in message
    assert device_app.clean_command_line() in message
    assert "还有 8 个文件" in message and "config.json" in message
    # 报告里也要留一条（`accept_v0` 把 `app.notes` 抄进 `driver.notes`）
    assert any(note.startswith("clean=dirty(") for note in app.notes), app.notes


def test_an_unreadable_readback_is_recorded_not_guessed(tmp_path):
    """`run-as` 被拒时输出是空的：那是「读不到」，**不许**当「干净」放过，也不许当「脏」拦路。

    红的样子（两种都算错）：
    * 当干净 → 「我清了」变成一句没人验过的话（这一票要治的就是它）；
    * 当脏 → 一条**没证明过**的前提把整趟设备跑判成环境不合格（`run-as` 在非 debug 包上必被拒，
      而设备环本来就要 debug 包，所以这种失败最容易是「读法不对」而不是「设备脏了」）。
    """
    adb = _FakeAdb("")
    app = _adapter(tmp_path, adb)
    app._clean_round()                       # 不抛：读不到 ≠ 脏
    assert device_app.clean_command_line()  # 命令仍是那一条（报错/手工复现时用）
    assert app.notes and app.notes[-1].startswith("clean=unreadable("), app.notes
    assert app.prep["clean"]["fatal"] is False
    assert "run-as" in app.notes[-1]


def test_only_a_proven_dirty_readback_is_fatal():
    """「证明脏」与「读不到」两档：只有前者算 `fatal`（`_clean_round` 只有它抛 `EnvError`）。"""
    assert device_app.clean_dirty(device_app.clean_state(DIRTY_OUT)) is True
    assert device_app.clean_dirty(device_app.clean_state(CLEAN_OUT)) is False
    assert device_app.clean_dirty(device_app.clean_state("")) is False          # 读不到
    partial = device_app.clean_state("root=1\nrecords=0\ntheme.json=0\n")       # 少一行
    assert device_app.clean_dirty(partial) is False, "少一行就拦路：那是没读到，不是脏"


def test_records_that_is_a_file_is_dirty(tmp_path):
    """`records` 是个同名文件（早期 `_pull` 写坏过）→ 也算脏：目录不建回来，存档永远落不下去。"""
    state = device_app.clean_state("root=1\nrecords=-1\nconfig.json=0\ntheme.json=0\n"
                                   "annotations.json=0\n")
    assert device_app.clean_failures(state) == [
        "`files/jjs-root/records` 不是目录（镜像侧同名文件那个坑，`_pull` 的注释里有）"]


def test_a_device_without_the_root_is_a_first_round_not_a_failure():
    """设备上还没有 `files/jjs-root`：这一趟本来就是第一局。**不静默**——读数里写清楚。"""
    readout = {"state": device_app.clean_state("root=0\nrecords=0\nconfig.json=0\n"
                                               "theme.json=0\nannotations.json=0\n"),
               "failures": [], "status": "ok"}
    assert device_app.clean_failures(readout["state"]) == []
    note = device_app.clean_note(readout)
    assert note.startswith("clean=ok(") and "还没有" in note


def test_the_readback_never_guesses_when_a_line_is_missing():
    """少一行就是「读不到」（`None`），不是「干净」：宁可报环境不合格，也不报一句没验过的绿。"""
    partial = device_app.clean_state("root=1\nrecords=0\ntheme.json=0\n")
    assert partial["files"]["config.json"] is None
    assert "读不到 `files/jjs-root/config.json` 在不在" in device_app.clean_failures(partial)
    assert device_app.clean_state("")["records"] is None


# --------------------------------------------------------------------------- 报告命名

def test_each_journey_gets_its_own_report_and_the_aggregate_stays():
    """两条旅程 → 聚合一份 + 每条一份：**互不覆盖**，聚合那份的名字一个字节都没改。"""
    paths = tablet_journey.report_paths(mode="device", embedded=True,
                                        journeys=["first_run", "drawings_touch"])
    names = [path.name for path, _members in paths]
    assert names == ["tablet-journey-embedded.json",
                     "tablet-journey-embedded-first_run.json",
                     "tablet-journey-embedded-drawings_touch.json"], names
    assert len(set(names)) == len(names), "有两份撞名：会互相覆盖"
    assert paths[0][1] == ("first_run", "drawings_touch")
    assert paths[1][1] == ("first_run",) and paths[2][1] == ("drawings_touch",)


def test_the_committed_report_names_are_not_renamed():
    """入库的那两份（`tablet-journey-<mode>.json` / `-embedded.json`）名字不许改：证据链对不上。"""
    assert tablet_journey.aggregate_name("sim") == "tablet-journey-sim.json"
    assert tablet_journey.aggregate_name("device") == "tablet-journey-device.json"
    assert tablet_journey.aggregate_name("device", embedded=True) == "tablet-journey-embedded.json"


def test_running_one_journey_does_not_take_the_other_one_away():
    """先跑画线、再跑首跑：聚合那份被后一次覆盖（它装的是「最近一趟」），
    但**每条旅程那份留住了** —— 2026-11-30 丢的就是画线这一份。"""
    first = tablet_journey.report_paths(mode="device", embedded=True, journeys=["drawings_touch"])
    second = tablet_journey.report_paths(mode="device", embedded=True, journeys=["first_run"])
    assert first[0][0].name == second[0][0].name == "tablet-journey-embedded.json"
    assert first[1][0].name == "tablet-journey-embedded-drawings_touch.json"
    assert second[1][0].name == "tablet-journey-embedded-first_run.json"
    assert first[1][0] != second[1][0]


def test_an_explicit_json_writes_only_that_file():
    """显式给了 `--json` 就只按它落：调用方点名的落点，不替它猜（gate 的 780 那一步就靠这条）。"""
    paths = tablet_journey.report_paths(mode="sim", embedded=False,
                                        journeys=["drawings_touch"],
                                        explicit="analysis/reports/tablet-journey-780.json")
    assert [path for path, _members in paths] == [Path("analysis/reports/tablet-journey-780.json")]


def _fake_result(name: str) -> dict:
    """`run_one` 的最小形状（main 只读这几个键）。"""
    return {"name": name, "title": "", "mode": "sim", "ok": True, "blocked": None,
            "steps": [{"n": 1, "op": "wait_screen", "status": "pass", "detail": "绿",
                       "ms": 1, "target": "home"}],
            "geometry": [], "clicks": 1, "seconds": 0.1, "steps_total": 1,
            "findings": {"total": 0, "high": []}, "geometry_failures": []}


def test_main_writes_the_aggregate_plus_one_file_per_journey(tmp_path, monkeypatch):
    """`main()` 真去落几次盘：聚合一份装两条、每条旅程各一份装一条，退出码和原来一样。"""
    monkeypatch.setattr(tablet_journey, "REPORT_DEFAULT", tmp_path / "tablet-journey.json")
    monkeypatch.setattr(tablet_journey, "run_one",
                        lambda spec, **_kw: _fake_result(spec["name"]))
    code = tablet_journey.main(["--mode", "sim", "--only", "first_run,drawings_touch"])
    assert code == 0
    written = sorted(path.name for path in tmp_path.glob("tablet-journey*.json"))
    assert written == ["tablet-journey-sim-drawings_touch.json",
                       "tablet-journey-sim-first_run.json",
                       "tablet-journey-sim.json"], written
    aggregate = json.loads((tmp_path / "tablet-journey-sim.json").read_text(encoding="utf-8"))
    # 顺序跟 `load_specs()`（文件名序），不跟命令行里写的顺序 —— 这一条钉的是「两条都在」
    assert sorted(row["name"] for row in aggregate["journeys"]) == ["drawings_touch", "first_run"]
    assert aggregate["verdict"] == "pass" and aggregate["mode"] == "sim"
    single = json.loads((tmp_path / "tablet-journey-sim-drawings_touch.json")
                        .read_text(encoding="utf-8"))
    assert [row["name"] for row in single["journeys"]] == ["drawings_touch"]


# --------------------------------------------------------------------------- 环境不合格说得出

def test_a_blocked_clean_is_printed_in_the_journey_output(tmp_path, monkeypatch, capsys):
    """驱动报的环境不合格（比如「先清设备」）要**印在屏幕上**，不是只写进 JSON。

    红的样子（改前）：`run_one` 只把 `str(exc)` 塞进 `result["env"]`，屏幕上只有一行「环境不合格」，
    人还得去翻报告才知道要敲什么命令。
    """
    @contextlib.contextmanager
    def _blocked(*_args, **_kwargs):
        raise lab.EnvError(device_app.clean_message(["`files/jjs-root/records` 里还有 8 个文件"]))
        yield                                        # pragma: no cover - 这里永远不会到

    monkeypatch.setattr(tablet_journey, "_open_embedded", _blocked)
    args = argparse.Namespace(embedded=True, keep=False, adb=None, serial=None, tmp=None)
    spec = {"name": "first_run", "title": "首跑", "steps": [], "seed": 42}
    result = tablet_journey.run_one(spec, mode="device", lib=None, seed=42, args=args)
    assert result["ok"] is False and result["env"]
    out = capsys.readouterr().out
    assert "[环境]" in out and "先清设备" in out, out
    assert device_app.clean_command_line() in out


def test_the_device_readout_reaches_the_journey_report():
    """设备侧的 `notes` 要进旅程报告（票 06 补口）。

    2026-12-01 真机两连跑卡在 `first_run` 第 27 步，第一件要回答的事是「这一趟清没清」——
    读数原来只在 `DeviceApp` 对象上，报告里没有，只能回头翻代码。
    `uiapp.App`（sim / 调试壳）没有 `notes`：那时报告形状不许变。
    """
    class _Fake:
        def __init__(self, notes):
            if notes is not None:
                self.notes = notes

    assert tablet_journey.driver_notes(_Fake(["clean=ok(records 空；config.json 不在)"])) == {
        "notes": ["clean=ok(records 空；config.json 不在)"]}
    assert tablet_journey.driver_notes(_Fake([])) == {}
    assert tablet_journey.driver_notes(_Fake(None)) == {}
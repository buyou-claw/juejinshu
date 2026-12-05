# -*- coding: utf-8 -*-
"""票 01 · 资源库「施工中」标记：**一份跨树共享的状态**，门撞上就退 2。

判据（票面）：

* 标记落在机器级状态目录（`%LOCALAPPDATA%\\juejinshu\\build\\`，`$JJS_BUILD_STATE` 可覆盖），
  **按解析出来的资源库绝对路径做 key** —— 所以同一个库不管从哪棵树碰，看到的是同一份标记；
* 标记**不写**进资源库（那是 7 GB 只读数据区，写进去等于把库弄脏），也不写进 v1 的工作树；
* 三条过期判据（pid 不在 / 心跳停了 / 起始时间超硬上限）任一成立就不再阻止；
* 谁写：真正会改库的工具（`rebuild_lib` / `factor_build`）；只读的（`scan_lib` / `pack_build`）不写。

这份文件只压 `analysis.build_marker` 这一层（纯逻辑 + 文件系统，毫秒级）；两条车道撞上
标记的端到端读数在 `test_build_marker_lanes.py`，工具侧的接线的在 `test_build_marker_tools.py`。

**每条用例都把 `$JJS_BUILD_STATE` 指到 `tmp_path`**（autouse 夹具）：并行期还有别的树在跑门，
在真状态目录里留一份生效中的标记，那两棵树会当场全红 —— 这正是这张票要治的病，不能自己得。
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from analysis import build_marker as bm

pytestmark = pytest.mark.gate


@pytest.fixture(autouse=True)
def state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每条用例一个隔离的状态目录；返回它，要断言落点的用例直接要这个夹具。"""
    state = tmp_path / "state"
    monkeypatch.setenv(bm.STATE_ENV, str(state))
    return state


@pytest.fixture()
def lib(tmp_path: Path) -> Path:
    """一个「库」目录 —— 只有目录本身，标记层不读库里的任何东西。"""
    path = tmp_path / "resource_lib"
    path.mkdir()
    return path


# --------------------------------------------------------------- 落点：机器级、按库分 key

def test_state_dir_is_the_machine_wide_directory_unless_the_env_says_otherwise(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """默认落点是**这台机器**的目录（不是仓库里的、不是库里的）：换个工作树也看得见。

    `%LOCALAPPDATA%` 换个用户就换一份 —— 这正是「同一台机器上的几棵树共用一份标记」要的粒度。
    """
    monkeypatch.delenv(bm.STATE_ENV, raising=False)
    if os.name == "nt":
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
        assert bm.state_dir() == tmp_path / "lad" / "juejinshu" / "build"
    else:                                              # pragma: no cover - 本机是 Windows
        monkeypatch.delenv("XDG_STATE_HOME", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        assert bm.state_dir() == tmp_path / "home" / ".local" / "state" / "juejinshu" / "build"


def test_env_override_wins_over_the_default(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`$JJS_BUILD_STATE` 整段替换落点 —— 反证与用例全靠它（票面「别在生产状态上做反证」）。"""
    monkeypatch.setenv(bm.STATE_ENV, str(tmp_path / "elsewhere"))
    assert bm.state_dir() == tmp_path / "elsewhere"


def test_every_spelling_of_the_same_library_maps_to_one_marker(lib: Path) -> None:
    """同一个库的几种写法（大小写 / 斜杠 / 尾分隔符 / `..`）必须是**同一份**标记。

    病根就是「同一个库，不同的树」：key 一旦跟着写法漂，标记就只在写它的那棵树里生效。
    """
    spellings = [
        lib,
        Path(str(lib) + os.sep),
        Path(str(lib).replace(os.sep, "/")),
        Path(str(lib).upper()),
        lib / ".." / lib.name,
    ]
    assert len({bm.lib_key(path) for path in spellings}) == 1


def test_two_different_libraries_do_not_share_a_marker(lib: Path, tmp_path: Path) -> None:
    other = tmp_path / "another_lib"
    other.mkdir()
    assert bm.lib_key(lib) != bm.lib_key(other)


def test_marker_is_written_outside_the_library(state_dir: Path, lib: Path) -> None:
    """标记不进库（7 GB 只读数据区，写进去就是弄脏被测数据），也不进仓库。"""
    path = bm.marker_path(lib)
    assert path.parent == state_dir
    assert lib not in path.parents
    assert bm.REPO not in path.parents


# --------------------------------------------------------------- 谁在施工：claim 的三种收场

def test_claim_records_who_what_when_and_where_and_removes_it_on_exit(
        state_dir: Path, lib: Path) -> None:
    """判据第一条的正面：谁（tool）/ 哪个进程（pid）/ 命令 / 起始时间 / 目标目录，跑完即删。"""
    command = "python tools\\rebuild_lib.py --pack-root P --out L --all"
    with bm.claim("rebuild_lib", command, lib) as marker:
        path = bm.marker_path(lib)
        assert path.is_file(), "claim 没把标记落到状态目录"
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["tool"] == "rebuild_lib"
        assert payload["pid"] == os.getpid()
        assert payload["command"] == command
        assert Path(payload["lib"]) == lib.resolve(), "目标目录要记绝对路径（跨树才认得出）"
        assert payload["started_at"], "没记起始时间，门就说不出「从几点」"
        assert Path(marker.path) == path
        assert bm.read(lib).kind == "building"
    assert not path.is_file(), "正常收工没删标记：下一次跑门会撞上一个不存在的施工者"
    assert bm.read(lib).kind == "idle"


def test_claim_removes_the_marker_when_the_body_raises(lib: Path) -> None:
    """崩溃也算收场：留着标记会把别的树挡到硬上限（12 h）。"""
    with pytest.raises(RuntimeError):
        with bm.claim("factor_build", "python tools\\factor_build.py", lib):
            assert bm.read(lib).kind == "building"
            raise RuntimeError("构建到一半崩了")
    assert bm.read(lib).kind == "idle"


def test_claim_removes_the_marker_on_ctrl_c(lib: Path) -> None:
    """Ctrl-C 是 `BaseException`（不是 `Exception`）：`except Exception` 收不住它。"""
    with pytest.raises(KeyboardInterrupt):
        with bm.claim("rebuild_lib", "python tools\\rebuild_lib.py --all", lib):
            raise KeyboardInterrupt
    assert bm.read(lib).kind == "idle"


def test_claim_keeps_the_heartbeat_alive_while_it_runs(lib: Path) -> None:
    """心跳 = 标记文件的 mtime：进程还活着就一直在刷新。

    没有它，「pid 被复用了 / 进程冻住了」这种场面只能靠 12 h 硬上限兜底。
    `beat=0.05` 只在这个用例里把间隔压到毫秒级。
    """
    with bm.claim("rebuild_lib", "cmd", lib, beat=0.05):
        path = bm.marker_path(lib)
        first = path.stat().st_mtime_ns
        time.sleep(0.25)
        assert path.stat().st_mtime_ns > first, "心跳没刷新 mtime，10 min 阈值会把活人判死"


# --------------------------------------------------------------- 过期：三条判据

@pytest.fixture()
def dead_pid() -> int:
    """一个**已经结束**的进程的 pid（pid 判据的现场）。"""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def test_read_reports_a_marker_whose_process_is_gone_as_expired(lib: Path,
                                                               dead_pid: int) -> None:
    bm.write_marker(lib, tool="rebuild_lib", command="cmd", pid=dead_pid)
    state = bm.read(lib)
    assert state.kind == bm.EXPIRED
    assert "pid %d" % dead_pid in state.reason


def test_read_reports_a_marker_whose_heartbeat_stopped_as_expired(lib: Path) -> None:
    """心跳（mtime）超过 10 min 没刷 = 施工者不在了（进程冻住 / pid 被复用）。"""
    with bm.claim("rebuild_lib", "cmd", lib) as marker:
        stale = time.time() - (bm.HEARTBEAT_TTL_S + 60)
        os.utime(marker.path, (stale, stale))
        state = bm.read(lib)
        assert state.kind == bm.EXPIRED
        assert "心跳" in state.reason


def test_read_reports_a_marker_past_the_hard_cap_as_expired(lib: Path) -> None:
    """硬上限 12 h：回填再久也就这么久，超过它一律当脏标记（心跳也救不了）。

    现场要**只**让这一条成立：起始时间 13 h 前、心跳刚刚（mtime 是写的那一刻）、pid 活着。
    否则先撞上「心跳停了」那条，就验不到这一条了（三条是或的关系，谁先中谁给理由）。
    """
    started = (datetime.now().astimezone() - timedelta(hours=13)).isoformat(timespec="seconds")
    bm.write_marker(lib, tool="rebuild_lib", command="cmd", started_at=started)
    state = bm.read(lib)
    assert state.kind == bm.EXPIRED
    assert "硬上限" in state.reason


def test_a_broken_marker_file_is_ignored_instead_of_wedging_every_lane(lib: Path) -> None:
    """标记文件半截（磁盘满了 / 手改坏了）：当过期处理，别让所有车道全红到 12 h。"""
    bm.marker_path(lib).parent.mkdir(parents=True, exist_ok=True)
    bm.marker_path(lib).write_text("{ 半截", encoding="utf-8")
    assert bm.read(lib).kind == bm.EXPIRED


# --------------------------------------------------------------- 门那一侧的一句话

def test_ensure_idle_refuses_and_names_who_is_building(lib: Path) -> None:
    """判据第二条的文案：谁 / pid / 从几点 / 命令，一样都不能少（不然人没法判断该等还是该删）。"""
    command = "python tools\\rebuild_lib.py --pack-root P --out L --all"
    out = io.StringIO()
    with bm.claim("rebuild_lib", command, lib):
        assert bm.ensure_idle("gate", lib, stream=out) is False
    text = out.getvalue()
    assert "库在施工" in text
    assert "rebuild_lib" in text
    assert "pid %d" % os.getpid() in text
    assert "从 " in text and " 起" in text, "没说「从几点」：%r" % text
    assert command in text


def test_ensure_idle_lets_a_stale_marker_through_and_says_so(lib: Path,
                                                             dead_pid: int) -> None:
    """判据第三条：过期不阻止，**但要说出来**（静默忽略会让人以为门在无缘无故地跑）。"""
    bm.write_marker(lib, tool="rebuild_lib", command="cmd", pid=dead_pid)
    out = io.StringIO()
    assert bm.ensure_idle("gate", lib, stream=out) is True
    text = out.getvalue()
    assert "检测到过期标记，已忽略" in text
    assert "pid %d" % dead_pid in text


def test_ensure_idle_is_silent_when_nobody_is_building(lib: Path) -> None:
    out = io.StringIO()
    assert bm.ensure_idle("gate", lib, stream=out) is True
    assert out.getvalue() == "", "没有标记时不该有噪音（每条车道每次跑都会走这一行）"


def test_ensure_idle_does_not_block_when_no_library_resolves() -> None:
    """四跳都找不到库：没有「哪个库」可判（那条红由车道自己报，别在这里造一条）。"""
    out = io.StringIO()
    assert bm.ensure_idle("gate", None, stream=out) is True
    assert out.getvalue() == ""


# --------------------------------------------------------------- 存活探测

def test_pid_alive_separates_a_running_process_from_a_finished_one() -> None:
    """Windows 上 `os.kill(pid, 0)` 不是存活探测（它发 CTRL_C 给进程组）—— 这条钉住真行为。"""
    assert bm.pid_alive(os.getpid()) is True
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert bm.pid_alive(child.pid) is False


def test_pid_alive_treats_nonsense_pids_as_dead() -> None:
    assert bm.pid_alive(0) is False
    assert bm.pid_alive(-1) is False

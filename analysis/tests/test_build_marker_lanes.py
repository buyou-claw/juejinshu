# -*- coding: utf-8 -*-
"""票 01 · 两条车道撞上「库在施工」时的**端到端读数**（退出码 + 屏幕上那句话）。

判据（票面第二条、第三条、第四条，以及「一条用例都不跑」「`accept_v0` 同样拒绝开跑」）：

* 生效中的标记 → `gate --lane fast` 退 **2**、打印「库在施工（谁 / pid / 从几点 / 命令）」、
  **没有任何 pytest 输出**、不留 `gate.json`（被挡住的那一趟不是一份结论）；
* 生效中的标记 → `accept_v0` 退 **2**、同一句文案、不写报告；
* 过期标记 → 不阻止，并打印「检测到过期标记，已忽略」；
* `--lane doctor` **不挡**（它是「环境不合格」的出口，人得能自查）；`--lane docs,doctor`
  这种带别的车道的组合照挡；
* `python analysis\\build_marker.py` 是人确认「到底有没有人在施工」的那条命令（文档指它）。

所有子进程都拿**隔离的** `$JJS_BUILD_STATE`（`tmp_path`）+ 一个临时库目录：并行期真状态目录里
还有别的树在看，谁在这里挂一份标记谁就把另外两条车道全打成红。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from analysis import build_marker as bm

pytestmark = pytest.mark.gate

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- 夹具

@pytest.fixture()
def state(tmp_path: Path) -> Path:
    return tmp_path / "state"


@pytest.fixture()
def fake_lib(tmp_path: Path) -> Path:
    """一个**非空**的目录：门解析得到它就行 —— 被挡住的那一趟根本不会读库里的东西。"""
    lib = tmp_path / "resource_lib"
    lib.mkdir()
    (lib / "coverage.db").write_bytes(b"")
    return lib


@pytest.fixture()
def dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def run_script(script: str, *args: str, state: Path, lib: Path) -> subprocess.CompletedProcess:
    """起一个真命令行（子进程）= 人手敲的那条命令，环境按隔离的来。"""
    env = dict(os.environ)
    env.pop("YF_RESOURCE_LIB", None)                  # 别让 conftest 的桥接漏进来
    env["JJS_RESOURCE_LIB"] = str(lib)
    env[bm.STATE_ENV] = str(state)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, str(ROOT / script), *args], cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=600, env=env)


def live_marker(lib: Path, state: Path, *, tool: str = "rebuild_lib",
                command: str = "python tools\\rebuild_lib.py --all") -> Path:
    """手工造一份**生效中**的标记：pid 是本进程（活着）、心跳是刚写的。"""
    marker = bm.write_marker(lib, tool=tool, command=command, pid=os.getpid(),
                             env={bm.STATE_ENV: str(state)})
    return Path(marker.path)


# --------------------------------------------------------------------------- gate

def test_gate_lane_fast_stops_with_exit_2_and_runs_no_case(tmp_path: Path, state: Path,
                                                           fake_lib: Path) -> None:
    """反证（票面第五条）：生效中的标记 → 退 2、说清是谁、**一条用例都不跑**。"""
    live_marker(fake_lib, state)
    report = tmp_path / "gate.json"
    done = run_script("analysis/gate.py", "--lane", "fast", "--json", str(report),
                      state=state, lib=fake_lib)

    assert done.returncode == 2, "被挡住的一趟必须退 2（与「环境不合格」同口径）：%s" % done.stdout
    assert "库在施工" in done.stdout
    assert "rebuild_lib" in done.stdout
    assert "pid %d" % os.getpid() in done.stdout
    assert "从 " in done.stdout and " 起" in done.stdout
    assert "python tools\\rebuild_lib.py --all" in done.stdout
    for leak in ("test session starts", "collected", "passed", "failed"):
        assert leak not in done.stdout, "被挡住的那一趟还是跑了用例（看到 %r）" % leak
    assert not report.exists(), "退 2 的那一趟不该留 gate.json（会被当结论读）"


def test_gate_lane_docs_also_stops(tmp_path: Path, state: Path, fake_lib: Path) -> None:
    """不只是 `fast`：**任何**会跑用例的车道都先退 2（`docs` 是提交钩子跑的那条）。"""
    live_marker(fake_lib, state)
    report = tmp_path / "gate.json"
    done = run_script("analysis/gate.py", "--lane", "docs", "--json", str(report),
                      state=state, lib=fake_lib)
    assert done.returncode == 2
    assert "库在施工" in done.stdout
    assert not report.exists()


def test_gate_doctor_lane_is_the_way_out_and_is_not_blocked(tmp_path: Path, state: Path,
                                                            fake_lib: Path) -> None:
    """取舍：`--lane doctor` **单独跑**时不挡 —— 它是「环境不合格」的出口，挡了人就没法自查。

    换来的代价写在票里：`doctor` 自己也会在施工期给出读数，但它是体检不是判据。
    """
    live_marker(fake_lib, state)
    report = tmp_path / "gate.json"
    done = run_script("analysis/gate.py", "--lane", "doctor", "--json", str(report),
                      state=state, lib=fake_lib)
    assert "库在施工" not in done.stdout, "doctor 被挡住了：人就没法在施工期自查环境了"
    assert "[doctor]" in done.stdout, "体检那一步没真跑：%s" % done.stdout
    assert done.returncode in (0, 2), "体检自己的判决（0 绿 / 2 缺东西）"


def test_a_plan_mixing_doctor_with_another_lane_is_blocked(tmp_path: Path, state: Path,
                                                           fake_lib: Path) -> None:
    """豁免只给「整条车道只有体检」：`--lane docs,doctor` 照挡（不许拿 doctor 当万能钥匙）。"""
    live_marker(fake_lib, state)
    report = tmp_path / "gate.json"
    done = run_script("analysis/gate.py", "--lane", "docs,doctor", "--json", str(report),
                      state=state, lib=fake_lib)
    assert done.returncode == 2
    assert "库在施工" in done.stdout
    assert not report.exists()


def test_gate_runs_after_the_marker_goes_stale(tmp_path: Path, state: Path,
                                               dead_pid: int) -> None:
    """判据第三条的端到端：过期标记不阻止，并在输出里说明「已忽略」。

    这条走**真库 + 真 docs 车道**（1–2 s）：假库会让 `check_docs` 第 12 条的池子数字变成 0，
    那条红与标记无关，会把「有没有被挡住」搅浑。库里没有可解析的库时跳过（本机有）。
    """
    from analysis import gate as gate_mod            # 迟到导入：只有这一条要它

    hit = gate_mod.first_usable_lib(gate_mod.resource_lib_hops())
    if hit is None:
        pytest.skip("这台机器上解析不到资源库：没有库就没有标记可判")
    lib = Path(hit[1])
    marker = bm.write_marker(lib, tool="rebuild_lib", command="cmd", pid=dead_pid,
                             env={bm.STATE_ENV: str(state)})

    report = tmp_path / "gate.json"
    done = run_script("analysis/gate.py", "--lane", "docs", "--json", str(report),
                      state=state, lib=lib)
    assert done.returncode == 0, "过期标记挡住了车道：%s" % done.stdout
    assert "检测到过期标记，已忽略" in done.stdout
    assert "pid %d" % dead_pid in done.stdout
    assert "verdict=green" in done.stdout, "docs 那一步没真跑：%s" % done.stdout
    assert report.exists(), "跑完的车道要留报告"
    assert Path(marker.path).is_file(), "读者不许删别人的标记（删是施工者与人的事）"


# --------------------------------------------------------------------------- accept_v0

def test_accept_v0_refuses_to_start_while_the_library_is_being_built(
        tmp_path: Path, state: Path, fake_lib: Path) -> None:
    """票面第四条：UI 门红得像产品缺陷，最贵 —— 它必须先看标记。

    文案还要落到「去哪个文件删 / 看哪个 pid」：不然人只能干等 12 h。
    """
    marker = live_marker(fake_lib, state)
    report = tmp_path / "accept.json"
    done = run_script("analysis/accept_v0.py", "--json", str(report),
                      state=state, lib=fake_lib)

    assert done.returncode == 2
    assert "库在施工" in done.stdout
    assert "pid %d" % os.getpid() in done.stdout
    assert str(marker) in done.stdout, "没给出标记文件：人没法立刻确认 / 删除"
    assert "build_marker.py" in done.stdout, "没给自查命令（`python analysis\\build_marker.py`）"
    assert "test session starts" not in done.stdout
    assert "seed=" not in done.stdout, "被挡住的一趟不该起内核 / 打第一行"
    assert not report.exists(), "退 2 的那一趟不该留 accept_v0 报告"


# --------------------------------------------------------------------------- 人怎么自查

def test_the_status_command_lists_who_is_building(tmp_path: Path, state: Path,
                                                  fake_lib: Path) -> None:
    """文档里那句「怎么确认真的没人在施工」靠这条命令：`python analysis\\build_marker.py`。"""
    idle = run_script("analysis/build_marker.py", state=state, lib=fake_lib)
    assert idle.returncode == 0
    assert "没有施工中的标记" in idle.stdout

    marker = live_marker(fake_lib, state)
    busy = run_script("analysis/build_marker.py", state=state, lib=fake_lib)
    assert busy.returncode == 0
    assert "rebuild_lib" in busy.stdout
    assert "pid=%d" % os.getpid() in busy.stdout
    assert "存活=是" in busy.stdout, "判活在这一条命令里也要给出来：%s" % busy.stdout
    assert str(marker) in busy.stdout

# -*- coding: utf-8 -*-
"""票 01 · **谁**写标记：真正会改库的工具写，只读的不写。

判据第一条的「谁写」那一半（另一半是 `test_build_marker.py` 里的三收场）：

| 工具 | 动不动库 | 这一份文件怎么钉住它 |
|---|---|---|
| `tools/rebuild_lib.py`（回填） | 写 | 写模式跑一次 → 有「施工标记」那行、跑完不剩文件；`--check` 跑一次 → 一行都没有 |
| `tools/rebuild_lib.py --clean-quality` | 写 | 同上（清洗是另一种写） |
| `tools/factor_build.py` | 写（`<库>/adjust/factors.json`） | 真建一次表 → 有标记、跑完不剩 |
| `tools/scan_lib.py` | **只读**（`open_db(writable=False)`） | 跑一趟成功的扫描 → 状态目录**空** |
| `tools/pack_build.py` | **只读**（读库，写的是 `--out` 的包） | 跑一趟打包 → 状态目录**空** |

怎么判「只读」：不是读源码说了什么，而是看**它跑完之后状态目录里有没有文件**、屏幕上有没有
那行「施工标记」——写标记是可见行为，不写也是。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from analysis import build_marker as bm
from tools import factor_build as fb
from tools import pack_build as pb
from tools import rebuild_lib as rb
from tools import scan_lib as scan

from pack_lab import build_packs, empty_lib
from test_rights_parse import build_dat, build_idx
from test_scan_lib import write_meta_files

pytestmark = pytest.mark.gate

CLAIM_LINE = "施工标记"


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每条用例一个隔离的状态目录：真状态目录里挂一份标记，另外两条车道立刻全红。"""
    path = tmp_path / "state"
    monkeypatch.setenv(bm.STATE_ENV, str(path))
    return path


@pytest.fixture()
def packs(tmp_path: Path) -> Path:
    return build_packs(tmp_path)


@pytest.fixture()
def built(tmp_path: Path) -> tuple[Path, Path]:
    """`(源包, 已经建好的库)` —— 只读工具与 `--check` 要一个能跑通的库。

    `stocks.json` / `calendar.json` 由 `test_scan_lib.write_meta_files` 补齐（真库也带这两个，
    `pack_build` 缺了会拒打）。
    """
    packs = build_packs(tmp_path)
    lib = empty_lib(tmp_path)
    assert rb.main(["--pack-root", str(packs), "--out", str(lib), "--all"]) == rb.EXIT_OK
    write_meta_files(lib)
    return packs, lib


def markers(state: Path) -> list[Path]:
    return sorted(state.glob("*.json"))


# --------------------------------------------------------------------------- 回填（写）

def test_rebuild_lib_registers_a_marker_the_moment_it_starts_writing(
        tmp_path: Path, state: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """写模式：先登记标记再动库（`makedirs` 就是第一处写），跑完把它撤掉。

    这里故意让它在**源包打不开**这一步退出（退出码 2）：库目录那时已经建出来了，
    所以「标记有没有覆盖到这处写」是有意义的 —— 而跑完之后状态目录必须是空的。
    """
    lib = tmp_path / "fresh_lib"
    code = rb.main(["--pack-root", str(tmp_path / "no_such_packs"), "--out", str(lib),
                    "--all"])
    out = capsys.readouterr().out
    assert code == rb.EXIT_USAGE
    assert CLAIM_LINE in out, "写模式没登记施工标记：%s" % out
    assert "施工标记已撤" in out
    assert lib.is_dir(), "写模式下它会先建库目录 —— 标记必须覆盖这一步"
    assert markers(state) == [], "跑完还剩标记：下一次跑门会撞上一个不存在的施工者"


def test_rebuild_lib_check_mode_does_not_register_a_marker(
        built: tuple[Path, Path], state: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`--check` 零写盘（票 02 的口径）：它不该让别的车道的门退 2。"""
    packs, lib = built
    code = rb.main(["--pack-root", str(packs), "--out", str(lib), "--check", "--all"])
    out = capsys.readouterr().out
    assert code == rb.EXIT_OK
    assert CLAIM_LINE not in out, "只读的 `--check` 也登记了标记：%s" % out
    assert markers(state) == []


def test_rebuild_lib_releases_the_marker_when_the_run_is_interrupted(
        packs: Path, tmp_path: Path, state: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    """`--stop-after 1` 模拟跑到一半断电（退出码 75）：收场照样把标记删掉。"""
    lib = empty_lib(tmp_path / "half")
    code = rb.main(["--pack-root", str(packs), "--out", str(lib), "--all",
                    "--stop-after", "1"])
    out = capsys.readouterr().out
    assert code == rb.EXIT_STOPPED
    assert CLAIM_LINE in out
    assert markers(state) == []


def test_clean_quality_registers_a_marker_too(
        built: tuple[Path, Path], tmp_path: Path, state: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    """清洗（`--clean-quality`）是另一种写：它也得登记，而且清单落在外面不许改仓库里的文档。"""
    packs, lib = built
    code = rb.main(["--pack-root", str(packs), "--out", str(lib), "--clean-quality",
                    "--backup", str(tmp_path / "backup"),
                    "--quality-report", str(tmp_path / "quality.json"),
                    "--quality-doc", str(tmp_path / "quality.md")])
    out = capsys.readouterr().out
    assert code in (rb.EXIT_OK, rb.EXIT_GAP), "清洗跑不通：%s" % out
    assert CLAIM_LINE in out, "清洗没登记施工标记：%s" % out
    assert markers(state) == []


def test_clean_quality_dry_run_does_not_register_a_marker(
        built: tuple[Path, Path], tmp_path: Path, state: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    """`--clean-quality --dry-run` 不写库，也就没有可挡别人的理由。"""
    packs, lib = built
    rb.main(["--pack-root", str(packs), "--out", str(lib), "--clean-quality", "--dry-run",
             "--backup", str(tmp_path / "backup"),
             "--quality-report", str(tmp_path / "quality.json"),
             "--quality-doc", str(tmp_path / "quality.md")])
    out = capsys.readouterr().out
    assert CLAIM_LINE not in out, "dry-run 也登记了标记：%s" % out
    assert markers(state) == []


# --------------------------------------------------------------------------- 因子表（写）

def rights_into(packs: Path) -> Path:
    """把一张**空**除权表放进 `stockdata/`（`factor_build` 要求 RIGHTS.IDX 在场）。"""
    folder = packs / "stockdata"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "RIGHTS.IDX").write_bytes(build_idx([]))
    (folder / "RIGHTS.DAT").write_bytes(build_dat([]))
    return folder


def test_factor_build_registers_a_marker_while_it_lays_the_table_down(
        built: tuple[Path, Path], state: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    """因子表写的是 `<库>/adjust/factors.json` —— 库在被改，别的车道得知道。"""
    packs, lib = built
    rights_into(packs)
    code = fb.main(["--lib", str(lib), "--pack-root", str(packs)])
    out = capsys.readouterr().out + capsys.readouterr().err
    assert (lib / "adjust" / "factors.json").is_file(), "因子表没落盘：%s" % out
    assert code == fb.EXIT_OK, out
    assert CLAIM_LINE in out, "factor_build 改库却没登记标记：%s" % out
    assert markers(state) == []


# --------------------------------------------------------------------------- 只读的两个

def test_scan_lib_does_not_register_a_marker(
        built: tuple[Path, Path], state: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    """`scan_lib` 只读库（`open_db(writable=False)`）：它扫库时库没在被改。"""
    _packs, lib = built
    code = scan.main(["--lib", str(lib), "--assertions", "A"])
    out = capsys.readouterr().out
    assert code in (scan.EXIT_OK, scan.EXIT_RED), out
    assert CLAIM_LINE not in out
    assert markers(state) == []


def test_pack_build_does_not_register_a_marker(
        built: tuple[Path, Path], tmp_path: Path, state: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    """`pack_build` 读库、写的是 `--out` 指的包：库没被改，不该挡门。"""
    _packs, lib = built
    code = pb.main(["--lib", str(lib), "--out", str(tmp_path / "pool.jjspack")])
    out = capsys.readouterr().out
    assert code == pb.EXIT_OK, out
    assert CLAIM_LINE not in out
    assert markers(state) == []

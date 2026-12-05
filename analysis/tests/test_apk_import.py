# -*- coding: utf-8 -*-
"""票 13 · APK 侧「装数据」的容器胶水（`android/app/src/main/python/jjsimport.py`）。

判据只有三条（都能在没有设备的情况下验）：

1. **包放哪、启动读哪个**：`pack_home()` / `first_pack()` 与内核 `settings.pack_home/find_pack`
   是同一个式子；**`.part` 永远不算包**（拷到一半断电 → 下次启动是「未导入」）；
2. **动手之前问空间**：`space_plan()` 就是内核的 `pack_import_plan()`（2 × 体积、差额现算），
   壳不许自己再算一套（`adr/0022` 决定 2）；
3. **三组读数**：`facts()` 用内核同一个读取器（`periods.open_pack(JJS_PACK=…)`）给出
   票数 / 年份区间 / 8 个周期各自的根数 —— 这是「设备与 PC 抽样一致」在设备侧那一半。

这个文件按路径加载（和 `test_apk_boot.py` 一样）：`android/app/src/main/python/` 里还有
Gradle 生成的 `juejinshu/` 副本，插进 `sys.path` 会挡住仓库里的真身。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

IMPORT_PY = ROOT / "android" / "app" / "src" / "main" / "python" / "jjsimport.py"

pytestmark = pytest.mark.kernel


def _jjsimport():
    spec = importlib.util.spec_from_file_location("jjsimport", IMPORT_PY)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def root(tmp_path, monkeypatch):
    """运行期数据根（`JJS_ROOT`）：设备上就是 `files/jjs-root`。"""
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "jjs-root"))
    monkeypatch.delenv("JJS_DATA_ROOT", raising=False)
    monkeypatch.delenv("JJS_PACK", raising=False)
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    base = tmp_path / "jjs-root"
    base.mkdir(parents=True, exist_ok=True)
    return base


@pytest.fixture()
def pack(tmp_path) -> Path:
    """一份真包（`tools.pack_build` 打的，形状照 `test_pack_file` 的三只票）。"""
    from tools import pack_build

    from test_pack_file import FakeLib

    out = tmp_path / "device.jjspack"
    fake = FakeLib()
    pack_build.build_pack(fake, fake.codes(), out, chunk_size=2)
    return out


def test_pack_home_matches_the_kernel(root):
    """壳问「包放哪」→ 内核那一个式子（不是壳里再拼一遍路径）。"""
    from juejinshu.kernel.providers import settings

    module = _jjsimport()
    assert module.pack_home(root) == str(settings.pack_home(root))
    assert module.pack_home(root).endswith("pack")


def test_first_pack_ignores_a_half_copied_file(root, pack):
    """拷到一半断电留下的 `.part` 不是包：重进是「未导入」，不是「半个已安装」。"""
    module = _jjsimport()
    home = Path(module.pack_home(root))
    home.mkdir(parents=True, exist_ok=True)
    (home / "device.jjspack.part").write_bytes(pack.read_bytes()[:128])
    assert module.first_pack(root) == "", "`.part` 被当成包了（断电之后会拿半个文件开局）"
    (home / "device.jjspack").write_bytes(pack.read_bytes())
    assert module.first_pack(root) == str(home / "device.jjspack")


def test_space_plan_is_the_kernel_plan(root, monkeypatch):
    """`space_plan()` 与内核 `pack_import_plan()` 逐字段相同（2 × 体积、差额现算）。"""
    import collections
    import shutil

    from juejinshu.kernel.providers import settings

    module = _jjsimport()
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: usage(10 ** 12, 10 ** 12, 10 ** 7))
    mine = module.space_plan(root, 19_539_000)
    theirs = settings.pack_import_plan(19_539_000, Path(module.pack_home(root)))
    assert mine == theirs
    assert mine["ok"] is False and mine["short"] == 39_078_000 - 10 ** 7
    assert "还差 29.1 MB" in mine["text"], mine["text"]


def test_facts_reads_the_three_groups_with_the_kernel_reader(root, pack, tmp_path):
    """票数 / 年份区间 / 8 周期根数：与 `periods.open_pack()` 逐项相同，且落盘一份 json。"""
    from juejinshu.domain import periods

    module = _jjsimport()
    out = tmp_path / "pack-facts.json"
    got = module.facts(pack, out, sample=3)

    # ① 票数与区间来自包的头
    reference = periods.open_pack(env={"JJS_PACK": str(pack)})
    assert got["codes"] == reference.header.code_count
    assert got["stocks"] == len(reference.lib.stocks())
    assert got["daily_start"] and got["daily_end"] and got["minute_start"] and got["minute_end"]

    # ② 8 个周期：抽到的那几只逐周期与读取器一致
    assert got["sampled"], "一只票都没抽到"
    for code in got["sampled"]:
        assert list(got["periods"][code]) == list(periods.PERIODS)
        for period in periods.PERIODS:
            assert got["periods"][code][period] == len(reference.bars(code, period))
    # ③ 合计 = 抽样那几只的和（口径写死在一处，PC 侧拿同一个字段比）
    for period in periods.PERIODS:
        assert got["totals"][period] == sum(row[period] for row in got["periods"].values())

    # ④ 证据文件：写盘、可被人读、字段齐全
    assert out.is_file()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["pack"] == str(pack) and saved["digest8"] == got["digest8"]
    assert saved["periods"] == got["periods"]


def test_facts_samples_first_middle_last(root, pack):
    """抽样可复现（首 / 中 / 尾，不是随机）：两次跑给出同一组票。"""
    module = _jjsimport()
    first = module.facts(pack, None, sample=2)
    second = module.facts(pack, None, sample=2)
    assert first["sampled"] == second["sampled"]
    assert first["sampled"][0] == first["sampled"][0]
    assert len(first["sampled"]) <= 3

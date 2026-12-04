# -*- coding: utf-8 -*-
"""票 05 的证据：`tools/scan_adjust.py`（复权口径）**会红**，残差清单与读层抽样都盯着东西。

为什么在合成库上验：真库 7 GB、扫一遍几分钟，而这张票的判据是「断言能不能变红」——
红了才知道它盯着东西（`docs/05` §4「门要有牙齿」）。夹具复用 `test_scan_lib.py` 的
`build()`（`pack_lab` 的三个合成包 + `rebuild_lib` 现建的小库），再往库里放一张因子表。

| 判据 | 绿的样子 | 红怎么造 |
|---|---|---|
| 没有因子表 | ——（缺表是合法降级，但这条断言要「接上了」） | 不放 `adjust/factors.json` |
| 因子恒 1.0 | 复权后 == 原始序列，残差里「因子变化」= 0 | —— |
| 因子变化造出假跳空 | —— | 因子 1.0→0.5 而原始价没动 → 相邻交易日 −50% |
| 真除权（因子与价格同向） | 折算后是平的，「因子变化」= 0 | —— |
| 读层抽样 | 读出来的日线/5 分钟逐位 == 原始价 × 因子 | 见 `test_adjust_read_path.py`（那条改的是实现） |

`tools/scan_lib.py` 与它的用例**不在本文件里**：票 07 正在同一份文件上加「坏根」断言，
扫描器按集成约定各占一个文件（`tools/scan_adjust.py` ↔ 本文件）。
"""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

from tools import rebuild_lib as rb
from tools import scan_adjust as scan

from pack_lab import decompress, lib_file
from test_scan_lib import build

pytestmark = pytest.mark.domain


# ---------------------------------------------------------------- 夹具

def run(lib: Path, *args: str) -> int:
    return scan.main(["--lib", str(lib), *args])


def write_factors(lib: Path, table: dict) -> None:
    """把因子表写进夹具库（`<库>/adjust/factors.json`，`adr/0023` 决定 3 的旁路位置）。"""
    (lib / "adjust").mkdir(exist_ok=True)
    (lib / "adjust" / "factors.json").write_text(
        json.dumps(table, ensure_ascii=False), encoding="utf-8")


def factor_table(code: str, *, head: float = 1.0, points: list | None = None,
                 base_date: int = 20020110) -> dict:
    """一张最小因子表：`[head, 丢弃计数, [[日期, 因子], …]]`（末条恒 1.0）。"""
    return {"schema": "jjs-adjust-1", "generator": "tests/test_scan_adjust.py",
            "base_date": base_date, "stamp": "test",
            "adjust": {code: [head, [0, 0, 0, 0, 0, 0], points or []]}}


def halve_minutes_from(lib: Path, code: str, date: int) -> None:
    """把 `date` 起的 5 分钟 `o/h/l/c` 全部减半（造一次「真除权」：价格跟着因子走）。"""
    path = lib_file(lib, "bars", code)
    payload = bytearray(decompress(path))
    n = struct.unpack_from("<I", payload, 8)[0]
    for i in range(n):
        day = struct.unpack_from("<I", payload, 12 + i * rb.ENTRY_INDEX)[0]
        if day < date:
            continue
        for field in range(4):
            offset = 12 + n * rb.ENTRY_INDEX + i * rb.ENTRY_DATA + field * 4
            value = struct.unpack_from("<f", payload, offset)[0]
            struct.pack_into("<f", payload, offset, value / 2.0)
    path.write_bytes(zlib.compress(bytes(payload), 6))


# ---------------------------------------------------------------- 判据

def test_red_without_a_factor_table(tmp_path):
    """没有 `adjust/factors.json`：判红并指名「跑 tools/factor_build.py」（不静默跳过）。"""
    _packs, lib = build(tmp_path, codes="sh600000,sh600601,sz000001")
    report = tmp_path / "f.json"
    assert run(lib, "--check", "--report", str(report)) == 1
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["scan"]["green"] is False
    assert "factor_build" in payload["scan"]["fix"]
    assert payload["verdict"]["green"] is False


def test_green_when_every_factor_is_one(tmp_path):
    """因子恒 1.0（这只票没有除权）：复权后的序列 == 原始序列，自然没有超限跳空。"""
    _packs, lib = build(tmp_path, codes="sh600000,sh600601,sz000001")
    write_factors(lib, factor_table("sh600000"))       # 无断点 → f ≡ 1.0
    report = tmp_path / "f.json"
    assert run(lib, "--check", "--report", str(report)) == 0
    got = json.loads(report.read_text(encoding="utf-8"))
    assert got["scan"]["green"] is True
    assert got["scan"]["residual"]["因子变化"] == 0
    assert got["read_layer"]["green"] is True, "读层抽样也要绿（日线 + 单日 5 分钟）"


def test_turns_red_when_a_factor_change_creates_a_jump(tmp_path):
    """**门有牙齿**：因子在 2002-01-04 从 1.0 掉到 0.5、而原始价没动 → 相邻交易日假跳空。

    真库上「因子变化」必须是 0 根（`adr/0023` 判据 C：488 根残差里 0 根落在这类上），
    合成库里掰一次就必须红，否则这条断言盯不住任何东西。这一版表就是「被人手改过」的形状
    （`head` 与断点连乘对不上），`FactorRow` 只校末条 1.0，所以它装得进去 —— 正好当反例。
    """
    _packs, lib = build(tmp_path, codes="sh600000,sh600601,sz000001")
    write_factors(lib, factor_table("sh600000", head=1.0,
                                    points=[[20020104, 0.5], [20020110, 1.0]]))
    report = tmp_path / "f.json"
    assert run(lib, "--check", "--report", str(report)) == 1
    got = json.loads(report.read_text(encoding="utf-8"))["scan"]
    assert got["green"] is False
    assert got["residual"]["因子变化"] >= 1, got["residual"]
    rows = [row for row in got["residual_rows"] if row["kind"] == "因子变化"]
    assert rows and rows[0]["code"] == "sh600000"
    assert rows[0]["date"] in (20020104, 20020110)
    assert abs(rows[0]["adj"]) > 0.21


def test_green_when_the_factor_change_matches_the_raw_drop(tmp_path):
    """真除权的形状：因子 0.5 → 1.0（除权日用新因子），原始价同日减半 → 折算后是平的。

    扫的是 `bars/` 的 5 分钟（与 `tools/scan_lib.py` 的断言 E 同一条序列），所以改的是
    **分钟载荷**：2002-01-04 起的 `o/h/l/c` 全部减半。
    """
    _packs, lib = build(tmp_path, codes="sh600000")
    halve_minutes_from(lib, "sh600000", 20020104)
    write_factors(lib, factor_table("sh600000", head=0.5, points=[[20020104, 1.0]]))
    report = tmp_path / "f.json"
    assert run(lib, "--check", "--report", str(report)) == 0
    got = json.loads(report.read_text(encoding="utf-8"))["scan"]
    assert got["residual"]["因子变化"] == 0


def test_read_layer_sample_can_be_skipped_and_reports_numbers(tmp_path):
    """`--skip-read-check` 只算数（读层那一节标 `enabled: false`）；摘要里两个数都在。"""
    _packs, lib = build(tmp_path, codes="sh600000,sh600601,sz000001")
    write_factors(lib, factor_table("sh600000"))
    report = tmp_path / "f.json"
    assert run(lib, "--check", "--skip-read-check", "--report", str(report)) == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["read_layer"]["enabled"] is False
    assert "read_layer" in payload and payload["scan"]["universe"]["codes"] >= 1
    text = report.with_suffix(".txt").read_text(encoding="utf-8")
    assert "未复权" in text and "复权后" in text
    assert str(tmp_path) not in text, "摘要里不许写盘上绝对路径"


def test_factors_np_matches_the_row_every_day(tmp_path):
    """向量化的因子表查询必须与 `FactorRow.factor()` 逐日同值（两套实现一条口径）。"""
    from juejinshu.data import rights as rt

    row = rt.row_from_parts("sh600000", 0.5, [0, 0, 0, 0, 0, 0],
                            [[20000101, 0.8], [20050101, 1.0]])
    days = [19991231, 20000101, 20000102, 20041231, 20050101, 20100101]
    got = scan._factors_np(row, __import__("numpy").asarray(days, dtype="int64"))
    assert [float(x) for x in got] == [row.factor(day) for day in days]

# -*- coding: utf-8 -*-
"""票 11 · `history.ini` 读写（GBK + CRLF）与 v1 互读。

判据（票面第 1 条）：v1 的 `history.ini` 能被本版列出（11 列显示正确、能打开详情）；
本版写的 `history.ini` **用 v1 的 `_read_ini` 读得出来** —— 后半条是本文件的重点：
真值来自 `import yifei_clone.records`（`v1_golden.py` 那套只读 import 桥），
不是拿本版解析器读一遍自己写的东西（那会两边一起错）。

另外钉住 `docs/04` §7 的读盘口径：
坏条目跳过不致命、节名大小写不敏感、列表按 number **降序**、`RecordNum` 只增不减、
UTF-8 BOM 也认。
"""
from __future__ import annotations

import codecs
import sys
from pathlib import Path

import pytest

from juejinshu.domain import archive

from v1_golden import V1_ROOT

pytestmark = pytest.mark.domain

#: 一份手写的 `history.ini`（`docs/04` §7 的样例形状 + 票 13 已有的同一份，独立来源）
HISTORY_INI = """[System]
RecordNum=2
[JyData1]
JyDate=2026-11-21
StartDate=20130308
Startid=121
EndDate=20140624
FileName=jyRec1.ini
CSZJ=100000
YkNum=-594
[JyData2]
JyDate=2026-11-20
StartDate=20240301
Startid=200
EndDate=20250131
FileName=jyRec2.ini
CSZJ=50000
YkNum=1200
"""


def write_history(records_dir: Path, text: str = HISTORY_INI) -> Path:
    target = Path(records_dir) / "history.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.replace("\n", "\r\n").encode("gbk"))
    return target


def sample(number: int, **kwargs) -> archive.Record:
    base = dict(number=number, jy_date="2026-11-21", start_date=20130308, start_id=121,
                end_date=20140624, file_name=f"jyRec{number}.ini",
                initial_cash=100000.0, pnl=594.0, status="已完成")
    base.update(kwargs)
    return archive.Record(**base)


# ---------------------------------------------------------------- 读 v1 的档

def test_reads_a_v1_history_ini_with_the_eleven_columns(tmp_path):
    write_history(tmp_path)
    records, record_num = archive.load_index(tmp_path)
    assert record_num == 2
    assert [r.number for r in records] == [2, 1]          # 降序
    assert records[0].initial_cash == 50000.0
    assert records[0].pnl == 1200.0
    assert records[0].start_id == 200
    assert records[1].pnl == -594.0
    # 天数不在 ini 里：未补明细前是 0（列上是「—」）
    assert records[1].days == 0
    assert records[1].row()[3] == "\u2014"


def test_section_names_are_case_insensitive(tmp_path):
    write_history(tmp_path, "[system]\nrecordnum=1\n[jydata7]\nJYDATE=2026-01-02\n"
                            "CSZJ=20000\nYKNUM=100\n")
    records, record_num = archive.load_index(tmp_path)
    # `RecordNum` 只增不减：计数器比现存最大编号还小时，按最大编号算（否则下次分配撞号）
    assert record_num == 7
    assert [r.number for r in records] == [7]
    assert records[0].jy_date == "2026-01-02"
    assert records[0].initial_cash == 20000.0


def test_a_broken_entry_is_skipped_not_fatal(tmp_path):
    """坏条目跳过（`docs/04` §7）：数值位是垃圾 → 那条按 0 落、其它照读。"""
    write_history(tmp_path, "[System]\nRecordNum=3\n"
                            "[JyData1]\nJyDate=2026-11-21\nCSZJ=100000\nYkNum=abc\n"
                            "[JyData2]\nJyDate=2026-11-20\nCSZJ=x\nYkNum=100\n"
                            "[JyData3]\nJyDate=2026-11-19\nCSZJ=50000\nYkNum=250\n")
    records, _num = archive.load_index(tmp_path)
    assert [r.number for r in records] == [3, 2, 1]
    assert records[0].pnl == 250.0
    assert records[1].initial_cash == 0.0        # 坏值 → 0，不抛
    assert records[2].pnl == 0.0


def test_a_garbage_file_reads_as_empty(tmp_path):
    target = Path(tmp_path) / "history.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\x00\xff not an ini at all")
    assert archive.load_index(tmp_path) == ([], 0)


def test_a_missing_file_reads_as_empty(tmp_path):
    assert archive.load_index(tmp_path / "nope") == ([], 0)


def test_reads_utf8_with_bom(tmp_path):
    target = Path(tmp_path) / "history.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(codecs.BOM_UTF8 + HISTORY_INI.replace("\n", "\r\n").encode("utf-8"))
    records, _num = archive.load_index(tmp_path)
    assert [r.number for r in records] == [2, 1]


# ---------------------------------------------------------------- 写 v1 的档

def test_written_file_is_gbk_with_crlf_and_the_v1_key_order(tmp_path):
    path = archive.write_index(tmp_path, [sample(1), sample(2, pnl=1200.0)],
                               record_num=2)
    raw = path.read_bytes()
    text = raw.decode("gbk")                       # 必须是 GBK（v1 用它读）
    assert "\r\n" in text and "\n" not in text.replace("\r\n", "")
    assert text.startswith("[System]\r\nRecordNum=2\r\n")
    lines = [line for line in text.split("\r\n") if line]
    assert lines[:10] == [
        "[System]", "RecordNum=2", "[JyData1]",
        "JyDate=2026-11-21", "StartDate=20130308", "Startid=121",
        "EndDate=20140624", "FileName=jyRec1.ini", "CSZJ=100000", "YkNum=594",
    ]
    assert text.endswith("\r\n")


def test_record_num_only_grows(tmp_path):
    """中间删过记录时重算会把计数器改小 → 下次分配撞号（v1 注释里同一个坑）。"""
    path = archive.write_index(tmp_path, [sample(1)], record_num=9)
    assert "RecordNum=9" in path.read_text(encoding="gbk")
    # 现存最大编号比 RecordNum 还大时取大的那个
    path = archive.write_index(tmp_path, [sample(12)], record_num=3)
    assert "RecordNum=12" in path.read_text(encoding="gbk")


def test_round_trip_through_my_own_reader(tmp_path):
    records = [sample(1), sample(2, pnl=1200.0, initial_cash=50000.0)]
    archive.write_index(tmp_path, records, record_num=2)
    again, record_num = archive.load_index(tmp_path)
    assert record_num == 2
    assert [r.row()[:3] + r.row()[4:] for r in again] == \
           [r.row()[:3] + r.row()[4:] for r in sorted(records, key=lambda x: -x.number)]


# ---------------------------------------------------------------- 与 v1 互读

def _v1_records():
    """只读 import v1 的 `yifei_clone.records`（`v1_golden.V1_ROOT` 那套桥）。"""
    if V1_ROOT is None:
        pytest.skip("本机没有 v1 仓库（跳过黄金对照）")
    root = str(V1_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    from yifei_clone import records as v1_records  # noqa: PLC0415 — 延迟 import
    return v1_records


def test_v1_reads_what_this_version_writes(tmp_path):
    """**双向兼容的关键一条**：v2 写的 `history.ini` 用 v1 的 `_read_ini` / `load_archives` 读得出来。"""
    v1_records = _v1_records()
    archive.write_index(tmp_path, [sample(1), sample(3, pnl=1200.0, initial_cash=50000.0)],
                        record_num=3)
    path = str(Path(tmp_path) / "history.ini")
    got = v1_records.load_archives(path)
    assert [r.number for r in got] == [3, 1]              # v1 自己也降序
    by_number = {r.number: r for r in got}
    assert by_number[1].jy_date == "2026-11-21"
    assert by_number[1].start_date == 20130308
    assert by_number[1].start_id == 121
    assert by_number[1].end_date == 20140624
    assert by_number[1].file_name == "jyRec1.ini"
    assert by_number[1].initial_cash == 100000.0
    assert by_number[1].pnl == 594.0
    # v1 的 11 列与这一版**只差两处**，都在「v1 根本不填」的格子上：
    # （a）起止日期 v1 打成 8 位原样（`20130308—20140624`），v2 统一成 `YYYY-MM-DD`
    #     （`docs/03` §3「时间戳一律 YYYY-MM-DD」，同一行的训练日期也是这个形状）；
    # （b）第 11 列 `当前状态` v1 恒空（`load_archives` 不读状态），v2 用 `Status` 键。
    by_number[1].days = 313
    v1_row = by_number[1].row()
    v2_row = sample(1, days=313).row()
    assert v1_row[2] == "20130308\u201420140624"
    assert v2_row[2] == "2013-03-08\u20142014-06-24"
    assert v1_row[10] == "" and v2_row[10] == "已完成"
    for index in (0, 1, 3, 4, 5, 6, 7, 8, 9):
        assert v1_row[index] == v2_row[index], index


def test_v1_writes_what_this_version_reads(tmp_path):
    """反向：v1 的 `save_archives()` 写的文件，本版列得出来、11 列正确。"""
    v1_records = _v1_records()
    path = str(Path(tmp_path) / "history.ini")
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    v1_records.save_archives(path, [
        v1_records.ArchiveRecord(number=5, jy_date="2026-11-18", start_date=20180102,
                                 start_id=333, end_date=20191231, file_name="jyRec5.ini",
                                 initial_cash=200000.0, pnl=-1234.0),
    ], record_num=5)
    records, record_num = archive.load_index(tmp_path)
    assert record_num == 5
    assert len(records) == 1
    row = records[0].row()
    assert row[:3] == ["B5", "2026-11-18", "2018-01-02\u20142019-12-31"]
    assert row[4:7] == ["200000元", "198766元", "亏"]
    assert records[0].status == archive.STATUS_DONE       # v1 不写 Status → 默认「已完成」
    assert records[0].has_detail is False


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

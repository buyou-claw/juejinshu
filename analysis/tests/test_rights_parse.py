# -*- coding: utf-8 -*-
"""`juejinshu/data/rights.py` 解析层的纯逻辑用例（票 04）。

判据只钉**外部行为**：给一份 `RIGHTS.IDX`/`RIGHTS.DAT` 的字节，解出来的代码、区间、
四类字段、账平不账平，与「拿这只票的全部除权事件」对不对。夹具在 `tmp_path` 里现造，
不碰 2 MB 真表、不把二进制塞进 git（与 `pack_lab` 同一个路子）。

真表那一组（`requires_rights`）只在有 `$JJS_RIGHTS_ROOT` / `$YF_DATA_ROOT` 的机器上跑：
它是「52 字节头而不是 304」这条结论的现场证据，别的机器跳过。
"""
from __future__ import annotations

import os
import struct

import pytest

from juejinshu.data import rights as rt

pytestmark = pytest.mark.domain

#: 真表读数（2026-12-05 侦察 + 本模块复算，`_notes/release-1.0/rights-format.md`）
REAL_ENTRIES = 3773
REAL_RECORDS = 48343
REAL_PLACEHOLDERS = 58


def rights_root() -> str | None:
    """本机有没有真表（只看两个环境变量，不猜路径 —— 测试不该硬编码厂商目录）。"""
    for name in ("JJS_RIGHTS_ROOT", "YF_DATA_ROOT"):
        raw = os.environ.get(name, "").strip()
        if not raw:
            continue
        try:
            return rt.find_rights_dir(raw)
        except rt.RightsFormatError:
            continue
    return None


requires_rights = pytest.mark.skipif(rights_root() is None,
                                     reason="本机没有原版除权表（设 $YF_DATA_ROOT 再跑）")


# ---------------------------------------------------------------- 夹具

def build_dat(records, free: bytes = b"") -> bytes:
    """`[(date, song, pei_r, pei_p, div), …]` → `RIGHTS.DAT` 的字节。

    `free` 填进每条记录的空闲区（真表里那 22 字节是残字），用来证明解析器**不读**它。
    """
    blob = bytearray(b"\x00" * rt.DAT_HEADER)
    for record in records:
        blob += struct.pack("<5I", *record)
        blob += free[:rt.RECORD_FREE].ljust(rt.RECORD_FREE, b"\x00")
    return bytes(blob)


def build_idx(spans, empty_slots: int = 4) -> bytes:
    """`[(count, code), …]` → `RIGHTS.IDX` 的字节（区间首尾相接，与真表同形状）。"""
    blob = bytearray(b"\x00" * rt.IDX_HEADER)
    blob += b"\x00" * (rt.IDX_RECORD * empty_slots)
    cursor = 0
    for count, code in spans:
        blob += struct.pack("<HIIII", count, code, 0, cursor, cursor + count)
        cursor += count
    return bytes(blob)


def build_table(entries: dict[int, list[tuple[int, int, int, int, int]]],
                free: bytes = b"") -> rt.RightsTable:
    """`{代码: [(date, song, pei_r, pei_p, div), …]}` → `RightsTable`（代码按给定顺序）。"""
    spans, records = [], []
    for code, rows in entries.items():
        spans.append((len(rows), code))
        records.extend(rows)
    return rt.parse_table(build_idx(spans), build_dat(records, free), "synthetic")


# ---------------------------------------------------------------- 索引

def test_parse_index_skips_the_four_empty_slots_and_keeps_the_intervals():
    entries = {600000: [(20020822, 5000, 0, 0, 2000), (20090609, 4000, 0, 0, 2300)],
               1: [(20001106, 0, 3000, 8000, 0)]}
    index = rt.parse_index(build_idx([(len(rows), code) for code, rows in entries.items()]))

    assert index.entries == 2                      # 4 个空槽不算条目
    assert index.slots == 6
    assert index.order == (600000, 1)
    assert index.span(600000) == (0, 2)
    assert index.span(1) == (2, 1)
    assert index.total_records == 3


def test_parse_index_rejects_a_body_that_is_not_a_multiple_of_eighteen():
    raw = b"\x00" * rt.IDX_HEADER + b"\x00" * (rt.IDX_RECORD + 3)
    with pytest.raises(rt.RightsFormatError, match="整数倍"):
        rt.parse_index(raw, "odd.idx")


def test_parse_index_rejects_end_that_is_not_start_plus_count():
    raw = bytearray(build_idx([(2, 600000)]))
    struct.pack_into("<I", raw, rt.IDX_HEADER + 4 * rt.IDX_RECORD + 14, 99)   # end
    with pytest.raises(rt.RightsFormatError, match="end"):
        rt.parse_index(bytes(raw), "bad.idx")


def test_parse_index_rejects_a_code_that_appears_twice():
    raw = build_idx([(1, 600000), (1, 600000)])
    with pytest.raises(rt.RightsFormatError, match="两次"):
        rt.parse_index(raw)


# ---------------------------------------------------------------- 记录

def test_parse_records_reads_five_u32_and_ignores_the_free_area():
    """空闲区填满可打印残字也别当字段；派息必须按 u32 读（茅台 308,760 会截断）。"""
    junk = b'4CAABDFCE1:9E2A6F"'
    table = build_table({600519: [(20020725, 1000, 0, 0, 6000),
                                  (20240619, 0, 0, 0, 308760)]}, free=junk)
    first, second = table.records_of("sh600519")
    assert (first.date, first.song, first.div) == (20020725, 1000, 6000)
    assert second.div == 308760                    # u16 会给出 46616
    assert second.date == 20240619


def test_parse_records_rejects_a_truncated_record_area():
    raw = build_dat([(20240102, 0, 0, 0, 100)])[:-1]
    with pytest.raises(rt.RightsFormatError, match="整数倍"):
        rt.parse_records(raw, "cut.dat")


def test_placeholder_ignores_the_rights_price_field():
    """只有配股价、没有配股比例的那一条也是占位（`ratio` 恒 1，不是事件）。"""
    assert rt.RightsRecord(20000101, 0, 0, 8800, 0).is_placeholder
    assert not rt.RightsRecord(20000101, 0, 0, 8800, 1).is_placeholder
    assert not rt.RightsRecord(20000101, 0, 1000, 0, 0).is_placeholder


def test_describe_writes_the_human_scheme():
    record = rt.RightsRecord(20060525, 12400, 0, 0, 44320)
    assert record.describe() == "送 12.4、派 44.32"
    assert rt.RightsRecord(20001106, 0, 3000, 8000, 0).describe() == "配 3@8"


# ---------------------------------------------------------------- 账要平

def test_parse_table_rejects_an_index_that_does_not_add_up_to_the_records():
    """这就是「52 字节头」与「304 字节头」两种读法的唯一判据：少了 6 条立刻红。"""
    idx = build_idx([(2, 600000)])
    dat = build_dat([(20240102, 0, 0, 0, 100), (20250102, 0, 0, 0, 200),
                     (20260102, 0, 0, 0, 300)])           # 多出一条没人认领
    with pytest.raises(rt.RightsFormatError, match="48343|条"):
        rt.parse_table(idx, dat)


def test_parse_table_rejects_a_gap_between_two_entries():
    idx = bytearray(build_idx([(1, 600000), (1, 600001)]))
    base = rt.IDX_HEADER + 5 * rt.IDX_RECORD          # 第二条槽（4 个空槽之后）
    struct.pack_into("<I", idx, base + 10, 5)         # start = 5（应接在 1 之后）
    struct.pack_into("<I", idx, base + 14, 6)         # end = 6（保持 end == start+count）
    with pytest.raises(rt.RightsFormatError, match="不接"):
        rt.parse_table(bytes(idx), build_dat([(20240102, 0, 0, 0, 100)] * 2))


# ---------------------------------------------------------------- 按代码取事件

def test_records_of_refuses_the_index_number_of_the_other_market():
    """`sh000001`（上证指数）与 `sz000001`（平安银行）裸号都是 1：指数不能借银行的分红。"""
    table = build_table({1: [(20130620, 6000, 0, 0, 1700)]})
    assert len(table.records_of("sz000001")) == 1
    assert table.records_of("sh000001") == ()
    assert table.has("sz000001") and not table.has("sh000001")


@pytest.mark.parametrize("code", ["600000", "sh600000", "SH600000", 600000])
def test_records_of_accepts_bare_digits_and_prefixed_codes(code):
    table = build_table({600000: [(20240710, 0, 0, 0, 12000)]})
    assert len(table.records_of(code)) == 1


def test_records_of_returns_an_empty_tuple_for_an_unknown_code():
    table = build_table({600000: [(20240710, 0, 0, 0, 12000)]})
    assert table.records_of("sh600519") == ()
    assert table.records_of("nonsense") == ()
    assert table.codes == ("sh600000",)


def test_find_rights_dir_accepts_three_shapes_and_refuses_the_rest(tmp_path):
    root = tmp_path / "pack"
    (root / "stockdata").mkdir(parents=True)
    for name in ("RIGHTS.IDX", "RIGHTS.DAT"):
        (root / "stockdata" / name).write_bytes(b"\x00" * rt.DAT_HEADER)
    assert rt.find_rights_dir(str(root)) == str(root / "stockdata")
    assert rt.find_rights_dir(str(root / "stockdata")) == str(root / "stockdata")
    with pytest.raises(rt.RightsFormatError):
        rt.find_rights_dir(str(tmp_path))


# ---------------------------------------------------------------- 真表

@requires_rights
def test_the_vendor_tables_keep_the_index_account_balanced():
    """真表：3,773 只 / 48,343 条 / 58 条全 0 占位（账必须平）。"""
    table = rt.load_table(rights_root())
    assert table.entries == REAL_ENTRIES
    assert len(table.records) == REAL_RECORDS
    assert sum(1 for record in table.records if record.is_placeholder) == REAL_PLACEHOLDERS
    assert table.index.slots == 3777
    assert table.index.total_records == REAL_RECORDS


@requires_rights
def test_the_vendor_records_decode_to_the_published_schemes():
    """抽 6 条与公开分红方案对得上的记录（`rights-format.md` §1.3 的 dump）。"""
    table = rt.load_table(rights_root())
    assert (20020822, 5000, 0, 0, 2000) in [(r.date, r.song, r.pei_r, r.pei_p, r.div)
                                            for r in table.records_of("sh600000")]
    assert (20060525, 12400, 0, 0, 44320) in [(r.date, r.song, r.pei_r, r.pei_p, r.div)
                                              for r in table.records_of("sh600519")]
    assert (20001106, 0, 3000, 8000, 0) in [(r.date, r.song, r.pei_r, r.pei_p, r.div)
                                            for r in table.records_of("sz000001")]
    assert (20230426, 8000, 0, 0, 25200) in [(r.date, r.song, r.pei_r, r.pei_p, r.div)
                                             for r in table.records_of("sz300750")]
    # 指数没有记录、B 股/北交所整类没有 —— 「没有就取 1.0」，不许猜
    assert table.records_of("sh000001") == ()
    assert len(table.records_of("sh600000")) == 26
    assert len(table.records_of("sh600519")) == 29

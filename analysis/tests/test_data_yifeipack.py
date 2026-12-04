# -*- coding: utf-8 -*-
"""原版包读取模块（`juejinshu/data/yifeipack.py`）的纯逻辑用例（票 02）。

判据只钉**外部行为**：给一份 `.idx`/`.dat` 字节，解析出来的票、天、根、时间与偏移对不对；
同号不同市能不能按包分开；股本表能不能解出「百股 → 股」的换手率。夹具在 `tmp_path` 里
现造（`pack_lab`），不碰真包、不把二进制塞进 git。
"""
from __future__ import annotations

import os
import struct

import pytest

from juejinshu.data import yifeipack as yp

from pack_lab import (DAY_BARS, PACK_DAYS, PACK_KEYS, STOCKTABLE, build_packs,
                      day_bars, write_pack)

pytestmark = pytest.mark.domain


# ---------------------------------------------------------------- 索引解析

def test_parse_index_reads_the_directory_and_the_day_spans(tmp_path):
    min5 = tmp_path / "min5"
    days = PACK_DAYS["fv2000"]
    write_pack(min5, "fv2000", {600000: {day: day_bars(20.0, i, DAY_BARS[i % 2])
                                         for i, day in enumerate(days)}})
    index = yp.load_index(str(min5 / "fv2000.idx"))
    assert index.magic == yp.MAGIC_YEARLY
    assert index.n_stocks == 1
    assert index.start == days[0] and index.end == days[-1]
    assert index.keys == (600000,)
    spans = index.blocks[600000]
    assert [span.date for span in spans] == list(days)
    assert [span.bars for span in spans] == [48, 24, 48, 24, 48]
    # 数据段是连续的：第二天的偏移 = 第一天根数 × 22
    assert spans[1].offset == spans[0].bars * yp.BAR_ENTRY
    assert index.total_bars() == sum(span.bars for span in spans)


def test_parse_index_rejects_a_bad_magic():
    raw = b"XXXXXX" + struct.pack("<7I", 20000104, 20000110, 1, 0, 0, 0, 0)
    with pytest.raises(yp.PackFormatError, match="魔数"):
        yp.parse_index(raw, "bad.idx")


def test_parse_index_rejects_a_truncated_directory(tmp_path):
    min5 = tmp_path / "min5"
    write_pack(min5, "fv2000", {600000: {20000104: day_bars(20.0, 0, 48)}})
    raw = (min5 / "fv2000.idx").read_bytes()
    with pytest.raises(yp.PackFormatError):
        yp.parse_index(raw[:-40], "cut.idx")


def test_parse_index_rejects_a_day_section_that_is_not_a_multiple_of_ten(tmp_path):
    min5 = tmp_path / "min5"
    write_pack(min5, "fv2000", {600000: {20000104: day_bars(20.0, 0, 48)}})
    raw = bytearray((min5 / "fv2000.idx").read_bytes())
    # 目录里第一条的 s2_len 加 3 字节（34 + 4 + 1 + 4 = 第 43 字节处是 u16）
    struct.pack_into("<H", raw, 34 + 4 + 1 + 4, 13)
    with pytest.raises(yp.PackFormatError, match="不是"):
        yp.parse_index(bytes(raw), "odd.idx")


def test_pack_paths_are_sorted_and_find_min5_accepts_three_shapes(tmp_path):
    root = build_packs(tmp_path)
    min5 = root / "stockdata" / "min5"
    names = [os.path.basename(path) for path in yp.pack_paths(str(min5))]
    # `pack_paths` 只按**文件名**排（`fv2002` 排在 `fvn2001` 前面），扫描顺序另算
    assert names == sorted(names) == ["fv2000.idx", "fv2002.idx", "fvn2001.idx"]
    with yp.PackSource(str(root)) as source:
        assert [os.path.basename(path) for path in source.files] == [
            "fv2000.idx", "fvn2001.idx", "fv2002.idx"], "扫描顺序按覆盖起始日"
    assert yp.find_min5(str(root)) == str(min5)
    assert yp.find_min5(str(min5)) == str(min5)
    assert yp.find_min5(str(root / "stockdata")) == str(min5)
    with pytest.raises(yp.PackFormatError):
        yp.find_min5(str(tmp_path / "nope"))


# ---------------------------------------------------------------- 单根

def test_bar_time_and_unpack_bar_follow_the_library_convention():
    raw = struct.pack("<H4fI", 0x0923, 10.0, 11.0, 9.0, 10.5, 100)
    assert yp.bar_time(0x0923) == 935
    assert yp.bar_time(0x0F00) == 1500
    assert yp.unpack_bar(raw) == (935, 10.0, 11.0, 9.0, 10.5, 100.0)


def test_iter_day_bars_refuses_a_short_blob():
    span = yp.DaySpan(20000104, 0, 2)
    with pytest.raises(yp.PackFormatError, match="目录说"):
        list(yp.iter_day_bars(b"\x00" * 22, span))


# ---------------------------------------------------------------- 证券表 / 同号不同市

def test_parse_stocktable_keeps_both_markets_for_the_same_number():
    table = yp.parse_stocktable(STOCKTABLE)
    assert [ref.code for ref in table[1]] == ["sh000001", "sz000001"]
    assert table[600000][0].name == "浦发银行"
    assert yp.parse_stocktable(",,\n垃圾行\nsh600000\n") == {}


def test_guess_market_matches_the_v1_rule():
    assert yp.guess_market(600000) == "sh"
    assert yp.guess_market(688368) == "sh"
    assert yp.guess_market(999999) == "sh"
    assert yp.guess_market(1) == "sz"
    assert yp.guess_market(300186) == "sz"
    assert yp.guess_market(150008) == "sz"


def test_pick_candidate_uses_the_price_and_volume_probe():
    candidates = yp.parse_stocktable(STOCKTABLE)[1]
    assert yp.pick_candidate(candidates, close=3000.0, volume=9_000_000).code == "sh000001"
    assert yp.pick_candidate(candidates, close=10.0, volume=600).code == "sz000001"
    # 量级既不像指数也不像个股时按「不是指数」走（候选顺序来自证券表，确定性）
    assert yp.pick_candidate(candidates, close=1.0, volume=1.0).code == "sz000001"


# ---------------------------------------------------------------- 股本表

def _finance_bytes(rows: dict[int, tuple[int, int, int]]) -> tuple[bytes, bytes]:
    """造 `FINANCE.IDX` / `FINANCE.dat`：索引 10 B 前缀 + 每条 `<code, offset, count>`。"""
    index = bytearray(10)
    data = bytearray()
    for code, entries in rows.items():
        offset = len(data) // yp.FIN_REC_SIZE
        data += struct.pack("<4I", entries[0], entries[0], entries[1], entries[2])
        data += b"\x00" * (yp.FIN_REC_SIZE - 16)
        index += struct.pack("<IIH", code, offset, 1)
    return bytes(index), bytes(data)


def test_parse_finance_reads_the_last_record_and_turnover_is_in_hands():
    index, data = _finance_bytes({600000: (20121231, 18_653_470, 18_653_470)})
    caps = yp.parse_finance(index, data)
    assert caps[600000].floating == 18_653_470
    assert yp.float_shares(caps[600000]) == pytest.approx(1_865_347_000.0)
    # 换手率% = 成交量(手) × 100 / 流通股本(百股) × 100
    assert yp.turnover_pct(1_000.0, caps[600000]) == pytest.approx(1_000 * 100 / 1_865_347_000 * 100)
    assert yp.turnover_pct(1_000.0, None) == 0.0


# ---------------------------------------------------------------- 包集合

def test_pack_source_splits_the_same_number_per_pack(tmp_path):
    root = build_packs(tmp_path)
    with yp.PackSource(str(root)) as source:
        source.scan()
        assert source.codes == ("sh000001", "sh600000", "sh600601", "sz000001")
        # 裸号 1 在 2001 那个包里是指数，在 2000 / 2002 两个包里是个股
        assert [os.path.basename(source.files[ref.pack])
                for ref in source.refs("sh000001")] == ["fvn2001.idx"]
        assert [os.path.basename(source.files[ref.pack])
                for ref in source.refs("sz000001")] == ["fv2000.idx", "fv2002.idx"]
        assert source.name_of("sz000001") == "平安银行"


def test_pack_source_expectations_and_records(tmp_path):
    root = build_packs(tmp_path)
    with yp.PackSource(str(root)) as source:
        expect = source.expect("sh600601")          # 只有 2000 与 2002 两个包
        assert (expect.days, expect.bars) == (10, 384)
        assert expect.first == 20000104 and expect.last == 20020110
        counts = source.day_counts("sh600601")
        assert [bars for _date, bars in counts] == [48, 24, 48, 24, 48] * 2
        records = source.records("sh600601")
        assert len(records) == 384
        # 排序：(date, time) 升序，首根 09:35、末根 15:00
        assert records[0][:2] == (20000104, 935)
        assert records[-1][:2] == (20020110, 1500)
        _date, _moment, o, h, l, c, _v = records[0]
        assert (o, h, l) == pytest.approx((8.0, 8.2, 7.9))
        assert c == pytest.approx(8.05)


def test_pack_source_reports_keys_missing_from_the_stocktable(tmp_path):
    min5 = tmp_path / "packs" / "stockdata" / "min5"
    write_pack(min5, "fv2000", {123456: {20000104: day_bars(5.0, 0, 48)}})
    (min5.parent / "stocktable.txt").write_text(STOCKTABLE, encoding="gbk")
    with yp.PackSource(str(tmp_path / "packs")) as source:
        source.scan()
        assert source.unknown_keys == (123456,)
        # 证券表里没有的裸号按 `guess_market` 兜底（v1 那条规则的最后一档是 sz）
        assert source.codes == ("sz123456",)

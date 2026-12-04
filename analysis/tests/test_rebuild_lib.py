# -*- coding: utf-8 -*-
"""票 02 的主证据：重建脚本**幂等**、中断后重跑 == 一次跑完、部分写入必重写。

三类夹具场景（票面要求的一条不落）：

1. **全部成功** —— 空库 + 合成源包 → 全建起来，`--check` 退 0；
2. **跑到一半中断** —— `--stop-after 1` 中断（退出码 75）后重跑，与一次跑完**逐字节一致**；
3. **只有部分月份** —— `sh600601` 只出现在 2000 / 2002 两个包里，不能当成「缺 2001」；

外加两类病态现场：

4. **部分写入 / 截断** —— 人为截断 `.bin.z` + 删索引行，重跑必须重写成**同一份字节**；
5. **`progress.jsonl` 说 ok 也不算数** —— 它是线索不是结论。

合成包在 `tmp_path` 里现造（`pack_lab`），不进 git、不碰 14.5 GB 真包；整份文件跑在
`--lane fast`（纯逻辑，不起内核、不起浏览器）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import struct
import zlib
from pathlib import Path

import pytest

from tools import rebuild_lib as rb

from pack_lab import (DAY_BARS, PACK_DAYS, PACK_KEYS, artifact_snapshot, build_packs,
                      decompress, empty_lib, index_digest, lib_file, meta_counts,
                      payload_ext, payload_rows, snapshot)

pytestmark = pytest.mark.domain

#: 每只票该有几个包（夹具表；**不由被测代码算**）
CODE_PACKS = {
    "sh600000": ("fv2000", "fvn2001", "fv2002"),
    "sh600601": ("fv2000", "fv2002"),
    "sz000001": ("fv2000", "fv2002"),
    "sh000001": ("fvn2001",),
}
#: 每个包 5 个交易日，每天的根数在 48 / 24 之间交替
BARS_PER_PACK = sum(DAY_BARS[i % 2] for i in range(5))
TOTAL_BARS = BARS_PER_PACK * sum(len(packs) for packs in CODE_PACKS.values())
TOTAL_DAYS = 5 * sum(len(packs) for packs in CODE_PACKS.values())


@pytest.fixture()
def packs(tmp_path: Path) -> Path:
    return build_packs(tmp_path)


def expected_bars(code: str) -> int:
    return BARS_PER_PACK * len(CODE_PACKS[code])


def run(packs: Path, lib: Path, *args: str) -> int:
    return rb.main(["--pack-root", str(packs), "--out", str(lib), *args])


def build_lib(packs: Path, lib: Path) -> Path:
    assert run(packs, lib, "--all") == rb.EXIT_OK
    return lib


# ---------------------------------------------------------------- 1 全部成功

def test_every_code_is_rebuilt_from_the_packs(tmp_path, packs):
    lib = empty_lib(tmp_path)
    assert run(packs, lib, "--all") == rb.EXIT_OK

    for code, packs_of_code in CODE_PACKS.items():
        state = rb.decode_file(str(lib_file(lib, "bars", code)))
        assert state.ok, (code, state.reason)
        assert state.n == expected_bars(code)
        rows = payload_rows(decompress(lib_file(lib, "bars", code)))
        assert rows[0][1] == 935 and rows[-1][1] == 1500
        daily = rb.decode_file(str(lib_file(lib, "daily", code)))
        assert daily.ok and daily.n == 5 * len(packs_of_code)

    digest = index_digest(lib)
    assert [row[0] for row in digest["minute_range"]] == sorted(CODE_PACKS)
    assert sum(row[4] for row in digest["minute_range"]) == TOTAL_BARS
    assert len(digest["minute_day"]) == TOTAL_DAYS
    assert len(digest["daily_range"]) == len(CODE_PACKS)
    assert digest["trade_day"][0] == (20000104, 0)

    meta = json.loads((lib / "meta.json").read_text(encoding="utf-8"))
    assert meta["codes"] == len(CODE_PACKS) and meta["total_bars"] == TOTAL_BARS
    assert meta["trade_days"] == 15
    assert meta["daily"]["codes"] == len(CODE_PACKS)
    assert meta["daily"]["total_bars"] == TOTAL_DAYS
    # zip_bytes 是 `bars/` 的真实字节和（不是本次运行的累加器）
    assert meta["zip_bytes"] == sum((lib / "bars" / name).stat().st_size
                                    for name in os.listdir(lib / "bars"))

    assert run(packs, lib, "--check", "--all") == rb.EXIT_OK


# ---------------------------------------------------------------- 2 中断后重跑

def test_interrupted_run_converges_to_the_same_bytes_as_one_shot(tmp_path, packs):
    one_shot = build_lib(packs, empty_lib(tmp_path / "one"))

    two = tmp_path / "two"
    two.mkdir()
    assert run(packs, two, "--all", "--stop-after", "1") == rb.EXIT_STOPPED
    assert len(os.listdir(two / "bars")) == 1, "中断时只该写完第一只票"
    assert len(os.listdir(two / "daily")) == 1

    assert run(packs, two, "--all") == rb.EXIT_OK

    assert artifact_snapshot(two) == artifact_snapshot(one_shot)
    assert index_digest(two) == index_digest(one_shot)
    assert meta_counts(two) == meta_counts(one_shot)
    meta_a = json.loads((one_shot / "meta.json").read_text(encoding="utf-8"))
    meta_b = json.loads((two / "meta.json").read_text(encoding="utf-8"))
    for key in ("codes", "total_bars", "zip_bytes", "trade_days"):
        assert meta_a[key] == meta_b[key]
    assert meta_a["daily"]["total_bars"] == meta_b["daily"]["total_bars"]


# ---------------------------------------------------------------- 3 只有部分月份

def test_a_code_with_only_some_months_is_not_reported_as_a_gap(tmp_path, packs):
    lib = empty_lib(tmp_path)
    assert run(packs, lib, "--all") == rb.EXIT_OK

    rows = payload_rows(decompress(lib_file(lib, "bars", "sh600601")))
    dates = sorted({row[0] for row in rows})
    assert dates == sorted(PACK_DAYS["fv2000"] + PACK_DAYS["fv2002"])
    assert 2001 not in {date // 10000 for date in dates}
    # 「没有的那一年」不是缺口：这只票本来就只有那两个包的数据
    assert run(packs, lib, "--check", "--all") == rb.EXIT_OK


# ---------------------------------------------------------------- 4 部分写入

def test_truncated_files_are_detected_and_rewritten_to_the_same_bytes(tmp_path, packs):
    pristine = build_lib(packs, empty_lib(tmp_path / "pristine"))
    damaged = tmp_path / "damaged"
    damaged.mkdir()
    for name in ("bars", "daily"):
        (damaged / name).mkdir()
        for path in (pristine / name).iterdir():
            (damaged / name / path.name).write_bytes(path.read_bytes())
    for name in ("coverage.db", "daily.db", "meta.json", "rebuild-ledger.jsonl"):
        (damaged / name).write_bytes((pristine / name).read_bytes())

    # ① 截断两个文件（模拟写到一半崩掉）；② 删一只票的索引行（文件与库之间崩过）
    for kind, code in (("bars", "sh600000"), ("daily", "sh600601")):
        path = lib_file(damaged, kind, code)
        path.write_bytes(path.read_bytes()[: max(8, path.stat().st_size // 2)])
    conn = sqlite3.connect(str(damaged / "coverage.db"))
    conn.execute("DELETE FROM minute_day WHERE code='sz000001'")
    conn.execute("DELETE FROM minute_range WHERE code='sz000001'")
    conn.commit()
    conn.close()
    # ③ 旧账本说这些票都 ok —— 它只是线索，不是结论
    (damaged / "progress.jsonl").write_text(
        "".join(json.dumps({"code": code, "ok": True}) + "\n"
                for code in CODE_PACKS), encoding="utf-8")

    assert run(packs, damaged, "--check", "--all") == rb.EXIT_GAP
    assert run(packs, damaged, "--all") == rb.EXIT_OK
    assert artifact_snapshot(damaged) == artifact_snapshot(pristine)
    assert index_digest(damaged) == index_digest(pristine)
    assert meta_counts(damaged) == meta_counts(pristine)
    assert run(packs, damaged, "--check", "--all") == rb.EXIT_OK


def test_check_reports_the_missing_segment_and_the_exit_code(tmp_path, packs, capsys):
    lib = empty_lib(tmp_path)
    assert run(packs, lib, "--check", "--all") == rb.EXIT_GAP
    out = capsys.readouterr().out
    assert f"分钟缺口 {TOTAL_BARS:,} 根 / {len(CODE_PACKS)} 只票" in out
    assert "20000104..20020110" in out            # sh600000 的整段
    assert "20010102..20010108" in out            # sh000001 只有 2001 那一段
    assert "退出码 1" in out
    assert "progress.jsonl" not in out            # 没有线索文件时不多话


def test_check_reports_the_daily_gap_in_days_not_in_minute_bars(tmp_path, packs, capsys):
    """票 03 的口径修正：日线缺口按**交易日**报，另附「那些天背后的 5 分钟根数」。

    票 02 打印的 `270,142,195 根` 是分钟根数，读起来像日线少了 2.7 亿根；库里日线总量
    才 1,400 万根（每票的去重交易日数之和）。两个数都留着，但标签必须分开。
    """
    lib = empty_lib(tmp_path)
    assert run(packs, lib, "--check", "--all") == rb.EXIT_GAP
    out = capsys.readouterr().out
    assert f"日线缺口 {TOTAL_DAYS:,} 天 / {len(CODE_PACKS)} 只票" in out
    assert f"5 分钟根数是 {TOTAL_BARS:,}" in out
    assert "不是日线根数" in out


# ---------------------------------------------------------------- 4b 交易日历

CAL_DAYS = sorted({day for days in PACK_DAYS.values() for day in days})


def test_trade_day_follows_the_calendar_and_drops_a_stray_saturday(tmp_path, packs):
    """`calendar.json` 是权威：数据里多出来的周六不进 `trade_day`（票 03 的 D 断言）。

    真库的 `20100327`（周六）只有 `sz002211` 一只、48 根，回填消不掉（源包就那样）。
    日历**区间内**、日历里没有的日期只报出来并从 `trade_day` 里删掉 —— 否则 D 永远红。
    夹具把日历补到 2010-03-26 / 03-29（那两天没有数据，但日历说是交易日，照日历写）。
    """
    lib = build_lib(packs, empty_lib(tmp_path))
    calendar = sorted(CAL_DAYS + [20100326, 20100329])
    (lib / "calendar.json").write_text(json.dumps(calendar), encoding="utf-8")
    conn = sqlite3.connect(str(lib / "coverage.db"))
    try:
        conn.execute("INSERT INTO minute_day(code, date, bars) VALUES(?,?,?)",
                     ("sh600000", 20100327, 48))
        conn.execute("INSERT INTO trade_day(date, prev) VALUES(?,?)", (20100327, 20100326))
        conn.commit()
        inserted, updated, removed, dropped = rb.sync_trade_day(conn, dry_run=False,
                                                                lib=str(lib))
        days = [row[0] for row in conn.execute("SELECT date FROM trade_day ORDER BY date")]
        prevs = [row[0] for row in conn.execute("SELECT prev FROM trade_day ORDER BY date")]
    finally:
        conn.close()
    assert 20100327 not in days
    assert dropped == [20100327]
    assert days == calendar
    assert prevs[0] == 0 and prevs[1:] == calendar[:-1]
    assert (inserted, updated, removed) == (2, 0, 1)   # 加 03-26 / 03-29，删掉周六


def test_trade_day_keeps_dates_after_the_calendar_ends(tmp_path, packs):
    """日历陈旧时新数据不能丢：日历末日**之后**的日期照旧补进 `trade_day`。"""
    lib = build_lib(packs, empty_lib(tmp_path))
    (lib / "calendar.json").write_text(json.dumps(CAL_DAYS), encoding="utf-8")
    conn = sqlite3.connect(str(lib / "coverage.db"))
    try:
        conn.execute("INSERT INTO minute_day(code, date, bars) VALUES(?,?,?)",
                     ("sh600000", 20020111, 48))
        conn.commit()
        inserted, _updated, _removed, dropped = rb.sync_trade_day(conn, dry_run=False,
                                                                  lib=str(lib))
        days = [row[0] for row in conn.execute("SELECT date FROM trade_day ORDER BY date")]
    finally:
        conn.close()
    assert days == sorted(CAL_DAYS + [20020111])
    assert dropped == []
    assert inserted == 1


def test_trade_day_falls_back_to_minute_day_without_a_calendar(tmp_path, packs):
    lib = build_lib(packs, empty_lib(tmp_path))
    conn = sqlite3.connect(str(lib / "coverage.db"))
    try:
        _ins, _upd, _rem, dropped = rb.sync_trade_day(conn, dry_run=False, lib=str(lib))
        days = [row[0] for row in conn.execute("SELECT date FROM trade_day ORDER BY date")]
    finally:
        conn.close()
    assert days == CAL_DAYS
    assert dropped == []


# ---------------------------------------------------------------- 5 幂等

def test_second_run_touches_nothing(tmp_path, packs):
    lib = build_lib(packs, empty_lib(tmp_path))
    first = snapshot(lib)
    assert run(packs, lib, "--all") == rb.EXIT_OK
    second = snapshot(lib)
    assert second == first, sorted(
        name for name in set(first) | set(second) if first.get(name) != second.get(name))


def test_two_independent_builds_are_byte_identical(tmp_path, packs):
    a = build_lib(packs, empty_lib(tmp_path / "a"))
    b = build_lib(packs, empty_lib(tmp_path / "b"))
    assert artifact_snapshot(a) == artifact_snapshot(b)
    assert index_digest(a) == index_digest(b)
    assert meta_counts(a) == meta_counts(b)


# ---------------------------------------------------------------- 6 日线口径

def test_daily_is_aggregated_from_the_same_minutes(tmp_path, packs):
    lib = build_lib(packs, empty_lib(tmp_path))
    minutes = payload_rows(decompress(lib_file(lib, "bars", "sh600000")))
    payload = decompress(lib_file(lib, "daily", "sh600000"))
    rows = payload_rows(payload)
    ext = payload_ext(payload)
    assert len(rows) == 15
    by_day: dict[int, list[tuple]] = {}
    for row in minutes:
        by_day.setdefault(row[0], []).append(row)
    for (date, _moment, o, h, l, c, v), (_turnover, _ratio, pre_close, _shares) in zip(rows, ext):
        bars = by_day[date]
        assert o == pytest.approx(bars[0][2])
        assert h == pytest.approx(max(bar[3] for bar in bars))
        assert l == pytest.approx(min(bar[4] for bar in bars))
        assert c == pytest.approx(bars[-1][5])
        assert v == pytest.approx(sum(bar[6] for bar in bars))
        assert pre_close > 0
    closes = [row[5] for row in rows]
    # pre_close = 上一根的 close（首根回落成自身 open）
    assert ext[0][2] == pytest.approx(rows[0][2])
    assert ext[1][2] == pytest.approx(closes[0])
    assert ext[2][2] == pytest.approx(closes[1])


def test_external_daily_is_kept_when_it_already_covers_the_expected_days(tmp_path, packs):
    """库里那份日线比源包**多**一天（模拟前复权那 30 只）：重算分钟时不许覆盖它。"""
    lib = build_lib(packs, empty_lib(tmp_path))
    daily_path = lib_file(lib, "daily", "sh600000")
    payload = decompress(daily_path)
    _version, _flags, n = struct.unpack_from("<HHI", payload, 4)
    daily_path.write_bytes(zlib.compress(_extend_payload(payload, n, date=19991231), 6))
    before = daily_path.read_bytes()

    bars_path = lib_file(lib, "bars", "sh600000")
    bars_path.write_bytes(bars_path.read_bytes()[:100])      # 逼它重算分钟

    assert run(packs, lib, "--all") == rb.EXIT_OK
    assert rb.decode_file(str(bars_path)).ok
    assert daily_path.read_bytes() == before, "外部口径的日线被覆盖了"
    assert 19991231 in {row[0] for row in payload_rows(decompress(daily_path))}


def test_index_rows_are_repaired_without_rewriting_the_bars(tmp_path, packs):
    lib = build_lib(packs, empty_lib(tmp_path))
    bars_path = lib_file(lib, "bars", "sh600601")
    before = bars_path.stat().st_mtime_ns
    conn = sqlite3.connect(str(lib / "coverage.db"))
    conn.execute("DELETE FROM minute_day WHERE code='sh600601'")
    conn.execute("DELETE FROM minute_range WHERE code='sh600601'")
    conn.commit()
    conn.close()

    assert run(packs, lib, "--all") == rb.EXIT_OK
    assert bars_path.stat().st_mtime_ns == before, "文件没坏，不该重写"
    assert [row for row in index_digest(lib)["minute_range"] if row[0] == "sh600601"]


# ---------------------------------------------------------------- 7 范围 / 只读模式

def test_check_and_dry_run_write_nothing(tmp_path, packs):
    lib = empty_lib(tmp_path)
    assert run(packs, lib, "--check", "--all") == rb.EXIT_GAP
    assert run(packs, lib, "--dry-run", "--all") == rb.EXIT_OK
    assert list(lib.iterdir()) == []


def test_scope_flags_limit_what_gets_written(tmp_path, packs):
    lib = empty_lib(tmp_path)
    assert run(packs, lib, "--codes", "sh600000") == rb.EXIT_OK
    assert sorted(os.listdir(lib / "bars")) == ["sh600000.bin.z"]

    listing = tmp_path / "codes.txt"
    listing.write_text("# 名单\nsh600601  # 行尾注释\n\nsz000001\n", encoding="utf-8")
    assert run(packs, lib, "--codes-from", str(listing)) == rb.EXIT_OK
    assert sorted(os.listdir(lib / "bars")) == [
        "sh600000.bin.z", "sh600601.bin.z", "sz000001.bin.z"]

    assert run(packs, lib, "--all", "--codes", "sh600000") == rb.EXIT_USAGE


def test_stop_after_is_rejected_in_read_only_modes(tmp_path, packs):
    lib = empty_lib(tmp_path)
    assert run(packs, lib, "--check", "--all", "--stop-after", "1") == rb.EXIT_USAGE
    assert list(lib.iterdir()) == []


# ---------------------------------------------------------------- 夹具小工具

def _extend_payload(payload: bytes, n: int, *, date: int) -> bytes:
    """在日线载荷前面插一根 `date`（扩展列与名称区跟着补一份），模拟「外部多一天」。"""
    index_off = 12
    data_off = index_off + n * 12
    ext_off = data_off + n * 20
    head = payload[:12]
    index = payload[index_off:data_off]
    data = payload[data_off:ext_off]
    ext = payload[ext_off:ext_off + n * 16]
    names = payload[ext_off + n * 16:]
    first_name_len = struct.unpack_from("<H", names, 0)[0]
    first_name = names[:2 + first_name_len]

    total = n + 1
    new_head = head[:4] + struct.pack("<HHI", 1, 1, total)
    new_index = bytearray(total * 12)
    new_data = bytearray(total * 20)
    new_ext = bytearray(total * 16)
    struct.pack_into("<III", new_index, 0, date, 0, 0)
    struct.pack_into("<5f", new_data, 0, 1.0, 1.0, 1.0, 1.0, 1.0)
    new_ext[0:16] = ext[0:16]
    for i in range(n):
        d, t, offset = struct.unpack_from("<III", index, i * 12)
        struct.pack_into("<III", new_index, (i + 1) * 12, d, t, (i + 1) * 20)
        new_data[(i + 1) * 20:(i + 1) * 20 + 20] = data[offset:offset + 20]
        new_ext[(i + 1) * 16:(i + 1) * 16 + 16] = ext[i * 16:(i + 1) * 16]
    return (new_head + bytes(new_index) + bytes(new_data) + bytes(new_ext)
            + first_name + names)

"""`data/resource.py`：资源库探测、`summary()`、YF5M 解码（票 03 判据）。

真实数据在 `E:\\ai_project\\trader-pratice\\resource_lib`（只读）；
没资源库的机器上这些测试整体跳过（`pytest.mark.skipif`，见 `v1_golden`）。

**样本一律从训练池里挑**（票 04，`adr/0013`）：库在 2026-11-25 重建过，`sh600000` 的
5 分钟只到 2001-12-31、日线扩展列整片是 0 —— 钉死「这只票 + 20250205」的断言必然红，
而红的原因是数据没了，不是代码错了。期望值也跟着改成**问库现算**：该日根数问
`minute_day_bars()`，整段根数问 `samples.minute_totals()`（同一张索引表），
`pre_close` 问一只**真有扩展列**的票。挑不到样本时 `samples` 会带缺数据清单红，
不静默跳过。
"""
from __future__ import annotations

import json
import sqlite3
import time

import pytest

from juejinshu.data import resource

import samples
from v1_golden import (LIB_PATH, requires_lib, requires_v1, v1_daily,
                       v1_scale_to_daily)

pytestmark = pytest.mark.domain


def _make_lib(path, *, coverage=True, stocks=None):
    path.mkdir(parents=True, exist_ok=True)
    if coverage:
        (path / "coverage.db").write_bytes(b"")
    if stocks is not None:
        (path / "stocks.json").write_text(stocks, encoding="utf-8")
    return path


def RAW_LIB() -> "resource.ResourceLibrary":
    """取数走**库里的原始字节**（`adjust=False`）：v1 黄金对照比的就是那批字节。

    复权是**读时**折算、库内一个字节都不改（`adr/0023` 决定 3），所以「库对不对」这条判据
    仍然只能拿原始序列与 v1 比；折算本身由 `test_adjust_read_path.py` 与
    `tools/scan_lib.py` 的断言 F 管。
    """
    return resource.ResourceLibrary(LIB_PATH, adjust=False)


# ---------------------------------------------------------------- 真值（不经被测代码）

def _measured_symbols() -> int:
    """`stocks.json` 的条数（直接数文件，不经 `ResourceLibrary.stocks()`）。"""
    rows = json.loads((LIB_PATH / "stocks.json").read_text(encoding="utf-8"))
    return sum(1 for row in rows if isinstance(row, dict) and row.get("code"))


def _sql_span(db_name: str, table: str) -> tuple[int, int]:
    """索引表的 `MIN(first), MAX(last)`（一票一行的起止表，直接查，不经 `summary()`）。"""
    uri = (LIB_PATH / db_name).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=2.0)
    try:
        row = con.execute(f"SELECT MIN(first), MAX(last) FROM {table}").fetchone()
    finally:
        con.close()
    assert row and row[0] is not None, f"{db_name}.{table} 是空的"
    return int(row[0]), int(row[1])


def _disk_bytes() -> int:
    """`disk_bytes()` 的口径：顶层五件 + `bars/` + `daily/` 里所有普通文件的和。"""
    total = 0
    for name in ("coverage.db", "daily.db", "stocks.json", "calendar.json", "meta.json"):
        path = LIB_PATH / name
        if path.is_file():
            total += path.stat().st_size
    for sub in ("bars", "daily"):
        for path in (LIB_PATH / sub).iterdir():
            if path.is_file():
                total += path.stat().st_size
    return total


# ---------------------------------------------------------------- 四跳探测

def test_find_with_explicit_path_only_probes_that_path(monkeypatch, tmp_path):
    """给了 `path` 就只看它：不许再往后跳到环境变量里的库。"""
    wanted = _make_lib(tmp_path / "wanted")
    other = _make_lib(tmp_path / "other")
    monkeypatch.setenv("YF_RESOURCE_LIB", str(other))
    found = resource.ResourceLibrary.find(path=wanted)
    assert found is not None and found.path == wanted


def test_find_with_explicit_path_missing_returns_none(monkeypatch, tmp_path):
    other = _make_lib(tmp_path / "other")
    monkeypatch.setenv("YF_RESOURCE_LIB", str(other))
    assert resource.ResourceLibrary.find(path=tmp_path / "nope") is None


def test_find_requires_coverage_db_to_be_a_file(monkeypatch, tmp_path):
    """`coverage.db` 是目录也算没找到（判据是「有那个文件」）。"""
    lib = tmp_path / "lib"
    (lib / "coverage.db").mkdir(parents=True)
    monkeypatch.setenv("JJS_RESOURCE_LIB", str(lib))
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    assert resource.find_resource_lib() is None


def test_find_never_raises_on_weird_paths(monkeypatch, tmp_path):
    """探测只回 None，不抛：盘符不存在 / 环境变量指到一个文件 / 路径含非法字符。"""
    a_file = tmp_path / "a_file"
    a_file.write_text("x", encoding="utf-8")
    monkeypatch.setenv("YF_RESOURCE_LIB", "Q:\\definitely\\not\\here")
    monkeypatch.setenv("JJS_RESOURCE_LIB", str(a_file))
    assert resource.find_resource_lib() is None
    assert resource.ResourceLibrary.find(path="\x00bad") is None
    # 直接构造一个非法路径对象也不许抛
    assert resource.ResourceLibrary("\x00bad").ready is False


# ---------------------------------------------------------------- summary

@requires_lib
def test_summary_matches_measured_numbers():
    """`summary()` 的每个数都要与**库里现算的真值**一致（库换过一次，别写死）。"""
    lib = resource.ResourceLibrary(LIB_PATH)
    t0 = time.perf_counter()
    summary = lib.summary()
    elapsed = time.perf_counter() - t0
    assert summary["symbols"] == _measured_symbols()     # 训练池 = stocks.json 条数
    daily = _sql_span("daily.db", "daily_range")
    minute = _sql_span("coverage.db", "minute_range")
    assert (summary["daily_start"], summary["daily_end"]) == \
        (samples.dashed(daily[0]), samples.dashed(daily[1]))
    assert (summary["minute_start"], summary["minute_end"]) == \
        (samples.dashed(minute[0]), samples.dashed(minute[1]))
    assert summary["resource_path"] == str(LIB_PATH)
    assert summary["bytes"] == _disk_bytes()             # 自己再数一遍字节和
    assert summary["bytes"] > 0
    assert elapsed < 2.0


@requires_lib
def test_summary_is_cached_after_first_call():
    lib = resource.ResourceLibrary(LIB_PATH)
    first = lib.summary()
    t0 = time.perf_counter()
    again = lib.summary()
    elapsed = time.perf_counter() - t0
    assert again == first                     # 缓存命中：返回的是同一份结论
    assert again["symbols"] == _measured_symbols()
    assert elapsed < 0.05


def test_summary_without_daily_db_falls_back_to_calendar(tmp_path):
    """缺 `daily.db` 时用 `calendar.json` 的首末日兜底（不抛、不崩）。"""
    lib = _make_lib(tmp_path / "lib", stocks='[{"code": "sh600000", "name": "浦发银行"}]')
    (lib / "calendar.json").write_text("[20000104, 20000105, 20260227]", encoding="utf-8")
    summary = resource.ResourceLibrary(lib).summary()
    assert summary["symbols"] == 1
    assert summary["daily_start"] == "2000-01-04"
    assert summary["daily_end"] == "2026-02-27"
    assert summary["minute_start"] is None
    assert summary["minute_end"] is None


def test_summary_on_broken_files_is_quiet(tmp_path):
    """坏 JSON / 空 db 都退回 0 与 None —— 探测失败只让界面显示「找不到」。"""
    lib = _make_lib(tmp_path / "lib", stocks="{not json")
    summary = resource.ResourceLibrary(lib).summary()
    assert summary["symbols"] == 0
    assert summary["daily_start"] is None


def test_stocks_and_calendar_accessors(tmp_path):
    lib = _make_lib(
        tmp_path / "lib",
        stocks='[{"code": "sh600000", "name": "浦发银行", "market": "sh"}]',
    )
    (lib / "calendar.json").write_text("[20000104, 20000105]", encoding="utf-8")
    got = resource.ResourceLibrary(lib)
    assert got.stocks() == [{"code": "sh600000", "name": "浦发银行", "market": "sh"}]
    assert got.calendar_values() == [20000104, 20000105]


# ---------------------------------------------------------------- 日线解码

@requires_v1
def test_daily_bars_first_and_last_match_v1_golden():
    """首末 bar 的日期与 OHLC 必须与 v1 `_unpack_lib_bars` 现算的一致。"""
    got = RAW_LIB().daily_bars("sh600000")
    golden = v1_daily("sh600000")
    assert len(got) == len(golden) == 6215
    for mine, theirs in ((got[0], golden[0]), (got[-1], golden[-1])):
        assert mine.date == theirs.date
        assert mine.time == 0
        assert mine.open == theirs.open
        assert mine.high == theirs.high
        assert mine.low == theirs.low
        assert mine.close == theirs.close
        assert mine.volume == theirs.volume


@requires_v1
def test_daily_bars_read_pre_close_from_extension_columns():
    """`flags=1` 的扩展列必须读：`pre_close` 是涨跌停判据，丢了整条失效。

    样本是**池内一只真有 `pre_close` 的票**（`samples.code_with_pre_close`）：重建后的库里
    `sh600000` 的扩展区整片是 0，拿它当样本只能证明「读出来的 0 也是 0」。v1 是这一列
    的独立解码口径（同一份字节、另一套代码），逐根对得上才算读对了。
    """
    code = samples.code_with_pre_close()
    got = RAW_LIB().daily_bars(code)
    assert got, code
    assert sum(1 for bar in got if bar.pre_close) > 0, f"{code} 的 pre_close 全是 0"
    golden = v1_daily(code)
    assert [bar.pre_close for bar in got] == [bar.pre_close for bar in golden]
    # 昨收是**价格**：非 0 的那些根必须落在前一根收盘上（除权日除外，留 5% 余量）
    hits = [i for i in range(1, len(got)) if got[i].pre_close]
    same = sum(1 for i in hits if got[i].pre_close == pytest.approx(got[i - 1].close, rel=1e-6))
    assert hits and same / len(hits) > 0.95, \
        f"{code} 的 pre_close 与前一根收盘对不上：{same}/{len(hits)}"


@requires_v1
def test_daily_bars_whole_series_matches_v1_golden():
    """整段对齐（不只是首末）：v1 是这一列的唯一真值。"""
    got = RAW_LIB().daily_bars("sh600000")
    golden = v1_daily("sh600000")
    assert [(b.date, b.open, b.close) for b in got] == \
        [(b.date, b.open, b.close) for b in golden]


def test_daily_bars_unknown_code_is_empty(tmp_path):
    lib = _make_lib(tmp_path / "lib")
    assert resource.ResourceLibrary(lib).daily_bars("sz000000") == []


def test_daily_bars_on_corrupt_file_is_empty_not_crash(tmp_path):
    lib = _make_lib(tmp_path / "lib")
    (lib / "daily").mkdir()
    (lib / "daily" / "sh600000.bin.z").write_bytes(b"not zlib at all")
    assert resource.ResourceLibrary(lib).daily_bars("sh600000") == []


# ---------------------------------------------------------------- 5 分钟解码

@requires_lib
def test_minute_bars_one_day_is_48_bars_and_lazy():
    """单日 5 分钟：只解那一天，根数与 `coverage.db.minute_day` 互校（票 04：样本问库）。"""
    lib = resource.ResourceLibrary(LIB_PATH)
    sample = samples.minute_day(lib)              # 池内「某天满 48 根」的票 + 日
    assert sample.bars == samples.FULL_DAY_BARS   # 口径：A 股 240 分钟 / 5 = 48 根
    t0 = time.perf_counter()
    day = lib.minute_bars(sample.code, day=sample.day)
    elapsed = time.perf_counter() - t0
    assert len(day) == sample.bars                       # 解码结果 = 索引表说的根数
    assert lib.minute_day_bars(sample.code, sample.day) == len(day)
    assert [bar.time for bar in day][:3] == [935, 940, 945]
    assert day[-1].time == 1500
    assert {bar.date for bar in day} == {sample.day}
    assert elapsed < 0.5


@requires_v1
def test_minute_bars_range_equals_slice_of_v1_golden():
    """区间解码必须与「v1 整段解码 + 折算后切片」逐根相同（offset/索引区算对了没有）。"""
    lib = RAW_LIB()
    sample = samples.minute_day(lib)
    lo, hi = samples.minute_days(lib, sample.code, count=2)   # 两个真有数据的交易日
    got = lib.minute_bars(sample.code, start=samples.dashed(lo), end=samples.dashed(hi))
    golden = [bar for bar in v1_scale_to_daily(sample.code) if lo <= bar.date <= hi]
    assert len(got) == len(golden) > 0
    assert [(b.date, b.time, b.open, b.high, b.low, b.close, b.volume) for b in got] == \
        [(b.date, b.time, b.open, b.high, b.low, b.close, b.volume) for b in golden]


@requires_lib
def test_minute_bars_scaled_to_daily_close():
    """折算后当日末根收盘 = 日线收盘（`docs/04` §10 末尾的折算口径）。"""
    lib = resource.ResourceLibrary(LIB_PATH)
    sample = samples.minute_day(lib)
    daily = {bar.date: bar.close for bar in lib.daily_bars(sample.code)}
    for day in samples.minute_days(lib, sample.code, count=2):
        minute = lib.minute_bars(sample.code, day=day)
        assert minute, day
        assert minute[-1].close == pytest.approx(daily[day], rel=1e-6)


@requires_lib
def test_minute_bars_full_series_is_seconds_not_minutes():
    """整段 5 分钟一次性解码的预算（票 04：样本是池内一只分钟完整的票）。

    票面的「< 0.5 s」是对**单票日线文件**说的（16 万字节，见
    `test_daily_bars_decode_under_half_second`）；整段 5 分钟是 2.8 MB 压缩 /
    9.5 MB 载荷，v1 逐根构造要 1.5 s，本实现 0.3~0.9 s。训练与看图都不走这条路
    ——它们按 `start`/`end` 取窗口（单日 68 ms）。
    """
    lib = resource.ResourceLibrary(LIB_PATH)          # 新实例 = 冷缓存
    sample = samples.minute_day(lib)
    totals = samples.minute_totals(lib, sample.code)  # 期望值：问索引表，不问解码器
    t0 = time.perf_counter()
    bars = lib.minute_bars(sample.code)
    elapsed = time.perf_counter() - t0
    assert len(bars) == totals.bars
    assert (bars[0].date, bars[-1].date) == (totals.first, totals.last)
    assert (totals.first, totals.last) == lib.minute_ranges()[sample.code]
    assert elapsed < 1.5, f"{sample.code} 整段 5 分钟解码 {elapsed:.3f}s"


@requires_lib
def test_daily_bars_decode_under_half_second():
    """票面判据的原文口径：单票日线（sh600000 实测 16 万字节）解码 < 0.5 s。"""
    lib = resource.ResourceLibrary(LIB_PATH)
    t0 = time.perf_counter()
    bars = lib.daily_bars("sh600000")
    elapsed = time.perf_counter() - t0
    assert len(bars) == 6215
    assert elapsed < 0.5, f"单票日线解码 {elapsed:.3f}s"


def test_minute_bars_unknown_code_is_empty(tmp_path):
    assert resource.ResourceLibrary(_make_lib(tmp_path / "lib")).minute_bars("sz000000") == []


# ---------------------------------------------------------------- 折算（合成数据）

def _pack_payload(rows, *, flags=0, pre_closes=None):
    """按 `RESOURCE_LIB.md` 造一份未压缩载荷（测试用，独立于解码器）。"""
    import struct

    n = len(rows)
    head = b"YF5M" + struct.pack("<HHI", 1, flags, n)
    index, data, ext = b"", b"", b""
    for i, (date, hhmm, o, h, l, c, v) in enumerate(rows):
        index += struct.pack("<III", date, hhmm, i * 20)
        data += struct.pack("<5f", o, h, l, c, v)
        if flags:
            ext += struct.pack("<4f", 0.0, 0.0, pre_closes[i], 0.0)
    names = b"".join(struct.pack("<H", 0) for _ in rows) if flags else b""
    return head + index + data + ext + names


def _write_pack(tmp_path, code, *, daily_rows, minute_rows):
    """写一个迷你资源库：`daily_rows` = `[(date, (o,h,l,c,v), pre_close)]`。"""
    import zlib

    lib = _make_lib(tmp_path / "lib")
    (lib / "daily").mkdir(exist_ok=True)
    (lib / "bars").mkdir(exist_ok=True)
    daily = [(date, 0, *ohlcv) for date, ohlcv, _pre in daily_rows]
    pre_closes = [pre for _date, _ohlcv, pre in daily_rows]
    (lib / "daily" / f"{code}.bin.z").write_bytes(zlib.compress(
        _pack_payload(daily, flags=1, pre_closes=pre_closes)))
    (lib / "bars" / f"{code}.bin.z").write_bytes(zlib.compress(
        _pack_payload(minute_rows)))
    return lib


def test_minute_bars_are_not_forced_onto_the_daily_close(tmp_path):
    """票 05：临时的「分钟按当日收盘比折算」已删 —— 复权落地后它是**第二套口径**。

    老口径会把「日线 10.0 / 分钟末根 12.5」硬折成 10.0；现在分钟就是分钟（库里的字节），
    要复权只认 `adjust/factors.json` 那一份（`adr/0023` 决定 10）。
    """
    lib = _write_pack(
        tmp_path, "sh600000",
        daily_rows=[(20250102, (10.0, 10.0, 10.0, 10.0, 100.0), 10.0)],
        minute_rows=[(20250102, 935, 12.0, 12.6, 11.9, 12.5, 40.0),
                     (20250102, 940, 12.5, 12.8, 12.4, 12.5, 60.0)],
    )
    got = resource.ResourceLibrary(lib).minute_bars("sh600000", day=20250102)
    assert [round(b.close, 6) for b in got] == [12.5, 12.5], "分钟不该再被强行对齐到日线"
    assert round(got[0].open, 6) == 12.0
    assert [b.volume for b in got] == [40.0, 60.0]
    assert not hasattr(resource.ResourceLibrary, "_scale_minutes"), "临时对齐必须已删"


def test_minute_bars_not_rebuilt_when_ratio_is_one(tmp_path):
    """比例恒 1.0（库内日线本就是 5 分钟聚合）→ 原值返回，不做多余重建。"""
    lib = _write_pack(
        tmp_path, "sh600000",
        daily_rows=[(20250102, (10.0, 10.2, 9.9, 10.0, 100.0), 10.0)],
        minute_rows=[(20250102, 935, 10.0, 10.2, 9.9, 10.0, 40.0)],
    )
    got = resource.ResourceLibrary(lib).minute_bars("sh600000", day=20250102)
    assert got[0].open == 10.0 and got[0].close == 10.0

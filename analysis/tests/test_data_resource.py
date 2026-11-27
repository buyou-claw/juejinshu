"""`data/resource.py`：资源库探测、`summary()`、YF5M 解码（票 03 判据）。

真实数据在 `E:\\ai_project\\trader-pratice\\resource_lib`（只读）；
没资源库的机器上这些测试整体跳过（`pytest.mark.skipif`，见 `v1_golden`）。
"""
from __future__ import annotations

import time

import pytest

from juejinshu.data import resource

from v1_golden import LIB_PATH, requires_lib, requires_v1, v1_daily, v1_minutes

pytestmark = pytest.mark.domain


def _make_lib(path, *, coverage=True, stocks=None):
    path.mkdir(parents=True, exist_ok=True)
    if coverage:
        (path / "coverage.db").write_bytes(b"")
    if stocks is not None:
        (path / "stocks.json").write_text(stocks, encoding="utf-8")
    return path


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
    lib = resource.ResourceLibrary(LIB_PATH)
    t0 = time.perf_counter()
    summary = lib.summary()
    elapsed = time.perf_counter() - t0
    assert summary["symbols"] == 3803            # 训练池 = stocks.json 条数（指数不在里面）
    assert summary["daily_start"] == "2000-01-04"
    assert summary["daily_end"] == "2026-02-27"
    assert summary["minute_start"] == "2000-01-04"
    assert summary["minute_end"] == "2026-02-27"
    assert summary["resource_path"] == str(LIB_PATH)
    assert summary["bytes"] > 7_000_000_000      # 实测 7.1 GB
    assert elapsed < 2.0


@requires_lib
def test_summary_is_cached_after_first_call():
    lib = resource.ResourceLibrary(LIB_PATH)
    lib.summary()
    t0 = time.perf_counter()
    again = lib.summary()
    assert again["symbols"] == 3803
    assert time.perf_counter() - t0 < 0.05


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
    got = resource.ResourceLibrary(LIB_PATH).daily_bars("sh600000")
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
    """`flags=1` 的扩展列必须读：`pre_close` 是涨跌停判据，丢了整条失效。"""
    got = resource.ResourceLibrary(LIB_PATH).daily_bars("sh600000")
    assert got[0].pre_close == 24.75            # 首根昨收 = 开盘 24.75（v1 实测）
    assert got[1].pre_close == pytest.approx(got[0].close, rel=1e-6)
    golden = v1_daily("sh600000")
    assert got[-1].pre_close == pytest.approx(golden[-1].pre_close, rel=1e-6)


@requires_v1
def test_daily_bars_whole_series_matches_v1_golden():
    """整段对齐（不只是首末）：v1 是这一列的唯一真值。"""
    got = resource.ResourceLibrary(LIB_PATH).daily_bars("sh600000")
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
    """单日 5 分钟：只解那一天（48 根），与 `coverage.db.minute_day` 互校。"""
    lib = resource.ResourceLibrary(LIB_PATH)
    t0 = time.perf_counter()
    day = lib.minute_bars("sh600000", day=20250102)
    elapsed = time.perf_counter() - t0
    assert len(day) == 48
    assert lib.minute_day_bars("sh600000", 20250102) == 48
    assert [b.time for b in day][:3] == [935, 940, 945]
    assert day[-1].time == 1500
    assert {b.date for b in day} == {20250102}
    assert elapsed < 0.5


@requires_v1
def test_minute_bars_range_equals_slice_of_v1_golden():
    """区间解码必须与「v1 整段解码后切片」逐根相同（offset/索引区算对了没有）。"""
    lib = resource.ResourceLibrary(LIB_PATH)
    got = lib.minute_bars("sh600000", start="2025-01-02", end="2025-01-03")
    golden = [b for b in v1_minutes("sh600000") if 20250102 <= b.date <= 20250103]
    assert len(got) == len(golden) > 0
    assert [(b.date, b.time, b.open, b.high, b.low, b.close, b.volume) for b in got] == \
        [(b.date, b.time, b.open, b.high, b.low, b.close, b.volume) for b in golden]


@requires_lib
def test_minute_bars_scaled_to_daily_close():
    """折算后当日末根收盘 = 日线收盘（`docs/04` §10 末尾的折算口径）。"""
    lib = resource.ResourceLibrary(LIB_PATH)
    daily = {b.date: b.close for b in lib.daily_bars("sh600000")}
    for day in (20250102, 20250707):
        minute = lib.minute_bars("sh600000", day=day)
        assert minute, day
        assert minute[-1].close == pytest.approx(daily[day], rel=1e-6)


@requires_lib
def test_minute_bars_full_series_is_seconds_not_minutes():
    """整段 5 分钟（298,172 根 / 26 年）一次性解码的预算。

    票面的「< 0.5 s」是对**单票日线文件**说的（16 万字节，见
    `test_daily_bars_decode_under_half_second`）；整段 5 分钟是 2.8 MB 压缩 /
    9.5 MB 载荷，v1 逐根构造要 1.5 s，本实现 0.5~0.9 s。训练与看图都不走这条路
    ——它们按 `start`/`end` 取窗口（单日 68 ms）。
    """
    lib = resource.ResourceLibrary(LIB_PATH)          # 新实例 = 冷缓存
    t0 = time.perf_counter()
    bars = lib.minute_bars("sh600000")
    elapsed = time.perf_counter() - t0
    assert len(bars) == 298172
    assert bars[0].date == 20000104 and bars[-1].date == 20260227
    assert elapsed < 1.5, f"单票整段 5 分钟解码 {elapsed:.3f}s"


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


def test_minute_bars_scale_when_daily_and_minute_disagree(tmp_path):
    """日线 10.0、分钟末根 12.5 → 系数 0.8，四价一起乘（前复权对齐）。"""
    lib = _write_pack(
        tmp_path, "sh600000",
        daily_rows=[(20250102, (10.0, 10.0, 10.0, 10.0, 100.0), 10.0)],
        minute_rows=[(20250102, 935, 12.0, 12.6, 11.9, 12.5, 40.0),
                     (20250102, 940, 12.5, 12.8, 12.4, 12.5, 60.0)],
    )
    scaled = resource.ResourceLibrary(lib).minute_bars("sh600000", day=20250102)
    assert [round(b.close, 6) for b in scaled] == [10.0, 10.0]
    assert round(scaled[0].open, 6) == 9.6
    assert round(scaled[0].high, 6) == 10.08
    assert round(scaled[0].low, 6) == 9.52
    assert [b.volume for b in scaled] == [40.0, 60.0]      # 量不参与折算


def test_minute_bars_not_rebuilt_when_ratio_is_one(tmp_path):
    """比例恒 1.0（库内日线本就是 5 分钟聚合）→ 原值返回，不做多余重建。"""
    lib = _write_pack(
        tmp_path, "sh600000",
        daily_rows=[(20250102, (10.0, 10.2, 9.9, 10.0, 100.0), 10.0)],
        minute_rows=[(20250102, 935, 10.0, 10.2, 9.9, 10.0, 40.0)],
    )
    got = resource.ResourceLibrary(lib).minute_bars("sh600000", day=20250102)
    assert got[0].open == 10.0 and got[0].close == 10.0

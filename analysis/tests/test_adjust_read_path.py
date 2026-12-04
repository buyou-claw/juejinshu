# -*- coding: utf-8 -*-
"""票 05 · 复权接进读取层（`adr/0023` 决定 10）：8 个周期一个入口、日线与 5 分钟同一个按日因子。

判据（`.scratch/release-1.0/issues/05-adjust-at-read-path.md` 的七条）：

1. **8 个周期的取数都走同一个入口**：`periods.directory_pack(lib).bars(code, period)`，
   五个分钟档 + 日 / 周 / 月全部是**复权价**（`resource.py` 的 `daily_bars` / `minute_bars`
   是唯一折算点，聚合层不认识复权，天然拿不到第二套口径）；
2. **日线与 5 分钟用同一个按日因子**：同一交易日两边的折算比相同（构造的库里日线收盘
   == 当日末根 5 分钟收盘，折算后仍相等）；
3. **`pre_close` 与 `close` 同因子**，涨跌停公式一个字不改（`trading.limit_prices` 不动）；
4. **基准日误差 0**：`f(base_date) = 1.0`，最后一根与原始价**逐位相同**（连对象都不重建）；
5. **缺表 / 坏表降级成 1.0**（不崩、不静默换口径），日志只喊一次，快照 `session.adjust`
   照实说 `raw`；
6. **数据包那条路不重复折算**：包由**已复权**的读取层构建，`FilePack` 读回来不再乘一次
   （否则历史段被多乘一倍）；
7. **显示小数位按量级自适应**（≥1 元两位、<1 元三位，`core/format.py` 一份定义）。

库一律**合成**（`_write_lib` 按 `docs/04` §10 的 YF5M 写盘），不碰 7 GB 真库：
这里判的是「折算发生在哪一层」，不是「真库的数字对不对」（后者归 `tools/scan_lib.py` 的
断言 F，跑在真库上）。
"""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

from juejinshu.core import format as fmt
from juejinshu.data import filepack, resource
from juejinshu.data import rights as rt
from juejinshu.data.pack import Bar
from juejinshu.domain import periods, trading
from juejinshu.kernel.providers import live

from sample_bars import _minutes_of_session

pytestmark = pytest.mark.domain

CODE = "sh600000"
#: 基准日（因子表里的 `base_date`）：最后一根恒 1.0
BASE = 20240131
#: 除权日：这一天起用新因子（`e > d` 严格大于，`adr/0023` 决定 1）
EVENT = 20240110
#: 除权日前后的因子（真实量级：一次 10 送 10 这种摊薄是 0.5）
FACE_BEFORE = 0.5

#: 交易日序列（每月 1…28 日，造 12 个交易日足够看出「跨除权日」的台阶）
DAYS = [20240102, 20240103, 20240104, 20240105, 20240108, 20240109,
        EVENT, 20240111, 20240112, 20240115, 20240116, BASE]
#: 原始价（未复权）：除权日前 20.00 元，除权日起 10.00 元（真实除权就是这么掉一半）
RAW_CLOSES = [20.0] * 6 + [10.0] * 6
#: 5 分钟的时刻（一个交易日的 48 根，`sample_bars` 的那一份 —— 聚合的桶边界要真时刻）
TIMES = _minutes_of_session(48)


# ---------------------------------------------------------------- 合成资源库

def _minute_payload() -> bytes:
    """`bars/<code>.bin.z` 的载荷：每天 48 根 5 分钟，盘内线性走到当日收盘（末根 == 日线收盘）。"""
    rows: list[tuple[int, int, float, float, float, float]] = []
    for date, close in zip(DAYS, RAW_CLOSES):
        step = close * 0.0005
        for index, time in enumerate(TIMES):
            price = close if index == len(TIMES) - 1 else close - step * (len(TIMES) - index)
            rows.append((date, time, price, price + 0.05, price - 0.05, price))
    n = len(rows)
    head = b"YF5M" + struct.pack("<HHI", 1, 0, n)
    index = b"".join(struct.pack("<III", date, time, i * 20)
                     for i, (date, time, *_rest) in enumerate(rows))
    data = b"".join(struct.pack("<5f", open_, high, low, close, 1000.0)
                    for _date, _time, open_, high, low, close in rows)
    return head + index + data


def _daily_payload() -> bytes:
    """`daily/<code>.bin.z`：`flags=1`（扩展列带 `pre_close`，`docs/04` §10）。"""
    n = len(DAYS)
    head = b"YF5M" + struct.pack("<HHI", 1, 1, n)
    index, data, ext = b"", b"", b""
    for i, (date, close) in enumerate(zip(DAYS, RAW_CLOSES)):
        index += struct.pack("<III", date, 0, i * 20)
        data += struct.pack("<5f", close, close + 0.1, close - 0.1, close, 1000.0)
        pre_close = RAW_CLOSES[i - 1] if i else 0.0
        ext += struct.pack("<4f", 0.0, 0.0, pre_close, 0.0)
    return head + index + data + ext


def _factor_table(*, base: int = BASE, face_before: float = FACE_BEFORE,
                  event: int = EVENT) -> dict:
    """因子表（`jjs-adjust-1`）**一次除权**的形状：`head` = 除权前的因子，断点只有一条
    `(event, 1.0)` —— 「除权日当天起用新因子」（`adr/0023` 决定 1：`e > d` 严格大于）。

    写成两条断点（`(event, 0.5)` + `(base, 1.0)`）等于说「除了两次权」，是最容易写错的那种。
    """
    return {
        "schema": rt.SCHEMA,
        "generator": "tests/test_adjust_read_path.py",
        "base_date": base,
        "stamp": "test",
        "adjust": {CODE: [face_before, [0, 0, 0, 0, 0, 0], [[event, 1.0]]]},
    }


def _write_lib(root: Path, *, table: dict | None = None, write_table: bool = True) -> Path:
    """造一个能读的小库：`coverage.db`（空）/ `stocks.json` / `calendar.json` / `bars/` /
    `daily/` / [`adjust/factors.json`]。`write_table=False` 就是「缺表」那种库。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "coverage.db").write_bytes(b"")
    (root / "stocks.json").write_text(
        json.dumps([{"code": CODE, "name": "测试票", "market": "sh"}], ensure_ascii=False),
        encoding="utf-8")
    (root / "calendar.json").write_text(json.dumps(DAYS), encoding="utf-8")
    (root / "bars").mkdir(exist_ok=True)
    (root / "daily").mkdir(exist_ok=True)
    (root / "bars" / f"{CODE}.bin.z").write_bytes(zlib.compress(_minute_payload()))
    (root / "daily" / f"{CODE}.bin.z").write_bytes(zlib.compress(_daily_payload()))
    if write_table:
        (root / "adjust").mkdir(exist_ok=True)
        payload = _factor_table() if table is None else table
        (root / "adjust" / "factors.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return root


def _raw_daily(root: Path) -> list[Bar]:
    """库里的**原始**日线（绕过 `ResourceLibrary`，直接解载荷）：对照物。"""
    return resource.unpack_lib_bars(
        zlib.decompress((root / "daily" / f"{CODE}.bin.z").read_bytes()))


def _raw_minute(root: Path) -> list[Bar]:
    return resource.unpack_lib_bars(
        zlib.decompress((root / "bars" / f"{CODE}.bin.z").read_bytes()))


# ---------------------------------------------------------------- 判据 1/2/4

def test_daily_bars_are_scaled_by_the_per_day_factor(tmp_path):
    """日线：除权日前 × 0.5、除权日起 × 1.0；基准日那根**逐位等于**原始价（误差 0）。"""
    root = _write_lib(tmp_path / "lib")
    lib = resource.ResourceLibrary(root)
    raw = _raw_daily(root)
    got = lib.daily_bars(CODE)
    assert len(got) == len(raw)
    for mine, theirs in zip(got, raw):
        want = theirs.close * (FACE_BEFORE if theirs.date < EVENT else 1.0)
        assert mine.close == want, f"{mine.date}: {mine.close} != {want}"
        assert mine.open == theirs.open * (FACE_BEFORE if theirs.date < EVENT else 1.0)
    base_bar = next(bar for bar in raw if bar.date == BASE)
    assert got[-1] == base_bar, "基准日那根必须与原始根**完全相同**（f(base)=1，误差 0）"


def test_minute_bars_use_the_same_factor_as_daily(tmp_path):
    """5 分钟与日线**同一个按日因子**：同一交易日的折算比相同（末根 == 日线收盘）。"""
    root = _write_lib(tmp_path / "lib")
    lib = resource.ResourceLibrary(root)
    daily = {bar.date: bar for bar in lib.daily_bars(CODE)}
    for day, minute_bar in ((DAYS[0], None), (DAYS[6], None)):
        bars = lib.minute_bars(CODE, day=day)
        assert bars, f"{day} 没有 5 分钟"
        raw_day = [bar for bar in _raw_minute(root) if bar.date == day]
        face = FACE_BEFORE if day < EVENT else 1.0
        for mine, theirs in zip(bars, raw_day):
            assert mine.close == theirs.close * face
        assert bars[-1].close == daily[day].close, (
            f"{day}: 当日末根 {bars[-1].close} != 日线 {daily[day].close}（两条口径不一致）")


def test_pre_close_is_scaled_with_the_previous_day_factor(tmp_path):
    """`pre_close` 走**同一个按日因子序列**（它自己那一天 = 上一根）：除权日两侧不再有假缺口。"""
    root = _write_lib(tmp_path / "lib")
    lib = resource.ResourceLibrary(root)
    raw = _raw_daily(root)
    got = lib.daily_bars(CODE)
    for index, (mine, theirs) in enumerate(zip(got, raw)):
        face = FACE_BEFORE if theirs.date < EVENT else 1.0
        pre_face = 1.0 if index == 0 else (
            FACE_BEFORE if raw[index - 1].date < EVENT else 1.0)
        assert mine.pre_close == (theirs.pre_close * pre_face if theirs.pre_close
                                 else theirs.pre_close)
        assert mine.close == theirs.close * face
    # 除权日那根：原始「前收 20.00 → 收盘 10.00」是 −50%；折算后两边都是 10.00，**0%**
    event_raw = next(bar for bar in raw if bar.date == EVENT)
    event_adj = next(bar for bar in got if bar.date == EVENT)
    assert event_raw.close / event_raw.pre_close - 1.0 == pytest.approx(-0.5)
    assert event_adj.pre_close == event_raw.pre_close * FACE_BEFORE
    assert event_adj.close / event_adj.pre_close - 1.0 == pytest.approx(0.0)
    # 涨跌停照旧按折算后的前收算（`trading.limit_prices` 没动）
    up, down = trading.limit_prices(event_adj.pre_close, 0.10)
    assert (up, down) == (pytest.approx(11.0), pytest.approx(9.0))


def test_eight_periods_all_come_out_adjusted(tmp_path):
    """8 个周期一个入口：五个分钟档 + 日 / 周 / 月**每一根**都是复权价。"""
    root = _write_lib(tmp_path / "lib")
    lib = resource.ResourceLibrary(root)
    pack = periods.directory_pack(lib)
    raw_minute = _raw_minute(root)
    # 5 分钟：逐根等于原始 × 当日因子
    five = list(pack.bars(CODE, "5m"))
    assert len(five) == len(raw_minute)
    for mine, theirs in zip(five, raw_minute):
        assert mine.close == theirs.close * (FACE_BEFORE if theirs.date < EVENT else 1.0)
    # 15 分钟：由**已复权的** 5 分钟聚合（聚合根的 `time` = 组内末根的 time，`docs/03` §2）
    fifteen = list(pack.bars(CODE, "15m"))
    assert fifteen, "15 分钟没有根"
    five_by_stamp = {(bar.date, bar.time): bar for bar in five}
    for bar in fifteen:
        tail = five_by_stamp.get((bar.date, bar.time))
        assert tail is not None, f"15m 的 {bar.date}/{bar.time} 在 5m 序列里没有对应的末根"
        assert bar.close == tail.close, "聚合把收盘折成了别的数（那就是第二套口径）"
    # 日 / 周 / 月：全部末根 = 基准日那根（因子恒 1），且每一根的 close 都落在复权后的量级
    daily = list(pack.bars(CODE, "1d"))
    assert daily[-1].date == BASE and daily[-1].close == RAW_CLOSES[-1]
    for key in ("1d", "1w", "1M"):
        bars = list(pack.bars(CODE, key))
        assert bars, f"{key} 没有根"
        assert bars[-1].close == RAW_CLOSES[-1]
        first_face = FACE_BEFORE if bars[0].date < EVENT else 1.0
        raw_first = next(bar for bar in _raw_daily(root) if bar.date >= bars[0].date)
        assert bars[0].close == pytest.approx(raw_first.close * first_face)


def test_scan_minutes_and_days_agree_across_periods(tmp_path):
    """同一根 K 线在 5m / 15m / 30m / 60m / 120m 里的收盘必须来自**同一条**已复权序列。"""
    root = _write_lib(tmp_path / "lib")
    lib = resource.ResourceLibrary(root)
    pack = periods.directory_pack(lib)
    five = list(pack.bars(CODE, "5m"))
    for key, width in (("15m", 3), ("30m", 6), ("60m", 12), ("120m", 24)):
        bars = list(pack.bars(CODE, key))
        if not bars:
            continue
        # 每根聚合的收盘 = 它覆盖的最后一根 5 分钟的收盘
        for index, bar in enumerate(bars):
            tail = min((index + 1) * width, len(five)) - 1
            if five[tail].date != bar.date:
                continue
            assert bar.close == five[tail].close, f"{key} 第 {index} 根收盘不是复权 5 分钟的末根"


# ---------------------------------------------------------------- 判据 5：缺表 / 坏表

def test_missing_table_degrades_to_factor_one_and_logs_once(tmp_path, monkeypatch):
    """没有 `adjust/factors.json`：按 1.0（不复权），不崩；日志**只喊一次**；口径自述 `raw`。"""
    lines: list[str] = []
    monkeypatch.setattr(resource, "append_log", lambda text: lines.append(text))
    monkeypatch.setattr(resource, "_MISSING_LOGGED", set())
    root = _write_lib(tmp_path / "lib", write_table=False)
    lib = resource.ResourceLibrary(root)
    assert lib.daily_bars(CODE) == _raw_daily(root), "缺表时价格必须原样（不是编一个因子）"
    assert lib.minute_bars(CODE, day=DAYS[0])[0].close == _raw_minute(root)[0].close
    assert lib.adjust() == {"basis": "raw", "schema": "", "base_date": None, "codes": 0}
    assert len(lines) == 1 and "factor=1.0" in lines[0], lines
    # 第二个实例（同一进程）不再喊：一局训练会构造好几个库对象
    second = resource.ResourceLibrary(root)
    assert second.daily_bars(CODE) == _raw_daily(root)
    assert len(lines) == 1, "同一个库只喊一次"


def test_bad_table_degrades_to_factor_one_instead_of_a_third_rule(tmp_path, monkeypatch):
    """表在但 schema 不对：降级成 1.0（半张表折算等于第三套口径），并喊一声。"""
    lines: list[str] = []
    monkeypatch.setattr(resource, "append_log", lambda text: lines.append(text))
    monkeypatch.setattr(resource, "_MISSING_LOGGED", set())
    bad = _factor_table()
    bad["schema"] = "jjs-adjust-0"
    root = _write_lib(tmp_path / "lib", table=bad)
    lib = resource.ResourceLibrary(root)
    assert lib.daily_bars(CODE) == _raw_daily(root)
    assert lib.adjust()["basis"] == "raw"
    assert len(lines) == 1 and "读不动" in lines[0], lines


def test_scale_minutes_is_gone(tmp_path):
    """临时对齐（`_scale_minutes`）已删：复权之后它是第二套口径（`adr/0023` 决定 10）。"""
    assert not hasattr(resource.ResourceLibrary, "_scale_minutes")
    assert not hasattr(resource.ResourceLibrary, "_daily_closes")


# ---------------------------------------------------------------- 判据 6：包那条路

def test_pack_is_built_from_adjusted_bars_and_not_adjusted_again(tmp_path):
    """包由**已复权**的读取层构建 → 包里就是复权价；`FilePack` 读回来**不再乘一次**。"""
    from tools import pack_build

    root = _write_lib(tmp_path / "lib")
    lib = resource.ResourceLibrary(root)
    out = tmp_path / "one.jjspack"
    pack_build.build_pack(lib, [CODE], out)
    packed = filepack.FilePack(out)
    got = list(packed.bars(CODE, "1d"))
    want = lib.daily_bars(CODE)                     # 目录那侧（已复权）
    assert len(got) == len(want)
    for mine, theirs in zip(got, want):
        # 包记录是 `>f`：等价判据是「投影到 f32 后逐位相同」（`adr/0017` §1.2）
        assert mine.date == theirs.date
        assert mine.close == pytest.approx(theirs.close, rel=1e-6)
        if theirs.date < EVENT:
            raw = next(bar for bar in _raw_daily(root) if bar.date == theirs.date)
            assert mine.close == pytest.approx(raw.close * FACE_BEFORE, rel=1e-6), (
                "包里必须是复权价（票 11 折算）；这一根还是原始价说明打包器没走读取层")
            assert mine.close != pytest.approx(raw.close * FACE_BEFORE * FACE_BEFORE,
                                              rel=1e-6), "包路径不许再折一次"


# ---------------------------------------------------------------- 判据 7：显示小数位

def test_display_decimals_follow_magnitude():
    """≥1 元两位、<1 元三位（`core/format.py` 一份定义）。"""
    assert fmt.price_decimals(9.72) == 2
    assert fmt.price_decimals(1.0) == 2
    assert fmt.price_decimals(0.784) == 3
    assert fmt.price_text(9.72) == "9.72"
    assert fmt.price_text(0.0784) == "0.078"
    assert fmt.price_text(None) == fmt.DASH


def test_order_rejection_text_keeps_three_decimals_below_one_yuan():
    """拒单文案按量级取位：一元以下的票不能显示成「价格 0.08 已达涨停价 0.08」。"""
    from juejinshu.core.errors import KernelError

    # 前收 0.072 元、主板 10% → 涨停价 round(0.072×1.1, 2) = 0.08（远低于 1 元 → 显示三位）
    with pytest.raises(KernelError) as caught:
        trading.validate_order("buy", 1000, 0.08, cash=1e6,
                               prev_close=0.072, limit_pct=0.10)
    text = str(getattr(caught.value, "text", caught.value))
    assert "价格 0.080" in text, text
    assert "涨停价 0.080" in text, text


def test_read_layer_probe_style_equivalence(tmp_path):
    """读层 = 「原始价 × 因子」这件事在 `FactorTable` 层也成立（scan F 用的那个入口）。"""
    root = _write_lib(tmp_path / "lib")
    table = rt.load_factor_table(root / "adjust" / "factors.json")
    assert table is not None
    assert table.base_date == BASE and len(table) == 1
    assert table.factor(CODE, DAYS[0]) == FACE_BEFORE
    assert table.factor(CODE, EVENT) == 1.0          # 除权日当天用新因子（不含自己）
    assert table.factor(CODE, BASE) == 1.0
    assert table.factor("sz000001", BASE) == 1.0, "表里没有的票按 1.0（不编数据）"


def test_snapshot_exposes_the_price_basis(tmp_path):
    """快照只增一个键 `session.adjust`：有表 → `qfq` + 基准日；没库 → `raw`。"""
    root = _write_lib(tmp_path / "lib")

    class Ctx:
        resource = resource.ResourceLibrary(root)

    got = live._adjust_section(Ctx())
    assert got == {"basis": "qfq", "schema": rt.SCHEMA, "base_date": BASE, "codes": 1}

    class NoLib:
        resource = None

    assert live._adjust_section(NoLib())["basis"] == "raw"

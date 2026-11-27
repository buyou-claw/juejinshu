# -*- coding: utf-8 -*-
"""资源库样本：从训练池里挑「确实有那段数据」的票与日期（票 04）。

为什么要有这个文件：资源库在 2026-11-25 重建过（`adr/0013`）——`sh600000` 的 5 分钟只到
2001-12-31、日线扩展列整片被写成 0，而用例钉死「这只票 + 20250205」就必然红。红的原因
不是代码错了，是**这只票没有那段数据**。判据换成「先问库，再断言」：

* 池子口径只有一份：`juejinshu.domain.pool`（市场一刀 + 分钟完整性，票 03 已定），
  本文件不另写过滤，也不碰 `stocks.json`；
* 「这一天有几根」只问 `ResourceLibrary.minute_day_bars()`（`coverage.db.minute_day`
  索引表）——不解行情文件，单次 1~3 ms；
* 「整段几根」问 `minute_totals()`：直接查同一张索引表的 `SUM(bars)`。`ResourceLibrary`
  只给了单日接口，这里补的是**期望值**，所以不经过解码器 —— 期望值不能由被测代码算出来；
* 挑不到样本 → 抛 `SampleMissing`（`AssertionError` 子类）并**带上缺数据清单**
  （哪只票、缺哪一段、库里实际范围）。`pytest.skip` 一律不用：静默跳过会让「库被换掉、
  没人发现」变成绿灯，那正是这张票要治的病。

调用方一律写 `samples.minute_day(lib)` / `samples.code_with_pre_close(lib)`，
别在用例里自己写循环 —— 挑样本的口径只有这一份。
"""
from __future__ import annotations

import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from juejinshu.data.resource import ResourceLibrary
from juejinshu.domain import pool

from v1_golden import LIB_PATH

#: 一天 5 分钟满格根数（A 股 240 分钟 / 5）。这是**口径**，不是取来的数。
FULL_DAY_BARS = 48
#: 候选票试几只（每次索引查询 1~3 ms；正常第 1 只就命中，找不到才会翻到这里）
TRIES_CODES = 50
#: 候选日试几个（从最近交易日往前数）
TRIES_DAYS = 3
#: 找 `pre_close` 样本时最多翻几只票（`daily_bars` 一只 1~3 ms；本库第 14 只就有）
PRE_CLOSE_TRIES = 40
#: 找「最近几个有数据的交易日」时最多往前翻多少个日历日（防退化成整表扫）
MAX_DAY_WALK = 40


class SampleMissing(AssertionError):
    """池子里挑不出满足条件的样本：消息本身就是缺数据清单。"""


class MinuteDay(NamedTuple):
    """一个「确有分钟数据」的样本。`bars` 是**问库**问来的该日根数。"""

    code: str
    day: int
    bars: int


class MinuteTotals(NamedTuple):
    """一只票整段 5 分钟的账（`coverage.db.minute_day` 的逐日行汇总）。"""

    days: int
    bars: int
    first: int
    last: int


_CACHE: dict[tuple[Any, ...], Any] = {}


# ---------------------------------------------------------------- 基础设施

@lru_cache(maxsize=4)
def _lib_at(path: str) -> ResourceLibrary:
    return ResourceLibrary(Path(path))


def library() -> ResourceLibrary:
    """真资源库（`v1_golden.LIB_PATH`，只读）。没库 → 带清单红，不跳过。"""
    if LIB_PATH is None:
        raise SampleMissing(
            "挑不到样本（票 04 · 数据用例动态挑样本）\n"
            "  需要：一个行情资源库（目录里有 coverage.db）\n"
            "  实际：本机四跳都空（YF_RESOURCE_LIB / JJS_RESOURCE_LIB / "
            "<JJS_DATA_ROOT>\\resource_lib / <仓库>\\resource_lib）\n"
            "  下一步：设 YF_RESOURCE_LIB 指向资源库，或把这些用例归到「无库机器」")
    return _lib_at(str(LIB_PATH))


def dashed(day: int) -> str:
    """`20260227` → `"2026-02-27"`（`DataPack.bars()` 的区间参数格式）。"""
    text = str(int(day))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _span_text(span: tuple[int, int] | None) -> str:
    return f"{span[0]}~{span[1]}" if span else "（minute_range 里没有这只票）"


# ---------------------------------------------------------------- 池子

def pool_codes(lib: ResourceLibrary) -> list[str]:
    """训练池代码清单：`domain/pool.codes()`（市场 + 分钟完整性，唯一口径）。"""
    return pool.codes(lib)


def latest_trade_day(lib: ResourceLibrary) -> int | None:
    """最新交易日：`domain/pool.latest_trade_day()`（日历末日与 `trade_day` 末日取大）。"""
    return pool.latest_trade_day(lib)


def trade_days(lib: ResourceLibrary, count: int = TRIES_DAYS) -> list[int]:
    """最近 `count` 个交易日，**最近的在前**（候选日期用；日历为空给空表）。"""
    days = [int(day) for day in lib.calendar_values() if day]
    return list(reversed(days[-max(1, int(count)):]))


# ---------------------------------------------------------------- 分钟样本

def minute_day(lib: ResourceLibrary | None = None, *, bars: int = FULL_DAY_BARS,
               codes: int = TRIES_CODES, days: int = TRIES_DAYS) -> MinuteDay:
    """挑「池内某只票的某一天恰好有 `bars` 根 5 分钟」的样本（默认满格 48 根）。

    逐票逐日问 `minute_day_bars()`：先按分钟范围把不可能的日子滤掉（票的分钟根本
    没覆盖那天就不用问了），再问库。挑不到 → `SampleMissing` + 缺数据清单。
    结果按（库, 参数）缓存：一进程只挑一次，几条用例共用同一个样本。
    """
    lib = lib or library()
    key = ("minute_day", str(lib.path), int(bars), int(codes), int(days))
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    found, tried = _find_minute_day(lib, bars, codes, days)
    if found is None:
        raise SampleMissing(_minute_report(lib, bars, codes, days, tried))
    _CACHE[key] = found
    return found


def _find_minute_day(lib: ResourceLibrary, bars: int, codes: int, days: int
                     ) -> tuple[MinuteDay | None, list[tuple[str, int, int]]]:
    spans = pool.minute_ranges(lib) or {}
    candidates = trade_days(lib, days)
    tried: list[tuple[str, int, int]] = []
    for code in pool_codes(lib)[:max(1, int(codes))]:
        span = spans.get(code)
        for day in candidates:
            if span and not (span[0] <= day <= span[1]):
                continue                       # 这只票的分钟没覆盖那天：问了也是 0
            got = lib.minute_day_bars(code, day)
            tried.append((code, day, got))
            if got == bars:
                return MinuteDay(code, day, got), tried
    return None, tried


def minute_days(lib: ResourceLibrary, code: str, *, count: int = 2,
                end: int | None = None) -> list[int]:
    """这只票最近 `count` 个**真有分钟数据**的交易日（升序返回）。

    只在票自己的分钟范围内往前找（再多翻 `MAX_DAY_WALK` 天），翻不到 → 带清单红。
    """
    span = (pool.minute_ranges(lib) or {}).get(code)
    if span is None:
        raise SampleMissing(_day_report(lib, code, count, end, span, []))
    ceiling = span[1] if end is None else min(int(end), span[1])
    walked = [day for day in lib.calendar_values() if span[0] <= day <= ceiling]
    found: list[int] = []
    seen: list[int] = []
    for day in reversed(walked[-MAX_DAY_WALK:]):
        got = lib.minute_day_bars(code, day)
        seen.append(day if got else -day)
        if got:
            found.append(day)
            if len(found) >= max(1, int(count)):
                return sorted(found)
    raise SampleMissing(_day_report(lib, code, count, end, span, seen))


def require_minute_day(lib: ResourceLibrary, code: str, day: int) -> int:
    """这只票这一天**必须真有**分钟数据；没有 → 带清单红（不许静默跳过）。"""
    got = lib.minute_day_bars(code, day)
    if got <= 0:
        span = (pool.minute_ranges(lib) or {}).get(code)
        raise SampleMissing(
            "挑不到样本（票 04 · 数据用例动态挑样本）\n"
            f"  需要：{code} 在 {day} 有 5 分钟数据\n"
            f"  实际：minute_day 表里这一天是 0 行；这只票全库分钟 {_span_text(span)}\n"
            f"  看点：{day} 是否在它的分钟范围里；不在就是「训练窗口落到了没有分钟的那段」")
    return got


def minute_totals(lib: ResourceLibrary, code: str) -> MinuteTotals:
    """整段 5 分钟的（天数, 根数, 首日, 末日）—— 查 `coverage.db.minute_day` 索引表。

    `ResourceLibrary` 只有单日接口；这里问的是**期望值**，所以走同一张表的聚合
    （一票一次范围扫描，实测 3 ms），不经解码器：期望值不能由被测代码算出来。
    """
    try:
        uri = lib.coverage_db.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=2.0)
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise SampleMissing(_totals_report(lib, code, None, f"{type(exc).__name__}: {exc}")) from None
    try:
        row = con.execute(
            "SELECT COUNT(*), SUM(bars), MIN(date), MAX(date) "
            "FROM minute_day WHERE code=?", (code,)).fetchone()
    except sqlite3.Error as exc:
        raise SampleMissing(_totals_report(lib, code, None, f"{type(exc).__name__}: {exc}")) from None
    finally:
        con.close()
    if not row or not row[0]:
        raise SampleMissing(_totals_report(lib, code, None, "minute_day 里一行都没有"))
    return MinuteTotals(int(row[0]), int(row[1] or 0), int(row[2]), int(row[3]))


# ---------------------------------------------------------------- 日线样本

def code_with_pre_close(lib: ResourceLibrary | None = None,
                        *, codes: int = PRE_CLOSE_TRIES) -> str:
    """日线扩展列**真有** `pre_close` 的池内样本（票 04：不再钉 `sh600000`）。

    「读了扩展列」这件事必须拿真值证明，全 0 的库证明不了 —— 所以先挑一只真有值的票；
    一只都挑不到就带清单红（那说明库的扩展列整片被清空了，`pre_close` 判据无从验证）。
    """
    lib = lib or library()
    key = ("pre_close", str(lib.path), int(codes))
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    spans = pool.daily_ranges(lib) or {}
    tried: list[tuple[str, int, tuple[int, int] | None]] = []
    for code in pool_codes(lib)[:max(1, int(codes))]:
        bars = lib.daily_bars(code)
        hits = sum(1 for bar in bars if bar.pre_close)
        tried.append((code, hits, spans.get(code)))
        if hits:
            _CACHE[key] = code
            return code
    raise SampleMissing(_pre_close_report(lib, codes, tried))


# ---------------------------------------------------------------- 缺数据清单

def _minute_report(lib: ResourceLibrary, bars: int, codes: int, days: int,
                   tried: list[tuple[str, int, int]]) -> str:
    spans = pool.minute_ranges(lib) or {}
    calendar = lib.calendar_values()
    lines = ["挑不到样本（票 04 · 数据用例动态挑样本）",
             f"  需要：训练池里某只票的某一天恰好有 {bars} 根 5 分钟",
             f"  训练池：{len(pool_codes(lib))} 只（domain/pool.codes 口径：市场 + 分钟完整性）",
             f"  最新交易日：{latest_trade_day(lib)}；日历末日：{calendar[-1] if calendar else None}",
             "  候选日期：" + (", ".join(str(d) for d in trade_days(lib, days)) or "（日历是空的）"),
             "  逐票实测（问 coverage.db.minute_day）："]
    if not tried:
        lines.append("    （一只票都没问成：候选日期全落在票的分钟范围之外，池子或日历不对）")
    for code, day, got in tried[:12]:
        lines.append(f"    {code}  分钟 {_span_text(spans.get(code))}  {day} = {got} 根")
    if len(tried) > 12:
        lines.append(f"    ……另有 {len(tried) - 12} 次同类查询")
    lines.append(f"  下一步：确认 minute_day 表里这一天是否真有 {bars} 行；"
                 "若库里本来就没有满格交易日，把这天的实际根数写进样本参数并记 ADR")
    return "\n".join(lines)


def _day_report(lib: ResourceLibrary, code: str, count: int, end: int | None,
                span: tuple[int, int] | None, seen: list[int]) -> str:
    hits = [day for day in seen if day > 0]
    misses = [-day for day in seen if day < 0]
    lines = ["挑不到样本（票 04 · 数据用例动态挑样本）",
             f"  需要：{code} 最近 {count} 个有分钟数据的交易日"
             + (f"（截至 {end}）" if end else ""),
             f"  库里这只票的分钟范围：{_span_text(span)}",
             f"  找到的有数据日：{hits or '（一个都没有）'}",
             f"  翻过的空日：{misses[:8] or '（无）'}"
             + (f" ……共 {len(misses)} 天" if len(misses) > 8 else "")]
    lines.append("  下一步：换池内另一只票，或确认 minute_day 里这只票的行是否被清过")
    return "\n".join(lines)


def _pre_close_report(lib: ResourceLibrary, codes: int,
                      tried: list[tuple[str, int, tuple[int, int] | None]]) -> str:
    lines = ["挑不到样本（票 04 · 数据用例动态挑样本）",
             "  需要：池内至少一只票的日线扩展列里 `pre_close` 有非 0 值"
             "（否则「扩展列读出来了没有」无从证明）",
             f"  翻了训练池前 {min(len(tried), codes)} 只票，非 0 的 `pre_close` 根数："]
    for code, hits, span in tried[:12]:
        lines.append(f"    {code}  日线 {_span_text(span)}  pre_close>0 的根数 = {hits}")
    if len(tried) > 12:
        lines.append(f"    ……另有 {len(tried) - 12} 只")
    lines.append("  下一步：这几只的扩展列整片是 0（资源库重建时没带 `pre_close`）"
                 "→ 换一只带扩展列的票，或把「必须读扩展列」这条判据改成合成载荷钉")
    return "\n".join(lines)


def _totals_report(lib: ResourceLibrary, code: str, span: tuple[int, int] | None,
                   why: str) -> str:
    return ("挑不到样本（票 04 · 数据用例动态挑样本）\n"
            f"  需要：{code} 整段 5 分钟的根数（问 coverage.db.minute_day）\n"
            f"  实际：{why}\n"
            f"  这只票全库分钟 {_span_text(span or (pool.minute_ranges(lib) or {}).get(code))}\n"
            "  下一步：确认这只票的分钟文件与 minute_day 表是否对得上")

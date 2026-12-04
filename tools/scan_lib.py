# -*- coding: utf-8 -*-
r"""资源库数据不变量扫描（票 03 建；票 05 / 07 复用）：A–E 五条断言 + 可入库报告。

    $env:JJS_PYTHON = "E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe"
    $py tools\scan_lib.py --check --report analysis\reports\data-invariants.json
    $py tools\scan_lib.py --check --assertions A,B,D          # 不读源包（快）
    $py tools\scan_lib.py --check --sample 50 --seed 7        # 抽样换一批
    $py tools\scan_lib.py --help

## 五条断言（票面原文 → 这里的判据）

| 断言 | 判据 | 红的样子 |
|---|---|---|
| **A** | 全库 5 分钟根数 = **701,558,428**（误差 0）；日线总根数 = **14,627,236** | 少一根就红 |
| **B** | 没有任何票的末根停在 **2001 年**（`last < 20020101`） | 出现一只就红 |
| **C** | 抽 200 只与源包逐票比「首根 / 末根 / 根数 / 首末收盘价」四项全等 | 任一项不等就红 |
| **D** | `trade_day` 与 `calendar.json` 一致（日期集合 + `prev` 链） | 差一天就红 |
| **E** | 主板单日 \|收益\| > 21% 的**根数**（基线，**不判 0**） | 只有 `--strict-e` 才判 |
| **F** | 全库没有「单根远离前后邻根、而前后邻根彼此衔接」的坏根（F1 邻接族 + F2 价位族；判据见 `rebuild_lib.detect_dirty_hits`） | 出现一根就红（清单豁免的除外） |
| **Q** | 票 07 的 `data-quality.json` 逐条能从库（+ 源包）复算：日期不在 / 根数 / 收盘价 / 总量等式 | 任一条对不上就红 |

三条口径必须写死，否则下一个人会把它们算成三套：

1. **A 的两个数来自 `expected-bars.json`（源包目录逐票求和）**：5 分钟 701,558,428 根 / 3,810
   个目录项（其中 `sz395001`/`sz395002` 是零根目录项，不是缺口），日线 14,627,236 根 =
   每票 5 分钟的**去重交易日数**之和（`probe_expected.py`）。日线不是「5 分钟 ÷ 48」——
   一天可能只有 24 根（半日市）或 1 根（`sz002211` 那种脏点），只能数天。
2. **B 只把「停在 2001 年」当缺陷**：真退市的票（`sh600005` 停在 2017-01-23 那种）是
   **正常**的，逐条列出来给人看，不进红名单。判据是 `last < 20020101`，不是「不等于最新交易日」。
3. **E 是「日 K 的根数」，不是 5 分钟根**：当日末根 `close` / 上一交易根 `close` − 1，
   \|r\| > 0.21 记一根；口径是**未复权**（直接用 `bars/` 的 5 分钟聚合，不读 `daily/`——
   库里那 30 只的 `daily/` 是外部口径）。回填后先记基线，票 05 复权之后才拿它当判据。

## 报告怎么入户

`--report` 的 JSON 进 `analysis/reports/`（仓库惯例：生成物、`merge=ours`、**绝对路径不入库**，
所以 `lib` / `pack_root` 只写标签与指纹，不写盘上路径）；同名的 `.txt` 是人读摘要
（`--text` 可换路径，`--no-text` 不写）。两份都由本脚本重算，**别手改**。

## 退出码

`0` 全绿 / `1` 有条红 / `2` 用法或环境（库不在、要 C 却没有源包、`--assertions` 写错）。

## 为什么单独一个脚本（而不是塞进 `rebuild_lib.py --check`）

* `--check` 判的是「**库 vs 源包**」的逐票缺口（回填要不要写盘），它天然假设「源包是对的」；
* 本脚本判的是「**库自己**该成立的恒等式」（总数、日历、脏点），其中 B 与 E 跟源包无关 ——
  源包没了（换机器、只带库）照样要能跑。
* 票 05（复权后 E 归零）与票 07（8 只脏点消失）复用同一份报告格式，只换 `--assertions`。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import struct
import sys
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
for _path in (_REPO, _HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import numpy as np                                        # noqa: E402

try:                                                      # 包内 import（pytest 里 `from tools import …`）
    from . import rebuild_lib as rb                       # noqa: E402
except ImportError:                                       # 直接当脚本跑（`python tools\scan_lib.py`）
    import rebuild_lib as rb                              # noqa: E402

from juejinshu.core import paths                          # noqa: E402
from juejinshu.data import yifeipack                      # noqa: E402
from juejinshu.domain import pool as pool_mod             # noqa: E402
from juejinshu.domain import trading                      # noqa: E402
from juejinshu.core.store import replace_with_retry       # noqa: E402

try:
    from ._console import rule, say, utf8_console         # noqa: E402
except ImportError:
    from _console import rule, say, utf8_console          # noqa: E402

# ---------------------------------------------------------------- 真值常量

#: 源包 5 分钟总根数（`expected-bars.json` 的 `total_roots`，84 个包逐包求和）
SOURCE_TOTAL_BARS = 701_558_428
#: 日线总根数 = 每票 5 分钟的**去重交易日数**之和（`probe_expected.py`）
DAILY_TOTAL_BARS = 14_627_236
#: 「停在 2001 年」的判据：末根早于 2002-01-01（不是「不等于最新交易日」）
STALL_BEFORE = 20020101
#: 主板单日收益的脏点阈值（票面 21%：主板涨停 10%，ST 5%，越过 21% 只可能是数据坏了）
SURGE_THRESHOLD = 0.21
#: 没有 `calendar.json` 时的最新交易日兜底（真库实测值）
LATEST_TRADE_DAY = 20260227
#: 交易日期文件名（`coverage.db` 的 `trade_day` 要跟它相等）
CALENDAR_JSON = "calendar.json"

#: `--assertions` 的合法取值（顺序即报告里的顺序）
ASSERTIONS = ("A", "B", "C", "D", "E", "F", "Q")
#: 票 07 的机器可读清单（`rebuild_lib.py --clean-quality` 写；A/C/F/Q 都读它）
QUALITY_JSON = os.path.join("analysis", "reports", "data-quality.json")

#: 名字里出现这些词就不是个股（指数的名字像「上证指数」「深证成指」）。
#: **不照抄** `yifeipack.INDEX_WORDS`：那里还有 `50`/`180`/`300` 这种数字词，
#: 拿它筛「主板个股」会把名字里带数字的票误踢出去（E 的宇宙宁窄不宽，但别错杀）。
INDEX_NAME_WORDS = ("指数", "成指", "综指", "全指", "Ａ指", "A指")

EXIT_OK = 0
EXIT_RED = 1
EXIT_USAGE = 2


# ---------------------------------------------------------------- 小工具

def _json(path: str | os.PathLike[str]) -> Any:
    """读一个 JSON 文件；不在 / 读坏一律 `None`（不抛：报告里要能说清「缺什么」）。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _label(path: str) -> str:
    """报告里的库标签：**不写绝对路径**（仓库惯例，评审 A6）。"""
    name = os.path.basename(os.path.normpath(path)) or "resource_lib"
    return f"<{name}>"


def _chunks(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _cap(items: Sequence[Any], limit: int = 40) -> list[Any]:
    """报告里只放前 `limit` 条（计数另有字段）；排序由调用方负责。"""
    return list(items[:limit])


def resolve_lib(explicit: str | None) -> str | None:
    """找资源库目录：`--lib` → 产品的四跳探测 → v1 仓库（与 `pool_build.py` 同一套）。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.extend(paths.resource_lib_candidates())
    v1_root = Path(os.environ.get("JJS_V1_ROOT", "").strip() or r"E:\ai_project\trader-pratice")
    candidates.append(v1_root / "resource_lib")
    for candidate in candidates:
        try:
            if (candidate / "coverage.db").is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def looks_like_index(name: str, code: str) -> bool:
    """名字像指数（`E` 的宇宙要把指数剔掉：指数点位不是「主板个股」）。"""
    if code.endswith(("399001", "399006")):
        return True
    return any(word in str(name or "") for word in INDEX_NAME_WORDS)


# ---------------------------------------------------------------- 断言 A

def _quality_removed(conn: sqlite3.Connection, daily: sqlite3.Connection | None,
                     quality: dict | None) -> tuple[int, int]:
    """清单声明的删除量；只对「清洗后的这一份库」生效（测试库/清洗前返回 0）。

    判据不是「文件在不在」，而是**库现状 == before − removed**：这样测试用的小库、
    以及清洗前跑 A 时都不会被清单误减。
    """
    if not quality:
        return 0, 0
    try:
        removed = quality["summary"]["removed"]
        before = int(quality["lib"]["minute_total_before"])
        minute_removed = int(removed["minute_bars"])
        daily_removed = int(removed["daily_bars"])
        current = int(conn.execute("SELECT COALESCE(SUM(bars),0) FROM minute_range")
                      .fetchone()[0])
        if current != before - minute_removed:
            return 0, 0
        if daily is not None:
            daily_before = int(quality["lib"]["daily_total_before"])
            daily_current = int(daily.execute("SELECT COALESCE(SUM(bars),0) "
                                               "FROM daily_range").fetchone()[0])
            if daily_current != daily_before - daily_removed:
                return 0, 0
        return minute_removed, daily_removed
    except (KeyError, TypeError, ValueError, sqlite3.Error):
        return 0, 0


def scan_a(conn: sqlite3.Connection, daily: sqlite3.Connection | None, meta: dict | None,
           expected_total: int, expected_daily: int,
           source_total: int | None, expected_source: int,
           quality: dict | None = None) -> dict[str, Any]:
    """全库根数：`minute_range` 合计、`minute_day` 合计、`daily_range` 合计、源包求和各对上真值。

    源包那一项比的是 **`--expect-source-total`（默认 701,558,428）**，不是比库的
    `--expect-total`：`--codes` 子集建库时库只该有子集的根数，而源包还是全部 —— 两个
    期望值混用会让「按票回填」永远红（夹具就是这么发现的）。
    """
    codes, total, first, last = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(bars), 0), COALESCE(MIN(first), 0), "
        "COALESCE(MAX(last), 0) FROM minute_range").fetchone()
    day_rows, day_total = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(bars), 0) FROM minute_day").fetchone()
    daily_codes = daily_total = None
    if daily is not None:
        daily_codes, daily_total = daily.execute(
            "SELECT COUNT(*), COALESCE(SUM(bars), 0) FROM daily_range").fetchone()
    minute_removed, daily_removed = (0, 0)
    if expected_total == SOURCE_TOTAL_BARS:
        minute_removed, daily_removed = _quality_removed(conn, daily, quality)
    effective_total = int(expected_total) - minute_removed
    effective_daily = int(expected_daily) - daily_removed
    meta_total = (meta or {}).get("total_bars")
    meta_daily = ((meta or {}).get("daily") or {}).get("total_bars")
    checks = {
        "minute_total_equals_expected": int(total) == effective_total,
        "minute_day_sum_matches_range": int(day_total) == int(total),
        "daily_total_equals_expected": (daily_total is None
                                        or int(daily_total) == effective_daily),
        "source_total_equals_expected": (source_total is None
                                         or int(source_total) == int(expected_source)),
    }
    green = all(checks.values())
    return {
        "green": green,
        "expected": {"minute": effective_total, "daily": effective_daily,
                     "source": int(expected_source) if source_total is not None else None,
                     "declared_minute_removed": minute_removed,
                     "declared_daily_removed": daily_removed},
        "equation": (f"{int(expected_total)} - {minute_removed} = {effective_total}"
                     if minute_removed or daily_removed else
                     f"{int(expected_total)} = {effective_total}"),
        "minute_range": {"codes": int(codes), "bars": int(total),
                         "first": int(first), "last": int(last)},
        "minute_day": {"rows": int(day_rows), "bars": int(day_total)},
        "daily_range": ({"codes": int(daily_codes), "bars": int(daily_total)}
                        if daily_total is not None else None),
        "meta": {"total_bars": meta_total, "daily_total_bars": meta_daily},
        "source_total": source_total,
        "delta": {"minute": int(total) - effective_total,
                  "daily": (int(daily_total) - effective_daily
                            if daily_total is not None else None)},
        "checks": checks,
    }


# ---------------------------------------------------------------- 断言 B

def scan_b(conn: sqlite3.Connection, stocks: dict[str, dict], latest: int,
           source: yifeipack.PackSource | None) -> dict[str, Any]:
    """B：末根停在 2001 年的票 = 0；早于最新交易日的票逐条列出（真退市不是缺陷）。

    `last_mismatch` 是这张断言真正的牙齿：库里末根**比源包早**（源包还有后面的数据）或
    **比源包晚**（库里多出来源包没有的日期），两种都说明这只票的库内文件不是源包的那份。
    """
    rows = [(str(code), int(last), int(bars)) for code, last, bars in conn.execute(
        "SELECT code, last, bars FROM minute_range ORDER BY last, code")]
    lib_codes = {code for code, _last, _bars in rows}
    stalled = [{"code": code, "last": last, "bars": bars, "name": (stocks.get(code) or {})
                .get("name", "")}
               for code, last, bars in rows if last < STALL_BEFORE]
    ended: list[dict[str, Any]] = []
    missing_src: list[str] = []
    mismatch: list[dict[str, Any]] = []
    for code, last, _bars in rows:
        if last >= latest:
            continue
        row = stocks.get(code) or {}
        item: dict[str, Any] = {
            "code": code,
            "last": last,
            "in_stocks": code in stocks,
            "name": row.get("name", ""),
        }
        if source is not None:
            expect = source.expect(code)
            if expect is None:
                missing_src.append(code)
                item["source_last"] = None
            else:
                item["source_last"] = expect.last
                if expect.last != last:
                    mismatch.append({"code": code, "lib_last": last,
                                     "source_last": expect.last})
        if last < STALL_BEFORE:
            continue
        ended.append(item)
    ended.sort(key=lambda row: (-row["last"], row["code"]))
    absent = [{"code": code, "name": (stocks.get(code) or {}).get("name", ""),
               "source_bars": (source.expect(code).bars if source and source.expect(code)
                               else None)}
              for code in sorted(stocks) if code not in lib_codes]
    green = not stalled and not mismatch and not missing_src
    return {
        "green": green,
        "latest_trade_day": latest,
        "stall_before": STALL_BEFORE,
        "stalled_2001": stalled,
        "stalled_2001_count": len(stalled),
        "ended_early_count": len(ended),
        "ended_early": _cap(ended, 400),
        "in_stocks_not_in_lib": absent,
        "lib_codes_not_in_source": missing_src,
        "last_mismatch": _cap(mismatch, 60),
        "last_mismatch_count": len(mismatch),
    }


# ---------------------------------------------------------------- 断言 C

def _lib_edges(state: "rb.FileState") -> tuple[float, float]:
    """库内载荷的首根 close / 末根 close。"""
    n = state.n
    base = 12 + n * rb.ENTRY_INDEX
    first = struct.unpack_from("<5f", state.payload, base)[3]
    last = struct.unpack_from("<5f", state.payload, base + (n - 1) * rb.ENTRY_DATA)[3]
    return float(first), float(last)


def _source_edges(source: yifeipack.PackSource, code: str) -> tuple[float, float] | None:
    """源包里首日首根 / 末日末根的 close（只读两根，不把整只票解成元组）。

    用的是 `PackSource._days()`（只回读一段逐日目录）：公开 API 里没有比「整只票的
    `records()`」更细的入口，而 C 要抽 200 只 —— 解 200 × 18 万根只为拿两个数不值得。
    """
    days = source.day_counts(code)
    if not days:
        return None
    first_date = days[0][0]
    last_date = days[-1][0]
    first = last = None
    for ref in source.refs(code):
        dat = source._dat(ref.pack)                       # noqa: SLF001 - 见上面的理由
        for span in source._days(ref):                    # noqa: SLF001
            if span.date == first_date and first is None:
                dat.seek(span.offset)
                raw = dat.read(yifeipack.BAR_ENTRY)
                if len(raw) < yifeipack.BAR_ENTRY:
                    return None
                first = float(yifeipack.unpack_bar(raw)[4])       # (time,o,h,l,**close**,v)
            if span.date == last_date:
                dat.seek(span.offset + (span.bars - 1) * yifeipack.BAR_ENTRY)
                raw = dat.read(yifeipack.BAR_ENTRY)
                if len(raw) < yifeipack.BAR_ENTRY:
                    return None
                last = float(yifeipack.unpack_bar(raw)[4])
    if first is None or last is None:
        return None
    return first, last


def _quality_code_map(quality: dict | None) -> tuple[dict[str, set[int]],
                                                     dict[str, dict[int, int]],
                                                     dict[tuple[str, int], float]]:
    """清单 → 每票被剔除的日期 / 日内被剔除的根数 / 重算后的收盘价。"""
    removed: dict[str, set[int]] = {}
    partial: dict[str, dict[int, int]] = {}
    new_close: dict[tuple[str, int], float] = {}
    for entry in (quality or {}).get("entries", []):
        code = str(entry.get("code") or "")
        date = entry.get("date")
        if not code or not isinstance(date, (int, float)):
            continue
        date = int(date)
        method = str(entry.get("method") or "")
        if entry.get("kind") == "whole" or method == "remove_day":
            removed.setdefault(code, set()).add(date)
        elif entry.get("kind") == "partial" or "drop_intraday" in method:
            partial.setdefault(code, {})[date] = int(entry.get("bad_count") or 0)
            value = entry.get("new_close")
            if isinstance(value, (int, float)):
                new_close[(code, date)] = float(value)
    return removed, partial, new_close


def scan_c(source: yifeipack.PackSource, lib: str, codes: Sequence[str], sample: int,
           seed: int, quality: dict | None = None) -> dict[str, Any]:
    """抽 `sample` 只，与源包逐票比四项：首根 / 末根 / 根数 / 首末收盘价。

    清单里声明过剔除/重算的票，期望按清单**逐日扣减**（`removed` / `partial`）：
    否则「清洗后 vs 源包」必然少几根，C 会把正常清洗判成红。
    """
    pool_codes = sorted({str(code) for code in codes if source.expect(str(code)) is not None})
    picked = sorted(random.Random(seed).sample(pool_codes, min(sample, len(pool_codes))))
    removed_map, partial_map, new_close_map = _quality_code_map(quality)
    checked: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    for code in picked:
        expect = source.expect(code)
        state = rb.decode_file(os.path.join(lib, rb.BARS_DIR, f"{code}.bin.z"))
        item: dict[str, Any] = {"code": code}
        if not state.ok:
            item.update({"ok": False, "reason": state.reason})
            mismatches.append(item)
            checked.append(item)
            continue
        lib_first_close, lib_last_close = _lib_edges(state)
        edges = _source_edges(source, code)
        if edges is None:
            item.update({"ok": False, "reason": "源包读不出首末根"})
            mismatches.append(item)
            checked.append(item)
            continue
        src_first_close, src_last_close = edges
        days = list(source.day_counts(code))
        removed = removed_map.get(code, set())
        partial = partial_map.get(code, {})
        kept = [(date, bars) for date, bars in days if date not in removed]
        for i, (date, bars) in enumerate(kept):
            if date in partial:
                kept[i] = (date, bars - partial[date])
        want_first = kept[0][0] if kept else expect.first
        want_last = kept[-1][0] if kept else expect.last
        want_bars = sum(bars for _date, bars in kept)
        if (code, want_last) in new_close_map:
            src_last_close = new_close_map[(code, want_last)]
        facts = {
            "first": [state.first, want_first],
            "last": [state.last, want_last],
            "bars": [state.n, want_bars],
            "first_close": [lib_first_close, src_first_close],
            "last_close": [lib_last_close, src_last_close],
        }
        bad = [name for name, (got, want) in facts.items() if got != want]
        item.update({"ok": not bad, "first": state.first, "last": state.last,
                     "bars": state.n, "first_close": lib_first_close,
                     "last_close": lib_last_close})
        if bad:
            comm = " ".join("%s %r≠%r" % (name, facts[name][0], facts[name][1]) for name in bad)
            item.update({"reason": comm, "source": {"first": expect.first,
                                                    "last": expect.last,
                                                    "bars": expect.bars,
                                                    "first_close": src_first_close,
                                                    "last_close": src_last_close}})
            mismatches.append(item)
        checked.append(item)
    return {
        "green": not mismatches,
        "sample": len(picked),
        "seed": seed,
        "candidates": len(pool_codes),
        "mismatches": mismatches,
        "checked": checked,
    }


# ---------------------------------------------------------------- 断言 D

def scan_d(conn: sqlite3.Connection, lib: str) -> dict[str, Any]:
    """`trade_day` 与 `calendar.json` 相等：日期集合一致 + `prev` 指向上一交易日（首日 0）。"""
    calendar = [int(value) for value in (_json(os.path.join(lib, CALENDAR_JSON))
                                         or []) if isinstance(value, (int, float))]
    rows = [(int(date), int(prev) if prev is not None else None)
            for date, prev in conn.execute("SELECT date, prev FROM trade_day ORDER BY date")]
    cal_set = set(calendar)
    td_set = {date for date, _prev in rows}
    missing = sorted(cal_set - td_set)
    extra = sorted(td_set - cal_set)
    wanted_prev = {date: (calendar[i - 1] if i else 0) for i, date in enumerate(calendar)}
    prev_bad = [{"date": date, "want": wanted_prev.get(date), "got": prev}
                for date, prev in rows if wanted_prev.get(date, -1) != prev]
    order_breaks = [(calendar[i], calendar[i + 1]) for i in range(len(calendar) - 1)
                    if calendar[i + 1] <= calendar[i]]
    day_dates = sorted({int(row[0]) for row in conn.execute(
        "SELECT DISTINCT date FROM minute_day")})
    return {
        "green": bool(calendar) and not missing and not extra and not prev_bad
                 and not order_breaks,
        "calendar": {"days": len(calendar),
                     "first": calendar[0] if calendar else None,
                     "last": calendar[-1] if calendar else None},
        "trade_day": {"days": len(rows),
                      "first": rows[0][0] if rows else None,
                      "last": rows[-1][0] if rows else None},
        "missing_in_trade_day": missing,
        "extra_in_trade_day": extra,
        "prev_mismatch_count": len(prev_bad),
        "prev_mismatch": _cap(prev_bad, 40),
        "calendar_order_breaks": order_breaks,
        "minute_day": {"days": len(day_dates),
                       "not_in_calendar": [date for date in day_dates
                                           if date not in cal_set]},
    }


# ---------------------------------------------------------------- 断言 E

def daily_edges(payload: bytes) -> tuple[np.ndarray, np.ndarray] | None:
    """载荷 → `(每个交易日的日期, 当日末根 close)`（`bars/` 的 5 分钟按日折叠）。

    整段用 `numpy` 切：索引区是 `n × (date u32, time u32, offset u32)`，数据区是
    `n × 5f`，`[0::3]` 取日期、`[3::5]` 取 `close`；日界用 `dates[1:] != dates[:-1]`
    找每一组的最后一个下标。纯 Python 循环 7 亿次是不能接受的（这是 E 只在 numpy
    在的环境里跑的原因 —— 产品本来就依赖 numpy，不是额外引入）。
    """
    if len(payload) < 12:
        return None
    _magic = payload[:4]
    _version, _flags, n = struct.unpack_from("<HHI", payload, 4)
    if n <= 0:
        return None
    need = 12 + n * rb.ENTRY_INDEX + n * rb.ENTRY_DATA
    if _magic != rb.MAGIC or len(payload) < need:
        return None
    dates = np.frombuffer(payload, dtype=np.uint32, count=n * 3, offset=12)[0::3]
    values = np.frombuffer(payload, dtype=np.float32, count=n * 5,
                           offset=12 + n * rb.ENTRY_INDEX)
    closes = values[3::5]
    ends = np.flatnonzero(dates[1:] != dates[:-1])
    ends = np.append(ends, n - 1)
    return dates[ends], closes[ends].astype(np.float64)


@dataclass
class Surge:
    """一次「单日 |收益| 越过阈值」：只留判定要用的五个数。"""

    code: str
    date: int
    prev_close: float
    close: float
    pct: float


def scan_e(lib: str, conn: sqlite3.Connection, stocks: dict[str, dict],
           threshold: float = SURGE_THRESHOLD, samples: int = 20,
           strict: bool = False) -> dict[str, Any]:
    """主板单日 |收益| > 21% 的**根数**（日 K 根；未复权，直接由 5 分钟折叠）。

    `strict=False`（默认）**不判 0**：回填完、复权前的这个数只当基线（票 05 用它证
    「复权把脏点吃掉了」）。`strict=True` 时命中 > 0 就红。

    **计数不受样例上限影响**：`hits` 是全量计数，`samples` 只留最离谱的那几条（真库回填后
    是四位数，逐条塞进报告没有意义）；`by_code` 的 `hits` 也是逐票精确值。
    """
    codes = [str(row[0]) for row in conn.execute("SELECT code FROM minute_range")]
    universe: list[tuple[str, str]] = []
    skipped_not_in_stocks: list[str] = []
    skipped_not_main: list[str] = []
    for code in codes:
        row = stocks.get(code)
        if row is None:
            skipped_not_in_stocks.append(code)
            continue
        name = str(row.get("name") or "")
        market = str(row.get("market") or "")
        if trading.board_of(code, market) != trading.BOARD_MAIN:
            skipped_not_main.append(code)
            continue
        if looks_like_index(name, code) or not pool_mod.is_stock(
                {"code": code, "market": market}):
            skipped_not_main.append(code)
            continue
        universe.append((code, name))
    sample_rows: list[Surge] = []
    per_code: dict[str, dict[str, float]] = {}
    broken: list[str] = []
    days_counted = 0
    hit_total = 0
    for code, _name in universe:
        path = os.path.join(lib, rb.BARS_DIR, f"{code}.bin.z")
        try:
            with open(path, "rb") as fh:
                payload = zlib.decompress(fh.read())
        except (OSError, zlib.error):
            broken.append(code)
            continue
        edges = daily_edges(payload)
        if edges is None or len(edges[0]) < 2:
            broken.append(code)
            continue
        day_dates, day_close = edges
        days_counted += len(day_dates)
        prev = day_close[:-1]
        cur = day_close[1:]
        with np.errstate(divide="ignore", invalid="ignore"):
            ret = cur / prev - 1.0
        valid = np.isfinite(ret) & (prev > 0)
        hit_idx = np.flatnonzero(valid & (np.abs(ret) > threshold))
        if not hit_idx.size:
            continue
        hit_total += int(hit_idx.size)
        per_code[code] = {"hits": float(hit_idx.size),
                          "max_abs": float(np.max(np.abs(ret[valid])))}
        for i in hit_idx[:200]:                      # 样例只留前 200 条，计数另算
            sample_rows.append(Surge(code, int(day_dates[i + 1]), float(prev[i]),
                                     float(cur[i]), float(ret[i])))
    sample_rows.sort(key=lambda item: (-abs(item.pct), item.date, item.code))
    by_code = sorted(({"code": code, "hits": int(values["hits"]),
                       "max_abs": values["max_abs"]} for code, values in per_code.items()),
                     key=lambda row: (-row["hits"], -row["max_abs"], row["code"]))
    return {
        "green": (hit_total == 0) if strict else None,
        "strict": strict,
        "threshold": threshold,
        "definition": "日 K 根：当日末根 close / 上一交易根 close − 1，|r| > 阈值；未复权（5 分钟折叠）",
        "universe": {"codes": len(universe), "days_counted": days_counted,
                     "skipped_not_in_stocks": len(skipped_not_in_stocks),
                     "skipped_not_main": len(skipped_not_main),
                     "broken": len(broken)},
        "skipped_not_in_stocks": _cap(sorted(skipped_not_in_stocks), 40),
        "broken": _cap(broken, 40),
        "hits": hit_total,
        "hit_codes": len(per_code),
        "by_code": by_code,
        "samples": [{"code": hit.code, "date": hit.date, "prev_close": hit.prev_close,
                     "close": hit.close, "pct": hit.pct}
                    for hit in sample_rows[:max(1, int(samples))]],
    }


# ---------------------------------------------------------------- 断言 F / Q
#
# F：票 07 的脏根判据（与 `rebuild_lib.detect_dirty_hits` **同一份实现**）。
# Q：票 07 的数据质量清单逐条复算（每条都能从库 / 源包重新算出来）。

def scan_f(lib: str, quality: dict | None) -> dict[str, Any]:
    """F：全库不再有「单根远离前后邻根、而前后邻根彼此衔接」的坏根。

    判据写在 `rebuild_lib.detect_dirty_hits()` 的 docstring 里：
    F1 邻接族（进入/离开都 > 50%，前后邻根直接涨跌 ≤ max(20%, 3×中位波幅)）+
    F2 价位族（`close > max(1000, 20×该票日收盘中位数)`，抓成段指数残根）。
    清单 `summary.exempt` 里声明的代码/日期不计入红（豁免在 `docs/09 §4` 里写明）。
    """
    hits = rb.detect_dirty_hits(lib)
    exempt = {(str(item.get("code")), int(item.get("date")))
              for item in (quality or {}).get("summary", {}).get("exempt", [])
              if item.get("code") and isinstance(item.get("date"), (int, float))}
    clean = [hit for hit in hits if (hit.code, hit.date) not in exempt]
    by_code: dict[str, int] = {}
    for hit in clean:
        by_code[hit.code] = by_code.get(hit.code, 0) + 1
    max_offset = max((max(abs(hit.pct_prev), abs(hit.pct_next)) for hit in clean),
                     default=0.0)
    sample = sorted(clean, key=lambda hit: (-max(abs(hit.pct_prev), abs(hit.pct_next)),
                                            hit.code, hit.date))
    before = (quality or {}).get("summary", {}).get("before", {})
    after_declared = (quality or {}).get("summary", {}).get("after", {})
    return {
        "green": not clean,
        "definition": "F1: min(|进入|,|离开|)>50% 且 |邻根直接涨跌|<=max(20%,3×中位)；"
                      "F2: close>max(1000,20×日收盘中位)",
        "hits": len(clean),
        "hit_codes": len(by_code),
        "max_offset_pct": round(max_offset * 100, 1),
        "exempt_hits": len(hits) - len(clean),
        "exempt": sorted([{"code": code, "date": date} for code, date in exempt],
                         key=lambda row: (row["code"], row["date"])),
        "by_code": sorted(({"code": code, "hits": count}
                           for code, count in by_code.items()),
                          key=lambda row: (-row["hits"], row["code"])),
        "samples": [{"code": hit.code, "date": hit.date, "prev_close": hit.prev_close,
                     "close": hit.close, "next_close": hit.next_close,
                     "pct_prev": hit.pct_prev, "pct_next": hit.pct_next,
                     "link": hit.link, "families": list(hit.families)}
                    for hit in sample[:40]],
        "before": before,
        "after_declared": after_declared,
    }


def scan_q(conn: sqlite3.Connection, daily: sqlite3.Connection | None, lib: str,
           quality: dict | None, source: yifeipack.PackSource | None,
           required: bool = False) -> dict[str, Any]:
    """Q：`data-quality.json` 的每一条都能从库（+ 源包）重新算出来。

    每条按 `method` 复算：
    * `remove_day`：`bars/` 与 `daily/` 里该日期已不在；源包同日的根数 / 末根 close
      与清单的 `bars` / `original_close` 相等；
    * `drop_intraday_bars+recompute_daily`：该日期还在、根数 = `kept_bars`、
      日线 close = `new_close`；源包同日的根数 / 末根 close = 清单原值；
    * 汇总：`minute_range` / `minute_day` / `daily_range` 与清单的 after 总数相等，
      等式 `before − removed = after` 成立，`removed` 与逐条求和相等。
    """
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    if not quality:
        if not required:
            return {"green": True, "skipped": True, "checked": 0,
                    "source_checked": False, "reds": [],
                    "checks": [{"name": "清单在", "ok": True,
                                "detail": "data-quality.json 不在；默认跳过"
                                          "（显式 --quality 才判红）"}]}
        return {"green": False, "skipped": False,
                "checks": [{"name": "清单在", "ok": False,
                            "detail": "找不到 data-quality.json"}],
                "checked": 0, "source_checked": False, "reds": ["清单在"]}
    try:
        current_minute = int(conn.execute("SELECT COALESCE(SUM(bars),0) "
                                           "FROM minute_range").fetchone()[0])
        current_daily = (int(daily.execute("SELECT COALESCE(SUM(bars),0) "
                                            "FROM daily_range").fetchone()[0])
                         if daily is not None else None)
        removed_decl = int((quality.get("summary") or {}).get("removed", {})
                           .get("minute_bars") or 0)
        daily_decl = int((quality.get("summary") or {}).get("removed", {})
                         .get("daily_bars") or 0)
        before_minute = int(quality["lib"]["minute_total_before"])
        before_daily = int(quality["lib"]["daily_total_before"])
    except (KeyError, TypeError, ValueError, sqlite3.Error):
        current_minute = current_daily = before_minute = before_daily = -1
        removed_decl = daily_decl = 0
    if current_minute != before_minute - removed_decl or (
            current_daily is not None and before_daily >= 0
            and current_daily != before_daily - daily_decl):
        return {"green": True, "skipped": True, "checked": 0,
                "source_checked": False, "reds": [],
                "checks": [{"name": "清单属于这份库", "ok": True,
                            "detail": "库总数不是清单的 after 状态；跳过逐条复算"
                                      "（清洗前 / 别的库）"}]}
    entries = quality.get("entries") or []
    checked = 0
    minute_entry_sum = 0
    daily_entry_sum = 0
    source_checked = False
    source_cache: dict[tuple[str, int], list[tuple]] = {}
    for entry in entries:
        code = str(entry.get("code") or "")
        date = entry.get("date")
        if not code or not isinstance(date, (int, float)):
            check(f"清单项 {checked} 的 code/date", False, repr(entry)[:120])
            checked += 1
            continue
        date = int(date)
        method = str(entry.get("method") or "")
        bars_path = os.path.join(lib, rb.BARS_DIR, f"{code}.bin.z")
        daily_path = os.path.join(lib, rb.DAILY_DIR, f"{code}.bin.z")
        bars_state = rb.decode_file(bars_path)
        daily_state = rb.decode_file(daily_path)
        checked += 1
        if method == "remove_day":
            bars_dates = set(int(x) for x in rb.payload_dates(bars_state)) if bars_state.ok else set()
            daily_dates = (set(int(x) for x in rb.payload_dates(daily_state))
                           if daily_state.ok else set())
            check(f"{code}@{date} 已从 bars 剔除", date not in bars_dates)
            check(f"{code}@{date} 已从 daily 剔除", date not in daily_dates)
            minute_entry_sum += int(entry.get("bars") or 0)
            daily_entry_sum += 1
            if source is not None:
                key = (code, date)
                if key not in source_cache:
                    source_cache[key] = rb._source_day(source, code, date)  # noqa: SLF001
                rows = source_cache[key]
                want_bars = int(entry.get("bars") or 0)
                want_close = float(entry.get("original_close") or 0.0)
                check(f"{code}@{date} 源包根数 = 清单 bars",
                      len(rows) == want_bars, f"{len(rows)} vs {want_bars}")
                got_close = float(rows[-1][5]) if rows else None
                check(f"{code}@{date} 源包末根 close = 清单原值",
                      got_close is not None and abs(got_close - want_close) < 1e-3,
                      f"{got_close} vs {want_close}")
                source_checked = True
        elif "drop_intraday" in method:
            day = rb._day_slice(bars_state.payload, date) if bars_state.ok else None  # noqa: SLF001
            got_bars = 0 if day is None else int(len(day[0]))
            want_kept = int(entry.get("kept_bars") or 0)
            check(f"{code}@{date} 清洗后根数 = kept_bars", got_bars == want_kept,
                  f"{got_bars} vs {want_kept}")
            want_close = entry.get("new_close")
            got_close = None
            if daily_state.ok:
                dates = [int(x) for x in rb.payload_dates(daily_state)]
                if date in dates:
                    i = dates.index(date)
                    n = daily_state.n
                    base = 12 + n * rb.ENTRY_INDEX
                    got_close = struct.unpack_from("<5f", daily_state.payload,
                                                   base + i * rb.ENTRY_DATA)[3]
            check(f"{code}@{date} 日线 close = 清单 new_close",
                  got_close is not None and isinstance(want_close, (int, float))
                  and abs(float(got_close) - float(want_close)) < 1e-3,
                  f"{got_close} vs {want_close}")
            row = conn.execute("SELECT bars FROM minute_day WHERE code=? AND date=?",
                               (code, date)).fetchone()
            check(f"{code}@{date} minute_day bars = kept_bars",
                  row is not None and int(row[0]) == want_kept,
                  f"{row[0] if row else None} vs {want_kept}")
            minute_entry_sum += int(entry.get("bad_count") or 0)
            daily_entry_sum += 0
            if source is not None:
                key = (code, date)
                if key not in source_cache:
                    source_cache[key] = rb._source_day(source, code, date)  # noqa: SLF001
                rows = source_cache[key]
                want_bars = int(entry.get("bars") or 0)
                check(f"{code}@{date} 源包根数 = 清单 bars", len(rows) == want_bars,
                      f"{len(rows)} vs {want_bars}")
                want_orig = entry.get("original_close")
                got_orig = float(rows[-1][5]) if rows else None
                check(f"{code}@{date} 源包末根 close = 清单原值",
                      got_orig is not None and isinstance(want_orig, (int, float))
                      and abs(got_orig - float(want_orig)) < 1e-3,
                      f"{got_orig} vs {want_orig}")
                source_checked = True
        else:
            check(f"{code}@{date} method 认识", False, method)
    summary = quality.get("summary") or {}
    removed = summary.get("removed") or {}
    after = summary.get("after") or {}
    before = summary.get("before") or {}
    minute_sum = int(conn.execute("SELECT COALESCE(SUM(bars),0) FROM minute_range")
                     .fetchone()[0])
    day_sum = int(conn.execute("SELECT COALESCE(SUM(bars),0) FROM minute_day")
                  .fetchone()[0])
    daily_sum = (int(daily.execute("SELECT COALESCE(SUM(bars),0) FROM daily_range")
                     .fetchone()[0]) if daily is not None else None)
    check("minute_range = 清单 after.minute_total",
          minute_sum == int(after.get("minute_total") or -1),
          f"{minute_sum} vs {after.get('minute_total')}")
    check("minute_day 合计 = minute_range", day_sum == minute_sum,
          f"{day_sum} vs {minute_sum}")
    if daily_sum is not None:
        check("daily_range = 清单 after.daily_total",
              daily_sum == int(after.get("daily_total") or -1),
              f"{daily_sum} vs {after.get('daily_total')}")
    equation_ok = (int(quality["lib"]["minute_total_before"])
                   - int(removed.get("minute_bars") or 0)
                   == int(quality["lib"]["minute_total_after"]))
    check("等式 before − removed = after", equation_ok, summary.get("equation", ""))
    check("逐条求和 = removed.minute_bars", minute_entry_sum == int(removed.get("minute_bars") or 0),
          f"{minute_entry_sum} vs {removed.get('minute_bars')}")
    check("逐条求和 = removed.daily_bars", daily_entry_sum == int(removed.get("daily_bars") or 0),
          f"{daily_entry_sum} vs {removed.get('daily_bars')}")
    expected_entries = (int(before.get("hits") or 0)
                        - len(summary.get("exempt") or [])
                        + int(removed.get("saturday_pairs") or 0))
    check("entries 条数 = before.hits − 豁免 + 周六", len(entries) == expected_entries,
          f"{len(entries)} vs {expected_entries}")
    reds = [row["name"] for row in checks if not row["ok"]]
    return {"green": not reds, "skipped": False, "checked": checked,
            "source_checked": source_checked, "reds": reds, "checks": checks,
            "totals": {"minute": minute_sum, "minute_day": day_sum,
                       "daily": daily_sum}}


# ---------------------------------------------------------------- 报告

def _text(report: dict[str, Any]) -> str:
    """人读摘要（`data-invariants.txt`）：一屏能看完，数字与 JSON 同源。"""
    a = report["assertions"].get("A")
    b = report["assertions"].get("B")
    c = report["assertions"].get("C")
    d = report["assertions"].get("D")
    e = report["assertions"].get("E")
    f = report["assertions"].get("F")
    q = report["assertions"].get("Q")
    mark = lambda green: "绿" if green else "红"          # noqa: E731
    lines = [
        "数据不变量扫描（票 03 / 05 / 07 共用）",
        "资源库 %s  构建 %s  生成 %s"
        % (report["lib"]["label"], report["lib"].get("built_at") or "?", report["generated_at"]),
        "",
    ]
    if a is not None:
        lines.append(
            "A 5 分钟总根数 %s（期望 %s，差 %+d）；日线 %s（期望 %s）→ %s"
            % (f"{a['minute_range']['bars']:,}", f"{a['expected']['minute']:,}",
               a["delta"]["minute"],
               f"{a['daily_range']['bars']:,}" if a.get("daily_range") else "无 daily.db",
               f"{a['expected']['daily']:,}", mark(a["green"])))
    if b is not None:
        lines.append(
            "B 末根停在 2001 年 %d 只；早于 %s 的票 %d 只（真退市，逐条见 JSON）；与源包末根不符 %d 只 → %s"
            % (b["stalled_2001_count"], b["latest_trade_day"], b["ended_early_count"],
               b["last_mismatch_count"], mark(b["green"])))
    if c is not None:
        lines.append("C 抽样 %d 只四项全等 %d/%d → %s"
                     % (c["sample"], c["sample"] - len(c["mismatches"]), c["sample"],
                        mark(c["green"])))
    if d is not None:
        lines.append(
            "D trade_day %d 天 / calendar.json %d 天；缺 %d / 多 %d / prev 不符 %d → %s"
            % (d["trade_day"]["days"], d["calendar"]["days"],
               len(d["missing_in_trade_day"]), len(d["extra_in_trade_day"]),
               d["prev_mismatch_count"], mark(d["green"])))
    if e is not None:
        lines.append(
            "E 主板单日 |收益| > %.0f%%：%d 根 / %d 只票（%s）→ %s"
            % (e["threshold"] * 100, e["hits"], e["hit_codes"],
               "判 0" if e["strict"] else "基线，不判 0",
               mark(e["green"]) if e["green"] is not None else "基线"))
        for row in e["by_code"][:8]:
            lines.append("    %s %d 根（最大 %.1f%%）"
                         % (row["code"], row["hits"], row["max_abs"] * 100))
    if f is not None:
        lines.append(
            "F 脏根（F1 邻接 + F2 价位）：%d 根 / %d 只票；最大偏移 %.0f%%；豁免 %d 根 → %s"
            % (f["hits"], f["hit_codes"], f["max_offset_pct"], f["exempt_hits"],
               mark(f["green"])))
        if f.get("before"):
            lines.append("    清洗前 %s 根 / %s 只票，最大偏移 %s%%"
                         % (f["before"].get("hits"), f["before"].get("codes"),
                            f["before"].get("max_offset_pct")))
    if q is not None:
        if q.get("skipped"):
            lines.append("Q 数据质量清单：跳过（清单不属于这份库：库总数不是 after 状态）")
        else:
            lines.append("Q 数据质量清单 %d 条；源包复算 %s；红 %d 条 → %s"
                         % (q.get("checked", 0),
                            "做了" if q.get("source_checked") else "没做（缺 --pack-root）",
                            len(q.get("reds") or []), mark(q["green"])))
    lines.append("")
    lines.append("结论 %s%s" % ("全绿" if report["verdict"]["green"] else "有红：",
                             "" if report["verdict"]["green"]
                             else " / ".join(report["verdict"]["reds"])))
    return "\n".join(lines) + "\n"


def _write_text(path: str, text: str) -> None:
    """报告落盘：临时文件 + `os.replace`（与 `rebuild_lib` 同一套原子写）。"""
    tmp = f"{path}.tmp"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    replace_with_retry(tmp, path)


def _write_json(path: str, payload: dict[str, Any]) -> None:
    """JSON 报告（缩进 1，与其它报告的写法一致；末尾换行）。"""
    _write_text(path, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scan_lib.py",
        description="资源库数据不变量扫描：A 根数 / B 停在 2001 / C 抽样对源包 / "
                    "D 交易日历 / E 主板脏点基线",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 全绿 / 1 有条红 / 2 用法或环境（库不在、要 C 却没源包）")
    parser.add_argument("--lib", default=os.environ.get("YF_RESOURCE_LIB", ""), metavar="DIR",
                        help="资源库目录（默认 $YF_RESOURCE_LIB → 四跳探测 → v1 仓库）")
    parser.add_argument("--pack-root", default=os.environ.get("YF_DATA_ROOT", ""), metavar="DIR",
                        help="原版包根（C / Q 的源包对账要它；不给就只跑库里能判的）")
    parser.add_argument("--quality", default="", metavar="FILE",
                        help="票 07 数据质量清单（默认 analysis/reports/data-quality.json）")
    parser.add_argument("--check", action="store_true",
                        help="只判断言（默认动作；显式写出来是为了与 rebuild_lib 同一套肌肉记忆）")
    parser.add_argument("--assertions", default=",".join(ASSERTIONS), metavar="A,B,D",
                        help="跑哪几条（默认 A,B,C,D,E；C 要 --pack-root）")
    parser.add_argument("--sample", type=int, default=200, metavar="N",
                        help="C 抽多少只（默认 200）")
    parser.add_argument("--seed", type=int, default=2026, metavar="N",
                        help="C 的抽样种子（默认 2026：同库同种子永远是同一批票）")
    parser.add_argument("--strict-e", action="store_true",
                        help="E 也判 0（默认只记基线：回填后复权前它不为 0 是已知事实）")
    parser.add_argument("--expect-total", type=int, default=SOURCE_TOTAL_BARS, metavar="N",
                        help="A 的 5 分钟总根数期望（默认 %d）" % SOURCE_TOTAL_BARS)
    parser.add_argument("--expect-daily", type=int, default=DAILY_TOTAL_BARS, metavar="N",
                        help="A 的日线总根数期望（默认 %d）" % DAILY_TOTAL_BARS)
    parser.add_argument("--expect-source-total", type=int, default=SOURCE_TOTAL_BARS,
                        metavar="N",
                        help="A 里「源包逐票求和」的期望（默认 %d；只有夹具/子集库要换）"
                             % SOURCE_TOTAL_BARS)
    parser.add_argument("--report", default="", metavar="FILE",
                        help="写 JSON 报告（同目录同名 .txt 是人读摘要）")
    parser.add_argument("--text", default="", metavar="FILE",
                        help="人读摘要路径（默认 = --report 换 .txt）")
    parser.add_argument("--no-text", action="store_true", help="不写人读摘要")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    utf8_console()
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    wanted = tuple(part.strip().upper() for part in str(args.assertions).split(",")
                   if part.strip())
    unknown = [name for name in wanted if name not in ASSERTIONS]
    if unknown or not wanted:
        print(f"--assertions 只认 {','.join(ASSERTIONS)}（收到 {args.assertions!r}）",
              file=sys.stderr)
        return EXIT_USAGE
    lib = resolve_lib(args.lib or None)
    if lib is None:
        print("找不到资源库（判据：目录里有 coverage.db）。试过 --lib / 四跳探测 / v1 仓库。",
              file=sys.stderr)
        return EXIT_USAGE
    if args.lib and not os.path.isfile(os.path.join(os.path.abspath(args.lib),
                                                    rb.COVERAGE_DB)):
        # 显式给了 --lib 就**不**回落到别的库：扫错库比扫不到库危险得多（报告会挂在错数上）
        print(f"--lib 指到的地方没有 {rb.COVERAGE_DB}：{os.path.abspath(args.lib)}",
              file=sys.stderr)
        return EXIT_USAGE
    pack_root = str(args.pack_root or "").strip()
    if "C" in wanted and not pack_root:
        if args.assertions != ",".join(ASSERTIONS):
            print("断言 C 要 --pack-root（或 $YF_DATA_ROOT）：它得跟源包逐票比。",
                  file=sys.stderr)
            return EXIT_USAGE
        wanted = tuple(name for name in wanted if name != "C")
        print("断言 C 跳过（没给 --pack-root）：其余断言照跑。", file=sys.stderr)

    started = time.perf_counter()
    conn = rb.open_db(os.path.join(lib, rb.COVERAGE_DB), create=False, writable=False)
    if conn is None:
        print(f"打不开 {os.path.join(lib, rb.COVERAGE_DB)}", file=sys.stderr)
        return EXIT_USAGE
    daily = rb.open_db(os.path.join(lib, rb.DAILY_DB), create=False, writable=False)
    meta = _json(os.path.join(lib, rb.META_JSON)) or {}
    stocks_rows = _json(os.path.join(lib, rb.STOCKS_JSON)) or []
    stocks = {str(row["code"]): row for row in stocks_rows
              if isinstance(row, dict) and row.get("code")}
    calendar = [int(value) for value in (_json(os.path.join(lib, CALENDAR_JSON)) or [])
                if isinstance(value, (int, float))]
    latest = calendar[-1] if calendar else int(LATEST_TRADE_DAY)
    quality_path = (os.path.abspath(args.quality) if args.quality
                    else os.path.join(_REPO, QUALITY_JSON))
    quality = _json(quality_path)
    if quality is not None and not isinstance(quality, dict):
        quality = None

    source: yifeipack.PackSource | None = None
    source_total: int | None = None
    if pack_root:
        try:
            source = yifeipack.PackSource(pack_root)
            source.scan()
        except (yifeipack.PackFormatError, OSError) as exc:
            print(f"源包打不开：{exc}", file=sys.stderr)
            conn.close()
            if daily is not None:
                daily.close()
            return EXIT_USAGE
        source_total = sum(
            source.expect(code).bars for code in source.codes if source.expect(code))

    rule("scan_lib")
    say(f"资源库 {lib}")
    say(f"源包 {'有（%d 票）' % len(source.codes) if source else '没给（A 只跟常量对，B 不查末根、C 不跑）'}")
    say(f"断言 {','.join(wanted)} / 最新交易日 {latest} / 抽样 {args.sample} seed {args.seed}")

    report: dict[str, Any] = {
        "name": "data-invariants",
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "lib": {"label": _label(lib),
                "built_at": meta.get("built_at"),
                "codes": meta.get("codes"),
                "total_bars": meta.get("total_bars"),
                "trade_days": meta.get("trade_days")},
        "pack_root": ({"label": _label(pack_root), "codes": len(source.codes),
                       "total_bars": source_total} if source else None),
        "params": {"assertions": list(wanted), "sample": int(args.sample),
                   "seed": int(args.seed), "latest_trade_day": latest,
                   "surge_threshold": SURGE_THRESHOLD, "strict_e": bool(args.strict_e),
                   "expect_total": int(args.expect_total),
                   "expect_daily": int(args.expect_daily),
                   "expect_source_total": int(args.expect_source_total),
                   "quality": _label(quality_path), "quality_found": quality is not None},
        "assertions": {},
    }
    reds: list[str] = []
    if "A" in wanted:
        report["assertions"]["A"] = scan_a(conn, daily, meta, args.expect_total,
                                           args.expect_daily, source_total,
                                           args.expect_source_total, quality)
        if not report["assertions"]["A"]["green"]:
            reds.append("A")
    if "B" in wanted:
        report["assertions"]["B"] = scan_b(conn, stocks, latest, source)
        if not report["assertions"]["B"]["green"]:
            reds.append("B")
    if "C" in wanted:
        codes = [row[0] for row in conn.execute("SELECT code FROM minute_range")]
        report["assertions"]["C"] = scan_c(source, lib, codes, args.sample, args.seed,
                                           quality)
        if not report["assertions"]["C"]["green"]:
            reds.append("C")
    if "D" in wanted:
        report["assertions"]["D"] = scan_d(conn, lib)
        if not report["assertions"]["D"]["green"]:
            reds.append("D")
    if "E" in wanted:
        report["assertions"]["E"] = scan_e(lib, conn, stocks, strict=args.strict_e)
        if report["assertions"]["E"]["green"] is False:
            reds.append("E")
    if "F" in wanted:
        report["assertions"]["F"] = scan_f(lib, quality)
        if not report["assertions"]["F"]["green"]:
            reds.append("F")
    if "Q" in wanted:
        report["assertions"]["Q"] = scan_q(conn, daily, lib, quality, source,
                                           required=bool(args.quality))
        if not report["assertions"]["Q"]["green"]:
            reds.append("Q")

    if daily is not None:
        daily.close()
    conn.close()
    if source is not None:
        source.close()

    report["verdict"] = {"green": not reds, "reds": reds,
                         "spent_s": round(time.perf_counter() - started, 1)}

    text = _text(report)
    say("")
    say(text.rstrip())
    if args.report:
        _write_json(os.path.abspath(args.report), report)
        say(f"JSON  {os.path.abspath(args.report)}")
        if not args.no_text:
            text_path = os.path.abspath(args.text) if args.text else os.path.splitext(
                os.path.abspath(args.report))[0] + ".txt"
            _write_text(text_path, text)
            say(f"摘要  {text_path}")
    elif args.text and not args.no_text:
        _write_text(os.path.abspath(args.text), text)
        say(f"摘要  {os.path.abspath(args.text)}")
    if source_total is not None:
        say(f"源包逐票求和 {source_total:,} 根（期望 {args.expect_source_total:,}）")
    return EXIT_OK if not reds else EXIT_RED


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
r"""从原版包重建 / 回填资源库：**幂等**、按校验判「已完成」、部分写入必重写。

    $env:JJS_PYTHON = "E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe"
    $py tools\rebuild_lib.py --pack-root $env:YF_DATA_ROOT --out $env:YF_RESOURCE_LIB --all
    $py tools\rebuild_lib.py --pack-root $env:YF_DATA_ROOT --out $env:YF_RESOURCE_LIB --check --all
    $py tools\rebuild_lib.py --pack-root $env:YF_DATA_ROOT --out <临时库> --codes sh600000,sz000016
    $py tools\rebuild_lib.py --pack-root $env:YF_DATA_ROOT --out <临时库> --codes-from codes.txt --dry-run

## 这张票要修的缺陷（不是「能导」，是「中断之后重跑与一次跑完逐字节一致」）

上一版 `build_resource_lib.py` 把 `progress.jsonl` 里的 `ok:true` 当成「这只票导全了」，
断点续跑时把整只票从后续包里剔除，于是 `--limit-packs` 试跑留下的两年数据被固化，
1,043 只票的分钟与 1,010 只票的日线永远停在 2001-12-31（39% 的 5 分钟数据没了）。

本脚本的三条口径（改之前先读票 02）：

1. **「已完成」只能由校验决定**：期望 = 该票在**全部包**里的首日 / 末日 / 天数 / 每日根数
   （`juejinshu.data.yifeipack`，84 个 `.idx` 的目录，不看 `.dat`）；然后与库内
   `bars/<code>.bin.z` 的**实际内容**比。`progress.jsonl` 只当线索（报告里会露一行），
   **文件存在更不是结论**。
2. **部分写入必须被识别并重写**：截断的 zlib、头对不上、长度与根数不符、日期列与期望
   对不上，一律判「未完成」并原子重写（临时文件 + `fsync` + `os.replace` 忙等重试；
   Windows 上目标正被读会撞 `WinError 5`，见 `core/store.replace_with_retry`）。
   索引行与文件不一致（两次提交之间崩过）同样算未完成，按票重写那几行。
3. **幂等**：连跑两次，第二次**零字节变化** —— 产物里没有「这次跑出来的时间戳」，
   `meta.json` 的 `built_at` 只在计数真的变了才更新；索引行只为真写过的票动；
   `trade_day` 只补差；账本内容不变就不重写。

## 写什么

| 产物 | 什么时候写 |
|---|---|
| `bars/<code>.bin.z` | 校验判「未完成」时（`YF5M` v1 + 12B 索引/根 + 20B 数据/根，整块 zlib-6） |
| `daily/<code>.bin.z` | 该票日线**缺**期望里的某些交易日时（`flags=1`：扩展列 + 名称区，与既有 3,773 份同格式） |
| `coverage.db` | `minute_range` / `minute_day` 按票覆盖写；`trade_day` 按缺补 |
| `daily.db` | `daily_range` 按票覆盖写 |
| `meta.json` | `codes` / `total_bars` / `zip_bytes` / `trade_days` **从实际状态重算**（不是本次累加器） |
| `rebuild-ledger.jsonl` | 每票的起止 / 根数 / 载荷 sha256 留档（**预期**的留档，不是结论） |

日线**不覆盖外部口径**：库里有些票的日线不是本脚本写的（`cache/fsdb/qfq` 那 30 只），
判据是「现有日线是否**缺**期望的交易日」—— 不缺就保留（报告里计「保留外部日线」），
缺才重算。**那 30 只实测并不是前复权**（`_notes/release-1.0/BRIEF.md` §2.4：与未复权的
5 分钟逐字节相等、逐日比值恒 1.0），保留它们只是为了不把外部来源的字节换掉。

## 退出码

`0` 完成 / `--check` 无缺口；`1` `--check` 有缺口；`2` 用法或环境（缺库、缺包、包结构错、
有票重算失败）；`75` `--stop-after` 触发的中断（**只给测试**，模拟跑到一半断电）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import struct
import sys
import time
import zlib
from array import array
from dataclasses import dataclass, field
from typing import Iterable, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
for _path in (_REPO, _HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from juejinshu.core.store import replace_with_retry                # noqa: E402
from juejinshu.data.yifeipack import (Expect, PackFormatError,     # noqa: E402
                                      PackSource, ShareCapital, float_shares,
                                      turnover_pct)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except (AttributeError, ValueError, OSError):
        pass

from _console import rule, say, utf8_console                       # noqa: E402

# ---------------------------------------------------------------- 库内格式

MAGIC = b"YF5M"
VERSION = 1
ENTRY_INDEX = 12
ENTRY_DATA = 20
ENTRY_EXT = 16

BARS_DIR = "bars"
DAILY_DIR = "daily"
COVERAGE_DB = "coverage.db"
DAILY_DB = "daily.db"
META_JSON = "meta.json"
STOCKS_JSON = "stocks.json"
CALENDAR_JSON = "calendar.json"
PROGRESS_JSONL = "progress.jsonl"
LEDGER_JSONL = "rebuild-ledger.jsonl"

EXIT_OK = 0
EXIT_GAP = 1
EXIT_USAGE = 2
EXIT_STOPPED = 75

COVERAGE_DDL = """
CREATE TABLE IF NOT EXISTS minute_range (
    code  TEXT PRIMARY KEY,
    first INTEGER NOT NULL,
    last  INTEGER NOT NULL,
    days  INTEGER NOT NULL,
    bars  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS minute_day (
    code TEXT NOT NULL,
    date INTEGER NOT NULL,
    bars INTEGER NOT NULL,
    PRIMARY KEY (code, date)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS trade_day (
    date INTEGER PRIMARY KEY,
    prev INTEGER
);
"""

DAILY_DDL = """
CREATE TABLE IF NOT EXISTS daily_range (
    code  TEXT PRIMARY KEY,
    first INTEGER NOT NULL,
    last  INTEGER NOT NULL,
    bars  INTEGER NOT NULL
);
"""

META_DEFAULTS = {
    "version": 1,
    "source": "yifei-packed stockdata/min5",
    "granularity": "5m",
    "note": "15/30/60/120 分钟由 5 分钟聚合，不单独存储",
}


# ---------------------------------------------------------------- 载荷

def pack_minutes(records: Sequence[Sequence[float]]) -> bytes:
    """`[(date, time, o, h, l, c, v)]`（已按 `(date, time)` 升序）→ 未压缩载荷。

    与 v1 `build_resource_lib.pack_records()` **逐字节同构**：头 12 B + 索引 n×12
    + 数据 n×20。压缩级别固定（`zlib.compress(..., 6)`），所以「同输入 → 同字节」——
    中断后重跑与一次跑完逐字节相等靠的就是这一条。
    """
    n = len(records)
    head = MAGIC + struct.pack("<HHI", VERSION, 0, n)
    index = bytearray(n * ENTRY_INDEX)
    data = bytearray(n * ENTRY_DATA)
    pack_into = struct.pack_into
    for i, (date, moment, o, h, l, c, v) in enumerate(records):
        pack_into("<III", index, i * ENTRY_INDEX, date, moment, i * ENTRY_DATA)
        pack_into("<5f", data, i * ENTRY_DATA, o, h, l, c, v)
    return head + bytes(index) + bytes(data)


def pack_daily(rows: Sequence[tuple[int, float, float, float, float, float]],
               name: str, cap: ShareCapital | None) -> bytes:
    """日线载荷（`flags=1`）：OHLCV + 扩展列（turnover/vol_ratio/pre_close/float_share）
    + 名称区（每根 `u16 长度 + UTF-8`）。

    与 v1 `build_resource_lib_daily.pack_daily()` 同格式、扩展列同算式
    （`rebuild_daily_from_min5.daily_bars()`）：`pre_close` = 上一根 close（首根用自身
    open），`turnover`/`vol_ratio` 按 `FINANCE.dat` 股本与「前 5 个正量日均量」派生。
    聚合规则本身是 BRIEF §2.2 那一条（open 首根 / high max / low min / close 末根）。
    """
    n = len(rows)
    if not n:
        raise ValueError("日线没有任何一天，不能写空文件")
    head = MAGIC + struct.pack("<HHI", VERSION, 1, n)
    index = bytearray(n * ENTRY_INDEX)
    data = bytearray(n * ENTRY_DATA)
    ext = bytearray(n * ENTRY_EXT)
    names = bytearray()
    raw_name = (name or "").encode("utf-8")
    name_field = struct.pack("<H", len(raw_name)) + raw_name
    volumes = [row[5] for row in rows]
    shares = float_shares(cap)
    prev_close: float | None = None
    pack_into = struct.pack_into
    for i, (date, o, h, l, c, v) in enumerate(rows):
        pack_into("<III", index, i * ENTRY_INDEX, date, 0, i * ENTRY_DATA)
        pack_into("<5f", data, i * ENTRY_DATA, o, h, l, c, v)
        window = [x for x in volumes[max(0, i - 5):i] if x > 0]
        vol_ratio = (v / (sum(window) / len(window))) if (window and v) else 0.0
        pre_close = prev_close if prev_close is not None else o
        pack_into("<4f", ext, i * ENTRY_EXT,
                  turnover_pct(v, cap), float(vol_ratio), float(pre_close), shares)
        names += name_field
        prev_close = c
    return head + bytes(index) + bytes(data) + bytes(ext) + bytes(names)


def compress(payload: bytes) -> bytes:
    """整块 zlib-6（v1 实测压到 37%，级别固定 = 字节可复现）。"""
    return zlib.compress(payload, 6)


# ---------------------------------------------------------------- 读库内文件

@dataclass(frozen=True)
class FileState:
    """一个 `bars/` 或 `daily/` 文件的**校验结果**（不是「文件在不在」）。"""

    path: str
    ok: bool
    reason: str = ""
    n: int = 0
    first: int = 0
    last: int = 0
    payload: bytes = b""


def decode_file(path: str) -> FileState:
    """读一个库内文件并做结构校验；任何一处不对就 `ok=False` 并给理由。

    判据（只看**内容**）：能解压、魔数 `YF5M`、版本 1、根数 > 0、总长度与根数相符、
    索引里的 `data_offset` 必须是 `i*20`、`flags=1` 时名称区能一段段走到底。
    逐日根数与期望的比较在 `Rebuilder._gaps()` —— 这里只判「文件本身完不完整」。
    """
    name = os.path.basename(path)
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return FileState(path, False, f"{name} 不在")
    except OSError as exc:
        return FileState(path, False, f"{name} 读不了：{type(exc).__name__} {exc}")
    try:
        payload = zlib.decompress(raw)
    except zlib.error as exc:
        return FileState(path, False, f"{name} 解不开（截断 / 半写）：{exc}")
    if len(payload) < 12:
        return FileState(path, False, f"{name} 载荷只有 {len(payload)} 字节")
    if payload[:4] != MAGIC:
        return FileState(path, False, f"{name} 魔数 {payload[:4]!r}")
    version, flags, n = struct.unpack_from("<HHI", payload, 4)
    if version != VERSION:
        return FileState(path, False, f"{name} 版本 {version}")
    if n <= 0:
        return FileState(path, False, f"{name} 根数 {n}")
    size = len(payload)
    bars_end = 12 + n * ENTRY_INDEX + n * ENTRY_DATA
    need = bars_end + (n * ENTRY_EXT if flags else 0)
    if size < need:
        return FileState(path, False, f"{name} 长度 {size} < 头声明的 {need}（截断 / 半写）")
    index = array("I")
    index.frombytes(payload[12:12 + n * ENTRY_INDEX])
    offsets = index[2::3]
    if offsets[0] != 0 or offsets[n - 1] != (n - 1) * ENTRY_DATA:
        return FileState(path, False,
                         f"{name} 索引偏移不对（首 {offsets[0]} / 末 {offsets[n - 1]}）")
    if flags:
        problem = _name_area_problem(payload, need, n)
        if problem:
            return FileState(path, False, f"{name} {problem}")
    dates = index[0::3]
    return FileState(path, True, "", n=n, first=dates[0], last=dates[-1], payload=payload)


def _name_area_problem(payload: bytes, start: int, n: int) -> str:
    """`flags=1` 的名称区：`n` 段 `u16 长度 + UTF-8` 必须走得完。

    **只判「走不完」**（截断/半写），不判「多出几个字节」：多出来的尾巴读不坏任何东西，
    而把一份能读的日线判成坏文件会触发重写 —— 那正是「不要把外部口径的日线覆盖成
    5 分钟聚合」要避免的事。
    """
    pos = start
    size = len(payload)
    for _ in range(n):
        if pos + 2 > size:
            return "名称区被截断"
        length = struct.unpack_from("<H", payload, pos)[0]
        pos += 2 + length
        if pos > size:
            return "名称区被截断"
    return ""


def payload_dates(state: FileState) -> array:
    """载荷里的日期列（`n` 个 `YYYYMMDD`，正常应升序）。"""
    dates = array("I")
    dates.frombytes(state.payload[12:12 + state.n * ENTRY_INDEX])
    return dates[0::3]


def day_map_of_dates(dates: Iterable[int]) -> tuple[tuple[int, int], ...]:
    """日期列 → `((date, bars), …)`（按出现顺序）。"""
    out: list[tuple[int, int]] = []
    prev = -1
    count = 0
    for value in dates:
        if value != prev:
            if prev >= 0:
                out.append((prev, count))
            prev = value
            count = 0
        count += 1
    if prev >= 0:
        out.append((prev, count))
    return tuple(out)


def aggregate_daily(state: FileState) -> list[tuple[int, float, float, float, float, float]]:
    """把 5 分钟载荷聚成日线行：open 首根 / high max / low min / close 末根 / volume 求和。"""
    n = state.n
    base = 12 + n * ENTRY_INDEX
    rows: list[tuple[int, float, float, float, float, float]] = []
    current = -1
    o = h = l = c = v = 0.0
    for date, (bo, bh, bl, bc, bv) in zip(
            payload_dates(state),
            struct.iter_unpack("<5f", state.payload[base:base + n * ENTRY_DATA])):
        if date != current:
            if current >= 0:
                rows.append((current, o, h, l, c, v))
            current, o, h, l, c, v = date, bo, bh, bl, bc, bv
        else:
            h = max(h, bh)
            l = min(l, bl)
            c = bc
            v += bv
    if current >= 0:
        rows.append((current, o, h, l, c, v))
    return rows


# ---------------------------------------------------------------- 落盘

def write_bytes_atomic(path: str, data: bytes) -> None:
    """临时文件 + `fsync` + 忙等重试的 `os.replace`（Windows 上目标正被读会 `WinError 5`）。

    写一半崩掉只会留下 `<name>.tmp`，**不会**留下半个目标文件 —— 所以「截断的
    `bars/<code>.bin.z`」只可能来自更早的非原子写或坏盘，`decode_file()` 负责认出来。
    """
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    replace_with_retry(tmp, path)


# ---------------------------------------------------------------- 账本

@dataclass
class Ledger:
    """`rebuild-ledger.jsonl`：每票的起止 / 根数 / 载荷 sha256（**预期**的留档）。"""

    path: str
    header: dict = field(default_factory=dict)
    rows: dict[str, dict] = field(default_factory=dict)
    raw: str = ""


def read_ledger(path: str) -> Ledger:
    ledger = Ledger(path=path)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return ledger
    ledger.raw = text
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("kind") == "header":
            ledger.header = row
        elif row.get("kind") == "code" and row.get("code"):
            ledger.rows[row["code"]] = row
    return ledger


def render_ledger(header: dict, rows: Iterable[dict]) -> str:
    """**确定性**序列化：头一行 + 按 code 排序的票行，分隔符固定。

    同一份输入渲染两次必须逐字节相同 —— 否则「连跑两次零字节变化」这条就破了。
    """
    lines = [json.dumps(header, ensure_ascii=False, sort_keys=True, separators=(",", ":"))]
    for row in sorted(rows, key=lambda item: item["code"]):
        lines.append(json.dumps(row, ensure_ascii=False, sort_keys=True,
                                separators=(",", ":")))
    return "\n".join(lines) + "\n"


def file_digest(path: str) -> tuple[str, int, str] | None:
    """`(文件名, 字节数, sha256)`；文件不在就 None。"""
    try:
        with open(path, "rb") as fh:
            blob = fh.read()
    except OSError:
        return None
    return (os.path.basename(path), len(blob), hashlib.sha256(blob).hexdigest())


# ---------------------------------------------------------------- 比对

@dataclass
class Gap:
    """一只票的缺口形状（`--check` 打印它）。`missing_runs` 按**交易日**连成段。"""

    missing_runs: tuple[tuple[int, int, int], ...] = ()   # (起, 止, 根数)
    missing_days: int = 0
    missing_bars: int = 0
    short_days: tuple[tuple[int, int, int], ...] = ()     # (date, 实际, 期望)
    extra_days: tuple[tuple[int, int], ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.missing_runs or self.short_days or self.extra_days)


def compare_days(expected: Sequence[tuple[int, int]],
                 actual: Sequence[tuple[int, int]]) -> Gap:
    """期望的逐日根数 vs 实际的逐日根数（缺口按期望序列里的连续段折起来）。"""
    got = dict(actual)
    want_dates = {date for date, _bars in expected}
    runs: list[tuple[int, int, int]] = []
    missing_days = 0
    missing_bars = 0
    previous_missing = False
    for date, bars in expected:
        if date in got:
            previous_missing = False
            continue
        missing_days += 1
        missing_bars += bars
        if previous_missing and runs:
            start, _end, count = runs[-1]
            runs[-1] = (start, date, count + bars)
        else:
            runs.append((date, date, bars))
        previous_missing = True
    short = tuple((date, got[date], bars) for date, bars in expected
                  if date in got and got[date] != bars)
    missing_bars += sum(want - have for _date, have, want in short)
    extra = tuple((date, bars) for date, bars in actual if date not in want_dates)
    return Gap(missing_runs=tuple(runs), missing_days=missing_days,
               missing_bars=missing_bars, short_days=short, extra_days=extra)


def column_matches(dates: array, expected: Sequence[tuple[int, int]]) -> bool:
    """实际日期列与期望逐日根数**逐个相等**（C 级数组比较，不做 Python 循环）。

    这是「每日根数」这条判据的快路径：期望展开成 `date` 重复 `bars` 次，与实际日期列
    直接比 —— 根数、顺序、哪天缺一根都在这一比里。
    """
    wanted = array("I")
    for date, bars in expected:
        wanted.extend(array("I", [date]) * bars)
    return len(dates) == len(wanted) and dates == wanted


# ---------------------------------------------------------------- 主体

@dataclass
class CodeResult:
    """一只票这一轮做了什么（报告与测试都读它）。"""

    code: str
    action: str          # "ok" / "write" / "index" / "failed"
    reason: str = ""
    bars: int = 0
    gaps: Gap | None = None
    daily_action: str = ""
    wrote_bytes: int = 0
    day_counts: tuple[tuple[int, int], ...] = ()


class Rebuilder:
    """一轮重建 / 检查的全部状态。"""

    def __init__(self, lib: str, source: PackSource, *, names: dict[str, str] | None = None,
                 coverage: sqlite3.Connection | None = None,
                 daily: sqlite3.Connection | None = None,
                 dry_run: bool = False, stop_after: int = 0) -> None:
        self.lib = os.path.abspath(lib)
        self.source = source
        self.names = names or {}
        self.coverage = coverage
        self.daily_db = daily
        self.dry_run = dry_run
        self.stop_after = stop_after
        self.bars_dir = os.path.join(self.lib, BARS_DIR)
        self.daily_dir = os.path.join(self.lib, DAILY_DIR)
        self.ledger = read_ledger(os.path.join(self.lib, LEDGER_JSONL))
        self.ledger_rows: dict[str, dict] = {}
        self.results: list[CodeResult] = []
        self.failures: list[str] = []
        self.writes = 0
        self.index_fixes = 0
        self.daily_kept: list[str] = []
        self._days_cache: dict[str, tuple[tuple[int, int], ...]] = {}

    # -- 期望 -------------------------------------------------------
    def expect(self, code: str) -> Expect | None:
        return self.source.expect(code)

    def expected_days(self, code: str) -> tuple[tuple[int, int], ...]:
        cached = self._days_cache.get(code)
        if cached is None:
            cached = self.source.day_counts(code)
            self._days_cache[code] = cached
        return cached

    # -- 判据 -------------------------------------------------------
    def gaps_of(self, code: str, expect: Expect, state: FileState) -> Gap:
        """实际内容 vs 期望（首日 / 末日 / 根数 / 每日根数）。"""
        expected = self.expected_days(code)
        if not state.ok:
            runs = ((expected[0][0], expected[-1][0],
                     sum(bars for _date, bars in expected)),) if expected else ()
            return Gap(missing_runs=runs, missing_days=len(expected),
                       missing_bars=sum(bars for _date, bars in expected))
        dates = payload_dates(state)
        if state.first == expect.first and state.last == expect.last \
                and column_matches(dates, expected):
            return Gap()
        return compare_days(expected, day_map_of_dates(dates))

    @staticmethod
    def reason_of(state: FileState, gap: Gap) -> str:
        if not state.ok:
            return state.reason
        parts = []
        if gap.missing_runs:
            parts.append(f"缺 {gap.missing_days} 天 / {gap.missing_bars:,} 根")
        if gap.short_days:
            parts.append(f"{len(gap.short_days)} 天根数不足")
        if gap.extra_days:
            parts.append(f"{len(gap.extra_days)} 天源包里没有")
        return "；".join(parts) or "内容与期望不符"

    def index_ok(self, code: str, days: Sequence[tuple[int, int]],
                 daily: FileState) -> bool:
        """两张索引表是否与这一份内容一致：`minute_range` / `minute_day` / `daily_range`。"""
        if self.coverage is None:
            return True
        want_range = ((days[0][0], days[-1][0], len(days),
                       sum(bars for _date, bars in days)) if days else None)
        try:
            row = self.coverage.execute(
                "SELECT first, last, days, bars FROM minute_range WHERE code=?",
                (code,)).fetchone()
            rows = self.coverage.execute(
                "SELECT date, bars FROM minute_day WHERE code=? ORDER BY date",
                (code,)).fetchall()
        except sqlite3.Error:
            return False
        if (tuple(row) if row else None) != want_range:
            return False
        if tuple((int(date), int(bars)) for date, bars in rows) != tuple(days):
            return False
        if self.daily_db is not None and daily.ok:
            try:
                got = self.daily_db.execute(
                    "SELECT first, last, bars FROM daily_range WHERE code=?",
                    (code,)).fetchone()
            except sqlite3.Error:
                return False
            if (tuple(got) if got else None) != (daily.first, daily.last, daily.n):
                return False
        return True

    # -- 写 ---------------------------------------------------------
    def rebuild_code(self, code: str) -> CodeResult:
        """从源包重导这一只：写 `bars/`（+ 该写的 `daily/`）。写完**回读**校验。"""
        records = self.source.records(code)
        if not records:
            raise PackFormatError(f"{code}: 源包里读到 0 根")
        counts = _count_by_day(records)
        expected = self.expected_days(code)
        if counts != expected:
            raise PackFormatError(
                f"{code}: 重读根数与目录不符（{len(counts)} 天 / "
                f"{sum(c for _, c in counts)} 根 vs 目录 {len(expected)} 天 / "
                f"{sum(c for _, c in expected)} 根）")
        payload = pack_minutes(records)
        raw = compress(payload)
        bars_path = os.path.join(self.bars_dir, f"{code}.bin.z")
        wrote = 0
        if not self.dry_run:
            write_bytes_atomic(bars_path, raw)
            wrote += len(raw)
            back = decode_file(bars_path)
            if not back.ok or back.payload != payload:
                raise PackFormatError(f"{code}: 回读校验失败（{back.reason or '字节不同'}）")
        state = FileState(bars_path, True, "", n=len(records),
                          first=records[0][0], last=records[-1][0], payload=payload)
        daily_action, daily_wrote, _daily_state = self._handle_daily(code, state, expected)
        return CodeResult(code, "write", "", bars=len(records), daily_action=daily_action,
                          wrote_bytes=wrote + daily_wrote, day_counts=counts)

    def _handle_daily(self, code: str, state: FileState,
                      expected: Sequence[tuple[int, int]]) -> tuple[str, int, FileState]:
        """日线：**缺期望的交易日**才重算；不缺就保留（外部来源那 30 只，实测并非前复权）。"""
        path = os.path.join(self.daily_dir, f"{code}.bin.z")
        current = decode_file(path)
        if current.ok:
            have = {date for date, _bars in day_map_of_dates(payload_dates(current))}
            if all(day[0] in have for day in expected):
                self.daily_kept.append(code)
                return "kept", 0, current
        rows = aggregate_daily(state)
        if not rows:
            return "none", 0, current
        payload = pack_daily(rows, self.names.get(code, ""), self.source.share_capital(code))
        raw = compress(payload)
        if self.dry_run:
            return "write", 0, current
        write_bytes_atomic(path, raw)
        return "write", len(raw), decode_file(path)

    # -- 一轮 -------------------------------------------------------
    def run(self, codes: Sequence[str]) -> None:
        """按 code 顺序处理（**确定性**：`--stop-after` 停在哪一只才可复现）。"""
        for code in codes:
            expect = self.expect(code)
            if expect is None:
                self.results.append(CodeResult(code, "ok", "源包里没有这只票"))
                continue
            expected = self.expected_days(code)
            state = decode_file(os.path.join(self.bars_dir, f"{code}.bin.z"))
            gap = self.gaps_of(code, expect, state)
            if gap.empty:
                daily_action, daily_bytes, daily_state = self._handle_daily(
                    code, state, expected)
                index_ok = self.index_ok(code, expected, daily_state)
                if index_ok and daily_action != "write":
                    self.results.append(CodeResult(code, "ok", "", bars=state.n,
                                                   day_counts=expected))
                    self._remember(code, expect, state, len(expected))
                    continue
                self._repair_index(code, expected)
                action = "write" if daily_action == "write" else "index"
                self.results.append(CodeResult(code, action,
                                               "日线重算" if daily_action == "write"
                                               else "索引行与文件不一致",
                                               bars=state.n, daily_action=daily_action,
                                               wrote_bytes=daily_bytes, day_counts=expected))
                if action == "write":
                    self.writes += 1
                    say(f"  {code} 补写日线（分钟没坏）")
                else:
                    say(f"  {code} 补索引行（文件本身没问题）")
                self._remember(code, expect, state, len(expected))
                if self.stop_after and self.writes >= self.stop_after:
                    raise _Stopped(f"写了 {self.writes} 只就按 --stop-after 中断")
                continue
            before = state
            try:
                result = self.rebuild_code(code)
            except (PackFormatError, OSError, ValueError, zlib.error) as exc:
                self.failures.append(f"{code}: {exc}")
                self.results.append(CodeResult(code, "failed", str(exc)))
                say(f"  ! {code} 重算失败：{exc}")
                continue
            self.writes += 1
            self.results.append(result)
            after = decode_file(os.path.join(self.bars_dir, f"{code}.bin.z"))
            if after.ok:
                if self.coverage is not None:
                    self._repair_index(code, result.day_counts)
                self._remember(code, expect, after, len(result.day_counts))
            say(f"  {code} 写 bars {result.bars:,} 根"
                + (f" / daily {result.daily_action}" if result.daily_action else "")
                + f"（{self.reason_of(before, gap)}）")
            if self.stop_after and self.writes >= self.stop_after:
                raise _Stopped(f"写了 {self.writes} 只就按 --stop-after 中断")

    def _repair_index(self, code: str, days: Sequence[tuple[int, int]]) -> None:
        """把这一只的 `minute_range` / `minute_day` / `daily_range` 覆盖成这一份内容。"""
        if self.dry_run or not days:
            return
        if self.coverage is not None:
            self.coverage.execute("DELETE FROM minute_day WHERE code=?", (code,))
            self.coverage.executemany(
                "INSERT INTO minute_day(code, date, bars) VALUES(?,?,?)",
                [(code, date, bars) for date, bars in days])
            self.coverage.execute(
                "INSERT OR REPLACE INTO minute_range(code, first, last, days, bars) "
                "VALUES(?,?,?,?,?)",
                (code, days[0][0], days[-1][0], len(days),
                 sum(bars for _date, bars in days)))
            self.coverage.commit()
            self.index_fixes += 1
        if self.daily_db is not None:
            state = decode_file(os.path.join(self.daily_dir, f"{code}.bin.z"))
            if state.ok:
                self.daily_db.execute(
                    "INSERT OR REPLACE INTO daily_range(code, first, last, bars) "
                    "VALUES(?,?,?,?)", (code, state.first, state.last, state.n))
                self.daily_db.commit()

    def _remember(self, code: str, expect: Expect, state: FileState, days: int) -> None:
        """账本行：只记**校验通过**的票（写进去的就是这份字节）。"""
        if not state.ok:
            return
        row = {
            "kind": "code",
            "code": code,
            "first": state.first,
            "last": state.last,
            "bars": state.n,
            "days": days,
            "sha256": hashlib.sha256(state.payload).hexdigest(),
        }
        if (state.first, state.last, state.n) != (expect.first, expect.last, expect.bars):
            row["drift"] = [expect.first, expect.last, expect.bars]
        daily = decode_file(os.path.join(self.daily_dir, f"{code}.bin.z"))
        if daily.ok:
            row["daily"] = {"first": daily.first, "last": daily.last, "bars": daily.n,
                            "sha256": hashlib.sha256(daily.payload).hexdigest()}
        self.ledger_rows[code] = row

    # -- 收尾 -------------------------------------------------------
    def header(self) -> dict:
        return {
            "kind": "header",
            "v": 1,
            "format": "yf5m/v1",
            "packs": [list(item) for item in self.source.fingerprint()],
            "names": list(file_digest(os.path.join(self.lib, STOCKS_JSON)) or ()),
        }

    def flush_ledger(self) -> str:
        """账本只在**内容真的变了**时重写（幂等：第二次一个字节都不动）。"""
        if not self.ledger_rows:
            return "empty"
        text = render_ledger(self.header(), self.ledger_rows.values())
        path = os.path.join(self.lib, LEDGER_JSONL)
        if text == self.ledger.raw:
            return "unchanged"
        if self.dry_run:
            return "would-write"
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        replace_with_retry(tmp, path)
        return "written"


class _Stopped(RuntimeError):
    """`--stop-after` 触发（只给测试用：模拟跑到一半断电）。"""


def _count_by_day(records: Sequence[Sequence[float]]) -> tuple[tuple[int, int], ...]:
    out: list[tuple[int, int]] = []
    prev: float | int = -1
    count = 0
    for row in records:
        if row[0] != prev:
            if prev >= 0:
                out.append((int(prev), count))
            prev = row[0]
            count = 0
        count += 1
    if prev >= 0:
        out.append((int(prev), count))
    return tuple(out)


# ---------------------------------------------------------------- 索引库

def open_db(path: str, *, create: bool, writable: bool) -> sqlite3.Connection | None:
    """打开索引库。`--check` / `--dry-run` 用只读 URI，一个字节都不写。"""
    if not writable:
        if not os.path.exists(path):
            return None
        uri = "file:{}?mode=ro".format(path.replace("\\", "/").replace("?", "%3f"))
        try:
            return sqlite3.connect(uri, uri=True, timeout=5.0)
        except sqlite3.Error:
            return None
    if not create and not os.path.exists(path):
        return None
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    return conn


def calendar_dates(lib: str) -> list[int]:
    """`calendar.json` 的日期列；不在 / 读坏 → `[]`（退回「按 `minute_day` 现算」的旧口径）。"""
    try:
        with open(os.path.join(lib, CALENDAR_JSON), "r", encoding="utf-8") as fh:
            rows = json.load(fh)
    except (OSError, ValueError):
        return []
    out: list[int] = []
    for value in rows if isinstance(rows, list) else []:
        try:
            out.append(int(value))
        except (TypeError, ValueError):
            continue
    return out


def wanted_trade_days(conn: sqlite3.Connection, lib: str) -> tuple[list[int], list[int]]:
    """`trade_day` 该有的日期序列 + 「数据里有、日历里没有」的日期。

    **权威是 `calendar.json`**（有的话）。`minute_day` 是数据事实，单只票的脏点不该把
    日历撑开：真库的 `20100327`（周六）只有 `sz002211` 一只、48 根，回填也消不掉它
    （源包就那样），但它不是交易日。日历区间**之外**的日期照旧补进来（日历陈旧时新
    数据不能丢）；区间内、日历里没有的只报出来，由脏点清单去清。
    """
    rows = [int(row[0]) for row in conn.execute(
        "SELECT DISTINCT date FROM minute_day ORDER BY date")]
    calendar = calendar_dates(lib)
    if not calendar:
        return rows, []
    lo, hi = calendar[0], calendar[-1]
    inside = set(calendar)
    extra = [date for date in rows if date < lo or date > hi]
    dropped = [date for date in rows if lo <= date <= hi and date not in inside]
    return sorted(set(calendar) | set(extra)), dropped


def sync_trade_day(conn: sqlite3.Connection, *, dry_run: bool,
                   lib: str = "") -> tuple[int, int, int, list[int]]:
    """`trade_day` 按缺补 / 按 prev 漂移修，返回 `(新增, 改 prev, 删除, 日历外丢弃)`。

    只补差：整表重写在幂等口径下等于「每次跑都把表重写一遍」，虽然内容一样，
    但没有必要动它 —— 「连跑两次零字节变化」要的正是这个。

    `lib` 给了就去读它的 `calendar.json`（票 03：D 断言要求 `trade_day` 与日历相等）；
    没给 / 读不到就退回旧口径（`SELECT DISTINCT date FROM minute_day`）。
    """
    days, dropped = wanted_trade_days(conn, lib) if lib else (
        [int(row[0]) for row in conn.execute(
            "SELECT DISTINCT date FROM minute_day ORDER BY date")], [])
    wanted = [(days[i], days[i - 1] if i else 0) for i in range(len(days))]
    have = dict(conn.execute("SELECT date, prev FROM trade_day"))
    insert = [row for row in wanted if row[0] not in have]
    update = [(prev, date) for date, prev in wanted if date in have and have[date] != prev]
    wanted_dates = {row[0] for row in wanted}
    delete = [date for date in have if date not in wanted_dates]
    if dry_run:
        return len(insert), len(update), len(delete), dropped
    if insert:
        conn.executemany("INSERT INTO trade_day(date, prev) VALUES(?,?)", insert)
    if update:
        conn.executemany("UPDATE trade_day SET prev=? WHERE date=?", update)
    if delete:
        conn.executemany("DELETE FROM trade_day WHERE date=?", [(d,) for d in delete])
    conn.commit()
    return len(insert), len(update), len(delete), dropped


def recount_meta(lib: str, coverage: sqlite3.Connection | None,
                 daily: sqlite3.Connection | None) -> dict:
    """从**实际状态**重算 meta 里的计数（不是本次运行的累加器）。"""
    out: dict = {}
    if coverage is not None:
        codes, bars, first, last = coverage.execute(
            "SELECT COUNT(*), COALESCE(SUM(bars),0), COALESCE(MIN(first),0), "
            "COALESCE(MAX(last),0) FROM minute_range").fetchone()
        trade_days = coverage.execute("SELECT COUNT(*) FROM trade_day").fetchone()[0]
        out["minute"] = {"codes": int(codes), "total_bars": int(bars),
                         "trade_days": int(trade_days),
                         "covered_from": int(first), "covered_to": int(last),
                         "zip_bytes": _dir_bytes(os.path.join(lib, BARS_DIR))}
    if daily is not None:
        codes, bars, first, last = daily.execute(
            "SELECT COUNT(*), COALESCE(SUM(bars),0), COALESCE(MIN(first),0), "
            "COALESCE(MAX(last),0) FROM daily_range").fetchone()
        out["daily"] = {"codes": int(codes), "total_bars": int(bars),
                        "covered_from": int(first), "covered_to": int(last),
                        "zip_bytes": _dir_bytes(os.path.join(lib, DAILY_DIR))}
    return out


def _dir_bytes(path: str) -> int:
    total = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_file():
                        total += entry.stat().st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def update_meta(lib: str, counted: dict, *, dry_run: bool) -> tuple[dict, bool]:
    """把重算出来的计数写回 `meta.json`；**计数没变就一个字节都不动**（含 `built_at`）。"""
    path = os.path.join(lib, META_JSON)
    old: dict = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            old = json.load(fh)
    except (OSError, ValueError):
        old = {}
    merged = dict(old)
    for key, value in META_DEFAULTS.items():
        merged.setdefault(key, value)
    changed = False
    minute = counted.get("minute")
    if minute is not None:
        minute_changed = False
        for key, value in (("codes", minute["codes"]), ("total_bars", minute["total_bars"]),
                           ("zip_bytes", minute["zip_bytes"]),
                           ("trade_days", minute["trade_days"]),
                           ("covered_from", minute["covered_from"]),
                           ("covered_to", minute["covered_to"])):
            if merged.get(key) != value:
                merged[key] = value
                minute_changed = True
        if minute_changed or "built_at" not in merged:
            merged["built_at"] = _stamp()
        changed = changed or minute_changed
    daily = counted.get("daily")
    if daily is not None:
        section = dict(merged.get("daily") or {})
        section.setdefault("source", "同源 5 分钟聚合（resource_lib/bars，规则同 "
                                     "YifeiPackedSource.daily）；cache/fsdb/qfq 那 30 只实测**未复权**"
                                     "（BRIEF §2.4：与 bars/ 逐字节相等），保留其外部字节")
        section.setdefault("granularity", "1d")
        section.setdefault("note", "未复权（与 bars/ 同源）：30 只外部日线实测同样未复权；"
                                   "turnover/vol_ratio 为 FINANCE.dat 股本与 5 日均量的派生列")
        daily_changed = False
        for key, value in (("codes", daily["codes"]), ("total_bars", daily["total_bars"]),
                           ("zip_bytes", daily["zip_bytes"]),
                           ("covered_from", daily["covered_from"]),
                           ("covered_to", daily["covered_to"])):
            if section.get(key) != value:
                section[key] = value
                daily_changed = True
        if daily_changed or "built_at" not in section:
            section["built_at"] = _stamp()
        merged["daily"] = section
        changed = changed or daily_changed
    if not changed and old:
        return merged, False
    if not dry_run:
        payload = json.dumps(merged, ensure_ascii=False, indent=2) + "\n"
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        replace_with_retry(tmp, path)
    return merged, changed


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ---------------------------------------------------------------- 范围

def read_codes_file(path: str) -> list[str]:
    """一行一个代码；空行与 `#` 开头的行忽略，允许行尾注释。"""
    out: list[str] = []
    seen: set[str] = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            code = text.split()[0]
            if code and code not in seen:
                seen.add(code)
                out.append(code)
    return out


def split_codes(raw: str) -> list[str]:
    return [item.strip() for item in str(raw or "").split(",") if item.strip()]


def resolve_scope(args: argparse.Namespace, source: PackSource) -> list[str]:
    """`--all` / `--codes` / `--codes-from` 三选一；返回**排序后**的代码表。"""
    given = [bool(args.all), bool(split_codes(args.codes)), bool(args.codes_from)]
    if sum(given) != 1:
        raise ScopeError("范围要给一个（且只给一个）：--all / --codes / --codes-from")
    if args.all:
        return list(source.codes)
    if args.codes:
        return sorted(dict.fromkeys(split_codes(args.codes)))
    if not os.path.exists(args.codes_from):
        raise ScopeError(f"--codes-from 指向的文件不存在：{args.codes_from}")
    wanted = read_codes_file(args.codes_from)
    if not wanted:
        raise ScopeError(f"--codes-from 文件里没有任何代码：{args.codes_from}")
    return sorted(dict.fromkeys(wanted))


class ScopeError(ValueError):
    """命令行范围参数不成立（退出码 2）。"""


def load_names(lib: str) -> dict[str, str]:
    """库自己的证券表 `stocks.json`（日线载荷里的 name 与它同源，v1 也用它）。"""
    try:
        with open(os.path.join(lib, STOCKS_JSON), "r", encoding="utf-8") as fh:
            rows = json.load(fh)
    except (OSError, ValueError):
        return {}
    out: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("code"):
            out[str(row["code"])] = str(row.get("name") or "")
    return out


def progress_clue(lib: str) -> int:
    """`progress.jsonl` 只当**线索**：它说 ok 的票数（不当结论，只在报告里提一句）。"""
    try:
        with open(os.path.join(lib, PROGRESS_JSONL), encoding="utf-8") as fh:
            return sum(1 for line in fh if _line_says_ok(line))
    except OSError:
        return 0


def _line_says_ok(line: str) -> bool:
    try:
        row = json.loads(line)
    except ValueError:
        return False
    return bool(row.get("ok"))


# ---------------------------------------------------------------- 报告

def _fmt_gap(code: str, gap: Gap, limit: int = 3) -> str:
    parts = []
    for start, end, bars in gap.missing_runs[:limit]:
        span = f"{start}" if start == end else f"{start}..{end}"
        parts.append(f"{span}（{bars:,} 根）")
    if len(gap.missing_runs) > limit:
        parts.append(f"…共 {len(gap.missing_runs)} 段")
    if gap.short_days:
        parts.append(f"{len(gap.short_days)} 天根数不足")
    if gap.extra_days:
        parts.append(f"{len(gap.extra_days)} 天源包里没有")
    return f"{code} 缺 {gap.missing_bars:,} 根：" + "、".join(parts)


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rebuild_lib.py",
        description="从原版包重建 / 回填资源库（幂等；按校验判「已完成」）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 完成 / 1 --check 有缺口 / 2 用法或环境 / 75 --stop-after 中断（测试）")
    parser.add_argument("--out", default=os.environ.get("YF_RESOURCE_LIB", ""),
                        metavar="DIR",
                        help="资源库目录（默认 $YF_RESOURCE_LIB，再默认 <仓库>/resource_lib）")
    parser.add_argument("--pack-root", default=os.environ.get("YF_DATA_ROOT", ""),
                        metavar="DIR",
                        help="原版包根（默认 $YF_DATA_ROOT；接受含 stockdata/min5 的根、"
                             "min5 本身、或 <根>/min5）")
    scope = parser.add_argument_group("范围（三选一）")
    scope.add_argument("--all", action="store_true", help="源包里的全部票")
    scope.add_argument("--codes", default="", metavar="A,B", help="逗号分隔的代码")
    scope.add_argument("--codes-from", default="", metavar="FILE",
                       help="名单文件：一行一个代码，空行与 # 忽略")
    parser.add_argument("--check", action="store_true",
                        help="只报缺口（票 / 缺哪个日期段 / 差多少根），零写盘")
    parser.add_argument("--dry-run", action="store_true", help="算出要写什么但不落盘")
    parser.add_argument("--stop-after", type=int, default=0, metavar="N",
                        help="测试用：写完第 N 只就中断（退出码 75），模拟跑到一半断电")
    parser.add_argument("--resume", action="store_true",
                        help="幂等续跑（**默认行为**；这个开关只是别让人以为要记住它）")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    utf8_console()
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    lib = os.path.abspath(args.out or os.path.join(_REPO, "resource_lib"))
    pack_root = str(args.pack_root or "").strip()
    if not pack_root:
        print("缺 --pack-root（或环境变量 YF_DATA_ROOT）", file=sys.stderr)
        return EXIT_USAGE
    if args.stop_after and (args.check or args.dry_run):
        print("--stop-after 只在写模式下有意义", file=sys.stderr)
        return EXIT_USAGE
    if not os.path.isdir(lib):
        if args.check or args.dry_run:
            print(f"资源库目录不在：{lib}", file=sys.stderr)
            return EXIT_USAGE
        os.makedirs(lib, exist_ok=True)
    if not args.check and not args.dry_run:
        os.makedirs(os.path.join(lib, BARS_DIR), exist_ok=True)
        os.makedirs(os.path.join(lib, DAILY_DIR), exist_ok=True)

    started = time.perf_counter()
    try:
        source = PackSource(pack_root)
        source.scan()
    except (PackFormatError, OSError) as exc:
        print(f"源包打不开：{exc}", file=sys.stderr)
        return EXIT_USAGE

    try:
        codes = resolve_scope(args, source)
    except ScopeError as exc:
        print(str(exc), file=sys.stderr)
        source.close()
        return EXIT_USAGE

    writable = not (args.check or args.dry_run)
    coverage = open_db(os.path.join(lib, COVERAGE_DB), create=writable, writable=writable)
    daily_db = open_db(os.path.join(lib, DAILY_DB), create=writable, writable=writable)
    if writable:
        coverage.executescript(COVERAGE_DDL)
        daily_db.executescript(DAILY_DDL)

    rule("rebuild_lib")
    say(f"资源库 {lib}")
    say(f"源包 {len(source.files)} 个（{source.min5}）/ 票 {len(source.codes)}"
        + (f" / 证券表里没有的裸号 {len(source.unknown_keys)}" if source.unknown_keys else ""))
    ledger = read_ledger(os.path.join(lib, LEDGER_JSONL))
    say(f"账本 {'有（%d 票）' % len(ledger.rows) if ledger.rows else '无'}"
        f" / 模式 {'check（零写盘）' if args.check else 'dry-run（不落盘）' if args.dry_run else '写'}")
    say(f"本轮范围 {len(codes)} 只")
    clue = progress_clue(lib)
    if clue:
        say(f"线索：progress.jsonl 说 ok 的有 {clue} 只（**不当结论**，下面按内容判）")

    rebuilder = Rebuilder(lib, source, names=load_names(lib),
                          coverage=None if args.dry_run else coverage,
                          daily=None if args.dry_run else daily_db,
                          dry_run=args.dry_run or args.check,
                          stop_after=args.stop_after)

    if args.check:
        total_missing, broken, index_drift, results = _check(rebuilder, codes)
        daily_days, daily_bars, daily_broken = _check_daily(rebuilder, codes)
        for result in results[:20]:
            if result.gaps is not None:
                say(f"  {_fmt_gap(result.code, result.gaps)}")
        if len(results) > 20:
            say(f"  …另有 {len(results) - 20} 只（计数见下）")
        say("")
        say(f"分钟缺口 {total_missing:,} 根 / {broken} 只票")
        say(f"日线缺口 {daily_days:,} 天 / {daily_broken} 只票"
            f"（按**交易日**算；这些天背后的 5 分钟根数是 {daily_bars:,}，不是日线根数）")
        say(f"索引与文件不一致 {index_drift} 只票")
        say(f"用时 {time.perf_counter() - started:.1f} s")
        verdict = EXIT_GAP if (broken or daily_broken or index_drift) else EXIT_OK
        say(f"[check] {'有缺口' if verdict else '无缺口'} 退出码 {verdict}")
        _close(source, coverage, daily_db)
        return verdict

    exit_code = EXIT_OK
    stopped = ""
    try:
        rebuilder.run(codes)
    except _Stopped as exc:
        stopped = str(exc)
        say(f"  --stop-after：{stopped}")
        exit_code = EXIT_STOPPED
    finally:
        inserted = updated = removed = 0
        dropped: list[int] = []
        if coverage is not None and not args.dry_run:
            inserted, updated, removed, dropped = sync_trade_day(
                coverage, dry_run=False, lib=lib)
        counted = recount_meta(lib, coverage, daily_db)
        _meta, meta_changed = update_meta(lib, counted, dry_run=args.dry_run)
        ledger_state = rebuilder.flush_ledger()
        _close(source, coverage, daily_db)

    if inserted or updated or removed:
        say(f"trade_day 新增 {inserted} / 改 prev {updated} / 删除 {removed}")
    if dropped:
        say(f"trade_day 未收录 {len(dropped)} 天（数据里有、calendar.json 里没有，"
            f"归脏点清单）：" + "、".join(str(date) for date in dropped[:12]))
    _summary(rebuilder, counted, meta_changed, ledger_state,
             time.perf_counter() - started, exit_code)
    if rebuilder.failures:
        say(f"失败 {len(rebuilder.failures)} 只（前 20）：")
        for item in rebuilder.failures[:20]:
            say(f"  ! {item}")
        exit_code = EXIT_USAGE if exit_code == EXIT_OK else exit_code
    return exit_code


def _close(source: PackSource, coverage, daily_db) -> None:
    source.close()
    for conn in (coverage, daily_db):
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def _check(rebuilder: Rebuilder, codes: Sequence[str]) -> tuple[int, int, int, list[CodeResult]]:
    """`--check`：只报缺口，零写盘。返回 `(缺口根数, 缺口票数, 索引漂移票数, 结果)`。"""
    total_missing = 0
    index_drift = 0
    broken: list[CodeResult] = []
    for code in codes:
        expect = rebuilder.expect(code)
        if expect is None:
            continue
        state = decode_file(os.path.join(rebuilder.bars_dir, f"{code}.bin.z"))
        gap = rebuilder.gaps_of(code, expect, state)
        if gap.empty:
            days = day_map_of_dates(payload_dates(state))
            daily_state = decode_file(os.path.join(rebuilder.lib, DAILY_DIR,
                                                   f"{code}.bin.z"))
            if not rebuilder.index_ok(code, days, daily_state):
                index_drift += 1
            rebuilder.results.append(CodeResult(code, "ok", "", bars=state.n, day_counts=days))
            continue
        total_missing += gap.missing_bars
        broken.append(CodeResult(code, "write", rebuilder.reason_of(state, gap),
                                 bars=state.n, gaps=gap))
        rebuilder.results.append(broken[-1])
    return total_missing, len(broken), index_drift, broken


def _check_daily(rebuilder: Rebuilder, codes: Sequence[str]) -> tuple[int, int, int]:
    """日线缺口：**按天算**（缺多少个交易日），另附「那些天背后的 5 分钟根数」。

    票 02 的 `--check` 只打了后一个数（`270,142,195 根`），读起来像「日线少了 2.7 亿根」——
    日线总量才 1,400 万根（= 每票的去重交易日数之和），差着两个量级。两个数都留着，
    标签分清楚：`天` 是日线的缺口，`根` 是那些交易日对应的 5 分钟根数。
    """
    days = 0
    bars = 0
    broken = 0
    for code in codes:
        expect = rebuilder.expect(code)
        if expect is None:
            continue
        expected = rebuilder.expected_days(code)
        state = decode_file(os.path.join(rebuilder.lib, DAILY_DIR, f"{code}.bin.z"))
        if not state.ok:
            days += len(expected)
            bars += sum(count for _date, count in expected)
            broken += 1
            continue
        have = {date for date, _bars in day_map_of_dates(payload_dates(state))}
        missing = [count for date, count in expected if date not in have]
        if missing:
            days += len(missing)
            bars += sum(missing)
            broken += 1
    return days, bars, broken


def _summary(rebuilder: Rebuilder, counted: dict, meta_changed: bool,
             ledger_state: str, spent: float, exit_code: int) -> None:
    ok = sum(1 for r in rebuilder.results if r.action == "ok")
    wrote = sum(1 for r in rebuilder.results if r.action == "write")
    index = sum(1 for r in rebuilder.results if r.action == "index")
    failed = sum(1 for r in rebuilder.results if r.action == "failed")
    say("")
    say(f"未变 {ok:,} 只 / 写入 {wrote:,} 只 / 补索引 {index:,} 只 / 失败 {failed:,} 只"
        + (f" / 保留外部日线 {len(rebuilder.daily_kept):,} 只" if rebuilder.daily_kept else ""))
    minute = counted.get("minute") or {}
    daily = counted.get("daily") or {}
    if minute:
        say(f"库现状：分钟 {minute['codes']:,} 票 / {minute['total_bars']:,} 根 / "
            f"{minute['zip_bytes'] / 1e9:.2f} GB / 交易日 {minute['trade_days']:,}")
    if daily:
        say(f"          日线 {daily['codes']:,} 票 / {daily['total_bars']:,} 根 / "
            f"{daily['zip_bytes'] / 1e9:.2f} GB")
    say(f"meta.json {'已更新' if meta_changed else '未变'} / 账本 {ledger_state}")
    say(f"用时 {spent:.1f} s")
    say(f"[rebuild] 退出码 {exit_code}")


if __name__ == "__main__":
    sys.exit(main())

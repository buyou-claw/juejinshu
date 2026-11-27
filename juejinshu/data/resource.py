"""资源库（PC 目录实现）：探测 → 摘要 → 按票取数（票 03）。

## 探测（`docs/03` §3 的四跳，顺序即优先级）

`YF_RESOURCE_LIB` → `JJS_RESOURCE_LIB` → `<JJS_DATA_ROOT>\\resource_lib` → `<仓库>\\resource_lib`；
判据只有一条：目录里**有 `coverage.db` 这个文件**。四跳都空 / 路径非法 / 盘不存在 →
`None`，**不抛**（界面据此显示「找不到行情资源库」）。

## 预算

`find()` 只做 `isdir`（微秒级），**不解库**；`summary()` 读两个 SQLite 的聚合行 +
一份 `stocks.json`，实测 **< 100 ms**（票面预算 2 s）。
`daily_bars()` / `minute_bars()` **懒**：只有真取某只票才读那一个文件；
单日 5 分钟走「索引二分 + 只解该日记录」，不解全历史。

## 格式（`docs/04` §10 / `RESOURCE_LIB.md`）

文件 = `zlib.compress(payload)`；payload = `"YF5M"` + `<H ver>` + `<H flags>` + `<I n>`
+ 索引 `n×12`（`<III date,time,offset>`）+ 数据 `n×20`（`<5f o,h,l,c,v>`）
+ [`flags=1`] 扩展 `n×16`（`<4f turnover,vol_ratio,pre_close,float_share>`）
+ [`flags=1`] 名称区。`offset` 相对**数据区**起点。

日线 `flags=1`，**必须读扩展列里的 `pre_close`** —— 丢了它涨跌停判据整条失效
（`docs/04` §10 最后一条；v1 `_unpack_lib_bars` 注释同）。
"""
from __future__ import annotations

import bisect
import json
import os
import sqlite3
import struct
import threading
import zlib
from array import array
from collections import OrderedDict, deque
from functools import partial
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from typing import Any, Sequence

from ..core import paths
from .calendar import TradingCalendar, fmt_date, to_date
from .pack import Bar

MAGIC = b"YF5M"
COVERAGE_DB = "coverage.db"
DAILY_DB = "daily.db"
STOCKS_JSON = "stocks.json"
CALENDAR_JSON = "calendar.json"
META_JSON = "meta.json"
BARS_DIR = "bars"
DAILY_DIR = "daily"

_VERSION = 1
_INDEX_REC = 12
_DATA_REC = 20
_EXT_REC = 16

# 进程内缓存上限（只缓存「真被取过」的票，不预解）
_MINUTE_CACHE_CODES = 2      # 整段 5 分钟（单票 ~30 万根）
_DAILY_CACHE_CODES = 8
_DAY_CACHE_KEYS = 64         # 单日 5 分钟（随机开局/切周期会来回取）

_FIELD_CLOSE = 5             # `Bar` 的字段序：date,time,open,high,low,close,volume,pre_close,...


# ---------------------------------------------------------------- 解码

# 解码提速：`array` 的 4 字节码位（小端 f32 / u32 与载荷一致）。
# 造 `Bar` 用 `tuple.__new__`（= `NamedTuple._make` 的内核，省掉长度自检）。
_ARRAYS_OK = array("I").itemsize == 4 and array("f").itemsize == 4
_BAR_NEW = partial(tuple.__new__, Bar)


def _ints(payload: bytes, offset: int, count: int) -> array:
    out = array("I")
    out.frombytes(payload[offset:offset + count * 4])
    return out


def _floats(payload: bytes, offset: int, count: int) -> array:
    out = array("f")
    out.frombytes(payload[offset:offset + count * 4])
    return out


def _zeros(count: int) -> array:
    return array("f", bytes(4 * count))


def _ones(count: int) -> array:
    return array("i", [1]) * count


def unpack_lib_bars(payload: bytes, lo: int | None = None,
                    hi: int | None = None) -> list[Bar]:
    """解一份**已解压**的 YF5M 载荷；`lo`/`hi`（YYYYMMDD，含）可只解一段。

    索引区与数据区都一次拷成 `array`（C 级、不建几十万个 Python float 对象），
    再 `map(tuple.__new__, zip(...))` 批量造 `Bar` —— 逐根 `Bar(...)` 慢 3 倍
    （实测 sh600000 整段 298,172 根：`array` 路径 ~0.3 s，v1 逐根构造 1.5 s）。
    坏载荷返回 `[]`，不抛。
    """
    if len(payload) < 12 or payload[:4] != MAGIC:
        return []
    try:
        _ver, flags, n = struct.unpack_from("<HHI", payload, 4)
        if n <= 0:
            return []
        idx_off = 12
        dat_off = idx_off + n * _INDEX_REC
        ext_off = dat_off + n * _DATA_REC
        if len(payload) < ext_off:
            return []
    except struct.error:
        return []

    if _ARRAYS_OK:
        idx = _ints(payload, idx_off, n * 3)
        dates = idx[0::3]
        times = idx[1::3]
        offsets = idx[2::3]
    else:                                       # pragma: no cover - 小端 4 字节恒成立
        raw_idx = struct.unpack_from(f"<{n * 3}I", payload, idx_off)
        dates, times, offsets = raw_idx[0::3], raw_idx[1::3], raw_idx[2::3]

    first, last = 0, n
    if lo is not None:
        first = bisect.bisect_left(dates, int(lo))
    if hi is not None:
        last = bisect.bisect_right(dates, int(hi))
    if first >= last:
        return []
    count = last - first

    try:
        start_off = offsets[first]
        if offsets[last - 1] + _DATA_REC - start_off == count * _DATA_REC:
            vals = _floats(payload, dat_off + start_off, count * 5)
            opens, highs, lows, closes, vols = (
                vals[0::5], vals[1::5], vals[2::5], vals[3::5], vals[4::5])
        else:                                   # 非连续（防御）：逐根按 offset 取
            rows = [struct.unpack_from("<5f", payload, dat_off + off)
                    for off in offsets[first:last]]
            opens, highs, lows, closes, vols = zip(*rows)
        if flags:
            # 扩展区：turnover / vol_ratio / **pre_close** / float_share
            pre_closes = _floats(payload, ext_off + first * _EXT_REC, count * 4)[2::4]
        else:
            pre_closes = _zeros(count)
    except (struct.error, ValueError):
        return []

    return list(map(_BAR_NEW, zip(dates[first:last], times[first:last],
                                  opens, highs, lows, closes, vols,
                                  pre_closes, _ones(count))))


class _LruCache:
    """极小的 LRU：`get`/`put`，只给「按票缓存」用（别在这里做业务）。"""

    def __init__(self, maxsize: int) -> None:
        self.maxsize = max(1, int(maxsize))
        self._data: OrderedDict[Any, Any] = OrderedDict()
        self._lock = threading.RLock()

    def get(self, key: Any, default: Any = None) -> Any:
        with self._lock:
            if key not in self._data:
                return default
            self._data.move_to_end(key)
            return self._data[key]

    def put(self, key: Any, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


# ---------------------------------------------------------------- 资源库

class ResourceLibrary:
    """一个资源库目录。`find()` 找不到就返回 None，别在调用点各写一套探测。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._stocks: list[dict[str, str]] | None = None
        self._calendar: list[int] | None = None
        self._calendar_obj: TradingCalendar | None = None
        self._calendar_loaded = False
        self._summary: dict[str, Any] | None = None
        self._meta: dict[str, Any] | None = None
        self._bytes: int | None = None
        self._minute_ranges: dict[str, tuple[int, int]] | None = None
        self._daily_ranges: dict[str, tuple[int, int]] | None = None
        self._trade_day_last: int | None = None
        self._trade_day_loaded = False
        self._daily: _LruCache = _LruCache(_DAILY_CACHE_CODES)
        self._minute: _LruCache = _LruCache(_MINUTE_CACHE_CODES)
        self._days: _LruCache = _LruCache(_DAY_CACHE_KEYS)

    def __repr__(self) -> str:
        return f"ResourceLibrary({str(self.path)!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ResourceLibrary) and other.path == self.path

    def __hash__(self) -> int:
        return hash(self.path)

    # -- 位置 ---------------------------------------------------------
    @property
    def ready(self) -> bool:
        """资源库可用的唯一判据：`coverage.db` 是个文件。"""
        try:
            return (self.path / COVERAGE_DB).is_file()
        except (OSError, ValueError):
            return False

    @property
    def coverage_db(self) -> Path:
        return self.path / COVERAGE_DB

    @property
    def daily_db(self) -> Path:
        return self.path / DAILY_DB

    @property
    def stocks_json(self) -> Path:
        return self.path / STOCKS_JSON

    @property
    def calendar_json(self) -> Path:
        return self.path / CALENDAR_JSON

    @property
    def meta_json(self) -> Path:
        return self.path / META_JSON

    @property
    def bars_dir(self) -> Path:
        return self.path / BARS_DIR

    @property
    def daily_dir(self) -> Path:
        return self.path / DAILY_DIR

    @classmethod
    def find(cls, path: Path | str | None = None,
             candidates: Sequence[Path | str] | None = None) -> "ResourceLibrary | None":
        """探测资源库。

        `path` 给了就**只看它**（导入数据包/门禁指定目录用），不再往后跳。
        否则按四跳顺序；每一跳单独兜异常 —— 盘不存在也只是跳过。
        """
        if path is not None:
            try:
                lib = cls(path)
            except (OSError, ValueError, TypeError):
                return None
            return lib if lib.ready else None
        seq = candidates if candidates is not None else paths.resource_lib_candidates()
        for candidate in seq:
            try:
                lib = cls(candidate)
                if lib.ready:
                    return lib
            except (OSError, ValueError, TypeError):
                continue
        return None

    # -- 元数据 -------------------------------------------------------
    def _read_json(self, path: Path, default: Any) -> Any:
        try:
            with path.open(encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return default

    def meta(self) -> dict[str, Any]:
        if self._meta is None:
            got = self._read_json(self.meta_json, {})
            self._meta = got if isinstance(got, dict) else {}
        return self._meta

    def stocks(self) -> list[dict[str, str]]:
        """`stocks.json` 原样（`code/name/market`）—— 这是**训练池**，指数不在里面。"""
        with self._lock:
            if self._stocks is None:
                rows = self._read_json(self.stocks_json, [])
                out: list[dict[str, str]] = []
                for row in rows if isinstance(rows, list) else []:
                    if not isinstance(row, dict) or not row.get("code"):
                        continue
                    code = str(row["code"])
                    out.append({"code": code,
                                "name": str(row.get("name") or code),
                                "market": str(row.get("market") or "")})
                self._stocks = out
            return self._stocks

    def calendar_values(self) -> list[int]:
        """`calendar.json` → 升序 int 列表（全市场交易日并集）。"""
        with self._lock:
            if self._calendar is None:
                rows = self._read_json(self.calendar_json, [])
                out: list[int] = []
                for row in rows if isinstance(rows, list) else []:
                    try:
                        out.append(int(row))
                    except (TypeError, ValueError):
                        continue
                out.sort()
                self._calendar = out
            return self._calendar

    @property
    def calendar(self) -> "TradingCalendar | None":
        """交易日历对象（`TradingCalendar`），没有 `calendar.json` → None。"""
        with self._lock:
            if self._calendar_obj is None and not self._calendar_loaded:
                days = self.calendar_values()
                self._calendar_obj = TradingCalendar(days) if days else None
                self._calendar_loaded = True
            return self._calendar_obj

    def _db_range(self, db_path: Path, table: str) -> tuple[int | None, int | None] | None:
        """只读（`mode=ro`）查一表的 `MIN(first)/MAX(last)`；任何异常 → None。"""
        try:
            uri = db_path.resolve().as_uri() + "?mode=ro"
        except (OSError, ValueError):
            return None
        try:
            con = sqlite3.connect(uri, uri=True, timeout=2.0)
        except sqlite3.Error:
            return None
        try:
            row = con.execute(
                f"SELECT MIN(first), MAX(last) FROM {table}").fetchone()
        except sqlite3.Error:
            return None
        finally:
            con.close()
        if not row:
            return None
        return (row[0], row[1])

    def _db_pairs(self, db_path: Path, table: str) -> dict[str, tuple[int, int]]:
        """只读（`mode=ro`）整表取 `code/first/last` 三列 → `{code: (first, last)}`，异常 → `{}`。

        `minute_range`（3,808 行）/ `daily_range`（3,783 行）都是「一票一行」的索引表，
        整表读一次约 10 ms：训练池只读这两张表，**不解任何行情文件**。
        """
        try:
            uri = db_path.resolve().as_uri() + "?mode=ro"
        except (OSError, ValueError):
            return {}
        try:
            con = sqlite3.connect(uri, uri=True, timeout=2.0)
        except sqlite3.Error:
            return {}
        try:
            rows = con.execute(f"SELECT code, first, last FROM {table}").fetchall()
        except sqlite3.Error:
            return {}
        finally:
            con.close()
        out: dict[str, tuple[int, int]] = {}
        for code, first, last in rows:
            try:
                out[str(code)] = (int(first), int(last))
            except (TypeError, ValueError):
                continue
        return out

    def minute_ranges(self) -> dict[str, tuple[int, int]]:
        """分钟起止：`code -> (first, last)`（`coverage.db.minute_range`，整表缓存）。

        训练池的分钟完整性判据就靠它（`domain/pool.py`）；进程内只读一次。
        """
        with self._lock:
            if self._minute_ranges is None:
                self._minute_ranges = self._db_pairs(self.coverage_db, "minute_range")
            return dict(self._minute_ranges)

    def daily_ranges(self) -> dict[str, tuple[int, int]]:
        """日线起止：`code -> (first, last)`（`daily.db.daily_range`，整表缓存）。"""
        with self._lock:
            if self._daily_ranges is None:
                self._daily_ranges = self._db_pairs(self.daily_db, "daily_range")
            return dict(self._daily_ranges)

    def trade_day_last(self) -> int | None:
        """`coverage.db.trade_day` 的最新交易日；没表 / 空表 → `None`（不抛）。

        `calendar.json` 与本表都是交易日的来源，取大者当「最新交易日」（`domain/pool.py`）。
        """
        with self._lock:
            if self._trade_day_loaded:
                return self._trade_day_last
            self._trade_day_loaded = True
            self._trade_day_last = None
            try:
                uri = self.coverage_db.resolve().as_uri() + "?mode=ro"
                con = sqlite3.connect(uri, uri=True, timeout=2.0)
            except (OSError, ValueError, sqlite3.Error):
                return None
            try:
                row = con.execute("SELECT MAX(date) FROM trade_day").fetchone()
            except sqlite3.Error:
                return None
            finally:
                con.close()
            if row and row[0] is not None:
                try:
                    self._trade_day_last = int(row[0])
                except (TypeError, ValueError):
                    self._trade_day_last = None
            return self._trade_day_last

    def disk_bytes(self) -> int:
        """资源库在盘上的字节数（顶层四件 + `bars/` + `daily/` 的文件和）。"""
        with self._lock:
            if self._bytes is not None:
                return self._bytes
            total = 0
            for path in (self.coverage_db, self.daily_db, self.stocks_json,
                         self.calendar_json, self.meta_json):
                try:
                    if path.is_file():
                        total += path.stat().st_size
                except OSError:
                    continue
            for sub in (self.bars_dir, self.daily_dir):
                try:
                    with os.scandir(sub) as entries:
                        for entry in entries:
                            try:
                                if entry.is_file():
                                    total += entry.stat().st_size
                            except OSError:
                                continue
                except OSError:
                    continue
            self._bytes = total
            return total

    def summary(self) -> dict[str, Any]:
        """证券数 + 日线/分钟起止 + 路径 + 字节数（票面 7 键，失败给 0/None，不抛）。"""
        with self._lock:
            if self._summary is not None:
                return dict(self._summary)
            calendar = self.calendar_values()
            daily = self._db_range(self.daily_db, "daily_range") or (None, None)
            minute = self._db_range(self.coverage_db, "minute_range") or (None, None)
            if daily[0] is None and calendar:      # 缺 daily.db 时用日历兜底（不编数）
                daily = (calendar[0], calendar[-1])
            out = {
                "symbols": len(self.stocks()),
                "daily_start": fmt_date(daily[0]),
                "daily_end": fmt_date(daily[1]),
                "minute_start": fmt_date(minute[0]),
                "minute_end": fmt_date(minute[1]),
                "resource_path": str(self.path),
                "bytes": self.disk_bytes(),
            }
            self._summary = out
            return dict(out)

    # -- 取数 ---------------------------------------------------------
    def _decode_file(self, path: Path, lo: int | None = None,
                     hi: int | None = None) -> list[Bar]:
        try:
            raw = path.read_bytes()
        except OSError:
            return []
        try:
            payload = zlib.decompress(raw)
        except zlib.error:
            return []
        return unpack_lib_bars(payload, lo, hi)

    def daily_bars(self, code: str) -> list[Bar]:
        """整段日线（含 `pre_close`）。库外/坏文件的票 → `[]`。"""
        cached = self._daily.get(code)
        if cached is not None:
            return list(cached)
        bars = self._decode_file(self.daily_dir / f"{code}.bin.z")
        self._daily.put(code, bars)
        return list(bars)

    def _daily_closes(self, code: str, lo: int | None, hi: int | None) -> dict[int, float]:
        return {bar.date: bar.close for bar in self._decode_file(
            self.daily_dir / f"{code}.bin.z", lo, hi) if bar.close}

    def _scale_minutes(self, code: str, bars: list[Bar]) -> list[Bar]:
        """把分钟价折算到与日线同一基准：`分钟 × 日收盘/当日末根收盘`（`docs/04` §10）。

        库里分钟多半是从 5 分钟聚合出来的日线，比例恒为 1.0（实测 sh600000 全部
        6215 天都是 1.0）—— **比例全是 1 就不重建任何 bar**，不为折算多付一遍拷贝；
        少数（qfq 缓存的 30 只）才真折算。取不到因子的日子保持原值，不编因子。

        「当日末根」用 `groupby`+`deque(maxlen=1)` 取（C 级消费分组）：整段 298,172
        根上逐根 `for b in bars` 要 111 ms，这个写法 ~15 ms。
        """
        if not bars:
            return bars
        closes = self._daily_closes(code, bars[0].date, bars[-1].date)
        last_close: dict[int, float] = {}
        for day, group in groupby(bars, key=itemgetter(0)):
            last = deque(group, maxlen=1)[0]        # 升序遍历，留下的就是末根
            if last[_FIELD_CLOSE]:
                last_close[day] = last[_FIELD_CLOSE]
        ratios: dict[int, float] = {}
        changed = False
        for day, minute_close in last_close.items():
            daily_close = closes.get(day)
            if daily_close and minute_close:
                ratio = daily_close / minute_close
                ratios[day] = ratio
                if abs(ratio - 1.0) > 1e-9:
                    changed = True
        if not changed:
            return bars
        out: list[Bar] = []
        for bar in bars:
            ratio = ratios.get(bar.date, 1.0)
            out.append(bar if ratio == 1.0 else bar._replace(
                open=bar.open * ratio, high=bar.high * ratio,
                low=bar.low * ratio, close=bar.close * ratio))
        return out

    def minute_bars(self, code: str, day: Any = None,
                    start: Any = None, end: Any = None) -> list[Bar]:
        """5 分钟 K。`day` 给一天 → 只解那一天；`start`/`end` 给区间 → 只解那一段。"""
        if day is not None:
            lo = hi = to_date(day)
        else:
            lo, hi = to_date(start), to_date(end)
        if lo is None and hi is None:
            cached = self._minute.get(code)
            if cached is not None:
                return list(cached)
            bars = self._scale_minutes(
                code, self._decode_file(self.bars_dir / f"{code}.bin.z"))
            self._minute.put(code, bars)
            return list(bars)
        key = (code, lo, hi)
        cached = self._days.get(key)
        if cached is not None:
            return list(cached)
        bars = self._scale_minutes(
            code, self._decode_file(self.bars_dir / f"{code}.bin.z", lo, hi))
        self._days.put(key, bars)
        return list(bars)

    def minute_day_bars(self, code: str, day: Any) -> int:
        """这只票这一天有几根 5 分钟 K（`coverage.db.minute_day`；0 = 没有）。

        随机开局的硬判据（`docs/04` §10）：查索引表，不解任何行情文件。
        """
        date = to_date(day)
        if date is None:
            return 0
        try:
            uri = self.coverage_db.resolve().as_uri() + "?mode=ro"
            con = sqlite3.connect(uri, uri=True, timeout=2.0)
        except (OSError, ValueError, sqlite3.Error):
            return 0
        try:
            row = con.execute(
                "SELECT bars FROM minute_day WHERE code=? AND date=?", (code, date)
            ).fetchone()
        except sqlite3.Error:
            return 0
        finally:
            con.close()
        return int(row[0]) if row else 0

    def close(self) -> None:
        """放掉进程内缓存（与其它数据源同名的收尾动作）。"""
        for cache in (self._daily, self._minute, self._days):
            cache.clear()
        with self._lock:
            self._minute_ranges = None
            self._daily_ranges = None
            self._trade_day_last = None
            self._trade_day_loaded = False


def find_resource_lib(path: Path | str | None = None,
                      candidates: Sequence[Path | str] | None = None
                      ) -> ResourceLibrary | None:
    """探测资源库；失败返回 None（界面据此显示「找不到行情资源库」）。"""
    return ResourceLibrary.find(path=path, candidates=candidates)


# ---------------------------------------------------------------- 后台探测

class ResourceProbe:
    """后台探测：`start()` 起一条 daemon 线程读 `summary()`，界面线程只看状态。

    为什么要有它：`find()` 是微秒级（只看 `coverage.db` 在不在），但 `summary()`
    要开两个 SQLite + 走 7,615 个文件的字节和（实测 150~180 ms；机械盘/冷缓存更久）。
    票面要求「读取耗时 < 2 秒，且不在界面线程里阻塞」—— 所以真正的读取放到
    后台线程，`/api/snapshot` 立刻返回 `state="probing"`，200~500 ms 后数字就位；
    `/api/health` 根本不碰这里，所以任何时候都是立刻回。

    状态机：`idle`（还没 start）→ `probing` → `ready` / `failed`；没库 → `missing`。
    """

    IDLE = "idle"
    PROBING = "probing"
    READY = "ready"
    FAILED = "failed"
    MISSING = "missing"

    def __init__(self, lib: ResourceLibrary | None) -> None:
        self.lib = lib
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self._summary: dict[str, Any] | None = None
        self._error: str | None = None
        self._state = self.MISSING if lib is None else self.IDLE
        if lib is None:
            self._done.set()

    # -- 生命周期 -----------------------------------------------------
    def start(self) -> "ResourceProbe":
        """起探测线程（幂等：同一个探测只跑一次）。"""
        with self._lock:
            if self._state != self.IDLE or self._thread is not None:
                return self
            self._state = self.PROBING
            self._thread = threading.Thread(target=self._run, name="jjs-resource-probe",
                                            daemon=True)
            self._thread.start()
        return self

    def _run(self) -> None:
        try:
            assert self.lib is not None
            self._summary = self.lib.summary()
            self._state = self.READY
        except Exception as exc:                      # noqa: BLE001 — 探测失败不许崩内核
            self._error = f"{type(exc).__name__}: {exc}"
            self._state = self.FAILED
        finally:
            self._done.set()

    # -- 读数 ---------------------------------------------------------
    @property
    def state(self) -> str:
        return self._state

    @property
    def summary(self) -> dict[str, Any] | None:
        return dict(self._summary) if self._summary else None

    @property
    def error(self) -> str | None:
        return self._error

    @property
    def thread(self) -> threading.Thread | None:
        return self._thread

    @property
    def done(self) -> bool:
        return self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """等探测完成（测试与门用；界面不调）。"""
        return self._done.wait(timeout)

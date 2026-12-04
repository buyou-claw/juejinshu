"""原版离线包（逸飞 `stockdata/min5`）的 `.idx`/`.dat` 读取层 —— 纯函数、只读、无副作用。

## 为什么仓库里要有一份

`D0` 的回填要**从本机已有数据包重导**缺失的 5 分钟行情（`docs/00` / `adr/0017` §8）。
以前这件事只有 v1 仓库（`trader-pratice`）的 `yifei_clone.datasource` 会做，本仓库
`sys.path` 去 import 它就是「开源之后第三方读不懂、也算不出来」（票 17）。所以格式解析
落成这个模块：纯标准库、纯函数、可单测，谁 clone 下来都能照着复算。

## 格式（逆向规格，2026-12 用真包 84 对文件定标）

一对文件：`<name>.idx`（目录）+ `<name>.dat`（数据）。两种命名：

| 文件 | 魔数（6 B） | 覆盖 |
|---|---|---|
| `fv2000`…`fv2009` | `YINF5\\x00` | 整年 |
| `fvn201001`…`fvn202602` | `YFINXS` | 一个月 / 两个月（`fvn201901_11` 这类合并段） |

`.idx` 布局（小端）：

```
0x00  6    魔数
0x06  7×u32  start_date, end_date, n_stocks, c14, c18, c22, c26  （后四个常量，实测固定）
0x22  n_stocks × 11 B  <key u32, pad u8, s2_off u32, s2_len u16>  ← 一票一条目录
      s2_off 指向该票的**第 2 段**（逐日目录），s2_len 是它的字节长度（10 的倍数）
      …    逐日目录：<date u32, dat_off u32, n_bars u16> × (s2_len/10)
```

`.dat` 布局：22 B/根，`<marker u16, open f32, high f32, low f32, close f32, volume u32>`，
`marker = hour << 8 | minute`（`0x0923` = 09:35，`0x0F00` = 15:00）。**日期不在记录里**，
在该票的逐日目录里 —— 一条 `(date, dat_off, n_bars)` 就是一天的连续 `n_bars` 根。

## 「同号不同市」：key 是裸 6 位数，不保证唯一归属

包内 key 只有 6 位数字，`000001` 在真包里**按包**分别是 `sh000001`（上证指数）与
`sz000001`（平安银行）：实测 `fv2003`、`fvn2018`、`fvn201901_11` 是上证指数，
`fv2000/2001/2002`、`fv2004…2017`、`fvn201912…fvn202602` 是平安银行。
归属**必须逐包判定**：拿该包该 key 的**首根**（22 字节）做量级探针 ——
`close ≥ 800 或 volume ≥ 3e6` 判指数，否则判个股（与 v1 同一套阈值）；候选来自
`stockdata/stocktable.txt`（真包 3,789 个代码，只有 `000001` 这一个号落在两市）。
把整段合并之后再猜归属，会把两个标的的行情拼成一只票 —— 这正是本模块要防的事。

## 股本表（`stockdata/FINANCE.IDX` + `FINANCE.dat`）

定长 72 B 记录：`[0] u32 变动日, [1] u32 登记日, [2] u32 总股本, [3] u32 流通股本`
（单位「百股」）。索引从 10 起、步长 10：`<code u32, offset u32, count u16>`。
取每票**最后一期**当股本。最新一期多在 2012–2013（包生成年代），所以换手率是
「按当时股本」的口径 —— 只用于同窗口内排序，绝对值不作对比（与 v1 `shares.py` 同源）。
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from typing import BinaryIO, Iterator, Mapping, Sequence

#: `.idx` 文件头的字节数（6 魔数 + 7×u32）
IDX_HEADER = 34
#: 一票一条目录项的字节数
DIR_ENTRY = 11
#: 逐日目录一项的字节数
DAY_ENTRY = 10
#: `.dat` 一根的字节数
BAR_ENTRY = 22

#: 整年包（`fv2000`…`fv2009`）的魔数
MAGIC_YEARLY = b"YINF5\x00"
#: 月包（`fvn202602` 等）的魔数
MAGIC_MONTHLY = b"YFINXS"
MAGICS = (MAGIC_YEARLY, MAGIC_MONTHLY)

_DIR_STRUCT = struct.Struct("<IBIH")
_DAY_STRUCT = struct.Struct("<IIH")
_BAR_STRUCT = struct.Struct("<H4fI")

#: 股本表记录的字节数
FIN_REC_SIZE = 72
#: 股本表索引区的起点与步长
FIN_IDX_START = 10
FIN_IDX_STRIDE = 10

#: 指数名里的特征词（**逐字沿用 v1**，改它会改变真包 `000001` 的归属判定）
INDEX_WORDS = ("指数", "成指", "综指", "Ａ指", "A指", "全指", "50", "180", "300")

#: 「这根属于指数还是个股」的量级阈值（v1 实测：指数点位恒 ≥ 800，个股量恒 < 3e6 手）
INDEX_CLOSE_FLOOR = 800.0
INDEX_VOLUME_FLOOR = 3_000_000


class PackFormatError(ValueError):
    """原版包的结构与规格对不上（截断 / 魔数不对 / 目录越界）。"""


# ---------------------------------------------------------------- 索引

@dataclass(frozen=True)
class DaySpan:
    """该票某一天的行情段：`date` 日、`.dat` 里 `offset` 起、连续 `bars` 根。"""

    date: int
    offset: int
    bars: int


@dataclass(frozen=True)
class PackIndex:
    """一份 `.idx` 解出来的目录（不含 `.dat` 内容）。"""

    path: str
    magic: bytes
    start: int                     # 头部声明的覆盖起止日（YYYYMMDD）
    end: int
    n_stocks: int
    consts: tuple[int, int, int, int]
    blocks: Mapping[int, tuple[DaySpan, ...]]
    spans: Mapping[int, tuple[int, int]]   # key -> (第 2 段偏移, 长度)
    order: tuple[int, ...]                 # 目录里的 key 顺序（诊断用）
    size: int
    trailing: int                          # 目录之后还剩多少字节（第 2 段就在里面）

    @property
    def keys(self) -> tuple[int, ...]:
        return self.order

    def total_bars(self) -> int:
        return sum(span.bars for days in self.blocks.values() for span in days)


def parse_index(raw: bytes, path: str = "") -> PackIndex:
    """把一份 `.idx` 的字节解成 `PackIndex`（**纯函数**，不读盘、不猜）。

    结构越界一律抛 `PackFormatError`：截断的目录比错数据更危险 —— 少一天只是缺一段，
    解错了会把别的票的行情算到这只票头上。
    """
    if len(raw) < IDX_HEADER:
        raise PackFormatError(f"{path or '<bytes>'}: 只有 {len(raw)} 字节，不够 {IDX_HEADER}")
    magic = bytes(raw[:6])
    if magic not in MAGICS:
        raise PackFormatError(f"{path or '<bytes>'}: 魔数 {magic!r} 不是 "
                              f"{MAGIC_YEARLY!r} / {MAGIC_MONTHLY!r}")
    start, end, n_stocks, c14, c18, c22, c26 = struct.unpack_from("<7I", raw, 6)
    if n_stocks == 0 or IDX_HEADER + n_stocks * DIR_ENTRY > len(raw):
        raise PackFormatError(f"{path or '<bytes>'}: n_stocks={n_stocks} 的目录越界")

    dir_blob = raw[IDX_HEADER: IDX_HEADER + n_stocks * DIR_ENTRY]
    blocks: dict[int, tuple[DaySpan, ...]] = {}
    spans: dict[int, tuple[int, int]] = {}
    order: list[int] = []
    for key, _pad, s2_off, s2_len in _DIR_STRUCT.iter_unpack(dir_blob):
        if key in blocks:
            raise PackFormatError(f"{path or '<bytes>'}: 目录里 key {key} 重复")
        if s2_len % DAY_ENTRY:
            raise PackFormatError(f"{path or '<bytes>'}: key {key} 的第 2 段长度 "
                                  f"{s2_len} 不是 {DAY_ENTRY} 的倍数")
        if s2_off < IDX_HEADER or s2_off + s2_len > len(raw):
            raise PackFormatError(f"{path or '<bytes>'}: key {key} 的第 2 段越界"
                                  f"（{s2_off}+{s2_len} > {len(raw)}）")
        blocks[key] = tuple(DaySpan(*_DAY_STRUCT.unpack_from(raw, s2_off + i * DAY_ENTRY))
                            for i in range(s2_len // DAY_ENTRY))
        spans[key] = (s2_off, s2_len)
        order.append(key)

    used = IDX_HEADER + n_stocks * DIR_ENTRY
    return PackIndex(path=path, magic=magic, start=start, end=end,
                     n_stocks=n_stocks, consts=(c14, c18, c22, c26),
                     blocks=blocks, spans=spans, order=tuple(order),
                     size=len(raw), trailing=len(raw) - used)


def load_index(path: str) -> PackIndex:
    """读一个 `.idx` 文件并解析。"""
    with open(path, "rb") as fh:
        return parse_index(fh.read(), path)


# ---------------------------------------------------------------- 定位

def dat_path(idx_path: str) -> str:
    """`.idx` 的同名 `.dat` 路径（大小写不敏感地换扩展名）。"""
    stem = idx_path[:-4] if idx_path.lower().endswith(".idx") else idx_path
    return stem + ".dat"


def pack_paths(min5_dir: str) -> tuple[str, ...]:
    """min5 目录下所有 `.idx`，按文件名排序（顺序即确定性的一部分）。"""
    names = sorted(n for n in os.listdir(min5_dir) if n.lower().endswith(".idx"))
    return tuple(os.path.join(min5_dir, n) for n in names)


def find_min5(root: str) -> str:
    """把 `--pack-root` 的几种给法落到真的 min5 目录上。

    接受：`<root>`（含 `stockdata/min5`，BRIEF §2 的形状）、`<root>` 本身就是 min5、
    `<root>/min5`。三条都不成立就抛 `PackFormatError` —— 不猜、不退回别的目录。
    """
    root = os.path.abspath(root)
    for cand in (os.path.join(root, "stockdata", "min5"), root,
                 os.path.join(root, "min5")):
        if not os.path.isdir(cand):
            continue
        try:
            names = os.listdir(cand)
        except OSError:
            continue
        if any(n.lower().endswith(".idx") for n in names):
            return cand
    raise PackFormatError(f"{root} 下找不到原版 5 分钟包目录"
                          f"（试过 stockdata/min5、自身、min5 三处）")


# ---------------------------------------------------------------- 单根

def bar_time(marker: int) -> int:
    """`marker`（hour<<8|minute）→ `HHMM`，与库内 `Bar.time` 同口径。"""
    return (marker >> 8) * 100 + (marker & 0xFF)


def unpack_bar(raw: bytes, offset: int = 0) -> tuple[int, float, float, float, float, float]:
    """解一根：返回 `(time, open, high, low, close, volume)`（不含日期）。"""
    marker, o, h, l, c, v = _BAR_STRUCT.unpack_from(raw, offset)
    return bar_time(marker), o, h, l, c, v


def iter_day_bars(blob: bytes, day: DaySpan) -> Iterator[tuple[int, int, float, float,
                                                             float, float, float]]:
    """把一天的连续字节解成 `(date, time, o, h, l, c, v)`；根数必须与目录说的一致。"""
    if len(blob) != day.bars * BAR_ENTRY:
        raise PackFormatError(f"{day.date}: 目录说 {day.bars} 根（{day.bars * BAR_ENTRY} 字节），"
                              f"实际 {len(blob)} 字节")
    for marker, o, h, l, c, v in _BAR_STRUCT.iter_unpack(blob):
        yield (day.date, bar_time(marker), o, h, l, c, v)


# ---------------------------------------------------------------- 证券表

@dataclass(frozen=True)
class StockRef:
    """`stocktable.txt` 的一行：8 位代码 + 名称。"""

    code: str
    name: str


def parse_stocktable(text: str) -> dict[int, tuple[StockRef, ...]]:
    """`stocktable.txt` → `{裸 6 位: (候选…)}`。

    真包第一行是 `,`（占位），其余一行 `sh600000,浦发银行`。同一个裸号落在两个市场时
    这份表里就有两条候选 —— 那正是「同号不同市」的**唯一**权威来源。
    """
    out: dict[int, list[StockRef]] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or "," not in line:
            continue
        code, name = line.split(",", 1)
        code, name = code.strip(), name.strip()
        if len(code) != 8 or code[:2] not in ("sh", "sz", "bj"):
            continue
        digits = code[2:]
        if not digits.isdigit():
            continue
        out.setdefault(int(digits), []).append(StockRef(code, name))
    return {num: tuple(items) for num, items in out.items()}


def load_stocktable(path: str) -> dict[int, tuple[StockRef, ...]]:
    """读 `stockdata/stocktable.txt`（GBK，与厂商文件一致）。"""
    if not os.path.exists(path):
        return {}
    with open(path, "rb") as fh:
        return parse_stocktable(fh.read().decode("gbk", "replace"))


def guess_market(num: int) -> str:
    """裸 6 位号 → 市场前缀（**逐字沿用 v1 的 `_guess_market`**，含最后那条兜底）。"""
    if 600000 <= num <= 699999 or 900000 <= num <= 999999:
        return "sh"
    if 688000 <= num <= 689999:
        return "sh"
    if 1 <= num <= 999 or 300000 <= num <= 399999 or 200000 <= num <= 299999:
        return "sz"
    return "sz"


def looks_like_index(name: str, code: str = "") -> bool:
    """名字像指数，或代码是深证成指 / 创业板指。"""
    if code.endswith(("399001", "399006")):
        return True
    return any(word in name for word in INDEX_WORDS)


def pick_candidate(candidates: Sequence[StockRef], close: float,
                   volume: float) -> StockRef:
    """同号多市时按**量级探针**选一个：指数点位 ≥ 800 或量 ≥ 3e6 手。

    两条路都不匹配（数据异常）时退回第一个候选 —— 与 v1 同一套兜底，且**确定性**
    （候选顺序来自证券表文件顺序）。
    """
    looks_index = close >= INDEX_CLOSE_FLOOR or volume >= INDEX_VOLUME_FLOOR
    for cand in candidates:
        if looks_like_index(cand.name, cand.code) == looks_index:
            return cand
    return candidates[0]


# ---------------------------------------------------------------- 股本表

@dataclass(frozen=True)
class ShareCapital:
    """一期股本记录（单位「百股」）。"""

    total: int
    floating: int
    date: int      # YYYYMMDD


def parse_finance(idx: bytes, dat: bytes) -> dict[int, ShareCapital]:
    """`FINANCE.IDX` + `FINANCE.dat` → `{裸 6 位: 最后一期股本}`（**纯函数**）。"""
    out: dict[int, ShareCapital] = {}
    n_records = len(dat) // FIN_REC_SIZE
    for off in range(FIN_IDX_START, len(idx) - FIN_IDX_STRIDE + 1, FIN_IDX_STRIDE):
        code, offset, count = struct.unpack_from("<IIH", idx, off)
        if not code or not count:
            continue
        last = offset + count - 1
        if last >= n_records:
            continue
        base = last * FIN_REC_SIZE
        date, _registered, total, floating = struct.unpack_from("<4I", dat, base)
        if total or floating:
            out[code] = ShareCapital(total, floating, date)
    return out


def load_share_capital(pack_root: str) -> dict[int, ShareCapital]:
    """从包根目录读股本表；两张表都不在就返回 `{}`（不是错误：换手率列留 0）。"""
    idx = os.path.join(pack_root, "stockdata", "FINANCE.IDX")
    dat = os.path.join(pack_root, "stockdata", "FINANCE.dat")
    try:
        with open(idx, "rb") as fh:
            idx_bytes = fh.read()
        with open(dat, "rb") as fh:
            dat_bytes = fh.read()
    except OSError:
        return {}
    return parse_finance(idx_bytes, dat_bytes)


def float_shares(cap: ShareCapital | None) -> float:
    """流通股本 → 「股」（记录是百股）。没有就是 0.0。"""
    return float(cap.floating) * 100.0 if cap else 0.0


def turnover_pct(volume: float, cap: ShareCapital | None) -> float:
    """换手率% = 成交量(手) × 100 / 流通股本(百股) × 100 —— 与 v1 `shares.turnover_pct` 同式。"""
    shares = float_shares(cap)
    if not shares or not volume:
        return 0.0
    return volume * 100.0 / shares * 100.0


# ---------------------------------------------------------------- 包集合

@dataclass(frozen=True)
class Expect:
    """某只票在**全部包**里的期望：首日 / 末日 / 天数 / 总根数。

    这就是「已完成」的判据来源（票 02）：期望只由源包算，不看库里有没有文件、
    也不看 `progress.jsonl` 说过什么。
    """

    first: int
    last: int
    days: int
    bars: int


@dataclass(frozen=True, order=True)
class PackRef:
    """一只票在某个包里的一段：`files[pack]` 的第 2 段（`offset` 起 `length` 字节）。

    `order=True`：`refs` 按 `(pack, key, offset)` 排 —— `files` 是按覆盖起始日排的，
    所以这个顺序就是时间顺序，`records()` 于是天然升序（乱序时它才排一次）。
    """

    pack: int
    key: int
    offset: int
    length: int


class PackSource:
    """一个原版包目录的只读视图：扫一遍索引得到期望，按需再读某只票的明细。

    索引只扫一遍（84 个 `.idx` 的目录部分，约 4 亿字节里的一部分），把每只票在哪些包
    里有数据记成 `PackRef`（偏移 + 长度），**不常驻** 1,460 万条逐日条目；要明细时按
    偏移回读那几段（几十 KB）。内存占用与「票数 × 包数」成正比，与根数无关。

    文件句柄按包缓存（`close()` 收摊，也可当上下文管理器用）：一票一次 `seek+read`，
    不必为了 5 KB 的目录反复 `open()` 320 万次。
    """

    def __init__(self, root: str, *, stocktable: str | None = None) -> None:
        self.root = os.path.abspath(root)
        self.min5 = find_min5(self.root)
        table = stocktable or os.path.join(self.root, "stockdata", "stocktable.txt")
        self.universe: dict[int, tuple[StockRef, ...]] = load_stocktable(table)
        self._files: tuple[str, ...] | None = None
        self._refs: dict[str, list[PackRef]] = {}
        self._agg: dict[str, list[int]] = {}
        self._names: dict[str, str] = {}
        self._unknown: set[int] = set()
        self._caps: dict[int, ShareCapital] | None = None
        self._idx_files: dict[int, BinaryIO] = {}
        self._dat_files: dict[int, BinaryIO] = {}

    # -- 收摊 -------------------------------------------------------
    def close(self) -> None:
        for fh in list(self._idx_files.values()) + list(self._dat_files.values()):
            try:
                fh.close()
            except OSError:
                pass
        self._idx_files.clear()
        self._dat_files.clear()

    def __enter__(self) -> "PackSource":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _idx(self, pack: int) -> BinaryIO:
        fh = self._idx_files.get(pack)
        if fh is None:
            fh = open(self.files[pack], "rb")
            self._idx_files[pack] = fh
        return fh

    def _dat(self, pack: int) -> BinaryIO:
        fh = self._dat_files.get(pack)
        if fh is None:
            fh = open(dat_path(self.files[pack]), "rb")
            self._dat_files[pack] = fh
        return fh

    def _days(self, ref: PackRef) -> tuple[DaySpan, ...]:
        """按偏移回读一段逐日目录（不重解整个 `.idx`）。"""
        fh = self._idx(ref.pack)
        fh.seek(ref.offset)
        blob = fh.read(ref.length)
        if len(blob) != ref.length:
            raise PackFormatError(f"{self.files[ref.pack]}: 第 2 段读不全"
                                  f"（{len(blob)}/{ref.length}）")
        return tuple(DaySpan(*_DAY_STRUCT.unpack_from(blob, i * DAY_ENTRY))
                     for i in range(len(blob) // DAY_ENTRY))

    # -- 扫描 -------------------------------------------------------
    @property
    def files(self) -> tuple[str, ...]:
        """参与扫描的包，**按覆盖起始日排序**（不是文件名顺序）。

        文件名顺序只在真包这一份集合上恰好等于时间顺序（`fv2000`…`fv2009` 之后是
        `fvn2010`…）；一旦有 `fv2002` 与 `fvn2001` 同时存在，`'0' < 'n'` 就会把 2002
        排到 2001 前面。排序键取 `.idx` 头里的 `start_date`（只读 34 字节/包），
        于是 `records()` 拿到的就是天然升序、不必每票排一次 30 万根。
        """
        if self._files is None:
            paths = pack_paths(self.min5)
            if not paths:
                raise PackFormatError(f"{self.min5} 里一个 .idx 都没有")
            keyed = [(self._start_of(path), os.path.basename(path), path) for path in paths]
            keyed.sort()
            self._files = tuple(item[2] for item in keyed)
        return self._files

    @staticmethod
    def _start_of(path: str) -> int:
        """读 `.idx` 头里的 `start_date`（34 字节，不解目录）。"""
        try:
            with open(path, "rb") as fh:
                head = fh.read(IDX_HEADER)
        except OSError:
            return 0
        if len(head) < IDX_HEADER:
            return 0
        return struct.unpack_from("<I", head, 6)[0]

    def scan(self) -> "PackSource":
        """扫全部索引，建 `code → refs` 与期望聚合（幂等，只做一次）。"""
        if self._refs:
            return self
        for pack, path in enumerate(self.files):
            index = load_index(path)
            datp = dat_path(path)
            for key, days in index.blocks.items():
                if not days:
                    continue
                code = self._code_of(key, days, datp)
                offset, length = index.spans[key]
                self._refs.setdefault(code, []).append(PackRef(pack, key, offset, length))
                first = min(span.date for span in days)
                last = max(span.date for span in days)
                nbars = sum(span.bars for span in days)
                acc = self._agg.get(code)
                if acc is None:
                    self._agg[code] = [first, last, len(days), nbars]
                else:
                    acc[0] = min(acc[0], first)
                    acc[1] = max(acc[1], last)
                    acc[2] += len(days)
                    acc[3] += nbars
        for refs in self._refs.values():
            refs.sort()
        return self

    def _code_of(self, key: int, days: Sequence[DaySpan], datp: str) -> str:
        """一个包里的一个 key 归谁 —— **逐包**判定（`000001` 的坑见模块文档）。"""
        cands = self.universe.get(key)
        if not cands:
            self._unknown.add(key)
            return f"{guess_market(key)}{key:06d}"
        if len(cands) == 1:
            self._names.setdefault(cands[0].code, cands[0].name)
            return cands[0].code
        close, volume = self._probe(datp, days[0])
        picked = pick_candidate(cands, close, volume)
        self._names.setdefault(picked.code, picked.name)
        return picked.code

    @staticmethod
    def _probe(datp: str, day: DaySpan) -> tuple[float, float]:
        """读该 key 首日的首根，拿 `(close, volume)` 做量级探针。"""
        with open(datp, "rb") as fh:
            fh.seek(day.offset)
            raw = fh.read(BAR_ENTRY)
        if len(raw) < BAR_ENTRY:
            raise PackFormatError(f"{datp}: {day.date} 的首根读不全")
        _time, _o, _h, _l, close, volume = unpack_bar(raw)
        return close, float(volume)

    # -- 查询 -------------------------------------------------------
    @property
    def codes(self) -> tuple[str, ...]:
        self.scan()
        return tuple(sorted(self._agg))

    @property
    def unknown_keys(self) -> tuple[int, ...]:
        self.scan()
        return tuple(sorted(self._unknown))

    def expect(self, code: str) -> Expect | None:
        self.scan()
        acc = self._agg.get(code)
        if acc is None:
            return None
        return Expect(first=acc[0], last=acc[1], days=acc[2], bars=acc[3])

    def refs(self, code: str) -> tuple[PackRef, ...]:
        self.scan()
        return tuple(self._refs.get(code, ()))

    def name_of(self, code: str) -> str:
        if code in self._names:
            return self._names[code]
        digits = code[2:]
        for cand in self.universe.get(int(digits) if digits.isdigit() else 0, ()):
            if cand.code == code:
                return cand.name
        return ""

    def share_capital(self, code: str) -> ShareCapital | None:
        if self._caps is None:
            self._caps = load_share_capital(self.root)
        digits = code[2:]
        return self._caps.get(int(digits) if digits.isdigit() else 0)

    def day_counts(self, code: str) -> tuple[tuple[int, int], ...]:
        """该票的逐日目录 `((date, bars), …)`，按日期升序（跨包合并、去重后）。

        真包里同一个 `(key, date)` 不会跨包重复（2026-12 实测 84 个包、0 例）；
        这里仍按日期去重，重了就以**先出现的包**为准 —— 写盘用的是同一份目录。
        """
        rows: dict[int, int] = {}
        for ref in self.refs(code):
            for span in self._days(ref):
                rows.setdefault(span.date, span.bars)
        return tuple(sorted(rows.items()))

    def records(self, code: str) -> tuple[tuple[int, int, float, float, float, float, float], ...]:
        """该票全段 5 分钟 `(date, time, o, h, l, c, v)`，按 `(date, time)` 升序。

        根数必须与目录说的逐日根数逐个对上，否则抛 `PackFormatError`
        （宁可报错也不写半截 —— 写进去就是一只票的整段历史出错）。
        """
        out: list[tuple[int, int, float, float, float, float, float]] = []
        ordered = True
        last_key = -1
        for ref in self.refs(code):
            datf = self._dat(ref.pack)
            for span in self._days(ref):
                datf.seek(span.offset)
                blob = datf.read(span.bars * BAR_ENTRY)
                for row in iter_day_bars(blob, span):
                    key = row[0] * 10000 + row[1]
                    if key < last_key:
                        ordered = False
                    last_key = key
                    out.append(row)
        if not ordered:
            out.sort(key=lambda row: (row[0], row[1]))
            deduped: list[tuple[int, int, float, float, float, float, float]] = []
            for row in out:
                if deduped and (deduped[-1][0], deduped[-1][1]) == (row[0], row[1]):
                    continue
                deduped.append(row)
            out = deduped
        return tuple(out)

    # -- 指纹 -------------------------------------------------------
    def fingerprint(self) -> tuple[tuple[str, int], ...]:
        """包集合指纹：文件名 + 字节数（账本靠它判「期望还能不能复用」）。

        不用 mtime：复制/解压一遍包 mtime 全变而内容没变；用大小则改一个字节也会变。
        真包是厂商制品（只读），不为它做内容哈希 —— 84 个 17 GB 文件哈希一遍要几分钟。
        """
        rows = []
        for path in self.files:
            try:
                rows.append((os.path.basename(path), os.path.getsize(path)))
            except OSError:
                rows.append((os.path.basename(path), -1))
        return tuple(rows)

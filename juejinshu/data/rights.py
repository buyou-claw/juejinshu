"""原版离线包的除权除息记录（`RIGHTS.IDX` / `RIGHTS.DAT`）→ **前复权因子**，纯函数、只读。

## 为什么仓库里要有一份

1.0 版的前复权要一个「按日的累计因子」，它的**唯一**来源是厂商离线包里的这两张表
（`_notes/release-1.0/rights-format.md` 的实测结论）。以前这件事没有第二处会做，本机也没有
任何「已复权」的对照序列可用：`cache/fsdb/qfq` 那 30 只**不是**前复权（与未复权 5 分钟
逐字节相等、逐日比值恒 1.000000、0 次跳变）。所以格式解析与因子口径都落成这个模块：
纯标准库、纯函数、可单测，谁 clone 下来都能照着复算（与 `yifeipack.py` 同一个路子）。

## 格式（逆向规格，2026-12-05 用真文件定标）

| 文件 | 布局 |
|---|---|
| `RIGHTS.DAT` | **52 字节头 + 42 字节 × 48,343 条**（2,030,458 B，零余数） |
| `RIGHTS.IDX` | **10 字节零头 + 18 字节 × 3,777 槽**（有效 3,773；前 4 槽全 0） |

索引槽 `<H count><I code><I 0><I start><I end>`，`end == start + count` 在 3,777 条上 100% 成立、
`start` 首尾相接、末条 `end` = 48,343；`DAT[start : start+count]` 就是该票的全部记录。
记录 `<5I` 小端：`+0` 除权除息日 / `+4` 送转 ×1000（每 10 股）/ `+8` 配股比例 ×1000 /
`+12` 配股价 ×1000 / `+16` 派息（税前）×1000。

**`+20..+41` 是厂商没清的空闲区，不是字段**（能解出 `c:\\T0002\\hq_cache\\gbbq` 这样的文件路径
残字和 HTTP 头尾巴）—— 只要读到 +19 为止，多读一个字节就是把别人内存里的垃圾当数据。
派息必须按 `u32` 读：`u16` 会截断，茅台那 20 条派息（最高 308,760 = 10 派 308.76）全部超界。

旧结论「304 字节头 + 42 × 48,337」是错的（304 = 52 + 6×42，两种读法都能整除文件大小，
只靠尺寸分不出来）：按 304 读会少 6 条，正好丢掉 `sh600000` 的前 6 次除权。判据是**索引的账
要平** —— 只有「头 52、48,343 条」这一读法让 `.IDX` 的 `count` 之和与 `DAT` 的记录数相等。

## 交易所口径的除权参考价

```
cash = div/10000 ; bonus = song/10000 ; right = pei_r/10000 ; rightPx = pei_p/1000
ref   = (prev − cash + rightPx × right) / (1 + bonus + right)
ratio = ref / prev
```

`ratio` 就是前复权连乘的那个乘数（<1 摊薄向下、>1 溢价配股向上 —— **不要写死 `ratio < 1`**）。
字段全是「每 10 股」口径：`10 送 5` 记 `song=5000`，若按「每 1 股」理解，`ref` 会差 −75%。
价格实证（除权日开盘价几乎就是交易所公布的参考价）：`sz300750` 2023-04-26 `song=8000
div=25200`、前收 385.90 → `ref=212.989`，实际开盘 213.00（+0.01%）。

## 前复权口径（本模块定死，别在调用点另立一套）

```
f(d) = ∏ { ratio_e : d < e ≤ base_date }        # 严格大于 d；只乘基准日及以前的除权
qfq(d) = raw(d) × f(d)                          # f(base_date) = 1，基准日及以后不动
```

- **除权日当天用「新因子」**（`e > d` 严格大于）：除权日当天的原始价已经是除权后的价，
  再乘一次自己的 `ratio` 就会在当天造出 −30%~−50% 的假缺口。`d` 比 `e` 早一天时用旧因子。
- 停牌跨除权自动正确：`e` 落在停牌区间里时，停牌前最后一个交易日 `d < e` 会乘上该 `ratio`。
- `base_date` 之后的除权**不计**（那是将来会发生的事，不该体现在今天的价格上）。
  基准日取「资源库最新交易日」= 库冻结点（`adr/0023`），所以历史价不随新数据漂移。

因子表只存**断点**：`head`（首事件之前的因子 = 全部 ratio 连乘）+ 一串
`(除权日, 该日起适用的因子)`，末条恒 `1.0`。于是 `f` 在任意日期上都能 O(log n) 取到，
而不用给 3,800 只票 × 6,000 个交易日逐日落盘（那是 2 亿个数，不是一张表）。

**读侧**只有本模块末尾的 `FactorTable` / `load_factor_table()`：资源库读取层
（`data/resource.py`）拿它问「这只票这一天乘多少」，别处不再解这张表。缺表 → `None`
（调用方按 1.0 降级，`adr/0023` 决定 11）；表坏（schema 不对 / 行坏了）→ `RightsFormatError`。

## 不插值、不外推、不猜

- 没有除权记录的票：`head=1.0`、无断点、`f ≡ 1.0`（等于不复权）。5 只真股票
  （`300630/300742/300799/603963/688321`）在厂商库里就是没记录 —— 按「无记录 = 1.0」处理并
  在报告里点名列出来，不编数据。
- 覆盖不到的市场（B 股 900/200、北交所 43/83/87）没有记录，因子取 1.0。
- 记录只到 `2025-10-16`；2025-10-17 之后的除权这份数据不覆盖。

## 已知表达不了的（`select_events` 会把它们挑出来并计数，见 `Drops`）

| 情形 | 表现 | 处理 |
|---|---|---|
| 同一次除权拆成多条（`600519` 2006-05 三条，第三条是累计值） | 连乘会多除 2.5× | 「两条记录之间没有交易日」→ 只留后一条 |
| 2005–2007 的送股多是股改对价（`song>0` 且 `div==0` 的 1,478 条） | 不产生跳空，照用会造假缺口 10–33% | 「事件日收盘 / ref − 1」超 ±20% → 判记录与价格矛盾，丢弃；拦不住的同向保留（窗口内进表的 1,472 条，见 `adr/0023`） |
| 换股合并 / 吸收合并（`sh600018` 差 293%） | 公式表达不了 | 同上被价格自校准丢弃（仍会在 `mismatch` 计数里） |
| 拆股（`song=90000` = 1 拆 10，86 条 `song>20000`） | 公式能正确表达 | 保留 |
| 派息被写成「特别分配」（市场不除权） | 照用会造 20%~1031% 假缺口 | 同一道价格闸丢弃 |
| 源数据在某个日期整体换标度（`sh600187` 2009-04-17 前一分段被缩小 9 倍） | `ref` 与开盘差 1030% | 记录本身没错，是**价格**断了；因子照算，读数单列进「序列断点」队列（`adr/0023`） |
| 送股与转增不可区分 | 同一字段 | 复权不需要区分 |
| 派息只有税前方案值 | 红利税按持股期浮动 | 与交易所参考价一致，行业惯例 |

"""
from __future__ import annotations

import bisect
import json
import operator
import os
import struct
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import islice
from typing import Any

#: `RIGHTS.IDX` 的零头（前 4 个全 0 槽位与它无法区分，按 10 处理）
IDX_HEADER = 10
#: 索引槽的字节数
IDX_RECORD = 18
#: `RIGHTS.DAT` 的文件头
DAT_HEADER = 52
#: 记录定长
DAT_RECORD = 42
#: 记录里有语义的字节数（`+0..+19`）；`+20..+41` 是厂商没清的空闲区
RECORD_FIELDS = 20
#: 空闲区字节数（**丢弃**，别解）
RECORD_FREE = DAT_RECORD - RECORD_FIELDS

#: 索引槽：`<H count><I code><I 0><I start><I end>`
_IDX_STRUCT = struct.Struct("<HIIII")
#: 记录前 20 字节：日期 / 送转 / 配股比例 / 配股价 / 派息
_REC_STRUCT = struct.Struct("<5I")

#: 送转型事件与价格矛盾的阈值（A 股最大跌幅 20%，超过即「记录没跟着价格走」）
PRICE_MISMATCH = 0.20
#: 前收明显串码的阈值（`prev/ref` 超过这个数就不是同一条 K 线）
PREV_REF_MAX = 60.0

#: 丢弃原因（顺序即 `Drops.as_tuple()` 的列序，改它要改 `Drops` 与因子表的列）
DROP_REASONS = ("no_prev", "bad_prev", "mismatch", "dup", "bad_date", "after_base")

#: 合理日期区间（厂商文件里 48,343 条全落在 1990-03-01…2025-10-16）
_MIN_DATE, _MAX_DATE = 19900101, 21001231


class RightsFormatError(ValueError):
    """两张表的字节与规格对不上（截断 / 账不平 / 索引越界）。"""


# ---------------------------------------------------------------- 代码

def market_of(digits: int) -> str:
    """裸 6 位号 → 市场前缀。

    只覆盖 `RIGHTS` 里真出现过的两段（SH 1,570 只 `600000…688399` + SZ 2,203 只
    `000001…300810`），结果与 `yifeipack.guess_market` 在这批号上逐条相同 —— 但不 import 它：
    解析层要能单独跑，指数 / B 股 / 北交所本来就没有除权记录。
    """
    if 600000 <= digits <= 699999 or 688000 <= digits <= 689999:
        return "sh"
    return "sz"


def code_str(digits: int) -> str:
    """`600000` → `sh600000`（与资源库 / `stocks.json` 同一套 8 位代码）。"""
    return f"{market_of(digits)}{digits:06d}"


def split_code(code: str | int) -> tuple[str, int] | None:
    """`"sh600000"` / `"600000"` / `600000` → `("sh", 600000)`；解不出 → `None`。

    不带前缀时按 `market_of` 补 —— 这里**必须**接受带前缀的写法：`sh000001`（上证指数）
    与 `sz000001`（平安银行）裸号都是 `1`，只按裸号查会把指数的价格乘上银行的分红因子。
    """
    if isinstance(code, int):
        return (market_of(code), code) if 0 < code <= 999999 else None
    text = str(code).strip().lower()
    if not text:
        return None
    market = ""
    if text[:2] in ("sh", "sz", "bj"):
        market, text = text[:2], text[2:]
    if not text.isdigit():
        return None
    digits = int(text)
    if not 0 < digits <= 999999:
        return None
    return (market or market_of(digits), digits)


def is_plausible_date(value: int) -> bool:
    """`YYYYMMDD` 是不是一个日历上说得通的日期（不查交易日历）。"""
    if not _MIN_DATE <= value <= _MAX_DATE:
        return False
    month, day = value // 100 % 100, value % 100
    return 1 <= month <= 12 and 1 <= day <= 31


# ---------------------------------------------------------------- 记录

@dataclass(frozen=True)
class RightsRecord:
    """`RIGHTS.DAT` 的一条记录（**一次**除权除息，单位都是「每 10 股 ×1000」）。"""

    date: int
    song: int
    pei_r: int
    pei_p: int
    div: int

    @property
    def is_placeholder(self) -> bool:
        """全 0 占位（真文件里 58 条 / 0.12%）：三类字段都没值，必须跳。

        判据**不看**配股价 `pei_p`：真文件里有 1 条只有配股价、没有配股比例的记录
        （`pei_r=0`），它同样不构成事件（`ratio` 恒 1.0）。这类记录留下只会污染
        「这只票有没有除权」的判断。
        """
        return not (self.song or self.pei_r or self.div)

    @property
    def has_bonus(self) -> bool:
        """送转 / 配股型（会改股本，价格必须跟着走）—— 价格自校准只对这类做。"""
        return bool(self.song or self.pei_r)

    def describe(self) -> str:
        """人话：`10 送 12.4 派 44.32 配 3.00@8.00`（缺哪项就不写哪项）。"""
        parts = []
        if self.song:
            parts.append(f"送 {self.song / 1000:.4g}")
        if self.div:
            parts.append(f"派 {self.div / 1000:.4g}")
        if self.pei_r:
            parts.append(f"配 {self.pei_r / 1000:.4g}@{self.pei_p / 1000:.4g}")
        return "、".join(parts) or "空记录"


# ---------------------------------------------------------------- 索引

@dataclass(frozen=True)
class RightsIndex:
    """`RIGHTS.IDX` 解出来的区间表（不含 `DAT` 内容）。"""

    path: str
    size: int
    order: tuple[int, ...]                      # 文件里的代码顺序（SH 组 + SZ 组，各自升序）
    spans: Mapping[int, tuple[int, int]]        # 代码 → (起始记录下标, 条数)
    slots: int                                  # 槽位总数（含 4 个空槽）

    @property
    def entries(self) -> int:
        """有效条目数（真文件 3,773）。"""
        return len(self.order)

    @property
    def total_records(self) -> int:
        """`count` 之和（真文件 48,343，必须等于 `DAT` 的记录数）。"""
        return sum(count for _start, count in self.spans.values())

    def span(self, code: str | int) -> tuple[int, int] | None:
        """代码 → `(start, count)`；市场前缀与记录里的市场不一致时回 `None`。"""
        parsed = split_code(code)
        if parsed is None or parsed[1] not in self.spans:
            return None
        market, digits = parsed
        if market_of(digits) != market:
            return None
        return self.spans[digits]


def parse_index(raw: bytes, path: str = "") -> RightsIndex:
    """把 `RIGHTS.IDX` 的字节解成 `RightsIndex`（**纯函数**，不读盘、不猜）。

    结构越界一律抛 `RightsFormatError`：索引少一条不算致命，**错位**才致命 ——
    错一位就会把别的票的分红乘到这只票的价格上。
    """
    if len(raw) < IDX_HEADER:
        raise RightsFormatError(f"{path or '<bytes>'}: 只有 {len(raw)} 字节，不够 {IDX_HEADER}")
    body = len(raw) - IDX_HEADER
    if body % IDX_RECORD:
        raise RightsFormatError(f"{path or '<bytes>'}: 索引区 {body} 字节不是 "
                                f"{IDX_RECORD} 的整数倍（头应当 {IDX_HEADER}）")
    slots = body // IDX_RECORD
    order: list[int] = []
    spans: dict[int, tuple[int, int]] = {}
    for i in range(slots):
        (count, code, _reserved, start, end) = _IDX_STRUCT.unpack_from(
            raw, IDX_HEADER + i * IDX_RECORD)
        if not code:
            continue                                  # 4 个空槽位（第 3 槽尾部有残留字节）
        if end != start + count:
            raise RightsFormatError(f"{path or '<bytes>'}: 槽 {i} 的 end={end} ≠ start+count="
                                    f"{start + count}（代码 {code}）")
        if code in spans:
            raise RightsFormatError(f"{path or '<bytes>'}: 代码 {code} 在索引里出现两次")
        if not count:
            continue
        spans[code] = (start, count)
        order.append(code)
    return RightsIndex(path=path, size=len(raw), order=tuple(order),
                       spans=spans, slots=slots)


def parse_records(raw: bytes, path: str = "") -> tuple[RightsRecord, ...]:
    """把 `RIGHTS.DAT` 解成记录元组（**只读 +0..+19**，空闲区直接丢）。"""
    if len(raw) < DAT_HEADER:
        raise RightsFormatError(f"{path or '<bytes>'}: 只有 {len(raw)} 字节，不够 {DAT_HEADER}")
    body = len(raw) - DAT_HEADER
    if body % DAT_RECORD:
        raise RightsFormatError(f"{path or '<bytes>'}: 记录区 {body} 字节不是 {DAT_RECORD} 的"
                                f"整数倍（头应当 {DAT_HEADER}）")
    return tuple(RightsRecord(*_REC_STRUCT.unpack_from(raw, DAT_HEADER + i * DAT_RECORD))
                 for i in range(body // DAT_RECORD))


@dataclass(frozen=True)
class RightsTable:
    """两张表合起来：**问一只票的全部除权事件**就是这一层的事。"""

    index: RightsIndex
    records: tuple[RightsRecord, ...]

    def __post_init__(self) -> None:
        self._check_coverage()

    def _check_coverage(self) -> None:
        """账要平：`count` 之和 == 记录数，且区间首尾相接、不越界。

        这是「52 字节头」与「304 字节头」两种读法的**唯一**判据（见模块文档）：
        读错了就有 6 条记录对不上号，这里立刻红。
        """
        total = len(self.records)
        if self.index.total_records != total:
            raise RightsFormatError(f"{self.index.path or '<bytes>'}: 索引说 "
                                    f"{self.index.total_records} 条，DAT 里有 {total} 条")
        cursor = 0
        for digits in self.index.order:
            start, count = self.index.spans[digits]
            if start != cursor:
                raise RightsFormatError(f"{self.index.path or '<bytes>'}: 代码 {digits} 的起点 "
                                        f"{start} 与上一条的终点 {cursor} 不接")
            cursor = start + count
        if cursor != total:
            raise RightsFormatError(f"{self.index.path or '<bytes>'}: 末条终点 {cursor} ≠ 记录数 "
                                    f"{total}")

    @property
    def entries(self) -> int:
        return self.index.entries

    @property
    def codes(self) -> tuple[str, ...]:
        """覆盖的代码（8 位带市场前缀，升序）。"""
        return tuple(code_str(digits) for digits in sorted(self.index.order))

    def has(self, code: str | int) -> bool:
        return self.index.span(code) is not None

    def records_of(self, code: str | int) -> tuple[RightsRecord, ...]:
        """该票的全部记录（文件顺序 = 日期升序；`start` 起 `count` 条）。

        市场对不上（`sh000001` 指数 vs `sz000001` 平安银行）→ 空元组：宁可当「没除权」，
        也不能把银行的分红乘到指数上。
        """
        span = self.index.span(code)
        if span is None:
            return ()
        start, count = span
        return self.records[start:start + count]


def find_rights_dir(root: str) -> str:
    """把「根」落到含 `RIGHTS.IDX` 的目录上（`<root>` / `<root>/stockdata` / 自身）。

    三条都不成立就抛 `RightsFormatError` —— 不猜、不退回别的目录（与
    `yifeipack.find_min5` 同一个口径）。
    """
    root = os.path.abspath(root)
    for cand in (root, os.path.join(root, "stockdata")):
        if os.path.isfile(os.path.join(cand, "RIGHTS.IDX")):
            return cand
    raise RightsFormatError(f"{root} 下找不到 RIGHTS.IDX（试过自身与 stockdata/）")


def load_table(root: str) -> RightsTable:
    """读一个包根 / stockdata 目录下的两张表。"""
    folder = find_rights_dir(root)
    with open(os.path.join(folder, "RIGHTS.IDX"), "rb") as fh:
        idx_raw = fh.read()
    with open(os.path.join(folder, "RIGHTS.DAT"), "rb") as fh:
        dat_raw = fh.read()
    return parse_table(idx_raw, dat_raw, os.path.join(folder, "RIGHTS.IDX"))


def parse_table(idx_raw: bytes, dat_raw: bytes, path: str = "") -> RightsTable:
    """两张表的字节 → `RightsTable`（顺带把「账」对一遍）。"""
    return RightsTable(index=parse_index(idx_raw, path), records=parse_records(dat_raw, path))


# ---------------------------------------------------------------- 交易所口径

def ref_price(prev_close: float, record: RightsRecord) -> float:
    """除权参考价：`(prev − cash + rightPx×right) / (1 + bonus + right)`。

    `prev_close` 必须是**未复权**的除权日前一交易日收盘。返回 ≤0 说明记录与价格量纲不符
    （多半是前收串码），调用方应当丢弃这条记录而不是用它算因子。
    """
    cash = record.div / 10000.0
    bonus = record.song / 10000.0
    right = record.pei_r / 10000.0
    right_px = record.pei_p / 1000.0
    return (prev_close - cash + right_px * right) / (1.0 + bonus + right)


def ratio_of(prev_close: float, record: RightsRecord) -> float:
    """当日的摊薄乘数 `ref / prev`（前复权连乘的就是它）。"""
    if prev_close <= 0:
        raise ValueError(f"前收必须为正，收到 {prev_close!r}")
    return ref_price(prev_close, record) / prev_close


# ---------------------------------------------------------------- 事件选择

@dataclass(frozen=True)
class Drops:
    """被丢弃的记录按原因计数（顺序 = `DROP_REASONS`）。

    `len(points) + drops.total == 非占位记录数` 是因子表的**结构自洽式**：`--check` 就靠它
    把「表被人手改过」与「表是算出来的」分开（不需要价格，也不需要包）。
    """

    no_prev: int = 0        # 记录日期之前没有交易日（上市前 / 更早）
    bad_prev: int = 0       # 前收不可信（缺失 / ≤0 / prev÷ref > 60 / ref ≤ 0）
    mismatch: int = 0       # 送转型事件与价格矛盾（股改对价、换股合并）
    dup: int = 0            # 同一次除权被拆成多条（与下一条之间没有交易日）
    bad_date: int = 0       # 除权日不是合法日期
    after_base: int = 0     # 除权日在基准日之后（不该体现在今天的价格上）

    @property
    def total(self) -> int:
        return (self.no_prev + self.bad_prev + self.mismatch + self.dup
                + self.bad_date + self.after_base)

    def as_tuple(self) -> tuple[int, int, int, int, int, int]:
        return (self.no_prev, self.bad_prev, self.mismatch, self.dup,
                self.bad_date, self.after_base)

    @classmethod
    def from_tuple(cls, values: Sequence[int]) -> "Drops":
        if len(values) != len(DROP_REASONS):
            raise ValueError(f"丢弃计数应当是 {len(DROP_REASONS)} 列，收到 {len(values)} 列")
        return cls(*(int(value) for value in values))

    @classmethod
    def of(cls, reasons: Iterable[str]) -> "Drops":
        """按原因从一堆 `reason` 串数出来（`select_events` 的 `dropped` → 计数）。"""
        counts = dict.fromkeys(DROP_REASONS, 0)
        for reason in reasons:
            counts[reason] += 1
        return cls(**counts)

    def plus(self, other: "Drops") -> "Drops":
        return Drops(*(a + b for a, b in zip(self.as_tuple(), other.as_tuple())))


@dataclass(frozen=True)
class DroppedRecord:
    """一条被丢弃的记录**和原因**（报告靠它给出「丢了多少、都是什么」）。"""

    record: RightsRecord
    reason: str


@dataclass(frozen=True)
class RightsEvent:
    """一次**保留的**除权，连同它的价格实证（`prev_close` / `ref` 来自原始未复权价）。"""

    date: int
    ratio: float
    prev_close: float
    ref: float
    record: RightsRecord

    def error_vs(self, open_price: float) -> float:
        """`open/ref − 1`：判据 A 的读数（与「折算后前收 vs 折算后开盘」完全等价）。

        因为 `prev × f(prev) = ref × f(e)`（`f(prev) = ratio × f(e)`），两边同乘 `f(e)` 之后
        比值就与因子无关 —— 所以这个读数是**无量纲**的，可以直接当因子对错的证据。
        """
        return open_price / self.ref - 1.0 if self.ref else float("inf")


@dataclass(frozen=True)
class EventPlan:
    """一只票的事件选择结果：`kept` 是要连乘的，`dropped` 是按原因丢掉的。"""

    kept: tuple[RightsEvent, ...]
    dropped: tuple[DroppedRecord, ...]
    placeholder: int

    @property
    def drops(self) -> Drops:
        return Drops.of(item.reason for item in self.dropped)

    @property
    def live(self) -> int:
        """非占位记录数（= `len(kept) + len(dropped)`）。"""
        return len(self.kept) + len(self.dropped)


def _strictly_ascending(days: Sequence[int]) -> bool:
    """`days` 是否严格升序（`all(map(…)` 走 C 层：6,000 个日期 ≈ 0.5 ms）。"""
    return all(map(operator.lt, days, islice(days, 1, None)))


def select_events(records: Sequence[RightsRecord],
                  days: Sequence[int],
                  closes: Mapping[int, float],
                  *, mismatch: float = PRICE_MISMATCH,
                  prev_ref_max: float = PREV_REF_MAX) -> EventPlan:
    """从记录序列里挑出**能用**的除权事件（纯函数；`days` 升序、`closes` 只给需要的天）。

    四道闸（顺序固定，改顺序会改 `drops` 的分布）:

    1. 全 0 占位 → 跳过（不算事件，单独计数）；
    2. 日期不合法 / 之前没有交易日 / 前收不可信 → 丢；
    3. **记录推算的价与市场当天的价对不上**（`|事件日收盘 / ref − 1| > mismatch`）→ 丢。
       送转型事件靠它拦下股改对价与换股合并（厂商记录与价格不同源），派息型事件靠它拦下
       「市场不按除权处理」的特别分配（`sh600841` 2006-05-15 每 10 股派 16 元、价格一分没动，
       照用会造出 25.9% 的假缺口）。**同一道闸、同一个阈值，不分事件类型** —— 参考实现只对
       送转型做这道检查，在派息型上漏掉了 60 余条 20%~1031% 的假缺口；
    4. 与下一条保留事件之间没有任何交易日 → 只留后一条（厂商对同一次除权用了累计口径，
       如 `600519` 2006-05 三条：`song` 11200 + 1200 = 12400 = 第三条）。

    `days` 是该票**有行情的交易日**（严格升序、去重）；`closes` 至少要有「每条记录的前一
    交易日」和「记录日」（有就校价格，没有就跳过价格自校准 —— 停牌日不惩罚）。
    """
    if len(days) > 1 and not _strictly_ascending(days):
        raise ValueError("days 必须严格升序（去重后的交易日）")

    placeholder = 0
    steps: list[RightsEvent] = []
    dropped: list[DroppedRecord] = []
    for record in sorted(records, key=lambda item: item.date):
        if record.is_placeholder:
            placeholder += 1
            continue
        if not is_plausible_date(record.date):
            dropped.append(DroppedRecord(record, "bad_date"))
            continue
        slot = bisect.bisect_left(days, record.date)
        if slot == 0:
            dropped.append(DroppedRecord(record, "no_prev"))
            continue
        prev_day = days[slot - 1]
        prev_close = float(closes.get(prev_day, 0.0))
        if prev_close <= 0:
            dropped.append(DroppedRecord(record, "bad_prev"))
            continue
        ref = ref_price(prev_close, record)
        if ref <= 0 or prev_close / ref > prev_ref_max:
            dropped.append(DroppedRecord(record, "bad_prev"))
            continue
        close = closes.get(record.date)
        if close is not None and abs(close / ref - 1.0) > mismatch:
            dropped.append(DroppedRecord(record, "mismatch"))
            continue
        steps.append(RightsEvent(date=record.date, ratio=ref / prev_close,
                                 prev_close=prev_close, ref=ref, record=record))

    kept: list[RightsEvent] = []
    for i, step in enumerate(steps):
        nxt = steps[i + 1].date if i + 1 < len(steps) else None
        if nxt is not None:
            after = bisect.bisect_right(days, step.date)
            if after >= len(days) or days[after] >= nxt:
                dropped.append(DroppedRecord(step.record, "dup"))   # 同一次除权
                continue
        kept.append(step)
    return EventPlan(kept=tuple(kept), dropped=tuple(dropped), placeholder=placeholder)


# ---------------------------------------------------------------- 因子

@dataclass(frozen=True)
class FactorRow:
    """一只票的**按日累计因子**（断点表示）：`f(d) = ∏{ratio : d < e ≤ base}`。

    - `points`：`(除权日, 该日起适用的因子)`，升序、日期唯一、末条恒 `1.0`；
    - `head`：首事件**之前**的因子 = 全部 ratio 连乘（`points[i]` 之间的段靠它和后续断点夹出来）；
    - 无事件时 `head=1.0`、`points=()` → 因子恒 1.0（不复权）。

    取因子：`d < points[0].date` → `head`；否则取「日期 ≤ d 的最后一条」的值。这样
    **除权日当天就用新因子**（不含自己的 ratio），除权日当天的原始价已经是除权后的价。
    """

    code: str
    head: float
    points: tuple[tuple[int, float], ...]
    drops: Drops = Drops()
    dates: tuple[int, ...] = field(default=(), compare=False, repr=False)

    def __post_init__(self) -> None:
        if not self.points:
            if self.head != 1.0:
                raise ValueError(f"{self.code}: 没有断点却给了 head={self.head!r}（无事件必须恒 1.0）")
        else:
            dates = tuple(point[0] for point in self.points)
            if not _strictly_ascending(dates):
                raise ValueError(f"{self.code}: 断点日期必须严格升序且唯一")
            if self.points[-1][1] != 1.0:
                raise ValueError(f"{self.code}: 末条断点必须是 1.0")
            if not 0 < self.head <= 1e6:
                raise ValueError(f"{self.code}: head={self.head!r} 超出合理区间")
            object.__setattr__(self, "dates", dates)

    @property
    def events(self) -> int:
        """参与连乘的事件数（= 断点数）。"""
        return len(self.points)

    def factor(self, date: int) -> float:
        """某个日期的因子（`date` 早于首事件 → `head`；无事件 → 1.0）。"""
        if not self.points:
            return 1.0
        if date < self.dates[0]:
            return self.head
        return self.points[bisect.bisect_right(self.dates, date) - 1][1]

    def apply(self, date: int, price: float) -> float:
        """把因子作用到一个**未复权**价格上（除权日当天即用新因子）。"""
        return price * self.factor(date)

    def as_row(self) -> list:
        """落盘形状：`[head, [丢弃计数…], [[日期, 因子], …]]`（紧凑 + 可读）。"""
        return [self.head, list(self.drops.as_tuple()),
                [[int(date), float(value)] for date, value in self.points]]


def factor_row(code: str, plan: EventPlan, base_date: int) -> FactorRow:
    """把事件序列变成按日因子（**纯函数**；`base_date` 之后的除权不计）。

    ```
    f(e_k) = ∏ { ratio_i : i > k }        # 除权日当天 = 「比它晚的除权」连乘
    head   = ∏ { ratio_i }                # 首事件之前 = 全部连乘
    ```
    推导：`qfq` 序列要在除权日前后连续。除权日 `e` 的原始价已经除过权，所以 `f(e)` 不能再含
    `ratio_e`；而 `e` 前一天的原始价还是除权前的价，必须含 `ratio_e`。于是 `f` 在 `e` 处
    恰好掉一档到 `f(e) = f(前一天) / ratio_e`，两天的「原始价 × 因子」因此相等。
    """
    usable = [event for event in plan.kept if event.date <= base_date]
    after_base = len(plan.kept) - len(usable)
    points: list[tuple[int, float]] = []
    acc = 1.0
    for event in reversed(usable):
        points.append((event.date, acc))
        acc *= event.ratio
    points.reverse()
    # 同日多条（去重闸没拦住时）：当天应当只体现「比它更晚」的除权 → 只留同日最后一条
    collapsed: list[tuple[int, float]] = []
    for date, value in points:
        if collapsed and collapsed[-1][0] == date:
            collapsed[-1] = (date, value)
        else:
            collapsed.append((date, value))
    drops = plan.drops.plus(Drops(after_base=after_base))
    return FactorRow(code=code, head=acc, points=tuple(collapsed), drops=drops)


def row_from_parts(code: str, head: float, drops: Sequence[int],
                   points: Sequence[Sequence[float]]) -> FactorRow:
    """落盘形状 → `FactorRow`（读因子表用；形状不对就抛 `RightsFormatError`）。"""
    try:
        return FactorRow(code=code, head=float(head),
                         points=tuple((int(date), float(value)) for date, value in points),
                         drops=Drops.from_tuple(drops))
    except (TypeError, ValueError) as exc:
        raise RightsFormatError(f"{code}: 因子行形状不对（{exc}）") from exc


# ---------------------------------------------------------------- 因子表（读）
#
# 写侧是 `tools/factor_build.py`（它 `import` 本模块、不反过来）；读侧只有这里 —— 读取层
# （`data/resource.py`）拿到的是 `FactorTable`，问一只票某一天的因子只走 `factor()`。
# **本模块不读盘做业务**：`load_factor_table()` 只是「文件 → 对象」的一跳，缺表返回 None
# 由调用方决定怎么降级（`adr/0023` 决定 11：没有表就按 1.0，不算错）。

#: 因子表在资源库里的位置（旁路目录，`adr/0023` 决定 3：**不改写** `bars/` 与 `daily/`）
ADJUST_DIR = "adjust"
TABLE_NAME = "factors.json"
#: 表的 schema；格式一变就要改它，读取层据此拒绝旧表（不猜字段）
SCHEMA = "jjs-adjust-1"


@dataclass(frozen=True)
class FactorTable:
    """一整份 `adjust/factors.json`：头（基准日 / 戳）+ `code → FactorRow`。

    缺一只票**不是错误**（`adr/0023` 决定 11）：查不到就按 1.0，与「这只票没有除权记录」
    是同一件事。表坏（schema 不对 / 行形状不对 / JSON 读不动）才算错 —— 那种表拿来
    折算等于换了一套口径，宁可退回「不复权」并在日志里喊一声。
    """

    path: str
    rows: Mapping[str, FactorRow]
    base_date: int
    schema: str = SCHEMA
    generator: str = ""
    stamp: str = ""

    def __len__(self) -> int:
        return len(self.rows)

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(self.rows)

    def row(self, code: str) -> FactorRow | None:
        """这只票的因子行；没有 → `None`（调用方按 1.0 处理）。"""
        return self.rows.get(str(code))

    def factor(self, code: str, date: int) -> float:
        """`f(date)`：没有这只票 / 没有断点 → 1.0（不复权）。"""
        row = self.rows.get(str(code))
        return 1.0 if row is None else row.factor(int(date))


def adjust_table_path(root: str | os.PathLike[str]) -> str:
    """资源库根 → `<root>/adjust/factors.json`（不管在不在，只拼路径）。"""
    return os.path.join(os.fspath(root), ADJUST_DIR, TABLE_NAME)


def parse_factor_table(payload: Mapping[str, Any], path: str = "") -> FactorTable:
    """因子表 JSON（已解析的 dict）→ `FactorTable`（**纯函数**，坏形状抛 `RightsFormatError`）。

    头只认 `schema` / `base_date` / `generator` / `stamp` 四个：`source` / `policy` /
    `counts` 是构建侧的自证材料，读取层一个都不需要（而且它们会随构建参数变）。
    """
    if not isinstance(payload, Mapping):
        raise RightsFormatError(f"{path or '<表>'}: 顶层不是一个对象")
    schema = str(payload.get("schema") or "")
    if schema != SCHEMA:
        raise RightsFormatError(f"{path or '<表>'}: schema={schema!r}，这里是 {SCHEMA!r}"
                                "（格式变过就重新跑 tools/factor_build.py）")
    try:
        base_date = int(payload.get("base_date"))
    except (TypeError, ValueError) as exc:
        raise RightsFormatError(f"{path or '<表>'}: base_date 不是日期（{exc}）") from exc
    adjust = payload.get("adjust")
    if not isinstance(adjust, Mapping):
        raise RightsFormatError(f"{path or '<表>'}: 缺 adjust 段")
    rows: dict[str, FactorRow] = {}
    for code in sorted(adjust):
        row = adjust[code]
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise RightsFormatError(f"{code}: 行应当是 [head, 丢弃计数, 断点]")
        rows[str(code)] = row_from_parts(str(code), row[0], row[1], row[2])
    return FactorTable(path=path, rows=rows, base_date=base_date, schema=schema,
                       generator=str(payload.get("generator") or ""),
                       stamp=str(payload.get("stamp") or ""))


_FACTOR_CACHE_LOCK = threading.Lock()
_FACTOR_CACHE: dict[str, tuple[int, int, FactorTable]] = {}


def load_factor_table(path: str | os.PathLike[str]) -> FactorTable | None:
    """读一份因子表；**文件不在 → `None`**（缺表是正常降级，不是错）。

    文件在但读不动 / schema 不对 / 行坏了 → `RightsFormatError`：那种表不能拿来折算。
    真实因子表（>=64 KB）按绝对路径 + `(mtime_ns, size)` 缓存不可变对象，避免反复解析 1.6 MB JSON。
    """
    target = os.fspath(path)
    abs_key = os.path.abspath(target)
    try:
        st = os.stat(target)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RightsFormatError(f"{target}: 读不动（{exc}）") from exc
    if st.st_size >= 65536:
        with _FACTOR_CACHE_LOCK:
            cached = _FACTOR_CACHE.get(abs_key)
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                return cached[2]
    try:
        with open(target, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RightsFormatError(f"{target}: 读不动（{exc}）") from exc
    except ValueError as exc:
        raise RightsFormatError(f"{target}: 不是合法 JSON（{exc}）") from exc
    table = parse_factor_table(payload, target)
    if st.st_size >= 65536:
        with _FACTOR_CACHE_LOCK:
            _FACTOR_CACHE[abs_key] = (st.st_mtime_ns, st.st_size, table)
    return table

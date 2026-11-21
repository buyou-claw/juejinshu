"""交易日历：`calendar.json`（升序 int 列表，全市场交易日并集）上的索引运算。

`calendar.json` 是 6348 个 8 位 `YYYYMMDD`（实测 `v1-caliber-2.md` §6：20000104..20260227）。
本模块只做**查表**，不生成日历、不猜休市 —— 表里没有的日子就是没有数据，不补。

用法：

```python
cal = TradingCalendar.from_lib(lib)      # lib 可以是 ResourceLibrary 或目录 Path
cal.index_of(20250102)                   # → 6501（不在表里 → None）
cal.range(20250102, 20250110)            # → [20250102, 20250103, 20250106, ...]
cal.prev_trading_day(20250102)           # → 20241231
```
"""
from __future__ import annotations

import bisect
from pathlib import Path
from typing import Any, Iterator, Sequence

CALENDAR_JSON = "calendar.json"


def to_date(value: Any) -> int | None:
    """`20000104` / `"2000-01-04"` / `"20000104"` → `20000104`；None/""/乱码 → None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value or None
    raw = str(value).strip()
    if not raw:
        return None
    digits = raw.replace("-", "").replace("/", "")
    return int(digits) if digits.isdigit() and len(digits) == 8 else None


def fmt_date(value: Any) -> str | None:
    """`20000104` → `"2000-01-04"`（界面/快照口径）；0/None → None。"""
    date = to_date(value)
    if date is None:
        return None
    text = str(date)
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


class TradingCalendar:
    """升序交易日列表 + 索引/区间/前一交易日。构造后不可变。"""

    def __init__(self, days: Sequence[int]) -> None:
        cleaned = sorted({int(d) for d in days if to_date(d)})
        self._days: tuple[int, ...] = tuple(cleaned)

    # -- 形状 ---------------------------------------------------------
    def __len__(self) -> int:
        return len(self._days)

    def __iter__(self) -> Iterator[int]:
        return iter(self._days)

    def __contains__(self, date: Any) -> bool:
        return self.index_of(date) is not None

    def __eq__(self, other: object) -> bool:
        return isinstance(other, TradingCalendar) and other._days == self._days

    def __repr__(self) -> str:
        first, last = self.first, self.last
        return f"TradingCalendar({len(self._days)} days, {first}..{last})"

    @property
    def days(self) -> tuple[int, ...]:
        return self._days

    @property
    def first(self) -> int | None:
        return self._days[0] if self._days else None

    @property
    def last(self) -> int | None:
        return self._days[-1] if self._days else None

    # -- 构造 ---------------------------------------------------------
    @classmethod
    def from_lib(cls, lib: Any) -> "TradingCalendar | None":
        """从资源库（`ResourceLibrary` 或目录 `Path`）读 `calendar.json`；没有 → None。"""
        root = getattr(lib, "path", lib)
        if root is None:
            return None
        days = load_days(Path(root))
        return cls(days) if days else None

    # -- 查询 ---------------------------------------------------------
    def index_of(self, date: Any) -> int | None:
        """交易日 → 它在表里的下标；不是交易日 → None（别拿 -1 当"没有"）。"""
        day = to_date(date)
        if day is None:
            return None
        idx = bisect.bisect_left(self._days, day)
        if idx < len(self._days) and self._days[idx] == day:
            return idx
        return None

    def range(self, first: Any = None, last: Any = None) -> list[int]:
        """闭区间 `[first, last]` 里的交易日（`None` = 不限）；反区间返回 `[]`。"""
        lo = to_date(first) if first is not None else None
        hi = to_date(last) if last is not None else None
        start = 0 if lo is None else bisect.bisect_left(self._days, lo)
        stop = len(self._days) if hi is None else bisect.bisect_right(self._days, hi)
        if stop <= start:
            return []
        return list(self._days[start:stop])

    def prev_trading_day(self, date: Any) -> int | None:
        """严格早于 `date` 的最近交易日（`date` 自己不是交易日也照找）。"""
        day = to_date(date)
        if day is None:
            return None
        idx = bisect.bisect_left(self._days, day)
        return self._days[idx - 1] if idx > 0 else None

    def next_trading_day(self, date: Any) -> int | None:
        """严格晚于 `date` 的最近交易日。"""
        day = to_date(date)
        if day is None:
            return None
        idx = bisect.bisect_right(self._days, day)
        return self._days[idx] if idx < len(self._days) else None

    def trading_days(self, first: Any, last: Any) -> int:
        """闭区间里的交易日数（v1 `trading_days()` 同口径：右开-左闭的计数）。"""
        return len(self.range(first, last))


def load_days(root: Path) -> list[int]:
    """读 `<root>/calendar.json` → 升序 int 列表；缺件/坏文件 → `[]`。"""
    import json  # noqa: PLC0415 — 只有这里用得到，别让模块 import 期多一层

    try:
        with (Path(root) / CALENDAR_JSON).open(encoding="utf-8") as handle:
            rows = json.load(handle)
    except (OSError, ValueError):
        return []
    out: list[int] = []
    for row in rows if isinstance(rows, list) else []:
        try:
            out.append(int(row))
        except (TypeError, ValueError):
            continue
    out.sort()
    return out


def load(path: Path | str) -> "TradingCalendar | None":
    """从目录（或直接给 `calendar.json` 文件）加载；缺件/坏文件 → None。"""
    target = Path(path)
    root = target.parent if target.is_file() else target
    days = load_days(root)
    return TradingCalendar(days) if days else None

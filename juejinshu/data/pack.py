"""`DataPack` + `Bar` + PC 目录实现 `DirectoryPack`（`adr/0006`）。

`bars(symbol, period, start, end)` 是两端共用的窄口：PC 读资源库目录，平板读单个
数据包，上层无感。8 个级别的聚合口径在 `domain/periods.py`（`docs/03` §2），
**不在本文件**：`data` 比 `domain` 低一层，不 import 它，所以聚合器由
`domain.periods.directory_pack(lib)` 注入进来 —— 本文件只负责「把原始 5 分钟 /
日线读出来并按区间裁好」。

`Bar` 是**数据层唯一的记录类型**（`docs/03` §2）：`resource.py` 解出来是它，
`domain/*` 拿到的是它，指标与聚合都按它算。字段口径见 `docs/04` §10：
`date` 是 8 位 `YYYYMMDD`、`time` 是 `HHMM`（日线/周线/月线为 0）、
`pre_close` 只有日线载荷里带（`flags=1` 的扩展列）——**必须读**，否则涨跌停判据失效。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, NamedTuple, Sequence

from ..core.errors import KernelError
from .calendar import to_date

RAW_MINUTE_PERIOD = "5m"
RAW_DAILY_PERIOD = "1d"


class Bar(NamedTuple):
    """一根 K 线（不可变，`_replace` 派生新根）。

    `trading_days` = 这根 K 线覆盖**该标的自己**的几个交易日：日线 1 根 = 1 天，
    周线/月线是组内累加（`docs/04` §4.2）。训练跨度的单位是交易日，换算成根数只靠它。
    """

    date: int          # YYYYMMDD
    time: int          # HHMM，日线/周线/月线为 0
    open: float
    high: float
    low: float
    close: float
    volume: float      # 手
    pre_close: float = 0.0   # 昨收（日线）；分钟无此列 → 0.0
    trading_days: int = 1


class DataPack(ABC):
    """一只票、一个周期、一个区间的 K 线。返回按时间升序的 `Bar` 列表。"""

    @abstractmethod
    def bars(
        self,
        symbol: str,
        period: str,
        start: str | None = None,
        end: str | None = None,
    ) -> Sequence[Any]:
        """取 bars；`start`/`end` 为 `YYYY-MM-DD`，None 表示不限。"""
        raise NotImplementedError

    def minute_range(self, symbol: str) -> tuple[int, int] | None:
        """这票的分钟起止 `(first, last)`（`YYYYMMDD`）；**报不出来就是 `None`**。

        为什么在 `DataPack` 上（`docs/03` §2「唯一取数入口」，`adr/0015`）：分钟覆盖也是
        「这个数据源知道的事」，与 `bars()` 同一层。以前由 provider 反查
        `ResourceLibrary.minute_ranges()` 拿，等于在 `DataPack` 契约外面又开一跳 ——
        换成平板包时那一跳取不到，缺口提示会**静默消失**而不是按契约说话。

        默认实现返回 `None`（= 「这个包表达不了覆盖」）：宁可提示不出现，也不编一个区间。
        能报的实现（`DirectoryPack`）覆盖它就够，调用点不用分支。
        """
        return None


def _clip(bars: Sequence[Bar], start: Any = None, end: Any = None) -> list[Bar]:
    """按 `YYYY-MM-DD`（或 8 位 int）闭区间裁剪；两端都 None 就原样返回。"""
    lo, hi = to_date(start), to_date(end)
    if lo is None and hi is None:
        return list(bars)
    if lo is not None and hi is not None:
        return [bar for bar in bars if lo <= bar.date <= hi]
    if lo is not None:
        return [bar for bar in bars if bar.date >= lo]
    return [bar for bar in bars if bar.date <= hi]


class DirectoryPack(DataPack):
    """PC 版 `DataPack`：把资源库目录当数据源。

    * `5m` / `1d`：直接读资源库那两个文件（按区间只解那一段）；
    * `15m`/`30m`/`60m`/`120m`、`1w`/`1M`：把原始 5 分钟 / 日线交给**注入的聚合器**
      （`domain.periods.aggregate_*`），规则只有一份。

    分钟级与日线级的区分只看周期键的形状：分钟级以**小写** `m` 结尾
    （`5m/15m/30m/60m/120m`），月线是**大写** `M`（`1M`），周线 `1w`。
    """

    def __init__(self, lib: Any, aggregate: Callable[[Sequence[Bar], str],
                                                     Sequence[Bar]] | None = None) -> None:
        self.lib = lib
        self._aggregate = aggregate
        #: `code -> (first, last) | None`：`minute_ranges()` 每次都整表拷一份 3808 行，
        #: 而快照 4 Hz 都要问同一只票 —— 覆盖范围按票记一次（`adr/0015`）。
        self._minute_range_memo: dict[str, tuple[int, int] | None] = {}

    def with_aggregate(self, aggregate: Callable[[Sequence[Bar], str],
                                                 Sequence[Bar]]) -> "DirectoryPack":
        """接上聚合器（`domain.periods.wire()` 的唯一注入点）；返回自身便于链式。"""
        self._aggregate = aggregate
        return self

    def __repr__(self) -> str:
        return f"DirectoryPack({str(getattr(self.lib, 'path', self.lib))!r})"

    @property
    def calendar(self) -> Any:
        """资源库的交易日历（`TradingCalendar` 或 None）—— 选票/跨度要用。"""
        got = getattr(self.lib, "calendar", None)     # ResourceLibrary 自带缓存
        if got is not None:
            return got
        from .calendar import TradingCalendar  # noqa: PLC0415 — 只在需要时读文件

        return TradingCalendar.from_lib(self.lib)

    def raw_bars(self, symbol: str, period: str = RAW_MINUTE_PERIOD,
                 start: str | None = None, end: str | None = None) -> list[Bar]:
        """只读原始级别（`5m` / `1d`），不聚合。"""
        if period == RAW_DAILY_PERIOD:
            return _clip(self.lib.daily_bars(symbol), start, end)
        if period == RAW_MINUTE_PERIOD:
            return _clip(self.lib.minute_bars(symbol, start=start, end=end), start, end)
        raise KernelError("BAD_REQUEST", f"{period} 不是原始级别（只有 5m / 1d）")

    def minute_range(self, symbol: str) -> tuple[int, int] | None:
        """`coverage.db.minute_range` 里这一票的那一行（按票记一次）。

        资源库报不出来（没有 `coverage.db`、表里没这只票）→ `None`：调用方按
        「不知道覆盖」处理，与 `docs/03` §7 写的那条退化口径一致。
        """
        code = str(symbol)
        if code in self._minute_range_memo:
            return self._minute_range_memo[code]
        got: tuple[int, int] | None = None
        getter = getattr(self.lib, "minute_ranges", None)
        if callable(getter):
            try:
                pair = (getter() or {}).get(code)
                if pair and len(tuple(pair)) >= 2:
                    first, last = int(pair[0]), int(pair[1])
                    got = (first, last) if first and last else None
            except (KernelError, OSError, ValueError, TypeError, AttributeError):
                got = None
        self._minute_range_memo[code] = got
        return got

    def bars(
        self,
        symbol: str,
        period: str,
        start: str | None = None,
        end: str | None = None,
    ) -> list[Bar]:
        if period in (RAW_DAILY_PERIOD, RAW_MINUTE_PERIOD):
            return self.raw_bars(symbol, period, start, end)
        if self._aggregate is None:
            raise KernelError(
                "BAD_REQUEST",
                f"周期 {period} 需要聚合器；用 domain.periods.directory_pack() 构造")
        source = self.raw_bars(symbol, RAW_MINUTE_PERIOD if period.endswith("m")
                               else RAW_DAILY_PERIOD, start, end)
        return list(self._aggregate(source, period))

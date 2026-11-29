"""8 个周期与聚合（票 03 落地：5/15/30/60/120 分、日、周、月）。

v2 的周期键（`5m…1M`）就是界面 `data-id` 的后缀（`chart.period.<key>`），**别改名**；
v1 的键名（`M5…Month`）只在读 v1 存档/迁移时用，映射见 `V1_TO_V2`。

聚合口径（`docs/04` §4 = v1 `datasource.py:379-511` 的代码事实）：

* **分钟**：按**时钟**分桶（时段 09:30–11:30 / 13:00–15:00，桶**结束时刻**见表）；
  `time` 沿用源里「区间终点」口径，所以直接与桶结束时刻比较，不减 period；
  `open`=组内首根、`high`=max、`low`=min、`close`=组内末根、量累加、
  **`time`=组内末根的 time**（不是桶边界）；**缺桶不补**（半天市会出现 `1010` 这种末根）；
  分组键 `(date, bucket_index)` —— 不许跨日。
* **周/月**：周键 `(ISO 年, ISO 周)`（周一起）、月键 `YYYYMM`；聚合同上，
  **`date`=组内最后一个交易日**（不是自然周末），`trading_days` 逐根累加；
  未完成组照常输出一根（`date` = 已有数据最后一天）。
* **训练中切到周/月**时，最后一根必须用「只用 `date <= 当前游标日` 的日线重采样」
  出来的那根替换，否则会把整周/整月的未来塞进当前 bar（v1 `ui/kline.py:3035-3059`；
  双盲泄漏点）。这件事由调用方**先把日线裁到游标日再聚合**完成：`DirectoryPack`
  在聚合前就按 `end` 裁了原始日线。
"""
from __future__ import annotations

import datetime
import os
from typing import Any, Mapping, Sequence

from ..core.errors import KernelError
from ..data.pack import (RAW_DAILY_PERIOD, RAW_MINUTE_PERIOD, Bar, DataPack,
                         DirectoryPack)

PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")
MINUTE_PERIODS = PERIODS[:5]
PERIOD_LABELS = {
    "5m": "5分钟", "15m": "15分钟", "30m": "30分钟", "60m": "60分钟",
    "120m": "120分钟", "1d": "日线", "1w": "周线", "1M": "月线",
}
DEFAULT_PERIOD = "1d"

# v1 `engine.PERIODS`（读旧存档/旧配置时认它）
V1_PERIODS = ("M5", "M15", "M30", "M60", "M120", "Day", "Week", "Month")
V1_TO_V2 = dict(zip(V1_PERIODS, PERIODS))

# 分钟聚合的桶结束时刻（HHMM，docs/04 §4.1）
MINUTE_BUCKETS = {
    "15m": (945, 1000, 1015, 1030, 1045, 1100, 1115, 1130,
            1315, 1330, 1345, 1400, 1415, 1430, 1445, 1500),
    "30m": (1000, 1030, 1100, 1130, 1330, 1400, 1430, 1500),
    "60m": (1030, 1130, 1400, 1500),
    "120m": (1130, 1500),
}

DAILY_PERIODS = ("1d", "1w", "1M")


def is_minute(period: str) -> bool:
    return period in MINUTE_PERIODS


# ---------------------------------------------------------------- 分钟聚合

def _bucket_of(edges: Sequence[int], hhmm: int) -> int:
    """`HHMM` → 当天第几个桶。`bar.time` 是区间终点，直接与桶结束时刻比较。"""
    for idx, edge in enumerate(edges):
        if hhmm <= edge:
            return idx
    return len(edges) - 1


def aggregate_minutes(bars: Sequence[Bar], period: str,
                      src_minutes: int = 5) -> list[Bar]:
    """把 `src_minutes` 分钟的原始 K 线聚合成 `period`（`15m/30m/60m/120m`）。

    `period` 是 `5m` 或源粒度更粗时原样返回（`5m` 切 `5m` 不该出第二份数据）。
    非分钟周期抛 `KernelError("BAD_REQUEST")` —— 这是调用点的编程错误。
    """
    if period == "5m":
        return list(bars)
    edges = MINUTE_BUCKETS.get(period)
    if edges is None:
        raise KernelError("BAD_REQUEST", f"{period} 不是分钟周期")
    if not bars:
        return []
    width = int(period[:-1])
    if width <= src_minutes:
        return list(bars)

    out: list[Bar] = []
    current: Bar | None = None
    key: tuple[int, int] | None = None
    for bar in bars:
        bucket = _bucket_of(edges, bar.time)
        this_key = (bar.date, bucket)
        if current is None or this_key != key:
            if current is not None:
                out.append(current)
            current = Bar(bar.date, bar.time, bar.open, bar.high, bar.low,
                          bar.close, bar.volume, bar.pre_close, bar.trading_days)
            key = this_key
        else:
            current = current._replace(
                high=max(current.high, bar.high),
                low=min(current.low, bar.low),
                close=bar.close,
                volume=current.volume + bar.volume,
                time=bar.time,                      # 组内末根的 time，不是桶边界
            )
    if current is not None:
        out.append(current)
    return out


# ---------------------------------------------------------------- 周/月聚合

def _week_key(date: int) -> tuple[int, int]:
    """8 位日期 → `(ISO 年, ISO 周)`（周一开始；跨年那周归 ISO 年）。"""
    day = datetime.date(date // 10000, (date // 100) % 100, date % 100)
    iso = day.isocalendar()
    return (iso[0], iso[1])


def _month_key(date: int) -> int:
    return date // 100                              # YYYYMM


def aggregate_daily(bars: Sequence[Bar], period: str) -> list[Bar]:
    """把日线聚合成 `1w` / `1M`；`1d` 原样返回。"""
    if period == "1d":
        return list(bars)
    if period == "1w":
        key_of = _week_key
    elif period == "1M":
        key_of = _month_key
    else:
        raise KernelError("BAD_REQUEST", f"{period} 不是日线级周期")
    if not bars:
        return []
    out: list[Bar] = []
    current: Bar | None = None
    key: Any = None
    for bar in bars:
        this_key = key_of(bar.date)
        days = max(1, int(bar.trading_days or 1))
        if current is None or this_key != key:
            if current is not None:
                out.append(current)
            current = Bar(bar.date, 0, bar.open, bar.high, bar.low, bar.close,
                          bar.volume, 0.0, days)
            key = this_key
        else:
            current = current._replace(
                date=bar.date,                     # 组内最后一个交易日
                high=max(current.high, bar.high),
                low=min(current.low, bar.low),
                close=bar.close,
                volume=current.volume + bar.volume,
                trading_days=current.trading_days + days,
            )
    if current is not None:
        out.append(current)
    return out


def aggregate_bars(bars: Sequence[Bar], period: str) -> list[Bar]:
    """按周期键分派（`DirectoryPack` 注入的就是它）：分钟级走分钟聚合，周月走日线聚合。"""
    if period in MINUTE_PERIODS:
        return aggregate_minutes(bars, period)
    if period in DAILY_PERIODS:
        return aggregate_daily(bars, period)
    raise KernelError("BAD_REQUEST", f"未知周期：{period}")


def wire(pack: Any) -> Any:
    """把「只会读原始 5m/1d 的 pack」接上 8 周期聚合（同一处口径）。

    平板数据包将来也走这条：`wire(TabletPack(...))` —— 调用方只认
    `DataPack.bars(symbol, period, start, end)`，换实现不用改调用点。
    """

    if isinstance(pack, DirectoryPack):
        return pack.with_aggregate(aggregate_bars)
    return _WiredPack(pack)


class _WiredPack(DataPack):
    """给非目录实现（未来的平板包）套上聚合：委托 `bars()`，其余属性直通。"""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def bars(self, symbol: str, period: str, start: str | None = None,
             end: str | None = None) -> list[Bar]:
        if period not in PERIODS:
            raise KernelError("BAD_REQUEST", f"未知周期：{period}")
        raw_period = (RAW_MINUTE_PERIOD if period.endswith("m") else RAW_DAILY_PERIOD)
        if period == raw_period:
            return list(self.inner.bars(symbol, period, start, end))
        return aggregate_bars(self.inner.bars(symbol, raw_period, start, end), period)

    def minute_range(self, symbol: str) -> tuple[int, int] | None:
        """直通内层包的覆盖（`__getattr__` 对**基类已定义的方法**不生效，所以写出来）。"""
        getter = getattr(self.inner, "minute_range", None)
        if not callable(getter):
            return None
        return getter(symbol)


def directory_pack(lib: Any) -> Any:
    """把资源库目录包成 8 周期可用的 `DataPack`（聚合器在这里接上）。

    `data` 层不许 import `domain`（`docs/03` §2 的依赖方向，`test_skeleton` 卡着），
    所以 `DirectoryPack` 自己是「哑管道」，聚合由本模块注入 —— 口径只有一份，
    调用方拿到的仍是一个 `DataPack`。**上层只需用这个工厂，别自己拼。**
    """

    return wire(DirectoryPack(lib))


# ---------------------------------------------------------------- 取数口（唯一的缝：JJS_PACK）
# `format.md` §7：包与目录二选一，选择点只有下面这两条函数 —— 别在别处再拼 pack。
# 换数据源 = 换一个环境变量（平板上由容器把它指向私有目录里的包），上层一行不改。

#: 包路径的环境变量（只增；与 `JJS_RESOURCE_LIB` / `YF_RESOURCE_LIB` 并列）
ENV_PACK = "JJS_PACK"

PACK = "pack"
DIRECTORY = "directory"
NONE = "none"


def _env(env: Mapping[str, str] | None, name: str) -> str:
    """读一个环境变量（`env` 只给测试注入用；不给就走进程环境）。"""
    if env is None:
        return os.environ.get(name, "").strip()
    return str(env.get(name, "") or "").strip()


def pack_source(env: Mapping[str, str] | None = None) -> tuple[str, str | None]:
    """数据从哪来：`("pack", 包路径)` / `("directory", 资源库路径|None)` / `("none", None)`。

    规则（`format.md` §7，快照 `data.source` 就是这三个字面值）：

    1. `JJS_PACK` 有值 → 读包（**以包为准**，目录也给也一样）；
    2. 没给 → 走资源库目录（产品的四跳探测，PC 上的现状）；
    3. 两者都没有 → `("none", None)`（界面据此说「还没有行情数据」）。

    `env` 只决定 `JJS_PACK` 这一个开关；目录探测仍走产品自己那四跳
    （`data.resource.find_resource_lib()`），所以测试给个假环境不会把库“藏”起来。
    """
    raw = _env(env, ENV_PACK)
    if raw:
        return (PACK, raw)
    lib = _directory_lib()
    if lib is None:
        return (NONE, None)
    return (DIRECTORY, str(getattr(lib, "path", lib)))


def _directory_lib() -> Any:
    """资源库目录的探测（微秒级：只看 `coverage.db` 在不在）。"""
    from ..data import resource as resource_mod       # noqa: PLC0415 — 只有这里要探测

    try:
        return resource_mod.find_resource_lib()
    except OSError:                                    # pragma: no cover - 盘不在
        return None


def open_pack(env: Mapping[str, str] | None = None, resource: Any = None) -> Any:
    """按 `pack_source()` 的结论给出**一个** `DataPack`；两者都没有 → `None`。

    * 包模式：`wire(FilePack(path))` —— 路径不在 / 坏包 → **抛**（`RESOURCE_MISSING` /
      `PackError`），**不静默回落到目录**：静默降级会让平板上的缺口提示又消失一次；
    * 目录模式：`directory_pack(resource)`（`resource` 没给就是 `None`）；
    * 8 级别聚合始终在本模块注入（包不复制聚合逻辑，`adr/0004` 决定 1）。
    """
    source, path = pack_source(env)
    if source == PACK:
        from ..data.filepack import FilePack             # noqa: PLC0415 — 只在包模式要

        return wire(FilePack(path))
    if resource is None:
        return None
    return directory_pack(resource)


def aggregate(bars: Sequence[Bar], period: str) -> list[Bar]:
    """8 周期统一入口（`docs/03` §13：`aggregate` 归票 08）：一个口子认全部 8 个键。

    与 `aggregate_bars` 的区别只有一条**语义约定**（不是多一份口径）：

    * 分钟级（`15m/30m/60m/120m`）的输入是**原始 5 分钟**；
    * 周/月（`1w/1M`）的输入是**日线**，并且调用方必须已经把它裁到训练游标日
      （`Session.bars` 是唯一裁剪点，`docs/03` §10）——

    所以「训练中切到周/月时最后一根只用当前游标日为止的日线」这件事，由
    「传进来的日线已经裁过」+「`date` 取组内最后一个交易日」两条一起保证：
    最后一根的 `date` 恒等于游标日、`close` 恒等于当日日线 close，不可能看到未来
    （`docs/04` §4.2 末尾那条双盲泄漏点；证据见 `test_periods_aggregate.py`）。

    不在 8 个键里的周期 → `KernelError("BAD_REQUEST")`。
    """
    return aggregate_bars(bars, period)

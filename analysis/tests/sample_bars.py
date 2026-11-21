# -*- coding: utf-8 -*-
"""指标 / 周期测试用的确定数据（不依赖资源库，跑得比真库快 50 倍）。

为什么不直接读资源库：29 个指标 × 每个 2~3 条断言，用真库要解 3800 根日线 ×29 次；
合成数据是**确定的**（固定种子的线性同余走步），失败可复现，而且和 v1 现算对照时
两边喂同一份 `Bar`，口径差异不会被数据差异掩盖。真库抽样另有一条 `requires_lib` 用例。

`Bar` 的字段与 `data.pack.Bar` 一致（date/time/open/high/low/close/volume/pre_close/trading_days），
v1 的 `indicators._arr()` 用 `attrgetter` 取 close/volume/…，所以**同一份 Bar 能直接喂 v1**。
"""
from __future__ import annotations

import datetime

from juejinshu.data.pack import Bar

_SEED = 20260101


class _Rand:
    """线性同余（Numerical Recipes 参数）：跨 Python 版本/平台逐位相同。"""

    def __init__(self, seed: int = _SEED) -> None:
        self.state = seed & 0xFFFFFFFF

    def next(self) -> float:
        self.state = (1664525 * self.state + 1013904223) & 0xFFFFFFFF
        return self.state / 0x100000000

    def between(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self.next()


def trading_days(first: int, count: int) -> list[int]:
    """从 `first`（YYYYMMDD）起的 `count` 个「交易日」（跳过周六日）。"""
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out: list[int] = []
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def daily(count: int = 300, first: int = 20200102, price: float = 10.0,
          seed: int = _SEED) -> list[Bar]:
    """`count` 根日线：温和随机走步，`pre_close` = 上一根收盘（涨跌停判据要用）。"""
    rng = _Rand(seed)
    out: list[Bar] = []
    prev = price
    for date in trading_days(first, count):
        move = rng.between(-0.03, 0.035)
        close = max(0.5, round(prev * (1.0 + move), 2))
        high = round(max(prev, close) * (1.0 + rng.between(0.001, 0.02)), 2)
        low = round(min(prev, close) * (1.0 - rng.between(0.001, 0.02)), 2)
        open_ = round(prev * (1.0 + rng.between(-0.012, 0.012)), 2)
        open_ = min(max(open_, low), high)
        volume = round(rng.between(50_000, 900_000), 0)
        out.append(Bar(date, 0, open_, high, low, close, volume, prev, 1))
        prev = close
    return out


def _minutes_of_session(per_day: int) -> list[int]:
    """一天 `per_day` 个 5 分钟时段的**结束时刻**（HHMM）：09:35…11:30 / 13:05…15:00。"""
    out: list[int] = []
    for i in range(per_day // 2):
        minute = 9 * 60 + 30 + 5 * (i + 1)
        out.append((minute // 60) * 100 + minute % 60)
    for i in range(per_day - per_day // 2):
        minute = 13 * 60 + 5 * (i + 1)
        out.append((minute // 60) * 100 + minute % 60)
    return out


def minute(days: int = 12, per_day: int = 48, first: int = 20240102,
           price: float = 10.0, seed: int = _SEED) -> list[Bar]:
    """`days` 天 × `per_day` 根 5 分钟；末端收盘与当日日线口径一致（这里不建日线，只管形态）。"""
    rng = _Rand(seed)
    times = _minutes_of_session(per_day)
    out: list[Bar] = []
    prev = price
    for date in trading_days(first, days):
        for time in times:
            move = rng.between(-0.004, 0.0045)
            close = max(0.5, round(prev * (1.0 + move), 2))
            high = round(max(prev, close) * (1.0 + rng.between(0.0, 0.003)), 2)
            low = round(min(prev, close) * (1.0 - rng.between(0.0, 0.003)), 2)
            open_ = min(max(prev, low), high)
            volume = round(rng.between(2_000, 40_000), 0)
            out.append(Bar(date, time, open_, high, low, close, volume, prev, 1))
            prev = close
    return out

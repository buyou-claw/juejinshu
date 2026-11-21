# -*- coding: utf-8 -*-
"""票 09 的测试夹具：一只给定价格的假资源库 + 一局的造法（不是测试文件，不被收集）。

为什么单独放一个模块：`test_settle_*.py` / `test_expiry_*.py` 三个文件都要「造一局、
推到到期、做几笔成交」，各写一份必然漂。这里只做**数据与开关**，不含任何统计口径
（口径由 `test_stats_*.py` 的手算断言钉）。
"""
from __future__ import annotations

import datetime
from typing import Any

from juejinshu.core import config
from juejinshu.data.pack import Bar
from juejinshu.domain import periods, session as session_mod

CODE = "sh600000"
NAME = "测试股"


def dates(n: int, first: int = 20240102) -> list[int]:
    """`n` 个连续自然日的 `YYYYMMDD`（只当日期标签用）。"""
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def flat_bars(n: int = 400, price: float = 10.0) -> list[Bar]:
    """横盘：每根的 open/high/low/close 都等于 `price`（涨跌停与盈亏都好手算）。"""
    return [Bar(date, 0, price, price, price, price, 1000.0, price, 1)
            for date in dates(n)]


def rising_bars(n: int = 400, first: float = 10.0, step: float = 0.05) -> list[Bar]:
    """每天涨 `step` 的慢牛（`pre_close` = 上一根收盘，不触发涨跌停）。"""
    out: list[Bar] = []
    prev = float(first)
    for date in dates(n):
        close = round(prev + step, 2)
        out.append(Bar(date, 0, prev, close + 0.01, prev - 0.01, close, 1000.0, prev, 1))
        prev = close
    return out


class FakeLib:
    """一只票的假资源库：`stocks()` / `daily_bars()`（`blind.pick` 的入参面）。"""

    def __init__(self, bars: list[Bar] | None = None, code: str = CODE,
                 name: str = NAME, market: str = "sh") -> None:
        from pathlib import Path

        self._bars = list(bars if bars is not None else flat_bars())
        self._code = code
        self._name = name
        self._market = market
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self._code, "name": self._name, "market": self._market}]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars) if code == self._code else []


def make_session(*, bars: list[Bar] | None = None, cash: float = 100000.0,
                 span: int = 313, allow_short: bool = True,
                 allow_t0: bool = False, price_limit: bool = True,
                 hide_date: bool = False, hide_name: bool = False,
                 code: str = CODE, seed: int = 7) -> session_mod.Session:
    """开一局（默认横盘 10.00、跨度 313、允许做空、不隐藏日期名称）。"""
    lib = FakeLib(bars if bars is not None else flat_bars(), code=code)
    settings = config.Settings(initial_cash=cash, span_days=span,
                               allow_short=allow_short, allow_t0=allow_t0,
                               price_limit=price_limit, hide_date=hide_date,
                               hide_name=hide_name)
    sess = session_mod.Session(settings)
    sess.open(settings, periods.directory_pack(lib), seed=seed, symbol=code)
    return sess


def run_to_expiry(sess: session_mod.Session) -> session_mod.Session:
    """一路推到窗口终点（`expired` 锁存为真）。"""
    for _ in range(int(sess.snapshot()["total"]) + 2):
        if sess.expired:
            break
        sess.next_bar()
    assert sess.expired is True, "没推到到期"
    return sess


def advance(sess: session_mod.Session, n: int = 1) -> session_mod.Session:
    for _ in range(n):
        sess.next_bar()
    return sess


def snapshot_prices(sess: session_mod.Session, n: int = 1) -> list[float]:
    """从当前根往后走 `n` 根，返回每根的收盘价（走完停在新位置）。"""
    out = []
    for _ in range(n):
        sess.next_bar()
        out.append(float(sess.price()))
    return out


def books_of(sess: session_mod.Session) -> Any:
    """会话终态 → `statistics.Books`（测试里手算时也用它，口径与 `settlement` 同一处）。"""
    from juejinshu.domain import statistics

    return statistics.Books(
        cash=sess.cash,
        initial_cash=float(sess.settings.initial_cash),
        long_qty=sess.long.qty, short_qty=sess.short.qty, price=float(sess.price()),
        trades=tuple(sess.trades), equity_curve=tuple(sess.equity_curve),
        active_days=sess.active_day_count(),
    )

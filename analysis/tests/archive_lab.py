# -*- coding: utf-8 -*-
"""票 11 的测试台：够用的假资源库 + 可复现的一局（不起浏览器、不碰 7 GB 真库）。

为什么不用真库：存档的判据是「写下去的东西读回来一模一样」，与哪只票、哪一天无关。
真库只在 `requires_lib` 的实测里用（见 `test_archive_resume.py` 的实盘一条）。
本文件不是测试模块（名字不以 `test_` 开头），pytest 不收集它。
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any, Iterable

from juejinshu.data.pack import Bar
from juejinshu.kernel.api import KernelContext
from juejinshu.kernel import bridge
from juejinshu.kernel.providers import live

START = _dt.date(2019, 1, 2)


def trading_dates(count: int) -> list[int]:
    """从 `START` 起的 `count` 个「工作日」（跳过周六日），8 位 `YYYYMMDD`。"""
    out: list[int] = []
    day = START
    while len(out) < count:
        if day.weekday() < 5:
            out.append(int(day.strftime("%Y%m%d")))
        day += _dt.timedelta(days=1)
    return out


def make_bars(count: int = 620, base: float = 10.0, step: float = 0.01) -> list[Bar]:
    """一条缓涨的日线：收盘 `base + i*step`，高低各让一点（够撮合/涨跌停用）。"""
    bars: list[Bar] = []
    dates = trading_dates(count)
    previous = base
    for index, date in enumerate(dates):
        close = round(base + index * step, 2)
        bars.append(Bar(date=date, time=0, open=previous, high=round(close + 0.05, 2),
                        low=round(previous - 0.05, 2), close=close,
                        volume=1000.0 + index, pre_close=previous, trading_days=1))
        previous = close
    return bars


#: 一天的 5 分钟时刻表（`docs/04` §4.1：上午 9:35–11:30 与下午 13:05–15:00，各 24 根 = 48 根）
MINUTE_TIMES: tuple[int, ...] = tuple(
    (minute // 60) * 100 + minute % 60
    for start, count in ((9 * 60 + 35, 24), (13 * 60 + 5, 24))
    for minute in (start + 5 * i for i in range(count))
)


def make_minute_bars(daily: Iterable[Bar]) -> list[Bar]:
    """把日线摊成 5 分钟：同一交易日 48 根，收盘都给当日收盘（`date`/`time` 是真值）。

    票 08 的周期切换要用它（`DirectoryPack.raw_bars('5m')` 直接读这一层，不做聚合）；
    判据只关心「哪一天 / 一天几根」，所以价格不另造形态。
    """
    out: list[Bar] = []
    for bar in daily:
        for hhmm in MINUTE_TIMES:
            out.append(Bar(date=int(bar.date), time=hhmm, open=bar.open, high=bar.high,
                           low=bar.low, close=bar.close, volume=bar.volume,
                           pre_close=0.0, trading_days=1))
    return out


class FakeLib:
    """`blind.pick` / `DirectoryPack` / `ResourceProbe` 三处用到的最小资源库。

    这几个面就是 `docs/03` §2 的窄口：`stocks()` 给清单、`daily_bars(code)` 给日线、
    `summary()` 给「库就绪」那几个数字。
    """

    def __init__(self, bars_by_code: dict[str, list[Bar]] | None = None,
                 root: Path | str = "fake_lib") -> None:
        self._bars = dict(bars_by_code or {"sh600000": make_bars()})
        self.path = Path(root)
        self.ready = True
        self.closed = False

    def __repr__(self) -> str:  # pragma: no cover - 只为调试好看
        return f"FakeLib({sorted(self._bars)})"

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": code, "name": f"测试{code[-3:]}", "market": code[:2]}
                for code in self._bars]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars.get(code, ()))

    def minute_bars(self, code: str, day: Any = None, start: Any = None,
                    end: Any = None) -> list[Bar]:
        """5 分钟（票 08 的周期切换要读它）：按日线摊出来，再按 `start`/`end` 裁。"""
        rows = make_minute_bars(self._bars.get(code, ()))
        lo = int(str(start).replace("-", "")) if start else 0
        hi = int(str(end).replace("-", "")) if end else 99999999
        return [row for row in rows if lo <= row.date <= hi]

    def calendar_values(self) -> list[int]:
        return sorted({bar.date for bars in self._bars.values() for bar in bars})

    def summary(self) -> dict[str, Any]:
        days = self.calendar_values()
        return {
            "resource_path": str(self.path), "symbols": len(self._bars),
            "daily_start": days[0] if days else None,
            "daily_end": days[-1] if days else None,
            "minute_start": None, "minute_end": None,
        }

    def close(self) -> None:
        self.closed = True


def make_ctx(tmp_path: Path | str, *, seed: int = 20260101,
             lib: FakeLib | None = None) -> KernelContext:
    return KernelContext(root=Path(tmp_path), seed=seed,
                         resource_lib=lib if lib is not None else FakeLib())


def start_session(ctx: KernelContext, **settings: Any) -> dict[str, Any]:
    """走真命令开局（`train.start`），返回会话快照。"""
    args: dict[str, Any] = {"cash": 100000, "span_days": 313, "random_pick": True}
    args.update(settings)
    bridge.dispatch(ctx, "train.start", args)
    return live.current_session(ctx).snapshot()


def session_of(ctx: KernelContext) -> Any:
    return live.current_session(ctx)


def advance(ctx: KernelContext, steps: int = 1) -> None:
    for _ in range(int(steps)):
        bridge.dispatch(ctx, "replay.next", {})


def snapshot(ctx: KernelContext) -> dict[str, Any]:
    from juejinshu.kernel import api      # 延迟 import：避免测试模块顶层就绑死

    return api.snapshot(ctx)


def records_dir_of(ctx: KernelContext) -> Path:
    return Path(ctx.root) / "records"

# -*- coding: utf-8 -*-
"""评审 N7：换资源库后，分钟周期的图表缓存不许把旧库的 bars 端上来。

票 01（`adr/0020` 决定 3）把缓存键改成**（票、级别、首日、末日）**—— 不再带 `id(pack)`：
键里本来就不该有对象地址，否则「同一个库换了个对象」会白白多读一次，而「换了个库、
地址巧合相同」才是真正要防的那件事。现在**唯一**保证「这张图来自新库」的机制是
`_pack()` 在发现库换了（`cached.lib is not lib`）时把 `CHART_CACHE_ATTR` 整份扔掉；
本文件钉的就是这条机制 —— 把它删掉，这条用例立刻红（旧库的价格会端上来）。

**为什么是分钟周期**：`1d` 直接读 `session.bars`，根本不经过 `_minute_window()`
（那才是带缓存的地方）；只有 5/15/30/60/120 分钟才走缓存。

**口径**：换库不影响正在跑的这一局（`docs/02` §6「设置里的值是下一局的默认参数」），
所以顺序是「跑一局 → 放弃 → 换库 → 再开一局」。
"""
from __future__ import annotations

import sys

import pytest

from juejinshu.kernel import api, bridge

from sample_bars import _minutes_of_session, daily
from juejinshu.data.pack import Bar

pytestmark = pytest.mark.kernel

sys.stdout.reconfigure(encoding="utf-8")

CODE = "sh600000"


class MinuteLib:
    """900 根日线 + 每天 48 根 5 分钟（末根收盘对齐当日日线收盘）。价格由 `price` 决定。"""

    def __init__(self, price: float, days: int = 900) -> None:
        self.code = CODE
        self.daily = daily(days, price=price)
        self.minute = self._build_minutes(self.daily)
        self.path = "C:/fake/resource_lib-%s" % price

    @staticmethod
    def _build_minutes(dailies: list[Bar]) -> list[Bar]:
        times = _minutes_of_session(48)
        out: list[Bar] = []
        for bar in dailies:
            prev = bar.open
            for index, time in enumerate(times):
                close = bar.close if index == len(times) - 1 else round(
                    prev + (bar.close - prev) * 0.1, 4)
                out.append(Bar(bar.date, time, prev, max(prev, close) + 0.01,
                               min(prev, close) - 0.01, close, 1000.0, prev, 1))
                prev = close
        return out

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self.code, "name": "测试股", "market": "sh"}]

    def summary(self) -> dict:
        return {"symbols": 1, "daily_start": "2020-01-02", "daily_end": "2023-06-30",
                "minute_start": "2020-01-02", "minute_end": "2023-06-30",
                "resource_path": str(self.path), "bytes": 1}

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self.daily) if code == self.code else []

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list[Bar]:
        if code != self.code:
            return []
        lo = hi = None
        if day is not None:
            lo = hi = int(str(day).replace("-", ""))
        else:
            if start is not None:
                lo = int(str(start).replace("-", ""))
            if end is not None:
                hi = int(str(end).replace("-", ""))
        return [b for b in self.minute
                if (lo is None or b.date >= lo) and (hi is None or b.date <= hi)]


def _open(ctx, span_days: int = 40) -> None:
    bridge.dispatch(ctx, "train.start",
                    {"cash": 100000, "span_days": span_days, "random_pick": False,
                     "symbol": CODE, "hide_date": True, "hide_name": True})


def _closes_of_the_five_minute_chart(ctx) -> list[float]:
    bridge.dispatch(ctx, "chart.period", {"period": "5m"})
    bars = api.snapshot(ctx)["chart"]["bars"]
    assert bars, "5 分钟图一根都没有（假库的 minute_bars 没接上）"
    return [float(bar["c"]) for bar in bars]


def test_switching_resource_library_refreshes_the_minute_chart(tmp_path):
    """跑一局（库 A）→ 放弃 → 换库（库 B，同样的日期、价格翻倍）→ 再开一局：图必须来自 B。

    两个假库只差 `price`（`sample_bars.daily` 的走步是乘性的），所以同一根 5 分钟线的
    收盘在前者是 `x`、在后者是 `≈2x` —— 拿它当「这张图从哪个库来」的指纹。
    缓存键里只有（票、级别、首日、末日），两次开局的这三项**完全一样**，所以这条用例
    唯一能靠的就是 `_pack()` 的「换库清缓存」。
    """
    ctx = api.KernelContext(root=tmp_path, resource_lib=MinuteLib(10.0), seed=7)
    _open(ctx)
    before = _closes_of_the_five_minute_chart(ctx)

    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    assert api.snapshot(ctx)["phase"] == "idle"

    # 换库：同一个 ctx，同一只票 / 同一周期 / 同一日期区间，只有价格不同
    ctx.resource = MinuteLib(20.0)
    _open(ctx)
    after = _closes_of_the_five_minute_chart(ctx)
    assert len(after) == len(before), "两次开局的日期区间应当一样（同一只票、同一段数据）"
    for got, old in zip(after, before):
        assert got == pytest.approx(2.0 * old, rel=0.02), (
            "换库后 5 分钟图还是旧库的价格（缓存 key 用了 id(pack) 但缓存不持有 pack —— 评审 N7）")


def test_switching_resource_library_keeps_the_running_session(tmp_path):
    """换库不动正在跑的这一局（`docs/02` §6：设置里的值是下一局的默认参数）。"""
    ctx = api.KernelContext(root=tmp_path, resource_lib=MinuteLib(10.0), seed=7)
    _open(ctx)
    before = api.snapshot(ctx)
    ctx.resource = MinuteLib(20.0)                       # 只换库，不开新局
    got = api.snapshot(ctx)
    assert got["phase"] == "training"
    assert got["session"] == before["session"], "换库把游标/进度改了"
    assert got["trades"] == before["trades"]
    assert _closes_of_the_five_minute_chart(ctx), "换库后这一局仍然要能出图"

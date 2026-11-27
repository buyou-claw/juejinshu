# -*- coding: utf-8 -*-
"""票 09 · 14 项统计与 v1 现算逐值对照（黄金对照，`docs/04` §6.1）。

机制照 `v1_golden.py`：**不抄 v1 的代码**，只把 v1 的 `yifei_clone.engine` import 进来，
在同一批 bars 上按同一串成交跑一遍 `TrainingSession`，再拿它的 `stats()` 跟 v2 的
`domain.statistics.full()` 比。两边喂同一份行情、同一批成交，口径差异不会被数据差异掩盖。

对照范围（票面判据 4 要求至少四项，这里把 v1 有的 13 项全比）：

| v1 `stats()` 键 | v2 键 | 换算 |
|---|---|---|
| 资金余额 | `cash` | — |
| 持仓市值 / 总资产 / 帐户盈亏 | `market_value` / `equity` / `account_pnl` | — |
| 盈亏比率 / 收益率 | `pnl_ratio` / `return_pct` | `×100`（v1 是比率，快照是百分数） |
| 月均收益率 / 年均收益率 | `monthly_return` / `yearly_return` | `×100` |
| 最大回撤 | `max_drawdown` | `×100` |
| 交易次数 / 胜率 | `trades` / `win_rate` | 胜率 `×100` |
| 盈亏比 | `profit_factor` | — |
| 训练历时 | `duration_days` | — |

`avg_pnl`（§6.3 的 v2 定稿）v1 没有，不在对照范围；它由 `test_stats_full.py` 的手算钉住。

没装 v1 仓库或没资源库的机器上整组跳过（`requires_v1`）。
"""
from __future__ import annotations

import sys
from functools import lru_cache

import pytest

from juejinshu.core import config
from juejinshu.domain import periods, session as session_mod, statistics

from sample_bars import daily
from v1_golden import V1_ROOT, requires_v1

pytestmark = pytest.mark.domain

TOL = 1e-9
CODE = "sh600000"
NAME = "测试股"


@lru_cache(maxsize=1)
def v1_engine():
    """v1 的 `yifei_clone.engine`（进程内只 import 一次；只读）。"""
    assert V1_ROOT is not None
    root = str(V1_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    from yifei_clone import engine as v1_engine_mod  # noqa: PLC0415 — 延迟 import

    return v1_engine_mod


class FakeLib:
    """一只票的假资源库（`stocks()` / `daily_bars()` 两个方法，`blind` 的入参面）。"""

    def __init__(self, bars) -> None:
        from pathlib import Path

        self._bars = list(bars)
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": CODE, "name": NAME, "market": "sh"}]

    def daily_bars(self, code: str) -> list[Any]:
        return list(self._bars) if code == CODE else []


def _v2_open(bars, seed: int = 11):
    """开一局 v2（跨度不限 = 走到数据末根），返回到手的那一局。"""
    settings = config.Settings(initial_cash=100000.0, fee_rate=0.003, lot=100,
                               span_days=0, allow_short=True, allow_t0=False,
                               price_limit=False, hide_date=False, hide_name=False)
    sess = session_mod.Session(settings)
    sess.open(settings, periods.directory_pack(FakeLib(bars)), seed=seed, symbol=CODE)
    return sess


def _v1_open(bars, start_index: int, stop_hint: int):
    """在同一批 bars、同一个起点上开一局 v1（跨度 0 = 不限）。"""
    eng = v1_engine()
    settings = eng.Settings(initial_cash=100000.0, fee_rate=0.003, lot=100,
                            span_days=0, allow_short=True, allow_t0=False,
                            price_limit=False, forbid_back=False)
    stock = eng.Stock(CODE, NAME, "sh")
    vbars = [eng.Bar(date=b.date, time=b.time, open=b.open, high=b.high,
                     low=b.low, close=b.close, volume=b.volume,
                     pre_close=b.pre_close) for b in bars]
    got = eng.TrainingSession(stock, vbars, start_index, settings, period="Day")
    assert got.stop_index == stop_hint, "两边的窗口终点不一致（跨度换算各有测试钉着）"
    return got


#: 成交计划（相对起点第几根 / 方向 / 数量）：开-平配对，含一次做空，覆盖两本账
PLAN = ((1, "buy", 1000), (3, "sell", 1000),
        (5, "buy", 2000), (9, "sell", 2000),
        (12, "short", 1000), (16, "cover", 1000),
        (18, "buy", 500), (22, "sell", 500))


def _run_pair():
    """同一批 bars、同一串成交、两边各跑一遍；返回 `(v2 账本, v1 会话)`。"""
    bars = daily(400, price=10.0)
    sess = _v2_open(bars)
    start, stop = sess.start_index, sess.stop_index
    assert stop - start >= 30, "随机起点太靠后（换一个 seed 再看）"
    v1sess = _v1_open(bars, start, stop)
    assert v1sess.cursor == sess.cursor, "两边的起点不一致"

    step = 0
    for offset, side, qty in PLAN:
        while step < offset:
            sess.next_bar()
            v1sess.next_bar()
            step += 1
        price = float(sess.price())
        sess.submit_order(side, qty, price)
        # v1 用同一价、同一量：开多/平多/开空/平空 四个方法名与 v2 的 side 一一对应
        {"buy": lambda: v1sess.open_long(qty, price=price),
         "sell": lambda: v1sess.close_long(qty, price=price),
         "short": lambda: v1sess.open_short(qty, price=price),
         "cover": lambda: v1sess.close_short(qty, price=price)}[side]()
    # 走到窗口终点（两边都停在同一根），再做结束训练强平
    while not sess.expired:
        sess.next_bar()
    while not v1sess.at_end:
        v1sess.next_bar()
    sess.force_close()
    _v1_force_close(v1sess)
    return sess, v1sess


def _v1_force_close(v1sess) -> None:
    """v1 的「结束训练」强平：先平空、再平多（`force=True` 绕 T+1）。"""
    if v1sess.short.qty > 0:
        v1sess.close_short(v1sess.short.qty, force=True)
    if v1sess.long.qty > 0:
        v1sess.close_long(v1sess.long.qty, force=True)


def _books(sess) -> statistics.Books:
    return statistics.Books(
        cash=sess.cash, initial_cash=float(sess.settings.initial_cash),
        long_qty=sess.long.qty, short_qty=sess.short.qty, price=float(sess.price()),
        trades=tuple(sess.trades), equity_curve=tuple(sess.equity_curve),
        # `active_days` 只喂 `flat_days`（v1 没有这一列，本文件的对照里用不上）
        active_days=0,
    )


#: v1 键 → (v2 键, 是否 ×100)
PAIRS = {
    "资金余额": ("cash", False),
    "持仓市值": ("market_value", False),
    "总资产": ("equity", False),
    "帐户盈亏": ("account_pnl", False),
    "盈亏比率": ("pnl_ratio", True),
    "收益率": ("return_pct", True),
    "月均收益率": ("monthly_return", True),
    "年均收益率": ("yearly_return", True),
    "最大回撤": ("max_drawdown", True),
    "交易次数": ("trades", False),
    "胜率": ("win_rate", True),
    "盈亏比": ("profit_factor", False),
    "训练历时": ("duration_days", False),
}


@requires_v1
def test_thirteen_items_match_v1_stats_on_the_same_bars_and_trades():
    """同一局：v2 的 14 项里 v1 也有的 13 项，逐值对上（容差 1e-9）。"""
    sess, v1sess = _run_pair()
    got = statistics.full(_books(sess))
    want = v1sess.stats()
    for v1_key, (v2_key, times_hundred) in PAIRS.items():
        expected = want[v1_key] * (100.0 if times_hundred else 1.0)
        assert got[v2_key] == pytest.approx(expected, abs=TOL), (
            f"{v2_key} 与 v1「{v1_key}」不一致：v2={got[v2_key]!r} "
            f"v1={want[v1_key]!r}（换算后 {expected!r}）")
    print("[stats] v2 收益率 {:.6f}% / v1 {:.6f}% · 胜率 {:.4f}% / {:.4f}% · "
          "盈亏比 {:.6f} / {:.6f} · 最大回撤 {:.6f}% / {:.6f}%".format(
              got["return_pct"], want["收益率"] * 100,
              got["win_rate"], want["胜率"] * 100,
              got["profit_factor"], want["盈亏比"],
              got["max_drawdown"], want["最大回撤"] * 100), file=sys.stderr)


@requires_v1
def test_the_four_headline_items_are_non_trivial_and_non_zero():
    """这四项必须是**真算出来的**（不是全 0 碰巧相等）：同局要有盈有亏、有回撤。"""
    sess, v1sess = _run_pair()
    got = statistics.full(_books(sess))
    want = v1sess.stats()
    assert got["trades"] == 8, "成交笔数应为 4 组开平 = 8 笔"
    assert got["win_rate"] not in (0.0, 100.0), "这一局应既有盈也有亏"
    assert got["profit_factor"] > 0
    assert got["max_drawdown"] > 0, "这一局的权益曲线应有回撤"
    assert abs(got["return_pct"]) > 1e-6
    assert got["return_pct"] == pytest.approx(want["收益率"] * 100, abs=TOL)
    assert got["duration_days"] == want["训练历时"]

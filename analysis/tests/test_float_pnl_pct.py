# -*- coding: utf-8 -*-
"""票 08 · 浮盈比例（`account.float_pnl_pct`）：分母是**持仓总市值**，不是成本。

票面判据（`.scratch/tablet-ux-2026-12-03/issues/08-浮盈比例.md`）：

1. 快照增 `account.float_pnl_pct`：分母 = 多头市值 + 空头市值，空仓为 `null`；
2. 建仓后比例 = 浮盈 ÷ 总市值（用快照里的数当场复算，误差 < 0.01）；
3. 同时持有多头与空头时，分母是两者之和。

口径出处：`spec.md` 决定 16「`float_pnl_pct` = 浮盈 ÷ 持仓总市值（多头市值 + 空头市值都进分母）；
空仓为 `null`」；备注一句「口径是**总仓位**，不是成本——别把分母写成持仓成本」。

**手算表**（`fee_rate=0`，于是 `cost` 就是成交价；现价 = 当前根收盘 12.00）：

    多头 2000 @ 10.00 + 空头 1000 @ 10.00，现价 12.00
      浮盈 = 2000×(12−10) + 1000×(10−12) = 4000 − 2000 = 2000
      总市值 = 2000×12 + 1000×12 = 24000 + 12000 = 36000
      比例 = 2000 ÷ 36000 × 100 = 5.5556%

    写成成本会得到 2000 ÷ (2000×10 + 1000×10) × 100 = 6.6667%（差 1.11 个点）
    只算多头会得到 8.3333%，只算空头会得到 16.6667% —— 三种错法都与 5.5556 分得开。

单位与 `session.bar.change_pct` 同口径：**百分数**（5.5556 表示 5.5556%），不是小数 0.0556。
"""
from __future__ import annotations

import datetime
import sys
from pathlib import Path

import pytest

from juejinshu.data.pack import Bar
from juejinshu.kernel import api, bridge

pytestmark = pytest.mark.kernel


# ---------------------------------------------------------------- 假资源库（价格可控）

def _dates(n: int, first: int = 20240102) -> list[int]:
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def flat_bars(n: int = 900, price: float = 12.0) -> list[Bar]:
    """横盘价：`open/high/low/close` 都等于 `price`，于是「现价」是可控的常数。"""
    return [Bar(date, 0, price, price, price, price, 1000.0, price, 1)
            for date in _dates(n)]


class FakeLib:
    """`data` 分区的最小替身（与 `test_live_provider` 同一形状）：一只票、一条横盘日线。"""

    def __init__(self, bars: list[Bar], code: str = "sh600000",
                 name: str = "测试股", market: str = "sh") -> None:
        self._bars = bars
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


# ---------------------------------------------------------------- 夹具

PRICE = 12.0            # 现价 = 当前根收盘（`Session.price()`）
ENTRY = 10.0            # 成交价：比现价低 2 元，涨跌停关掉（`price_limit=False`）
CASH = 100000.0


def make_ctx(tmp_path) -> api.KernelContext:
    return api.KernelContext(root=tmp_path, resource_lib=FakeLib(flat_bars()))


def open_session(ctx, *, allow_short: bool = True) -> dict:
    """开局：`fee_rate=0`（cost = 成交价，手算表才对得上）、涨跌停关（10 vs 12 差 20%）。"""
    bridge.dispatch(ctx, "train.start", {
        "cash": CASH, "span_days": 313, "allow_short": allow_short,
        "hide_date": True, "hide_name": True, "random_pick": False,
        "fee_rate": 0.0, "price_limit": False,
    })
    return api.snapshot(ctx)


def submit(ctx, side: str, qty: int, price: float = ENTRY) -> None:
    bridge.dispatch(ctx, "order.submit", {"side": side, "qty": qty, "price": price})


def account_of(ctx) -> dict:
    return api.snapshot(ctx)["account"]


# ---------------------------------------------------------------- 空仓

def test_idle_account_has_null_pct(tmp_path):
    """没开局：`account` 也有这个键（只增不改），值是 `null` —— 不是 0，也不是缺键。"""
    account = account_of(make_ctx(tmp_path))
    assert "float_pnl_pct" in account, "account 缺 float_pnl_pct（只增不改，缺键界面会崩）"
    assert account["float_pnl_pct"] is None


def test_flat_account_after_start_is_null_not_zero(tmp_path):
    """开了局但两手空空：`null`（空仓显示「—」；0 会被读成「刚刚打平」）。"""
    ctx = make_ctx(tmp_path)
    open_session(ctx)
    account = account_of(ctx)
    assert account["long"]["qty"] == 0 and account["short"]["qty"] == 0
    assert account["float_pnl_pct"] is None


# ---------------------------------------------------------------- 判据 2：多头

def test_long_only_pct_is_pnl_over_long_market_value(tmp_path):
    """多头 2000 @ 10、现价 12：4000 ÷ 24000 = 16.6667%（分母是市值，不是成本 20000）。"""
    ctx = make_ctx(tmp_path)
    open_session(ctx)
    submit(ctx, "buy", 2000)

    account = account_of(ctx)
    price = api.snapshot(ctx)["session"]["bar"]["close"]
    assert price == pytest.approx(PRICE)
    assert account["long"]["qty"] == 2000
    assert account["long"]["cost"] == pytest.approx(ENTRY)

    want = 2000 * (PRICE - ENTRY) / (2000 * PRICE) * 100
    assert account["float_pnl_pct"] == pytest.approx(want, abs=0.01)
    assert account["float_pnl_pct"] == pytest.approx(16.6667, abs=0.01), "手算表：16.6667%"


# ---------------------------------------------------------------- 判据 3：多空同时

def test_long_and_short_denominator_is_the_sum_of_both_market_values(tmp_path):
    """多空同时持仓：分母 = 多头市值 + 空头市值 = 24000 + 12000 = 36000 → 5.5556%。

    这条同时排掉三种错法：只算一边（8.33% / 16.67%）、把分母写成成本（6.67%）。
    """
    ctx = make_ctx(tmp_path)
    open_session(ctx)
    submit(ctx, "buy", 2000)
    submit(ctx, "short", 1000)

    account = account_of(ctx)
    assert account["long"]["qty"] == 2000 and account["short"]["qty"] == 1000, "多空两腿都得在位"
    assert account["long"]["cost"] == pytest.approx(ENTRY)
    assert account["short"]["cost"] == pytest.approx(ENTRY)

    # 用快照里的数当场复算（票面判据 5）：浮盈 = 两条腿各自的 (现价−成本)×股数
    pnl = 2000 * (PRICE - account["long"]["cost"]) + 1000 * (account["short"]["cost"] - PRICE)
    total_value = 2000 * PRICE + 1000 * PRICE
    assert pnl == pytest.approx(2000.0)
    assert total_value == pytest.approx(36000.0)
    assert account["float_pnl_pct"] == pytest.approx(pnl / total_value * 100, abs=0.01)
    assert account["float_pnl_pct"] == pytest.approx(5.5556, abs=0.01), "手算表：5.5556%"

    # 「别把分母写成成本」（票面备注）：成本口径是 6.6667，与本值差 1.11 个点 —— 必须分得开
    cost_denominator = 2000 * ENTRY + 1000 * ENTRY
    assert abs(account["float_pnl_pct"] - pnl / cost_denominator * 100) > 1.0


def ramp_bars(n: int = 900, first_close: float = 10.0) -> list[Bar]:
    """每根比上一根高 0.1%：推一根现价就变，但 900 根也只涨到约 24.6 元（买得起）。

    （1% 那条斜率在第 900 根会到 7 位数，`span_days` 又随机落点 —— 全量车道里就会撞上
    「可用资金不足」，2026-12-03 的第一次 fast 车道红就是这么来的。）
    """
    out = []
    prev = first_close
    for date in _dates(n):
        close = round(prev * 1.001, 2)
        out.append(Bar(date, 0, round(prev * 1.0005, 2), close + 0.05,
                       round(prev * 0.9995, 2), close, 1000.0, prev, 1))
        prev = close
    return out


def test_pct_follows_the_price_while_the_position_is_held(tmp_path):
    """比例随现价走：推一根到更高的收盘，同一个仓位比例变大（不是开仓那一刻的快照）。"""
    ctx = api.KernelContext(root=tmp_path, resource_lib=FakeLib(ramp_bars()))
    open_session(ctx)
    price0 = api.snapshot(ctx)["session"]["bar"]["close"]
    submit(ctx, "buy", 1000, price0)
    assert account_of(ctx)["float_pnl_pct"] == pytest.approx(0.0, abs=0.01), "平价建仓 = 0%"

    bridge.dispatch(ctx, "replay.next", {})          # 下一根：收盘 +1%
    snap = api.snapshot(ctx)
    price1 = snap["session"]["bar"]["close"]
    account = snap["account"]
    assert price1 > price0
    assert account["long"]["cost"] == pytest.approx(price0)
    want = 1000 * (price1 - price0) / (1000 * price1) * 100
    assert account["float_pnl_pct"] == pytest.approx(want, abs=0.01)
    assert account["float_pnl_pct"] > 0


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

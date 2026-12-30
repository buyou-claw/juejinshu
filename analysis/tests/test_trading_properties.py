# -*- coding: utf-8 -*-
"""交易账本守恒、T+1 / 仓位四档、涨跌停档位与前复权连续性的确定性随机性质测试（ADR-0032）。

零外部依赖（固定种子 `random.Random`），每轮在 <1 s 内覆盖数百组随机多空序列与除权时间线。
"""
from __future__ import annotations

import random

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data import rights
from juejinshu.domain import trading

pytestmark = pytest.mark.domain


def test_accounting_conservation_across_200_random_multi_leg_sessions():
    """任意多空开平序列在任意市价下严格满足：
    cash + long.qty*M - short.qty*M == init_cash + sum(realized_pnl) + unrealized_pnl(M)。
    """
    rng = random.Random(20261230)
    for _trial in range(200):
        init_cash = round(rng.uniform(20_000.0, 1_000_000.0), 2)
        cash = init_cash
        rate = rng.choice([0.0, 0.0003, 0.001, 0.003, 0.005])
        long_leg = trading.Leg()
        short_leg = trading.Leg()
        realized = 0.0

        for step in range(25):
            price = round(rng.uniform(0.35, 450.0), 3)
            # 模拟换日解冻 T+1
            if step % 3 == 0:
                long_leg.today = 0
                short_leg.today = 0
            side = rng.choice(trading.SIDES)
            if side == "buy":
                max_q = trading.max_open_qty(cash, price, rate=rate)
                if max_q < trading.LOT_DEFAULT:
                    continue
                qty = rng.randrange(trading.LOT_DEFAULT, max_q + 1, trading.LOT_DEFAULT)
                leg = long_leg
            elif side == "short":
                max_q = trading.max_open_qty(max(cash, 10_000.0), price, rate=rate)
                if max_q < trading.LOT_DEFAULT:
                    continue
                qty = min(max_q, trading.LOT_DEFAULT * rng.randint(1, 5))
                leg = short_leg
            elif side == "sell":
                avail = trading.sellable(long_leg.qty, long_leg.today, allow_t0=False)
                if avail < trading.LOT_DEFAULT:
                    continue
                qty = rng.randrange(trading.LOT_DEFAULT, avail + 1, trading.LOT_DEFAULT)
                leg = long_leg
            else:
                avail = trading.sellable(short_leg.qty, short_leg.today, allow_t0=False)
                if avail < trading.LOT_DEFAULT:
                    continue
                qty = rng.randrange(trading.LOT_DEFAULT, avail + 1, trading.LOT_DEFAULT)
                leg = short_leg

            validated = trading.validate_order(
                side, qty, price, rate=rate, cash=cash,
                long=long_leg, short=short_leg,
                allow_short=True, allow_t0=False, price_limit=False,
            )
            assert validated["qty"] == qty
            fill = trading.apply_fill(leg, cash, side, qty, price, rate=rate, code="sh600000")
            cash = fill["cash_after"]
            if fill["pnl"] is not None:
                realized += float(fill["pnl"])

            mark = round(rng.uniform(0.35, 450.0), 3)
            unreal_long = long_leg.qty * (mark - long_leg.cost) if long_leg.qty else 0.0
            unreal_short = short_leg.qty * (short_leg.cost - mark) if short_leg.qty else 0.0
            equity = cash + long_leg.qty * mark - short_leg.qty * mark
            expected = init_cash + realized + unreal_long + unreal_short
            assert equity == pytest.approx(expected, abs=1e-4)

            if long_leg.qty == 0:
                assert long_leg.cost == 0.0 and long_leg.today == 0 and long_leg.code == ""
            if short_leg.qty == 0:
                assert short_leg.cost == 0.0 and short_leg.today == 0 and short_leg.code == ""


def test_max_open_qty_and_position_plan_and_t1_invariants_300_trials():
    """验证整手可买上限的紧致性、仓位四档零负数与 T+1 冻结守恒。"""
    rng = random.Random(20261231)
    for _ in range(300):
        cash = round(rng.uniform(0.0, 300_000.0), 2)
        price = round(rng.uniform(0.20, 600.0), 3)
        rate = rng.choice([0.0, 0.0005, 0.003])
        lot = rng.choice([100, 200])

        q = trading.max_open_qty(cash, price, rate=rate, lot=lot)
        assert q >= 0 and q % lot == 0
        assert q * price * (1.0 + rate) <= cash + 1e-9
        assert (q + lot) * price * (1.0 + rate) > cash - 1e-9

        qty_total = rng.randint(0, 20) * lot
        today = rng.randint(0, qty_total // lot) * lot if qty_total else 0
        for allow_t0 in (False, True):
            s = trading.sellable(qty_total, today, allow_t0=allow_t0)
            f = trading.frozen(qty_total, today, allow_t0=allow_t0)
            assert s + f == qty_total
            assert 0 <= s <= qty_total
            if allow_t0:
                assert f == 0

        acc = {
            "cash": cash,
            "fee_rate": rate,
            "long": {"qty": qty_total, "frozen": today},
            "short": {"qty": qty_total, "frozen": today},
        }
        for side in trading.SIDES:
            for frac in (0.25, 0.5, 0.75, 1.0):
                plan = trading.position_plan(acc, price, side, frac, lot=lot)
                assert plan["qty"] >= 0 and plan["qty"] % lot == 0
                if plan["qty"] == 0:
                    assert plan["reason"] and isinstance(plan["reason"], str)
                elif side in trading.OPENING_SIDES:
                    assert plan["qty"] * price * (1.0 + rate) <= cash * frac + 1e-6
                else:
                    assert plan["qty"] <= max(0, qty_total - today)

        # T+1 冻结拦截与强平绕过
        if today >= lot:
            leg = trading.Leg(qty=today, cost=price, today=today, code="sh600000")
            with pytest.raises(KernelError) as exc:
                trading.validate_order("sell", lot, price, long=leg, allow_t0=False, price_limit=False)
            assert exc.value.code == "ORDER_REJECTED"
            ok = trading.validate_order("sell", lot, price, long=leg, allow_t0=False,
                                        price_limit=False, force=True)
            assert ok["qty"] == lot


def test_price_limit_boards_and_historical_st_relaxation():
    """板块档位、历史非 ST 5% 档位放宽及平仓免涨跌停拦截。"""
    assert trading.limit_pct_for("sh600000", "浦发银行") == 0.10
    assert trading.limit_pct_for("sh600234", "ST山水") == 0.05
    assert trading.limit_pct_for("sz300001", "*ST特锐德") == 0.20
    assert trading.limit_pct_for("sh688001", "ST华兴") == 0.20
    assert trading.limit_pct_for("bj920001", "北证标的") == 0.30

    rng = random.Random(20261232)
    for _ in range(200):
        prev = round(rng.uniform(2.0, 200.0), 2)
        # 超过 5% 档位的真实历史波动（如 -7%）必须放宽到 10%
        move = rng.uniform(0.06, 0.095) * rng.choice([-1, 1])
        close = round(prev * (1.0 + move), 2)
        assert trading.limit_pct_for_bar(0.05, prev, close) == 0.10
        # 10%/20%/30% 板块档位绝不被单根 K 线收紧
        for base_tier in (0.10, 0.20, 0.30):
            assert trading.limit_pct_for_bar(base_tier, prev, round(prev * 1.01, 2)) == base_tier

        # 平仓即使碰涨跌停也不受限
        up, down = trading.limit_prices(prev, 0.10)
        long_leg = trading.Leg(qty=100, cost=prev, today=0)
        short_leg = trading.Leg(qty=100, cost=prev, today=0)
        assert trading.validate_order("sell", 100, down, long=long_leg,
                                      prev_close=prev, limit_pct=0.10)["qty"] == 100
        assert trading.validate_order("cover", 100, up, short=short_leg, allow_short=True,
                                      prev_close=prev, limit_pct=0.10)["qty"] == 100


def test_ex_rights_qfq_continuity_and_structural_conservation_200_trials():
    """前复权因子跨除权日严格连续、base_date 及以后恒 1.0、未来事件不污染历史且账目守恒。"""
    rng = random.Random(20261233)
    base_days = [20200102 + i for i in range(0, 28)] + [20210104 + i for i in range(0, 25)] + [
        20220104 + i for i in range(0, 25)] + [20230104 + i for i in range(0, 25)]

    for _ in range(200):
        # 构造连续未复权收盘价序列与随机 1..4 次除权除息
        event_indices = sorted(rng.sample(range(5, len(base_days) - 6), rng.randint(1, 4)))
        # 确保相邻事件之间至少隔 2 个交易日
        filtered = []
        for idx in event_indices:
            if not filtered or idx - filtered[-1] >= 3:
                filtered.append(idx)
        event_indices = filtered

        closes: dict[int, float] = {}
        recs: list[rights.RightsRecord] = []
        price = round(rng.uniform(15.0, 200.0), 2)
        event_map: dict[int, rights.RightsRecord] = {}
        for pos, day in enumerate(base_days):
            if pos in event_indices:
                song = rng.choice([0, 2000, 5000, 10000])
                div = rng.choice([0, 1000, 5000, 25000])
                if song == 0 and div == 0:
                    div = 2000
                # 确保派息小于前收的 40%，保持参考价为正
                if div / 10000.0 >= price * 0.4:
                    div = int(price * 0.1 * 10000)
                rec = rights.RightsRecord(date=day, song=song, pei_r=0, pei_p=0, div=div)
                ref = rights.ref_price(price, rec)
                price = round(ref * rng.uniform(0.97, 1.03), 4)
                recs.append(rec)
                event_map[day] = rec
            else:
                price = max(1.0, round(price * rng.uniform(0.97, 1.03), 4))
            closes[day] = price

        # 额外加入 1 条全 0 占位记录与 1 条在 base_date 之后的未来除权
        base_date = base_days[-5]
        future_day = base_days[-2]
        future_rec = rights.RightsRecord(date=future_day, song=5000, pei_r=0, pei_p=0, div=1000)
        prev_fut = closes[base_days[-3]]
        closes[future_day] = round(rights.ref_price(prev_fut, future_rec), 4)
        all_recs = recs + [rights.RightsRecord(20200105, 0, 0, 0, 0), future_rec]

        plan = rights.select_events(all_recs, base_days, closes)
        row = rights.factor_row("sh600519", plan, base_date=base_date)

        # 1) 结构守恒：断点数 + 丢弃总数 == 非占位记录数
        assert len(row.points) + row.drops.total == plan.live
        assert row.drops.after_base >= 1

        # 2) base_date 及以后因子恒为 1.0
        for d in base_days:
            if d >= base_date:
                assert row.factor(d) == 1.0

        # 3) 每个保留除权日跨日零人工跳空：prev_close * f(prev) == ref * f(ex_day)
        for ev in plan.kept:
            if ev.date > base_date:
                continue
            idx = base_days.index(ev.date)
            prev_day = base_days[idx - 1]
            lhs = row.apply(prev_day, ev.prev_close)
            rhs = row.apply(ev.date, ev.ref)
            assert lhs == pytest.approx(rhs, rel=1e-9)

        # 4) 市场隔离：上证指数 sh000001 永不命中深市 sz000001
        idx_obj = rights.RightsIndex(path="mem", size=0, order=(1,), spans={1: (0, 1)}, slots=1)
        assert idx_obj.span("sz000001") == (0, 1)
        assert idx_obj.span("sh000001") is None

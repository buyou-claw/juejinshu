# -*- coding: utf-8 -*-
"""训练池按分钟完整性过滤（票 03；`adr/0013`、`docs/08` §3、`docs/04` §1）。

口径（独立于实现，来自 ADR）：
「分钟完整」= `minute_range.last >= 最新交易日`；池子 = `stocks.json` 去掉
`pool_filter` 排除的市场，**再**按分钟完整性过滤 —— 两个口径叠加，互不替代。

本文件先用**假资源库**（`stocks()` / `minute_ranges()` / `daily_ranges()` /
`calendar_values()` 四个方法）钉形状与原因分类，再拿真资源库跑 20 局开局。
"""
from __future__ import annotations

import random
import sys

import pytest

from juejinshu.domain import blind, pool

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.domain

LATEST = 20260227          # 资源库 `calendar.json` / `coverage.trade_day` 的末日（2026-02-27）
SPAN = 313                 # docs/04 §1：默认跨度（交易日）


# ---------------------------------------------------------------- 假资源库

class PoolLib:
    """池子口径的入参面：只 `stocks()` / `minute_ranges()` / `daily_ranges()` /
    `calendar_values()`，不给它加别的职责（`blind.pick` 另要 `daily_bars()`）。"""

    def __init__(self, rows, minute=None, daily=None, trade_days=(20000104, LATEST),
                 bars=None):
        self._rows = [dict(row) for row in rows]
        self._minute = dict(minute) if minute is not None else None
        self._daily = dict(daily or {})
        self._trade_days = list(trade_days)
        self._bars = dict(bars or {})

    def stocks(self):
        return [dict(row) for row in self._rows]

    def minute_ranges(self):
        return dict(self._minute or {})

    def daily_ranges(self):
        return dict(self._daily)

    def calendar_values(self):
        return list(self._trade_days)

    def daily_bars(self, code):
        return list(self._bars.get(code, []))


def rows(*codes):
    return [{"code": code, "name": code, "market": code[:2]} for code in codes]


# ---------------------------------------------------------------- 代码清单

def test_pool_drops_codes_whose_minute_ends_before_the_latest_trade_day():
    """分钟末日早于最新交易日 → 不进池子；完整票一支不少。"""
    lib = PoolLib(rows("sh600000", "sh600004"),
                  minute={"sh600000": (20000104, 20011231),
                          "sh600004": (20030428, LATEST)})
    assert pool.codes(lib) == ["sh600004"]


def test_pool_keeps_the_last_bar_day_equal_to_the_latest_trade_day():
    """判据是 `>=`：末日正好等于最新交易日的票必须留下。"""
    lib = PoolLib(rows("sh600004"), minute={"sh600004": (20030428, LATEST)})
    assert pool.codes(lib) == ["sh600004"]


def test_minute_gate_stacks_on_top_of_pool_filter():
    """`pool_filter="all"` 只放开市场那一刀，分钟完整性照样过滤（叠加口径）。"""
    lib = PoolLib(rows("sh600000", "sz150008"),
                  minute={"sh600000": (20000104, 20011231),
                          "sz150008": (20060104, LATEST)})
    assert pool.codes(lib, "all") == ["sz150008"]
    # `stock` 那一刀仍排除基金代码段（另一口径，没被分钟过滤顶掉）
    lib2 = PoolLib(rows("sh600000", "sz150008"),
                   minute={"sh600000": (20000104, LATEST),
                           "sz150008": (20060104, LATEST)})
    assert pool.codes(lib2, "stock") == ["sh600000"]


def test_pool_code_without_minute_row_is_excluded():
    """`coverage.db` 里查不到的票 = 没有分钟数据，不进池子。"""
    lib = PoolLib(rows("sh600000", "sh600004"), minute={"sh600004": (20030428, LATEST)})
    assert pool.codes(lib) == ["sh600004"]


def test_resource_without_minute_interface_keeps_the_old_behaviour():
    """假资源库（只有 `stocks()`）没有分钟接口 → 不做分钟过滤，保持既有语义。"""
    class Bare:
        def stocks(self):
            return rows("sh600000", "sz150008")

    assert blind.pool_codes(Bare(), "all") == ["sh600000", "sz150008"]


def test_minute_filter_never_empties_the_pool():
    """全都不完整时退回「市场过滤后的池子」——宁可练，不要「没有可训练的股票」。"""
    lib = PoolLib(rows("sh600000"), minute={"sh600000": (20000104, 20011231)})
    assert pool.codes(lib) == ["sh600000"]


# ---------------------------------------------------------------- pool.json

def test_pool_json_records_codes_excluded_and_the_latest_trade_day():
    """`docs/08` §3 的字段名逐字照抄：built_at / latest_trade_day / codes / excluded。"""
    lib = PoolLib(rows("sh600000", "sh600004"),
                  minute={"sh600000": (20000104, 20011231),
                          "sh600004": (20030428, LATEST)},
                  daily={"sh600000": (20000104, 20011231),
                         "sh600004": (20030428, LATEST)})
    payload = pool.build_pool(lib)
    assert set(payload) == {"built_at", "latest_trade_day", "codes", "excluded"}
    assert payload["latest_trade_day"] == LATEST
    assert payload["codes"] == [{"code": "sh600004", "name": "sh600004",
                                 "minute": [20030428, LATEST],
                                 "daily": [20030428, LATEST]}]
    assert payload["excluded"] == [{"code": "sh600000", "reason": "minute_ends_2001"}]


def test_every_excluded_code_carries_a_reason_from_the_known_taxonomy():
    """被排除的每一条都有 `reason`，且只出现三种原因（+ 市场过滤那一种）。"""
    lib = PoolLib(
        rows("sh600000", "sh600004", "sz000002", "sh600009"),
        minute={"sh600000": (20000104, 20011231),      # 2001 就停了
                "sh600004": (20030428, LATEST),         # 完整
                "sz000002": (20000104, 20120629)},      # 中途断
        daily={})
    payload = pool.build_pool(lib)
    reasons = {row["code"]: row["reason"] for row in payload["excluded"]}
    assert reasons == {"sh600000": "minute_ends_2001",
                       "sz000002": "minute_truncated",
                       "sh600009": "minute_missing"}
    assert [row["code"] for row in payload["codes"]] == ["sh600004"]


def test_codes_and_excluded_together_cover_the_whole_stocks_json():
    """池子 + 排除名单 = `stocks.json` 的每一行，一只都不许悄悄消失。"""
    lib = PoolLib(rows("sh600000", "sh600004", "sz150008"),
                  minute={"sh600000": (20000104, 20011231),
                          "sh600004": (20030428, LATEST),
                          "sz150008": (20060104, LATEST)})
    payload = pool.build_pool(lib)
    seen = [row["code"] for row in payload["codes"]]
    seen += [row["code"] for row in payload["excluded"]]
    assert sorted(seen) == ["sh600000", "sh600004", "sz150008"]


def test_build_pool_is_deterministic_for_the_same_library():
    """同一版库生成两次字节一致（幂等）：`built_at` 取资源库的构建时间，不取当下时刻。"""
    lib = PoolLib(rows("sh600000", "sh600004"),
                  minute={"sh600000": (20000104, 20011231),
                          "sh600004": (20030428, LATEST)})
    lib.meta = lambda: {"built_at": "2026-11-25T20:52:36"}
    assert pool.build_pool(lib) == pool.build_pool(lib)


# ---------------------------------------------------------------- 真库 20 局

@requires_lib
def test_twenty_random_opens_never_land_on_incomplete_minutes():
    """票面判据：连续开 20 局，没有一只票的分钟末日早于最新交易日。"""
    from juejinshu.data.resource import ResourceLibrary

    lib = ResourceLibrary(LIB_PATH)
    latest = pool.latest_trade_day(lib)
    assert latest is not None
    minutes = lib.minute_ranges()
    for seed in range(20):
        got = blind.pick(lib, SPAN, random.Random(seed))
        last = (minutes.get(got.symbol) or (None, None))[1]
        assert last is not None, f"seed={seed} 抽到 {got.symbol}，它没有分钟数据"
        assert last >= latest, f"seed={seed} 抽到 {got.symbol}，分钟止于 {last} < {latest}"


@requires_lib
def test_real_pool_matches_pool_json_after_the_generator_ran():
    """`pool.json` 是生成物：它在场时，内容必须等于代码现算的池子（不漂移）。"""
    import json

    from juejinshu.core import paths
    from juejinshu.data.resource import ResourceLibrary

    path = paths.pool_path()
    if not path.is_file():
        pytest.skip("pool.json 还没生成（先跑 python tools\\pool_build.py）")
    lib = ResourceLibrary(LIB_PATH)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert [row["code"] for row in payload["codes"]] == pool.codes(lib)
    assert payload["latest_trade_day"] == pool.latest_trade_day(lib)
    assert len(payload["codes"]) == len(pool.codes(lib))


@requires_lib
def test_pushing_a_pool_code_minute_end_earlier_makes_it_unpickable(monkeypatch):
    """票面判据：把池里某只票的分钟末日改早（**只改内存快照，不动真库**）→ 抽票抽不到它。

    收窄到两只票再抽，是为了让「抽不到」只能由过滤解释：同一套抽签在对照里两只都能抽到。
    """
    from juejinshu.data.resource import ResourceLibrary

    lib = ResourceLibrary(LIB_PATH)
    victim, keep = pool.codes(lib)[:2]
    minutes = lib.minute_ranges()
    patched = dict(minutes)
    patched[victim] = (minutes[victim][0], 20011231)          # 止于 2001 = 被排除的那一类
    narrow = [{"code": code, "name": code, "market": code[:2]} for code in (victim, keep)]
    monkeypatch.setattr(lib, "minute_ranges", lambda: dict(patched))
    monkeypatch.setattr(lib, "stocks", lambda: [dict(row) for row in narrow])

    assert pool.codes(lib) == [keep], "被改早的那只必须掉出池子"
    for seed in range(20):
        got = blind.pick(lib, SPAN, random.Random(seed))
        assert got.symbol == keep, f"seed={seed} 抽到了 {got.symbol}（分钟只到 2001）"

    class NoMinute:                     # 对照组：同一套抽签，不做分钟过滤
        def stocks(self):
            return [dict(row) for row in narrow]

        def daily_bars(self, code):
            return lib.daily_bars(code)

    seen = {blind.pick(NoMinute(), SPAN, random.Random(seed)).symbol for seed in range(20)}
    assert seen == {victim, keep}, "对照里两只都抽得到，所以上面的「只抽到 keep」是过滤的功劳"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

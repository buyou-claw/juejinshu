# -*- coding: utf-8 -*-
"""票 04 · 双盲随机选票选段（`docs/04` §8 的口径在这里被钉住）。

判据（票面）：「连续 100 次随机开局都能取到数据，不出现"进场才发现没数据"」。

口径来源（独立于实现）：`docs/04` §8 ——
`warmup=121`（起点左侧至少 121 根上下文）、`need = max(60, span//2)`、抽 32 次、
不够取剩余最多；假名 `GP########`；起点下限 `max(warmup+1, 1)`。

本文件用**假资源库**（只有 `stocks()` / `daily_bars()` 两个方法，见 `blind.pick`
的唯一入参面）断言选段的形状，再拿真资源库跑 100 次开局。
"""
from __future__ import annotations

import random
import sys
import time

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.domain import blind

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.domain

WARMUP = 121          # docs/04 §8：起点左侧至少 121 根
DRAWS = 32            # docs/04 §8：抽 32 次
SPAN = 313            # docs/04 §1：默认跨度（交易日）


# ---------------------------------------------------------------- 假资源库

def bars_of(n: int, start_date: int = 20000104, daily_days: int = 1) -> list[Bar]:
    """造 n 根连续日线（`daily_days` 可模拟周/月线的多日覆盖）。"""
    out = []
    date = start_date
    for i in range(n):
        price = 10.0 + i * 0.01
        out.append(Bar(date, 0, price, price + 0.1, price - 0.1, price, 1000.0,
                       9.99 + i * 0.01, daily_days))
        # 日期只需保持升序（选段只用 trading_days 与长度）
        date = _next_day(date)
    return out


def _next_day(date: int) -> int:
    import datetime

    day = datetime.date(date // 10000, (date // 100) % 100, date % 100)
    day += datetime.timedelta(days=1)
    return day.year * 10000 + day.month * 100 + day.day


class FakeLib:
    """`blind.pick` 的入参面：`stocks()` + `daily_bars(code)`（别给它加别的职责）。"""

    def __init__(self, bars_by_code: dict[str, list[Bar]]) -> None:
        self._bars = bars_by_code

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": code, "name": code, "market": ""} for code in self._bars]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars.get(code, []))


# ---------------------------------------------------------------- 常量与假名

def test_mask_literals_follow_docs_04():
    """双盲字面量逐字照 `docs/04` §8（界面/CSV 都按它比对）。"""
    assert blind.MASK_CODE == "隐藏"
    assert blind.MASK_DATE == "日期已隐藏"
    assert blind.MASK_NOTE == "已隐藏"
    assert blind.ORIGIN_TICK == "T"


def test_alias_is_gp_plus_eight_digits():
    label = blind.new_alias()
    assert label.startswith("GP")
    assert len(label) == 10 and label[2:].isdigit()
    assert label == "GP" + label[2:]


def test_alias_is_reproducible_with_rng_and_never_repeats():
    a = blind.new_alias(rng=random.Random(7))
    b = blind.new_alias(rng=random.Random(7))
    assert a == b
    used = [blind.new_alias(rng=random.Random(3)) for _ in range(5)]
    fresh = blind.new_alias(used=used, rng=random.Random(3))
    assert fresh not in used


# ---------------------------------------------------------------- 起点下限

def test_start_index_keeps_warmup_context_on_the_left():
    """`warmup=121`：起点左侧至少 121 根上下文（`low = max(warmup+1,1)`）。"""
    bars = bars_of(2000)
    low, high = blind.window_start_range(bars, SPAN)
    assert low == WARMUP + 1
    assert low >= WARMUP                       # 左侧至少 121 根
    idx = blind.pick_start_index(bars, SPAN, random.Random(1))
    assert low <= idx <= high


def test_window_stop_index_counts_trading_days_not_roots():
    """`span_days` 是交易日：周/月线一根盖多天时终点靠 `trading_days` 累加。"""
    weekly = bars_of(400, daily_days=5)        # 每根盖 5 个交易日
    start = 130
    stop = blind.window_stop_index(weekly, start, 313)
    covered = sum(max(1, b.trading_days) for b in weekly[start:stop + 1])
    assert covered >= 313
    assert covered - max(1, weekly[stop].trading_days) < 313   # 首次 >= span 的那根
    # 日线：313 个交易日 = 313 根
    daily = bars_of(2000)
    assert blind.window_stop_index(daily, start, 313) == start + 312


def test_window_stop_index_span_zero_means_to_the_end_and_short_data_stops_at_end():
    daily = bars_of(500)
    assert blind.window_stop_index(daily, 200, 0) == len(daily) - 1
    # 库比跨度短：停在末根，不是错误
    assert blind.window_stop_index(daily, 200, 313) == len(daily) - 1
    assert blind.window_stop_index([], 0, 313) == 0


# ---------------------------------------------------------------- 选段

def test_pick_returns_symbol_alias_and_a_window_that_fits_the_span():
    lib = FakeLib({"sh600000": bars_of(3000), "sz000001": bars_of(3000)})
    got = blind.pick(lib, SPAN, random.Random(11))
    assert got.symbol in ("sh600000", "sz000001")
    assert got.label.startswith("GP") and got.label[2:].isdigit()
    assert got.start_index >= WARMUP
    assert got.total == 3000
    assert got.stop_index == got.start_index + SPAN - 1        # 窗口放得下 span 天
    assert got.window_days == SPAN


def test_pick_skips_symbols_that_cannot_host_the_span():
    """次新股（根数不够）直接跳过 —— 「不出现进场才发现没数据」。"""
    lib = FakeLib({
        "sz300999": bars_of(50),        # 连 warmup 都不够
        "sz300998": bars_of(300),       # 有 warmup，但装不下 313 天
        "sh600000": bars_of(2000),
    })
    seen = []
    for seed in range(20):
        got = blind.pick(lib, SPAN, random.Random(seed))
        seen.append(got.symbol)
        assert got.symbol == "sh600000"
    assert set(seen) == {"sh600000"}


def test_pick_raises_data_not_ready_when_nothing_fits():
    lib = FakeLib({"sz300999": bars_of(50), "sz300998": bars_of(200)})
    with pytest.raises(KernelError) as exc:
        blind.pick(lib, SPAN, random.Random(1))
    assert exc.value.code == "DATA_NOT_READY"
    assert "数据" in exc.value.text


def test_pick_with_empty_pool_says_so():
    with pytest.raises(KernelError) as exc:
        blind.pick(FakeLib({}), SPAN, random.Random(1))
    assert exc.value.code == "DATA_NOT_READY"


def test_pick_unlimited_span_goes_to_the_end_of_that_symbol():
    lib = FakeLib({"sh600000": bars_of(2000)})
    got = blind.pick(lib, 0, random.Random(5))
    assert got.stop_index == got.total - 1
    assert got.window_days == got.total - got.start_index


def test_pick_is_reproducible_with_the_same_seed():
    lib = FakeLib({f"sh6{i:05d}": bars_of(2500) for i in range(5)})
    a = blind.pick(lib, SPAN, random.Random(2024))
    b = blind.pick(lib, SPAN, random.Random(2024))
    assert a == b


def test_pool_filter_drops_funds_when_asked():
    """`pool_filter="stock"` 只留个股（基金/ETF 代码段的 15x/5xx 排除），`all` 不过滤。"""
    lib = FakeLib({"sh600000": bars_of(2000), "sz150008": bars_of(2000),
                   "sh510050": bars_of(2000)})
    assert blind.pool_codes(lib, "stock") == ["sh600000"]
    assert sorted(blind.pool_codes(lib, "all")) == ["sh510050", "sh600000", "sz150008"]
    for seed in range(10):
        got = blind.pick(lib, SPAN, random.Random(seed), pool_filter="stock")
        assert got.symbol == "sh600000"


def test_pool_filter_never_empties_the_pool():
    """过滤把池子清空时退回全池（宁可练，不要「没有可训练的股票」）。"""
    lib = FakeLib({"sh510050": bars_of(2000)})
    assert blind.pool_codes(lib, "stock") == ["sh510050"]


def test_pick_rejects_a_span_larger_than_the_library_with_a_clear_error():
    lib = FakeLib({"sh600000": bars_of(1000)})
    with pytest.raises(KernelError) as exc:
        blind.pick(lib, 5000, random.Random(1))
    assert exc.value.code == "DATA_NOT_READY"


def test_small_span_returns_a_draw_and_uses_all_thirty_two():
    """`span < need` 时窗口恒短于 need（`min(span, avail)` 封顶）→ 抽满 32 次后取一次抽到的起点。

    `docs/04` §8「抽 32 次，不够取剩余最多」在这里的可观察部分是：真的抽满 32 次、
    返回的确实是抽到过的那个下标。
    """
    bars = bars_of(2000)
    low, high = blind.window_start_range(bars, 10)
    seen = []

    class FixedRng:
        def randint(self, a, b):
            seen.append((a, b))
            return high if len(seen) % 2 else low      # high, low, high, low …

    idx = blind.pick_start_index(bars, 10, FixedRng())
    assert len(seen) == 32, "span 10 → 窗口 10 根恒短于 need=60，必须抽满"
    assert {a for a, _b in seen} == {low} and {b for _a, b in seen} == {high}
    assert idx in (low, high)
    assert max(60, 10 // 2) > 10, "need 下限 60 就是这条分支存在的原因"


def test_when_nothing_reaches_need_the_longest_remaining_wins():
    """`span<=0` 时剩余不被封顶，所以「取剩余最多」可观察：剩得最长的那个被选中。"""
    bars = bars_of(300)                             # 末段：从 240 起只剩 60 根
    low, high = blind.window_start_range(bars, 0)
    assert (low, high) == (122, 299)

    class TailRng:
        """只在尾段抽：299（剩 0 根）与 250（剩 49 根），都不够 need=60。"""

        def __init__(self):
            self.values = [299, 250]
            self.n = 0

        def randint(self, a, b):
            value = self.values[self.n % len(self.values)]
            self.n += 1
            return value

    idx = blind.pick_start_index(bars, 0, TailRng())
    assert idx == 250, "剩 49 根 > 剩 1 根 → 取剩余最多的那次"


# ---------------------------------------------------------------- 真库 100 次

@requires_lib
def test_one_hundred_random_opens_all_get_data():
    """票面判据：连续 100 次随机开局都能取到数据，且窗口根数 ≥ need。"""
    from juejinshu.data.resource import ResourceLibrary

    lib = ResourceLibrary(LIB_PATH)
    rng = random.Random(20260101)
    need = max(60, SPAN // 2)
    started = time.perf_counter()
    windows: list[int] = []
    aliases: set[str] = set()
    for i in range(100):
        got = blind.pick(lib, SPAN, rng)
        assert got.symbol, i
        assert got.label.startswith("GP"), i
        aliases.add(got.label)
        bars = lib.daily_bars(got.symbol)
        window = bars[got.start_index:got.stop_index + 1]
        assert window, f"第 {i} 次开局没有 bars"
        assert len(window) >= need, f"第 {i} 次开局只有 {len(window)} 根（need={need}）"
        assert len(window) == SPAN, f"第 {i} 次开局窗口 {len(window)} 根（跨度 {SPAN} 天）"
        windows.append(len(window))
    elapsed = time.perf_counter() - started
    assert len(aliases) == 100, "假名必须每次开局重新生成（不落盘、不复用）"
    print("[blind] 100 次开局 {:.0f} ms（{:.1f} ms/次），窗口最少 {} 根 / 最多 {} 根"
          .format(elapsed * 1000, elapsed * 10, min(windows), max(windows)),
          file=sys.stderr)
    assert elapsed < 20.0


@requires_lib
def test_real_pick_start_never_looks_before_the_warmup():
    """真库上再确认一次左侧上下文（`docs/04` §8 的 warmup）。"""
    from juejinshu.data.resource import ResourceLibrary

    lib = ResourceLibrary(LIB_PATH)
    for seed in range(10):
        got = blind.pick(lib, SPAN, random.Random(seed))
        assert got.start_index >= WARMUP, f"seed={seed} 起点 {got.start_index}"
        assert got.start_index + SPAN - 1 == got.stop_index


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

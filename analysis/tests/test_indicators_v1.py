# -*- coding: utf-8 -*-
"""票 08 · 29 个指标与 v1 现算逐点对照（黄金对照，`docs/04` §5）。

机制照 `v1_golden.py`：**不抄 v1 的代码**，只把 v1 的 `yifei_clone.indicators` import 进来
现算一遍，再跟 v2 的 `domain/indicators.compute()` 比。

为什么能直接喂同一份 `Bar`：v1 的 `_arr()` 用 `operator.attrgetter("close")` 之类取值，
而 v2 的 `data.pack.Bar` 与 v1 的 `Bar` 字段名一致（date/time/open/high/low/close/volume），
所以两边拿到的是**同一批对象**，口径差异不会被数据差异掩盖。

对照口径（票面判据 3）：

* 线条名、长度、**None 的位置**逐项相同（前导 null 也算口径）；
* 首值 / 中点 / 末值三个抽样点 `abs(a-b) <= 1e-6`；
* 全序列同样在 1e-6 内（抽样点之外的漂移也抓得住）。

没装 v1 仓库或没资源库的机器上整组跳过（`requires_v1` / `requires_lib`）。
"""
from __future__ import annotations

import math
import sys
from functools import lru_cache

import pytest

from juejinshu.domain import indicators

from sample_bars import daily
from v1_golden import LIB_PATH, V1_ROOT, requires_lib, requires_v1

pytestmark = pytest.mark.domain

TOL = 1e-6


@lru_cache(maxsize=1)
def v1_indicators():
    """v1 的 `yifei_clone.indicators`（进程内只 import 一次；只读）。"""
    assert V1_ROOT is not None
    root = str(V1_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    from yifei_clone import indicators as v1_ind  # noqa: PLC0415 — 延迟 import

    return v1_ind


def v1_compute(key: str, bars, params: dict | None = None) -> dict[str, list]:
    """用 v1 现算一个指标（params 是 v1 的参数名 → 值）。"""
    got = v1_indicators().compute(key, list(bars), params or {})
    return {name: list(values) for name, values in got.items()}


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is b
    if not (math.isfinite(a) and math.isfinite(b)):
        return math.isnan(a) is math.isnan(b)
    return abs(a - b) <= TOL


def assert_same_series(key: str, name: str, got: list, want: list) -> None:
    assert len(got) == len(want), f"{key}.{name} 长度 {len(got)} != v1 {len(want)}"
    for i, (a, b) in enumerate(zip(got, want)):
        if not _close(a, b):
            raise AssertionError(f"{key}.{name}[{i}]：v2={a!r} v1={b!r}")


BARS = daily(320)


@pytest.mark.parametrize("key", list(indicators.ALL_KEYS))
@requires_v1
def test_every_indicator_matches_v1_at_three_sample_points(key):
    """首值 / 中点 / 末值三个点与 v1 现算一致（容差 1e-6）。"""
    got = indicators.compute(key, BARS)["series"]
    want = v1_compute(key, BARS)
    assert set(got) == set(want), (key, set(got) ^ set(want))
    n = len(BARS)
    for name, v1_values in want.items():
        mine = got[name]
        assert len(mine) == n == len(v1_values), (key, name)
        for index in (0, n // 2, n - 1):
            assert _close(mine[index], v1_values[index]), (
                f"{key}.{name}[{index}]：v2={mine[index]!r} v1={v1_values[index]!r}")


@pytest.mark.parametrize("key", list(indicators.ALL_KEYS))
@requires_v1
def test_every_indicator_matches_v1_over_the_whole_series(key):
    """全序列（含 None 的位置）都在 1e-6 内 —— 只有抽样点会漏掉局部漂移。"""
    got = indicators.compute(key, BARS)["series"]
    want = v1_compute(key, BARS)
    for name, v1_values in want.items():
        assert_same_series(key, name, got[name], v1_values)


@pytest.mark.parametrize("key,params", [
    ("MA", {"N": 3, "N2": 7, "N3": 13, "N4": 21, "N5": 34, "N6": 55}),
    ("MACD", {"SHORT": 6, "LONG": 13, "M": 5}),
    ("KDJ", {"N": 5, "M1": 2, "M2": 2}),
    ("BOLL", {"N": 10, "P": 3}),
    ("SAR", {"N": 3, "STEP": 5, "MAX": 50}),
    ("DMI", {"N": 7, "M": 3}),
    ("DPO", {"N": 10, "M": 4}),
    ("KTN", {"N": 9, "P": 3}),
])
@requires_v1
def test_non_default_params_also_match_v1(key, params):
    """参数可改且算得对：换一组非默认参数再和 v1 对一遍。"""
    got = indicators.compute(key, BARS, params)["series"]
    want = v1_compute(key, BARS, params)
    for name, v1_values in want.items():
        assert_same_series(key, name, got[name], v1_values)


@requires_v1
def test_all_indicators_match_v1_on_weekly_bars():
    """周线周期下指标照样同源：把日线聚合再喂两边（08 的周期与指标是同一份数据）。"""
    from juejinshu.domain import periods

    weeks = periods.aggregate(BARS, "1w")
    assert len(weeks) > 60
    for key in indicators.ALL_KEYS:
        got = indicators.compute(key, weeks)["series"]
        want = v1_compute(key, weeks)
        for name, v1_values in want.items():
            assert_same_series(key, name, got[name], v1_values)


@pytest.mark.parametrize("key", list(indicators.ALL_KEYS))
@requires_v1
@requires_lib
def test_every_indicator_matches_v1_on_real_daily_bars(key):
    """真库抽样：sh600000 的末 400 根日线，与 v1 现算逐点对齐。"""
    from juejinshu.data import resource

    lib = resource.ResourceLibrary(LIB_PATH)
    bars = lib.daily_bars("sh600000")[-400:]
    assert len(bars) == 400
    got = indicators.compute(key, bars)["series"]
    want = v1_compute(key, bars)
    for name, v1_values in want.items():
        assert_same_series(key, name, got[name], v1_values)
    sample = got[sorted(got)[0]][-1]
    print(f"[indicators] {key} 末值 {sample!r}", file=sys.stderr)

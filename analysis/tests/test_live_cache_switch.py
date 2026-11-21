# -*- coding: utf-8 -*-
"""评审 N7：换资源库后，周期图缓存不许把旧库的 bars 端上来。

缓存 key 里带 `id(pack)`，而缓存不持有 pack —— 旧 pack 被回收后新 pack 可能占到同一地址，
于是「同一代码、同一周期、同一日期区间」就会命中旧库的那张图。修法是在 `_pack()` 重建时
把缓存一并扔掉。

**注意口径**：换库不影响**正在跑**的这一局（`docs/02` §6「设置里的值是下一局的默认参数」），
所以用例的顺序是「跑一局 → 放弃 → 换库 → 再开一局」，新一局必须来自新库。
"""
from __future__ import annotations

import sys

import pytest

from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from settle_helpers import FakeLib, flat_bars

sys.stdout.reconfigure(encoding="utf-8")


def _lib_with_price(price: float) -> FakeLib:
    return FakeLib(flat_bars(n=420, price=price))


def _start(ctx, span_days: int = 40) -> None:
    bridge.dispatch(ctx, "train.start",
                    {"cash": 100000, "span_days": span_days, "random_pick": True})


def _last_close(ctx) -> float:
    return float(api.snapshot(ctx)["chart"]["bars"][-1]["c"])


def test_switching_resource_library_refreshes_the_chart(tmp_path):
    ctx = api.KernelContext(root=tmp_path, resource_lib=_lib_with_price(10.0), seed=7)
    _start(ctx)
    assert _last_close(ctx) == pytest.approx(10.0)

    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    assert api.snapshot(ctx)["phase"] == "idle"

    # 换库：同一个 ctx，同一只票/周期/日期区间，只有价格不同
    ctx.resource = _lib_with_price(20.0)
    _start(ctx)
    assert _last_close(ctx) == pytest.approx(20.0), \
        "新一局还是旧库的价格（缓存 key 用了 id(pack) 但缓存不持有 pack —— 评审 N7）"

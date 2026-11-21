"""8 个周期与聚合（票 08 实现）：5/15/30/60/120 分、日、周、月。

15–120 分由 5 分钟聚合，周月由日线聚合（`adr/0004`）；不另存。
周期键就是界面 `data-id` 的后缀（`chart.period.<key>`），**别改名**。
"""
from __future__ import annotations

from typing import Any, Sequence

from . import not_implemented

PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")
MINUTE_PERIODS = PERIODS[:5]
PERIOD_LABELS = {
    "5m": "5分钟", "15m": "15分钟", "30m": "30分钟", "60m": "60分钟",
    "120m": "120分钟", "1d": "日线", "1w": "周线", "1M": "月线",
}
DEFAULT_PERIOD = "1d"


def is_minute(period: str) -> bool:
    return period in MINUTE_PERIODS


def aggregate(bars: Sequence[Any], period: str) -> list[Any]:
    """把 5 分钟 / 日线聚合成目标周期（票 08）。"""
    raise not_implemented("domain/periods.aggregate")

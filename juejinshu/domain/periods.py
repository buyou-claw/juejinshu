"""8 个周期与聚合（票 08 实现）：5/15/30/60/120 分、日、周、月。

v2 的周期键（`5m…1M`）就是界面 `data-id` 的后缀（`chart.period.<key>`），**别改名**；
v1 的键名（`M5…Month`）只在读 v1 存档/迁移时用，映射见 `V1_TO_V2`。

聚合口径（`docs/04` §4）：15–120 分由 5 分钟按时钟桶聚，周月由日线按 ISO 周 / 年月聚；
缺失 bar 不补；**训练中周/月最后一根只许用 `date <= 游标日` 的数据重采样**（双盲泄漏点）。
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

# v1 `engine.PERIODS`（读旧存档/旧配置时认它）
V1_PERIODS = ("M5", "M15", "M30", "M60", "M120", "Day", "Week", "Month")
V1_TO_V2 = dict(zip(V1_PERIODS, PERIODS))

# 分钟聚合的桶结束时刻（HHMM，docs/04 §4.1）
MINUTE_BUCKETS = {
    "15m": (945, 1000, 1015, 1030, 1045, 1100, 1115, 1130,
            1315, 1330, 1345, 1400, 1415, 1430, 1445, 1500),
    "30m": (1000, 1030, 1100, 1130, 1330, 1400, 1430, 1500),
    "60m": (1030, 1130, 1400, 1500),
    "120m": (1130, 1500),
}


def is_minute(period: str) -> bool:
    return period in MINUTE_PERIODS


def aggregate(bars: Sequence[Any], period: str) -> list[Any]:
    """把 5 分钟 / 日线聚合成目标周期（票 08）。"""
    raise not_implemented("domain/periods.aggregate")

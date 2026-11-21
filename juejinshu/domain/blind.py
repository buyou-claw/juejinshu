"""双盲选票选段（票 04 实现）：隐藏日期/名称、假名、可注入 seed。

`JJS_SEED` 固定时同一局可复现（门用）。随机起点必须落在该票真有 5 分钟数据的
交易日上（`resource_lib` 的 `minute_day` 判据），否则会选出空窗口。
"""
from __future__ import annotations

from typing import Any, Sequence

from . import not_implemented

ALIAS_MAP_LIMIT = 64  # 一局最多出现多少个假名


def pick_symbol(
    symbols: Sequence[Any], span_days: int = 313, seed: int | None = None
) -> dict[str, Any]:
    """随机挑一只票 + 起点，返回 `{symbol, label, start_index, span_days}`。"""
    raise not_implemented("domain/blind.pick_symbol")


def new_alias(used: Sequence[str] = ()) -> str:
    """生成一个没用过的假名（股票 A、股票 B…）。"""
    raise not_implemented("domain/blind.new_alias")

"""指标注册表（票 08 实现 29 个指标）：`REG[key] = {name, params, panel, compute}`。"""
from __future__ import annotations

from typing import Any, Sequence

from . import not_implemented

DEFAULT_MAIN = "MA"
DEFAULT_SUB = "MACD"

# 主图指标放主图（60%），副图指标放副图（VOL 13% / MACD 27%）
PANELS = ("main", "sub")

# 29 个指标的键由票 08 注册；这里给空表，界面在 REG 为空时显示「指标加载中」
REG: dict[str, dict[str, Any]] = {}


def names() -> list[str]:
    return list(REG)


def compute(key: str, bars: Sequence[Any], params: dict[str, Any] | None = None) -> dict[str, Any]:
    """算一条指标线；返回 `{series: [...], panel: "main"|"sub"}`。"""
    raise not_implemented("domain/indicators.compute")

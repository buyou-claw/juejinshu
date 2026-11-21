"""指标注册表（票 08 实现 29 个指标）：`REG[key] = {name, params, panel, compute}`。

键、顺序、默认参数逐字照 `docs/04` §5（v1 `indicators.py:241-827`）；
逐条公式回 v1 抄，别自己推。显示名 = 英文键，中文只在 `Indicator.desc`。
"""
from __future__ import annotations

from typing import Any, Sequence

from . import not_implemented

DEFAULT_MAIN = "MA"
DEFAULT_SUB = "MACD"

# 主图 6 / 副图 23，顺序即 UI 菜单顺序
MAIN_KEYS: tuple[str, ...] = ("MA", "BOLL", "BBI", "KTN", "EXPMA", "SAR")
SUB_KEYS: tuple[str, ...] = (
    "VOL", "MACD", "KDJ", "RSI", "BIAS", "OBV", "WR", "CCI", "PSY", "ROC", "MTM",
    "DPO", "ATR", "DMA", "TRIX", "VR", "EMV", "MFI", "CR", "MASS", "BRAR", "DMI", "ASI",
)
ALL_KEYS: tuple[str, ...] = MAIN_KEYS + SUB_KEYS

# 默认参数（docs/04 §5）；`BBI` 无参数
DEFAULT_PARAMS: dict[str, tuple[float, ...]] = {
    "MA": (5, 10, 20, 60, 120, 250),
    "EXPMA": (12, 50),
    "VOL": (5, 10, 20),
    "MACD": (12, 26, 9),
    "KDJ": (9, 3, 3),
    "RSI": (6, 12, 24),
    "BOLL": (20, 2),
    "BIAS": (6, 12, 24),
    "SAR": (4, 2, 20),
    "OBV": (30,),
    "WR": (10,),
    "CCI": (14,),
    "PSY": (12, 6),
    "ROC": (12, 6),
    "MTM": (12, 6),
    "DPO": (20, 6),
    "ATR": (14, 6),
    "DMA": (10, 50, 10),
    "TRIX": (12, 9),
    "VR": (26,),
    "EMV": (14, 9),
    "MFI": (14,),
    "CR": (26,),
    "MASS": (25,),
    "BRAR": (26,),
    "DMI": (14, 6),
    "ASI": (6,),
    "KTN": (20, 2),
    "BBI": (),
}

# 主图指标放主图（60%），副图指标放副图（VOL 13% / MACD 27%）
PANELS = ("main", "sub")

# 29 个指标的实现在票 08；空表时界面显示「指标加载中」
REG: dict[str, dict[str, Any]] = {}


def names() -> list[str]:
    return list(REG)


def compute(key: str, bars: Sequence[Any], params: dict[str, Any] | None = None) -> dict[str, Any]:
    """算一条指标线；返回 `{series: [...], panel: "main"|"sub"}`。"""
    raise not_implemented("domain/indicators.compute")

"""交易日历（票 03 读资源库的 `calendar.json`）。"""
from __future__ import annotations

from typing import Any

from ..core.errors import KernelError


def trading_days(*args: Any, **kwargs: Any) -> list[str]:
    """返回升序的 `YYYY-MM-DD` 交易日列表（含首尾）。"""
    raise KernelError("NOT_IMPLEMENTED", "交易日历由票 03 实现（data/calendar.py）")

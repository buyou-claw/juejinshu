"""`settlement` 分区：未结算就是 `null`（票 09 填结算视图）。"""
from __future__ import annotations

from typing import Any


def build(ctx: Any) -> dict[str, Any]:
    return {"settlement": None}

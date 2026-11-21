"""`tools` / `ui` 两个分区（票 13 接工具窗，票 02 接提示条）。"""
from __future__ import annotations

from typing import Any


def build(ctx: Any) -> dict[str, Any]:
    return {
        "tools": {
            "open": None,
            "trade_history": [],
            "journal": [],
            "orig_detail": None,
        },
        "ui": {"toast": ctx.ui.get("toast")},
    }

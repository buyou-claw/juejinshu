"""`settings` / `theme` 两个分区（票 12 接设置四段与调色面板）。"""
from __future__ import annotations

from typing import Any

from ...core import config


def _theme_section(ctx: Any) -> dict[str, Any]:
    return {
        "theme": ctx.theme.get("theme", "day"),
        "tokens": {"day": dict(ctx.theme.get("day") or {}),
                   "night": dict(ctx.theme.get("night") or {})},
    }


def _settings_section(ctx: Any) -> dict[str, Any]:
    payload: dict[str, Any] = ctx.settings.to_dict()
    payload["meta"] = config.meta_payload()
    return payload


def build(ctx: Any) -> dict[str, Any]:
    return {"settings": _settings_section(ctx), "theme": _theme_section(ctx)}

"""`data` / `home` / `start` 三个分区。

票 03 接「数据就绪部分」（symbols / 日线起止 / 分钟包）与首页数据条，
票 11 接首页存档列表与统计。默认值即 `docs/03` §7。
"""
from __future__ import annotations

from typing import Any

from ...core import config

RESOURCE_ERROR = {
    "code": "RESOURCE_MISSING",
    "title": "找不到行情资源库",
    "hint": "设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁",
}


def _data_section(ctx: Any) -> dict[str, Any]:
    lib = ctx.resource
    ready = bool(lib is not None and lib.ready)
    return {
        "ready": ready,
        "error": None if ready else dict(RESOURCE_ERROR),
        "resource_path": str(lib.path) if ready else None,
        "symbols": 0,          # 票 03 读 stocks.json
        "daily_start": None,   # 票 03 读 daily.db
        "daily_end": None,
        "minute_pack": {"state": "none", "path": None, "years": 10},
    }


def _home_section(ctx: Any) -> dict[str, Any]:
    return {
        "stats": {"sessions": 0, "win_rate": 0.0, "cum_return": 0.0,
                  "max_drawdown": 0.0},
        "archives": [],        # 票 11 读 records/
    }


def _start_section(ctx: Any) -> dict[str, Any]:
    settings = ctx.settings
    return {
        "cash": settings.initial_cash,
        "span_days": settings.span_days,
        "allow_short": settings.allow_short,
        "hide_date": settings.hide_date,
        "hide_name": settings.hide_name,
        "random_pick": settings.random_stock,
        "advanced": settings.to_dict(),
    }


def build(ctx: Any) -> dict[str, Any]:
    return {"data": _data_section(ctx), "home": _home_section(ctx),
            "start": _start_section(ctx)}

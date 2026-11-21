"""`session` / `account` / `chart` / `trades` / `dialogs` 五个分区。

票 04 接 session+chart，票 05 接 zoom，票 06 接 account，票 07 接 dialogs+trades，
票 08 接周期/指标，票 10 接 markers。默认值即 `docs/03` §7（未开局的样子）。
"""
from __future__ import annotations

from typing import Any

from ...domain import indicators, periods


def _session_section(ctx: Any) -> dict[str, Any]:
    span = int(ctx.settings.span_days)
    return {
        "symbol": None,
        "symbol_label": "股票 A",
        "span_days": span,
        "index": 0,
        "total": max(span, 0),
        "expired": False,
        "playing": False,
        "speed": 1,
        "bar": {"time": "", "open": 0.0, "high": 0.0, "low": 0.0, "close": 0.0,
                "volume": 0.0, "prev_close": 0.0, "change": 0.0, "change_pct": 0.0},
    }


def _account_section(ctx: Any) -> dict[str, Any]:
    cash = float(ctx.settings.initial_cash)
    return {
        "cash": cash,
        "equity": cash,
        "long": {"qty": 0, "cost": 0.0, "frozen": 0},
        "short": {"qty": 0, "cost": 0.0},
        "stop_price": None,
    }


def _chart_section(ctx: Any) -> dict[str, Any]:
    return {
        "period": periods.DEFAULT_PERIOD,
        "zoom": {"visible": 120, "total": 120, "pct": 100.0},
        "indicators": {"main": indicators.DEFAULT_MAIN,
                       "sub": indicators.DEFAULT_SUB, "params": {}},
        "bars": [],
        "overlay": None,
        "markers": [],
        "annotations": [],
        "ruler": None,
    }


def build(ctx: Any) -> dict[str, Any]:
    return {
        "session": _session_section(ctx),
        "account": _account_section(ctx),
        "chart": _chart_section(ctx),
        "trades": [],
        "dialogs": {"order": None, "note": None, "confirm": None},
    }

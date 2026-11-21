"""`data` / `home` / `start` 三个分区。

票 03 接「数据就绪部分」：`data` 分区的 `ready/state/error/resource_path/symbols/
daily_start/daily_end/minute_pack` 全部填真值，探测在**后台线程**里跑（`ResourceProbe`），
请求线程只读状态 —— 票面判据「读取 < 2 s 且不阻塞界面线程」。
票 11 接首页存档列表与统计。默认值即 `docs/03` §7。
"""
from __future__ import annotations

from typing import Any

from ...data import resource

RESOURCE_ERROR = {
    "code": "RESOURCE_MISSING",
    "title": "找不到行情资源库",
    "hint": "设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁",
}

# 分钟包至少这么多年才算「全量历史」（否则只是近 N 年包）
FULL_PACK_YEARS = 10

_PROBE_ATTR = "_jjs_data_probe"
DEFAULT_MINUTE_PACK = {"state": "none", "path": None, "years": FULL_PACK_YEARS}


def _probe(ctx: Any) -> resource.ResourceProbe:
    """取（或建）本上下文的探测，并确保它已经开跑。

    探针挂在 `ctx` 上：`kernel/api.py` 是票 01 的文件（本票不动），而快照分区
    由 provider 产出 —— 挂在 ctx 上就自然做到「一个内核一份、线程只起一次」。
    """
    probe = getattr(ctx, _PROBE_ATTR, None)
    if probe is None or getattr(probe, "lib", None) is not ctx.resource:
        probe = resource.ResourceProbe(getattr(ctx, "resource", None))
        setattr(ctx, _PROBE_ATTR, probe)
    return probe.start()


def _minute_pack(summary: dict[str, Any] | None) -> dict[str, Any]:
    """`minute_pack` = 分钟数据的形态：`none` / `near10y` / `full`（PC 就是资源库目录）。"""
    if not summary or not summary.get("minute_start"):
        return dict(DEFAULT_MINUTE_PACK)
    start, end = summary.get("minute_start"), summary.get("minute_end")
    years = FULL_PACK_YEARS
    if start and end:
        try:
            span = (int(str(end)[:4]) - int(str(start)[:4]))
            years = max(1, span)
        except (TypeError, ValueError):
            years = FULL_PACK_YEARS
    return {
        "state": "full" if years >= FULL_PACK_YEARS else "near10y",
        "path": summary.get("resource_path"),
        "years": years,
    }


def _data_section(ctx: Any) -> dict[str, Any]:
    lib = getattr(ctx, "resource", None)
    found = bool(lib is not None and lib.ready)
    if not found:
        return {
            "ready": False,
            "state": resource.ResourceProbe.MISSING,
            "error": dict(RESOURCE_ERROR),
            "resource_path": None,
            "symbols": 0,
            "daily_start": None,
            "daily_end": None,
            "minute_pack": dict(DEFAULT_MINUTE_PACK),
        }
    probe = _probe(ctx)
    summary = probe.summary
    state = probe.state
    failed = state == resource.ResourceProbe.FAILED
    return {
        "ready": not failed,
        "state": state,                       # probing / ready / failed（只增字段，不改旧键）
        "error": dict(RESOURCE_ERROR) if failed else None,
        "resource_path": str(lib.path),
        "symbols": int(summary["symbols"]) if summary else 0,
        "daily_start": summary["daily_start"] if summary else None,
        "daily_end": summary["daily_end"] if summary else None,
        "minute_pack": _minute_pack(summary),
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

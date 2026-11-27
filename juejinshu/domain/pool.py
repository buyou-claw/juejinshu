"""训练池：`stocks.json` 上的两个**叠加**口径（`adr/0013`、`docs/08` §3、`docs/04` §1）。

1. **市场**：`pool_filter="stock"` 排除基金/ETF/LOF/债券代码段与北交所（v1 口径，
   `docs/04` §1）；`all` 不排除。这一刀在本模块只是搬了个家，语义一字不动。
2. **分钟完整性**：`minute_range.last >= 最新交易日`。资源库 2026-11-25 重建之后分钟
   不再整齐：1,041 只止于 2001，135 只中途断在 2012 至 2025 之间。这些票照样能开局，
   但 15 分钟图缩两下就到头，用户会以为界面坏了 —— 数据本轮不补，问题在**选票**这一层
   解决：不完整的票不进池子，但都记在 `pool.json` 的 `excluded` 里，带原因。

`pool_codes()` 是抽票入口，`build_pool()` 是 `pool.json` 的载荷 —— 两者都走同一个
`codes()` / `exclusion_reason()`，不许各写一份口径（`docs/04` §1）。

**池源开关**（票 05，`docs/04` §1.1）：`blind.pick` 走 `active_codes()` —— 缺省与 `codes()`
一字不差；环境变量 `JJS_POOL=smoke` 时只在 `smoke.json` 那 10 只里抽（`build_smoke()` 的产物，
`tools/smoke_build.py` 生成）。开关只加在**读**这一侧：文件缺失 / 读坏 / 名单全是池外票
都退回全量池，不让一个环境变量把开局弄挂。

入参面是 duck-typed 的，测试给假资源库就够，不必碰 7 GB 的真库：

| 方法 | 谁必须提供 | 用途 |
|---|---|---|
| `stocks()` | 必须 | `code/name/market` 三列（`stocks.json` 原样） |
| `minute_ranges()` | 可选 | `code -> (first, last)`；**缺席 = 不做分钟过滤**（旧假资源库） |
| `daily_ranges()` | 可选 | 只给 `pool.json` 的 `daily` 字段留档 |
| `calendar_values()` / `trade_day_last()` | 可选 | 「最新交易日」的两个来源，取大者 |
| `meta()` | 可选 | `pool.json` 的 `built_at` = 资源库构建时间 |
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Sequence

from ..core import paths

#: 基金/ETF/LOF/债券的代码段（`pool_filter="stock"` 排除它们，保留 ST 个股）
_FUND_BODIES = ("15", "16", "18", "50", "51", "52", "56", "58", "11", "13")
#: 北交所代码段（`pool_filter="stock"` 也排除）
_BJ_MARKETS = ("bj", "bse")

#: 分钟止于这一年之前 = 「2001 就停了」那一整批（资源库重建后的一次性断代）
LEGACY_MINUTE_END = 20020000

#: `excluded[].reason` 的取值（`pool.json` 里逐条记，别让票悄悄消失）
REASON_MARKET = "pool_filter_market"        # 被 `pool_filter` 的市场口径排除
REASON_MISSING = "minute_missing"           # `coverage.db` 里查不到这只票
REASON_LEGACY = "minute_ends_2001"          # 分钟止于 2001 及更早
REASON_TRUNCATED = "minute_truncated"       # 分钟中途断在 2012 至 2025 之间

REASONS = (REASON_MARKET, REASON_MISSING, REASON_LEGACY, REASON_TRUNCATED)

#: 小规模池的固定参数（`docs/08` §3、`docs/04` §1.1：10 只 / seed 42）
SMOKE_SEED = 42
SMOKE_COUNT = 10

#: 抽票池源开关（环境变量；不进 settings、不改界面 —— `docs/04` §1.1）
SOURCE_ENV = "JJS_POOL"
SOURCE_FULL = "full"
SOURCE_SMOKE = "smoke"
SOURCES = (SOURCE_FULL, SOURCE_SMOKE)


# ---------------------------------------------------------------- 个股判据

def is_stock(row: dict[str, Any]) -> bool:
    """个股判据：基金/ETF/LOF/债券与北交所不算（`docs/04` §1 的 `pool_filter`）。"""
    code = str(row.get("code") or "")
    market = str(row.get("market") or "").lower()
    if market in _BJ_MARKETS:
        return False
    body = code[2:] if code[:2].isalpha() else code
    if not body.isdigit():
        return False
    if body.startswith(_FUND_BODIES):
        return False
    if body[0] in ("4", "8") or body.startswith("92"):
        return False
    return True


# ---------------------------------------------------------------- 口径

def latest_trade_day(resource: Any) -> int | None:
    """最新交易日：`calendar.json` 末日 与 `coverage.db.trade_day` 末日**取大者**。

    两处都给不出（假资源库 / 空库）→ `None`，此时分钟过滤没有判据，整条跳过。
    """
    days: list[int] = []
    getter = getattr(resource, "calendar_values", None)
    if callable(getter):
        try:
            calendar = list(getter() or [])
        except Exception:                     # noqa: BLE001 — 资源库不给数就当没有
            calendar = []
        if calendar:
            try:
                days.append(int(calendar[-1]))
            except (TypeError, ValueError):
                pass
    getter = getattr(resource, "trade_day_last", None)
    if callable(getter):
        try:
            last = getter()
        except Exception:                     # noqa: BLE001
            last = None
        if last is not None:
            try:
                days.append(int(last))
            except (TypeError, ValueError):
                pass
    return max(days) if days else None


def minute_ranges(resource: Any) -> dict[str, tuple[int, int]] | None:
    """`code -> (first, last)`；资源库没有这个接口 → `None`（不做分钟过滤）。

    `{}`（有接口但表是空的）与 `None` 不是一回事：前者说明「一只完整的都没有」，
    过滤照做，最后由 `codes()` 的兜底把池子退回去而不是抛。
    """
    getter = getattr(resource, "minute_ranges", None)
    if not callable(getter):
        return None
    try:
        got = getter() or {}
    except Exception:                         # noqa: BLE001
        return None
    out: dict[str, tuple[int, int]] = {}
    for code, span in got.items():
        try:
            out[str(code)] = (int(span[0]), int(span[1]))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def daily_ranges(resource: Any) -> dict[str, tuple[int, int]]:
    """`code -> (first, last)`；只给 `pool.json` 的 `daily` 字段留档，缺席 = `{}`。"""
    getter = getattr(resource, "daily_ranges", None)
    if not callable(getter):
        return {}
    try:
        got = getter() or {}
    except Exception:                         # noqa: BLE001
        return {}
    out: dict[str, tuple[int, int]] = {}
    for code, span in got.items():
        try:
            out[str(code)] = (int(span[0]), int(span[1]))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def exclusion_reason(last: int | None, latest: int | None) -> str | None:
    """这只票为什么不在池子里；该进池子 → `None`（唯一的判据入口）。"""
    if latest is None:
        return None
    if last is None:
        return REASON_MISSING
    if last >= latest:
        return None
    return REASON_LEGACY if last < LEGACY_MINUTE_END else REASON_TRUNCATED


def _market_ok(row: dict[str, Any], pool_filter: str) -> bool:
    """`pool_filter` 那一刀：`all` 不排除，其余按个股判据。"""
    return pool_filter == "all" or is_stock(row)


def _rows(resource: Any) -> list[dict[str, Any]]:
    try:
        got = resource.stocks() or []
    except Exception:                         # noqa: BLE001 — 假资源库/坏库都当空池
        return []
    return [row for row in got if isinstance(row, dict) and row.get("code")]


def codes(resource: Any, pool_filter: str = "stock") -> list[str]:
    """抽票用的代码清单：市场口径 + 分钟完整性（`blind.pool_codes` 的实现在这里）。

    `all` 只放开市场那一刀，**分钟完整性照样过滤** —— 两个口径叠加，互不替代。
    市场过滤清空 → 退回全池；分钟过滤清空 → 退回市场过滤后的池子（宁可练，
    不要「没有可训练的股票」；池子为什么小，看 `pool.json` 的 `excluded`）。
    """
    rows = _rows(resource)
    market = [row for row in rows if _market_ok(row, pool_filter)] or rows
    latest = latest_trade_day(resource)
    minutes = minute_ranges(resource)
    if latest is None or minutes is None:
        return [str(row["code"]) for row in market]
    kept = [str(row["code"]) for row in market
            if exclusion_reason((minutes.get(str(row["code"])) or (None, None))[1],
                                latest) is None]
    return kept or [str(row["code"]) for row in market]


def _built_at(resource: Any) -> str:
    """`pool.json` 的 `built_at` = **资源库**的构建时间（`meta.json`），不取当下时刻。

    这样同一版库连跑两次字节一致（幂等），也直接回答「这份池子对应哪一版库」。
    """
    getter = getattr(resource, "meta", None)
    if not callable(getter):
        return ""
    try:
        meta = getter() or {}
    except Exception:                         # noqa: BLE001
        return ""
    value = meta.get("built_at") if isinstance(meta, dict) else None
    return str(value) if value else ""


def _span(span: tuple[int, int] | None) -> list[int | None]:
    return [span[0], span[1]] if span else [None, None]


def build_pool(resource: Any, pool_filter: str = "stock") -> dict[str, Any]:
    """`pool.json` 的载荷（`docs/08` §3 的四个字段，逐字照抄，不加第五个）。

    `codes` 与 `excluded` 合起来覆盖 `stocks.json` 的每一行：被排除的票必须带
    `reason`（`REASONS` 之一），不许悄悄消失。
    """
    rows = _rows(resource)
    latest = latest_trade_day(resource)
    minutes = minute_ranges(resource) or {}
    daily = daily_ranges(resource)
    kept: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    for row in rows:
        code = str(row["code"])
        if not _market_ok(row, pool_filter):
            excluded.append({"code": code, "reason": REASON_MARKET})
            continue
        span = minutes.get(code)
        reason = exclusion_reason(span[1] if span else None, latest)
        if reason is not None:
            excluded.append({"code": code, "reason": reason})
            continue
        kept.append({"code": code,
                     "name": str(row.get("name") or code),
                     "minute": _span(span),
                     "daily": _span(daily.get(code))})
    return {"built_at": _built_at(resource),
            "latest_trade_day": latest,
            "codes": kept,
            "excluded": excluded}


# ---------------------------------------------------------------- 小规模池（smoke）

def _rank(seed: int, code: str) -> str:
    """抽签键：`sha256("<seed>:<code>")`。"""
    return hashlib.sha256(f"{seed}:{code}".encode("utf-8")).hexdigest()


def build_smoke(codes: Sequence[str], seed: int = SMOKE_SEED,
                count: int = SMOKE_COUNT) -> dict[str, Any]:
    """`smoke.json` 的载荷：从池子里按固定 seed 抽 `count` 只（`docs/08` §3 的两个键）。

    抽法是「按 `sha256("<seed>:<code>")` 排序取前 `count`」而不是 `random.sample`：
    前者换机器、换解释器版本都是同一份名单，后者依赖 `random` 的内部算法（换个 Python
    版本就可能换人）。名单按代码升序写出，文件好读、diff 好审；池子不足 `count` 只时
    给全池（不补、不编），重复代码只算一次。
    """
    unique = sorted({str(code) for code in codes if str(code)})
    ranked = sorted(unique, key=lambda code: (_rank(int(seed), code), code))
    return {"seed": int(seed), "codes": sorted(ranked[:max(0, int(count))])}


def smoke_text(payload: dict[str, Any]) -> str:
    """`smoke.json` 的字节表示（缩进 1、保留中文、末尾换行）—— 生成器与测试共用一份。

    与 `pool_build.py` 的 `_payload_text` 同一套写法：幂等的前提是没有第二种写法。
    """
    return json.dumps(payload, ensure_ascii=False, indent=1) + "\n"


def source(value: str | None = None) -> str:
    """当前池源：`JJS_POOL` 的值，只认 `full` / `smoke`（大小写与空白不影响）。

    给错值一律当 `full`：开关是给本轮小规模跑通用的，写错了不该把抽票弄坏
    （`docs/04` §1.1）。`value` 只给测试与调用点显式指定用。
    """
    raw = value if value is not None else os.environ.get(SOURCE_ENV, "")
    picked = str(raw).strip().lower()
    return picked if picked in SOURCES else SOURCE_FULL


def smoke_codes(path: Any = None) -> list[str] | None:
    """读 `smoke.json` 的代码清单；文件不在 / 读坏 / 形状不对 → `None`（不是空池）。

    `None` 与 `[]` 分工：`None` = 没有可用名单（调用方退回全量池），`[]` 不会出现。
    """
    target = Path(path) if path is not None else paths.smoke_path()
    try:
        payload = json.loads(Path(target).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = payload.get("codes") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return None
    out = [str(code) for code in rows if isinstance(code, str) and code]
    return out or None


def active_codes(resource: Any, pool_filter: str = "stock",
                 source_value: str | None = None) -> list[str]:
    """抽票真正用的清单：全量池，或 `JJS_POOL=smoke` 时 `smoke.json` 那 10 只。

    三条降级规则（开关不许把产品弄坏，也不许放出池外的票，`docs/04` §1.1）：

    * 文件不在 / 坏 / 空 → 退回全量池；
    * 名单里已经不在池子的票（重建资源库后陈旧）逐只丢掉；
    * 丢完一只不剩 → 退回全量池。
    """
    full = codes(resource, pool_filter)
    if source(source_value) != SOURCE_SMOKE:
        return full
    chosen = smoke_codes()
    if not chosen:
        return full
    allowed = set(full)
    kept = [code for code in chosen if code in allowed]
    return kept or full

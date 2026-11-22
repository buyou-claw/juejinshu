"""`tools` / `ui` 两个分区（票 13 接工具窗，票 02 接提示条）。

## 三个工具窗（`docs/03` §5 / §6）

| 快照字段 | 窗口 | 数据来源 | 谁写 |
|---|---|---|---|
| `tools.trade_history` | 交易记录 | `trades`（同 `live.trades_section`） | 票 06/07 |
| `tools.journal` | 交易日志 | `trades` 里有理由的那几笔 | 票 06/07 + 10 |
| `tools.orig_detail` | 原版明细（**只读**） | `<JJS_ROOT>\\records\\history.ini` | 票 11 写，本票只读 |

`tools.open` / `tools.close` 只动 `tools.open` 这一个字段（值 = 窗口名或 `null`）——
界面按它决定开哪个窗，**不自己记一份真相**（`docs/03` §7 的快照即真相）。

在 06/07/09 交付之前，前两个恒为空数组，界面显示「暂无成交记录」/「暂无交易日志」，
**不编数据**（AGENTS 硬规矩 4）。

## 原版明细

`history.ini` 是 v1 的存档索引（GBK + CRLF，`docs/04` §7）：`[System] RecordNum`
+ 若干 `[JyDataN]` 段，每段 `JyDate/StartDate/Startid/EndDate/FileName/CSZJ/YkNum`。
这里**只读**：解析失败的记录跳过、缺失的列给 `—`、整份读不动就给空态 + 一句原因，
不崩、不写回。

11 列与格式逐字照 `docs/04` §7（`{:.0f}元`、`盈亏` 只有「盈/亏」两个字、
起止 K 线用全角破折号 U+2014、月/年收益率是**简单除** `总收益/(天数/20|240)`）。
`history.ini` 本身不存天数：有 `Days` 就用，没有就按交易日历现算（v1 也是写档时算、
不落盘）；算不出来留 `—`，不编。
"""
from __future__ import annotations

import bisect
from pathlib import Path
from typing import Any

from ...core.errors import KernelError
from ...domain import archive
from . import live as live_provider

#: 三个窗口的名字（`docs/03` §5 / §6 定稿，别改名）
TOOL_NAMES: tuple[str, ...] = ("trade_history", "journal", "orig_detail")
OPEN_ATTR = "_jjs_tools_open"

#: v1 `records.ARCHIVE_COLUMNS` 的 11 列（`docs/04` §7，逐字）
ARCHIVE_COLUMNS: tuple[str, ...] = (
    "存档编号", "训练日期", "起止K线", "天数", "初始资金", "结束资金", "盈亏",
    "月收益率", "年收益率", "本次总收益", "当前状态",
)
#: 起止 K 线的连接符：全角破折号（`docs/04` §7 第 3 列）
DATE_DASH = "\u2014"
DASH = "—"
HISTORY_INI = "history.ini"
#: 可选的额外键（v2 的 history.ini 可以多写这几个；没有就现算）
DAYS_KEYS = ("Days", "DayNum", "SpanDays", "Span", "天数")
STATUS_KEYS = ("Status", "State", "当前状态")


# ---------------------------------------------------------------- 开/关
def open_window(ctx: Any) -> str | None:
    got = getattr(ctx, OPEN_ATTR, None)
    return str(got) if got else None


def _cmd_tools_open(ctx: Any, args: dict[str, Any]) -> None:
    name = str(args.get("name") or "").strip()
    if name not in TOOL_NAMES:
        raise KernelError("BAD_ARGS", f"没有这个工具窗：{name or '(空)'}")
    setattr(ctx, OPEN_ATTR, name)


def _cmd_tools_close(ctx: Any, args: dict[str, Any]) -> None:
    setattr(ctx, OPEN_ATTR, None)


# ---------------------------------------------------------------- 交易记录 / 日志
def _trade_history(ctx: Any) -> list[dict[str, Any]]:
    return live_provider.trades_section(ctx)


def _journal(ctx: Any) -> list[dict[str, Any]]:
    """交易日志 = 有理由的成交（`adr/0005`：理由与 CSV 的「交易理由」同源）。"""
    out: list[dict[str, Any]] = []
    for row in live_provider.trades_section(ctx):
        reason = str(row.get("reason") or "").strip()
        if not reason:
            continue
        out.append({"seq": row.get("seq"), "time": row.get("time") or DASH,
                    "action": row.get("action") or DASH,
                    "price": row.get("price"), "reason": reason})
    return out


# ---------------------------------------------------------------- 原版明细（只读）
def _records_dir(ctx: Any) -> Path:
    root = getattr(ctx, "root", None)
    return (Path(root) if root is not None else
            Path(__file__).resolve().parents[2] / "cache") / "records"


def _read_text(path: Path) -> str:
    """`history.ini` 的编码：UTF-8 BOM → UTF-8 → GBK（`docs/04` §7 的读盘顺序）。"""
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", "replace")


def _parse_ini(text: str) -> dict[str, dict[str, str]]:
    """迷你 ini 解析：`[节]` + `键=值`；坏行跳过（不用 configparser 的严格模式）。"""
    sections: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1].strip(), {})
            continue
        if current is None or "=" not in line:
            continue
        key, _, value = line.partition("=")
        current[key.strip()] = value.strip()
    return sections


def _get(section: dict[str, str], names: tuple[str, ...] | str) -> str:
    """按名字取（大小写不敏感）；多个候选名按顺序取第一个非空。"""
    keys = (names,) if isinstance(names, str) else names
    folded = {key.lower(): value for key, value in section.items()}
    for name in keys:
        value = folded.get(name.lower(), "")
        if value:
            return value
    return ""


def _as_number(value: str) -> float | None:
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _date_text(value: str) -> str:
    """`20230103` / `2023-01-03` → `2023-01-03`；认不出就原样。"""
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    if len(digits) == 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"
    return str(value)


def _date_int(value: str) -> int | None:
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    return int(digits) if len(digits) == 8 else None


def _trading_days(ctx: Any, start: str, end: str) -> int | None:
    """`[start, end]`（含）里的交易日数（资源库日历；没有日历就不猜）。"""
    lo, hi = _date_int(start), _date_int(end)
    if lo is None or hi is None or hi < lo:
        return None
    lib = getattr(ctx, "resource", None)
    if lib is None:
        return None
    try:
        days = list(lib.calendar_values() or [])
    except Exception:                                  # noqa: BLE001 — 读不到日历不算错
        return None
    if not days:
        return None
    return max(0, bisect.bisect_right(days, hi) - bisect.bisect_left(days, lo))


def _fmt_money(value: float | None) -> str:
    return DASH if value is None else f"{value:.0f}元"


def _fmt_pct(value: float | None) -> str:
    return DASH if value is None else f"{value:.2f}%"


def _archive_row(ctx: Any, number: int, section: dict[str, str]) -> list[str]:
    """一段 `[JyDataN]` → 11 列（格式照 `docs/04` §7；缺的列给 `—`）。"""
    start, end = _get(section, "StartDate"), _get(section, "EndDate")
    cash = _as_number(_get(section, "CSZJ"))
    pnl = _as_number(_get(section, "YkNum"))
    raw_days = _as_number(_get(section, DAYS_KEYS))
    days = int(raw_days) if raw_days else _trading_days(ctx, start, end)
    total_pct = (pnl / cash * 100.0) if (pnl is not None and cash) else None
    monthly = (total_pct / (days / 20.0)) if (total_pct is not None and days) else None
    yearly = (total_pct / (days / 240.0)) if (total_pct is not None and days) else None
    return [
        f"B{number}",
        _date_text(_get(section, "JyDate")) or DASH,
        (f"{_date_text(start)}{DATE_DASH}{_date_text(end)}"
         if start and end else DASH),
        str(days) if days else DASH,
        _fmt_money(cash),
        _fmt_money(None if (cash is None or pnl is None) else cash + pnl),
        DASH if pnl is None else ("亏" if pnl < 0 else "盈"),
        _fmt_pct(monthly),
        _fmt_pct(yearly),
        _fmt_pct(total_pct),
        # 读侧归一化：老档里的「续训中」按「快照」摆（`adr/0010`；盘上的字不改）
        archive.normalize_status(_get(section, STATUS_KEYS)),
    ]


def _orig_detail(ctx: Any) -> dict[str, Any]:
    """`tools.orig_detail`：`history.ini` 的 11 列只读表格（没有就空态）。"""
    path = _records_dir(ctx) / HISTORY_INI
    payload: dict[str, Any] = {
        "path": str(path), "exists": False, "readonly": True,
        "columns": list(ARCHIVE_COLUMNS), "rows": [], "note": "",
    }
    try:
        if not path.is_file():
            payload["note"] = "还没有原版存档索引（records\\history.ini）"
            return payload
        text = _read_text(path)
    except OSError as exc:
        payload["exists"] = True
        payload["note"] = f"读不了 {HISTORY_INI}：{exc}"
        return payload
    payload["exists"] = True
    sections = _parse_ini(text)
    rows: list[tuple[int, list[str]]] = []
    for name, section in sections.items():
        if not name.lower().startswith("jydata"):
            continue
        digits = "".join(ch for ch in name if ch.isdigit())
        number = int(digits) if digits else len(rows) + 1
        rows.append((number, _archive_row(ctx, number, section)))
    rows.sort(key=lambda pair: pair[0], reverse=True)   # 列表按编号降序（docs/04 §7）
    payload["rows"] = [row for _number, row in rows]
    if not rows:
        payload["note"] = f"{HISTORY_INI} 里没有存档记录（看不懂的文件格式）"
    return payload


# ---------------------------------------------------------------- 分区
def build(ctx: Any) -> dict[str, Any]:
    return {
        "tools": {
            "open": open_window(ctx),
            "trade_history": _trade_history(ctx),
            "journal": _journal(ctx),
            "orig_detail": _orig_detail(ctx),
        },
        "ui": {"toast": ctx.ui.get("toast")},
    }


COMMANDS = ("tools.open", "tools.close")


def install() -> None:
    """挂上两条工具窗命令（幂等）。"""
    from .. import bridge                              # noqa: PLC0415 — 避免 import 环

    bridge.register("tools.open", _cmd_tools_open)
    bridge.register("tools.close", _cmd_tools_close)


install()

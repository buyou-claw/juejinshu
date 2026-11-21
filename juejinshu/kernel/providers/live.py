"""`session` / `account` / `chart` / `trades` / `dialogs` 五个分区 + 开局/推进命令。

票 04 接 session + chart（日线）+ `train.start` / `nav.back` / `replay.next` /
`train.finish`；票 05 接播放与 zoom，票 06 接 account，票 07 接 dialogs + trades，
票 08 接周期/指标，票 10 接 markers，票 13 接 `chart.annotations / ruler / overlay /
stop` 与 `mark.*`。

## 硬隔离（`docs/03` §10）

* `chart.bars` **只给已揭示部分**（`Session.bars` 是唯一裁剪点），末根 = 当前根；
* 隐藏日期时 `chart.bars[].t` 与 `session.bar.time` 都置 `""`；
* 训练中 `session.symbol` 恒为 `null`，真代码只留在 `Session.code` 里（内核内部用）。

## 命令

`docs/03` §5：`train.start(cash,span_days,allow_short,hide_date,hide_name,random_pick,symbol?)`、
`nav.back`（训练中只问不动）、`replay.next`（推进一根）、`train.finish(choice)`。
15 项参数 = `ctx.settings` 逐项被 `args` 覆盖，**只对那一局生效、不写回设置**（`docs/02` §6）。

票 13 的四条（右键层，§5 的 `mark.annotation` / `mark.stop` / `chart.overlay` +
本票新增的 `mark.ruler`，见 `docs/03` 的「只增不改」）：

| cmd | args | 落点 |
|---|---|---|
| `mark.annotation` | `index, text`（空文本 = 删） | `<JJS_ROOT>\\annotations.json` → `chart.annotations` |
| `mark.ruler` | `index1, price1, index2, price2, metric(wave/measure)` | `chart.ruler`（内存，保留到下一次量度） |
| `mark.stop` | `price` 或 `null` | `account.stop_price`（内存） |
| `chart.overlay` | `index` 或 `null` | `chart.overlay`（归一化到同一窗口起点） |

**标注落盘的形状**：`{"version":1,"notes":[{id,code,index,text,source,created}]}` ——
`code` 只在文件里（内核内部用），快照只给 `{index,text}`；同一只票的同一根再标就
覆盖（v1 `annotations.py` 的 upsert 直觉），这样「一根 K 线一段标注」不会堆成一屏。
"""
from __future__ import annotations

import bisect
import datetime
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

from ...core import config, paths, store
from ...core.errors import KernelError
from ...core.state import CONFIRM_CHOICES, CONFIRM_TEXT
from ...domain import blind, indicators, periods, session as session_mod
from .. import bridge

# 会话与数据包挂在 `ctx` 上：一个内核一局、一份 pack（`api.py` 不动，`docs/03` §2）
SESSION_ATTR = "_jjs_live_session"
PACK_ATTR = "_jjs_live_pack"
CONFIRM_ATTR = "_jjs_confirm"
#: 票 13：止损位 / 尺子结果 / 大盘对照 / 标注文件缓存（都挂在 `ctx` 上，重启即失）
STOP_ATTR = "_jjs_stop_price"
RULER_ATTR = "_jjs_ruler"
OVERLAY_ATTR = "_jjs_overlay"
NOTES_ATTR = "_jjs_notes_cache"

#: `train.start` 里能覆盖设置的参数名 → `Settings` 字段名（文档 §5 的 7 项 + 其余 8 项同名）
TRAIN_START_MAP = {
    "cash": "initial_cash",
    "span_days": "span_days",
    "allow_short": "allow_short",
    "hide_date": "hide_date",
    "hide_name": "hide_name",
    "random_pick": "random_stock",
}

CONFIRM_TITLE = "返回主界面"


# ---------------------------------------------------------------- 会话与数据包

def current_session(ctx: Any) -> session_mod.Session:
    """本内核的会话（没有就建一个未开局的）。票 06/07/09 从这里拿同一份状态。"""
    got = getattr(ctx, SESSION_ATTR, None)
    if got is None:
        got = session_mod.Session(getattr(ctx, "settings", None))
        setattr(ctx, SESSION_ATTR, got)
    return got


def _pack(ctx: Any) -> Any:
    """`periods.directory_pack(lib)` —— `docs/03` §2 的唯一取数入口（本票只读日线）。"""
    lib = getattr(ctx, "resource", None)
    if lib is None:
        return None
    cached = getattr(ctx, PACK_ATTR, None)
    if cached is None or getattr(cached, "lib", None) is not lib:
        cached = periods.directory_pack(lib)
        setattr(ctx, PACK_ATTR, cached)
    return cached


def _pending_confirm(ctx: Any) -> dict[str, Any] | None:
    got = getattr(ctx, CONFIRM_ATTR, None)
    return dict(got) if got else None


def _set_confirm(ctx: Any, payload: dict[str, Any] | None) -> None:
    setattr(ctx, CONFIRM_ATTR, payload)


# ---------------------------------------------------------------- 票 13：根目录
def _root(ctx: Any) -> Path:
    """运行期根（`JJS_ROOT`；`KernelContext(root=...)` 给了就用它）。"""
    got = getattr(ctx, "root", None)
    return Path(got) if got is not None else paths.jjs_root()


def stop_price(ctx: Any) -> float | None:
    """当前止损位（`mark.stop` 设的；票 06/07 下单时读同一个值）。"""
    got = getattr(ctx, STOP_ATTR, None)
    try:
        value = float(got) if got is not None else 0.0
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


# ---------------------------------------------------------------- 票 13：标注
ANNOT_FILE = "annotations.json"
ANNOT_SCHEMA = 1
ANNOT_SOURCE = "annotation"


def _annotations_path(ctx: Any) -> Path:
    return _root(ctx) / ANNOT_FILE


def _empty_notes() -> dict[str, Any]:
    return {"version": ANNOT_SCHEMA, "notes": []}


def _notes(ctx: Any) -> dict[str, Any]:
    """读 `annotations.json`（按 mtime 缓存；坏文件回退空库，不崩 —— `core.store` 兜）。"""
    path = _annotations_path(ctx)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        stamp = None
    cache = getattr(ctx, NOTES_ATTR, None)
    if cache is not None and cache[0] == stamp and stamp is not None:
        return cache[1]
    raw = store.read_json(path, _empty_notes)
    if not isinstance(raw, dict):
        raw = _empty_notes()
    rows = raw.get("notes")
    notes: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or "index" not in row:
            continue
        try:
            index = int(row["index"])
        except (TypeError, ValueError):
            continue
        notes.append({
            "id": str(row.get("id") or ""),
            "code": str(row.get("code") or ""),
            "index": index,
            "text": str(row.get("text") or ""),
            "source": str(row.get("source") or ANNOT_SOURCE),
            "created": str(row.get("created") or ""),
        })
    payload = {"version": int(raw.get("version") or ANNOT_SCHEMA), "notes": notes}
    setattr(ctx, NOTES_ATTR, (stamp, payload))
    return payload


def _save_notes(ctx: Any, payload: dict[str, Any]) -> None:
    store.write_json_atomic(_annotations_path(ctx), payload)
    setattr(ctx, NOTES_ATTR, None)          # 下一次读重新按 mtime 取


def _annotations_for(ctx: Any) -> list[dict[str, Any]]:
    """当前会话那只票的标注（`chart.annotations`：只给 `{index,text}`，不给代码）。"""
    session = current_session(ctx)
    if not session.opened or not session.code:
        return []
    last = max(0, len(session.bars) - 1)
    rows = [{"index": note["index"], "text": note["text"]}
            for note in _notes(ctx)["notes"]
            if note["code"] == session.code
            and note["source"] == ANNOT_SOURCE
            and note["text"]
            and 0 <= note["index"] <= last]
    rows.sort(key=lambda row: row["index"])
    return rows


def _cmd_mark_annotation(ctx: Any, args: dict[str, Any]) -> None:
    """写/删一根 K 线的文字标注（空文本 = 删掉那一条）。"""
    session = current_session(ctx)
    if not session.opened or not session.code:
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    last = max(0, len(session.bars) - 1)
    try:
        index = int(args.get("index"))
    except (TypeError, ValueError):
        raise KernelError("BAD_ARGS", "标注要先选中一根 K 线") from None
    if index < 0 or index > last:
        raise KernelError("BAD_ARGS", f"标注位置超出已揭示的 K 线（0~{last}）")
    text = str(args.get("text") or "").strip()
    payload = _notes(ctx)
    kept = [note for note in payload["notes"]
            if not (note["code"] == session.code and note["source"] == ANNOT_SOURCE
                    and note["index"] == index)]
    if text:
        kept.append({
            "id": uuid.uuid4().hex[:12],
            "code": session.code,
            "index": index,
            "text": text,
            "source": ANNOT_SOURCE,
            "created": datetime.datetime.now().isoformat(timespec="seconds"),
        })
    _save_notes(ctx, {"version": payload["version"], "notes": kept})


# ---------------------------------------------------------------- 票 13：尺子
#: 口径照 v1 `ruler.py`：幅度 = 价差/起点价；交易日 = **K 线根数差**（不是日历天数）
RULER_METRICS = {"wave": "time", "measure": "price", "time": "time", "price": "price"}
RULER_LABELS = {"time": "时间", "price": "幅度（价格）"}
RULER_UNIT = "交易日"
TRADING_DAYS_PER_WEEK = 5.0


def measure(index1: Any, price1: Any, index2: Any, price2: Any,
            metric: str = "measure") -> dict[str, Any]:
    """两点量度（纯函数，图表、界面、门共用一份口径；照 v1 `ruler.RulerMeasurement`）。"""
    try:
        bar1, bar2 = int(index1), int(index2)
        p1, p2 = float(price1), float(price2)
    except (TypeError, ValueError):
        raise KernelError("BAD_ARGS", "量度需要两个点和它们的价格") from None
    if bar1 < 0 or bar2 < 0:
        raise KernelError("BAD_ARGS", "量度的位置超出已揭示的 K 线")
    if p1 <= 0:
        raise KernelError("BAD_ARGS", "量度的起点价必须大于 0")
    kind = RULER_METRICS.get(str(metric or "").strip().lower(), "price")
    bars = bar2 - bar1
    days = abs(bars)
    pct = (p2 - p1) / p1 * 100.0
    weeks = days / TRADING_DAYS_PER_WEEK
    time_text = f"{days} 个{RULER_UNIT}（≈{weeks:.1f} 周）"
    price_text = f"起 {p1:.2f} → 终 {p2:.2f}  幅度 {pct:+.2f}%"
    primary, secondary = ((f"时间 {time_text}", f"幅度 {pct:+.2f}%")
                          if kind == "time" else
                          (f"幅度 {pct:+.2f}%", time_text))
    label = (f"时间 {time_text}  {price_text}" if kind == "time"
             else f"{price_text}  {time_text}")
    return {
        "metric": kind,
        "metric_label": RULER_LABELS[kind],
        "bar1": bar1, "bar2": bar2,
        "index1": bar1, "index2": bar2,
        "price1": p1, "price2": p2,
        "diff": p2 - p1,
        "pct": pct,
        "bars": bars,
        "trading_days": days,
        "weeks": weeks,
        "unit": RULER_UNIT,
        "primary": primary,
        "secondary": secondary,
        "label": label,
    }


def _cmd_mark_ruler(ctx: Any, args: dict[str, Any]) -> None:
    """记下这一次量度（保留到下一次 `mark.ruler`；推进/缩放都不擦）。"""
    session = current_session(ctx)
    if not session.opened:
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    last = max(0, len(session.bars) - 1)
    for name in ("index1", "index2"):
        try:
            got = int(args.get(name))
        except (TypeError, ValueError):
            raise KernelError("BAD_ARGS", "量度需要两个点") from None
        if got < 0 or got > last:
            raise KernelError("BAD_ARGS", f"量度的位置超出已揭示的 K 线（0~{last}）")
    setattr(ctx, RULER_ATTR, measure(args.get("index1"), args.get("price1"),
                                     args.get("index2"), args.get("price2"),
                                     str(args.get("metric") or "measure")))


def _ruler_payload(ctx: Any) -> dict[str, Any] | None:
    got = getattr(ctx, RULER_ATTR, None)
    return dict(got) if got else None


# ---------------------------------------------------------------- 票 13：止损
def _cmd_mark_stop(ctx: Any, args: dict[str, Any]) -> None:
    """设/清止损位（`price=null` 或 `<=0` 的清除走 null；非法值报错不静默）。"""
    raw = args.get("price")
    if raw is None or raw == "":
        setattr(ctx, STOP_ATTR, None)
        return
    try:
        price = float(raw)
    except (TypeError, ValueError):
        raise KernelError("BAD_ARGS", "止损价要给一个数字") from None
    if not (price > 0) or price != price:            # NaN / 0 / 负数
        raise KernelError("BAD_ARGS", "止损价必须大于 0；要清掉请传空")
    setattr(ctx, STOP_ATTR, price)


# ---------------------------------------------------------------- 票 13：大盘对照
#: 指数代码 → 显示名（公开信息，与具体时点无关；双盲安全）
OVERLAY_LABELS = {"sh000001": "上证指数", "sz399001": "深证成指",
                  "sz399006": "创业板指", "sz399300": "沪深300"}
OVERLAY_HINT = "这一段的指数行情不完整，暂时画不了对照线"
#: 覆盖容差（自然日）：某根 K 线之前这么久之内必须有一根指数收盘，否则这段算「缺」。
#: 资源库里的 `sh000001` 只有 2003 与 2018-2019 两段（705 根）；若不设容差，2003 年的
#: 一根收盘会被平推到 2017 年，图上就是一条「15 年横盘」的假线（AGENTS 硬规矩 4）。
OVERLAY_MAX_GAP_DAYS = 10


@lru_cache(maxsize=8192)
def _ordinal(date: int) -> int:
    """`YYYYMMDD` → 序数日（跨年跨月的间隔只能这么算）。"""
    text = str(int(date))
    return datetime.date(int(text[:4]), int(text[4:6]), int(text[6:])).toordinal()


def _index_closes(ctx: Any, code: str) -> list[tuple[int, float]]:
    """指数日线的 `(date, close)` 升序（从资源库 `daily/<code>.bin.z` 读）。"""
    lib = getattr(ctx, "resource", None)
    if lib is None:
        return []
    try:
        bars = lib.daily_bars(code)
    except Exception:                                # noqa: BLE001 — 读不到就不画，不崩
        return []
    pairs: dict[int, float] = {}
    for bar in bars or ():
        try:
            date, close = int(bar.date), float(bar.close)
        except (TypeError, ValueError, AttributeError):
            continue
        if close > 0:
            pairs[date] = close
    return sorted(pairs.items())


def overlay_ratios(bar_dates: Sequence[Any], index_pairs: Sequence[tuple[int, float]],
                   max_gap_days: int = OVERLAY_MAX_GAP_DAYS) -> dict[str, Any]:
    """把指数归一化到**同一窗口起点**（纯函数；图表、门共用这一份口径）。

    `bar_dates` 是要画的每一根（升序，与 `chart.bars` 对齐）；`index_pairs` 是
    `[(date, close)]` 升序。口径：

    * 起点（第一根）之前必须有一根指数收盘，比值才恒等于 1.0；
    * 每一根都必须能在 `max_gap_days` 个自然日内找到「它之前最后一根指数」——
      找不到就是这段指数真的缺，**不画平线**（平线等于编数据、还顺带泄露时点）；
    * 只给比值与百分比：**不给指数点位、不给日期**（某日点位是时点指纹）。
    """
    empty = {"covered": False, "ratios": [], "pct": [], "note": OVERLAY_HINT,
             "first": None, "last": None}
    dates = [int(date) for date, _close in index_pairs or ()]
    closes = [float(close) for _date, close in index_pairs or ()]
    days = [int(date) for date in bar_dates or ()]
    if not dates or not days:
        return dict(empty)
    picks: list[float] = []
    for raw in days:
        k = bisect.bisect_right(dates, raw)
        if k <= 0:
            return dict(empty)
        if _ordinal(raw) - _ordinal(dates[k - 1]) > max_gap_days:
            return dict(empty)
        picks.append(closes[k - 1])
    base = picks[0]
    if not base:
        return dict(empty)
    ratios = [value / base for value in picks]
    return {"covered": True, "ratios": ratios,
            "pct": [(ratio - 1.0) * 100.0 for ratio in ratios],
            "note": "", "first": ratios[0], "last": ratios[-1]}


def _overlay_payload(ctx: Any) -> dict[str, Any] | None:
    """`chart.overlay`：`overlay_ratios()` 的结果 + 指数名（没有代码之外的私货）。"""
    spec = getattr(ctx, OVERLAY_ATTR, None)
    if not spec:
        return None
    code = str(spec.get("index") or "")
    label = str(spec.get("label") or OVERLAY_LABELS.get(code) or code)
    payload: dict[str, Any] = {"index": code, "label": label, "covered": False,
                               "base_index": 0, "ratios": [], "pct": [],
                               "first": None, "last": None, "note": ""}
    session = current_session(ctx)
    revealed = session.bars if session.opened else []
    if not revealed:
        payload["note"] = "还没开局"
        return payload
    pairs = _index_closes(ctx, code)
    if not pairs:
        payload["note"] = "资源库里没有这只指数的日线"
        return payload
    got = overlay_ratios([bar.date for bar in revealed], pairs)
    payload.update(got)
    return payload


def _cmd_chart_overlay(ctx: Any, args: dict[str, Any]) -> None:
    """开/关大盘对照（`index=null` 关闭）。

    「开着但这段没覆盖」照样留着开关（快照里 `covered=false` + `note`），由界面把
    原因显示出来 —— 只有**资源库里根本没有这只指数**才算命令失败。
    """
    raw = args.get("index")
    code = str(raw).strip() if raw not in (None, "") else ""
    if not code:
        setattr(ctx, OVERLAY_ATTR, None)
        return
    if getattr(ctx, "resource", None) is None:
        raise KernelError("RESOURCE_MISSING",
                          "找不到行情资源库：设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁")
    if not _index_closes(ctx, code):
        raise KernelError("INDEX_MISSING", f"资源库里没有这只指数的日线：{code}")
    setattr(ctx, OVERLAY_ATTR, {"index": code, "label": OVERLAY_LABELS.get(code, code)})


# ---------------------------------------------------------------- 分区

def _session_section(ctx: Any) -> dict[str, Any]:
    return current_session(ctx).snapshot()


def _account_section(ctx: Any) -> dict[str, Any]:
    """账户默认值（持仓/成本/T+1 归票 06；`stop_price` 由本票的 `mark.stop` 管）。

    现金用**开局那一刻的** `Settings`（`Session.settings`）：设置页改的是「下一局」
    的默认参数，`settings.update` 一改就把正在跑的这一局的钱数改了，那是 bug
    （票 12 的用例 `settings change does not touch the running session` 钉着这条）。
    """
    session = current_session(ctx)
    settings = session.settings if session.opened else getattr(ctx, "settings", None)
    cash = float(getattr(settings, "initial_cash", 100000.0))
    return {
        "cash": cash,
        "equity": cash,
        "long": {"qty": 0, "cost": 0.0, "frozen": 0},
        "short": {"qty": 0, "cost": 0.0},
        "stop_price": stop_price(ctx),
    }


def _chart_section(ctx: Any) -> dict[str, Any]:
    session = current_session(ctx)
    revealed = session.bars
    hide_date = bool(session.snapshot().get("hide_date", True))
    bars = [{"t": "" if hide_date else _fmt(bar.date),
             "o": float(bar.open), "h": float(bar.high),
             "l": float(bar.low), "c": float(bar.close),
             "v": float(bar.volume)} for bar in revealed]
    total = len(bars)
    return {
        "period": periods.DEFAULT_PERIOD,
        # 全显示：可见 = 全部已揭示（缩放在票 05）
        "zoom": {"visible": total, "total": total, "pct": 100.0},
        "indicators": {"main": indicators.DEFAULT_MAIN,
                       "sub": indicators.DEFAULT_SUB, "params": {}},
        "bars": bars,
        "overlay": _overlay_payload(ctx),
        "markers": [],
        "annotations": _annotations_for(ctx),
        "ruler": _ruler_payload(ctx),
    }


def _fmt(date: int) -> str:
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def build(ctx: Any) -> dict[str, Any]:
    return {
        "session": _session_section(ctx),
        "account": _account_section(ctx),
        "chart": _chart_section(ctx),
        "trades": trades_section(ctx),
        "dialogs": {"order": None, "note": None, "confirm": _pending_confirm(ctx)},
    }


def trades_section(ctx: Any) -> list[dict[str, Any]]:
    """成交明细（`docs/03` §7 的 `trades`）：**实际成交归票 06/07**。

    在那之前恒空 —— `tools.trade_history`（票 13）也读这里，只此一份，别另建。
    06/07 落地时把成交挂到 `Session.trades`（list[dict]）即可自动流到两个窗口。
    """
    session = current_session(ctx)
    rows = getattr(session, "trades", None) or []
    return [dict(row) for row in rows if isinstance(row, dict)]


# ---------------------------------------------------------------- train.start

def _clean_args(args: dict[str, Any]) -> dict[str, Any]:
    """`args` → `Settings` 字段；只认 15 项里的名字，未知键忽略（界面别塞私货）。"""
    fixed = dict(TRAIN_START_MAP)
    out: dict[str, Any] = {}
    for name, value in args.items():
        field = fixed.get(name, name)
        if field in config.FIELD_META:
            out[field] = value
    return out


def _merged_settings(ctx: Any, args: dict[str, Any]) -> config.Settings:
    base = getattr(ctx, "settings", None)
    payload = base.to_dict() if hasattr(base, "to_dict") else {}
    payload.update(_clean_args(args))
    return config.Settings.from_dict(payload)


def _cmd_train_start(ctx: Any, args: dict[str, Any]) -> None:
    """开局：先确认数据装得下，再换状态（票面判据「不出现进场才发现没数据」）。"""
    state = getattr(ctx, "state", None)
    if state is not None and state.phase != "idle":
        raise KernelError("BAD_PHASE", "已经在一局里了，先结束或放弃这一局")
    pack = _pack(ctx)
    if pack is None:
        raise KernelError("RESOURCE_MISSING",
                          "找不到行情资源库：设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁")
    settings = _merged_settings(ctx, args)
    symbol = args.get("symbol")
    session = current_session(ctx)
    session.open(settings, pack, seed=getattr(ctx, "seed", None),
                 symbol=str(symbol) if symbol else None)      # 失败 → DATA_NOT_READY，phase 不变
    _set_confirm(ctx, None)
    if state is not None:
        state.start()


# ---------------------------------------------------------------- nav.back / finish

def _cmd_nav_back(ctx: Any, args: dict[str, Any]) -> None:
    """回主界面：训练中**只问不动**（三个选项回到内核的是 `train.finish`）。"""
    state = getattr(ctx, "state", None)
    if state is not None and state.phase == "training":
        asked = state.back_home()
        _set_confirm(ctx, {
            "title": CONFIRM_TITLE,
            "text": asked.get("text") or CONFIRM_TEXT,
            "choices": list(asked.get("choices") or CONFIRM_CHOICES),
            "phase": state.phase,
        })
        return
    _set_confirm(ctx, None)
    if state is not None:
        state.back_home()


def _cmd_train_finish(ctx: Any, args: dict[str, Any]) -> None:
    """确认框的三选一：`continue` 留下、`abandon` 放弃、`settle` 结算（票 09 接手）。"""
    choice = str(args.get("choice") or "")
    if choice not in CONFIRM_CHOICES:
        raise KernelError("BAD_CHOICE", f"无效的选择：{choice}")
    state = getattr(ctx, "state", None)
    _set_confirm(ctx, None)
    if choice == "abandon":
        current_session(ctx).close()
        if state is not None:
            state.reset()
        return
    if choice == "continue":
        return
    # settle：结算屏、统计、存档全归票 09；本票只保证这个选择能回到内核
    return


# ---------------------------------------------------------------- replay.next

def _cmd_replay_next(ctx: Any, args: dict[str, Any]) -> None:
    """推进一根（播放/暂停/速度归票 05）。"""
    state = getattr(ctx, "state", None)
    session = current_session(ctx)
    if state is not None and state.phase != "training":
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    session.next_bar()


# ---------------------------------------------------------------- 注册

COMMANDS = ("train.start", "nav.back", "train.finish", "replay.next",
            "mark.annotation", "mark.ruler", "mark.stop", "chart.overlay")


def install() -> None:
    """把本文件接的命令挂上（幂等；别的票接同一命令时后注册的生效）。"""
    bridge.register("train.start", _cmd_train_start)
    bridge.register("nav.back", _cmd_nav_back)
    bridge.register("train.finish", _cmd_train_finish)
    bridge.register("replay.next", _cmd_replay_next)
    # 票 13（右键层）
    bridge.register("mark.annotation", _cmd_mark_annotation)
    bridge.register("mark.ruler", _cmd_mark_ruler)
    bridge.register("mark.stop", _cmd_mark_stop)
    bridge.register("chart.overlay", _cmd_chart_overlay)


install()

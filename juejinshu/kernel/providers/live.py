"""`session` / `account` / `chart` / `trades` / `dialogs` 五个分区 + 开局/推进/周期/指标命令。

票 04 接 session + chart（日线）+ `train.start` / `nav.back` / `replay.next` /
`train.finish`；票 05 接播放与 zoom，票 06 接 account，票 07 接 dialogs + trades，
票 04 接 session + chart（日线）+ `train.start` / `nav.back` / `replay.next` /
`train.finish`；票 05 接播放与 zoom，票 06 接 account，票 07 接 dialogs + trades，
**票 08 接周期与指标**（`chart.period` / `chart.indicator`），票 10 接 markers，
票 13 接 `chart.annotations / ruler / overlay / stop` 与 `mark.*`。
## 复盘态只读（票 02，`docs/02` §7.5、`adr/0011`）

**从存档进的复盘**下**交易与推进**一律关掉：`require_writable(ctx, "<cmd>")` 一处判定，
订单 / 推进 / 调速 / 结算 / 删成交 / 止损各自在入口调一次，拒绝文案逐字
`复盘只能看：交易与推进已关闭`。只读的是**账本与游标**，不是整个界面：缩放 / 周期 /
指标 / 理由 / 标注 / 尺子 / 点行跳转 / 导出 CSV / 存档 / 退出复盘照常可用
（`chart.zoom` 因此走 `_require_chartable()` 而不是 `_require_training()`）。

**判据是「从存档进的复盘」（`review.active`），不是 `phase == "reviewing"`**：结算屏也停在
`reviewing`，但那是这一局刚算出来的账本，`docs/02` §5 明写交易记录每行末尾的「删」点了就删
—— 一刀切会把结算屏的删成交也拒掉（评审实测）。除 `trade.delete` 之外的八条在结算屏
维持原口径（同一个 `BAD_PHASE` + 同一句文案）。

## 硬隔离（`docs/03` §10）

* `chart.bars` **只给已揭示部分**（`Session.bars` 是唯一裁剪点），末根 = 当前根；
* 周/月/分钟周期都在这个裁剪结果上再做聚合 —— 训练中切到周/月时，最后一根只用到
  游标日为止的日线（`docs/04` §4.2 的双盲泄漏点，见 `_chart_bars()`）；
* 指标只喂**图表上那一段 bars**（同样不含未来），所以 `MACD` 的末值恒等于
  「只喂已揭示 bars」现算的结果；
* 隐藏日期时 `chart.bars[].t` 与 `session.bar.time` 都置 `""`；
* 训练中 `session.symbol` 恒为 `null`，真代码只留在 `Session.code` 里（内核内部用）。

## 命令

`docs/03` §5：`train.start(cash,span_days,allow_short,hide_date,hide_name,random_pick,symbol?)`、
`nav.back`（训练中只问不动）、`replay.next`（推进一根）、`train.finish(choice)`、
`chart.period(period)`、`chart.indicator(slot, key, params?)`。
15 项参数 = `ctx.settings` 逐项被 `args` 覆盖，**只对那一局生效、不写回设置**（`docs/02` §6）。

## 周期与指标的选择落哪

`cache/config.json` 的 `ui_state.chart` 段（`period` / `main` / `sub` / `params`）——
`core.config.Settings` 的 15 项字段名一个都不动（那是票 12 的地盘），坏值逐项回退默认。

票 13 的四条（右键层，§5 的 `mark.annotation` / `mark.stop` / `chart.overlay` +
本票新增的 `mark.ruler`，见 `docs/03` 的「只增不改」）：

| cmd | args | 落点 |
|---|---|---|
| `mark.annotation` | `index, text`（空文本 = 删） | `<JJS_ROOT>\annotations.json` → `chart.annotations`；有档可写时写回明细的 `annotations`（每条可带 `date`） |
| `mark.ruler` | `index1, price1, index2, price2, metric(wave/measure)` | `chart.ruler`（内存，保留到下一次量度） |
| `mark.stop` | `price` 或 `null` | `account.stop_price`（内存） |
| `chart.overlay` | `index` 或 `null` | `chart.overlay`（归一化到同一窗口起点） |

**标注落盘的形状**：`{"version":1,"notes":[{id,code,index,text,date,source,created}]}` ——
`code` 只在文件里（内核内部用），快照只给 `{index,text}`；同一只票的同一根再标就
覆盖（v1 `annotations.py` 的 upsert 直觉），这样「一根 K 线一段标注」不会堆成一屏。
`date`（可选，`YYYYMMDD`）是那一根的真日期：`index` 只是**写它的那一刻那个周期**的数组
下标，换周期就对不上，读侧有 `date` 就按它重算当前周期的位置（`_map_annotations`）。
"""
from __future__ import annotations

import bisect
import datetime
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence
from ...core import config, paths, store
from ...core.errors import KernelError
from ...core.state import CONFIRM_CHOICES, CONFIRM_TEXT
from ...core.store import append_log, read_json, write_json_atomic
from ...domain import archive
from ...domain import blind, csvio, indicators, periods, session as session_mod, trading
from .. import bridge

# 会话与数据包挂在 `ctx` 上：一个内核一局、一份 pack（`api.py` 不动，`docs/03` §2）
SESSION_ATTR = "_jjs_live_session"
PACK_ATTR = "_jjs_live_pack"
CONFIRM_ATTR = "_jjs_confirm"
CHART_STATE_ATTR = "_jjs_chart_state"
CHART_CACHE_ATTR = "_jjs_chart_cache"
HEAL_STAMP_ATTR = "_jjs_chart_state_stamp"
#: 票 13：止损位 / 尺子结果 / 大盘对照 / 标注文件缓存（都挂在 `ctx` 上，重启即失）
STOP_ATTR = "_jjs_stop_price"
RULER_ATTR = "_jjs_ruler"
OVERLAY_ATTR = "_jjs_overlay"
NOTES_ATTR = "_jjs_notes_cache"
#: 票 07：下单框的当前一单（`dialogs.order`）与它的序号
ORDER_ATTR = "_jjs_order_dialog"
ORDER_SEQ_ATTR = "_jjs_order_seq"
#: 票 10：理由气泡（`dialogs.note`）与最近一次 CSV 的落盘路径（`settlement.csv_path`）
NOTE_ATTR = "_jjs_note_dialog"
CSV_PATH_ATTR = "_jjs_csv_path"

#: 多久跟盘比一次「我们的 `ui_state` 还在不在」（秒）；`config.save()` 会整份重写配置
HEAL_INTERVAL = 3.0

#: 分钟周期一次给多少根（`docs/02` §4：切到 5 分钟要能往左翻 ≥ 240 根）
MINUTE_CONTEXT_BARS = 480
#: 各分钟周期每天最多几根（算「要读几天 5 分钟」用；`docs/04` §4.1 的桶数）
BARS_PER_DAY = {"5m": 48, "15m": 16, "30m": 8, "60m": 4, "120m": 2}
#: 主图 / 量窗 / 副图的高度比（`docs/02` §4，界面照这个切）
PANEL_RATIO = {"main": 60, "vol": 13, "sub": 27}
CHART_CACHE_LIMIT = 8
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
#: 「结束并结算」按下的那一下问的三选一（票 09；`docs/02` §5「结束三选一」）
FINISH_TITLE = "结束这一局？"


# ---------------------------------------------------------------- 会话与数据包

def current_session(ctx: Any) -> session_mod.Session:
    """本内核的会话（没有就建一个未开局的）。票 06/07/09 从这里拿同一份状态。"""
    got = getattr(ctx, SESSION_ATTR, None)
    if got is None:
        got = session_mod.Session(getattr(ctx, "settings", None))
        setattr(ctx, SESSION_ATTR, got)
    return got


def _pack(ctx: Any) -> Any:
    """`periods.directory_pack(lib)` —— `docs/03` §2 的唯一取数入口（8 个周期都走它）。"""
    lib = getattr(ctx, "resource", None)
    if lib is None:
        return None
    cached = getattr(ctx, PACK_ATTR, None)
    if cached is None or getattr(cached, "lib", None) is not lib:
        cached = periods.directory_pack(lib)
        setattr(ctx, PACK_ATTR, cached)
        # 换库就把周期缓存一起扔掉：缓存 key 里带 `id(pack)`，而缓存证明不了这个 id
        # 还属于同一个 pack（旧 pack 被回收后新 pack 可能占到同一地址），
        # 命中就会把**另一个资源库**的 bars 画出来（评审 N7）。
        setattr(ctx, CHART_CACHE_ATTR, {})
    return cached


def _pending_confirm(ctx: Any) -> dict[str, Any] | None:
    got = getattr(ctx, CONFIRM_ATTR, None)
    return dict(got) if got else None


def _set_confirm(ctx: Any, payload: dict[str, Any] | None) -> None:
    setattr(ctx, CONFIRM_ATTR, payload)


# ---------------------------------------------------------------- 周期/指标的选择（本机配置）

def _config_path(ctx: Any) -> Path:
    return Path(getattr(ctx, "root", ".")) / "config.json"


def _read_config(ctx: Any) -> dict[str, Any]:
    data = read_json(_config_path(ctx), dict)
    return data if isinstance(data, dict) else {}


def _stored_chart(raw: dict[str, Any]) -> dict[str, Any]:
    ui = raw.get("ui_state")
    chart = ui.get("chart") if isinstance(ui, dict) else None
    return chart if isinstance(chart, dict) else {}


def _load_chart_state(ctx: Any) -> dict[str, Any]:
    """`config.json` 的 `ui_state.chart` → 校验过的选择；坏值逐项回退默认。"""
    stored = _stored_chart(_read_config(ctx))
    period = stored.get("period")
    if period not in periods.PERIODS:
        period = periods.DEFAULT_PERIOD
    main = stored.get("main")
    if main not in indicators.MAIN_KEYS:
        main = indicators.DEFAULT_MAIN
    sub = stored.get("sub")
    if sub not in indicators.SUB_KEYS:
        sub = indicators.DEFAULT_SUB
    given = stored.get("params")
    given = given if isinstance(given, dict) else {}
    params = {}
    for key in (main, sub):
        mine = given.get(key)
        params[key] = indicators.params_for(key, mine if isinstance(mine, dict) else None)
    return {"period": period, "main": main, "sub": sub, "params": params}


def chart_state(ctx: Any) -> dict[str, Any]:
    """当前周期与指标（快照与命令共用；进程内只读一次盘，命令时更新）。"""
    got = getattr(ctx, CHART_STATE_ATTR, None)
    if got is None:
        got = _load_chart_state(ctx)
        setattr(ctx, CHART_STATE_ATTR, got)
        setattr(ctx, HEAL_STAMP_ATTR, time.monotonic())
        return got
    _heal_chart_state(ctx, got)
    return got


def _chart_payload(state: dict[str, Any]) -> dict[str, Any]:
    return {"period": state["period"], "main": state["main"], "sub": state["sub"],
            "params": {key: dict(value) for key, value in state["params"].items()}}


def _heal_chart_state(ctx: Any, state: dict[str, Any]) -> None:
    """把被别的写者整份重写掉的 `ui_state` 补回去（兜底层，不是主路径）。

    根因已修：`core.config.save()` 现在保留非 `Settings` 段（v0 的回归测试钉着），
    票 12 的「保存设置」不会再抹掉 `ui_state.chart`。这里留一层保底：每
    `HEAL_INTERVAL` 秒比一次盘，段没了（且我们手里还有选择）就补写回去。
    只补「缺失」不覆盖「已有」：万一将来有第二个写者，以盘为准，不自作聪明。
    """
    now = time.monotonic()
    if now - float(getattr(ctx, HEAL_STAMP_ATTR, 0.0)) < HEAL_INTERVAL:
        return
    setattr(ctx, HEAL_STAMP_ATTR, now)
    if _stored_chart(_read_config(ctx)):
        return
    _persist_chart_state(ctx, state)


def _persist_chart_state(ctx: Any, state: dict[str, Any]) -> None:
    """写回 `config.json` 的 `ui_state.chart`（保留文件里其它键；写不进去只记日志）。"""
    raw = _read_config(ctx)
    ui = raw.get("ui_state")
    ui = dict(ui) if isinstance(ui, dict) else {}
    ui["chart"] = _chart_payload(state)
    raw["ui_state"] = ui
    try:
        write_json_atomic(_config_path(ctx), raw)
    except OSError as exc:
        append_log(f"[WARN] 写不了图表选择（{_config_path(ctx)}）：{exc}")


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


# ---------------------------------------------------------------- 票 04：复盘写回的落点
#: 复盘态下这一屏绑着的那条存档的标注副本：`{"number": n, "rows": [{index,text}]}`。
#: 内存里留一份（写盘成功才更新、失败回滚）：4 Hz 轮询不该每帧重读明细 JSON。
REVIEW_ANNOTS_ATTR = "_jjs_review_annots"
#: 写盘失败的那半句中文（`docs/02` §7.5「自动写回失败时给一条中文提示」逐字）
WRITE_FAILED_TEXT = archive.WRITE_FAILED_TEXT


def _review_target(ctx: Any) -> tuple[Path, Any] | None:
    """看盘态下这一屏绑着的那条存档：`(records 目录, Record)`；没有档 → `None`。

    两条入口都算「有档可写」（票 04，lead 2026-11-22 裁决①）：

    * **从存档进的复盘**：`review.active`（`providers/home.py` 的 `review_state`）；
    * **结算屏「回看 K 线」**（`reviewing` 但没有 `review` 分区）：结算里那条
      `archive.save` 已经把档号绑在 `ctx` 上，`bound_archive()` 用同一份指纹认档。
      以前这里只认第一条，于是结算屏改的理由/标注只落在内存里 —— 用户以为存上了，
      其实就是静默丢改动。

    返回**认出来的 `Record`**（不是档号字符串）：写回要靠它的 `FileName` 找实际那份明细，
    交给 `archive` 的公开函数用，别再拼 `"B3"` 让下游解析回来（评审：别做字符串往返）。

    两条都拿不到（理论上只有「结算写档失败」、或者柜子里那条档被删了）才退回内存态；
    训练中不走这里，仍只写 `annotations.json`（票面判据 2：一处判断、不双写）。
    """
    state = getattr(ctx, "state", None)
    if str(getattr(state, "phase", "")) != "reviewing":
        return None
    from . import home as home_provider                # noqa: PLC0415 — 避免 import 环

    directory = home_provider.records_dir(ctx)
    got = home_provider.review_state(ctx)
    number = got.get("number") if isinstance(got, dict) else None
    if number is None:
        session = current_session(ctx)
        if not getattr(session, "opened", False):
            return None
        number = home_provider.bound_archive(ctx, session)
        if number is None:
            return None
    record = archive.find_record(directory, number)
    if record is None:
        # 读档之后这一条被删掉了（抽屉里删的）：没有可写回的落点，宁退回内存态，
        # 也不往一个已经不存在的档里写。
        return None
    return (directory, record)


def _write_failed(exc: OSError) -> KernelError:
    """复盘写盘失败的统一出口：`ARCHIVE_FAILED` + 「这次改动没存上：<原因>」。"""
    append_log(f"[ERROR] 复盘写回失败：{exc}")
    return KernelError("ARCHIVE_FAILED", f"{WRITE_FAILED_TEXT}：{exc}")


def _set_review_annotations(ctx: Any, number: int,
                           rows: Sequence[dict[str, Any]]) -> None:
    setattr(ctx, REVIEW_ANNOTS_ATTR,
            {"number": int(number), "rows": [dict(row) for row in rows]})


def _review_annotations(ctx: Any, directory: Path,
                        record: Any) -> list[dict[str, Any]]:
    """这一档明细里的标注（按档号缓存；写盘成功之后由调用方刷新这份缓存）。"""
    cache = getattr(ctx, REVIEW_ANNOTS_ATTR, None)
    if isinstance(cache, dict) and int(cache.get("number") or -1) == int(record.number):
        return [dict(row) for row in cache.get("rows") or ()]
    rows: list[dict[str, Any]] = []
    try:
        detail = archive.load_detail(directory, record)
        if isinstance(detail, dict):
            rows = archive.detail_annotations(detail)
    except (KernelError, OSError) as exc:               # 读不出来按「没有标注」，不崩
        append_log(f"[WARN] 读不出 {record.label} 的标注：{exc}；当作没有")
    _set_review_annotations(ctx, record.number, rows)
    return [dict(row) for row in rows]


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
        note = {
            "id": str(row.get("id") or ""),
            "code": str(row.get("code") or ""),
            "index": index,
            "text": str(row.get("text") or ""),
            "source": str(row.get("source") or ANNOT_SOURCE),
            "created": str(row.get("created") or ""),
        }
        try:
            date = int(row.get("date") or 0)          # 可选：那一根的真日期（老数据没有）
        except (TypeError, ValueError):
            date = 0
        if date:
            note["date"] = date
        notes.append(note)
    payload = {"version": int(raw.get("version") or ANNOT_SCHEMA), "notes": notes}
    setattr(ctx, NOTES_ATTR, (stamp, payload))
    return payload


def _save_notes(ctx: Any, payload: dict[str, Any]) -> None:
    store.write_json_atomic(_annotations_path(ctx), payload)
    setattr(ctx, NOTES_ATTR, None)          # 下一次读重新按 mtime 取


def _chart_index_of_date(date: int, bars: Sequence[Any], period: str) -> int | None:
    """`date`（`YYYYMMDD`）在**当前周期**的 `chart.bars` 里是第几根（标注按日期映射用）。

    机制与 `_chart_index_of()` 同一套：

    * 分钟级：取该交易日的**最后一根**（一条日线级的标注没有「哪一分钟」可言）；
    * 日线 / 周 / 月：找第一根 `date >= 标注日` —— 日线上就是那一天自己，周/月线上是
      含那一天的那一组（聚合根的 `date` = 组内最后一个交易日）；
    * 那一天不在窗口里（滚出去了 / 换库了）→ `None`，图上不摆。
    """
    target = int(date or 0)
    if not target:
        return None
    if periods.is_minute(period):
        hit = None
        for position, bar in enumerate(bars):
            if int(getattr(bar, "date", 0) or 0) == target:
                hit = position
        return hit
    for position, bar in enumerate(bars):
        if int(getattr(bar, "date", 0) or 0) >= target:
            return position
    return None


def _map_annotations(rows: Sequence[dict[str, Any]], bars: Sequence[Any],
                     period: str) -> list[dict[str, Any]]:
    """`[{index,text,date?}]` → 快照的 `chart.annotations`（`[{index,text}]`）。

    下标口径 = **当前周期** `chart.bars` 的数组下标：

    * 有 `date`：按日期重新映射（`_chart_index_of_date`）—— `index` 是写它的那一刻那个
      周期的下标，直接拿来用在别的周期上会落到别的根（评审实测：1d 标的那根切到 5m
      再回 1d 就可能被越界滤掉）；
    * 没有 `date`（老数据）：`index` 原样用，只按当前周期的根数做越界过滤。
    """
    out: list[dict[str, Any]] = []
    last = len(bars) - 1
    for row in rows or ():
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        date = int(row.get("date") or 0)
        position = (_chart_index_of_date(date, bars, period) if date
                    else int(row["index"]))
        if position is None or not 0 <= int(position) <= last:
            continue
        out.append({"index": int(position), "text": text})
    out.sort(key=lambda row: row["index"])
    return out


def _annotations_for(ctx: Any, bars: Sequence[Any], period: str) -> list[dict[str, Any]]:
    """当前会话那只票的标注（`chart.annotations`：只给 `{index,text}`，不给代码）。

    落点两条路（票面判据 2，一处判断、不双写）：

    * **有档可写的看盘态**（从存档进的复盘 + 结算屏「回看 K 线」）→ 这一条明细顶层的
      `annotations`（改完立刻写回同一条档）；
    * 训练中（以及结算没写档）→ `annotations.json`（票 13 的全局缓存，按代码分）。

    两边都过 `_map_annotations()`：有 `date` 的按当前周期重算下标，没有的原样用。
    """
    session = current_session(ctx)
    if not session.opened or not session.code:
        return []
    target = _review_target(ctx)
    if target is not None:
        directory, record = target
        return _map_annotations(_review_annotations(ctx, directory, record), bars, period)
    rows = [{"index": note["index"], "text": note["text"], **(
                 {"date": note["date"]} if note.get("date") else {})}
            for note in _notes(ctx)["notes"]
            if note["code"] == session.code
            and note["source"] == ANNOT_SOURCE
            and note["text"]]
    return _map_annotations(rows, bars, period)


def _bar_date_at(ctx: Any, index: int) -> int | None:
    """**当前周期** `chart.bars[index]` 的真日期（`YYYYMMDD`）；取不到 → `None`。

    写标注时把它一起落到 `annotations[].date`：`index` 只在写它的那个周期里有意义，
    日期才是跨周期能对上的那个。`chart.bars` 里没有日期（还没开局 / 降级复盘的空图）
    就不写这个键 —— 与老数据同一条读法。
    """
    session = current_session(ctx)
    bars = _chart_bars(ctx, session, chart_state(ctx)["period"])
    position = int(index)
    if 0 <= position < len(bars):
        return int(getattr(bars[position], "date", 0) or 0) or None
    return None


def _cmd_mark_annotation(ctx: Any, args: dict[str, Any]) -> None:
    """写/删一根 K 线的文字标注（空文本 = 删掉那一条）。

    **看盘态写回这一条存档（票 04）**：先算出写后的列表，一点没变就一个字节都不写；
    变了才 `archive.update_detail`（只碰这一个文件），写盘成功之后才换掉内存里那份
    副本 —— 失败时把副本回滚成写盘前的样子，再抛「这次改动没存上：<原因>」。
    训练中没有档号，仍走 `annotations.json`（票 13）。

    **写的时候顺手记下这一根的真日期**（`date`）：下标只在当前周期里成立，换周期就错位
    （评审实测）。`index` 的合法范围按**当前周期**的根数算 —— 标注的是眼前这张图上的那根。
    """
    session = current_session(ctx)
    if not session.opened or not session.code:
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    bars = _chart_bars(ctx, session, chart_state(ctx)["period"])
    last = max(0, len(bars) - 1)
    try:
        index = int(args.get("index"))
    except (TypeError, ValueError):
        raise KernelError("BAD_ARGS", "标注要先选中一根 K 线") from None
    if index < 0 or index > last:
        raise KernelError("BAD_ARGS", f"标注位置超出已揭示的 K 线（0~{last}）")
    text = str(args.get("text") or "").strip()
    date = _bar_date_at(ctx, index)
    target = _review_target(ctx)
    if target is not None:
        directory, record = target
        before = _review_annotations(ctx, directory, record)
        # 同根覆盖 / 空文本删 / 排序只有 `archive.set_detail_annotation` 一份实现，
        # 这里拿它算「写后会变成什么」，没变就一个字节都不写（评审：upsert 不许写两遍）。
        after = archive.set_detail_annotation(
            {archive.ANNOTATIONS_KEY: before}, index, text, date)
        if after == before:
            return                                   # 写了等于没写：不碰盘、不动 mtime
        try:
            detail = archive.update_detail(
                directory, record.number,
                lambda row: archive.set_detail_annotation(row, index, text, date))
        except KernelError:
            raise
        except OSError as exc:
            _set_review_annotations(ctx, record.number, before)   # 回滚：图上不留没存上的字
            raise _write_failed(exc) from None
        _set_review_annotations(ctx, record.number, archive.detail_annotations(detail))
        return
    payload = _notes(ctx)
    kept = [note for note in payload["notes"]
            if not (note["code"] == session.code and note["source"] == ANNOT_SOURCE
                    and (int(note["date"]) == int(date) if date and note.get("date")
                         else note["index"] == index))]
    if text:
        note = {
            "id": uuid.uuid4().hex[:12],
            "code": session.code,
            "index": index,
            "text": text,
            "source": ANNOT_SOURCE,
            "created": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        if date:
            note["date"] = int(date)
        kept.append(note)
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
    require_writable(ctx, "mark.stop")             # 票 02：复盘不改交易状态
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

# ---------------------------------------------------------------- 票 07：下单框

#: 四条 side 的中文短标签（界面标题用；`action` 的四字名归 `trading.ACTIONS`，别混）
ORDER_LABELS = {"buy": "买入", "sell": "卖出", "short": "开空", "cover": "平空"}
#: `trades[]` 行的键（`docs/03` §7；真日期/真代码不进快照 —— `docs/03` §10）
TRADE_KEYS = ("seq", "index", "time", "action", "price", "qty", "amount",
              "fees", "fee_total", "cash_after", "pnl", "reason")


def order_dialog(ctx: Any) -> dict[str, Any] | None:
    """当前开着的那一单（`dialogs.order`；没有就是 `None`）。"""
    got = getattr(ctx, ORDER_ATTR, None)
    return dict(got) if got else None


def _order_payload(ctx: Any, side: str, *, qty: Any, price: Any, max_qty: Any,
                   error: dict[str, Any] | None = None,
                   seq: int | None = None, blocked: bool = False) -> dict[str, Any]:
    """一单的载荷（`docs/03` §7 的 `dialogs.order`）。

    `seq` 每开一次框 +1：界面靠它判断「要不要把默认值填回输入框」——4 Hz 轮询里
    每次都回填会把用户刚敲的数量擦掉。提交失败时 `seq` 不变、只换 `error`。
    `blocked=True` = 这一单**根本下不了**（做空关闭 / 到期 / 没有可平的仓）：
    界面据此把输入框与提交键置灰，原因用 `error.text` 当 `title`（`docs/03` §11）。
    """
    if seq is None:
        seq = int(getattr(ctx, ORDER_SEQ_ATTR, 0)) + 1
        setattr(ctx, ORDER_SEQ_ATTR, seq)
    return {"seq": int(seq), "side": side, "label": ORDER_LABELS.get(side, ""),
            "qty": int(qty or 0), "price": float(price or 0.0),
            "max_qty": int(max_qty or 0), "error": dict(error) if error else None,
            "blocked": bool(blocked)}


def _set_order_dialog(ctx: Any, payload: dict[str, Any] | None) -> None:
    setattr(ctx, ORDER_ATTR, payload)


def _current_price(session: Any) -> float:
    try:
        return float(session.price())
    except (KernelError, TypeError, ValueError):
        return 0.0


def _cmd_order_open(ctx: Any, args: dict[str, Any]) -> None:
    """开下单框：默认量 = 内核算的最大可买/可卖，默认价 = 当前 close。

    这一单**根本下不了**（做空关闭 / 到期 / 没有可平的仓）时，框照样弹出来，原因写在
    框里（`dialogs.order.error` = 错误码 + 中文文案，`docs/03` §11），命令本身仍失败 ——
    界面按 `error.text` 说话，账与成交一动不动。
    """
    require_writable(ctx, "order.open")            # 票 02：复盘态只读
    session = _require_training(ctx)
    side = str(args.get("side") or "").strip()
    if side not in trading.SIDES:
        raise KernelError("BAD_REQUEST", f"没有这个方向：{side or '（空）'}")
    try:
        intent = session.order_intent(side)
    except KernelError as exc:
        _set_order_dialog(ctx, _order_payload(
            ctx, side, qty=0, price=_current_price(session), max_qty=0,
            error={"code": exc.code, "text": exc.text}, blocked=True))
        raise
    _set_order_dialog(ctx, _order_payload(ctx, side, qty=intent["qty"],
                                          price=intent["price"],
                                          max_qty=intent["max_qty"]))


def _cmd_order_submit(ctx: Any, args: dict[str, Any]) -> None:
    """提交一单（框里的数量/价格）：成交后框关掉，被拒时框**留着**并把原因写进去。

    参数缺省取框里的值（`order.submit {}` 等于「照框里填的提交」）；`price` 缺省 =
    当前 close（`docs/04` §2.1）。
    """
    require_writable(ctx, "order.submit")          # 票 02：复盘态只读
    session = _require_training(ctx)
    dialog = getattr(ctx, ORDER_ATTR, None) or {}
    side = str(args.get("side") or dialog.get("side") or "").strip()
    qty = args.get("qty", dialog.get("qty"))
    price = args.get("price", dialog.get("price"))
    if price in (None, ""):
        price = dialog.get("price")
    try:
        session.submit_dialog(side, qty, price)
    except KernelError as exc:
        if dialog:
            payload = dict(dialog)
            payload["error"] = {"code": exc.code, "text": exc.text}
            _set_order_dialog(ctx, payload)
        raise
    _set_order_dialog(ctx, None)


def _cmd_order_cancel(ctx: Any, args: dict[str, Any]) -> None:
    """取消/关闭下单框：只把框收掉，**不动账、不产生成交**（幂等）。"""
    _set_order_dialog(ctx, None)


def _cmd_order_hold(ctx: Any, args: dict[str, Any]) -> None:
    """观望（H）：记一次决策，不成交、不动资金（`docs/03` §5）。"""
    require_writable(ctx, "order.hold")            # 票 02：复盘态只读
    _require_training(ctx).hold()


# ---------------------------------------------------------------- 票 10：理由气泡
def note_dialog(ctx: Any) -> dict[str, Any] | None:
    """当前开着的理由气泡（`dialogs.note` = `{seq, text, editing}`；没开就是 `None`）。"""
    got = getattr(ctx, NOTE_ATTR, None)
    return dict(got) if isinstance(got, dict) else None


def _set_note(ctx: Any, payload: dict[str, Any] | None) -> None:
    setattr(ctx, NOTE_ATTR, dict(payload) if payload else None)


def csv_path(ctx: Any) -> str | None:
    """最近一次 `csv.export` 的落盘路径（结算分区的 `csv_path` 读它，票 13 的 `menu.csv` 也读它）。"""
    got = getattr(ctx, CSV_PATH_ATTR, None)
    return str(got) if got else None


def _opened_session(ctx: Any) -> session_mod.Session:
    """理由/删除/导出三类命令的入口：只要**开着局**就行（训练中与复盘态都要能用）。"""
    session = current_session(ctx)
    if not session.opened:
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    return session


def _refresh_settlement(ctx: Any) -> None:
    """改理由/删成交之后，把已算好的结算 payload 重算一遍（票 09 的 `settlement.build`）。

    没结算过就什么都不做；重算失败只记日志 —— 界面下一次轮询读到的还是旧的那份，
    不该因为一次重算把训练/复盘状态搞坏。

    **从存档进的复盘只换买卖点那几行**：14 项是「这一档结束时」的数，与视口无关；
    复盘里 `session.seek(0)` 把视口挪到窗口第 1 根，整份重算会让 `market_value`
    跟着视口一起变（实测 2296 → 2266），而票面判据是「改写前后 14 项逐值相等」。
    结算屏（`review.active == false`）不走这条：那一屏的账本就是这一局刚算出来的，
    删成交之后 14 项必须跟着重算（`docs/02` §5）。
    """
    from ...domain import settlement as settlement_mod   # noqa: PLC0415 — 避免 import 环
    from . import settle as settle_provider            # noqa: PLC0415 — 避免 import 环

    try:
        payload = settle_provider.payload_of(ctx)
        if payload is not None and _is_archive_review(ctx):
            session = current_session(ctx)
            fresh = dict(payload)
            # 为什么只换 markers（不整份重算）：复盘把视口 `seek(0)` 到窗口第 1 根，
            # 整份重算会让 `market_value` 跟着视口走（实测 2296 → 2266）；14 项是「这一档
            # 结束时」的数，要按存档游标算，不能跟着视口漂（票 04 判据「改写前后 14 项逐值相等」）。
            fresh["markers"] = settlement_mod.markers_of(
                getattr(session, "trades", ()) or (),
                start_index=int(getattr(session, "start_index", 0) or 0))
            setattr(ctx, settle_provider.SETTLE_ATTR, fresh)
            return
        settle_provider.rebuild(ctx)
    except Exception as exc:                          # noqa: BLE001 — 重算不是主路径
        append_log(f"[WARN] 重算结算视图失败（{type(exc).__name__}：{exc}）")


def _toast(ctx: Any, text: str) -> None:
    """把一句话送到快照 `ui.toast`（走票 11 的那个提示条，不另起一套）。"""
    from . import home as home_provider                # noqa: PLC0415 — 避免 import 环

    home_provider.toast(ctx, text)


def _cmd_note_open(ctx: Any, args: dict[str, Any]) -> None:
    """点标记 → 展开气泡（`docs/02` §7.2）。

    `seq` 是那一笔成交的序号；`editing=true` 是 PC 的**双击**（气泡里变输入框）。
    契约 `docs/03` §5 只写了 `note.open {seq}`，`editing` 是「只增不改」补的一个可选参数
    —— 不另开一条命令，四态仍由 `dialogs.note.editing` 一个字段表达。
    """
    session = _opened_session(ctx)
    trade = session.find_trade(args.get("seq"))
    _set_note(ctx, {
        "seq": int(trade.get("seq") or 0),
        "text": str(trade.get("reason") or ""),
        "editing": bool(args.get("editing", False)),
    })


def _cmd_note_close(ctx: Any, args: dict[str, Any]) -> None:
    """收起气泡（再点标记 / 点空白都走这条；幂等）。"""
    _set_note(ctx, None)


def _cmd_note_save(ctx: Any, args: dict[str, Any]) -> None:
    """保存理由：写进**那笔成交的 `reason`**（`adr/0005` 单源），然后收起来。

    `seq` 缺省取当前气泡里那一条；文本去掉两端空白（空串 = 清掉理由）。

    **看盘态走存档（票 04）**：从存档进来的复盘、以及结算屏「回看 K 线」，改的都是
    这一条明细的 `trades[].reason`（带 `journal` 就一起更新），写盘成功才动内存 ——
    失败时气泡不收起、会话里那句理由还是原来那句（界面下一帧读到的也是原来那句），
    错误按「这次改动没存上：<原因>」抛给界面。
    """
    session = _opened_session(ctx)
    dialog = note_dialog(ctx) or {}
    seq = args.get("seq", dialog.get("seq"))
    if seq is None:
        raise KernelError("BAD_ARGS", "要保存哪一笔成交的理由？先点开一个气泡")
    session.find_trade(seq)                          # 不存在 → BAD_ARGS，盘与内存都不动
    text = str(args.get("text") or "").strip()
    target = _review_target(ctx)
    if target is not None:
        directory, record = target
        try:
            archive.update_detail(
                directory, record.number,
                lambda detail: archive.set_detail_reason(detail, seq, text))
        except KernelError:
            raise
        except OSError as exc:
            raise _write_failed(exc) from None
    session.set_reason(seq, text)
    _set_note(ctx, None)
    _refresh_settlement(ctx)


def _cmd_trade_delete(ctx: Any, args: dict[str, Any]) -> None:
    """删掉一笔成交（只增不改的新命令）：理由跟着一起消失，账本按剩下的成交重放。

    **结算屏可删**（`docs/02` §5：交易记录每行末尾的「删」点了就删），删完统计重算
    （`_refresh_settlement`）；从存档进的复盘里被只读守卫拒掉（`adr/0011`）。
    """
    require_writable(ctx, "trade.delete")          # 票 02：结算屏可删，存档复盘拒
    session = _opened_session(ctx)
    result = session.delete_trade(args.get("seq"))
    dialog = note_dialog(ctx)
    if dialog and int(dialog.get("seq") or -1) == int(result.get("seq") or -2):
        _set_note(ctx, None)                          # 指着被删那笔的气泡一起收掉
    _refresh_settlement(ctx)
    _toast(ctx, f"已删除成交 #{result.get('seq')}（理由一起删掉）")


# ---------------------------------------------------------------- 票 10：CSV
def _csv_mask(session: Any) -> dict[str, Any] | None:
    """双盲三列的遮罩（`docs/04` §8/§9）：结算后自动不再遮（`finished`）。

    * 代码/名称：`hide_name and not finished` → `隐藏` + 会话假名（`GP########`）；
    * 日期：`hide_date and not finished` → `日期已隐藏`。
    两项各自独立（v1 的 `blind_name` / `blind_date` 就是两个位）。
    """
    settings = session.settings
    finished = bool(getattr(session, "finished", False))
    mask: dict[str, Any] = {}
    if bool(getattr(settings, "hide_name", True)) and not finished:
        mask["code"] = csvio.MASK_CODE
        mask["name"] = session.label
    if bool(getattr(settings, "hide_date", True)) and not finished:
        mask["date"] = csvio.MASK_DATE
    return mask or None


def _symbol_name(ctx: Any, code: str) -> str:
    """真名（CSV 的「股票名称」列；拿不到就给空串，不编）。"""
    resource = getattr(ctx, "resource", None)
    if resource is None or not code:
        return ""
    try:
        return str(blind.symbol_name(resource, code) or "")
    except Exception:                                  # noqa: BLE001 — 名字拿不到就给空串
        return ""


def _cmd_csv_export(ctx: Any, args: dict[str, Any]) -> None:
    """导出成交明细 15 列（`docs/04` §9）。

    不传 `path` 就写到 `<JJS_ROOT>\\exports\\交易记录-<时间戳>.csv`；落盘路径记在
    `settlement.csv_path`（票 13 的 `menu.csv` 读它），同时把一句「已导出：<路径>」
    送到提示条（训练中也看得到路径 —— 那时还没有结算分区）。
    """
    session = _opened_session(ctx)
    raw = args.get("path")
    target = (Path(str(raw)) if isinstance(raw, str) and raw.strip()
              else csvio.default_path(_root(ctx)))
    try:
        written = csvio.export(target, session.trades,
                               name=_symbol_name(ctx, session.code or ""),
                               mask=_csv_mask(session))
    except OSError as exc:
        append_log(f"[WARN] csv.export 写不了 {target}：{exc}")
        raise KernelError("CSV_FAILED", f"导出失败：写不了 {target}（{exc}）") from None
    setattr(ctx, CSV_PATH_ATTR, written)
    append_log(f"[INFO] csv.export → {written}（{len(session.trades)} 笔）")
    _toast(ctx, f"已导出：{written}")


# ---------------------------------------------------------------- 票 10：图上的买卖点
def _chart_index_of(trade: dict[str, Any], bars: list[Any], period: str) -> int | None:
    """这一笔成交在**当前周期**的 `chart.bars` 数组里是第几根（画标记用）。

    * 日线：`chart.bars` 就是已揭示的日线（从绝对 0 起、含左侧 warmup），所以数组下标
      = `trades[].index`（与标注 `chart.annotations[].index`、尺子同一套）；
    * 周/月：聚合根的 `date` = 组内最后一个交易日，找第一根 `date >= 成交日`；
    * 分钟：一条日线级决策没有「哪一分钟」可言，按日期落到**成交日在该周期的最后一根**
      （票 03 的判据：切周期时买卖点按日期映射，不会消失）；成交日不在窗口里才返回
      `None`（图上不摆，气泡照旧可开）。
    """
    if period == "1d":
        position = int(trade.get("index") or 0)
        return position if 0 <= position < len(bars) else None
    target = int(trade.get("date") or 0)
    if periods.is_minute(period):
        hit = None
        for position, bar in enumerate(bars):
            if int(getattr(bar, "date", 0)) == target:
                hit = position
        return hit
    for position, bar in enumerate(bars):
        if int(getattr(bar, "date", 0)) >= target:
            return position
    return None


def _markers(ctx: Any, session: Any, bars: list[Any], period: str) -> list[dict[str, Any]]:
    """`chart.markers[]`（`docs/03` §7 + 票 10 的 `chart_index`）。

    两套下标都给（lead 2026-11-21 定的口径）：

    * `index` = `trades[].index − session.start_index`（窗口相对，和 `session.index`、
      `settlement.markers[].index`、`settle.jump` 同一套；`note.open`/门都用它）；
    * `chart_index` = 这一根在 `chart.bars` 数组里的位置（`chart.js` 只按
      `chart_index − windowInfo().from` 落笔）；算不出来给 `null`（图不画、气泡仍可开）。
    """
    if not getattr(session, "opened", False):
        return []
    note = note_dialog(ctx)
    open_seq = int(note.get("seq") or -1) if note else None
    offset = int(getattr(session, "start_index", 0) or 0)
    rows: list[dict[str, Any]] = []
    for trade in getattr(session, "trades", None) or []:
        if not isinstance(trade, dict):
            continue
        seq = int(trade.get("seq") or 0)
        reason = str(trade.get("reason") or "")
        rows.append({
            "seq": seq,
            "index": max(0, int(trade.get("index") or 0) - offset),
            "chart_index": _chart_index_of(trade, bars, period),
            "side": str(trade.get("side") or ""),
            "price": float(trade.get("price") or 0.0),
            "reason": reason,
            "has_reason": bool(reason.strip()),
            "collapsed": open_seq != seq,
        })
    return rows


# ---------------------------------------------------------------- 分区

def _session_section(ctx: Any) -> dict[str, Any]:
    return current_session(ctx).snapshot()


def _account_section(ctx: Any) -> dict[str, Any]:
    """账户：开局后**照会话的账本**给（票 06 的 `Session.account()`，`docs/04` §2.3）。

    没开局时给默认值：现金取**当前** `Settings`（设置页改的是「下一局」的默认参数，
    给它的正是这份预览）；`stop_price` 由票 13 的 `mark.stop` 管，两处都带上。
    """
    session = current_session(ctx)
    if session.opened:
        payload = dict(session.account())
        payload["stop_price"] = stop_price(ctx)
        return payload
    settings = getattr(ctx, "settings", None)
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
    state = chart_state(ctx)
    period = state["period"]
    hide_date = bool(session.snapshot().get("hide_date", True))
    bars = _chart_bars(ctx, session, period)
    rows = [_bar_row(bar, period, hide_date) for bar in bars]
    total = len(rows)
    return {
        "period": period,
        # 可见窗口归票 05：`bars` 永远是**全量已揭示**（渲染层按 `visible` 截取），
        # 裁剪点只有渲染层一处；`total` 按**当前周期**的根数算 —— 切到 5m 时 480 根
        # 也是「全部已揭示」，跟日线已揭示根数不是一回事（票 08 的聚合）。
        "zoom": session.zoom_view(total),
        "indicators": _indicator_section(bars, state),
        "bars": rows,
        "overlay": _overlay_payload(ctx),
        # 票 10：买卖点标记（有理由时界面画 5px 圆点；`note.open` 的那一条 `collapsed=false`）
        "markers": _markers(ctx, session, bars, period),
        "annotations": _annotations_for(ctx, bars, period),
        "ruler": _ruler_payload(ctx),
    }


def _fmt(date: int) -> str:
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _fmt_minute(date: int, time: int) -> str:
    """`YYYY-MM-DD HH:MM`（`docs/03` §4：分钟周期的时间戳格式）。"""
    return f"{_fmt(date)} {int(time) // 100:02d}:{int(time) % 100:02d}"


# ---------------------------------------------------------------- 周期

def _chart_bars(ctx: Any, session: Any, period: str) -> list[Any]:
    """当前周期的图表 bars（**全部来自已揭示的日线**）。

    * `1d`：`Session.bars`（唯一裁剪点，已按游标裁过）；
    * `1w` / `1M`：把**已裁过的日线**再聚合 —— 未完成的周/月自然只到游标日
      （`date` = 组内最后一个交易日 = 游标日，`close` = 当日日线 close）；
    * `5m/15m/30m/60m/120m`：向数据源要「最近若干天」的 5 分钟，聚合成该周期后
      取尾部 `MINUTE_CONTEXT_BARS` 根（游标日之后一分钟都不读：`end` = 游标日）。
    """
    if not getattr(session, "opened", False):
        return []
    revealed = session.bars
    if period == "1d":
        return revealed
    if period in periods.DAILY_PERIODS:
        return periods.aggregate(revealed, period)
    return _minute_window(ctx, session, period)


def _context_days(period: str) -> int:
    """要读几个交易日的 5 分钟，才够 `MINUTE_CONTEXT_BARS` 根该周期的 bars。"""
    per_day = BARS_PER_DAY.get(period)
    if not per_day:
        return 0
    return -(-MINUTE_CONTEXT_BARS // per_day) + 1      # 向上取整 + 1 天余量（半天市）


def _chart_cache(ctx: Any) -> dict[Any, list[Any]]:
    got = getattr(ctx, CHART_CACHE_ATTR, None)
    if got is None:
        got = {}
        setattr(ctx, CHART_CACHE_ATTR, got)
    return got


def _minute_window(ctx: Any, session: Any, period: str) -> list[Any]:
    """分钟周期的窗口：最近 `_context_days()` 个交易日（含游标日），尾部截到预算根数。

    带一层小缓存：4 Hz 轮询不该每次都重读库 + 重聚合（换成新的一天才会换 key）。
    """
    pack = _pack(ctx)
    if pack is None or not getattr(session, "code", None):
        return []
    days = _context_days(period)
    if days <= 0:
        return []
    dates = [bar.date for bar in session.bars][-days:]
    if not dates:
        return []
    key = (id(pack), session.code, period, dates[0], dates[-1])
    cache = _chart_cache(ctx)
    hit = cache.get(key)
    if hit is not None:
        return hit
    try:
        got = list(pack.bars(session.code, period, _fmt(dates[0]), _fmt(dates[-1])))
    except (KernelError, OSError, ValueError) as exc:      # 取不到就空图，不崩屏
        append_log(f"[WARN] 取 {session.code} {period} 失败：{exc}")
        got = []
    if len(got) > MINUTE_CONTEXT_BARS:
        got = got[-MINUTE_CONTEXT_BARS:]
    while len(cache) >= CHART_CACHE_LIMIT:
        cache.pop(next(iter(cache)))
    cache[key] = got
    return got


def _bar_row(bar: Any, period: str, hide_date: bool) -> dict[str, Any]:
    if hide_date:
        stamp = ""
    elif periods.is_minute(period):
        stamp = _fmt_minute(bar.date, bar.time)
    else:
        stamp = _fmt(bar.date)
    return {"t": stamp, "o": float(bar.open), "h": float(bar.high),
            "l": float(bar.low), "c": float(bar.close), "v": float(bar.volume)}


# ---------------------------------------------------------------- 指标

def _line_rows(key: str, series: dict[str, list[Any]]) -> list[dict[str, Any]]:
    rows = []
    for name, color, kind in indicators.REG[key]["lines"]:
        rows.append({"key": name, "panel": indicators.panel_of(key),
                     "color": color, "kind": kind, "data": series[name]})
    return rows


def _catalog() -> dict[str, Any]:
    """指标菜单的数据源（29 个键 + 每个键的参数范围）；界面不写第二份清单。"""
    return {"main": list(indicators.MAIN_KEYS),
            "sub": list(indicators.SUB_KEYS),
            "params": {key: indicators.param_spec(key) for key in indicators.ALL_KEYS}}


def _indicator_section(bars: list[Any], state: dict[str, Any]) -> dict[str, Any]:
    """主图叠加 + 副图两条线的序列（已裁到与 `chart.bars` 等长）。"""
    main_key, sub_key = state["main"], state["sub"]
    main = indicators.compute(main_key, bars, state["params"].get(main_key))
    sub = indicators.compute(sub_key, bars, state["params"].get(sub_key))
    main_lines = _line_rows(main_key, main["series"])
    sub_lines = _line_rows(sub_key, sub["series"])
    return {
        "main": main_key,
        "sub": sub_key,
        "params": {main_key: indicators.params_for(main_key, state["params"].get(main_key)),
                   sub_key: indicators.params_for(sub_key, state["params"].get(sub_key))},
        "main_lines": main_lines,
        "sub_lines": sub_lines,
        # 08 曾在这里再挂一份 `lines` = `main_lines` 的副本（给票 04 的 `renderSnapshot` 过渡用）。
        # 合并后 `chart.js` 只读 `main_lines`，副本已删：同一份序列发两遍是每帧白跑几十 KB
        # （1000 根上一帧 400 KB 里有 1/4 是它），4× 播放因此卡在 5.6 根/秒。
        "panel_ratio": dict(PANEL_RATIO),
        "catalog": _catalog(),
    }


def build(ctx: Any) -> dict[str, Any]:
    return {
        "session": _session_section(ctx),
        "account": _account_section(ctx),
        "chart": _chart_section(ctx),
        "trades": trades_section(ctx),
        "dialogs": {"order": order_dialog(ctx), "note": note_dialog(ctx),
                    "confirm": _pending_confirm(ctx)},
    }


def trades_section(ctx: Any) -> list[dict[str, Any]]:
    """成交明细（`docs/03` §7 的 `trades`）：**投影**，不是会话里的原始行。

    `Session.trades` 留着真日期与真代码（CSV/存档要用，票 10/11）；快照这一侧只给
    §7 的 12 个键（`code` / `date` / `side` / `pnl_pct` 不外露）。

    **`time` 不打码**：§10 的遮罩名单只点名 `chart.bars[].t` 与 `session.bar.time`
    （当前根 = 未来的入口）；成交行是**已揭示**的那一根，且交易记录页要能读出时间
    （票面判据 4）、票 13 的 `tools.journal` 也直接用它。双盲下成交记录要不要遮日期
    另有口径（v1 只在 CSV 里写「日期已隐藏」），留给票 10/ADR 定，这里不擅自加。
    """
    session = current_session(ctx)
    rows = getattr(session, "trades", None) or []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = {key: row.get(key) for key in TRADE_KEYS}
        item["fees"] = dict(row.get("fees") or {})
        out.append(item)
    return out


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


def _clear_review_marker(ctx: Any) -> None:
    """离开复盘（开新局 / 结束）时把 `review` 分区收掉（票 03 的分区归 `home` 产出）。"""
    from . import home as home_provider                # noqa: PLC0415 — 避免 import 环

    home_provider.clear_review(ctx)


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
    _set_order_dialog(ctx, None)                     # 新一局：上一局没做完的下单框作废
    _set_note(ctx, None)                             # 上一局的理由气泡也收掉
    setattr(ctx, CSV_PATH_ATTR, None)                # 上一局导出的 CSV 路径不跟过来
    _clear_review_marker(ctx)                        # 新一局不是复盘（票 03 的 review 分区）
    if state is not None:
        state.start()


# ---------------------------------------------------------------- nav.back / finish

def clear_transients(ctx: Any) -> None:
    """清掉「上一局 / 上一档带过来」的临时 UI 状态：确认框 / 下单框 / 理由气泡 / 尺子。

    这些都在 `ctx` 上、都不进存档（`docs/03` §7 的 `dialogs` 与 `chart.ruler`）：
    换一档看盘或回首页时留着它们，界面就会弹出一个指着别的一局的框。
    **只有这一份实现**：`_close_idle_session` 与 `review.open` 都调它（评审：别写两处）。
    """
    _set_confirm(ctx, None)
    setattr(ctx, ORDER_ATTR, None)
    setattr(ctx, NOTE_ATTR, None)
    setattr(ctx, RULER_ATTR, None)


def _close_idle_session(ctx: Any) -> None:
    """回 idle 的收摊：把内存里那一局关掉，顺手清掉只属于它那一屏的临时状态。

    为什么必须关：`Session.open()` 在「已经在一局里」时以 `BAD_PHASE` 拒绝（`domain/session.py`）。
    结算屏（`reviewing`）或复盘屏按「返回」只改 phase、不关会话的话，首页「开始训练」
    会报「已经在一局里了，先结束或放弃这一局」—— 删掉续训（`adr/0010`）之后，
    「结算 → 返回首页 → 再来一局」是唯一的再开一局路径，必须走通。

    关掉的只是**内存里那一份**：盘上的存档一个字节都不动（那归 `archive.*` 管）。
    """
    session = current_session(ctx)
    if getattr(session, "opened", False):
        session.close()
    clear_transients(ctx)
    from . import home as home_provider                  # noqa: PLC0415 — 避免 import 环
    from . import settle as settle_provider              # noqa: PLC0415

    home_provider.clear_review(ctx)
    setattr(ctx, settle_provider.SETTLE_ATTR, None)


def _cmd_nav_back(ctx: Any, args: dict[str, Any]) -> None:
    """回主界面：训练中**只问不动**（三个选项回到内核的是 `train.finish`）。

    非训练态（结算屏 / 复盘屏 / 空闲）直接回 `idle`，并把内存里那一局收干净
    （`_close_idle_session`）—— 否则首页的「开始训练」会被「已经在一局里了」挡住。
    """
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
        if state.phase == "idle":
            _close_idle_session(ctx)


def _cmd_train_finish(ctx: Any, args: dict[str, Any]) -> None:
    """`train.finish`：**不带 `choice` = 「结束并结算」按下那一下**（只问不动），
    带 `choice` = 确认框里的三选一（`settle` / `abandon` / `continue`，票 09）。

    - `settle`：强平 → 统计 → 写存档 → 复盘态（`providers/settle.py`）；
    - `abandon`：回 `idle`，**不写存档**；
    - `continue`：留在训练里，`expired` 锁存位不回落（到期了也照样能继续看）。

    为什么「不带 `choice`」也要走这条命令：界面上的「结束并结算」和「返回」都要问
    同一组三选一，`train.finish {}` 就是「我要结束，先问我」—— 内核回一个
    `dialogs.confirm`，界面照快照弹框（`docs/03` §5 的 `confirm.*`）。
    """
    require_writable(ctx, "train.finish", args)    # 票 02：复盘态只放行「放弃」
    choice = str(args.get("choice") or "").strip()
    state = getattr(ctx, "state", None)
    if not choice:
        session = current_session(ctx)
        if state is not None and state.phase != "training":
            raise KernelError("BAD_PHASE", "当前没有在训练")
        if not session.opened:
            raise KernelError("BAD_PHASE", "还没开局：先开始训练")
        asked = (state.back_home() if state is not None
                 else {"text": CONFIRM_TEXT, "choices": list(CONFIRM_CHOICES)})
        _set_confirm(ctx, {
            "title": FINISH_TITLE,
            "text": asked.get("text") or CONFIRM_TEXT,
            "choices": list(asked.get("choices") or CONFIRM_CHOICES),
            "phase": state.phase if state is not None else "training",
        })
        return
    if choice not in CONFIRM_CHOICES:
        raise KernelError("BAD_CHOICE", f"无效的选择：{choice}")
    _set_confirm(ctx, None)
    _set_order_dialog(ctx, None)                     # 收摊/换屏：下单框一起收掉
    # 「结束并结算」之后这一屏不再是「从存档进的复盘」：结算屏没有档号（票 03 的
    # `review` 分区，界面据此选 settle 屏而不是复盘外壳）。
    _clear_review_marker(ctx)
    if choice == "abandon":
        current_session(ctx).close()
        if state is not None:
            state.reset()
        return
    if choice == "continue":
        return
    # settle：强平 + 统计 + 写存档 + 进复盘态（归 `providers/settle.py`）
    from . import settle as settle_provider      # noqa: PLC0415 — 避免 import 环
    settle_provider.settle_session(ctx)


# ---------------------------------------------------------------- 票 02：只读态守卫

#: 复盘态下会改账本或游标的命令（`docs/02` §7.5 的「移除」那一条、`adr/0011`）。
#: **允许名单不在这里写**：不在这个集合里的命令一律放行 —— 复盘只关掉「交易与推进」，
#: 缩放 / 周期 / 指标 / 理由 / 标注 / 尺子 / 点行跳转 / 导出 CSV / 存档 / 退出复盘 / 主题 /
#: 设置都还要能用（`chart.zoom` 在复盘态下的入口见 `_require_chartable`）。
READ_ONLY_BLOCKED = frozenset({
    "order.open", "order.submit", "order.hold",
    "replay.next", "replay.play", "replay.speed",
    "train.finish", "trade.delete", "mark.stop",
})
#: 只在**从存档进的复盘**里拒、在结算屏照常放行的命令。
#: 结算屏（`reviewing` 但 `review.active == false`）删的是这一局刚算出来的账本，
#: `docs/02` §5 明写「交易记录每行末尾有『删』，点了就删」——票 02 的一刀切误伤了它（评审实测）。
SETTLE_SCREEN_ALLOWED = frozenset({"trade.delete"})
#: 复盘态的拒绝文案（逐字；判据按这个串断言，别在调用点另写一句）
READ_ONLY_TEXT = "复盘只能看：交易与推进已关闭"


def _is_archive_review(ctx: Any) -> bool:
    """这一屏是不是**从存档进的复盘**（`review.active`，即 `providers/home.py` 的 `review` 分区）。

    与 `_review_target()` 的区别：那个问「有没有档可写回」（结算屏也算，靠 `bound_archive`
    认档），这里问「是不是读档进来的那一屏」（结算屏不算）。只读守卫与「统计要不要重算」
    都按这一条判。
    """
    from . import home as home_provider                # noqa: PLC0415 — 避免 import 环

    got = home_provider.review_state(ctx)
    return isinstance(got, dict) and got.get("number") is not None


def require_writable(ctx: Any, action: str, args: dict[str, Any] | None = None) -> None:
    """只读态守卫：**一处判定**，所有会改账本或游标的命令共用。

    * `reviewing` 之外（idle / training）一律放行 —— 训练中的这些命令各有自己的守卫
      （`_require_training` / `EXPIRED` / `T+1`），别在这里抢它们的错误码；
    * `train.finish` 只放行「放弃」：结算屏的「再来一局」走的就是
      `train.finish {choice:"abandon"}`（`ui/screens.settle.js`），它不碰账本与游标、
      只是收摊回首页；`settle` / `continue` 在复盘态没有意义（`settle` 还会把读进来的
      那一档按当前账本重算并重写存档 —— 复盘是只读的）；
    * `trade.delete` 在**结算屏**放行（`SETTLE_SCREEN_ALLOWED`）：那一屏的账本是这一局
      刚算出来的，`docs/02` §5 的「删」在那里可用；从存档进的复盘里照样拒。
    """
    if action not in READ_ONLY_BLOCKED:
        return
    state = getattr(ctx, "state", None)
    if str(getattr(state, "phase", "")) != "reviewing":
        return
    if action == "train.finish" and str((args or {}).get("choice") or "") == "abandon":
        return
    if action in SETTLE_SCREEN_ALLOWED and not _is_archive_review(ctx):
        return
    raise KernelError("BAD_PHASE", READ_ONLY_TEXT)


def _require_chartable(ctx: Any) -> session_mod.Session:
    """图上的只读动作（缩放）：训练中与复盘态都成立，未开局 → `BAD_PHASE`。

    `chart.zoom` 只改可见根数（`docs/02` §7.1），复盘里也要能缩放
    （`adr/0011`：保留缩放），所以它不走 `_require_training`。
    """
    state = getattr(ctx, "state", None)
    if state is not None and state.phase == "idle":
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    return current_session(ctx)


def _require_training(ctx: Any) -> session_mod.Session:
    """推进/播放只在训练中成立（未开局 → `BAD_PHASE`）。"""
    state = getattr(ctx, "state", None)
    if state is not None and state.phase != "training":
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    return current_session(ctx)


# ---------------------------------------------------------------- replay.* 与 zoom


def _cmd_replay_next(ctx: Any, args: dict[str, Any]) -> None:
    """推进一根（N / 空格 / 按钮 / 播放定时器都是这一条；`docs/03` §4）。"""
    require_writable(ctx, "replay.next")           # 票 02：复盘态只读
    _require_training(ctx).next_bar()


def _cmd_replay_play(ctx: Any, args: dict[str, Any]) -> None:
    """开始播放：**界面**按 `session.speed` 定时发 `replay.next`（内核不自己起线程）。"""
    require_writable(ctx, "replay.play")           # 票 02：复盘态只读
    _require_training(ctx).play()


def _cmd_replay_pause(ctx: Any, args: dict[str, Any]) -> None:
    _require_training(ctx).pause()


def _cmd_replay_speed(ctx: Any, args: dict[str, Any]) -> None:
    """速度 1/2/4；坏值 → `BAD_CHOICE`（界面按 `error.text` 提示，不崩屏）。"""
    require_writable(ctx, "replay.speed")          # 票 02：复盘态只读
    _require_training(ctx).set_speed(args.get("speed"))


def _cmd_chart_zoom(ctx: Any, args: dict[str, Any]) -> None:
    """`chart.zoom`：`visible:int`（目标可见根数）或 `delta:int`（档位，负=放大）。

    `total` 取**当前周期**的 bars 根数（票 08 的聚合）：切到 5m 时「全部已揭示」
    是 480 根而不是日线已揭示根数，否则百分比被日线根数夹住、回不去 100%。
    """
    session = _require_chartable(ctx)              # 票 02：复盘态也要能缩放
    total = len(_chart_bars(ctx, session, chart_state(ctx)["period"]))
    if args.get("visible") is not None:
        session.set_visible(args.get("visible"), total)
        return
    if args.get("delta") is not None:
        session.zoom(args.get("delta"), total)
        return
    raise KernelError("BAD_REQUEST", "chart.zoom 需要 visible 或 delta 之一")


# ---------------------------------------------------------------- chart.period / chart.indicator

def _cmd_chart_period(ctx: Any, args: dict[str, Any]) -> None:
    """切周期：只换「图上看哪一级」，**不动**会话游标/持仓/成交（票面判据 4）。"""
    period = str(args.get("period") or "")
    if period not in periods.PERIODS:
        raise KernelError("BAD_REQUEST",
                          f"没有这个周期：{period or '（空）'}；只有 "
                          + " / ".join(periods.PERIODS))
    state = chart_state(ctx)
    state["period"] = period
    _persist_chart_state(ctx, state)


def _cmd_chart_indicator(ctx: Any, args: dict[str, Any]) -> None:
    """换指标 / 改参数：`slot` 决定放主图还是副图，`key` 必须属于那个槽。"""
    slot = str(args.get("slot") or "")
    if slot not in ("main", "sub"):
        raise KernelError("BAD_REQUEST", f"槽位只有 main / sub：{slot or '（空）'}")
    key = str(args.get("key") or "").strip().upper()
    if key not in indicators.REG:
        raise KernelError("BAD_REQUEST", f"没有这个指标：{key or '（空）'}")
    home = indicators.panel_of(key)
    if home != slot:
        where = "主图" if home == "main" else "副图"
        raise KernelError("BAD_REQUEST", f"{key} 是{where}指标，不能放进"
                          + ("副图" if slot == "sub" else "主图"))
    state = chart_state(ctx)
    payload = args.get("params")
    merged = dict(state["params"].get(key) or {})
    if isinstance(payload, dict):
        merged.update(payload)
    state[slot] = key
    state["params"][key] = indicators.params_for(key, merged)
    _persist_chart_state(ctx, state)


# ---------------------------------------------------------------- 注册

COMMANDS = ("train.start", "nav.back", "train.finish",
            "replay.next", "replay.play", "replay.pause", "replay.speed",
            "chart.zoom", "chart.period", "chart.indicator",
            "mark.annotation", "mark.ruler", "mark.stop", "chart.overlay",
            "order.open", "order.submit", "order.cancel", "order.hold",
            "note.open", "note.close", "note.save", "csv.export", "trade.delete")


def install() -> None:
    """把本文件接的命令挂上（幂等；别的票接同一命令时后注册的生效）。"""
    bridge.register("train.start", _cmd_train_start)
    bridge.register("nav.back", _cmd_nav_back)
    bridge.register("train.finish", _cmd_train_finish)
    bridge.register("replay.next", _cmd_replay_next)
    bridge.register("replay.play", _cmd_replay_play)
    bridge.register("replay.pause", _cmd_replay_pause)
    bridge.register("replay.speed", _cmd_replay_speed)
    bridge.register("chart.zoom", _cmd_chart_zoom)
    bridge.register("chart.period", _cmd_chart_period)
    bridge.register("chart.indicator", _cmd_chart_indicator)
    # 票 13（右键层）
    bridge.register("mark.annotation", _cmd_mark_annotation)
    bridge.register("mark.ruler", _cmd_mark_ruler)
    bridge.register("mark.stop", _cmd_mark_stop)
    bridge.register("chart.overlay", _cmd_chart_overlay)
    # 票 07（下单框与成交）
    bridge.register("order.open", _cmd_order_open)
    bridge.register("order.submit", _cmd_order_submit)
    bridge.register("order.cancel", _cmd_order_cancel)
    bridge.register("order.hold", _cmd_order_hold)
    # 票 10（买卖点理由与 CSV；`trade.delete` 是「只增不改」的新命令）
    bridge.register("note.open", _cmd_note_open)
    bridge.register("note.close", _cmd_note_close)
    bridge.register("note.save", _cmd_note_save)
    bridge.register("csv.export", _cmd_csv_export)
    bridge.register("trade.delete", _cmd_trade_delete)

install()

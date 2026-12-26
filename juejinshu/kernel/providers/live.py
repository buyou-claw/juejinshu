"""`session` / `account` / `chart` / `trades` / `dialogs` 五个分区 + 开局/推进/周期/指标命令。

票 04 接 session + chart（日线）+ `train.start` / `nav.back` / `replay.next` /
`train.finish`；票 05 接播放与 zoom，票 06 接 account，票 07 接 dialogs + trades，
票 04 接 session + chart（日线）+ `train.start` / `nav.back` / `replay.next` /
`train.finish`；票 05 接播放与 zoom，票 06 接 account，票 07 接 dialogs + trades，
**票 08 接周期与指标**（`chart.period` / `chart.indicator`），票 10 接 markers，
票 13 接 `chart.annotations / ruler / overlay / stop` 与 `mark.*`。
## 硬隔离（`docs/03` §10）

* `chart.bars` **只给已揭示部分**，末根 = 当前视图根。裁剪点只有两处、各管一个维度：
  `Session.bars` 管「哪几天已揭示」，`Session.minute_frame` 管「当日已揭示到第几根」
  （票 06 的视图游标，`adr/0012`）—— 别在这里或渲染层再裁第三刀；
* 分钟级别**没有「最近 N 天」的窗口**（票 01 / `adr/0020`）：取数区间 = 已揭示日线的
  首日 → 游标日（与日线图同一个左边界），根数只受 `MINUTE_BARS_LIMIT` 的**根数上限**
  约束，超了留尾部并在 `chart.minute_note` 说一句；
* 周/月/分钟周期都在这个裁剪结果上再做聚合 —— 训练中切到周/月时，最后一根只用到
  游标日为止的日线（`docs/04` §4.2 的双盲泄漏点，见 `_chart_view()`）；
* 指标只喂**图表上那一段 bars**（同样不含未来），所以 `MACD` 的末值恒等于
  「只喂已揭示 bars」现算的结果；
* 隐藏日期时 `chart.bars[].t` 与 `session.bar.time` 都置 `""`；
* 训练中 `session.symbol` 恒为 `null`，真代码只留在 `Session.code` 里（内核内部用）。

## 命令

`docs/03` §5：`train.start(cash,span_days,allow_short,hide_date,hide_name,random_pick,symbol?)`、
`nav.back`（训练中只问不动）、`replay.next`（按当前级别推进一根：日 / 周 / 月推到下一根
聚合的结束交易日，分钟档推视图游标）、`train.finish(choice)`、
`chart.period(period)`、`chart.indicator(slot, key, params?)`。
15 项参数 = `ctx.settings` 逐项被 `args` 覆盖，**只对那一局生效、不写回设置**（`docs/02` §6）。

## 周期与指标的选择落哪

`cache/config.json` 的 `ui_state.chart` 段（`period` / `main` / `sub` / `params`）——
`core.config.Settings` 的 15 项字段名一个都不动（那是票 12 的地盘），坏值逐项回退默认。

票 13 的四条（右键层，§5 的 `mark.annotation` / `mark.stop` / `chart.overlay` +
本票新增的 `mark.ruler`，见 `docs/03` 的「只增不改」）：

| cmd | args | 落点 |
|---|---|---|
| `mark.annotation` | `index, text`（空文本 = 删） | `<JJS_ROOT>\annotations.json` → `chart.annotations` |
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
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence
from ...core import config, paths, store
from ...core import format as fmt
from ...core.errors import KernelError
from ...core.state import CONFIRM_CHOICES, CONFIRM_TEXT, REVIEWING
from ...core.store import append_log, read_json, write_json_atomic
from ...data.pack import Bar
from ...domain import archive, blind, csvio, indicators, periods, session as session_mod, trading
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
#: 票 09：最近一次 `order.plan` 的结果（`dialogs.plan`）—— 只算不记，不动账
PLAN_ATTR = "_jjs_order_plan"
#: 票 10：理由气泡（`dialogs.note`）与最近一次 CSV 的落盘路径（`settlement.csv_path`）
NOTE_ATTR = "_jjs_note_dialog"
CSV_PATH_ATTR = "_jjs_csv_path"
#: 票 07 的两份懒加载状态（已删，见 `adr/0020`）：`LAZY_ATTR` = 「已经往前多取了几天」、
#: `LOAD_MS_ATTR` = 「上一次拉一屏的墙钟毫秒」。票 01 把「一屏一屏往左拉」整条路径拿掉了，
#: 于是 `chart.load_ms` 这个快照字段一起消失 —— 留一行说明，免得有人照着旧文档再找它。
#: 票 11：画线（`chart.drawings`）+ 撤销栈（内存；结算/换局/切票清空，`adr/0014`）
DRAWINGS_ATTR = "_jjs_drawings"

#: 八项画线的种类名（与右键菜单一一对应；快照 `chart.drawings[].kind` 就是这些字面值）
#: P2（`adr/0018` 决定 4）新增第九项 `polyline`：只增不改，八项的语义一个字不动。
DRAW_KINDS: tuple[str, ...] = ("horizontal", "vertical", "segment", "ray", "trend",
                               "channel", "rect", "golden", "polyline")
#: 每种线要几个点（`adr/0014`：水平/垂直单击；线段/射线/趋势/矩形两点；通道三点；黄金两点）
DRAW_POINT_COUNT: dict[str, int] = {
    "horizontal": 1, "vertical": 1, "segment": 2, "ray": 2, "trend": 2,
    "channel": 3, "rect": 2, "golden": 2,
}
#: 点数**下限**（只给顶点数可变的那几种）：`polyline` 是开口折线，≥2 才成形（`adr/0018` 决定 4）
DRAW_MIN_POINTS: dict[str, int] = {"polyline": 2}
#: 黄金分割的五档（`adr/0014`）。价位 = 起点价 + (终点价 - 起点价) × 比例，
#: 即**起→终方向**：0.236 最靠近起点，1.0 就是终点（涨跌方向由两个价自己定）。
GOLDEN_RATIOS: tuple[float, ...] = (0.236, 0.382, 0.5, 0.618, 1.0)
#: 撤销栈上限（票面：最多 20 步）
DRAW_UNDO_LIMIT = 20

# ---------------------------------------------------------------- 票 19：帧窗口（快照体积）
# 为什么要有这三个数：票 03 把库补全到 7 亿根之后，「已揭示」从「上市至今」整段进快照，
# 单帧 608 KiB → 1562 KiB（5 分钟档 49 105 根时 raw 6.9 MiB），`docs/03` §5 的硬指标
# （raw ≤400 KiB / gzip ≤100 KiB）当场失守。界面一次只画一个视口，**一屏最多这么多个
# 图元** —— 超了就按屏幕列合并（与 `ui/chart.js` 的 `mergeColumns` 同一条规矩，
# 只是合并点从渲染层挪到内核：同一个决定不做两遍）。

#: 一帧最多带多少个图元（≈ 屏宽 1300px 的列数；`ui/chart.js` 的 `padL/padR` 之后约 1270）
FRAME_COLUMNS = 1200
#: 帧里额外带上的「往左翻」余量（真 bar；`docs/02` §4 要求往左翻 ≥240 根）
PAN_MARGIN = 240
#: **左侧上下文**最多带多少根（`docs/03` §10「已揭示 + 左侧历史窗口」那个窗口的宽度）：
#: 指标预热最长要 250 根，再留 50 根余量。超过它的历史不再进「已揭示」——
#: 那部分今天画在一屏上也只是几列像素宽，却要占掉整帧的 5/6。
CONTEXT_BARS = 300

#: 多久跟盘比一次「我们的 `ui_state` 还在不在」（秒）；`config.save()` 会整份重写配置
HEAL_INTERVAL = 3.0

#: 分钟档一次最多给多少根（票 01 / `adr/0020` 决定 3）：超了**只留尾部**（更早的分钟
#: 不取），并在 `chart.minute_note` 里说一句。200 000 足够装下「跨度不限 × 5 分钟」
#: （约 85 000 根）三倍余量，同时挡住「近十年的 5 分钟全铺进来」那种首帧。
MINUTE_BARS_LIMIT = 200_000
#: 主图 / 量窗 / 副图的高度比（`docs/02` §4，界面照这个切）
PANEL_RATIO = {"main": 60, "vol": 13, "sub": 27}
CHART_CACHE_LIMIT = 8
#: 整段 `chart.bars` 的行缓存（票 01 之后一分钟档两三万根，4 Hz 轮询不该每帧重建）
BAR_ROWS_ATTR = "_jjs_bar_rows"
#: 缓存几份（换来换去最多留两份：一份当前级别、一份上一级别）
BAR_ROWS_LIMIT = 2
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
    """唯一取数入口：**有 `ctx.pack`（包模式）就用它**，否则 `periods.open_pack(resource=lib)`。

    `ctx.pack` 是 `KernelContext` 启动时按 `JJS_PACK` 建好的那一个（`adr/0017` §6：
    选择只做一次）。目录模式下也**走工厂**（评审 R1 · F5）：以前这里是
    `periods.directory_pack(lib)`，于是 `open_pack` 的目录分支在产品里是死代码，
    `docs/03` §2 的「唯一取数入口」只在包模式下成立。

    缓存语义不变：同一个库只建一次；换库（`lib` 换人）就把包与周期缓存一起扔掉。
    """
    packed = getattr(ctx, "pack", None)
    if packed is not None:
        return packed
    lib = getattr(ctx, "resource", None)
    if lib is None:
        return None
    cached = getattr(ctx, PACK_ATTR, None)
    if cached is None or getattr(cached, "lib", None) is not lib:
        cached = periods.open_pack(resource=lib)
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


def _annotations_for(ctx: Any, frame: Frame | None = None) -> list[dict[str, Any]]:
    """当前会话那只票的标注（`chart.annotations`：只给 `{index,text}`，不给代码）。

    票 19：落盘的 `index` 是**真 bar** 下标（`mark.annotation` 收的是界面点的图元下标，
    落盘前已换回真 bar）；这里按 `frame.at()` 换成图元下标，换不出来（不在这一帧里）
    的那几条不发给界面 —— 和「日期不在图上」同一条处理，不画但要能改。
    """
    session = current_session(ctx)
    if not session.opened or not session.code:
        return []
    last = max(0, len(session.bars) - 1)
    rows: list[dict[str, Any]] = []
    for note in _notes(ctx)["notes"]:
        if not (note["code"] == session.code and note["source"] == ANNOT_SOURCE
                and note["text"] and 0 <= note["index"] <= last):
            continue
        position = frame.at(note["index"]) if frame is not None else note["index"]
        if position is None:
            continue
        rows.append({"index": position, "text": note["text"]})
    rows.sort(key=lambda row: row["index"])
    return rows


def _cmd_mark_annotation(ctx: Any, args: dict[str, Any]) -> None:
    """写/删一根 K 线的文字标注（空文本 = 删掉那一条）。

    票 19：界面送的是**图元**下标（`chart.bars` 的下标），落盘要的是**真 bar** 下标
    （`_annotations_for` 按真 bar 反算回来），所以先过 `Frame.real()`。
    """
    session = current_session(ctx)
    if not session.opened or not session.code:
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    last = max(0, len(session.bars) - 1)
    try:
        raw = int(args.get("index"))
    except (TypeError, ValueError):
        raise KernelError("BAD_ARGS", "标注要先选中一根 K 线") from None
    frame = _current_frame(ctx)
    index = frame.real(raw) if frame is not None else raw
    if index is None or index < 0 or index > last:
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
    # 票 05：价格显示按量级取位（`core/format.py`：≥1 元两位、<1 元三位）——
    # 复权后的一元以下老票用 `.2f` 会把 0.078 写成「0.08」，量度就量不出东西了
    price_text = (f"起 {fmt.price_text(p1)} → 终 {fmt.price_text(p2)}"
                  f"  幅度 {pct:+.2f}%")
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
    """记下这一次量度（保留到下一次 `mark.ruler`；推进/缩放都不擦）。

    票 19：界面送的是图元下标，量度的「几个交易日」要按**真 bar** 数，所以先过
    `Frame.real()`（`every == 1` 时是恒等变换，与旧口径逐字节相同）。
    """
    session = current_session(ctx)
    if not session.opened:
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    last = max(0, len(session.bars) - 1)
    frame = _current_frame(ctx)
    picked: dict[str, int] = {}
    for name in ("index1", "index2"):
        try:
            got = int(args.get(name))
        except (TypeError, ValueError):
            raise KernelError("BAD_ARGS", "量度需要两个点") from None
        real = frame.real(got) if frame is not None else got
        if real is None or real < 0 or real > last:
            raise KernelError("BAD_ARGS", f"量度的位置超出已揭示的 K 线（0~{last}）")
        picked[name] = real
    setattr(ctx, RULER_ATTR, measure(picked["index1"], args.get("price1"),
                                     picked["index2"], args.get("price2"),
                                     str(args.get("metric") or "measure")))


def _ruler_payload(ctx: Any, frame: Frame | None = None) -> dict[str, Any] | None:
    """`chart.ruler`：`measure()` 的结果，下标换回**图元**（票 19；换算口径票 21 收口）。

    两个点都在帧里才换算（`bar1/bar2/index1/index2` 一起换，`bars`/`trading_days` 那份
    **真 bar 距离**不动）；有一个不在帧里就原样给 —— 与「用户把窗口拖走了」同一处理，
    界面画不到窗口外的那一头，读数仍是这次的量度。

    票 21 删掉了原来那句 `frame.every == 1 and not frame.from_index` 的短路：
    `from == 0` 只说明「帧首 = 段首」，而 `at()` 要减掉的还有 `base`（1d 的左侧上下文
    裁掉之后非 0）。短路留着的话，`base != 0` 时尺子把**真下标**当图元下标发出去，
    `chart.js` 就按 1 700 多列去摆线（`test_menu_ui` 那条 `1764 == 241` 的红）。
    换算只有 `Frame.at()` 一处：它本来就是恒等映射的兜底（`every == 1`/`from == 0`/`base == 0`），
    少一个手写的短路条件，就少一处「判据和映射各说一套」。
    """
    got = getattr(ctx, RULER_ATTR, None)
    if not got:
        return None
    payload = dict(got)
    if frame is None:
        return payload
    first, second = frame.at(payload.get("bar1")), frame.at(payload.get("bar2"))
    if first is None or second is None:
        return payload
    payload["bar1"] = payload["index1"] = first
    payload["bar2"] = payload["index2"] = second
    return payload


# ---------------------------------------------------------------- 票 13：止损
def _cmd_mark_stop(ctx: Any, args: dict[str, Any]) -> None:
    """设/清止损位（`price=null` 或 `<=0` 的清除走 null；非法值报错不静默）。"""
    if _read_only(ctx):
        raise KernelError("BAD_PHASE", "复盘回看只读，不能设止损")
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


# ---------------------------------------------------------------- 票 11：画线八项
# `adr/0014`：八项 + 删除 + 撤销（栈 20）。状态只在内存（`ctx`），结算/换局/切票清空。
#
# 票 10（`adr/0021` 决定 4–8）把坐标改了：**存「级别 + 日期 + 价」，不存数组下标**。
#   落笔时按当前级别把 `index` 反查成那根 K 线的 `date`；渲染时再按当前级别反查回来。
#   换跨度 / 换级别 / 续看都不会错位，代价是每帧一次 `date → index` 的字典查找（几十条线
#   是毫秒级）。**不做跨级别换算**：换算是猜，会把线画歪 —— 所以每条线记着自己画在哪个
#   级别，切走了就不画，切回来原样还原（各周期各存）。
#   日期在当前图上找不到（坏档 / 换了窗口 / 手工改过的档）→ 那一条不画，但要在
#   `chart.drawings_missing` 里数出来，图例据此说一句「N 条日期不在图上」。


def _draw_store(ctx: Any) -> dict[str, Any]:
    """画线的容器：`{"items": [...], "undo": [...], "seq": n, "last": [...], "edited": bool}`。

    `last` 是「上一局的线」：结算那一下 `reset_drawings` 把 `items` 收进这里，于是
    复盘态（`reviewing`）还看得见这一局画过什么；复盘编辑时自动升格成 `items`，
    而下一局开局时它会被一起扔掉（`adr/0028`）。
    """
    got = getattr(ctx, DRAWINGS_ATTR, None)
    if not isinstance(got, dict):
        got = {"items": [], "undo": [], "seq": 0, "last": [], "edited": False}
        setattr(ctx, DRAWINGS_ATTR, got)
    got.setdefault("items", [])
    got.setdefault("undo", [])
    got.setdefault("seq", 0)
    got.setdefault("last", [])
    got.setdefault("edited", False)
    return got


def reset_drawings(ctx: Any, *, keep_last: bool = True) -> None:
    """清空画线与撤销栈（结算 / 换局 / 切票都调这一条）。

    `keep_last=True`（结算、切票）：把这一局的线收进 `last` —— 结算之后复盘还要看得见，
    写档时也还要读得到；`keep_last=False`（开新局）：连上一局的线一起扔掉（`spec` 决定 24）。
    """
    store = _draw_store(ctx)
    kept = [_copy_row(row) for row in _visible_rows(ctx)] if keep_last else []
    setattr(ctx, DRAWINGS_ATTR, {"items": [], "undo": [], "seq": 0,
                                "last": kept, "edited": False})


def _copy_row(row: dict[str, Any]) -> dict[str, Any]:
    """一条线的深拷贝（`points` / `prices` / `levels` 都是列表，别让两处共用同一个 dict）。"""
    out = {key: row[key] for key in ("id", "kind", "period") if key in row}
    out["points"] = [dict(point) for point in row.get("points") or ()]
    if row.get("prices"):
        out["prices"] = list(row["prices"])
    if row.get("levels"):
        out["levels"] = [dict(level) for level in row["levels"]]
    return out


def _read_only(ctx: Any) -> bool:
    """复盘 / 只读（`adr/0021` 决定 7；界面那半边在 `draw.js`，这里是最后一道闸）。

    判据是「这一局已经结算」而**不只是** `phase`：`archive.resume` 把已结算的档带进
    `training` 相位（`home.py` 的 `state.start()`），只认 phase 会出现「界面像只读、
    内核没设防」—— 实测那种状态下 `draw.delete` 与 `order.submit` 都还能成。
    """
    state = getattr(ctx, "state", None)
    if str(getattr(state, "phase", "") or "") == REVIEWING:
        return True
    try:
        return bool(getattr(current_session(ctx), "finished", False))
    except Exception:                    # 还没开局 / 拿不到会话：不算只读
        return False


def _keep_lines(ctx: Any) -> bool:
    """「回看显示画线」开关（`spec.md` 决定 24）。关掉只是不显示，盘上照样存。

    读**内核当前设置**（`ctx.settings`），不读这一局存档里那份：这是「看的人」的偏好，
    换个开关不该被开局时快照进存档的旧值按回去。
    """
    settings = getattr(ctx, "settings", None)
    if settings is not None:
        return bool(getattr(settings, "keep_lines", True))
    try:
        return bool(getattr(current_session(ctx).settings, "keep_lines", True))
    except Exception:
        return True


def _ensure_review_items(ctx: Any) -> dict[str, Any]:
    """复盘编辑前把 `last` 升格进可编辑 `items` 并标 `edited=True`（`adr/0028`）。"""
    store = _draw_store(ctx)
    if not store["items"] and store.get("last") and not store.get("edited"):
        store["items"] = [_copy_row(row) for row in store["last"]]
        top = max([int(store.get("seq") or 0)]
                  + [int(row.get("id") or 0) for row in store["items"]])
        store["seq"] = top
        store["last"] = []
    store["edited"] = True
    return store


def _persist_review_drawings(ctx: Any) -> None:
    """复盘态改线后自动写回绑定存档（无绑定存档时仅保留内存态）。"""
    if not _read_only(ctx):
        return
    session = current_session(ctx)
    if not getattr(session, "opened", False):
        return
    try:
        from . import home as home_provider

        number = home_provider.bound_archive(ctx, session)
        if number is None:
            return
        if archive.update_drawings(home_provider.records_dir(ctx), number,
                                   drawings_for_archive(ctx)):
            home_provider.drop_cache(ctx)
    except Exception as exc:                    # noqa: BLE001 — 自动回写失败记日志，不丢内存态
        append_log(f"[WARN] 复盘画线写回存档失败：{exc}")


def _bar_stamp(bar: Any, period: str) -> int:
    """一根 K 线的「日期」键：日 / 周 / 月 = `YYYYMMDD`；分钟档 = `YYYYMMDDHHMM`。

    分钟档必须把 `HHMM` 拼进去：同一天的每根分钟线 `date` 都是同一天，只用 `YYYYMMDD`
    会让一整天的点挤到同一根上（`adr/0021` 决定 4 的「日期」在分钟级别上是「那一分钟」）。
    """
    date = int(getattr(bar, "date", 0) or 0)
    if periods.is_minute(period):
        return date * 10000 + int(getattr(bar, "time", 0) or 0)
    return date


def _draw_point(raw: Any, bars: Sequence[Any], period: str) -> dict[str, Any]:
    """`{index, price}` → 校验过的点 `{date, price}`（落笔时就把下标换成日期）。

    `index` 必须是**当前级别图上真有的一根**：反查不出日期就没法存（存下标正是这一票
    要拿掉的东西）。已经有 `date` 的（读档回填、测试夹具）原样收下，不再反查。
    """
    if not isinstance(raw, dict):
        raise KernelError("BAD_REQUEST", "画线的点要是 {index, price}")
    try:
        price = float(raw.get("price"))
    except (TypeError, ValueError):
        raise KernelError("BAD_REQUEST", "画线的点要带数字 price") from None
    if price != price or price in (float("inf"), float("-inf")):
        raise KernelError("BAD_REQUEST", "画线的价格要是有限数字")
    raw_date = raw.get("date")
    if raw_date not in (None, ""):
        try:
            date = int(raw_date)
        except (TypeError, ValueError):
            raise KernelError("BAD_REQUEST", "画线的 date 要是整数（YYYYMMDD）") from None
        if date <= 0:
            raise KernelError("BAD_REQUEST", f"画线的日期不合法：{date}")
        return {"date": date, "price": round(price, 4)}
    try:
        index = int(raw.get("index"))
    except (TypeError, ValueError):
        raise KernelError("BAD_REQUEST", "画线的点要带整数 index 与数字 price") from None
    if index < 0:
        raise KernelError("BAD_REQUEST", f"画线的下标不能是负数：{index}")
    if index >= len(bars or ()):
        raise KernelError("BAD_REQUEST",
                          f"画线的下标 {index} 不在当前图上（共 {len(bars or ())} 根）")
    return {"date": _bar_stamp(bars[index], period), "price": round(price, 4)}


def _drawing_row(draw_id: int, kind: str, points: list[dict[str, Any]],
                 period: str) -> dict[str, Any]:
    """一条画线的存储形状：`kind` + `points:[{date, price}]`（黄金另有 `levels`）。

    `prices` 是给快照/界面读的派生值（横线一个价、竖线没有价、其余按顶点顺序）。
    """
    row: dict[str, Any] = {"id": int(draw_id), "kind": kind, "period": period,
                           "points": [dict(point) for point in points]}
    if kind == "horizontal":
        row["prices"] = [points[0]["price"]]
    elif kind == "vertical":
        row["prices"] = []                       # 竖线只有日期，没有价位
    elif kind == "golden":
        start, end = points[0]["price"], points[1]["price"]
        row["levels"] = [{"ratio": ratio,
                          "price": round(start + (end - start) * ratio, 2)}
                         for ratio in GOLDEN_RATIOS]
        row["prices"] = [level["price"] for level in row["levels"]]
    else:
        row["prices"] = [point["price"] for point in points]
    return row


def _current_frame(ctx: Any, period: str | None = None) -> Frame | None:
    """当前这一帧的换算表（`_chart_section` 的同源版本；没开局给 `None`）。

    `chart.*` 命令（`mark.annotation` / `mark.ruler`）收到的是界面上的**图元**下标，
    落盘要的是真 bar 下标 —— 换算只有这一处，别在命令里各算一遍。
    """
    session = current_session(ctx)
    if not getattr(session, "opened", False):
        return None
    key = period or str(chart_state(ctx)["period"])
    bars = _chart_bars(ctx, session, key)
    zoom = session.zoom_view(len(bars))
    return _frame(bars, zoom["visible"], key, _base_of(session, bars, key))


def _current_bars(ctx: Any) -> tuple[list[Any], str]:
    """当前级别图上那串 bars + 级别键（落笔时把 `index` 反查成日期用）。

    票 19：界面点的是**图元**下标（`chart.bars` 的下标），所以这里给的就是这一帧的
    图元 —— `_draw_point` 反查出来的日期是那一列的末根，与图上看到的那根是同一根。
    """
    period = str(chart_state(ctx)["period"])
    session = current_session(ctx)
    if not getattr(session, "opened", False):
        return [], period
    bars = _chart_bars(ctx, session, period)
    zoom = session.zoom_view(len(bars))
    # 票 21：`base` 与 `_chart_section()` 那一个必须同源 —— 这里只拿 `frame.bars`（图元）去
    # 反查日期，但少传 `base` 就等于再造一张「换算表」，下一个用它的人一定会踩（`at()` 会
    # 把段内位置当绝对下标）。表只有一张，参数也只有一处默认值。
    frame = _frame(bars, zoom["visible"], period, _base_of(session, bars, period))
    return frame.bars, period


def _push_undo(store: dict[str, Any], action: dict[str, Any]) -> None:
    """记一步可撤销的动作；栈最多 `DRAW_UNDO_LIMIT` 步（超了丢最老的）。"""
    store["undo"].append(action)
    if len(store["undo"]) > DRAW_UNDO_LIMIT:
        del store["undo"][:len(store["undo"]) - DRAW_UNDO_LIMIT]


def _cmd_draw_add(ctx: Any, args: dict[str, Any]) -> None:
    """加一条画线：`kind` + `points`（点数由 `adr/0014` 的表定；`polyline` 只查下限），记进撤销栈。

    点给的是**当前级别图上的下标**，落笔那一刻就换成日期（`adr/0021` 决定 4）；
    复盘态同样可画并自动同步进绑定存档（`adr/0028`）。
    """
    kind = str(args.get("kind") or "").strip()
    if kind not in DRAW_POINT_COUNT and kind not in DRAW_MIN_POINTS:
        raise KernelError("BAD_REQUEST",
                          f"没有这种画线：{kind or '（空）'}；只有 " + " / ".join(DRAW_KINDS))
    raw = args.get("points")
    if not isinstance(raw, (list, tuple)):
        raise KernelError("BAD_REQUEST", f"draw.add 要 points 列表（{kind} 要 "
                          f"{DRAW_MIN_POINTS.get(kind) or DRAW_POINT_COUNT[kind]} 个点）")
    if kind in DRAW_MIN_POINTS:
        floor = DRAW_MIN_POINTS[kind]
        if len(raw) < floor:
            raise KernelError("BAD_REQUEST",
                              f"连续线段至少要 {floor} 个顶点，收到 {len(raw)} 个")
    else:
        want = DRAW_POINT_COUNT[kind]
        if len(raw) != want:
            raise KernelError("BAD_REQUEST", f"{kind} 要 {want} 个点，收到 {len(raw)} 个")
    bars, period = _current_bars(ctx)
    points = [_draw_point(item, bars, period) for item in raw]
    store = _ensure_review_items(ctx)
    store["seq"] = int(store.get("seq") or 0) + 1
    row = _drawing_row(store["seq"], kind, points, period)
    store["items"].append(row)
    _push_undo(store, {"op": "add", "id": row["id"]})
    _persist_review_drawings(ctx)


def _cmd_draw_delete(ctx: Any, args: dict[str, Any]) -> None:
    """删一条：不给 `id` 就删**最近一条**（菜单那条路）；删掉的也能撤回来。"""
    store = _ensure_review_items(ctx)
    items = store["items"]
    if not items:
        raise KernelError("BAD_REQUEST", "图上没有可删的画线")
    wanted = args.get("id")
    if wanted is None or wanted == "":
        at = len(items) - 1
    else:
        try:
            number = int(wanted)
        except (TypeError, ValueError):
            raise KernelError("BAD_REQUEST", "画线的 id 要是整数") from None
        at = next((pos for pos, row in enumerate(items) if row["id"] == number), None)
        if at is None:
            raise KernelError("BAD_REQUEST", f"没有这条画线：{number}")
    row = items.pop(at)
    _push_undo(store, {"op": "delete", "id": row["id"], "at": at,
                       "drawing": {key: value for key, value in row.items()}})
    _persist_review_drawings(ctx)


def _cmd_draw_undo(ctx: Any, args: dict[str, Any]) -> None:
    """撤销上一步（加一条 / 删一条 / 加顶点 / 改顶点）；空栈报 `BAD_REQUEST`，不静默。"""
    store = _draw_store(ctx)
    if not store["undo"]:
        raise KernelError("BAD_REQUEST", "没有可撤销的画线操作")
    store = _ensure_review_items(ctx)
    action = store["undo"].pop()
    items = store["items"]
    if action.get("op") == "add":
        store["items"] = [row for row in items if row["id"] != action.get("id")]
        _persist_review_drawings(ctx)
        return
    # P2-04：顶点级的两步（`adr/0018` 决定 4 的「先删最后一个顶点、删完顶点才撤销整条」）
    if action.get("op") in ("vertex.add", "vertex.move"):
        row = next((r for r in items if r["id"] == action.get("id")), None)
        if row is not None:
            at = int(action.get("at") or 0)
            points = row.get("points") or []
            if action.get("op") == "vertex.add":
                if 0 <= at < len(points):
                    points.pop(at)
            elif 0 <= at < len(points):
                points[at] = dict(action.get("from") or points[at])
            row["prices"] = [point["price"] for point in points]
        _persist_review_drawings(ctx)
        return
    row = dict(action.get("drawing") or {})
    at = min(max(int(action.get("at") or 0), 0), len(items))
    items.insert(at, row)
    _persist_review_drawings(ctx)


def _cmd_draw_vertex(ctx: Any, args: dict[str, Any]) -> None:
    """P2-04：连续线段的顶点操作（`adr/0018` 决定 4）。

    `op="add"` 追加一个顶点；`op="move"` 改第 `at` 个顶点。两步都压进撤销栈，
    `draw.undo` 反向执行 —— 于是「撤销」按用户画它的顺序回退：先退最后一个顶点，
    顶点退到 2 个之后再撤一步就整条消失（栈里那条 `add` 负责），与决定 4 逐字一致。
    只对 `kind=="polyline"` 有效：别的八项形状是定的，改点等于换一种线。
    """
    store = _ensure_review_items(ctx)
    items = store["items"]
    try:
        wanted = int(args.get("id"))
    except (TypeError, ValueError):
        raise KernelError("BAD_REQUEST", "画线的 id 要是整数") from None
    row = next((r for r in items if r["id"] == wanted), None)
    if row is None:
        raise KernelError("BAD_REQUEST", f"没有这条画线：{wanted}")
    if row.get("kind") != "polyline":
        raise KernelError("BAD_REQUEST", "只有连续线段能改顶点")
    op = str(args.get("op") or "").strip()
    raw = args.get("point")
    if raw is None:
        raise KernelError("BAD_REQUEST", "draw.vertex 要 point={index, price}")
    bars, period = _current_bars(ctx)
    point = _draw_point(raw, bars, period)
    points = row.setdefault("points", [])
    if op == "add":
        points.append(point)
        row["prices"] = [item["price"] for item in points]
        _push_undo(store, {"op": "vertex.add", "id": row["id"], "at": len(points) - 1})
        _persist_review_drawings(ctx)
        return
    if op == "move":
        try:
            at = int(args.get("at"))
        except (TypeError, ValueError):
            raise KernelError("BAD_REQUEST", "op=move 要给 at（第几个顶点）") from None
        if at < 0 or at >= len(points):
            raise KernelError("BAD_REQUEST", f"这条折线没有第 {at} 个顶点（共 {len(points)} 个）")
        old = dict(points[at])
        points[at] = point
        row["prices"] = [item["price"] for item in points]
        _push_undo(store, {"op": "vertex.move", "id": row["id"], "at": at, "from": old})
        _persist_review_drawings(ctx)
        return
    raise KernelError("BAD_REQUEST", f"draw.vertex 的 op 只有 add / move，收到 {op or '（空）'}")


def _visible_rows(ctx: Any) -> list[dict[str, Any]]:
    """这一刻「该显示的线」：优先 `items`，复盘尚未改线前退回 `last`。"""
    store = _draw_store(ctx)
    items = store.get("items") or ()
    if items or store.get("edited"):
        return list(items)
    return list(store.get("last") or ()) if _read_only(ctx) else []


def _resolve_drawings(ctx: Any, bars: Sequence[Any], period: str,
                      hide_date: bool, frame: Frame | None = None
                      ) -> tuple[list[dict[str, Any]], int, int]:
    """把存着的线解析成「当前级别画得出来的形状」：`(rows, missing, total)`。

    * 只出**当前级别**的线（各周期各存，不做跨级别换算 —— `adr/0021` 决定 5）；
    * 每个顶点按当前级别的 bars 反查下标；查不到（日期不在图上）就 `index=None`、
      整条 `visible=false`，并计入 `missing`（渲染层跳过，图例标出）；
    * 训练中（`hide_date`）不把真日期发给界面：双盲漏日期等于直接告诉受训者今天是哪天
      （`docs/04` §10 的遮罩名单同一条规矩）。

    票 19：反查出来的下标是**这一帧那一段**里的位置，发给界面前一律过 `frame.at()` 换成
    图元下标（`chart.js` 只认 `chart.bars` 的下标）；换不出来（不在这一帧里）的顶点按
    「查不到」算。

    票 21：`at()` 收的是**会话绝对下标**（它要减 `base`），而 `enumerate(bars)` 数的是段内
    位置 —— 所以先补 `index + frame.base`。1d 的左侧上下文裁过之后 `base` 非 0，漏掉它
    这里一整张表都换不出来：所有画线 `index=null` / `visible=false`，图上一条都不画
    （`test_draw_ui` 那条「图上只画出 0 条」的红）。分钟 / 周 / 月的 `base` 恒 0，两套下标
    在那里本来就相等。
    """
    items = _visible_rows(ctx)
    total = len(items)
    if not items:
        return [], 0, 0
    if not _keep_lines(ctx):
        # 关掉「回看显示画线」：**不显示**，但存储与写档一个字不动（`drawings_for_archive`
        # 读的是 store，不是这里）—— 否则读档后一结算就会把盘上的线覆盖成空表。
        return [], 0, total
    # 周 / 月：聚合根的日期是「这一组最后一个交易日」，没走完的一周里每推一天它就变一次。
    # 只按 stamp 查会让「周二画在当周那根上的线」到周三就 `visible=false`（实测），
    # 所以周 / 月按**组键**匹配（ISO 周 / `YYYYMM`），组内哪天画的都落在同一根上。
    group_key = None
    if period == "1w":
        group_key = periods._week_key
    elif period == "1M":
        group_key = periods._month_key
    by_stamp: dict[int, int] = {}
    by_group: dict[Any, int] = {}
    for index, bar in enumerate(bars or ()):
        position = frame.at(index + frame.base) if frame is not None else index
        if position is None:
            continue
        by_stamp.setdefault(_bar_stamp(bar, period), position)
        if group_key is not None:
            try:
                by_group.setdefault(group_key(int(getattr(bar, "date", 0) or 0)), position)
            except Exception:
                continue
    rows: list[dict[str, Any]] = []
    missing = 0
    for row in items:
        if row.get("period") and period and str(row["period"]) != str(period):
            continue
        points: list[dict[str, Any]] = []
        drawable = True
        for point in row.get("points") or ():
            stamp = int(point.get("date") or 0)
            if group_key is not None:
                try:
                    index = by_group.get(group_key(stamp))
                except Exception:
                    index = None
            else:
                index = by_stamp.get(stamp)
            if index is None:
                drawable = False
            item: dict[str, Any] = {"index": index, "price": float(point["price"])}
            if not hide_date:
                item["date"] = stamp
            points.append(item)
        if not points:
            continue
        if not drawable:
            missing += 1
        out = {"id": int(row.get("id") or 0), "kind": str(row.get("kind") or ""),
               "period": str(row.get("period") or period), "points": points,
               # `prices` 恒在：横线一个价、竖线空表（`docs/03` §7 的老读者还在读它）
               "prices": list(row.get("prices") or ()),
               "visible": drawable}
        if row.get("levels"):
            out["levels"] = [dict(level) for level in row["levels"]]
        rows.append(out)
    return rows, missing, total


def _drawings_payload(ctx: Any, bars: Sequence[Any], period: str,
                      hide_date: bool, frame: Frame | None = None
                      ) -> tuple[list[dict[str, Any]], int, int, int]:
    """`(drawings, undo_depth, missing, total)`：快照 `chart` 的那四个键。"""
    rows, missing, total = _resolve_drawings(ctx, bars, period, hide_date, frame)
    return rows, len(_draw_store(ctx)["undo"]), missing, total


def drawings_for_archive(ctx: Any) -> list[dict[str, Any]]:
    """写档要的那一份（`adr/0021` 决定 6 的形状：`{id, kind, period, points, levels}`）。

    结算那一下已经把这一局的线收进 `last`（`reset_drawings`），所以「本局没有就是上一局」——
    这正是写档时想要的：结算 → 写档 → 复盘，读的都是同一批线。
    """
    out: list[dict[str, Any]] = []
    for row in _visible_rows(ctx):
        item = {"id": int(row.get("id") or 0), "kind": str(row.get("kind") or ""),
                "period": str(row.get("period") or ""),
                "points": [{"date": int(point.get("date") or 0),
                            "price": round(float(point.get("price") or 0.0), 4)}
                           for point in row.get("points") or ()],
                "levels": [{"ratio": float(level.get("ratio") or 0.0),
                            "price": round(float(level.get("price") or 0.0), 4)}
                           for level in row.get("levels") or ()]}
        if not item["points"]:
            continue
        out.append(item)
    return out


def load_drawings(ctx: Any, rows: Any) -> int:
    """读档把线装回来：坏行逐条跳过（不抛），返回装上了几条。

    坐标照**盘上的日期**装（不反查下标）：装回来那一刻的窗口可能和存档时不同，
    反查在下一次渲染时做 —— 查不到就不画（`_resolve_drawings`）。`levels` 不信盘上的
    （黄金五档由两个价现算，盘上那份只是给人看的）。
    """
    items: list[dict[str, Any]] = []
    top = 0
    for raw in rows if isinstance(rows, (list, tuple)) else ():
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("kind") or "")
        if kind not in DRAW_KINDS:
            continue
        points: list[dict[str, Any]] = []
        bad = False
        for point in raw.get("points") or ():
            if not isinstance(point, dict):
                bad = True
                break
            try:
                date = int(point.get("date"))
                price = float(point.get("price"))
            except (TypeError, ValueError):
                bad = True
                break
            if date <= 0 or price != price:
                bad = True
                break
            points.append({"date": date, "price": round(price, 4)})
        if bad or not points:
            continue
        # 点数不够的行**整行跳过**：`_drawing_row` 里 `golden` 会取 `points[0]` / `points[1]`，
        # 手改或截断过的存档会在这里抛 `IndexError`，把整次读档带崩（一局都打不开）。
        floor = DRAW_MIN_POINTS.get(kind) or DRAW_POINT_COUNT.get(kind) or 1
        if len(points) < floor:
            continue
        try:
            draw_id = int(raw.get("id") or 0)
        except (TypeError, ValueError):
            draw_id = 0
        if draw_id <= 0:
            draw_id = top + 1
        top = max(top, draw_id)
        items.append(_drawing_row(draw_id, kind, points, str(raw.get("period") or "")))
    setattr(ctx, DRAWINGS_ATTR, {"items": items, "undo": [], "seq": top, "last": []})
    return len(items)


# ---------------------------------------------------------------- 票 13：大盘对照
#: 指数代码 → 显示名（公开信息，与具体时点无关；双盲安全）
#: 默认指数由界面发（`menu.js` 的 `OVERLAY_INDEX` = `sz399001`，`adr/0025`）；
#: 表里保留 `sh000001` 是因为命令层仍可按代码开它，不是默认值。
OVERLAY_LABELS = {"sz399001": "深证成指", "sh000001": "上证指数",
                  "sz399006": "创业板指", "sz399300": "沪深300", "sz399005": "中小板指"}
OVERLAY_HINT = "这一段的指数行情不完整，暂时画不了对照线"
#: 覆盖容差（自然日）：某根 K 线之前这么久之内必须有一根指数收盘，否则这段算「缺」。
#: 这条口径不随默认指数变（`adr/0025` 明确保留）：`sh000001` 只有 2003 与 2018-2019
#: 两段（705 根），若不设容差，2003 年的一根收盘会被平推到 2017 年，图上就是一条
#: 「15 年横盘」的假线（AGENTS 硬规矩 4）；换成全覆盖的 `sz399001` 之后这条防线照样要留着，
#: 因为命令层仍可能开到缺段的指数。
OVERLAY_MAX_GAP_DAYS = 10


@lru_cache(maxsize=8192)
def _ordinal(date: int) -> int:
    """`YYYYMMDD` → 序数日（跨年跨月的间隔只能这么算）。"""
    text = str(int(date))
    return datetime.date(int(text[:4]), int(text[4:6]), int(text[6:])).toordinal()


def _index_closes(ctx: Any, code: str) -> list[tuple[int, float]]:
    """指数日线的 `(date, close)` 升序。

    走 `_pack(ctx).bars(code, "1d")`（`docs/03` §2 的唯一取数入口）：同层的
    `_minute_coverage` 以前反查 `ctx.resource`，这一处也是同一类「绕过 DataPack
    直接读磁盘」（评审 A1 的「同层一起收」）。换数据包时两条一起换得掉。
    """
    pack = _pack(ctx)
    if pack is None:
        return []
    try:
        bars = pack.bars(code, "1d")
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


def _index_minute_closes(ctx: Any, code: str, period: str,
                         revealed: Sequence[Any]) -> list[tuple[int, float]]:
    """指数分钟线的 `(YYYYMMDDHHMM, close)` 升序（分钟周期优先精确时间对齐；缺分钟回退日线）。"""
    pack = _pack(ctx)
    if pack is None or not revealed:
        return []
    start = str(int(getattr(revealed[0], "date", 0) or 0))
    end = str(int(getattr(revealed[-1], "date", 0) or 0))
    try:
        bars = pack.bars(code, period, start=start, end=end)
    except Exception:                                # noqa: BLE001 — 读不到就回退日线
        return []
    pairs: dict[int, float] = {}
    for bar in bars or ():
        try:
            stamp = int(bar.date) * 10000 + int(getattr(bar, "time", 0) or 0)
            close = float(bar.close)
        except (TypeError, ValueError, AttributeError):
            continue
        if close > 0:
            pairs[stamp] = close
    return sorted(pairs.items())


def overlay_minute_ratios(bar_stamps: Sequence[int],
                          index_pairs: Sequence[tuple[int, float]],
                          max_gap_days: int = OVERLAY_MAX_GAP_DAYS) -> dict[str, Any]:
    """分钟周期按 `YYYYMMDDHHMM` 对齐到同一窗口起点；覆盖不足时交还日线兜底。"""
    empty = {"covered": False, "ratios": [], "pct": [], "note": OVERLAY_HINT,
             "first": None, "last": None}
    stamps = [int(ts) for ts, _close in index_pairs or ()]
    closes = [float(close) for _ts, close in index_pairs or ()]
    targets = [int(ts) for ts in bar_stamps or ()]
    if not stamps or not targets:
        return dict(empty)
    picks: list[float] = []
    for raw in targets:
        k = bisect.bisect_right(stamps, raw)
        if k <= 0:
            return dict(empty)
        if _ordinal(raw // 10000) - _ordinal(stamps[k - 1] // 10000) > max_gap_days:
            return dict(empty)
        picks.append(closes[k - 1])
    base = picks[0]
    if not base:
        return dict(empty)
    ratios = [value / base for value in picks]
    return {"covered": True, "ratios": ratios,
            "pct": [(ratio - 1.0) * 100.0 for ratio in ratios],
            "note": "", "first": ratios[0], "last": ratios[-1]}


def _overlay_payload(ctx: Any, bars: Sequence[Any] | None = None,
                     frame: Frame | None = None,
                     period: str | None = None) -> dict[str, Any] | None:
    """`chart.overlay`：`overlay_ratios()` 的结果 + 指数名（没有代码之外的私货）。

    票 19：比值序列**与 `chart.bars` 逐元素对齐**（界面按下标画线）。所以先在真 bar 上
    算（缺口判据要真日期），再按帧的分组取组内末值 —— 与指标线同一个规矩。
    `adr/0028`：分钟周期当指数具备分钟数据时按分钟精度对齐，否则平滑回退日线。
    """
    spec = getattr(ctx, OVERLAY_ATTR, None)
    if not spec:
        return None
    code = str(spec.get("index") or "")
    label = str(spec.get("label") or OVERLAY_LABELS.get(code) or code)
    payload: dict[str, Any] = {"index": code, "label": label, "covered": False,
                               "base_index": 0, "ratios": [], "pct": [],
                               "first": None, "last": None, "note": ""}
    session = current_session(ctx)
    revealed = (list(bars) if bars is not None else
                _revealed(session) if session.opened else [])
    if not revealed:
        payload["note"] = "还没开局"
        return payload
    cur_period = str(period or chart_state(ctx).get("period") or "1d")
    got: dict[str, Any] | None = None
    if periods.is_minute(cur_period):
        m_pairs = _index_minute_closes(ctx, code, cur_period, revealed)
        if m_pairs:
            candidate = overlay_minute_ratios(
                [int(bar.date) * 10000 + int(getattr(bar, "time", 0) or 0) for bar in revealed],
                m_pairs)
            if candidate.get("covered"):
                got = candidate
    if got is None:
        pairs = _index_closes(ctx, code)
        if not pairs:
            payload["note"] = "资源库里没有这只指数的日线"
            return payload
        got = overlay_ratios([bar.date for bar in revealed], pairs)
    payload.update(got)
    if frame is not None and payload.get("ratios"):
        ratios = _series_cells(payload["ratios"], frame)
        payload["ratios"] = ratios
        payload["pct"] = [(value - 1.0) * 100.0 if value is not None else None
                          for value in ratios]
        if ratios and ratios[0] is not None:
            payload["first"] = ratios[0]
        if ratios and ratios[-1] is not None:
            payload["last"] = ratios[-1]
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
              "fees", "fee_total", "cash_after", "pnl", "reason",
              # 票 03 只增：分钟档成交记在哪一根（`HHMM`），日/周/月为 `null`。
              # 契约口径：只进快照与存档，**不进 CSV**（15 列是硬门）。
              "bar_time")


def order_dialog(ctx: Any) -> dict[str, Any] | None:
    """当前开着的那一单（`dialogs.order`；没有就是 `None`）。"""
    got = getattr(ctx, ORDER_ATTR, None)
    return dict(got) if got else None


def _order_payload(ctx: Any, side: str, *, qty: Any, price: Any, max_qty: Any,
                   error: dict[str, Any] | None = None,
                   seq: int | None = None, blocked: bool = False,
                   bar_time: int | None = None) -> dict[str, Any]:
    """一单的载荷（`docs/03` §7 的 `dialogs.order`）。

    `seq` 每开一次框 +1：界面靠它判断「要不要把默认值填回输入框」——4 Hz 轮询里
    每次都回填会把用户刚敲的数量擦掉。提交失败时 `seq` 不变、只换 `error`。
    `blocked=True` = 这一单**根本下不了**（做空关闭 / 到期 / 没有可平的仓）：
    界面据此把输入框与提交键置灰，原因用 `error.text` 当 `title`（`docs/03` §11）。

    `bar_time`（票 03）：框里那一格价属于**哪一根分钟 K**，开框时定下来。
    播放中 / 按空格推进之后才提交时，成交价与成交根必须是同一根 —— 否则会
    「记在 B 根却用 A 根的收盘」。
    """
    if seq is None:
        seq = int(getattr(ctx, ORDER_SEQ_ATTR, 0)) + 1
        setattr(ctx, ORDER_SEQ_ATTR, seq)
    return {"seq": int(seq), "side": side, "label": ORDER_LABELS.get(side, ""),
            "qty": int(qty or 0), "price": float(price or 0.0),
            # 票 20（只增）：框里的默认价**显示串**。价格显示口径只有 `core/format.py`
            # 一份（≥1 元两位、<1 元三位）；界面拿它填输入框、也拿它判「用户有没有改价」，
            # 不再自己 `toFixed(2)`（<1 元的票会被框里的两位小数误导）。
            "price_text": fmt.price_text(price),
            "max_qty": int(max_qty or 0), "error": dict(error) if error else None,
            "blocked": bool(blocked), "bar_time": bar_time}


def _set_order_dialog(ctx: Any, payload: dict[str, Any] | None) -> None:
    setattr(ctx, ORDER_ATTR, payload)


def plan_dialog(ctx: Any) -> dict[str, Any] | None:
    """最近一次 `order.plan` 的结果（`dialogs.plan`；没算过就是 `None`）。

    形状就是 `trading.position_plan` 的返回值：`{qty, reason, cash, sellable, price}`。
    票 10 的下单框从这条快照字段取「预估股数」与「为什么下不了」。
    """
    got = getattr(ctx, PLAN_ATTR, None)
    return dict(got) if isinstance(got, dict) else None


def _set_plan(ctx: Any, payload: dict[str, Any] | None) -> None:
    setattr(ctx, PLAN_ATTR, dict(payload) if payload else None)


def _current_price(session: Any) -> float:
    try:
        return float(session.price())
    except (KernelError, TypeError, ValueError):
        return 0.0


def _view_bar(ctx: Any, session: Any) -> Any | None:
    """**视图游标**那一根分钟 K（票 03）；日 / 周 / 月档返回 `None`。

    分钟档缺省价、缺省量与 `bar_time` 都读这一个入口 —— 三处必须是同一根，否则
    「框里显示的价」「算出来的量」「成交记录里的那一根」会各说一套。
    当日一根分钟 K 都没有（缺口票）也给 `None`：那时退回日线口径，不编一个时间。
    """
    if not getattr(session, "opened", False):
        return None
    period = chart_state(ctx)["period"]
    if not periods.is_minute(period):
        return None
    bars, _view, _trimmed = _chart_view(ctx, session, period)
    return bars[-1] if bars else None


def _period_price(ctx: Any, session: Any) -> float:
    """当前周期的**参考成交价**（票 03，`spec.md` 决定 7）。

    * 分钟档 = 视图游标那根分钟 K 的收盘；
    * 日 / 周 / 月 = 当前根收盘（`docs/04` §2.1 的老口径，一厘米不动）。

    只在**用户没填价**时用（`order.open` 的初值、`order.plan` / `order.submit` 的缺省价）：
    框里那个数、算出来的量、成交价全是同一份。
    """
    bar = _view_bar(ctx, session)
    if bar is not None:
        return float(bar.close)
    return _current_price(session)


def _period_bar_time(ctx: Any, session: Any) -> int | None:
    """这一笔「记在哪一根」的 `HHMM`（票 03）：分钟档 = 视图游标那根的 `time`，否则 `None`。"""
    bar = _view_bar(ctx, session)
    if bar is None:
        return None
    try:
        return int(bar.time)
    except (TypeError, ValueError):
        return None


def _cmd_order_open(ctx: Any, args: dict[str, Any]) -> None:
    """开下单框：默认量 = 内核算的最大可买/可卖，默认价 = 当前周期的参考价。

    这一单**根本下不了**（做空关闭 / 到期 / 没有可平的仓）时，框照样弹出来，原因写在
    框里（`dialogs.order.error` = 错误码 + 中文文案，`docs/03` §11），命令本身仍失败 ——
    界面按 `error.text` 说话，账与成交一动不动。

    票 03：分钟档的默认价 = **视图游标那根分钟 K 的收盘**（`_period_price`），算量也用
    同一个价 —— 框里的数与提交后成交的数因此不会差一格。
    """
    session = _require_mutable_training(ctx)
    side = str(args.get("side") or "").strip()
    if side not in trading.SIDES:
        raise KernelError("BAD_REQUEST", f"没有这个方向：{side or '（空）'}")
    _set_plan(ctx, None)          # 新开一单：上一次的预估作废，别让界面拿旧数
    price = _period_price(ctx, session)
    try:
        intent = session.order_intent(side, price)
    except KernelError as exc:
        _set_order_dialog(ctx, _order_payload(
            ctx, side, qty=0, price=price, max_qty=0,
            error={"code": exc.code, "text": exc.text}, blocked=True,
            bar_time=_period_bar_time(ctx, session)))
        raise
    _set_order_dialog(ctx, _order_payload(ctx, side, qty=intent["qty"],
                                          price=intent["price"],
                                          max_qty=intent["max_qty"],
                                          bar_time=_period_bar_time(ctx, session)))


def _cmd_order_plan(ctx: Any, args: dict[str, Any]) -> None:
    """按档位算可下股数（票 09）：**只算不改** —— 不动账、不成交、不改框里的数。

    结果进快照 `dialogs.plan`（`docs/03` §7）。算不出来也是 `ok`（`qty=0` + 人话
    `reason`）；只有入参不合法（方向 / 档位）才失败。`price` 可选，缺省 = 当前周期的
    参考价（分钟档 = 视图游标那根的收盘，票 03）。
    """
    session = _require_mutable_training(ctx)
    side = str(args.get("side") or "").strip()
    if side not in trading.SIDES:
        raise KernelError("BAD_REQUEST", f"没有这个方向：{side or '（空）'}")
    price = args.get("price")
    unit = _period_price(ctx, session) if price in (None, "") else price
    _set_plan(ctx, session.position_plan(side, args.get("fraction"), unit))


def _fill_text(trade: dict[str, Any]) -> str:
    """成交之后那一句提示（票 04，`spec.md` 决定 11）。

    形状照票面备注：`已买入 500 股 @ 37.16（费用 3.72，成交额 18,580.00）` —— 方向 / 数量 /
    价格 / 费用 / 成交额都要能一眼核账，所以数字全部取**这一笔成交**（`submit_order` 的
    返回值），界面不另算一遍（`docs/03` §1：口径只有内核一份）。

    四个方向各用各的动词（`ORDER_LABELS`：买入 / 卖出 / 开空 / 平空），不统一成「成交」：
    开仓与平仓在账上是两件事，用户看提示就得能分清。
    """
    verb = ORDER_LABELS.get(str(trade.get("side") or ""), "")
    qty = int(trade.get("qty") or 0)
    price = float(trade.get("price") or 0.0)
    fee = float(trade.get("fee_total") or 0.0)
    amount = float(trade.get("amount") or 0.0)
    # 价格按量级取位（`core/format.py`，票 05）；费用与成交额是**钱**，仍两位
    return (f"已{verb} {qty} 股 @ {fmt.price_text(price)}"
            f"（费用 {fee:.2f}，成交额 {amount:,.2f}）")


def _cmd_order_submit(ctx: Any, args: dict[str, Any]) -> None:
    """提交一单（框里的数量/价格）：成交后框关掉，被拒时框**留着**并把原因写进去。

    参数缺省取框里的值（`order.submit {}` 等于「照框里填的提交」）；`price` 缺省 =
    当前周期的参考价（日 / 周 / 月 = 当前根收盘；分钟档 = 视图游标那根分钟 K 的收盘，
    票 03）。给了 `fraction` 就**不再看 `qty`**：股数由 `Session.position_plan` 算
    （与 `order.plan` 同一份口径），算出来 0 就拒单并把那句人话当原因（不静默改成别的数量）。

    成交记录的 `bar_time` 也在这里定：分钟档 = 视图游标那根的 `HHMM`，日 / 周 / 月 `null`。

    票 04：**成交成功**再走一步 —— 把「已买入 500 股 @ 37.16（费用 3.72，成交额 18,580.00）」
    送到提示条（`ui.toast`，与 `csv.export` 同一条通道；6 s 自收是界面那一侧的事）。
    被拒的那一单**只**写框里（`dialogs.order.error`），一条提示都不发：两条通道不混。
    """
    session = _require_mutable_training(ctx)
    dialog = getattr(ctx, ORDER_ATTR, None) or {}
    side = str(args.get("side") or dialog.get("side") or "").strip()
    price = args.get("price", dialog.get("price"))
    if price in (None, ""):
        price = dialog.get("price")
    if price in (None, ""):
        price = _period_price(ctx, session)     # 票 03：分钟档 = 游标那根的收盘
    # 成交根跟着**开框那一刻**定（`dialogs.order.bar_time`）：播放中或按空格推进之后再提交，
    # 价格与成交根必须是同一根，别出现「记在 B 根却用 A 根的收盘」。
    if "bar_time" in dialog:
        bar_time = dialog.get("bar_time")
    else:
        bar_time = _period_bar_time(ctx, session)
    fraction = args.get("fraction")
    try:
        if fraction in (None, ""):
            qty = args.get("qty", dialog.get("qty"))
        else:
            plan = session.position_plan(side, fraction, price)
            if int(plan["qty"]) <= 0:
                raise KernelError(
                    "ORDER_REJECTED",
                    f"算不出可下数量：{plan['reason'] or '这一档不到一手'}")
            qty = int(plan["qty"])
        trade = session.submit_dialog(side, qty, price, bar_time=bar_time)
    except KernelError as exc:
        if dialog:
            payload = dict(dialog)
            payload["error"] = {"code": exc.code, "text": exc.text}
            _set_order_dialog(ctx, payload)
        raise
    _set_order_dialog(ctx, None)
    _set_plan(ctx, None)          # 成交了：预估跟着框一起清掉
    _toast(ctx, _fill_text(trade))


def _cmd_order_cancel(ctx: Any, args: dict[str, Any]) -> None:
    """取消/关闭下单框：只把框收掉，**不动账、不产生成交**（幂等）。"""
    _set_order_dialog(ctx, None)
    _set_plan(ctx, None)


def _cmd_order_hold(ctx: Any, args: dict[str, Any]) -> None:
    """观望（H）：记一次决策，不成交、不动资金（`docs/03` §5）。"""
    _require_mutable_training(ctx).hold()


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
    """
    from . import settle as settle_provider            # noqa: PLC0415 — 避免 import 环

    try:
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
    """
    session = _opened_session(ctx)
    dialog = note_dialog(ctx) or {}
    seq = args.get("seq", dialog.get("seq"))
    if seq is None:
        raise KernelError("BAD_ARGS", "要保存哪一笔成交的理由？先点开一个气泡")
    session.set_reason(seq, args.get("text"))
    _set_note(ctx, None)
    _refresh_settlement(ctx)


def _cmd_trade_delete(ctx: Any, args: dict[str, Any]) -> None:
    """删掉一笔成交（只增不改的新命令）：理由跟着一起消失，账本按剩下的成交重放。"""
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
def _minute_index_of(trade: dict[str, Any], bars: list[Any]) -> int | None:
    """分钟档按（日期, 时间）定位成交那一根（票 03，`spec.md` 决定 8）。

    聚合根的 `time` 是**组内末根的 time**（`periods.aggregate_minutes`），所以「同日第一根
    `time >= 成交那根的 time`」同时满足两种读法：

    * 同一档：找到的就是成交那一根本身（`time` 相等）；
    * 5 分成交切到 15 分：落到包含它的那个桶（桶的 `time` 是桶内最后一根的 time）；
    * 15 分成交切到 5 分：落到该桶的最后一根 5 分钟根（这一笔属于的那根 K 的右端）。

    当天一根都对不上（跨档换到更粗的级别、桶表缺这一根）就给当天最后一根；连这一天都
    不在图上（还没揭示 / 滚出窗口）给 `None` —— 图不画，气泡仍可开。
    """
    date = int(trade.get("date") or 0)
    stamp = trade.get("bar_time")
    if not date or stamp is None:
        return None
    try:
        hhmm = int(stamp)
    except (TypeError, ValueError):
        return None
    last: int | None = None
    for position, bar in enumerate(bars):
        if int(getattr(bar, "date", 0)) != date:
            continue
        last = position
        if int(getattr(bar, "time", 0)) >= hhmm:
            return position
    return last


def _chart_index_of(trade: dict[str, Any], bars: list[Any], period: str) -> int | None:
    """这一笔成交在**当前周期**的 `chart.bars` 数组里是第几根（画标记用）。

    返回值是**会话绝对下标**（`Frame.at()` 的口径）：
    * 日线：`chart.bars` 是已揭示的日线（含左侧上下文），`trades[].index` 是**会话下标**
      （绝对）—— 票 19 起这个下标要经 `Frame.at()` 换算成图元下标（那里统一减 `base`），
      所以这里原样返回，只在负值时给 `None`；
    * 周/月：聚合根的 `date` = 组内最后一个交易日，找第一根 `date >= 成交日`（聚合段与
      会话同空间，且这几档 `Frame.base` 恒 0，段内位置就是绝对下标）；
    * 分钟：按（日期, 时间）定位（票 03 起不再恒 `None`）——
      `trades[].bar_time` 是下单时视图游标那根的 `HHMM`，见 `_minute_index_of`。
    """
    if periods.is_minute(period):
        return _minute_index_of(trade, bars)
    if period == "1d":
        position = int(trade.get("index") or 0)
        return position if position >= 0 else None
    target = int(trade.get("date") or 0)
    for position, bar in enumerate(bars):
        if int(getattr(bar, "date", 0)) >= target:
            return position
    return None


def _markers(ctx: Any, session: Any, bars: list[Any], period: str,
             frame: Frame | None = None) -> list[dict[str, Any]]:
    """`chart.markers[]`（`docs/03` §7 + 票 10 的 `chart_index`）。

    两套下标都给（lead 2026-11-21 定的口径）：

    * `index` = `trades[].index − session.start_index`（窗口相对，和 `session.index`、
      `settlement.markers[].index`、`settle.jump` 同一套；`note.open`/门都用它）；
    * `chart_index` = 这一根在 `chart.bars` 数组里的位置（`chart.js` 只按
      `chart_index − windowInfo().from` 落笔）；算不出来给 `null`（图不画、气泡仍可开）。
      分钟档按（日期, 时间）定位（票 03），所以它不再恒为 `null`。
      票 19：`chart.bars` 是一帧的图元，这里统一走 `frame.at()` 换算（不在帧里 → `null`）。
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
        position = _chart_index_of(trade, bars, period)
        rows.append({
            "seq": seq,
            "index": max(0, int(trade.get("index") or 0) - offset),
            "chart_index": frame.at(position) if frame is not None else position,
            "side": str(trade.get("side") or ""),
            "price": float(trade.get("price") or 0.0),
            "reason": reason,
            "has_reason": bool(reason.strip()),
            "collapsed": open_seq != seq,
        })
    return rows


# ---------------------------------------------------------------- 分区

#: 票 05：价格口径自述（只增不改，`docs/03` §7）。没库 / 包模式 → `raw`
ADJUST_KEYS = ("basis", "schema", "base_date", "codes")


def _adjust_section(ctx: Any) -> dict[str, Any]:
    """这一局读到的价格是什么口径（**只增**的一条快照字段：`session.adjust`）。

    为什么要有：界面的关于页要照实告诉用户「你看到的是前复权价，基准日 2026-02-27，
    不是当时的盘口成交价」（`docs/00` D1 用户故事 9）。口径只有数据层知道（读没读到因子表、
    表里的基准日是哪天），所以在**取数的那一侧**问它，界面上不写第二份判断。

    * 资源库目录模式：`ResourceLibrary.adjust()` → `{"basis": "qfq", "base_date": …}`；
    * 数据包模式（`ctx.pack` 是 `FilePack`）/ 没有库：`{"basis": "raw", …}` —— 包里的价格
      已经是复权价（票 11 打包时折的），但**包自己不带基准日**，所以这里不冒充 qfq：
      宁可说「不是目录库」，也不编一个基准日（`adr/0023` 决定 11 的同一口径：不编数据）。
    * 老字段一个都不动：这是**新增的键**，`session` 其余键与语义照旧（`adr/0015` 只增不改）。
    """
    default = {"basis": "raw", "schema": "", "base_date": None, "codes": 0}
    lib = getattr(ctx, "resource", None)
    getter = getattr(lib, "adjust", None)
    if not callable(getter):
        return default
    try:
        got = getter()
    except Exception:                                  # noqa: BLE001 — 口径说不清不该打断快照
        return default
    if not isinstance(got, dict):
        return default
    return {key: got.get(key, default[key]) for key in ADJUST_KEYS}


def _session_section(ctx: Any) -> dict[str, Any]:
    payload = current_session(ctx).snapshot()
    payload["adjust"] = _adjust_section(ctx)       # 票 05：只增一个键
    return payload


def _float_pnl_pct(account: dict[str, Any], price: float) -> float | None:
    """浮盈比例（票 08，`spec.md` 决定 16）：浮盈 ÷ **持仓总市值**。

    分母 = 多头市值 + 空头市值（都按现价算），**不是成本** —— 用户看的是「这段浮盈占我
    现在这笔仓位几个点」，不是「占我当初投了多少钱」。空仓（两条腿都 0 股）给 `None`：
    界面显示「—」，不把 0 当成「刚刚打平」。

    单位与 `session.bar.change_pct` 同口径：**百分数**（2.35 表示 2.35%），界面只加 `%`。
    """
    long_leg = account.get("long") or {}
    short_leg = account.get("short") or {}
    long_qty = int(long_leg.get("qty") or 0)
    short_qty = int(short_leg.get("qty") or 0)
    long_cost = float(long_leg.get("cost") or 0.0)
    short_cost = float(short_leg.get("cost") or 0.0)
    long_value = long_qty * price
    short_value = short_qty * price
    total_value = long_value + short_value
    if total_value <= 0:                       # 空仓 / 还没开盘价 → 没有分母
        return None
    pnl = long_qty * (price - long_cost) + short_qty * (short_cost - price)
    return pnl / total_value * 100.0


def _account_section(ctx: Any) -> dict[str, Any]:
    """账户：开局后**照会话的账本**给（票 06 的 `Session.account()`，`docs/04` §2.3）。

    没开局时给默认值：现金取**当前** `Settings`（设置页改的是「下一局」的默认参数，
    给它的正是这份预览）；`stop_price` 由票 13 的 `mark.stop` 管，两处都带上。
    `float_pnl_pct` 由票 08 增补（只增不改）：浮盈 ÷ 持仓总市值，空仓为 `None`。

    `initial_cash`（票 08 / release-1.0，只增不改）：**本局**开局时抓的资金（`Session.initial_cash`），
    状态条用它算「总资产 − 初始资金」。设置里的 `initial_cash` 是下一局默认值、局中可改，
    所以这里**开局后不许**回头读 `ctx.settings`；没开局时才给当前设置的预览值。
    """
    session = current_session(ctx)
    if session.opened:
        payload = dict(session.account())
        payload["stop_price"] = stop_price(ctx)
        payload["float_pnl_pct"] = _float_pnl_pct(payload, session.price())
        payload["initial_cash"] = float(session.initial_cash)
        return payload
    settings = getattr(ctx, "settings", None)
    cash = float(getattr(settings, "initial_cash", 100000.0))
    return {
        "cash": cash,
        "equity": cash,
        "long": {"qty": 0, "cost": 0.0, "frozen": 0},
        "short": {"qty": 0, "cost": 0.0},
        "stop_price": stop_price(ctx),
        "float_pnl_pct": None,
        # 没开局：这份是「下一局」的预览（与 `cash` 同一个数）
        "initial_cash": cash,
    }


# ---------------------------------------------------------------- 票 19：帧窗口

class Frame:
    """这一帧的「真 bar ↔ 图元」换算（票 19）。

    图元（cell）= 真 bar 按 `every` 根一组合并出来的那一个：`o` 取组内第一根的开盘、
    `h`/`l` 取极值、`c` 取末根收盘、`v` 求和、时间戳取**组内末根**（于是末图元的日期
    就是视图游标那根，`chart.bars[-1].t` 与 `session.bar.time` 永远同一根）。

    分组**从末根往前对齐**：最后那一组恰好是最后 `every` 根，往前推。这样「可见窗口」
    永远是帧的尾部，界面按 `len(chart.bars) − visible` 截出来的就是内核算的那个窗口。

    `every == 1` 时图元就是真 bar，`from` 为 0 时与旧行为逐字节相同 —— 1d 档恒为此情况
    （`CONTEXT_BARS + span` ≤ 800 < `FRAME_COLUMNS`），所以日/周/月的快照一个字节都没变。
    """

    __slots__ = ("from_index", "every", "bars", "total", "span", "base")

    def __init__(self, from_index: int, every: int, bars: list[Any],
                 total: int, span: int, base: int = 0) -> None:
        self.from_index = int(from_index)
        self.every = max(1, int(every))
        self.bars = bars
        self.total = int(total)
        self.span = int(span)
        #: 这个数组的 [0] 在**会话下标空间**（`session.bars`）里的位置。1d 的左侧上下文
        #: 裁剪之后 `chart.bars[0]` 不再等于 `session.bars[0]`，`trades[].index` /
        #: 标注的 `index` 仍是会话下标，换算时先减掉它（分钟/周月是另一套空间，恒 0）。
        self.base = int(base)

    def at(self, index: Any) -> int | None:
        """真 bar 下标 → 图元下标；`None` / 不在帧里 → `None`（界面据此不画）。

        分组**从末根往前数**（`(total-1-index) // every`），所以首组不满也不影响换算。
        """
        if index is None:
            return None
        try:
            value = int(index) - self.base
        except (TypeError, ValueError):
            return None
        if value < self.from_index or value >= self.total:
            return None
        back = (self.total - 1 - value) // self.every
        if back >= len(self.bars):
            return None
        return len(self.bars) - 1 - back

    def payload(self) -> dict[str, int]:
        """`chart.frame`（只增字段）：图元 ↔ 真 bar 的换算表。

        票 21 **只增**一个 `base`：`from` / `total` / `bars` 都在「这一帧那一段」里数，
        `base` 才是这一段 [0] 在**会话绝对下标**（`session.bars` / `trades[].index` /
        `chart.ruler` 落盘那份）里的位置。1d 的左侧上下文被 `CONTEXT_BARS` 裁掉之后它才
        非 0，分钟 / 周 / 月恒 0。

        没有它这张表**换算不全**：`from == 0` 只说明「帧首 = 段首」，不说明「段首 = 第 0 根
        真 bar」。票 19 的 `_ruler_payload` 正是把这两个不等价的事当成一件，于是 1d 里尺子
        把**真下标**当图元下标发出去（1764 而不是 241）。
        """
        return {"from": self.from_index, "every": self.every,
                "bars": len(self.bars), "total": self.total, "base": self.base}

    def real(self, index: Any) -> int | None:
        """图元下标 → 它**末根**的真 bar 下标（`at()` 的逆；越界给 `None`）。

        落盘的键是「那一根的日期」，所以换算必须回到真 bar 空间：图元 i 覆盖真 bar
        `[total-(n-i)*every, total-(n-1-i)*every)`，取末根 = 这一列"走到最后"的那根。
        """
        if index is None:
            return None
        try:
            value = int(index)
        except (TypeError, ValueError):
            return None
        if value < 0 or value >= len(self.bars):
            return None
        back = len(self.bars) - 1 - value
        return self.base + self.total - 1 - back * self.every


def _merge_cells(bars: Sequence[Any], start: int, every: int) -> list[Any]:
    """`bars[start:]` 按 `every` 根一组合并成图元（末组与末根对齐，见 `Frame`）。"""
    out: list[Any] = []
    end = len(bars)
    if end <= start:
        return out
    while end > start:
        head = max(start, end - every)
        group = bars[head:end]
        first, last = group[0], group[-1]
        out.append(Bar(int(last.date), int(getattr(last, "time", 0) or 0),
                       float(first.open),
                       max(float(bar.high) for bar in group),
                       min(float(bar.low) for bar in group),
                       float(last.close),
                       sum(float(bar.volume) for bar in group),
                       float(getattr(first, "pre_close", first.open) or first.open),
                       sum(int(getattr(bar, "trading_days", 1) or 1) for bar in group)))
        end = head
    out.reverse()
    return out


def _frame(bars: Sequence[Any], visible: Any, period: str, base: int = 0) -> Frame:
    """把「已揭示 + 左侧上下文」裁成**这一帧要装的那一段**，并按屏幕列合并。

    * `every = ceil(可见根数 / FRAME_COLUMNS)` —— 一屏最多画 `FRAME_COLUMNS` 个图元；
      放大（`visible` 变小）就自动回到 1 根 = 1 根，缩到 100% 才合并；
    * 帧只带尾部 `visible + PAN_MARGIN` 根真 bar（按 `every` 向上取整到整组），
      于是「往左翻」的余量仍是 `PAN_MARGIN` 个图元，界面那边一次都不用改；
    * `period` 只用来决定 `t` 长什么样（`_bar_row` 自己做），这里不另算一套。
    """
    total = len(bars)
    if not total:
        return Frame(0, 1, [], 0, 0)
    try:
        shown = int(visible)
    except (TypeError, ValueError):
        shown = total
    shown = max(1, min(shown or total, total))
    every = max(1, -(-shown // FRAME_COLUMNS))          # 向上取整
    span = min(total, shown + PAN_MARGIN)
    groups = -(-span // every)                          # 组数（末组对齐末根）
    start = max(0, total - groups * every)
    cells = _merge_cells(bars, start, every)
    return Frame(start, every, cells, total, total - start, base)


def _series_cells(values: Sequence[Any], frame: Frame) -> list[Any]:
    """一条指标序列按帧的分组取**组内最后一个有效值**（全空的一组给 `None`）。

    与 K 线的合并同一个粒度、同一套分组（从末根往前数）：图上第 i 个图元那一列的指标
    读数 = 那一组走到末根时的值。
    """
    out: list[Any] = []
    every = frame.every
    start = frame.from_index
    end = frame.total
    while end > start:
        head = max(start, end - every)
        value = None
        for position in range(head, min(end, len(values))):
            candidate = values[position]
            if candidate is not None:
                value = candidate
        out.append(value)
        end = head
    out.reverse()
    return out


def _chart_section(ctx: Any) -> dict[str, Any]:
    session = current_session(ctx)
    state = chart_state(ctx)
    period = state["period"]
    hide_date = bool(session.snapshot().get("hide_date", True))
    bars, view, trimmed_from = _chart_view(ctx, session, period)
    # 可见窗口归票 05：`zoom.total` 仍是**已揭示的真 bar 根数**（百分比、缩放下限、
    # 判据都按它，一个数都没改）；票 19 只是把「这一帧要画的那一段」按屏幕列合并成
    # `frame.bars` 个图元 —— 见 `_frame()`。
    zoom = session.zoom_view(len(bars))
    frame = _frame(bars, zoom["visible"], period, _base_of(session, bars, period))
    rows = _bar_rows(ctx, frame.bars, period, hide_date)
    drawings, undo_depth, drawings_missing, drawings_total = _drawings_payload(
        ctx, bars, period, hide_date, frame)
    return {
        "period": period,
        "zoom": zoom,
        "indicators": _indicator_section(bars, state, frame),
        "bars": rows,
        # 票 19（只增不改）：这一帧的图元 ↔ 真 bar 的换算表。`chart.bars` 里第 i 个图元
        # 覆盖真 bar `[from + i*every, from + (i+1)*every)`；`every == 1` 且 `from == 0`
        # 时与「已揭示全量原样发出」逐字节等价（1d 在 span ≤ 900 根时恒等于这种情况）。
        "frame": frame.payload(),
        # 票 06：视图游标（`adr/0012`、`docs/08` §5）—— 分钟周期推的是当日下一根，
        # 交易游标只在跨日那一下 +1；界面每 250 ms 读一帧，所以它必须随帧更新。
        "view": view,
        # 票 06/01：这票的分钟覆盖（或超预算截过）时给文字，无缺口 null。
        "minute_note": _minute_note(ctx, session, trimmed_from),
        "overlay": _overlay_payload(ctx, bars, frame, period=period),
        # 票 10：买卖点标记（有理由时界面画 5px 圆点；`note.open` 的那一条 `collapsed=false`）
        "markers": _markers(ctx, session, bars, period, frame),
        "annotations": _annotations_for(ctx, frame),
        "ruler": _ruler_payload(ctx, frame),
        # 票 11：画线八项 + 撤销栈深度（`adr/0014`）
        # 票 10：坐标存日期（`adr/0021` 决定 4）—— 这里给的是**按当前级别反查过下标**的那一份；
        # `drawings_missing` 是「日期不在图上、这一帧画不出来」的条数（图例据此标出），
        # `drawings_total` 是各周期加起来的条数（当前级别之外的也在，只是不画）。
        "drawings": drawings,
        "undo_depth": undo_depth,
        "drawings_missing": drawings_missing,
        "drawings_total": drawings_total,
    }


def _fmt(date: int) -> str:
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _fmt_minute(date: int, time: int) -> str:
    """`YYYY-MM-DD HH:MM`（`docs/03` §4：分钟周期的时间戳格式）。"""
    return f"{_fmt(date)} {int(time) // 100:02d}:{int(time) % 100:02d}"


# ---------------------------------------------------------------- 周期

def _base_of(session: Any, bars: Sequence[Any], period: str) -> int:
    """`bars[0]` 在**会话下标空间**里的位置（票 19：1d 的左侧上下文裁剪才会非 0）。

    `trades[].index`、标注的 `index`、`mark.ruler` 的 `bar1/bar2` 都是「已揭示日线里的
    第几根」（绝对下标）。日线图不再从上市第一天起给，所以这两套下标差一个 `base`；
    分钟 / 周 / 月走的是另一套空间（日期或聚合根），恒 0。
    """
    if period != "1d":
        return 0
    return max(0, len(getattr(session, "bars", None) or ()) - len(bars))


def _chart_view(ctx: Any, session: Any,
                period: str) -> tuple[list[Any], dict[str, Any], int]:
    """当前周期的图表 bars（已按视图游标裁）+ `chart.view` + 「超预算截过」的左边界日期。

    * `1d`：`Session.bars`（唯一裁剪点，已按交易游标裁过）；
    * `1w` / `1M`：把**已裁过的日线**再聚合 —— 未完成的周/月自然只到游标日
      （`date` = 组内最后一个交易日 = 游标日，`close` = 当日日线 close）；
    * `5m/15m/30m/60m/120m`：向数据源要**整段**（已揭示日线的首日 → 游标日，票 01 /
      `adr/0020`：与日线图同一个左边界，没有「最近 N 天」），聚合成该周期后按视图游标
      裁到当日第 `view.index` 根（票 06）：先由 `Session.bars` 决定哪几天已揭示
      （游标日之后一分钟都不读：`end` = 游标日），再由 `Session.minute_frame` 在当日里
      裁 —— 裁剪只有这两处，各管一个维度，渲染层不再裁。超了 `MINUTE_BARS_LIMIT` 才在
      **裁完之后**再留尾部（截在前者之前会把当日起点切掉、末根换成别的时点）。

    第三个返回值 = 截尾之后最左那根的日期（没截 = 0）：`chart.minute_note` 靠它说清
    「图上少的是更早的分钟」。
    """
    if not getattr(session, "opened", False):
        return [], session.view_payload(period, 0), 0
    if period == "1d":
        return _revealed(session), session.view_payload(period, 1), 0
    if period in periods.DAILY_PERIODS:
        return (periods.aggregate(_revealed(session), period),
                session.view_payload(period, 1), 0)
    bars, bars_in_day = session.minute_frame(_minute_window(ctx, session, period))
    trimmed_from = 0
    if len(bars) > MINUTE_BARS_LIMIT:
        bars = bars[-MINUTE_BARS_LIMIT:]
        trimmed_from = int(bars[0].date)
    return bars, session.view_payload(period, bars_in_day), trimmed_from


def _chart_bars(ctx: Any, session: Any, period: str) -> list[Any]:
    """`_chart_view` 的 bars 那半边（缩放/指标/标记只关心根数）。"""
    return _chart_view(ctx, session, period)[0]


def _chart_cache(ctx: Any) -> dict[Any, list[Any]]:
    got = getattr(ctx, CHART_CACHE_ATTR, None)
    if got is None:
        got = {}
        setattr(ctx, CHART_CACHE_ATTR, got)
    return got


def _reset_chart_cache(ctx: Any) -> None:
    """把分钟取数缓存整份扔掉（换局 / 换库时调；`adr/0020` 决定 3「按票失效」）。"""
    setattr(ctx, CHART_CACHE_ATTR, {})


# ---------------------------------------------------------------- 分钟档全量（票 01 / adr/0020）

def _revealed(session: Any) -> list[Any]:
    """已揭示的日线，**左侧只带 `CONTEXT_BARS` 根上下文**（票 19 的唯一裁剪点）。

    `Session.bars` 是「上市至今 → 游标」（完整库之后动辄 6 000+ 根），而界面一屏最多画
    `FRAME_COLUMNS` 列：多出来的那几万根画出来也只有半个像素宽，却要占掉整帧 5/6 的字节。
    `docs/03` §10 的原话是「已揭示 + **左侧历史窗口**」—— 这里就是那个窗口的宽度，
    所以 8 个级别的左边界仍是同一个日期（`_minute_days` 读的也是这一份）。
    """
    bars = getattr(session, "bars", None) or []
    if not bars:
        return list(bars or ())
    start = int(getattr(session, "start_index", 0) or 0)
    keep = max(1, len(bars) - start) + CONTEXT_BARS
    if keep >= len(bars):
        return bars
    return bars[len(bars) - keep:]


def _minute_days(session: Any) -> tuple[int, int] | None:
    """这一局**已揭示**的日线区间 `(首日, 游标日)` —— 分钟窗口的左边界就是它。

    「开局第一根」= 已揭示日线的第一根 = 日线图上最左那一根（`Session.bars` 带着
    左侧 warmup，所以它比 `start_index` 更早，两处必须是同一个日期，否则切级别会断层）。
    """
    revealed = getattr(session, "bars", None) or []
    if not revealed:
        return None
    kept = _revealed(session)
    return int(kept[0].date), int(kept[-1].date)


def _minute_window(ctx: Any, session: Any, period: str) -> list[Any]:
    """分钟周期的取数窗口：**开局第一根 → 游标日**（`adr/0020` 决定 1）。

    8 个级别一律整段取，与日线图的左边界同一个日期：不再有「最近 N 个交易日」的基础
    窗口，也不再需要「缩到最左再缩小」去触发取数（懒加载整条路径已删）。取到的根数在
    `_chart_view` 里按视图游标裁一次、超预算再留尾部 —— 这里只负责「整段读出来」。

    缓存键 =（票、级别、首日、末日）：一份已聚合的 bars 在一天之内（同一天里切来切去、
    4 Hz 轮询）只读一次库；换局 / 换库 / 换一天才换 key。
    """
    pack = _pack(ctx)
    if pack is None or not getattr(session, "code", None):
        return []
    span = _minute_days(session)
    if span is None:
        return []
    first_day, last_day = span
    key = (session.code, period, first_day, last_day)
    cache = _chart_cache(ctx)
    hit = cache.get(key)
    if hit is not None:
        return hit
    try:
        got = list(pack.bars(session.code, period, _fmt(first_day), _fmt(last_day)))
    except (KernelError, OSError, ValueError) as exc:      # 取不到就空图，不崩屏
        append_log(f"[WARN] 取 {session.code} {period} 失败：{exc}")
        got = []
    while len(cache) >= CHART_CACHE_LIMIT:
        cache.pop(next(iter(cache)))
    cache[key] = got
    return got


def _minute_coverage(session: Any) -> tuple[int, int] | None:
    """这票的分钟起止 `(first, last)`；包报不出来 → `None`。

    问的是 `DataPack.minute_range()`（`docs/03` §2「唯一取数入口」，`adr/0015`）：
    分钟覆盖是**数据源**知道的事，与 `bars()` 同一层。评审 A1 之前这里是
    「拿 `session.pack` 的私有 `.lib` 反查 `ResourceLibrary.minute_ranges()`」，
    那一跳在 `DataPack` 契约之外 —— 平板包一接上，缺口提示会静默消失。
    按票缓存也搬进了 `DirectoryPack`（整表 3808 行只拷一次）。
    """
    pack = getattr(session, "pack", None)
    getter = getattr(pack, "minute_range", None)
    if not callable(getter):
        return None
    try:
        pair = getter(session.code)
    except (KernelError, OSError, ValueError, TypeError, AttributeError):
        return None
    if not pair:
        return None
    try:
        first, last = int(pair[0]), int(pair[1])
    except (TypeError, ValueError, IndexError):
        return None
    return (first, last) if first and last else None


def _minute_note(ctx: Any, session: Any, trimmed_from: int = 0) -> str | None:
    """`chart.minute_note`（`docs/08` §5）：分钟盖不住**开局第一根**时照实说一句。

    票 01 起这条提示管两件事（`adr/0020` 决定 3、6），都说「图上为什么看不到更早的分钟」：

    * `trimmed_from > 0` —— 这一段超过 `MINUTE_BARS_LIMIT` 根，只留了尾部；
    * 这票的分钟覆盖起点晚于开局第一根（或终点早于游标日）—— 数据本身没有。

    两种都不许假装左边界就是开局第一根。覆盖住整段 → `None`；未开局 / 资源库报不出这只票
    的分钟范围 → `None`（不给假话）。按**已揭示的整段**判（不是「今天推到哪」）—— 提示要
    在一局开头就稳定成立，不能推到缺口那几天才闪出来。
    """
    if not getattr(session, "opened", False) or not getattr(session, "code", None):
        return None
    span = _minute_days(session)
    if span is None:
        return None
    window_first, window_last = span
    coverage = _minute_coverage(session)
    if trimmed_from and trimmed_from > window_first:
        msg = (f"分钟只取了最近 {MINUTE_BARS_LIMIT} 根（{_fmt(trimmed_from)} 起），"
               "更早的没取")
        if coverage is not None and (coverage[0] > trimmed_from or coverage[1] < window_last):
            return f"{msg}；该票分钟数据 {_fmt(coverage[0])} ~ {_fmt(coverage[1])}"
        return msg
    if coverage is None:
        return None
    first, last_day = coverage
    if first <= window_first and last_day >= window_last:
        return None
    return f"该票分钟数据 {_fmt(first)} ~ {_fmt(last_day)}"


def _bar_rows(ctx: Any, bars: Sequence[Any], period: str,
              hide_date: bool) -> list[dict[str, Any]]:
    """`_bar_row` 的批量版：同一串 bars 在 4 Hz 轮询里不重建几万个 dict。

    票 01 之后 `chart.bars` 是整段（5 分档真库 23,617 根），每帧重算一次纯属浪费。
    key 里带级别 / 双盲态 / 长度 / 首末日期与 `id(bars)`：换局、换级别、解开双盲都会
    自动失效；`id()` 被复用也不会误命中（首末日期一起进 key）。
    """
    if not bars:
        return []
    first, last = bars[0], bars[-1]
    key = (period, bool(hide_date), len(bars),
           int(getattr(first, "date", 0) or 0),
           int(getattr(last, "date", 0) or 0),
           int(getattr(last, "time", 0) or 0),
           id(bars))
    cache = getattr(ctx, BAR_ROWS_ATTR, None)
    if not isinstance(cache, dict):
        cache = {}
        setattr(ctx, BAR_ROWS_ATTR, cache)
    hit = cache.get(key)
    if hit is not None and len(hit) == len(bars):
        return hit
    rows = [_bar_row(bar, period, hide_date) for bar in bars]
    if len(cache) >= BAR_ROWS_LIMIT:
        cache.clear()
    cache[key] = rows
    return rows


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


def _indicator_section(bars: list[Any], state: dict[str, Any],
                       frame: Frame | None = None) -> dict[str, Any]:
    """主图叠加 + 副图两条线的序列（已按帧合并到与 `chart.bars` 等长）。

    指标在**真 bar** 上算（与旧口径逐值相同），再按 `frame` 的分组取组内末值 ——
    所以每一根图元上的读数就是「那一列走到末根时」的读数，放大到 `every == 1` 时
    与不合并完全一样（票 19）。
    """
    main_key, sub_key = state["main"], state["sub"]
    main = indicators.compute(main_key, bars, state["params"].get(main_key))
    sub = indicators.compute(sub_key, bars, state["params"].get(sub_key))
    main_series = main["series"]
    sub_series = sub["series"]
    if frame is not None and frame.every > 1:
        main_series = {name: _series_cells(values, frame)
                       for name, values in main_series.items()}
        sub_series = {name: _series_cells(values, frame)
                      for name, values in sub_series.items()}
    elif frame is not None and frame.from_index:
        main_series = {name: list(values[frame.from_index:])
                       for name, values in main_series.items()}
        sub_series = {name: list(values[frame.from_index:])
                      for name, values in sub_series.items()}
    main_lines = _line_rows(main_key, main_series)
    sub_lines = _line_rows(sub_key, sub_series)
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
                    "confirm": _pending_confirm(ctx), "plan": plan_dialog(ctx)},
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
    """`args` → `Settings` 字段；只认 15 项里的名字，未知键忽略（界面别塞私货）。

    `keep_lines` 例外：它已经不是开局参数了（`adr/0021` 决定 8：语义改成「回看时显示画线」，
    默认开），开局面板送它上来也当没看见 —— 这一局显示不显示画线，由存档里那份设置说了算。
    """
    fixed = dict(TRAIN_START_MAP)
    out: dict[str, Any] = {}
    for name, value in args.items():
        field = fixed.get(name, name)
        if field == "keep_lines":
            continue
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
    reset_drawings(ctx, keep_last=False)             # 票 11/10：换局（含换票）从零开始画，上一局的也不留
    _reset_chart_cache(ctx)                          # 票 01：上一局的分钟 bars 不跟过来
    _set_confirm(ctx, None)
    _set_order_dialog(ctx, None)                     # 新一局：上一局没做完的下单框作废
    _set_note(ctx, None)                             # 上一局的理由气泡也收掉
    setattr(ctx, CSV_PATH_ATTR, None)                # 上一局导出的 CSV 路径不跟过来
    if state is not None:
        state.start()


# ---------------------------------------------------------------- nav.back / finish

def _cmd_nav_back(ctx: Any, args: dict[str, Any]) -> None:
    """回主界面：未结算训练中**只问不动**；读档回看已结算局直接退回主界面。"""
    state = getattr(ctx, "state", None)
    if state is not None and state.phase == "training":
        if getattr(current_session(ctx), "finished", False):
            _set_confirm(ctx, None)
            _set_order_dialog(ctx, None)
            _set_plan(ctx, None)
            current_session(ctx).close()
            state.reset()
            return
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
    """`train.finish`：**不带 `choice` = 「结束并结算」按下那一下**（只问不动），
    带 `choice` = 确认框里的三选一（`settle` / `abandon` / `continue`，票 09）。

    - `settle`：强平 → 统计 → 写存档 → 复盘态（`providers/settle.py`）；
    - `abandon`：回 `idle`，**不写存档**；
    - `continue`：留在训练里，`expired` 锁存位不回落（到期了也照样能继续看）。

    为什么「不带 `choice`」也要走这条命令：界面上的「结束并结算」和「返回」都要问
    同一组三选一，`train.finish {}` 就是「我要结束，先问我」—— 内核回一个
    `dialogs.confirm`，界面照快照弹框（`docs/03` §5 的 `confirm.*`）。
    """
    choice = str(args.get("choice") or "").strip()
    state = getattr(ctx, "state", None)
    if not choice:
        session = current_session(ctx)
        if state is not None and state.phase != "training":
            raise KernelError("BAD_PHASE", "当前没有在训练")
        if not session.opened:
            raise KernelError("BAD_PHASE", "还没开局：先开始训练")
        if getattr(session, "finished", False):
            raise KernelError("BAD_PHASE", "复盘回看只读，不能重新结算")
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


# ---------------------------------------------------------------- replay.* 与 zoom

def _require_training(ctx: Any) -> session_mod.Session:
    """推进/播放/缩放都只在训练中成立（未开局 → `BAD_PHASE`）。"""
    state = getattr(ctx, "state", None)
    if state is not None and state.phase != "training":
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    return current_session(ctx)


def _require_mutable_training(ctx: Any) -> session_mod.Session:
    """下单/推进/播放只在未结算训练中成立（已结算档案读回的回看态只读）。"""
    session = _require_training(ctx)
    if _read_only(ctx):
        raise KernelError("BAD_PHASE", "复盘回看只读，不能交易或推演")
    return session


def _cmd_replay_next(ctx: Any, args: dict[str, Any]) -> None:
    """推进一根（N / 空格 / 按钮 / 播放定时器都是这一条；`docs/03` §4）。

    两条游标（`adr/0012`、`docs/08` §5）：

    * 日 / 周 / 月：**按当前级别推进一根** —— 推到下一根聚合的结束交易日
      （周 = 该周最后一个交易日、月 = 该月最后一个交易日；日线 = 下一个交易日）。
      跨过的交易日逐日各记一次权益与 T+1 判定（`Session.step_level`，票 02）；
    * 分钟周期：**视图游标 +1** —— 推的是当前周期的下一根（15 分就是下一根 15 分），
      越过当日末根才把交易游标 +1 并归零。日内推一百根，T+1 / 到期 / 结算口径一厘米不动。

    界面只发这一条命令，游标一律由内核算（JS 里不许自己推）。
    """
    session = _require_mutable_training(ctx)
    period = chart_state(ctx)["period"]
    if not periods.is_minute(period):
        session.step_level(period)          # 票 02：周/月跨到下一根聚合的结束交易日
        return
    _, view, _trimmed = _chart_view(ctx, session, period)
    session.step_view(view["bars_in_day"])


def _cmd_replay_play(ctx: Any, args: dict[str, Any]) -> None:
    """开始播放：**界面**按 `session.speed` 定时发 `replay.next`（内核不自己起线程）。"""
    _require_mutable_training(ctx).play()


def _cmd_replay_pause(ctx: Any, args: dict[str, Any]) -> None:
    _require_training(ctx).pause()


def _cmd_replay_speed(ctx: Any, args: dict[str, Any]) -> None:
    """速度 1/2/4；坏值 → `BAD_CHOICE`（界面按 `error.text` 提示，不崩屏）。"""
    _require_mutable_training(ctx).set_speed(args.get("speed"))


def _cmd_chart_zoom(ctx: Any, args: dict[str, Any]) -> None:
    """`chart.zoom`：`visible:int`（目标可见根数）或 `delta:int`（档位，负=放大）。

    `total` 取**当前周期**的 bars 根数（票 08 的聚合）：8 个级别从票 01 起都是「开局第一根
    → 当前游标」的整段，于是 100% 在任何级别上都 = 开局至今全部已揭示。

    **缩放只改清晰度，不改数据范围**（`adr/0020` 决定 4）：100% 之后再按缩小没有「更早的
    一屏」可拉，`set_visible` 把它夹回全量 —— 原地不动，一次库都不读。
    """
    session = _require_training(ctx)
    period = chart_state(ctx)["period"]
    total = len(_chart_bars(ctx, session, period))
    if args.get("visible") is not None:
        session.set_visible(args.get("visible"), total)
        return
    delta = args.get("delta")
    if delta is None:
        raise KernelError("BAD_REQUEST", "chart.zoom 需要 visible 或 delta 之一")
    session.zoom(delta, total)


# ---------------------------------------------------------------- chart.period / chart.indicator

def _cmd_chart_period(ctx: Any, args: dict[str, Any]) -> None:
    """切周期：只换「图上看哪一级」，**不动**交易游标/持仓/成交（票面判据 4）。

    票 06：视图游标跟着回到**当日起点** —— 否则切到分钟周期后的第一次「下一根」又会
    跳整天（那正是用户反馈 2）；切回日线时 `chart.view.index` 由交易游标算，天然重合。

    票 01：**没有「回到默认窗口深度」这回事了** —— 8 个级别的窗口都是「开局第一根 →
    当前游标」，切周期只换聚合口径（`adr/0020` 决定 1、2），取数缓存按（票、级别、首日、
    末日）分键，所以两级各留一份、互不顶掉。
    """
    period = str(args.get("period") or "")
    if period not in periods.PERIODS:
        raise KernelError("BAD_REQUEST",
                          f"没有这个周期：{period or '（空）'}；只有 "
                          + " / ".join(periods.PERIODS))
    state = chart_state(ctx)
    state["period"] = period
    current_session(ctx).reset_view()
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
            "draw.add", "draw.delete", "draw.undo",
            "order.open", "order.submit", "order.cancel", "order.hold", "order.plan",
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
    # 票 11（画线八项 + 删除 + 撤销）
    bridge.register("draw.add", _cmd_draw_add)
    bridge.register("draw.delete", _cmd_draw_delete)
    bridge.register("draw.undo", _cmd_draw_undo)
    # P2-04（`adr/0018` 决定 4）：连续线段的顶点加/改
    bridge.register("draw.vertex", _cmd_draw_vertex)
    # 票 07（下单框与成交）
    bridge.register("order.open", _cmd_order_open)
    bridge.register("order.submit", _cmd_order_submit)
    bridge.register("order.cancel", _cmd_order_cancel)
    bridge.register("order.hold", _cmd_order_hold)
    # 票 09（仓位算量）：`order.plan` 只算不改，结果进 `dialogs.plan`
    bridge.register("order.plan", _cmd_order_plan)
    # 票 10（买卖点理由与 CSV；`trade.delete` 是「只增不改」的新命令）
    bridge.register("note.open", _cmd_note_open)
    bridge.register("note.close", _cmd_note_close)
    bridge.register("note.save", _cmd_note_save)
    bridge.register("csv.export", _cmd_csv_export)
    bridge.register("trade.delete", _cmd_trade_delete)

install()

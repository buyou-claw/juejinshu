"""`session` / `account` / `chart` / `trades` / `dialogs` 五个分区 + 开局/推进/周期/指标命令。

票 04 接 session + chart（日线）+ `train.start` / `nav.back` / `replay.next` /
`train.finish`；票 05 接播放与 zoom，票 06 接 account，票 07 接 dialogs + trades，
**票 08 接周期与指标**（`chart.period` / `chart.indicator`），票 10 接 markers。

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
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ...core import config
from ...core.errors import KernelError
from ...core.state import CONFIRM_CHOICES, CONFIRM_TEXT
from ...core.store import append_log, read_json, write_json_atomic
from ...domain import blind, indicators, periods, session as session_mod
from .. import bridge

# 会话与数据包挂在 `ctx` 上：一个内核一局、一份 pack（`api.py` 不动，`docs/03` §2）
SESSION_ATTR = "_jjs_live_session"
PACK_ATTR = "_jjs_live_pack"
CONFIRM_ATTR = "_jjs_confirm"
CHART_STATE_ATTR = "_jjs_chart_state"
CHART_CACHE_ATTR = "_jjs_chart_cache"
HEAL_STAMP_ATTR = "_jjs_chart_state_stamp"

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


# ---------------------------------------------------------------- 分区

def _session_section(ctx: Any) -> dict[str, Any]:
    return current_session(ctx).snapshot()


def _account_section(ctx: Any) -> dict[str, Any]:
    """账户默认值（持仓/成本/T+1 归票 06）。"""
    settings = getattr(ctx, "settings", None)
    cash = float(getattr(settings, "initial_cash", 100000.0))
    return {
        "cash": cash,
        "equity": cash,
        "long": {"qty": 0, "cost": 0.0, "frozen": 0},
        "short": {"qty": 0, "cost": 0.0},
        "stop_price": None,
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
        "overlay": None,
        "markers": [],
        "annotations": [],
        "ruler": None,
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
        # 只增不改：`chart.js`（票 04 的 `renderSnapshot`）读这个键拿主图线条
        "lines": main_lines,
        "panel_ratio": dict(PANEL_RATIO),
        "catalog": _catalog(),
    }


def build(ctx: Any) -> dict[str, Any]:
    return {
        "session": _session_section(ctx),
        "account": _account_section(ctx),
        "chart": _chart_section(ctx),
        "trades": [],
        "dialogs": {"order": None, "note": None, "confirm": _pending_confirm(ctx)},
    }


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


# ---------------------------------------------------------------- replay.* 与 zoom

def _require_training(ctx: Any) -> session_mod.Session:
    """推进/播放/缩放都只在训练中成立（未开局 → `BAD_PHASE`）。"""
    state = getattr(ctx, "state", None)
    if state is not None and state.phase != "training":
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    return current_session(ctx)


def _cmd_replay_next(ctx: Any, args: dict[str, Any]) -> None:
    """推进一根（N / 空格 / 按钮 / 播放定时器都是这一条；`docs/03` §4）。"""
    _require_training(ctx).next_bar()


def _cmd_replay_play(ctx: Any, args: dict[str, Any]) -> None:
    """开始播放：**界面**按 `session.speed` 定时发 `replay.next`（内核不自己起线程）。"""
    _require_training(ctx).play()


def _cmd_replay_pause(ctx: Any, args: dict[str, Any]) -> None:
    _require_training(ctx).pause()


def _cmd_replay_speed(ctx: Any, args: dict[str, Any]) -> None:
    """速度 1/2/4；坏值 → `BAD_CHOICE`（界面按 `error.text` 提示，不崩屏）。"""
    _require_training(ctx).set_speed(args.get("speed"))


def _cmd_chart_zoom(ctx: Any, args: dict[str, Any]) -> None:
    """`chart.zoom`：`visible:int`（目标可见根数）或 `delta:int`（档位，负=放大）。

    `total` 取**当前周期**的 bars 根数（票 08 的聚合）：切到 5m 时「全部已揭示」
    是 480 根而不是日线已揭示根数，否则百分比被日线根数夹住、回不去 100%。
    """
    session = _require_training(ctx)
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
            "chart.zoom", "chart.period", "chart.indicator")


def install() -> None:
    """把本票的命令挂上（幂等；别的票接同一命令时后注册的生效）。"""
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


install()

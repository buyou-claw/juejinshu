"""`session` / `account` / `chart` / `trades` / `dialogs` 五个分区 + 开局/推进命令。

票 04 接 session + chart（日线）+ `train.start` / `nav.back` / `replay.next` /
`train.finish`；票 05 接播放与 zoom，票 06 接 account，票 07 接 dialogs + trades，
票 08 接周期/指标，票 10 接 markers。

## 硬隔离（`docs/03` §10）

* `chart.bars` **只给已揭示部分**（`Session.bars` 是唯一裁剪点），末根 = 当前根；
* 隐藏日期时 `chart.bars[].t` 与 `session.bar.time` 都置 `""`；
* 训练中 `session.symbol` 恒为 `null`，真代码只留在 `Session.code` 里（内核内部用）。

## 命令

`docs/03` §5：`train.start(cash,span_days,allow_short,hide_date,hide_name,random_pick,symbol?)`、
`nav.back`（训练中只问不动）、`replay.next`（推进一根）、`train.finish(choice)`。
15 项参数 = `ctx.settings` 逐项被 `args` 覆盖，**只对那一局生效、不写回设置**（`docs/02` §6）。
"""
from __future__ import annotations

from typing import Any

from ...core import config
from ...core.errors import KernelError
from ...core.state import CONFIRM_CHOICES, CONFIRM_TEXT
from ...domain import blind, indicators, periods, session as session_mod
from .. import bridge

# 会话与数据包挂在 `ctx` 上：一个内核一局、一份 pack（`api.py` 不动，`docs/03` §2）
SESSION_ATTR = "_jjs_live_session"
PACK_ATTR = "_jjs_live_pack"
CONFIRM_ATTR = "_jjs_confirm"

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
        "overlay": None,
        "markers": [],
        "annotations": [],
        "ruler": None,
    }


def _fmt(date: int) -> str:
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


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


# ---------------------------------------------------------------- replay.next

def _cmd_replay_next(ctx: Any, args: dict[str, Any]) -> None:
    """推进一根（播放/暂停/速度归票 05）。"""
    state = getattr(ctx, "state", None)
    session = current_session(ctx)
    if state is not None and state.phase != "training":
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    session.next_bar()


# ---------------------------------------------------------------- 注册

COMMANDS = ("train.start", "nav.back", "train.finish", "replay.next")


def install() -> None:
    """把本票的四条命令挂上（幂等；别的票接同一命令时后注册的生效）。"""
    bridge.register("train.start", _cmd_train_start)
    bridge.register("nav.back", _cmd_nav_back)
    bridge.register("train.finish", _cmd_train_finish)
    bridge.register("replay.next", _cmd_replay_next)


install()

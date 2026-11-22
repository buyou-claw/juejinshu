"""`data` / `home` / `start` 三个分区 + 存档的六条命令（票 11）+ 复盘的两条（票 02）。

票 03 接「数据就绪部分」：`data` 分区的 `ready/state/error/resource_path/symbols/
daily_start/daily_end/minute_pack` 全部填真值，探测在**后台线程**里跑（`ResourceProbe`），
请求线程只读状态 —— 票面判据「读取 < 2 s 且不阻塞界面线程」。

票 11 接首页存档列表、4 项统计与 `archive.*` 六条命令（`docs/03` §5）：
`list / save / resume / delete / export / import`。默认值即 `docs/03` §7。

## 复盘（票 02，`adr/0011`）

* `review.open {id}`：读档 → 用 `stock.code`+`period` 重取 bars（存档不落 K 线）→
  恢复游标/持仓/成交/理由/止损 → `mark_review()` 解除双盲 → `seek(0)` 停在窗口第 1 根
  → 阶段进 `reviewing`。要不到行情就 `RESOURCE_MISSING` +「只给统计」，**不崩、不改档**。
* `review.exit`：回 `idle`，**存档一个字节都不动**（关掉的只是内存里这一份）。
* 复盘态只读：会改账本或游标的命令在 `live.require_writable()` **一处**拦掉
  （`docs/02` §7.5）；缩放 / 周期 / 理由 / 标注 / 尺子 / 点行跳转 / 导出 CSV 照常。

## 存档的读写分工

* **算术与格式**全在 `domain/archive.py`（11 列、`history.ini`、明细、`.zip`、续训）；
* 本文件只做三件事：**目录**（`<JJS_ROOT>\\records`）、**缓存**（4 Hz 轮询不许每帧
  重新解析 N 个 JSON）、**命令胶水**（把 `KernelError`/`OSError` 落成 `ARCHIVE_FAILED`）。

## 双盲对存档列表的影响（`docs/03` §10、`docs/04` §7 末尾）

训练中把真实起止日期摆在存档列表里，等于直接告诉受训者今天是哪天。所以
「有训练正在进行 + 开关打开」时，列表里的两列日期打码、天数给 `—`、真代码不给；
一回到 idle / 结算态，同一条记录自动变回真值（v1 `_hide_archive_dates()` 同口径）。
**打码只发生在快照出口**，盘上的存档永远是史实。
"""
from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any

from ...core import config
from ...core.errors import KernelError
from ...core.store import append_log
from ...data import resource
from ...domain import archive, blind, settlement
from ...domain import session as session_mod
from .. import bridge
from . import live as live_provider

RESOURCE_ERROR = {
    "code": "RESOURCE_MISSING",
    "title": "找不到行情资源库",
    "hint": "设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁",
}

# 分钟包至少这么多年才算「全量历史」（否则只是近 N 年包）
FULL_PACK_YEARS = 10

_PROBE_ATTR = "_jjs_data_probe"
DEFAULT_MINUTE_PACK = {"state": "none", "path": None, "years": FULL_PACK_YEARS}

#: 存档索引的缓存：`(指纹, [Record])`。指纹 = `records/` 下那几个文件的 mtime+size
_ARCHIVE_CACHE_ATTR = "_jjs_archive_cache"
#: 本局写进/读自哪一条存档：`(编号, 股票代码, 起点下标, 跨度)`。
#: 指纹对得上才复用那一条（续训回来再存不该新开一条；新开一局必须新编号）。
_ARCHIVE_ID_ATTR = "_jjs_archive_id"
#: 提示条序号（`docs/03` §7 的 `ui.toast`）
_TOAST_SEQ_ATTR = "_jjs_toast_seq"
#: 这一屏复盘是从哪条档进来的（票 03 的 `review` 分区：`{number, label, error}`）。
#: 由 `review.open` 记、`review.exit` / `train.start` / `train.finish` 清 ——
#: 界面据此区分「从存档进的复盘」（复盘外壳）与「刚结算那一局」（仍是 settle 屏）。
_REVIEW_ATTR = "_jjs_review"
#: 删除确认：等界面的 `confirm.yes/no`（挂在 live 的同一个 `dialogs.confirm` 上）
DELETE_KIND = "archive_delete"
DEFAULT_IMPORT_NAME = "存档包.zip"


# ---------------------------------------------------------------- data 分区（票 03）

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


# ---------------------------------------------------------------- 存档：目录与缓存

def records_dir(ctx: Any) -> Path:
    """`<JJS_ROOT>\\records`（`docs/03` §9）。`ctx.root` 是内核认的根（测试可换）。"""
    root = getattr(ctx, "root", None)
    return Path(root) / "records"


def _calendar(ctx: Any) -> list[int] | None:
    """交易日历（只给「明细里既没有天数也没有曲线」的老存档兜底）；读不到就是 `None`。"""
    lib = getattr(ctx, "resource", None)
    if lib is None:
        return None
    try:
        values = list(lib.calendar_values() or ())
    except Exception:                                   # noqa: BLE001 — 日历读不到不算错
        return None
    return [int(value) for value in values] or None


def _fingerprint(directory: Path) -> tuple[tuple[str, int, int], ...]:
    """存档目录的指纹：`history.ini` 与所有 `.json` 的 (名字, mtime_ns, size)。"""
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return ()
    parts: list[tuple[str, int, int]] = []
    for name in names:
        if name != archive.HISTORY_INI and not name.endswith(".json"):
            continue
        try:
            info = (directory / name).stat()
        except OSError:
            continue
        parts.append((name, int(info.st_mtime_ns), int(info.st_size)))
    return tuple(parts)


def cached_records(ctx: Any) -> list[archive.Record]:
    """存档列表（带缓存）：4 Hz 轮询不许每帧重新解析 N 个明细 JSON。"""
    directory = records_dir(ctx)
    stamp = _fingerprint(directory)
    cached = getattr(ctx, _ARCHIVE_CACHE_ATTR, None)
    if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == stamp:
        return cached[1]
    got = archive.list_records(directory, _calendar(ctx))
    setattr(ctx, _ARCHIVE_CACHE_ATTR, (stamp, got))
    return got


def drop_cache(ctx: Any) -> None:
    setattr(ctx, _ARCHIVE_CACHE_ATTR, None)


# ---------------------------------------------------------------- 存档：双盲打码

def _live_settings(ctx: Any) -> tuple[bool, bool]:
    """`(hide_date, hide_name)`：**正在训练**才打码，idle/复盘一律给真值。"""
    phase = str(getattr(getattr(ctx, "state", None), "phase", "idle"))
    if phase != "training":
        return (False, False)
    session = live_provider.current_session(ctx)
    settings = (getattr(session, "settings", None) if getattr(session, "opened", False)
                else None) or getattr(ctx, "settings", None)
    return (bool(getattr(settings, "hide_date", True)),
            bool(getattr(settings, "hide_name", True)))


def _archives(ctx: Any) -> list[dict[str, Any]]:
    hide_date, hide_name = _live_settings(ctx)
    return [record.payload(hide_date=hide_date, hide_name=hide_name)
            for record in cached_records(ctx)]


def _home_section(ctx: Any) -> dict[str, Any]:
    records = cached_records(ctx)
    return {
        "stats": archive.summary_of(records),
        "archives": _archives(ctx),
        # 只增：设置页「存档目录」那一行要用（`docs/02` §6 数据段）
        "records_dir": str(records_dir(ctx)),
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


# ---------------------------------------------------------------- review 分区（票 03）

def review_state(ctx: Any) -> dict[str, Any] | None:
    """这一屏复盘是从哪条档进来的（`None` = 不是从存档进来的）。"""
    got = getattr(ctx, _REVIEW_ATTR, None)
    return dict(got) if isinstance(got, dict) else None


def set_review(ctx: Any, number: int, label: str,
               error: dict[str, Any] | None = None) -> None:
    """记下「正在复盘 B<n>」；`error` 非空表示这一档是**降级复盘**（图取不到）。"""
    setattr(ctx, _REVIEW_ATTR, {"number": int(number), "label": str(label),
                                "error": dict(error) if error else None})


def clear_review(ctx: Any) -> None:
    """离开复盘（退出 / 开新局 / 结算）：下一次 `review` 分区回默认值。"""
    setattr(ctx, _REVIEW_ATTR, None)


def _review_section(ctx: Any) -> dict[str, Any]:
    """`review` 分区（`docs/03` §7，只增）：`{active, label, number, error}`。

    `active` 只在 `phase == "reviewing"` **且**这一屏确实是从存档读进来的时为真 ——
    刚结算那一局也停在 `reviewing`，但它是 settle 屏（`docs/02` §5/§7.5 两条入口
    只有第二条有档号）。界面按它选屏与选外壳，内核不替界面决定画什么。
    """
    got = review_state(ctx)
    active = bool(got) and _session_state(ctx) == "reviewing"
    payload = got or {}
    return {
        "active": active,
        "label": payload.get("label") if active else None,
        "number": int(payload.get("number")) if active and payload.get("number") is not None
        else None,
        "error": dict(payload["error"]) if active and isinstance(payload.get("error"), dict)
        else None,
    }


def build(ctx: Any) -> dict[str, Any]:
    return {"data": _data_section(ctx), "home": _home_section(ctx),
            "start": _start_section(ctx), "review": _review_section(ctx)}


# ---------------------------------------------------------------- 命令胶水

def toast(ctx: Any, text: str) -> None:
    """把一条提示送到快照 `ui.toast`（`docs/03` §7 的既定字段）。"""
    seq = int(getattr(ctx, _TOAST_SEQ_ATTR, 0) or 0) + 1
    setattr(ctx, _TOAST_SEQ_ATTR, seq)
    ui = getattr(ctx, "ui", None)
    if isinstance(ui, dict):
        ui["toast"] = {"text": str(text), "seq": seq}


def _failed(text: str, exc: Exception | None = None) -> KernelError:
    """存档写盘失败的统一出口：中文说明 + `ARCHIVE_FAILED`（`docs/03` §11 错误码）。"""
    detail = f"：{exc}" if exc else ""
    return KernelError("ARCHIVE_FAILED", f"{text}{detail}")


def _pending_delete(ctx: Any) -> dict[str, Any] | None:
    got = getattr(ctx, live_provider.CONFIRM_ATTR, None)
    if isinstance(got, dict) and got.get("kind") == DELETE_KIND:
        return dict(got)
    return None


def _set_pending_delete(ctx: Any, payload: dict[str, Any] | None) -> None:
    setattr(ctx, live_provider.CONFIRM_ATTR, payload)


def _session_state(ctx: Any) -> str:
    return str(getattr(getattr(ctx, "state", None), "phase", "idle"))


def _settlement_summary(ctx: Any, args: dict[str, Any]) -> dict[str, Any]:
    """明细里的 `summary`：**只消费**票 09 的 `settlement` 字典（`docs/03` §8），不产出。"""
    given = args.get("summary")
    if isinstance(given, dict):
        return dict(given)
    view = getattr(ctx, "settlement", None)
    if not isinstance(view, dict):
        return {}
    out: dict[str, Any] = {}
    if isinstance(view.get("summary"), dict):
        out.update(view["summary"])
    if isinstance(view.get("full"), dict):
        out["full"] = dict(view["full"])
    return out


def _journal_of(session: Any) -> list[dict[str, Any]]:
    """明细里的可选 `journal`：有理由的成交（`adr/0005`，与 CSV 同源）。"""
    out: list[dict[str, Any]] = []
    for row in getattr(session, "trades", ()) or ():
        if isinstance(row, dict) and str(row.get("reason") or "").strip():
            out.append(dict(row))
    return out


def _name_market(ctx: Any, code: str) -> tuple[str, str]:
    lib = getattr(ctx, "resource", None)
    if lib is None or not code:
        return ("", "")
    try:
        name = blind.symbol_name(lib, code)
        market = ""
        for row in lib.stocks() or ():
            if str(row.get("code") or "") == code:
                market = str(row.get("market") or "")
                break
    except Exception:                                   # noqa: BLE001 — 查名失败不该挡存档
        return ("", "")
    return (name, market)


def _pack_of(ctx: Any) -> Any:
    """`live` 的取数口（`periods.directory_pack` + 一个内核一份缓存）—— 不另建缓存。"""
    return live_provider._pack(ctx)                     # noqa: SLF001 — 同包内的唯一取数口


def _clear_confirm(ctx: Any) -> None:
    """把 `dialogs.confirm` 清掉（与 `live` 共用同一个挂载点）。"""
    setattr(ctx, live_provider.CONFIRM_ATTR, None)


def _clear_transients(ctx: Any) -> None:
    """清掉「上一局带过来」的临时 UI 状态：确认框 / 下单框 / 理由气泡 / 尺子。

    这些都在 `ctx` 上、都不进存档（`docs/03` §7 的 `dialogs` 与 `chart.ruler`）：
    换一档看盘时留着它们，界面就会弹出一个指着别的一局的气泡或确认框。
    """
    _clear_confirm(ctx)
    setattr(ctx, live_provider.ORDER_ATTR, None)
    setattr(ctx, live_provider.NOTE_ATTR, None)
    setattr(ctx, live_provider.RULER_ATTR, None)


def _stop_from_detail(detail: dict[str, Any]) -> float | None:
    """存档里的止损位：优先 `resume.stop_price`，其次 v1 顶层的 `stop_price`。"""
    resume = detail.get("resume") if isinstance(detail.get("resume"), dict) else {}
    stop = resume.get("stop_price")
    if stop is None:
        stop = detail.get("stop_price")
    return None if stop is None else float(stop)


def _publish_settlement(ctx: Any, session: Any) -> None:
    """把**这一档**的统计挂到 `settlement` 分区（复盘里的「看统计」读它）。

    为什么必须重算：`settlement` 分区只在 `reviewing` 给值，而复盘态现在可以从任意
    一条存档进来 —— 不重算就会把上一局（甚至刚结算那一局）的 14 项摆在另一局的
    复盘画面上。算的入口仍是 `domain.settlement.build` 一处（票 09 的口径）。
    """
    from . import settle as settle_provider           # noqa: PLC0415 — 避免 import 环

    setattr(ctx, settle_provider.SETTLE_ATTR, settlement.build(session))


def _clear_settlement(ctx: Any) -> None:
    from . import settle as settle_provider           # noqa: PLC0415 — 避免 import 环

    setattr(ctx, settle_provider.SETTLE_ATTR, None)


# ---------------------------------------------------------------- 本局 ↔ 存档编号

def _origin_stamp(session: Any) -> tuple[str, int, int]:
    """认一局用的指纹：`(真代码, 窗口起点, 跨度)`。换了局它就变。"""
    settings = getattr(session, "settings", None)
    return (str(getattr(session, "code", "") or ""),
            int(getattr(session, "start_index", 0) or 0),
            int(getattr(settings, "span_days", 0) or 0))


def bind_archive(ctx: Any, number: int, session: Any) -> None:
    """记住「这一局已经写进 B{number}」；下一次存盘更新同一条，不新开。"""
    setattr(ctx, _ARCHIVE_ID_ATTR, (int(number), _origin_stamp(session)))


def bound_archive(ctx: Any, session: Any) -> int | None:
    """本局绑着的那条存档号（指纹对不上就 `None` = 这是新的一局）。"""
    got = getattr(ctx, _ARCHIVE_ID_ATTR, None)
    if not (isinstance(got, tuple) and len(got) == 2):
        return None
    number, stamp = got
    if stamp != _origin_stamp(session):
        return None
    return int(number)


# ---------------------------------------------------------------- archive.save

def _cmd_archive_save(ctx: Any, args: dict[str, Any]) -> None:
    """把当前这局写成存档（Ctrl+S 走这条；票 09 结算后也调这条）。

    * 训练中存 → `Status=续训中`；结算后存 → `Status=已完成`；
    * `id` 给了就更新那一条（续训回来再存不该新开一条）；
    * 写盘失败 → `ARCHIVE_FAILED`，**这一局一点不动**（会话在内存里、`phase` 不变）。
    """
    session = live_provider.current_session(ctx)
    if not getattr(session, "opened", False):
        raise KernelError("BAD_PHASE", "还没开局，没有可存档的内容")
    phase = _session_state(ctx)
    status = archive.STATUS_RESUMING if phase == "training" else archive.STATUS_DONE

    ident = args.get("id")
    if ident is not None:
        number = archive.parse_ident(ident)
    else:
        number = bound_archive(ctx, session)
    directory = records_dir(ctx)
    code = str(getattr(session, "code", "") or "")
    name, market = _name_market(ctx, code)

    try:
        record = archive.save_record(
            directory, session, number=number, name=name, market=market,
            period=session_mod.TRAIN_PERIOD,
            stop_price=live_provider.stop_price(ctx), status=status,
            summary=_settlement_summary(ctx, args), journal=_journal_of(session))
    except OSError as exc:
        append_log(f"[ERROR] archive.save 失败：{exc}")
        raise _failed("写不了存档目录，这一局还在；检查目录权限后重试", exc) from None

    bind_archive(ctx, record.number, session)
    drop_cache(ctx)
    append_log(f"[INFO] archive.save → {directory / archive.HISTORY_INI}（{record.label}）")
    toast(ctx, f"已存档 {record.label}")


# ---------------------------------------------------------------- archive.list

def _cmd_archive_list(ctx: Any, args: dict[str, Any]) -> None:
    """重新扫一遍存档目录（导入/删除/拷盘之后界面发这条）。"""
    drop_cache(ctx)
    ident = args.get("id")
    if ident is not None and archive.find_record(records_dir(ctx), ident) is None:
        raise _failed(f"找不到这条存档：{ident}")


# ---------------------------------------------------------------- archive.resume

def _cmd_archive_resume(ctx: Any, args: dict[str, Any]) -> None:
    """续训：读档 → 用 `stock.code`+`period` **重新向数据源要 bars** → 恢复游标与账本。

    v1 不落 bars（有意：存档只存「练到哪」，行情永远现取）。双盲假名**重新生成**，
    真代码只从盘上读、不进快照（`docs/04` §7 末尾）。
    """
    phase = _session_state(ctx)
    if phase == "training":
        raise KernelError("BAD_PHASE", "正在训练中；先结束或放弃这一局，再继续别的存档")
    directory = records_dir(ctx)
    try:
        payload = archive.resume_payload(directory, args.get("id"))
    except KernelError:
        raise
    except OSError as exc:
        raise _failed("读不了存档目录", exc) from None

    detail = payload["detail"]
    settings = config.Settings.from_dict(detail.get("settings") or {})
    pack = _pack_of(ctx)
    if pack is None:
        raise KernelError("RESOURCE_MISSING",
                          "找不到行情资源库：设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁")
    code, period = payload["code"], payload["period"]
    try:
        bars = list(pack.bars(code, period))
    except KernelError:
        raise
    except Exception as exc:                            # noqa: BLE001 — 取数失败统一收口
        raise _failed(f"取不到 {code} 的行情，续不了这一局", exc) from None
    if not bars:
        raise _failed(f"取不到 {code} 的行情（资源库里没有这只票），续不了这一局")

    name, _market = _name_market(ctx, code)
    session = live_provider.current_session(ctx)
    archive.restore_session(session, detail, bars, settings=settings, name=name)
    session.pack = pack
    setattr(ctx, live_provider.STOP_ATTR, _stop_from_detail(detail))

    state = getattr(ctx, "state", None)
    if state is not None:
        if state.phase != "idle":
            state.reset()
        state.start()
    _clear_confirm(ctx)
    bind_archive(ctx, payload["record"].number, session)
    drop_cache(ctx)
    append_log(f"[INFO] archive.resume ← {payload['record'].label}"
               f"（cursor={session.cursor}）")


# ---------------------------------------------------------------- review.open / review.exit

def _missing_review_error(record: Any, code: str) -> dict[str, Any]:
    """降级复盘的原因（票 03 / `docs/02` §7.5「取数失败」）：中文说明 + `RESOURCE_MISSING`。

    文案里必须有「只给统计」四个字（判据按它断言），也要说清是哪一档、哪只票。
    """
    return {
        "code": "RESOURCE_MISSING",
        "title": f"找不到 {record.label} 的行情（{code or '空'}）",
        "hint": "只给统计与 11 列，不给图；存档一个字节都没动",
    }


def _archive_name(ctx: Any, detail: dict[str, Any], code: str) -> str:
    """这一档的真名：**存档里记着的那份优先**（写档那一刻查到的真名）。

    降级复盘时资源库里根本没有这只票，现查只会得到空串；存档里的 `stock.name`
    才是当时看到的那个名字。两份都没有才留空（界面退回代码）。
    """
    stock = detail.get("stock") if isinstance(detail.get("stock"), dict) else {}
    name = str(stock.get("name") or "").strip()
    if name:
        return name
    return _name_market(ctx, code)[0]


def _publish_stored_settlement(ctx: Any, detail: dict[str, Any], session: Any) -> None:
    """降级复盘的统计：**用存档里存的那份 summary**（没有就给空形状），不重算。

    图都取不到了，重算只会把「这一档当时算出来的结果」换成另一份数
    （`docs/02` §7.5：只给统计与 11 列）。买卖点仍按存档里的成交摆。
    """
    from . import settle as settle_provider           # noqa: PLC0415 — 避免 import 环

    payload = settlement.empty_payload()
    stored = detail.get("summary") if isinstance(detail.get("summary"), dict) else {}
    for key in settlement.SUMMARY_KEYS:
        if key in stored:
            payload["summary"][key] = stored[key]
    full = stored.get("full")
    if isinstance(full, dict):
        for key in settlement.FULL_KEYS:
            if key in full:
                payload["full"][key] = full[key]
    payload["markers"] = settlement.markers_of(
        getattr(session, "trades", ()) or (),
        start_index=int(getattr(session, "start_index", 0) or 0))
    setattr(ctx, settle_provider.SETTLE_ATTR, payload)


def _cmd_review_open(ctx: Any, args: dict[str, Any]) -> None:
    """读档进复盘（`docs/03` §5/§9、`docs/02` §7.5、`adr/0011`）。

    四步与蓝本（`archive.resume`）同源，只是终点不同 —— **进复盘态，不是回训练**：

    1. 读档：`archive.resume_payload`（没有明细的老档在这里就给中文错误）；
    2. 重取行情：存档不落 bars（`docs/04` §7），用 `stock.code` + `period` 现要；
    3. 恢复：游标 / 两本账 / 成交 / 理由 / 止损（`archive.restore_session`）；
    4. 进复盘：`mark_review()` 解除双盲 → `seek(0)` 回到窗口第 1 根 → `state.review()`。

    **取不到行情不再抛错（票 03）**：换成「降级复盘」—— 照进 `reviewing`，`review.error`
    填 `RESOURCE_MISSING` + 中文 title/hint，游标/成交能恢复多少恢复多少（bars 为空就空），
    `settlement` 用**存档里存的那份 summary**（没有就空）。存档一个字节都不写。

    顺手把这一档的统计挂回 `settlement`（看统计）并清掉上一局遗留的临时 UI 状态。
    """
    phase = _session_state(ctx)
    if phase == "training":
        raise KernelError("BAD_PHASE", "正在训练中；先结束或放弃这一局，再看存档")
    try:
        payload = archive.resume_payload(records_dir(ctx), args.get("id"))
    except KernelError:
        raise
    except OSError as exc:
        raise _failed("读不了存档目录", exc) from None

    record = payload["record"]
    detail = payload["detail"]
    code, period = payload["code"], payload["period"]
    settings = config.Settings.from_dict(detail.get("settings") or {})
    pack = _pack_of(ctx)
    bars: list[Any] = []
    error: dict[str, Any] | None = None
    if pack is None:
        error = _missing_review_error(record, code)
    else:
        try:
            bars = list(pack.bars(code, period))
        except Exception as exc:                      # noqa: BLE001 — 取数失败一律算「取不到」
            append_log(f"[WARN] review.open 取 {code} 的 {period} 失败：{exc}")
            bars = []
        if not bars:
            error = _missing_review_error(record, code)

    name = _archive_name(ctx, detail, code)
    session = live_provider.current_session(ctx)
    archive.restore_session(session, detail, bars, settings=settings, name=name,
                            allow_empty_bars=bool(error))
    session.pack = pack
    setattr(ctx, live_provider.STOP_ATTR, _stop_from_detail(detail))
    if error is None:
        _publish_settlement(ctx, session)             # 这一档的 6 项 + 14 项 + 买卖点
    else:
        _publish_stored_settlement(ctx, detail, session)
        append_log(f"[WARN] review.open {record.label} 降级："
                   f"{error['title']}（只给统计，不改档）")

    session.mark_review()                             # 双盲解除（真名/真日期），末端钉住
    if name:
        session.label = name                          # 真名（存档里记着的那份，别退回假名）
    session.seek(0)                                   # 窗口第 1 根（不是结算末根）
    state = getattr(ctx, "state", None)
    if state is not None:
        state.review()                                # idle → reviewing（其它阶段抛 BAD_PHASE）
    _clear_transients(ctx)
    bind_archive(ctx, record.number, session)
    set_review(ctx, record.number, record.label, error)
    drop_cache(ctx)
    append_log(f"[INFO] review.open ← {record.label}（cursor={session.cursor}，"
               f"{len(bars)} 根，{len(session.trades)} 笔）")


def _cmd_review_exit(ctx: Any, args: dict[str, Any]) -> None:
    """退出复盘：回首页（`idle`），**存档一个字节都不动**（不 save、不 touch）。

    内存里这一局要关掉（否则首页的「开始训练」会因为「已经在一局里了」被拒）；
    「关掉」只清内存，盘上的档照旧 —— 判据是存档目录里每个文件的 sha256 不变。
    """
    if _session_state(ctx) == "training":
        raise KernelError("BAD_PHASE", "正在训练中；先结束或放弃这一局")
    state = getattr(ctx, "state", None)
    if state is not None:
        state.reset()
    session = live_provider.current_session(ctx)
    if getattr(session, "opened", False):
        session.close()
    _clear_transients(ctx)
    _clear_settlement(ctx)
    clear_review(ctx)
    append_log("[INFO] review.exit → idle（不改档）")


# ---------------------------------------------------------------- archive.delete

def _cmd_archive_delete(ctx: Any, args: dict[str, Any]) -> None:
    """删一条：先弹 `confirm.dialog`（`confirm.yes/no`），确认过才真删。

    * `archive.delete {id}` → 只挂确认框，**一个字节都不删**；
    * `{id, confirm: true}` → 删（`id` 必须与挂着的那条一致）；
    * `{id, confirm: false}` → 取消。
    """
    directory = records_dir(ctx)
    ident = args.get("id")
    number = archive.parse_ident(ident)
    record = archive.find_record(directory, ident) if number is not None else None
    if record is None:
        raise _failed(f"找不到这条存档：{ident if ident is not None else '（空）'}")

    confirm = args.get("confirm")
    if confirm is None:
        payload = {
            "kind": DELETE_KIND,
            "id": record.label,
            "number": record.number,
            "title": "删除存档",
            "text": f"删除存档 {record.label}？删了不能恢复。",
            "choices": [],
            "phase": _session_state(ctx),
        }
        _set_pending_delete(ctx, payload)
        return

    pending = _pending_delete(ctx)
    if not confirm:
        _set_pending_delete(ctx, None)
        return
    if pending is not None and int(pending.get("number") or -1) != record.number:
        raise _failed(f"确认框问的是 {pending.get('id')}，收到的是 {record.label}；重来一次")

    try:
        removed = archive.delete_record(directory, record.number)
    except OSError as exc:
        append_log(f"[ERROR] archive.delete 失败：{exc}")
        raise _failed("删不掉存档（写不了存档目录）；文件还在，检查目录权限", exc) from None
    _set_pending_delete(ctx, None)
    drop_cache(ctx)
    bound = getattr(ctx, _ARCHIVE_ID_ATTR, None)
    if isinstance(bound, tuple) and int(bound[0]) == record.number:
        setattr(ctx, _ARCHIVE_ID_ATTR, None)
    append_log(f"[INFO] archive.delete {record.label}（{removed}）")
    toast(ctx, f"已删除 {record.label}")


# ---------------------------------------------------------------- archive.export / import

def _cmd_archive_export(ctx: Any, args: dict[str, Any]) -> None:
    """导出一个 `.zip` 存档包（11 列 + 明细 + 理由 + 版本号 `2.0.0`）。"""
    raw = args.get("path")
    target = Path(raw) if isinstance(raw, str) and raw.strip() else None
    try:
        path = archive.export_pack(records_dir(ctx), args.get("id"), target)
    except OSError as exc:
        raise _failed("导出失败：写不了目标文件", exc) from None
    append_log(f"[INFO] archive.export → {path}")
    toast(ctx, f"已导出 {path.name} → {path.parent}")


def _cmd_archive_import(ctx: Any, args: dict[str, Any]) -> None:
    """导入一个存档包：先校验版本号，再落到 `<JJS_ROOT>\\records\\`。

    三种给法（PC 优先）：`path`（盘上文件）、`b64`（浏览器文件选择器送上来）、
    都不给就看 `records\\*.zip` 里最新的那个（「把包丢进存档目录」这条路）。
    """
    payload = None
    path_arg = args.get("path")
    b64 = args.get("b64")
    if isinstance(b64, str) and b64.strip():
        try:
            payload = base64.b64decode(b64.split(",")[-1])
        except (ValueError, TypeError):
            raise _failed("导入失败：文件内容不是合法的 base64") from None
    elif not (isinstance(path_arg, str) and path_arg.strip()):
        newest = _newest_package(records_dir(ctx))
        if newest is None:
            raise _failed("没有存档包：把 .zip 放进 "
                          f"{records_dir(ctx)} 再点导入，或用「选择文件」")
        path_arg = str(newest)
    target = Path(path_arg) if isinstance(path_arg, str) and path_arg.strip() else None
    try:
        record = archive.import_pack(records_dir(ctx), path=target, payload=payload)
    except OSError as exc:
        raise _failed("导入失败：写不了存档目录", exc) from None
    drop_cache(ctx)
    append_log(f"[INFO] archive.import → {record.label}（{target or '界面选择的文件'}）")
    toast(ctx, f"已导入 {record.label}")


def _newest_package(directory: Path) -> Path | None:
    try:
        candidates = [entry for entry in directory.iterdir()
                      if entry.is_file() and entry.suffix.lower() == ".zip"]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


# ---------------------------------------------------------------- 注册

COMMANDS = ("archive.list", "archive.save", "archive.resume", "archive.delete",
            "archive.export", "archive.import",
            # 票 02：存档的唯一读法 = 复盘（`adr/0011`）
            "review.open", "review.exit")


def install() -> None:
    """挂上存档的六条命令 + 复盘的两条（幂等；`bridge.register` 后注册的生效）。"""
    bridge.register("archive.list", _cmd_archive_list)
    bridge.register("archive.save", _cmd_archive_save)
    bridge.register("archive.resume", _cmd_archive_resume)
    bridge.register("archive.delete", _cmd_archive_delete)
    bridge.register("archive.export", _cmd_archive_export)
    bridge.register("archive.import", _cmd_archive_import)
    bridge.register("review.open", _cmd_review_open)
    bridge.register("review.exit", _cmd_review_exit)


install()

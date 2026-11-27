"""`settlement` 分区与结算命令（票 09）。

## 这一票在内核里的三件事

1. **结算一次算完**：`settle_session()` = 强制平仓 → 出统计（`domain.settlement.build`）
   → 写存档（归票 11 的 `domain.archive.save_record`）→ 阶段进 `reviewing`。
   顺序照票面：**先强平再算**，否则「持仓市值」会把还没平的仓算进结果。
2. **`settlement` 分区**：结算过后（`phase == reviewing`）给那一份算好的 payload；
   其余时候给 `null`（`docs/03` §7 的默认值）。用阶段当判据而不是「有没有算过」——
   新开一局/放弃之后阶段不再 reviewing，分区自动回到 `null`，不必到处清缓存。
3. **`settle.jump`**：结算屏点一行 → 把游标定位到那条成交所在的那根（复盘定位，
   `docs/03` §5 的「只增不改」：本票新增的一条命令）。

## 写存档的接口约定（票 11 照这个实现）

```python
archive.save_record(session=<Session 终态>, settlement=<本模块产出的 payload>,
                    root=<JJS_ROOT>)
```

- `session` 是**已经强平过**的那一局：`cash/long/short/trades/equity_curve/settings/
  code/start_index/stop_index/label` 都在里面，11 从它派生 11 列（`docs/04` §7）；
- `settlement` 就是快照里那一份（14 项 + 6 项 + markers），**别重算**；
- `root` 是 `<JJS_ROOT>`（`records/` 与 `history.ini` 的父目录），11 自己拼路径。

桩期（票 11 还没实现）它会抛 `NOT_IMPLEMENTED`：本模块**吞掉并记日志**，结算屏照出
—— 写档失败不是结算失败（票面：「没有接口就先算完统计并把 `settlement` 填好」）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.errors import KernelError
from ...core.state import REVIEWING
from ...core.store import append_log
from ...domain import archive, settlement
from .. import bridge
from . import live

#: 算好的结算 payload 挂在哪（`ctx` 上：一个内核一份）
SETTLE_ATTR = "_jjs_settlement"
#: 写存档的返回值（票 11 给编号/路径时留一份，界面要用）
ARCHIVE_ATTR = "_jjs_archive_record"

FINISH_TITLE = "结束这一局？"


def _root(ctx: Any) -> Path:
    got = getattr(ctx, "root", None)
    return Path(got) if got is not None else Path(".")


def _phase(ctx: Any) -> str:
    state = getattr(ctx, "state", None)
    return str(getattr(state, "phase", "") or "")


def payload_of(ctx: Any) -> dict[str, Any] | None:
    """算好的结算 payload（没结算过 → `None`）。"""
    got = getattr(ctx, SETTLE_ATTR, None)
    return dict(got) if isinstance(got, dict) else None


def settlement_section(ctx: Any) -> dict[str, Any] | None:
    """`settlement` 分区：只在复盘态给值（其余时候是 `docs/03` §7 的默认 `null`）。

    `csv_path` 由 `live.csv_path(ctx)` 现取（票 10）：导出的落盘路径不在结算算出来的
    那份 payload 里 —— 它可能发生在结算之前，也可能在复盘态又导了一次。
    """
    if _phase(ctx) != REVIEWING:
        return None
    payload = payload_of(ctx)
    if payload is None:
        return None
    out = dict(payload)
    out["csv_path"] = live.csv_path(ctx)
    return out


def rebuild(ctx: Any) -> dict[str, Any] | None:
    """把算好的结算 payload 按**当前账本**重算一遍（票 10：改理由 / 删成交之后）。

    只重算 `summary / full / markers`（`domain.settlement.build` 那一条路），不写存档、
    不动阶段、不动游标；没结算过就什么都不做（返回 `None`）。结算之后改一句话不该
    让右卡停在上一次的结果上。
    """
    payload = payload_of(ctx)
    if payload is None:
        return None
    session = live.current_session(ctx)
    if not getattr(session, "opened", False):
        return None
    fresh = settlement.build(session)
    fresh["csv_path"] = payload.get("csv_path")
    setattr(ctx, SETTLE_ATTR, fresh)
    return fresh


def save_archive(ctx: Any, session: Any, payload: dict[str, Any]) -> dict[str, Any] | None:
    """写存档（归票 11）：发 `archive.save`，**写档失败不打断结算**。

    为什么走命令而不是直接调 `archive.save_record`：写档的完整口径（11 列、`history.ini` 镜像、
    续训绑定、编号分配、双盲状态 `续训中/已完成`）都在票 11 的 `home._cmd_archive_save` 里，
    这里再拼一遍就等于第二份真相。`except Exception` 是有意的：写档不是结算的一部分，
    目录不可写、路径被占、票 11 的接口变形，都只该让存档列表空着，不该把已算好的结算拖没。
    """
    try:
        bridge.dispatch(ctx, "archive.save", {})
        record = settled_record(ctx, session)
        append_log(f"[INFO] 已写存档：{(record or {}).get('id') or '(未返回)'}")
        return record
    except Exception as exc:                     # noqa: BLE001 — 写档不是结算的一部分
        code = getattr(exc, "code", type(exc).__name__)
        text = getattr(exc, "text", str(exc))
        append_log(f"[WARN] 写存档没成功（{code}：{text}）；结算照出")
        return None


def settled_record(ctx: Any, session: Any) -> dict[str, Any] | None:
    """刚写下的那条存档（`archive.save` 把编号绑在 `ctx` 上；没绑上就是 `None`）。"""
    try:
        from . import home as home_provider

        number = home_provider.bound_archive(ctx, session)
        if number is None:
            return None
        return {"id": f"B{number}", "number": int(number)}
    except Exception:                            # noqa: BLE001 — 回执不是结算的必要条件
        return None


def settle_session(ctx: Any) -> dict[str, Any]:
    """结束训练并结算：**先强平 → 再统计 → 再写存档**，返回结算 payload。

    失败只剩两种：没开局（`BAD_PHASE`）、算统计时数据坏掉。写存档失败不算失败
    （票 11 的桩期就是这样，结算屏照样要出）。
    """
    session = live.current_session(ctx)
    if not session.opened:
        raise KernelError("BAD_PHASE", "还没开局：先开始训练")
    session.force_close()                      # 强平（绕 T+1；先平空再平多）
    payload = settlement.build(session)        # 14 项 + 6 项 + 买卖点
    setattr(ctx, SETTLE_ATTR, payload)
    live.reset_drawings(ctx)                   # 票 11：画线跟着这一局一起收掉（adr/0014）
    session.mark_finished()                    # 双盲解除（回看要真日期/真名）
    state = getattr(ctx, "state", None)
    if state is not None and state.phase == "training":
        state.finish()                         # training → reviewing
    elif state is not None and state.phase != REVIEWING:
        state.reset()
    save_archive(ctx, session, payload)
    return payload


# ---------------------------------------------------------------- 命令

def _cmd_settle_jump(ctx: Any, args: dict[str, Any]) -> None:
    """结算屏点一行 → 把游标定位到那条成交所在的那根 K 线（复盘定位）。

    参数认 `seq`（成交序号，界面行上是 `data-seq`）或 `index`（0 起、相对窗口起点）。
    `seq` 优先：界面拿得到的是行上的序号，不必自己去 markers 里翻下标。
    **两个都不给 = 回到窗口末根**（「回看 K 线」那个主按钮：从结局那一根往回看）。
    """
    if _phase(ctx) != REVIEWING:
        raise KernelError("BAD_PHASE", "还没结算：没有可回看的买卖点")
    payload = payload_of(ctx) or {}
    markers = payload.get("markers") or []
    session = live.current_session(ctx)
    if args.get("seq") is not None:
        try:
            seq = int(args.get("seq"))
        except (TypeError, ValueError):
            raise KernelError("BAD_REQUEST", "买卖点的序号要是整数") from None
        hit = next((row for row in markers if int(row.get("seq") or -1) == seq), None)
        if hit is None:
            raise KernelError("BAD_REQUEST", f"没有这一条买卖点：{seq}")
        index = int(hit.get("index") or 0)
    elif args.get("index") is not None:
        try:
            index = int(args.get("index"))
        except (TypeError, ValueError):
            raise KernelError("BAD_REQUEST", "要定位到哪一根？给一个下标") from None
    else:
        index = max(0, int(session.snapshot().get("total", 1)) - 1)
    session.seek(index)


def build(ctx: Any) -> dict[str, Any]:
    return {"settlement": settlement_section(ctx)}


COMMANDS = ("settle.jump",)


def install() -> None:
    """挂上复盘定位（幂等）。"""
    bridge.register("settle.jump", _cmd_settle_jump)


install()

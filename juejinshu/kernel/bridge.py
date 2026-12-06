"""命令分发（`docs/03` §4/§5）。

- 清单外的命令 → `UNKNOWN_CMD`；
- 清单内但没人接手的命令 → `NOT_IMPLEMENTED`；
- 别的票用 `register()` 把实现挂上来，**不改本文件**；
- 全程单锁串行：一条命令跑完才轮到下一条（界面 4/10 Hz 轮询 + 用户点击）。
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from ..core.errors import KernelError

# `docs/03` §5 的定稿清单（只增不改）
KNOWN_COMMANDS: frozenset[str] = frozenset({
    "train.start", "train.finish",
    "replay.next", "replay.play", "replay.pause", "replay.speed",
    "chart.period", "chart.zoom", "chart.indicator", "chart.overlay",
    "order.open", "order.hold", "order.submit", "order.cancel",
    "note.open", "note.close", "note.save",
    "mark.annotation", "mark.stop",
    # 票 13 增补（`docs/03` §5「只增不改」）：两点量度 → 快照 `chart.ruler`
    "mark.ruler",
    # 票 09 增补（`docs/03` §5「只增不改」）：结算屏点一行 → 游标定位到那根 K 线
    "settle.jump",
    # 票 10 增补（`docs/03` §5「只增不改」）：删掉一笔成交（理由一起消失，账本重放）
    "trade.delete",
    # 票 09 增补（`docs/03` §5「只增不改」）：按档位算可下股数（只算不改，结果进 `dialogs.plan`）
    "order.plan",
    # 票 11 增补（`adr/0014` 画线八项 + 删除 + 撤销栈 20）
    "draw.add", "draw.delete", "draw.undo",
    # P2-04 增补（`adr/0018` 决定 4）：连续线段的顶点加/改（撤销仍走 `draw.undo`）
    "draw.vertex",
    "archive.list", "archive.save", "archive.resume", "archive.delete",
    "archive.export", "archive.import",
    "csv.export",
    "theme.toggle", "theme.set", "theme.reset", "theme.export", "theme.import",
    "settings.update", "data.import_pack",
    # 票 24 增补（`docs/03` §5「只增不改」）：删掉本机装的数据包（先挂确认框，确认过才删）
    "data.remove_pack",
    "tools.open", "tools.close",
    "nav.back", "ui.dismiss",
})

Handler = Callable[[Any, dict[str, Any]], Any]

_HANDLERS: dict[str, Handler] = {}
# 可重入：一条命令在处理过程中「发另一条命令」是正常写法（例：结算 `train.finish{settle}`
# 算完统计后发 `archive.save`）。用 `Lock` 会在同一线程里自锁 —— 2026-11-21 真的死过一次
# （结算把整套测试挂住 30 分钟）。`RLock` 仍保证跨线程串行，只是允许同线程嵌套。
_LOCK = threading.RLock()


def register(cmd: str, handler: Handler) -> None:
    """把一条命令接到某个实现上。清单外的命令直接拒绝（拼错命令不该静默）。"""
    if cmd not in KNOWN_COMMANDS:
        raise KernelError("UNKNOWN_CMD", f"清单里没有这条命令：{cmd}")
    with _LOCK:
        _HANDLERS[cmd] = handler


def is_known(cmd: str) -> bool:
    return cmd in KNOWN_COMMANDS


def dispatch(ctx: Any, cmd: str, args: dict[str, Any] | None = None) -> None:
    """串行执行一条命令；失败抛 `KernelError`，由 `server.py` 包成 `ok:false`。"""
    with _LOCK:
        if cmd not in KNOWN_COMMANDS:
            raise KernelError("UNKNOWN_CMD", f"未知命令：{cmd}")
        handler = _HANDLERS.get(cmd)
        if handler is None:
            raise KernelError("NOT_IMPLEMENTED", f"命令 {cmd} 尚未实现")
        try:
            handler(ctx, dict(args or {}))
        except KernelError:
            raise
        except Exception as exc:  # 业务异常统一收口，界面只认 KernelError
            raise KernelError("INTERNAL", f"命令 {cmd} 执行失败：{exc}") from exc

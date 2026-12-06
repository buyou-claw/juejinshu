"""命令分发（`docs/03` §4/§5）：未知命令与未实现命令是两种错误码；单锁串行。"""
from __future__ import annotations

import threading
import time

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.kernel import api, bridge

pytestmark = pytest.mark.kernel

# 独立抄 `docs/03` §5 的命令清单
COMMANDS = [
    "train.start", "train.finish", "replay.next", "replay.play", "replay.pause",
    "replay.speed", "chart.period", "chart.zoom", "chart.indicator", "chart.overlay",
    "order.open", "order.hold", "order.submit", "order.cancel", "note.open",
    "note.close", "note.save", "mark.annotation", "mark.stop", "archive.list",
    # 票 13 增补：两点量度 → 快照 `chart.ruler`（`docs/03` §5 只增不改；待文档补行）
    "mark.ruler",
    # 票 09 增补：结算屏点一行 → 游标定位到那根 K 线（同上，只增不改）
    "settle.jump",
    # 票 10 增补：删掉一笔成交（理由一起消失、账本重放；同上，只增不改）
    "trade.delete",
    # 票 09 增补：按档位算可下股数（只算不改，结果进快照 `dialogs.plan`；同上）
    "order.plan",
    # 票 11 增补：画线八项 + 删除 + 撤销栈 20（`adr/0014`；同上，只增不改）
    "draw.add", "draw.delete", "draw.undo", "draw.vertex",
    "archive.save", "archive.resume", "archive.delete", "archive.export",
    "archive.import", "csv.export", "theme.toggle", "theme.set", "theme.reset",
    "theme.export", "theme.import", "settings.update", "data.import_pack",
    # 票 24 增补：删掉本机装的数据包（先挂确认框，确认过才删；同上，只增不改）
    "data.remove_pack",
    "tools.open", "tools.close", "nav.back", "ui.dismiss",
]


@pytest.fixture()
def ctx(tmp_path):
    return api.KernelContext(root=tmp_path)


@pytest.fixture(autouse=True)
def clean_handlers():
    saved = dict(bridge._HANDLERS)
    yield
    bridge._HANDLERS.clear()
    bridge._HANDLERS.update(saved)


def test_contract_commands_are_known():
    assert set(COMMANDS) == set(bridge.KNOWN_COMMANDS)


@pytest.mark.parametrize("cmd", COMMANDS)
def test_known_but_unimplemented(cmd, ctx):
    """清单内的命令只有两种结局：真的跑到（某票接了）或明确报没实现。

    `docs/03` §5 的命令按票逐条落地；已接上的命令由各自的票测行为，
    这里只守「分发机制」 —— 没人接时必须给 `NOT_IMPLEMENTED`，不许静默。
    """
    if cmd in bridge._HANDLERS:
        assert callable(bridge._HANDLERS[cmd])
        return
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, cmd, {})
    assert exc.value.code == "NOT_IMPLEMENTED"
    assert cmd in exc.value.text


def test_unknown_command(ctx):
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "does.not.exist", {})
    assert exc.value.code == "UNKNOWN_CMD"
    assert "does.not.exist" in exc.value.text


def test_registered_handler_runs(ctx):
    seen = {}

    def handler(context, args):
        seen["root"] = context.root
        seen["args"] = args

    bridge.register("nav.back", handler)
    bridge.dispatch(ctx, "nav.back", {"x": 1})
    assert seen["args"] == {"x": 1}
    assert seen["root"] == ctx.root


def test_handler_errors_become_kernel_errors(ctx):
    def boom(context, args):
        raise ValueError("kaput")

    bridge.register("nav.back", boom)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "nav.back", {})
    assert exc.value.code == "INTERNAL"
    assert "kaput" in exc.value.text


def test_kernel_error_passes_through(ctx):
    def reject(context, args):
        raise KernelError("BAD_PHASE", "不行")

    bridge.register("nav.back", reject)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "nav.back", {})
    assert exc.value.code == "BAD_PHASE"


def test_commands_are_serialized(ctx):
    """同一时刻只允许一条命令在跑（单锁串行，docs/03 §4）。"""
    active = 0
    peak = 0
    lock = threading.Lock()

    def slow(context, args):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1

    bridge.register("nav.back", slow)
    threads = [threading.Thread(target=bridge.dispatch, args=(ctx, "nav.back", {}))
               for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak == 1


def test_dispatch_with_none_args(ctx):
    seen = {}

    def handler(context, args):
        seen["args"] = args

    bridge.register("nav.back", handler)
    bridge.dispatch(ctx, "nav.back")
    assert seen["args"] == {}


def test_register_rejects_unknown_command():
    with pytest.raises(KernelError) as exc:
        bridge.register("nope.nope", lambda ctx, args: None)
    assert exc.value.code == "UNKNOWN_CMD"


"""命令分发（`docs/03` §4/§5）：未知命令与未实现命令是两种错误码；单锁串行。"""
from __future__ import annotations

import threading
import time

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.kernel import api, bridge

# 独立抄 `docs/03` §5 的命令清单
COMMANDS = [
    "train.start", "train.finish", "replay.next", "replay.play", "replay.pause",
    "replay.speed", "chart.period", "chart.zoom", "chart.indicator", "chart.overlay",
    "order.open", "order.hold", "order.submit", "order.cancel", "note.open",
    "note.close", "note.save", "mark.annotation", "mark.stop", "archive.list",
    "archive.save", "archive.resume", "archive.delete", "archive.export",
    "archive.import", "csv.export", "theme.toggle", "theme.set", "theme.reset",
    "theme.export", "theme.import", "settings.update", "data.import_pack",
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
    """清单内但**还没人接**的命令 → `NOT_IMPLEMENTED`。

    票 01 建骨架时「谁都没接」是事实；一旦某票（04/12/…）把自己的命令挂上
    `bridge.register()`，这条对那条命令就不再成立 —— 跳过它，别让「已实现」变成红灯。
    """
    if cmd in bridge._HANDLERS:
        pytest.skip(f"{cmd} 已由 {bridge._HANDLERS[cmd].__module__} 实现")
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

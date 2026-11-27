# -*- coding: utf-8 -*-
"""命令里发命令不许自锁（`bridge` 的锁必须是可重入的）。

为什么单独一条：v0 收尾时「结算算完统计后发 `archive.save`」让整套测试挂了 **30 分钟** ——
`bridge.dispatch` 当时用 `threading.Lock`，同一线程里嵌套发命令就永远等自己。
现在的实现是 `RLock`，但这条不变式没有别的地方守着：代码里只要有人「在 handler 里再
dispatch 一次」就又会踩到，所以把它变成一条会**快速失败**的用例（线程 + join 超时，
锁退化成 `Lock` 时 10 秒内红，而不是挂到天荒地老）。
"""
from __future__ import annotations

import sys
import threading

import pytest

from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from settle_helpers import FakeLib, flat_bars

pytestmark = pytest.mark.kernel

sys.stdout.reconfigure(encoding="utf-8")

START_ARGS = {"cash": 100000, "span_days": 8, "allow_short": True,
              "hide_date": True, "hide_name": True, "random_pick": False}


def _settle_in_thread(ctx, out: dict) -> None:
    try:
        bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
        out["phase"] = api.snapshot(ctx)["phase"]
    except BaseException as exc:                    # noqa: BLE001 — 线程里要把异常带出来
        out["error"] = "%s: %s" % (type(exc).__name__, exc)


def test_settle_nests_archive_save_without_deadlocking(tmp_path):
    """`train.finish{settle}` 内部会发 `archive.save`：10 秒内必须跑完且真的写档。"""
    ctx = api.KernelContext(root=tmp_path, resource_lib=FakeLib(flat_bars(400)))
    bridge.dispatch(ctx, "train.start", START_ARGS)
    session = live.current_session(ctx)
    bridge.dispatch(ctx, "replay.next", {})
    session.submit_order("buy", 1000, session.price())

    out: dict = {}
    worker = threading.Thread(target=_settle_in_thread, args=(ctx, out), daemon=True)
    worker.start()
    worker.join(timeout=10)

    assert not worker.is_alive(), (
        "结算线程 10 秒没跑完 —— 大概率是 bridge 的锁退回了不可重入的 Lock"
        "（命令里发命令会自锁）")
    assert "error" not in out, out.get("error")
    assert out.get("phase") == "reviewing"
    records = tmp_path / "records"
    assert (records / "history.ini").is_file(), "嵌套发出去的那条 archive.save 没落盘"

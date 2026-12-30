# -*- coding: utf-8 -*-
"""形式化不变量的真代码内核并发回归（ADR-0032）。

验证：
1. `verify_formal.py` 两套模型全绿 + 6/6 注错全命中；
2. 真实 `KernelServer` (`ThreadingHTTPServer`) 下并发 `GET /api/snapshot` 严格持 `bridge._LOCK`，
   绝不读到命令执行中途的撕裂态；
3. 真实 `theme.set` 支持 `activate=False` 后台落盘不翻转当前激活主题。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request

import pytest

from analysis.formal import verify_formal
from juejinshu.core import theme as theme_mod
from juejinshu.kernel import api, bridge, server

pytestmark = pytest.mark.kernel


def test_formal_models_and_six_fault_injections_all_pass(tmp_path):
    res = verify_formal.run_all(report_path=tmp_path / "formal.json", quiet=True)
    assert res["ok"] is True and res["exit"] == 0
    assert res["models"]["UiPhasePinAndPoll"]["passed"] is True
    assert res["models"]["UiPhasePinAndPoll"]["states"] >= 50
    assert res["models"]["ThemePersistAndSnapshotLock"]["passed"] is True
    assert res["models"]["ThemePersistAndSnapshotLock"]["states"] >= 10
    assert res["fault_injections"]["caught"] == 6 == res["fault_injections"]["total"]


def test_http_snapshot_never_observes_torn_mid_command_state(tmp_path, monkeypatch):
    """TDD 回归：在 `ThreadingHTTPServer` 下，命令中途若把 `ctx.theme` 暂置撕裂态，
    并发 `GET /api/snapshot` 必须被 `bridge._LOCK` 阻塞到命令提交完毕，绝不看到半更新态。
    """
    ctx = api.KernelContext(root=tmp_path, resource_lib=None)
    srv = server.KernelServer(ctx=ctx, port=0)
    srv.start()
    mid_started = threading.Event()
    allow_finish = threading.Event()
    orig_handler = bridge._HANDLERS.get("theme.toggle")

    def slow_torn_toggle(c, args):
        # 模拟多步状态更新中途的撕裂中间态（theme 名字已切，但标记字段尚未收尾）
        c.theme = dict(c.theme)
        c.theme["theme"] = "TORN_INTERMEDIATE"
        mid_started.set()
        allow_finish.wait(timeout=2.0)
        c.theme["theme"] = "night"
        theme_mod.save(c.theme, path=tmp_path / "theme.json")

    observed: list[str] = []
    errors: list[Exception] = []

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post_cmd():
        try:
            req = urllib.request.Request(
                f"{srv.url}api/command",
                data=json.dumps({"cmd": "theme.toggle", "args": {}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=5.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                observed.append("post:" + str(body["snapshot"]["theme"]["theme"]))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def get_snap():
        try:
            assert mid_started.wait(timeout=2.0)
            with opener.open(f"{srv.url}api/snapshot", timeout=5.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                observed.append("get:" + str(body["theme"]["theme"]))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    try:
        monkeypatch.setitem(bridge._HANDLERS, "theme.toggle", slow_torn_toggle)
        t1 = threading.Thread(target=post_cmd)
        t2 = threading.Thread(target=get_snap)
        t1.start()
        t2.start()
        assert mid_started.wait(timeout=2.0)
        time.sleep(0.35)  # 给并发 GET 足够时间撞锁（无锁时会立刻读到 TORN_INTERMEDIATE！）
        allow_finish.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
    finally:
        srv.shutdown()
        if orig_handler is not None:
            bridge._HANDLERS["theme.toggle"] = orig_handler

    assert not errors, errors
    assert "get:TORN_INTERMEDIATE" not in observed, f"并发 GET /api/snapshot 读到撕裂中间态：{observed}"
    assert "get:night" in observed and "post:night" in observed, observed


def test_theme_set_activate_false_preserves_active_theme(tmp_path):
    """后台保存非当前主题的 token（`activate=False`）不得把当前激活主题翻回旧主题。"""
    ctx = api.KernelContext(root=tmp_path, resource_lib=None)
    bridge.dispatch(ctx, "theme.toggle", {})
    assert ctx.theme["theme"] == "night"

    bridge.dispatch(ctx, "theme.set", {
        "theme": "day",
        "tokens": {"accent": "#112233"},
        "activate": False,
    })
    assert ctx.theme["theme"] == "night", "后台保存 day token 不应把激活主题翻回 day"
    assert ctx.theme["day"]["accent"] == "#112233"
    disk = theme_mod.load(path=tmp_path / "theme.json")
    assert disk["theme"] == "night" and disk["day"]["accent"] == "#112233"

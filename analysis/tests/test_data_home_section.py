"""`kernel/providers/home.py` 的 `data` 分区 + 后台探测（票 03 判据 3/4）。

判据：「读取耗时 < 2 秒，且不在界面线程里阻塞」。所以：

* `find()`/`summary()` 的**数值结果**由 `data` 分区给出；
* 探测在**后台线程**里跑，`/api/snapshot` 先返回「探测中」（`state="probing"`），
  `/api/health` 在探测完成前就能立刻回 —— 这两条各有一条测试钉着。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request

import pytest

from juejinshu.data import resource
from juejinshu.kernel import api, server

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui


def _fake_lib(tmp_path, *, stocks=1, coverage=True, broken=False):
    """一个「能探测成功」的小库：stocks.json + calendar.json（+ 可选假 coverage.db）。"""
    lib = tmp_path / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    if coverage:
        (lib / "coverage.db").write_bytes(b"")
    rows = [{"code": f"sh60000{i}", "name": f"票{i}", "market": "sh"} for i in range(stocks)]
    (lib / "stocks.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    (lib / "calendar.json").write_text("[20000104, 20000105, 20260227]", encoding="utf-8")
    if broken:
        (lib / "stocks.json").write_text("{not json", encoding="utf-8")
    return lib


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ---------------------------------------------------------------- 分区形状与缺库文案

def test_data_section_missing_keeps_contract_keys(tmp_path):
    ctx = api.KernelContext(root=tmp_path / "root")
    ctx.resource = None                     # 强制「四跳都空」
    data = api.snapshot(ctx)["data"]
    assert data["ready"] is False
    assert data["state"] == "missing"
    assert data["error"] == {"code": "RESOURCE_MISSING", "title": "找不到行情资源库",
                             "hint": "设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁"}
    assert data["resource_path"] is None
    assert data["symbols"] == 0
    assert data["minute_pack"] == {"state": "none", "path": None, "years": 10}


def test_data_section_fills_real_values_after_probe(tmp_path):
    lib = _fake_lib(tmp_path, stocks=3)
    ctx = api.KernelContext(root=tmp_path / "root", resource_lib=resource.ResourceLibrary(lib))
    assert api.snapshot(ctx)["data"]["ready"] is True
    _wait_probe(ctx)
    data = api.snapshot(ctx)["data"]
    assert data["state"] == "ready"
    assert data["error"] is None
    assert data["symbols"] == 3
    assert data["daily_start"] == "2000-01-04"      # 缺 daily.db 时用日历兜底
    assert data["daily_end"] == "2026-02-27"
    assert data["minute_pack"]["state"] == "none"   # 这个假库没有分钟表
    assert data["resource_path"] == str(lib)


def test_probe_failure_reports_missing_not_crash(tmp_path, monkeypatch):
    lib = _fake_lib(tmp_path, stocks=1)
    ctx = api.KernelContext(root=tmp_path / "root", resource_lib=resource.ResourceLibrary(lib))

    def boom(_self):
        raise RuntimeError("库坏了")

    monkeypatch.setattr(resource.ResourceLibrary, "summary", boom)
    api.snapshot(ctx)
    _wait_probe(ctx)
    data = api.snapshot(ctx)["data"]
    assert data["state"] == "failed"
    assert data["ready"] is False
    assert data["error"]["code"] == "RESOURCE_MISSING"


@requires_lib
def test_real_library_minute_pack_is_full_history(tmp_path):
    ctx = api.KernelContext(root=tmp_path / "root",
                            resource_lib=resource.ResourceLibrary(LIB_PATH))
    api.snapshot(ctx)
    _wait_probe(ctx)
    data = api.snapshot(ctx)["data"]
    assert data["symbols"] == 3803
    assert data["daily_start"] == "2000-01-04" and data["daily_end"] == "2026-02-27"
    assert data["minute_pack"]["state"] == "full"
    assert data["minute_pack"]["path"] == str(LIB_PATH)
    assert data["minute_pack"]["years"] >= 20


# ---------------------------------------------------------------- 不阻塞（HTTP 层）

def _wait_probe(ctx, timeout=5.0):
    probe = getattr(ctx, "_jjs_data_probe", None)
    if probe is not None:
        probe.wait(timeout)


def test_snapshot_does_not_block_on_probe_and_health_answers_first(tmp_path, monkeypatch):
    """探测要 1 s 时：`/api/snapshot` 立刻回「探测中」，`/api/health` 也立刻回。"""
    lib = _fake_lib(tmp_path, stocks=2)
    real_summary = resource.ResourceLibrary.summary
    entered = threading.Event()

    def slow_summary(self):
        entered.set()
        time.sleep(1.0)
        return real_summary(self)

    monkeypatch.setattr(resource.ResourceLibrary, "summary", slow_summary)
    srv = server.KernelServer(
        ctx=api.KernelContext(root=tmp_path / "root",
                              resource_lib=resource.ResourceLibrary(lib)),
        ui_dir=tmp_path / "ui", port=0)
    srv.start()
    try:
        t0 = time.perf_counter()
        snap = _get(srv.url + "api/snapshot")
        first = time.perf_counter() - t0
        assert first < 0.5, f"快照被探测挡住了 {first:.3f}s"
        assert snap["data"]["ready"] is True
        assert snap["data"]["state"] in ("probing", "idle")
        assert snap["data"]["symbols"] == 0          # 还没探测完，一个数都不编
        assert entered.wait(2.0), "探测线程没起"

        t0 = time.perf_counter()
        health = _get(srv.url + "api/health")
        health_ms = (time.perf_counter() - t0) * 1000
        assert health["ok"] is True and health["version"] == "2.0.0"
        assert health_ms < 500, f"健康检查等了 {health_ms:.0f} ms"

        probe = getattr(srv.ctx, "_jjs_data_probe", None)
        assert probe is not None and probe.wait(5.0)
        snap = _get(srv.url + "api/snapshot")
        assert snap["data"]["state"] == "ready"
        assert snap["data"]["symbols"] == 2
    finally:
        srv.shutdown()


def test_probe_starts_once_per_context(tmp_path):
    lib = _fake_lib(tmp_path, stocks=1)
    ctx = api.KernelContext(root=tmp_path / "root", resource_lib=resource.ResourceLibrary(lib))
    api.snapshot(ctx)
    probe = getattr(ctx, "_jjs_data_probe", None)
    assert probe is not None
    thread = probe.thread
    api.snapshot(ctx)
    assert getattr(ctx, "_jjs_data_probe") is probe
    assert probe.thread is thread              # 不重复起线程


# ---------------------------------------------------------------- 首页数据条（真窗口）

@requires_lib
def test_home_data_bar_shows_real_numbers(tmp_path):
    """首页 `data-test="data.summary"` 直出真值：3803 只证券 + 日线起止（真窗口读数）。"""
    from analysis import uiapp

    with uiapp.App(root=tmp_path / "run", resource_lib=LIB_PATH,
                   window_size=(1440, 900)) as app:
        app.wait_for("train.start", timeout=20)
        app.wait_until(
            lambda: "3803" in app.text("data.summary"), timeout=20)
        text = app.text("data.summary")
        assert text == "资源库就绪 · 3803 只证券 · 日线 2000-01-04 ~ 2026-02-27", text


def test_home_data_bar_says_missing_when_no_library(tmp_path, monkeypatch):
    """四跳都空时数据条直说「找不到行情资源库」+ 两种解法（`docs/03` §11 文案）。"""
    from analysis import uiapp

    # `YF_RESOURCE_LIB` 优先级最高，会盖掉 uiapp 传的 JJS_RESOURCE_LIB —— 本机有真库时先摘掉
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    empty = tmp_path / "empty-lib"
    empty.mkdir()
    with uiapp.App(root=tmp_path / "run", resource_lib=empty,
                   window_size=(1440, 900)) as app:
        app.wait_for("train.start", timeout=20)
        app.wait_until(
            lambda: "待机" not in app.text("data.summary")
            and app.text("data.summary") != "—", timeout=20)
        text = app.text("data.summary")
        assert text.startswith("资源库未就绪 · 找不到行情资源库"), text
        assert "设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁" in text

"""`kernel/providers/home.py` 的 `data` 分区 + 后台探测（票 03 判据 3/4）。

判据：「读取耗时 < 2 秒，且不在界面线程里阻塞」。所以：

* `find()`/`summary()` 的**数值结果**由 `data` 分区给出；
* 探测在**后台线程**里跑，`/api/snapshot` 先返回「探测中」（`state="probing"`），
  `/api/health` 在探测完成前就能立刻回 —— 这两条各有一条测试钉着。

两处「真库」用例的**期望数字按库里现算**（票 04，`adr/0013`）：库在 2026-11-25 重建过，
证券数与起止都是数据的属性，写死「3803 只 / 2000-01-04」只会在每次换库时假红一次。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request

import pytest

import juejinshu
from juejinshu.data import resource
from juejinshu.kernel import api, server

import samples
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


def _library_numbers():
    """真库的「应有数字」：证券数 + 日线起止 + 分钟年数（都不经 `summary()` 现算）。"""
    rows = json.loads((LIB_PATH / "stocks.json").read_text(encoding="utf-8"))
    symbols = sum(1 for row in rows if isinstance(row, dict) and row.get("code"))
    lib = resource.ResourceLibrary(LIB_PATH)
    daily = lib.daily_ranges()          # `daily_range`：一票一行的起止表
    minute = lib.minute_ranges()        # `minute_range`：同上
    minute_start = min(span[0] for span in minute.values())
    minute_end = max(span[1] for span in minute.values())
    return {
        "symbols": symbols,
        "daily_start": samples.dashed(min(d[0] for d in daily.values())),
        "daily_end": samples.dashed(max(d[1] for d in daily.values())),
        # `minute_pack.years` 的口径：分钟末年的年份差（不足 1 年按 1 算）
        "years": max(1, int(str(minute_end)[:4]) - int(str(minute_start)[:4])),
    }


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ---------------------------------------------------------------- 分区形状与缺库文案

def test_data_section_missing_keeps_contract_keys(tmp_path, monkeypatch):
    # 「四跳都空」得真的成立：`data` 分区在没库时会按四跳重探（`tablet-p3b` 票 05），
    # 本机设了 `YF_RESOURCE_LIB` 时重探会把它找回来 —— 先摘掉两个环境变量。
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    ctx = api.KernelContext(root=tmp_path / "root")
    ctx.resource = None                     # 强制「四跳都空」
    data = api.snapshot(ctx)["data"]
    assert data["ready"] is False
    assert data["state"] == "missing"
    assert data["error"] == {"code": "RESOURCE_MISSING", "title": "还没有行情数据",
                             "hint": "装好行情数据后就能开始训练"}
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
    want = _library_numbers()
    ctx = api.KernelContext(root=tmp_path / "root",
                            resource_lib=resource.ResourceLibrary(LIB_PATH))
    api.snapshot(ctx)
    _wait_probe(ctx)
    data = api.snapshot(ctx)["data"]
    assert data["symbols"] == want["symbols"]
    assert data["daily_start"] == want["daily_start"]
    assert data["daily_end"] == want["daily_end"]
    assert data["minute_pack"]["state"] == ("full" if want["years"] >= 10 else "near10y")
    assert data["minute_pack"]["path"] == str(LIB_PATH)
    assert data["minute_pack"]["years"] == want["years"]
    assert want["years"] >= 20                 # 「全历史」的实质：分钟覆盖 20 年以上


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
        assert health["ok"] is True and health["version"] == juejinshu.__version__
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
    """首页 `data-test="data.summary"` 直出真值（数字按库里现算，真窗口读数）。"""
    from analysis import uiapp

    want = _library_numbers()
    expected = "资源库就绪 · %d 只证券 · 日线 %s ~ %s" % (
        want["symbols"], want["daily_start"], want["daily_end"])
    with uiapp.App(root=tmp_path / "run", resource_lib=LIB_PATH,
                   window_size=(1440, 900)) as app:
        app.wait_for("train.start", timeout=20)
        app.wait_until(lambda: app.text("data.summary") == expected, timeout=20)
        text = app.text("data.summary")
        assert text == expected, text


def test_home_data_bar_hides_and_hint_speaks_when_no_library(tmp_path, monkeypatch):
    """四跳都空时首页**不摆数据条、不摆错误块**，只由「开始训练」下面那一句说清（票 05）。

    `tablet-p3b` 票 05 改了口径：没数据是产品态，不是错误态 —— 旧文案「资源库未就绪 ·
    找不到行情资源库 · 设置 YF_RESOURCE_LIB…」在平板上既看不懂又指不动（`docs/02` §9）。
    """
    from analysis import uiapp

    # `YF_RESOURCE_LIB` 优先级最高，会盖掉 uiapp 传的 JJS_RESOURCE_LIB —— 本机有真库时先摘掉
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    empty = tmp_path / "empty-lib"
    empty.mkdir()
    with uiapp.App(root=tmp_path / "run", resource_lib=empty,
                   window_size=(1440, 900)) as app:
        app.wait_for("train.start", timeout=20)
        app.wait_until(
            lambda: app.eval_js(
                "(() => { const el = document.querySelector('[data-test=\"start.hint\"]');"
                " return !!el && !el.hidden; })()"),
            timeout=20)
        state = app.eval_js(
            "(() => {"
            " const bar = document.querySelector('.data-bar');"
            " const err = document.querySelector('[data-id=\"state.error\"]');"
            " return { bar: !!(bar && !bar.hidden), err: !!(err && !err.hidden),"
            "          hint: (document.querySelector('[data-test=\"start.hint\"]')"
            "                 || {}).textContent }; })()")
        assert state["bar"] is False, "没数据时数据条整条不摆"
        assert state["err"] is False, "没数据不是错误态"
        assert str(state["hint"] or "").strip() == "还没有行情数据"

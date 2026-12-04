"""快照形状（`docs/03` §7）：键必须齐、类型必须对；缺一个键就是界面崩。"""
from __future__ import annotations

import pathlib

import pytest

import juejinshu
from juejinshu.core import paths
from juejinshu.kernel import api
from juejinshu.kernel.providers import home

pytestmark = pytest.mark.kernel

TOP_KEYS = {
    "version", "phase", "capabilities", "data", "home", "start", "session", "account",
    "chart", "trades", "settlement", "theme", "settings", "dialogs", "tools", "ui",
}


def _assert_keys(obj, keys, where):
    missing = set(keys) - set(obj)
    assert not missing, f"{where} 缺键：{sorted(missing)}"


@pytest.fixture()
def ctx(tmp_path):
    return api.KernelContext(root=tmp_path)


def test_top_level_keys(ctx):
    snap = api.snapshot(ctx)
    _assert_keys(snap, TOP_KEYS, "snapshot")
    assert snap["version"] == juejinshu.__version__
    assert snap["phase"] == "idle"


def test_capabilities(ctx):
    caps = api.snapshot(ctx)["capabilities"]
    _assert_keys(caps, {"touch", "file_import", "window_controls", "dpi"}, "capabilities")
    assert caps["touch"] is False
    assert caps["dpi"] == 1.0


def test_data_section_without_resource_lib_says_so(tmp_path, monkeypatch):
    # 本机设了 `YF_RESOURCE_LIB`（解析顺序里优先级最高，AGENTS T2）时，「环境里没有资源库」
    # 这个前提不成立；先摘掉它，再建只认 tmp_path 的上下文。
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_PACK", raising=False)
    monkeypatch.setattr(paths, "resource_lib_candidates", lambda: ())
    ctx = api.KernelContext(root=tmp_path)
    data = api.snapshot(ctx)["data"]
    _assert_keys(data, {"ready", "error", "resource_path", "symbols", "daily_start",
                        "daily_end", "minute_pack", "source", "pack_path"}, "data")
    assert data["ready"] is False
    assert data["error"]["code"] == "RESOURCE_MISSING"
    # 文案设备中性（`tablet-p3b` 票 05）：同一句话，没有环境变量名、没有开发词
    assert data["error"]["title"] == "还没有行情数据"
    assert data["error"]["hint"] == "装好行情数据后就能开始训练"
    _assert_keys(data["minute_pack"], {"state", "path", "years"}, "data.minute_pack")
    # 只增字段（`adr/0017` §6 第 3 条）：数据来源与包路径如实报，没有就说没有
    assert (data["source"], data["pack_path"]) == ("none", None)


def test_data_section_ready_when_resource_found(tmp_path, monkeypatch):
    monkeypatch.delenv("JJS_PACK", raising=False)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "coverage.db").write_bytes(b"")
    from juejinshu.data.resource import ResourceLibrary

    ctx = api.KernelContext(root=tmp_path / "root", resource_lib=ResourceLibrary(lib))
    data = api.snapshot(ctx)["data"]
    assert data["ready"] is True
    assert data["error"] is None
    assert data["resource_path"] == str(lib)
    # 目录模式**没有包**：`pack_path` 是 `null`（`adr/0017` §6 第 3 条；评审 R1 · F1）。
    # 报库路径会让人以为那儿有个包，而 `resource_path` 已经说了库在哪。
    assert (data["source"], data["pack_path"]) == ("directory", None)


def test_recheck_flips_source_along_with_ready(tmp_path, monkeypatch):
    """数据晚被发现时，`source` 必须与 `ready` **同一拍**翻成 `directory`（评审 R1 · F1）。

    修前的样子：`_recheck()` 只把 `ctx.resource` 挂回去，而 `source` / `pack_path` 是启动时
    抄的一份缓存 —— 于是快照出现 `ready=true` + `source="none"` + `pack_path=null` 这种
    自相矛盾的一帧（`adr/0017` §6 第 3 条：「说清」是排障的入口）。

    判据只看快照：同一个 `ctx`，装数据前后各读一次 `/api/snapshot` 的 `data`。
    """
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_PACK", raising=False)
    monkeypatch.setattr(paths, "resource_lib_candidates", lambda: ())
    ctx = api.KernelContext(root=tmp_path / "root")

    before = api.snapshot(ctx)["data"]
    assert (before["ready"], before["source"], before["pack_path"]) == (False, "none", None)

    # 数据装好了：四跳指到刚建好的库，并把 0.5 s 的重探节流清掉（等价于「等了一拍」）
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "coverage.db").write_bytes(b"")
    (lib / "stocks.json").write_text("[]", encoding="utf-8")
    (lib / "calendar.json").write_text("[20000104]", encoding="utf-8")
    monkeypatch.setattr(paths, "resource_lib_candidates", lambda: (lib,))
    monkeypatch.setattr(ctx, home._RESOLVE_ATTR, 0.0)

    after = api.snapshot(ctx)["data"]
    assert after["ready"] is True, "数据装好了却没翻成 ready（`_recheck` 没挂回去）"
    assert (after["source"], after["pack_path"]) == ("directory", None), (
        "ready 翻了、`data.source` 没翻：两个字段各说一套（评审 R1 · F1）")
    assert after["resource_path"] == str(lib)


def test_home_and_start_sections(ctx):
    snap = api.snapshot(ctx)
    _assert_keys(snap["home"], {"stats", "archives"}, "home")
    _assert_keys(snap["home"]["stats"], {"sessions", "win_rate", "cum_return",
                                         "max_drawdown"}, "home.stats")
    assert snap["home"]["archives"] == []
    _assert_keys(snap["start"], {"cash", "span_days", "allow_short", "hide_date",
                                 "hide_name", "random_pick", "advanced"}, "start")
    assert snap["start"]["cash"] == 100000.0
    assert snap["start"]["span_days"] == 313
    assert len(snap["start"]["advanced"]) == 15


def test_session_section(ctx):
    session = api.snapshot(ctx)["session"]
    _assert_keys(session, {"symbol", "symbol_label", "span_days", "index", "total",
                           "expired", "playing", "speed", "bar"}, "session")
    assert session["symbol"] is None
    assert session["symbol_label"] == "股票 A"
    assert session["speed"] == 1
    _assert_keys(session["bar"], {"time", "open", "high", "low", "close", "volume",
                                  "prev_close", "change", "change_pct"}, "session.bar")


def test_account_section(ctx):
    account = api.snapshot(ctx)["account"]
    _assert_keys(account, {"cash", "equity", "long", "short", "stop_price"}, "account")
    _assert_keys(account["long"], {"qty", "cost", "frozen"}, "account.long")
    _assert_keys(account["short"], {"qty", "cost"}, "account.short")
    assert account["cash"] == 100000.0


def test_chart_section(ctx):
    chart = api.snapshot(ctx)["chart"]
    _assert_keys(chart, {"period", "zoom", "indicators", "bars", "overlay", "markers",
                         "annotations", "ruler"}, "chart")
    _assert_keys(chart["zoom"], {"visible", "total", "pct"}, "chart.zoom")
    _assert_keys(chart["indicators"], {"main", "sub", "params"}, "chart.indicators")
    assert chart["indicators"]["main"] == "MA"
    assert chart["indicators"]["sub"] == "MACD"
    assert chart["period"] == "1d"


def test_other_sections_present(ctx):
    snap = api.snapshot(ctx)
    assert snap["trades"] == []
    assert snap["settlement"] is None
    _assert_keys(snap["theme"], {"theme", "tokens"}, "theme")
    _assert_keys(snap["theme"]["tokens"], {"day", "night"}, "theme.tokens")
    assert snap["theme"]["theme"] == "day"
    assert len([k for k in snap["settings"] if k in ("initial_cash", "span_days")]) == 2
    _assert_keys(snap["dialogs"], {"order", "note", "confirm"}, "dialogs")
    _assert_keys(snap["tools"], {"open", "trade_history", "journal", "orig_detail"}, "tools")
    _assert_keys(snap["ui"], {"toast"}, "ui")


def test_settings_section_has_all_fifteen(ctx):
    from juejinshu.core import config

    settings = api.snapshot(ctx)["settings"]
    for name in config.FIELD_META:
        assert name in settings, name
    assert settings["initial_cash"] == 100000.0


def test_capabilities_env_override(monkeypatch, ctx):
    monkeypatch.setenv("JJS_CAPABILITIES", "touch=1,dpi=1.5")
    caps = api.snapshot(ctx)["capabilities"]
    assert caps["touch"] is True
    assert caps["dpi"] == 1.5


def test_snapshot_reads_config_and_theme_from_root(tmp_path):
    root = pathlib.Path(tmp_path)
    (root / "config.json").write_text('{"span_days": 400}', encoding="utf-8")
    (root / "theme.json").write_text('{"schema": 1, "theme": "night"}', encoding="utf-8")
    snap = api.snapshot(api.KernelContext(root=root))
    assert snap["start"]["span_days"] == 400
    assert snap["theme"]["theme"] == "night"

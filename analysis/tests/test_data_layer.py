"""data 层：`DataPack` 抽象 + 资源库探测（`docs/03` §2、`adr/0006` 的 DataPack 契约）。"""
from __future__ import annotations

import pytest

from juejinshu.data import pack, resource

pytestmark = pytest.mark.domain


def test_datapack_is_abstract():
    with pytest.raises(TypeError):
        pack.DataPack()  # type: ignore[abstract]


def test_datapack_subclass_only_needs_bars():
    class Fake(pack.DataPack):
        def bars(self, symbol, period, start=None, end=None):
            return [{"symbol": symbol, "period": period}]

    assert Fake().bars("sh600000", "1d") == [{"symbol": "sh600000", "period": "1d"}]


def _make_lib(path, with_coverage=True):
    path.mkdir(parents=True, exist_ok=True)
    if with_coverage:
        (path / "coverage.db").write_bytes(b"")
    return path


def test_find_returns_none_when_nothing_exists(monkeypatch, tmp_path):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    assert resource.find_resource_lib() is None


def test_find_requires_coverage_db(monkeypatch, tmp_path):
    lib = _make_lib(tmp_path / "lib", with_coverage=False)
    monkeypatch.setenv("JJS_RESOURCE_LIB", str(lib))
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    assert resource.find_resource_lib() is None


def test_find_prefers_v1_env(monkeypatch, tmp_path):
    v1 = _make_lib(tmp_path / "v1")
    jjs = _make_lib(tmp_path / "jjs")
    monkeypatch.setenv("YF_RESOURCE_LIB", str(v1))
    monkeypatch.setenv("JJS_RESOURCE_LIB", str(jjs))
    found = resource.find_resource_lib()
    assert found is not None and found.path == v1


def test_find_falls_back_to_data_root(monkeypatch, tmp_path):
    root = tmp_path / "root"
    _make_lib(root / "resource_lib")
    monkeypatch.setenv("JJS_ROOT", str(root))
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    found = resource.find_resource_lib()
    assert found is not None and found.path == root / "resource_lib"


def test_resource_library_ready_flag(tmp_path):
    lib = _make_lib(tmp_path / "lib")
    assert resource.ResourceLibrary(lib).ready is True
    assert resource.ResourceLibrary(tmp_path / "nope").ready is False


def test_calendar_reads_through_the_library(tmp_path):
    """交易日历只有一个入口：`TradingCalendar.from_lib(lib)`（票 03 落地）。"""
    from juejinshu.data import calendar

    lib = _make_lib(tmp_path / "lib")
    (lib / "calendar.json").write_text("[20250103, 20250106]", encoding="utf-8")
    got = calendar.TradingCalendar.from_lib(lib)
    assert got is not None
    assert len(got) == 2 and got.index_of(20250103) == 0 and got.first == 20250103
    assert calendar.TradingCalendar.from_lib(tmp_path / "nope") is None

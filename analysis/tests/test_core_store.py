"""store：原子写、坏 JSON 回退、日志、migrations（`docs/03` §2/§3）。"""
from __future__ import annotations

import json

import pytest

from juejinshu.core import store

pytestmark = pytest.mark.domain


def test_load_missing_file_returns_default(tmp_path):
    s = store.JsonStore(tmp_path / "none.json", default_factory=dict)
    assert s.load() == {}


def test_save_then_load_roundtrip(tmp_path):
    s = store.JsonStore(tmp_path / "cfg.json", default_factory=dict)
    s.save({"a": 1, "中文": "值"})
    assert s.load() == {"a": 1, "中文": "值"}
    assert json.loads((tmp_path / "cfg.json").read_text(encoding="utf-8"))["a"] == 1


def test_save_leaves_no_temp_file(tmp_path):
    s = store.JsonStore(tmp_path / "cfg.json")
    s.save({"a": 1})
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cfg.json"]


def test_bad_json_falls_back_to_default_and_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    path = tmp_path / "cfg.json"
    path.write_text("{ this is not json", encoding="utf-8")
    s = store.JsonStore(path, default_factory=lambda: {"fallback": True})
    assert s.load() == {"fallback": True}
    log = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    assert "cfg.json" in log


def test_failed_write_keeps_previous_content(tmp_path, monkeypatch):
    path = tmp_path / "cfg.json"
    store.JsonStore(path).save({"v": 1})

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(store.os, "replace", boom)
    with pytest.raises(OSError):
        store.JsonStore(path).save({"v": 2})
    monkeypatch.undo()
    assert json.loads(path.read_text(encoding="utf-8")) == {"v": 1}


def test_save_creates_parent_dirs(tmp_path):
    path = tmp_path / "deep" / "nested" / "cfg.json"
    store.JsonStore(path).save({"ok": True})
    assert path.is_file()


def test_migrations_are_recorded_once(tmp_path):
    m = store.Migrations(tmp_path / "migrations.json")
    assert m.is_applied("theme_schema_1") is False
    m.mark_applied("theme_schema_1")
    assert m.is_applied("theme_schema_1") is True
    # 幂等：重复标记不改变结果，也不重复写
    m.mark_applied("theme_schema_1")
    assert store.Migrations(tmp_path / "migrations.json").is_applied("theme_schema_1")


def test_migrations_bad_file_starts_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    path = tmp_path / "migrations.json"
    path.write_text("nope", encoding="utf-8")
    assert store.Migrations(path).is_applied("x") is False


def test_append_log_never_raises(tmp_path):
    # 目录不可写也不许把内核带崩（日志是旁路）
    store.append_log("hi", path=tmp_path / "no" / "such" / "dir" / "app.log")

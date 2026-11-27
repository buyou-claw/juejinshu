"""paths：运行期数据根、资源库候选顺序（`docs/03` §3）。"""
from __future__ import annotations

import pathlib

import pytest

from juejinshu.core import paths

pytestmark = pytest.mark.domain


def test_repo_root_is_this_worktree():
    assert (paths.repo_root() / "AGENTS.md").is_file()


def test_root_defaults_to_repo_cache(monkeypatch):
    monkeypatch.delenv("JJS_ROOT", raising=False)
    assert paths.jjs_root() == paths.repo_root() / "cache"
    assert paths.data_root() == paths.jjs_root()


def test_root_and_data_root_follow_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "run"))
    assert paths.jjs_root() == tmp_path / "run"
    # 没有 JJS_DATA_ROOT 时数据根就是运行根
    assert paths.data_root() == tmp_path / "run"
    monkeypatch.setenv("JJS_DATA_ROOT", str(tmp_path / "data"))
    assert paths.data_root() == tmp_path / "data"


def test_runtime_files_live_under_data_root(monkeypatch, tmp_path):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    monkeypatch.delenv("JJS_DATA_ROOT", raising=False)
    assert paths.config_path() == tmp_path / "config.json"
    assert paths.theme_path() == tmp_path / "theme.json"
    assert paths.migrations_path() == tmp_path / "migrations.json"
    assert paths.records_dir() == tmp_path / "records"
    assert paths.log_path() == tmp_path / "logs" / "app.log"


def test_resource_lib_candidates_order(monkeypatch, tmp_path):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    monkeypatch.setenv("JJS_RESOURCE_LIB", r"D:\lib")
    monkeypatch.setenv("YF_RESOURCE_LIB", r"D:\v1lib")
    got = [str(p) for p in paths.resource_lib_candidates()]
    assert got == [r"D:\v1lib", r"D:\lib", str(tmp_path / "resource_lib"),
                   str(paths.repo_root() / "resource_lib")]


def test_resource_lib_candidates_skip_empty_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    got = [str(p) for p in paths.resource_lib_candidates()]
    assert got == [str(tmp_path / "resource_lib"),
                   str(paths.repo_root() / "resource_lib")]


def test_paths_return_pathlib_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    for value in (paths.jjs_root(), paths.config_path(), paths.records_dir()):
        assert isinstance(value, pathlib.Path)

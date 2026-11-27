"""theme：schema 1 的默认 token、缺字段回退、坏文件回退、原子写、重置（`docs/02` §10）。"""
from __future__ import annotations

import json

import pytest

from juejinshu.core import theme
from juejinshu.core.errors import KernelError

pytestmark = pytest.mark.domain

# 独立抄 `docs/02` §10 的 schema 1
EXPECTED = {
    "schema": 1,
    "theme": "day",
    "day": {"bg": "#f3f5f9", "panel": "#ffffff", "fg": "#0e1726", "accent": "#e8467c",
            "up": "#ea3b3b", "down": "#18a05a", "line": "#e3e8f0", "muted": "#69747f",
            "radius": 14, "fontScale": 1.0},
    "night": {"bg": "#0b1220", "panel": "#111a2b", "fg": "#e9eef7", "accent": "#ff5c8a",
              "up": "#ff5a5a", "down": "#2fbf74", "line": "#1e2a40", "muted": "#8b97ad",
              "radius": 14, "fontScale": 1.0},
}


def test_default_matches_schema_1():
    assert theme.default_theme() == EXPECTED


def test_load_missing_file_returns_default(tmp_path):
    assert theme.load(path=tmp_path / "theme.json") == EXPECTED


def test_missing_token_falls_back_per_key(tmp_path):
    path = tmp_path / "theme.json"
    path.write_text(json.dumps({
        "schema": 1, "theme": "night",
        "day": {"bg": "#111111"},          # 缺 7 个色 + radius/fontScale
        "night": {},
    }), encoding="utf-8")
    got = theme.load(path=path)
    assert got["theme"] == "night"
    assert got["day"]["bg"] == "#111111"          # 写进去的保留
    assert got["day"]["accent"] == EXPECTED["day"]["accent"]   # 缺的用默认
    assert got["night"] == EXPECTED["night"]


def test_bad_json_falls_back_and_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    path = tmp_path / "theme.json"
    path.write_text("not json at all", encoding="utf-8")
    assert theme.load(path=path) == EXPECTED
    assert "theme.json" in (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")


def test_invalid_color_and_radius_fall_back(tmp_path):
    path = tmp_path / "theme.json"
    path.write_text(json.dumps({
        "schema": 1, "theme": "day",
        "day": {"bg": "not-a-color", "radius": 900, "fontScale": "big"},
        "night": {},
    }), encoding="utf-8")
    got = theme.load(path=path)
    assert got["day"]["bg"] == EXPECTED["day"]["bg"]
    assert got["day"]["radius"] == 14
    assert got["day"]["fontScale"] == 1.0


def test_unknown_theme_name_falls_back_to_day(tmp_path):
    path = tmp_path / "theme.json"
    path.write_text(json.dumps({"schema": 1, "theme": "purple"}), encoding="utf-8")
    assert theme.load(path=path)["theme"] == "day"


def test_save_roundtrip_and_atomic(tmp_path):
    path = tmp_path / "theme.json"
    data = theme.default_theme()
    data["day"]["accent"] = "#123456"
    theme.save(data, path=path)
    assert theme.load(path=path)["day"]["accent"] == "#123456"
    assert [p.name for p in tmp_path.iterdir()] == ["theme.json"]


def test_reset_restores_default(tmp_path):
    path = tmp_path / "theme.json"
    data = theme.default_theme()
    data["theme"] = "night"
    theme.save(data, path=path)
    assert theme.reset(path=path) == EXPECTED
    assert theme.load(path=path) == EXPECTED


def test_validate_rejects_wrong_schema():
    bad = theme.default_theme()
    bad["schema"] = 2
    with pytest.raises(KernelError) as exc:
        theme.validate(bad)
    assert exc.value.code == "INVALID_THEME"


def test_validate_rejects_bad_color():
    bad = theme.default_theme()
    bad["night"]["up"] = "#zzzzzz"
    with pytest.raises(KernelError) as exc:
        theme.validate(bad)
    assert exc.value.code == "INVALID_THEME"


def test_validate_accepts_default():
    assert theme.validate(theme.default_theme())["schema"] == 1

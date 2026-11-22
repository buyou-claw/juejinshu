"""config：v1 的字段去掉 `keep_lines` 的 14 项、默认值、落盘与坏文件回退（`docs/03` §2/§9）。"""
from __future__ import annotations

import dataclasses
import json

import pytest

from juejinshu.core import config

# 独立抄一遍 v1 `engine.Settings` 的字段名与默认值，不从实现里算。
# 唯一差别：v0.1 删了 `keep_lines`（「保留画线」，画线工具 v1 已删，开关不起作用；
# `.scratch/v0.1/spec.md` 的「删字段」、`docs/03` §6「keep_lines 已删」）。
V1_DEFAULTS = {
    "initial_cash": 100000.0,
    "fee_rate": 0.003,
    "lot": 100,
    "allow_short": False,
    "allow_t0": False,
    "hide_date": True,
    "hide_name": True,
    "forbid_back": False,
    "span_days": 313,
    "random_stock": True,
    "clear_watchlist": False,
    "set_stop_on_buy": False,
    "price_limit": True,
    "pool_filter": "stock",
}


def test_fourteen_fields_match_v1_minus_keep_lines():
    assert len(V1_DEFAULTS) == 14
    assert "keep_lines" not in V1_DEFAULTS
    names = [f.name for f in dataclasses.fields(config.Settings)]
    assert names == list(V1_DEFAULTS)


def test_defaults_match_v1():
    s = config.Settings()
    assert s.to_dict() == V1_DEFAULTS


def test_every_field_has_meta_and_label():
    assert set(config.FIELD_META) == set(V1_DEFAULTS)
    for name, meta in config.FIELD_META.items():
        assert meta["label"], name
        assert meta["section"] in ("appearance", "training", "data", "about")


def test_save_then_load_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    s = config.Settings(initial_cash=50000.0, span_days=300, allow_short=True,
                        pool_filter="all")
    config.save(s, path=path)
    got = config.load(path=path)
    assert got == s
    assert json.loads(path.read_text(encoding="utf-8"))["span_days"] == 300


def test_load_missing_file_uses_defaults(tmp_path):
    assert config.load(path=tmp_path / "nope.json") == config.Settings()


def test_bad_json_falls_back_to_defaults_and_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    path = tmp_path / "config.json"
    path.write_text("{{{", encoding="utf-8")
    assert config.load(path=path) == config.Settings()
    assert "config.json" in (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")


def test_bad_values_fall_back_per_field(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "fee_rate": 9.0,           # 超出 0..0.05
        "initial_cash": "abc",     # 不是数字
        "pool_filter": "weird",    # 不是枚举值
        "span_days": 999999,       # 超出上限
        "lot": -5,                 # 非正
        "hide_date": "yes",        # 不是 bool
        "initial_cash_extra": 1,   # 未知键
    }), encoding="utf-8")
    got = config.load(path=path)
    for name in ("fee_rate", "initial_cash", "pool_filter", "span_days", "lot", "hide_date"):
        assert getattr(got, name) == V1_DEFAULTS[name], name
    assert "initial_cash_extra" not in got.to_dict()


def test_valid_custom_values_survive(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "initial_cash": 50000,
        "fee_rate": 0.002,
        "span_days": 0,            # <=0 表示不限
        "allow_short": True,
        "pool_filter": "all",
    }), encoding="utf-8")
    got = config.load(path=path)
    assert got.initial_cash == 50000.0
    assert got.fee_rate == 0.002
    assert got.span_days == 0
    assert got.allow_short is True
    assert got.pool_filter == "all"


def test_from_dict_ignores_unknown_and_missing(tmp_path):
    s = config.Settings.from_dict({"span_days": 400, "nope": 1})
    assert s.span_days == 400
    assert s.initial_cash == 100000.0


def test_span_days_accepts_unlimited_convention():
    s = config.Settings(span_days=-1)
    assert s.validated().span_days == -1


@pytest.mark.parametrize("name", sorted(V1_DEFAULTS))
def test_meta_bounds_cover_default(name):
    meta = config.FIELD_META[name]
    assert meta["kind"] in ("float", "int", "bool", "enum")

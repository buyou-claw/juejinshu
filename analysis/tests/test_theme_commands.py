# -*- coding: utf-8 -*-
"""票 12 · 主题五条命令 + 坏文件回退（`docs/02` §10、`docs/03` §5/§9）。

判据（票面 2 / 3）：
- `theme.set {theme, tokens}` 写 `cache/theme.json`（schema 1，两主题各一套）；
- `theme.toggle` 切日/夜并持久化；`theme.reset` 回默认；
- 坏 `theme.json` → 回退默认 + 记日志，不弹窗、不崩；
- 均线色（`ma*`）与红涨绿跌不在可调范围：`theme.set` 想改 `ma*` 不生效；
- `theme.export {path}` / `theme.import {path}`：导入先校验 `schema==1` 与键集，
  坏文件给中文错误且**不动**现有主题。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from juejinshu.core import theme as theme_mod
from juejinshu.core.errors import KernelError
from juejinshu.kernel import api, bridge

pytestmark = pytest.mark.kernel

DOC02 = Path(__file__).resolve().parents[2] / "docs" / "02-界面规格.md"


def contract_tokens() -> dict:
    """独立抄 `docs/02` §10 的 schema 1（不从实现里算）。"""
    m = re.search(r"## 10 `cache/theme\.json`.*?```json\n(.*?)```",
                  DOC02.read_text(encoding="utf-8"), re.S)
    assert m, "docs/02 §10 找不到 theme.json 示例"
    return json.loads(m.group(1))


EXPECTED = contract_tokens()


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    return tmp_path


def make_ctx(root: Path) -> api.KernelContext:
    return api.KernelContext(root=root)


def theme_on_disk(root: Path) -> dict:
    return json.loads((root / "theme.json").read_text(encoding="utf-8"))


def log_text(root: Path) -> str:
    path = root / "logs" / "app.log"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


# ------------------------------------------------------------------ 形状


def test_default_theme_matches_contract(root):
    snap = api.snapshot(make_ctx(root))
    assert snap["theme"]["theme"] == "day"
    assert snap["theme"]["tokens"]["day"] == EXPECTED["day"]
    assert snap["theme"]["tokens"]["night"] == EXPECTED["night"]
    # 快照里不许夹带 ma*（不在可调范围，也不该出现在契约里）
    for name in ("day", "night"):
        assert not [k for k in snap["theme"]["tokens"][name] if k.startswith("ma")]


# ------------------------------------------------------------------ toggle


def test_toggle_switches_and_persists(root):
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.toggle")
    assert api.snapshot(ctx)["theme"]["theme"] == "night"
    assert theme_on_disk(root)["theme"] == "night"
    bridge.dispatch(ctx, "theme.toggle")
    assert api.snapshot(ctx)["theme"]["theme"] == "day"
    # 重启内核仍是最后一次那个
    bridge.dispatch(make_ctx(root), "theme.toggle")
    assert api.snapshot(make_ctx(root))["theme"]["theme"] == "night"


def test_toggle_keeps_both_token_sets(root):
    """切主题只换名字，两套 token 各自不动（adr/0003）。"""
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.set", {"tokens": {"accent": "#112233"}})
    bridge.dispatch(ctx, "theme.toggle")
    snap = api.snapshot(ctx)
    assert snap["theme"]["theme"] == "night"
    assert snap["theme"]["tokens"]["day"]["accent"] == "#112233"
    assert snap["theme"]["tokens"]["night"]["accent"] == EXPECTED["night"]["accent"]


# ------------------------------------------------------------------ set


def test_set_writes_tokens_and_persists(root):
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.set", {"tokens": {"accent": "#22cc88", "radius": 6,
                                                  "fontScale": 1.15}})
    snap = api.snapshot(ctx)
    day = snap["theme"]["tokens"]["day"]
    assert day["accent"] == "#22cc88"
    assert day["radius"] == 6
    assert day["fontScale"] == 1.15
    assert snap["theme"]["theme"] == "day", "改色不该顺手切主题"
    saved = theme_on_disk(root)
    assert saved["schema"] == 1
    assert saved["day"]["accent"] == "#22cc88"
    assert set(saved) == {"schema", "theme", "day", "night"}
    # 外观段两个字段跟着走（界面读的是 settings 里的这两个）
    assert snap["settings"]["font_scale"] == 1.15
    assert snap["settings"]["font_scale_label"] == "大"


def test_set_can_target_the_other_theme(root):
    """两主题各存一套：`theme: night` 只改夜间那套，日间保持自己的。"""
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.set", {"theme": "night", "tokens": {"bg": "#010203"}})
    snap = api.snapshot(ctx)
    assert snap["theme"]["tokens"]["night"]["bg"] == "#010203"
    assert snap["theme"]["tokens"]["day"]["bg"] == EXPECTED["day"]["bg"]
    assert snap["theme"]["theme"] == "night", "给了 theme 就是切过去"


def test_set_ignores_moving_average_colors(root):
    """均线色与红涨绿跌的**语义**固定：`ma*` 不在可调范围，改不动。"""
    ctx = make_ctx(root)
    before = json.dumps(api.snapshot(ctx)["theme"], sort_keys=True)
    bridge.dispatch(ctx, "theme.set", {"tokens": {
        "ma5": "#000000", "ma10": "#111111", "ma20": "#222222", "ma": "#333333",
        "kline_up_semantic": "green",
    }})
    snap = api.snapshot(ctx)
    assert json.dumps(snap["theme"], sort_keys=True) == before, "ma* 竟然改动了主题"
    for name in ("day", "night"):
        assert not [k for k in snap["theme"]["tokens"][name] if k.startswith("ma")]
    saved = theme_on_disk(root)
    for name in ("day", "night"):
        assert not [k for k in saved[name] if k.startswith("ma")]
    assert "ma5" in log_text(root), "被忽略的键要留一条日志，别静默"


def test_set_ignores_bad_values_but_keeps_good_ones(root):
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.set", {"tokens": {
        "accent": "#123456",     # 好
        "bg": "红色",             # 坏（不是 #rrggbb）
        "radius": 900,           # 坏（超范围）
        "fontScale": "big",      # 坏（不是数字）
    }})
    day = api.snapshot(ctx)["theme"]["tokens"]["day"]
    assert day["accent"] == "#123456"
    assert day["bg"] == EXPECTED["day"]["bg"]
    assert day["radius"] == EXPECTED["day"]["radius"]
    assert day["fontScale"] == EXPECTED["day"]["fontScale"]


def test_set_rejects_unknown_theme_name(root):
    ctx = make_ctx(root)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "theme.set", {"theme": "purple", "tokens": {}})
    assert exc.value.code == "BAD_SETTINGS"


def test_set_rejects_non_object_tokens(root):
    ctx = make_ctx(root)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "theme.set", {"tokens": ["#ffffff"]})
    assert exc.value.code == "INVALID_THEME"


# ------------------------------------------------------------------ reset


def test_reset_restores_defaults_and_persists(root):
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.set", {"theme": "night", "tokens": {"accent": "#123456"}})
    bridge.dispatch(ctx, "theme.reset")
    snap = api.snapshot(ctx)
    assert snap["theme"]["theme"] == "day"
    assert snap["theme"]["tokens"]["day"] == EXPECTED["day"]
    assert snap["theme"]["tokens"]["night"] == EXPECTED["night"]
    assert theme_on_disk(root) == EXPECTED


# ------------------------------------------------------------------ export/import


def test_export_writes_schema_1_file(root, tmp_path):
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.set", {"tokens": {"accent": "#445566"}})
    target = tmp_path / "out" / "my-theme.json"
    bridge.dispatch(ctx, "theme.export", {"path": str(target)})
    assert target.is_file(), "导出没落盘"
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["schema"] == 1
    assert data["day"]["accent"] == "#445566"
    assert data["night"] == EXPECTED["night"]


def test_export_without_path_goes_to_default(root):
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.export", {})
    default = Path(api.snapshot(ctx)["settings"]["theme_export_default"])
    assert default.is_file()
    assert json.loads(default.read_text(encoding="utf-8"))["schema"] == 1


def test_import_replaces_theme_and_persists(root, tmp_path):
    ctx = make_ctx(root)
    source = tmp_path / "custom.json"
    payload = json.loads(json.dumps(EXPECTED))
    payload["theme"] = "night"
    payload["night"]["accent"] = "#abcdef"
    source.write_text(json.dumps(payload), encoding="utf-8")
    bridge.dispatch(ctx, "theme.import", {"path": str(source)})
    snap = api.snapshot(ctx)
    assert snap["theme"]["theme"] == "night"
    assert snap["theme"]["tokens"]["night"]["accent"] == "#abcdef"
    assert theme_on_disk(root)["night"]["accent"] == "#abcdef"


def test_import_accepts_text_from_the_file_picker(root):
    """界面用 `<input type=file>` 读内容（浏览器拿不到本机路径），走 `text`。"""
    ctx = make_ctx(root)
    payload = json.loads(json.dumps(EXPECTED))
    payload["day"]["fg"] = "#010101"
    bridge.dispatch(ctx, "theme.import", {"text": json.dumps(payload)})
    assert api.snapshot(ctx)["theme"]["tokens"]["day"]["fg"] == "#010101"


@pytest.mark.parametrize("payload", [
    {"schema": 2, "theme": "day", "day": {}, "night": {}},          # schema 错
    {"theme": "day", "day": {}, "night": {}},                        # 没 schema
    {"schema": 1, "theme": "purple", "day": {}, "night": {}},        # 主题名错
    {"schema": 1, "theme": "day", "day": {"accent": "红色"}, "night": {}},   # 色值错
    {"schema": 1, "theme": "day", "day": {"ma5": "#000000"}, "night": {}},   # 键集不对
    {"schema": 1, "theme": "day", "day": {}, "night": {}, "extra": 1},        # 多余顶层键
])
def test_import_rejects_bad_file_and_leaves_theme_alone(root, tmp_path, payload):
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.set", {"tokens": {"accent": "#0f0f0f"}})
    before = json.dumps(api.snapshot(ctx)["theme"], sort_keys=True)
    source = tmp_path / "bad.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "theme.import", {"path": str(source)})
    assert exc.value.code == "INVALID_THEME"
    assert re.search(r"[\u4e00-\u9fff]", exc.value.text), "错误必须是中文（界面直接弹它）"
    assert json.dumps(api.snapshot(ctx)["theme"], sort_keys=True) == before, "坏文件改了现有主题"


def test_import_rejects_not_json_and_missing_file(root, tmp_path):
    ctx = make_ctx(root)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "theme.import", {"text": "{not json"})
    assert exc.value.code == "INVALID_THEME"
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "theme.import", {"path": str(tmp_path / "nope.json")})
    assert exc.value.code == "INVALID_THEME"
    with pytest.raises(KernelError):
        bridge.dispatch(ctx, "theme.import", {})


# ------------------------------------------------------------------ 坏 theme.json


@pytest.mark.parametrize("payload", [
    "not json at all",                                    # 坏 JSON
    '{"schema": 2, "theme": "night"}',                    # schema 不对
    '["day", "night"]',                                   # 顶层不是对象
    '{"schema": 1, "theme": "purple"}',                   # 主题名不认识
])
def test_broken_theme_json_falls_back_to_default_and_logs(root, payload):
    (root / "theme.json").write_text(payload, encoding="utf-8")
    snap = api.snapshot(make_ctx(root))
    assert snap["theme"]["theme"] == "day"
    assert snap["theme"]["tokens"]["day"] == EXPECTED["day"]
    assert "theme.json" in log_text(root)


def test_bad_values_inside_theme_json_are_dropped_per_key(root):
    (root / "theme.json").write_text(json.dumps({
        "schema": 1, "theme": "night",
        "day": {"accent": "#123456", "bg": "nope", "radius": 900},
        "night": {},
    }), encoding="utf-8")
    theme = api.snapshot(make_ctx(root))["theme"]
    assert theme["theme"] == "night"
    assert theme["tokens"]["day"]["accent"] == "#123456"      # 好的留着
    assert theme["tokens"]["day"]["bg"] == EXPECTED["day"]["bg"]   # 坏的逐字段回默认
    assert theme["tokens"]["day"]["radius"] == EXPECTED["day"]["radius"]
    assert "theme.json" in log_text(root)


def test_theme_commands_still_work_after_broken_file(root):
    (root / "theme.json").write_text("{{{", encoding="utf-8")
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "theme.toggle")
    assert api.snapshot(ctx)["theme"]["theme"] == "night"
    assert theme_on_disk(root)["schema"] == 1


# ------------------------------------------------------------------ 核心不变量


def test_locked_keys_are_not_tokens():
    """`docs/02` §1：均线色不是 token；调色面板改不到它。"""
    assert not set(theme_mod.COLOR_KEYS) & set(theme_mod.LOCKED_KEYS)
    for key in ("ma5", "ma10", "ma20"):
        assert key in theme_mod.LOCKED_KEYS
        assert key not in theme_mod.COLOR_KEYS
        assert key not in theme_mod.NUMERIC_KEYS


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

# -*- coding: utf-8 -*-
"""票 01 · 首页参数卡的内核一侧：改了就记住，`keep_lines` 真的消失。

只用两条公开的路（与 `test_settings_update.py` / `test_settings_fields.py` 同一条接缝）：

* `bridge.dispatch(ctx, "settings.update", {section: "training", values})` —— 界面按下控件后
  发的就是这一条（`docs/03` §5），所以这就是「改了一项」的入口；
* `api.snapshot(ctx)` 与盘上的 `config.json` —— 刷新页面 / 重起内核后看到的东西。

判据（`.scratch/v0.1/issues/01-home-parameter-card.md`）：
- 11 项开局参数改了就记住，重起内核仍在（「刷新页面后值还在」的内核那一半）；
- 「保留画线」在全仓消失：不是 `Settings` 字段、不在设置页的落位里、快照里没有；
- 旧 `config.json` 带 `keep_lines` 时**忽略该键、不报错、不记坏值日志**；
- 内核 `span_days` 的 min/max 仍是 v1 口径（-100000..5000），「不限」用 0 表达。
"""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.kernel import api, bridge

#: 首页参数卡的 11 项（`docs/02` §3 那张表）：常用 6 + 规则 5。
#: 名字用 `Settings` 的字段名（`docs/03` §6：`train.field.<name>` 与设置页同名对齐）。
HOME_FIELDS = ("initial_cash", "span_days", "allow_short", "hide_date", "hide_name",
               "random_stock", "fee_rate", "allow_t0", "price_limit", "pool_filter",
               "set_stop_on_buy")

#: 每一项的一个「非默认」取值：改完必须能原样读回来。
NEW_VALUES = {
    "initial_cash": 500000,
    "span_days": 400,
    "allow_short": True,
    "hide_date": False,
    "hide_name": False,
    "random_stock": False,
    "fee_rate": 0.002,
    "allow_t0": True,
    "price_limit": False,
    "pool_filter": "all",
    "set_stop_on_buy": True,
}


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    return tmp_path


def make_ctx(root: Path) -> api.KernelContext:
    return api.KernelContext(root=root)


def update(ctx, values) -> None:
    bridge.dispatch(ctx, "settings.update", {"section": "training", "values": values})


def config_json(root: Path) -> dict:
    return json.loads((root / "config.json").read_text(encoding="utf-8"))


def log_text(root: Path) -> str:
    path = root / "logs" / "app.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""


# ---------------------------------------------------------------- 11 项改了就记住


def test_home_fields_are_exactly_the_eleven_from_the_card():
    """11 项都在 `Settings` / `FIELD_META` 里，而且都能被 `settings.update` 认下来。"""
    names = [f.name for f in dataclasses.fields(config.Settings)]
    for name in HOME_FIELDS:
        assert name in names, f"Settings 缺首页参数 {name}"
        assert name in config.FIELD_META, f"FIELD_META 缺 {name}"
    assert len(HOME_FIELDS) == 11


def test_each_home_field_is_remembered_after_a_kernel_restart(root):
    """逐项改一次 → `config.json` 是新值 → **换一个 `KernelContext`**（= 刷新/重起）仍是新值。

    一次一项地改、每项都重起内核读盘：合在一起改会让「某一项没写盘」被别的项掩盖。
    """
    for name, value in NEW_VALUES.items():
        ctx = make_ctx(root)
        update(ctx, {name: value})
        saved = config_json(root)[name]
        again = api.snapshot(make_ctx(root))
        assert again["settings"][name] == value, f"{name} 没落盘：{saved!r}"
        assert saved == value, f"config.json 里的 {name} 不是新值：{saved!r}"


def test_start_section_follows_the_saved_values(root):
    """首页读的 `start` 快照与设置是同一份数据（不是两套）。"""
    update(make_ctx(root), {"initial_cash": 500000, "span_days": 400,
                            "allow_short": True, "hide_date": False,
                            "hide_name": False, "random_stock": False})
    start = api.snapshot(make_ctx(root))["start"]
    assert start["cash"] == 500000.0
    assert start["span_days"] == 400
    assert start["allow_short"] is True
    assert start["hide_date"] is False
    assert start["hide_name"] is False
    assert start["random_pick"] is False


# ---------------------------------------------------------------- keep_lines 消失


def test_keep_lines_is_gone_from_the_model_and_the_settings_page():
    """`Settings` / `FIELD_META` / 设置页落位里都没有 `keep_lines`。"""
    assert "keep_lines" not in [f.name for f in dataclasses.fields(config.Settings)]
    assert "keep_lines" not in config.FIELD_META
    assert "keep_lines" not in config.PAGE_FIELDS
    for fields in config.SECTION_FIELDS.values():
        assert "keep_lines" not in fields, f"设置段里还留着 keep_lines：{fields}"


def test_snapshots_do_not_carry_keep_lines(root):
    """快照的 `settings` 与 `start`（含 `advanced`）都没有这个键。"""
    snap = api.snapshot(make_ctx(root))
    assert "keep_lines" not in snap["settings"]
    assert "keep_lines" not in snap["start"]
    assert "keep_lines" not in snap["start"]["advanced"]


def test_settings_update_rejects_keep_lines(root):
    """删掉的字段不能再当命令参数混进来（否则界面写它也会「成功」）。"""
    ctx = make_ctx(root)
    with pytest.raises(KernelError) as exc:
        update(ctx, {"keep_lines": False})
    assert exc.value.code == "BAD_SETTINGS"
    assert exc.value.text.strip(), "错误必须有中文文案"
    assert not (root / "config.json").exists(), "校验不过就不许落盘"


def test_old_config_with_keep_lines_is_ignored_without_an_error(root):
    """旧 `config.json` 带 `keep_lines`：读入忽略该键，别的值照收，不报错、不记坏值日志。"""
    (root / "config.json").write_text(json.dumps({
        "keep_lines": False,
        "initial_cash": 50000,
        "span_days": 400,
        "allow_short": True,
    }), encoding="utf-8")

    snap = api.snapshot(make_ctx(root))
    assert snap["settings"]["initial_cash"] == 50000.0
    assert snap["settings"]["span_days"] == 400
    assert snap["settings"]["allow_short"] is True
    assert "keep_lines" not in snap["settings"]
    assert "keep_lines" not in log_text(root), "忽略未知键不该记坏值日志（那是给坏值用的）"

    # 再改一项：写回去的文件里也不该把这个旧键带回来
    update(make_ctx(root), {"span_days": 320})
    assert "keep_lines" not in config_json(root)
    assert config_json(root)["span_days"] == 320


def test_rewritten_config_keeps_only_the_surviving_fields(root):
    """`config.json` 存的是 `Settings` 的字段全集（14 项），不是 15 项。"""
    update(make_ctx(root), {"span_days": 320})
    names = {f.name for f in dataclasses.fields(config.Settings)}
    assert set(config_json(root)) == names
    assert len(names) == 14


# ---------------------------------------------------------------- 跨度的口径


def test_span_days_bounds_stay_at_the_v1_scale():
    """内核口径不收紧（`docs/04` §1）：-100000..5000；界面那 300–500 是**界面自己的**规则。"""
    meta = config.FIELD_META["span_days"]
    assert meta["min"] == -100_000
    assert meta["max"] == 5000


def test_span_days_zero_means_unlimited(root):
    """「不限」发 0：内核收下，`start.span_days` 也是 0（不是 313）。"""
    update(make_ctx(root), {"span_days": 0})
    assert api.snapshot(make_ctx(root))["start"]["span_days"] == 0


@pytest.mark.parametrize("value", [300, 500, 5000])
def test_span_days_accepts_the_ui_range_and_the_v1_ceiling(root, value):
    update(make_ctx(root), {"span_days": value})
    assert api.snapshot(make_ctx(root))["start"]["span_days"] == value


def test_span_days_beyond_the_v1_ceiling_is_rejected(root):
    """上限仍是 5000：界面挡 501 是界面的事，内核不许被骗过去。"""
    with pytest.raises(KernelError) as exc:
        update(make_ctx(root), {"span_days": 5001})
    assert exc.value.code == "BAD_SETTINGS"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

# -*- coding: utf-8 -*-
"""票 12 · `settings.update`：设置真的生效，而且只影响下一局。

`docs/03` §5 定的形状：`settings.update {section, values}`。本文件只走**公开的两条路**：
`bridge.dispatch(ctx, cmd, args)` 与 `api.snapshot(ctx)` —— 不碰 provider 内部函数。

判据（票面 1）：
- 落 `cache/config.json`（原子写）；
- 快照 `settings` 与 `start` 反映新值；换一个 `KernelContext`（= 重启内核）仍保持；
- 坏 `config.json`（截断/乱码/错类型）→ 逐字段回退默认 + 记日志 + 不崩；
- 坏值/坏字段/坏段 → `BAD_SETTINGS`（中文文案），一个字节都不写；
- 已开局时改设置**不许**动当前那一局。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.kernel import api, bridge

DOC03 = Path(__file__).resolve().parents[2] / "docs" / "03-实现架构与接口契约.md"

# 独立抄 `docs/04` §1 的 15 项，去掉 v0.1 删掉的 `keep_lines` = 14 项
# （训练段只露 8 项，但命令认全 14 个名字）
TRAINING_KEYS = ("initial_cash", "fee_rate", "lot", "allow_short", "allow_t0",
                 "hide_date", "hide_name", "forbid_back", "span_days", "random_stock",
                 "clear_watchlist", "set_stop_on_buy", "price_limit",
                 "pool_filter")


def _section(text: str, num: int) -> str:
    m = re.search(rf"^## {num} .*$", text, re.M)
    rest = text[m.end():]
    m2 = re.search(r"^## ", rest, re.M)
    return rest[: m2.start()] if m2 else rest


def contract_field_names() -> list[str]:
    """`docs/03` §6 的 14 个定稿名（与 test_settings_fields 同源，独立解析一遍）。"""
    m = re.search(r"\*\*`settings\.field\.<name>` 的 14 个定稿名\*\*.*?```\n(.*?)```",
                  _section(DOC03.read_text(encoding="utf-8"), 6), re.S)
    body = "\n".join(line.split("#", 1)[0] for line in m.group(1).splitlines())
    return body.split()


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    return tmp_path


def make_ctx(root: Path) -> api.KernelContext:
    return api.KernelContext(root=root)


def update(ctx, section, values):
    bridge.dispatch(ctx, "settings.update", {"section": section, "values": values})


def config_json(root: Path) -> dict:
    return json.loads((root / "config.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ 契约面


def test_snapshot_settings_cover_the_fourteen_contract_names(root):
    """快照 `settings` 必须给出 14 个定稿名对应的可读值（界面照它渲染）。"""
    snap = api.snapshot(make_ctx(root))
    names = contract_field_names()
    assert len(names) == 14
    for name in names:
        assert name in snap["settings"], f"settings 分区缺 {name}"
    assert snap["settings"]["version"] == "2.0.0"


def test_snapshot_settings_keep_the_v1_fields_that_survived(root):
    """`settings` 仍是 v1 的字段（`docs/04` §1 去掉 `keep_lines`）：界面只露 8 项，键不许少。"""
    settings = api.snapshot(make_ctx(root))["settings"]
    for name in TRAINING_KEYS:
        assert name in settings, f"settings 分区缺 v1 字段 {name}"
    assert "keep_lines" not in settings


# ------------------------------------------------------------------ 真的生效


def test_update_writes_config_json_and_updates_snapshot(root):
    ctx = make_ctx(root)
    update(ctx, "training", {"initial_cash": 50000, "span_days": 400})
    snap = api.snapshot(ctx)
    assert snap["settings"]["initial_cash"] == 50000.0
    assert snap["settings"]["span_days"] == 400
    assert snap["start"]["cash"] == 50000.0        # 开局面板读的就是它
    assert snap["start"]["span_days"] == 400
    assert snap["start"]["advanced"]["initial_cash"] == 50000.0
    on_disk = config_json(root)
    assert on_disk["initial_cash"] == 50000.0
    assert on_disk["span_days"] == 400
    assert set(on_disk) == set(TRAINING_KEYS), "config.json 只存 15 项，别塞私货"


def test_update_survives_kernel_restart(root):
    """重启内核（新 `KernelContext` 读同一个 root）后仍是新值。"""
    update(make_ctx(root), "training", {"fee_rate": 0.002, "allow_short": True})
    again = api.snapshot(make_ctx(root))
    assert again["settings"]["fee_rate"] == 0.002
    assert again["settings"]["allow_short"] is True
    assert again["start"]["allow_short"] is True


def test_update_accepts_every_surviving_v1_field(root):
    """14 个 v1 字段都能改（设置页只露 8 个，其余给首页参数卡/门用）。"""
    ctx = make_ctx(root)
    update(ctx, "training", {"lot": 200, "forbid_back": True, "clear_watchlist": True,
                            "random_stock": False, "hide_date": False, "hide_name": False,
                            "pool_filter": "all",
                            "set_stop_on_buy": True, "price_limit": False,
                            "allow_t0": True})
    settings = api.snapshot(ctx)["settings"]
    assert settings["lot"] == 200
    assert settings["forbid_back"] is True
    assert settings["pool_filter"] == "all"
    assert settings["set_stop_on_buy"] is True
    assert config_json(root)["span_days"] == 313


def test_update_appearance_section_writes_theme(root):
    """外观段改主题/字号 —— 落在 `theme.json`，不是 `config.json`（`docs/02` §10）。"""
    ctx = make_ctx(root)
    update(ctx, "appearance", {"theme": "night", "font_scale": 1.15})
    snap = api.snapshot(ctx)
    assert snap["theme"]["theme"] == "night"
    assert snap["settings"]["theme"] == "night"
    assert snap["settings"]["font_scale"] == 1.15
    assert snap["theme"]["tokens"]["night"]["fontScale"] == 1.15
    saved = json.loads((root / "theme.json").read_text(encoding="utf-8"))
    assert saved["schema"] == 1 and saved["theme"] == "night"
    assert saved["night"]["fontScale"] == 1.15


# ------------------------------------------------------------------ 坏值


@pytest.mark.parametrize("bad", [
    {"fee_rate": 9.0},            # 超出 0..0.05
    {"initial_cash": "abc"},      # 不是数字
    {"span_days": 999999},        # 超出上限
    {"pool_filter": "weird"},     # 不是枚举值
    {"allow_short": "yes"},       # 不是 bool
    {"no_such_field": 1},         # 定稿表里没有
    {"theme": "night"},           # 属于外观段，不归训练段
])
def test_bad_training_values_are_rejected_not_written(root, bad):
    ctx = make_ctx(root)
    with pytest.raises(KernelError) as exc:
        update(ctx, "training", bad)
    assert exc.value.code == "BAD_SETTINGS"
    assert exc.value.text.strip(), "错误必须有中文文案（界面直接弹它）"
    assert not (root / "config.json").exists(), "校验不过就不许落盘"
    assert api.snapshot(ctx)["settings"]["initial_cash"] == 100000.0


def test_update_is_all_or_nothing(root):
    """一条命令里混了坏值：好的那些也不许落盘（原子写 = 要么全成要么全不成）。"""
    ctx = make_ctx(root)
    update(ctx, "training", {"span_days": 300})       # 先有个基线
    before = config_json(root)
    with pytest.raises(KernelError):
        update(ctx, "training", {"initial_cash": 50000, "fee_rate": 9.0})
    assert config_json(root) == before
    assert api.snapshot(ctx)["settings"]["initial_cash"] == 100000.0


@pytest.mark.parametrize("section", ["nope", "", None, "about", "data"])
def test_unknown_or_readonly_sections_are_rejected(root, section):
    ctx = make_ctx(root)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "settings.update", {"section": section, "values": {}})
    assert exc.value.code == "BAD_SETTINGS"


def test_values_must_be_an_object(root):
    ctx = make_ctx(root)
    for bad in (None, [], "x", 3):
        with pytest.raises(KernelError) as exc:
            bridge.dispatch(ctx, "settings.update", {"section": "training", "values": bad})
        assert exc.value.code == "BAD_SETTINGS"


def test_update_with_empty_values_keeps_everything(root):
    ctx = make_ctx(root)
    update(ctx, "training", {})
    assert api.snapshot(ctx)["settings"]["initial_cash"] == 100000.0


# ------------------------------------------------------------- 坏 config.json


def _write_config(root: Path, text: str) -> None:
    (root / "config.json").parent.mkdir(parents=True, exist_ok=True)
    (root / "config.json").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("payload", [
    '{"initial_cash": 50000, "span_da',        # 截断
    "\x00\x01\x02 not json",                   # 乱码
    '{"initial_cash": "lots", "span_days": "x", "allow_short": 1}',   # 错类型
    '["not", "an", "object"]',                 # 顶层不是对象
])
def test_broken_config_falls_back_to_defaults_and_logs(root, payload):
    _write_config(root, payload)
    snap = api.snapshot(make_ctx(root))
    settings = snap["settings"]
    assert settings["initial_cash"] == 100000.0
    assert settings["span_days"] == 313
    assert settings["allow_short"] is False
    assert snap["start"]["cash"] == 100000.0
    log = (root / "logs" / "app.log").read_text(encoding="utf-8")
    assert "config.json" in log


def test_partial_broken_config_keeps_the_good_fields(root):
    """逐字段回退：好的那个字段留着，坏的才回默认。"""
    _write_config(root, json.dumps({"span_days": 400, "fee_rate": 9.0, "initial_cash": "abc"}))
    settings = api.snapshot(make_ctx(root))["settings"]
    assert settings["span_days"] == 400
    assert settings["fee_rate"] == 0.003
    assert settings["initial_cash"] == 100000.0


def test_broken_config_does_not_block_update(root):
    """坏文件不许把后续命令拖死：读回默认 → 再改就正常写回干净的 config.json。"""
    _write_config(root, "{{{")
    ctx = make_ctx(root)
    update(ctx, "training", {"span_days": 320})
    assert config_json(root) == dict(config.Settings(span_days=320).to_dict())
    assert api.snapshot(ctx)["settings"]["span_days"] == 320


# ------------------------------------------------------- 只影响下一局（票面 1）


def test_settings_change_does_not_touch_the_running_session(root):
    """开局 → 改 `initial_cash` → 当前局 `account.cash` 不变、`start.cash` 变。

    开局要真行情（票 04 的 `train.start` 走 `periods.directory_pack`），所以这条在本机
    没有资源库时 **skip** 并写明原因；在装了资源库的机器（`YF_RESOURCE_LIB`）与 `accept_v0`
    的机器上会真跑起来 —— 断言一个字都别删。**只放行环境类错误码**
    （`RESOURCE_MISSING` / `DATA_NOT_READY`）：`train.start` 因回归抛出别的码时必须红，
    不许被洗成 skip（评审 N1）。
    """
    ctx = make_ctx(root)
    try:
        bridge.dispatch(ctx, "train.start", {
            "cash": 100000, "span_days": 313, "allow_short": False,
            "hide_date": True, "hide_name": True, "random_pick": True,
        })
    except KernelError as exc:
        if exc.code not in ("RESOURCE_MISSING", "DATA_NOT_READY"):
            raise
        pytest.skip(f"开局起不来（{exc.code}: {exc.text}）：这台机器没有行情资源库，"
                    "留给 accept_v0 / 有真库的机器跑；断言保持原样")

    before = api.snapshot(ctx)
    assert before["phase"] == "training"
    update(ctx, "training", {"initial_cash": 50000})
    after = api.snapshot(ctx)

    assert after["account"]["cash"] == before["account"]["cash"], "改设置动了当前局的钱"
    assert after["account"]["equity"] == before["account"]["equity"]
    assert after["session"] == before["session"], "改设置动了当前局的游标/会话"
    assert after["start"]["cash"] == 50000.0, "下一局的默认值没跟着变"
    assert after["settings"]["initial_cash"] == 50000.0


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

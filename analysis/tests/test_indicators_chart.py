# -*- coding: utf-8 -*-
"""票 08 · 指标进快照（`chart.indicator` + `chart.indicators`）与本机配置持久化。

判据（票面 3、5）：

* 默认主图 `MA`、副图 `MACD`（`docs/00` D07）；
* `chart.indicator {slot, key, params}` 换指标/改参数**即时生效**（下一帧快照里就变）；
* 每条线与 `chart.bars` 等长，主图/副图分组正确（`docs/03` §7 的 `chart.indicators`）；
* 指标只算**已揭示**的 bars（双盲：不能用未来 K 线算指标）；
* 选择与参数落 `config.json` 的 `ui_state` 段（**不改** 15 项 Settings 字段名），
  重起内核仍是那个指标。
"""
from __future__ import annotations

import json

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.domain import indicators
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from test_periods_chart import FakeLib, open_session, snap, switch

pytestmark = pytest.mark.kernel


@pytest.fixture()
def root(tmp_path):
    return tmp_path / "run"


@pytest.fixture()
def ctx(root):
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=root, resource_lib=FakeLib(), seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


def chart(ctx) -> dict:
    return snap(ctx)["chart"]["indicators"]


def pick(ctx, slot: str, key: str, params: dict | None = None) -> dict:
    args = {"slot": slot, "key": key}
    if params is not None:
        args["params"] = params
    bridge.dispatch(ctx, "chart.indicator", args)
    return snap(ctx)


# ---------------------------------------------------------------- 默认与切换

def test_defaults_are_ma_on_the_main_panel_and_macd_below(ctx):
    open_session(ctx)
    got = chart(ctx)
    assert got["main"] == "MA" and got["sub"] == "MACD"
    assert [line["key"] for line in got["main_lines"]][:3] == ["MA", "MA2", "MA3"]
    assert [line["key"] for line in got["sub_lines"]] == ["DIF", "DEA", "MACD"]
    assert got["params"]["MACD"] == {"SHORT": 12, "LONG": 26, "M": 9}


def test_every_main_indicator_can_be_switched_and_rendered(ctx):
    open_session(ctx)
    for key in indicators.MAIN_KEYS:
        got = pick(ctx, "main", key)["chart"]
        assert got["indicators"]["main"] == key
        assert got["indicators"]["main_lines"], key
        for line in got["indicators"]["main_lines"]:
            assert len(line["data"]) == len(got["bars"]), (key, line["key"])


def test_every_sub_indicator_can_be_switched_and_rendered(ctx):
    open_session(ctx)
    for key in indicators.SUB_KEYS:
        got = pick(ctx, "sub", key)["chart"]
        assert got["indicators"]["sub"] == key
        assert got["indicators"]["sub_lines"], key
        for line in got["indicators"]["sub_lines"]:
            assert len(line["data"]) == len(got["bars"]), (key, line["key"])
        # 副图至少有末值（320 根里指标都预热完了）
        assert any(line["data"][-1] is not None for line in got["indicators"]["sub_lines"]), key


def test_lines_carry_the_render_metadata(ctx):
    open_session(ctx)
    got = chart(ctx)
    ma5 = got["main_lines"][0]
    assert ma5["color"] == "#f0b429" and ma5["kind"] == "line" and ma5["panel"] == "main"
    macd_bar = [line for line in got["sub_lines"] if line["key"] == "MACD"][0]
    assert macd_bar["kind"] == "bar" and macd_bar["panel"] == "sub"
    assert got["panel_ratio"] == {"main": 60, "vol": 13, "sub": 27}, "docs/02 §4 的 60/13/27"


def test_lines_are_computed_only_on_revealed_bars(ctx):
    """双盲：指标不许用未来 K 线 —— 末值必须等于「只喂已揭示 bars」现算的结果。"""
    open_session(ctx)
    bridge.dispatch(ctx, "replay.next", {})
    got = pick(ctx, "main", "BOLL")["chart"]
    revealed = live.current_session(ctx).bars
    want = indicators.compute("BOLL", revealed)["series"]
    for line in got["indicators"]["main_lines"]:
        values = [None if v is None else pytest.approx(v)
                  for v in want[line["key"]]]
        assert line["data"] == values, line["key"]


def test_slot_and_key_must_match(ctx):
    open_session(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "chart.indicator", {"slot": "main", "key": "VOL"})
    assert exc.value.code == "BAD_REQUEST"
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "chart.indicator", {"slot": "sub", "key": "MA"})
    assert exc.value.code == "BAD_REQUEST"
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "chart.indicator", {"slot": "sub", "key": "NOPE"})
    assert exc.value.code == "BAD_REQUEST"
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "chart.indicator", {"slot": "side", "key": "MACD"})
    assert exc.value.code == "BAD_REQUEST"
    assert chart(ctx)["main"] == "MA", "拒绝时不许改状态"


# ---------------------------------------------------------------- 参数即时生效

def test_param_change_takes_effect_in_the_next_frame(ctx):
    open_session(ctx)
    before = chart(ctx)["main_lines"][0]["data"]
    got = pick(ctx, "main", "MA", {"N": 3})["chart"]
    after = got["indicators"]["main_lines"][0]["data"]
    assert got["indicators"]["params"]["MA"]["N"] == 3
    assert before != after
    # N=3 时第 3 根就有值；N=5 时第 5 根才有
    assert after[2] is not None and before[2] is None


def test_params_are_clamped_and_unknown_names_are_dropped(ctx):
    open_session(ctx)
    got = pick(ctx, "sub", "MACD", {"SHORT": 0, "junk": 99})["chart"]
    assert got["indicators"]["params"]["MACD"] == {"SHORT": 1, "LONG": 26, "M": 9}


def test_changing_the_sub_indicator_param_moves_the_histogram(ctx):
    open_session(ctx)
    before = [line for line in chart(ctx)["sub_lines"] if line["key"] == "DIF"][0]["data"]
    after = [line for line in pick(ctx, "sub", "MACD", {"LONG": 13})["chart"]["indicators"]
             ["sub_lines"] if line["key"] == "DIF"][0]["data"]
    assert before != after


# ---------------------------------------------------------------- 目录（指标菜单）

def test_catalog_lists_all_29_keys_with_ranges(ctx):
    open_session(ctx)
    catalog = chart(ctx)["catalog"]
    assert catalog["main"] == list(indicators.MAIN_KEYS)
    assert catalog["sub"] == list(indicators.SUB_KEYS)
    assert len(catalog["main"]) + len(catalog["sub"]) == 29
    spec = catalog["params"]["MACD"]
    assert spec["SHORT"] == {"default": 12, "min": 1, "max": 200}
    assert catalog["params"]["BBI"] == {}


# ---------------------------------------------------------------- 落本机配置

def test_selection_and_params_are_written_to_config_json(root, ctx):
    open_session(ctx)
    pick(ctx, "main", "BOLL", {"N": 26})
    pick(ctx, "sub", "KDJ", {"N": 5})
    raw = json.loads((root / "config.json").read_text(encoding="utf-8"))
    state = raw["ui_state"]["chart"]
    assert state["main"] == "BOLL" and state["sub"] == "KDJ"
    assert state["params"]["BOLL"]["N"] == 26
    assert state["params"]["KDJ"]["N"] == 5
    # 15 项 Settings 的字段一个都没改（docs/02 §6：设置是下一局的默认值）
    assert config.Settings.from_dict(raw).to_dict() == config.DEFAULT.to_dict()


def test_selection_survives_a_kernel_restart(root, ctx):
    open_session(ctx)
    pick(ctx, "main", "EXPMA", {"N1": 7})
    pick(ctx, "sub", "RSI", {"N1": 9})
    switch(ctx, "1w")

    restarted = api.KernelContext(root=root, resource_lib=FakeLib(), seed=20260101)
    got = snap(restarted)
    assert got["chart"]["period"] == "1w"
    assert got["chart"]["indicators"]["main"] == "EXPMA"
    assert got["chart"]["indicators"]["sub"] == "RSI"
    assert got["chart"]["indicators"]["params"]["EXPMA"]["N1"] == 7
    assert got["chart"]["indicators"]["params"]["RSI"]["N1"] == 9
    assert got["phase"] == "idle", "重起内核只恢复选择，不恢复一局"


def test_broken_ui_state_falls_back_to_defaults(root):
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.json").write_text(
        json.dumps({"ui_state": {"chart": {"period": "9x", "main": "NOPE", "sub": 3,
                                           "params": {"MA": {"N": "abc"}}}}}),
        encoding="utf-8")
    restarted = api.KernelContext(root=root, resource_lib=FakeLib(), seed=20260101)
    got = snap(restarted)["chart"]
    assert got["period"] == "1d"
    assert got["indicators"]["main"] == "MA"
    assert got["indicators"]["sub"] == "MACD"
    assert got["indicators"]["params"]["MA"]["N"] == 5


def test_config_json_is_created_even_without_a_session(root, ctx):
    bridge.dispatch(ctx, "chart.indicator", {"slot": "main", "key": "BBI"})
    raw = json.loads((root / "config.json").read_text(encoding="utf-8"))
    assert raw["ui_state"]["chart"]["main"] == "BBI"
    assert snap(ctx)["chart"]["indicators"]["main"] == "BBI"


def test_settings_save_cannot_lose_the_indicator_choice(root, ctx):
    """`config.save()` 曾只写 15 项，票 12 的「保存设置」会把 `ui_state.chart` 一起抹掉。

    根因已在 `core/config.save()` 修掉（保留非 `Settings` 段，v0 带回归测试），本用例守两层：
    1) 保存设置之后指标选择**还在**（用户视角的判据：改完设置重开不丢指标）；
    2) 万一将来又有第二个写者把整段删了，`live` 的自愈把手里这份补回去（只补缺失）。
    """
    open_session(ctx)
    pick(ctx, "main", "EXPMA", {"N1": 7})
    config.save(config.DEFAULT, path=root / "config.json")      # 模拟 12 保存设置
    raw = json.loads((root / "config.json").read_text(encoding="utf-8"))
    assert raw["ui_state"]["chart"]["main"] == "EXPMA"           # 1) 没被抹掉
    assert config.Settings.from_dict(raw).to_dict() == config.DEFAULT.to_dict()

    # 2) 段被别的写者整份删掉 → 下一帧自愈补回
    (root / "config.json").write_text(
        json.dumps({k: v for k, v in raw.items() if k != "ui_state"}),
        encoding="utf-8")
    live.HEAL_INTERVAL = 0.0                                    # 下一帧就比盘
    try:
        snap(ctx)
    finally:
        live.HEAL_INTERVAL = 3.0
    raw = json.loads((root / "config.json").read_text(encoding="utf-8"))
    assert raw["ui_state"]["chart"]["main"] == "EXPMA"
    # 15 项 Settings 一个都没被我们改脏
    assert config.Settings.from_dict(raw).to_dict() == config.DEFAULT.to_dict()

    restarted = api.KernelContext(root=root, resource_lib=FakeLib(), seed=20260101)
    assert snap(restarted)["chart"]["indicators"]["main"] == "EXPMA"

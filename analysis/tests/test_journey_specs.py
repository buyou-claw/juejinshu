# -*- coding: utf-8 -*-
"""体验旅程的数据校验：**不起浏览器**，几毫秒把「写错控件编号」这类错误挡在跑之前。

为什么要有这个文件：第一次手写 `first_run.json` 时，`settle.stats` 当成了可变可见的
容器、`nav.home` 当成按钮的 id，两条都在真跑 12 秒后才炸。旅程是数据，数据就该有 schema；
控件编号的真源只有 `juejinshu/ui/index.html`（`docs/03` §6 的定稿名），这里直接对照它。

口径见 `docs/07-体验旅程.md`。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from analysis import journey

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / "juejinshu" / "ui" / "index.html"


def _index_ids() -> set[str]:
    text = INDEX.read_text(encoding="utf-8")
    return set(re.findall(r'data-id="([^"]+)"', text))


def _index_tests() -> set[str]:
    text = INDEX.read_text(encoding="utf-8")
    return set(re.findall(r'data-test="([^"]+)"', text))


SPECS = journey.load_specs() if journey.JOURNEY_DIR.is_dir() else []

#: 指标菜单项是内核目录渲染出来的（`chart.indicator.<main|sub>.<名字>`），
#: 不写死在 index.html 里；校验时按前缀放行，名单本身由 `chart.indicator.panel` 兜。
DYNAMIC_PREFIXES = ("chart.indicator.main.", "chart.indicator.sub.")


def _is_dynamic(ident: str) -> bool:
    return ident.startswith(DYNAMIC_PREFIXES)


def test_core_journeys_are_loaded():
    """三条核心旅程必须在；允许再加（加一条 json 就是一条旅程，别把花名册写死）。"""
    names = {spec["name"] for spec in SPECS}
    assert {"empty_state", "first_run", "theme_keys"} <= names, names
    assert len(names) == len(SPECS), "旅程名字不能重名"


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_every_spec_has_shape(spec):
    assert spec["title"] and spec["why"], "旅程要有一句话标题与「为什么走这条」"
    assert spec["steps"], "空旅程没有意义"
    budget = spec.get("budget") or {}
    assert isinstance(budget.get("clicks"), int) and budget["clicks"] >= 1
    assert isinstance(budget.get("seconds"), (int, float)) and budget["seconds"] >= 5


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_every_step_uses_a_known_op(spec):
    for step in spec["steps"]:
        assert step.get("op") in journey.KNOWN_OPS, step


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_every_click_id_exists_in_the_dom(spec):
    ids = _index_ids()
    # `click_chart` 没有 id（它点的是画布上的一对比例坐标），不在这条检查里。
    missing = [step.get("id", step.get("item")) for step in spec["steps"]
               if step.get("op") in ("click", "repeat_click", "fill",
                                     "expect_visible", "expect_disabled", "right_click_menu")
               and step.get("id", step.get("item")) not in ids
               and not _is_dynamic(str(step.get("id", step.get("item"))))]
    assert not missing, "旅程里的控件编号在 index.html 里不存在：" + "、".join(missing)


#: `eval` 只能是**读数**：这些形状说明它在替用户点按钮 / 发请求，等于绕过界面。
#: 规则写在结构里，别指望写 json 的人记得（`command` 那条空门被评审点名过）。
ACTION_TOKENS = (".click(", "dispatchEvent", ".submit(", "requestSubmit",
                 "JSS.send", "fetch(", "XMLHttpRequest")


def _eval_strings(step: dict) -> list[str]:
    out = []
    for key in ("js",):
        if isinstance(step.get(key), str):
            out.append(step[key])
    until = step.get("until")
    if isinstance(until, dict) and isinstance(until.get("eval"), str):
        out.append(until["eval"])
    return out


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_eval_only_reads_never_acts(spec):
    offenders = []
    for step in spec["steps"]:
        for text in _eval_strings(step):
            bad = [token for token in ACTION_TOKENS if token in text]
            if bad:
                offenders.append((bad, text[:70]))
    assert not offenders, "eval 里出现了动作：" + json.dumps(offenders, ensure_ascii=False)


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_journeys_never_bypass_the_ui(spec):
    """旅程只能靠点击驱动：`command` 这类接口入口在旅程里出现就红（用户的要求 3）。"""
    offenders = [step for step in spec["steps"] if step.get("op") in journey.OFF_UI_OPS]
    assert not offenders, "旅程里出现了绕过界面的步骤：" + json.dumps(offenders, ensure_ascii=False)


def test_explicit_lib_must_be_a_real_library(tmp_path):
    """`--lib` 给了就只看它：指错了要当场报环境错，不许静默回落到别的库。

    2026-11-24 实测踩过：`--lib C:\\nope` 被 `accept_v0.resolve_resource_lib` 当成
    「这一跳不成立」继续往下找，落到 v1 主 clone，整条旅程照样绿。
    """
    with pytest.raises(journey.LibMissing) as caught:
        journey.resolve_lib(str(tmp_path / "nope"))
    assert "coverage.db" in str(caught.value)


def test_explicit_lib_is_used_when_it_has_the_marker(tmp_path):
    (tmp_path / "coverage.db").write_bytes(b"")
    assert journey.resolve_lib(str(tmp_path)) == tmp_path


# --------------------------------------------------------------------- 退出码口径


def _args(tmp_path, **over) -> "argparse.Namespace":
    import argparse

    base = dict(only="first_run", seed=None, lib=None, json=str(tmp_path / "j.json"),
                keep=False, headed=False, quiet=True, limit=0, all=False, teeth=False,
                list=False, scenario=None)
    base.update(over)
    return argparse.Namespace(**base)


def _fake_journey(**over):
    row = {"name": "first_run", "title": "", "ok": False, "steps": [], "findings": [],
           "clicks": 0, "seconds": 0.1, "budget": {}, "measured": 0, "skipped": 0,
           "shots": [], "seed": 42}
    row.update(over)
    return row


def test_env_reason_maps_to_exit_2(tmp_path, monkeypatch):
    """内核半路没了 = 环境红，退出 2；不能算成产品红。"""
    monkeypatch.setattr(journey, "run_journey",
                        lambda spec, args, stamp: _fake_journey(env_reason="内核进程已经退出"))
    assert journey.run_all(_args(tmp_path)) == 2


def test_product_failure_maps_to_exit_1(tmp_path, monkeypatch):
    monkeypatch.setattr(journey, "run_journey", lambda spec, args, stamp: _fake_journey())
    assert journey.run_all(_args(tmp_path)) == 1


def test_half_run_is_never_reported_as_green(tmp_path, monkeypatch):
    """`--limit` 跑一半：报告里 verdict=partial、ok=False，人不会把它当整条通过。"""
    monkeypatch.setattr(journey, "run_journey",
                        lambda spec, args, stamp: _fake_journey(ok=True))
    code = journey.run_all(_args(tmp_path, limit=10))
    saved = json.loads((tmp_path / "j.json").read_text(encoding="utf-8"))
    assert code == 0
    assert saved["partial"] is True and saved["ok"] is False
    assert saved["verdict"] == "partial"


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_every_text_key_exists_in_the_dom(spec):
    tests = _index_tests()
    missing = [step["test"] for step in spec["steps"]
               if step.get("op") == "expect_text" and step["test"] not in tests]
    assert not missing, "旅程里的读数键在 index.html 里不存在：" + "、".join(missing)


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_each_click_waits_for_something(spec):
    """点了就要验：要么自带 `until`，要么紧接着一步是断言。

    v1 的教训是「点了不验 = 少走一步」。允许拆成两步（点击 → `expect_snapshot`），
    但中间不许夹别的动作 —— 那样就说不清是哪一下生效的。
    """
    steps = spec["steps"]
    bare = []
    for index, step in enumerate(steps):
        if step.get("op") not in ("click", "click_chart", "press") or step.get("until"):
            continue
        nxt = steps[index + 1] if index + 1 < len(steps) else {}
        nxt_op = str(nxt.get("op", ""))
        # 手势可以有多点（波段尺要点两下）：中间那一下后面还是点击，允许；
        # 这一串的最后一下必须落在断言上。
        if nxt_op in ("click_chart", "click"):
            continue
        if not nxt_op.startswith("expect_"):
            bare.append(step)
    assert not bare, "这些点击后面没有断言：" + json.dumps(bare, ensure_ascii=False)


# ---------------------------------------------------------------- 空态旅程的「看不见库」

def test_a_no_lib_journey_blanks_every_resource_hop(tmp_path):
    """`lib: "none"` 的旅程必须把**四条探测跳全部掐断**，不能只清 `JJS_RESOURCE_LIB`。

    2026-11-30 收口 `--lane full` 实测：只清第二条时，机器上一旦有 `YF_RESOURCE_LIB`
    （`conftest.py` 会自动桥接，开发机也常这么设），`empty_state` 的提示行就不出现，
    第 2 步等 'shown' 20 s 超时、整条旅程红。判据钉的是那三跳的取值。
    """
    env = journey.no_lib_env(tmp_path)
    assert env["YF_RESOURCE_LIB"] == "", "第一跳没掐断：设了它的机器上空态旅程会看得见库"
    assert env["JJS_RESOURCE_LIB"] == "", "第二跳没掐断"
    assert env["JJS_DATA_ROOT"] == str(tmp_path), "第三跳（<数据根>\\resource_lib）没被挪走"
    assert not (tmp_path / "resource_lib").exists()


def test_a_lib_journey_keeps_the_inherited_environment():
    """要库的旅程不许被多塞环境变量（`JJS_DATA_ROOT` 会把门自己的数据根顶掉）。"""
    assert journey.load_specs(), "一条旅程都没有，这个判据就失去意义"
    assert all(spec.get("lib") != "none" for spec in journey.load_specs()
               if spec["name"] == "first_run")

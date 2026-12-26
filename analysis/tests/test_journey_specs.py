# -*- coding: utf-8 -*-
"""体验旅程的数据校验：**不起浏览器**，几毫秒把「写错控件编号」这类错误挡在跑之前。

为什么要有这个文件：第一次手写 `first_run.json` 时，`settle.stats` 当成了可变可见的
容器、`nav.home` 当成按钮的 id，两条都在真跑 12 秒后才炸。旅程是数据，数据就该有 schema；
控件编号的真源只有 `juejinshu/ui/index.html`（`docs/03` §6 的定稿名），这里直接对照它。

口径见 `docs/07-体验旅程.md`。
"""
from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path

import pytest

from analysis import journey, tablet_journey
from analysis.ux import probe as probe_mod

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


TARGET_OPS = ("click", "double_click", "repeat_click", "fill", "expect_visible", "expect_disabled",
              "right_click_menu", "commit_value")
POINT_TARGET_OPS = ("long_press", "touch_tap", "touch_press", "touch_move", "touch_drag")


def _valid_selector(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip()[0] in "#[."


def _target_problems(spec: dict, ids: set[str]) -> list[str]:
    problems: list[str] = []
    for index, step in enumerate(spec.get("steps") or (), 1):
        op = step.get("op")
        if op == "right_click_menu":
            item = step.get("item")
            if item not in ids and not _is_dynamic(str(item)):
                problems.append("第 %d 步 %s item=%r 不在 index.html" % (index, op, item))
        elif op in TARGET_OPS:
            if "selector" in step:
                if not _valid_selector(step.get("selector")):
                    problems.append("第 %d 步 %s selector=%r 无效（须以 # / [ / . 开头）"
                                    % (index, op, step.get("selector")))
                if "id" in step and step.get("id") not in ids and not _is_dynamic(str(step.get("id"))):
                    problems.append("第 %d 步 %s id=%r 不在 index.html" % (index, op, step.get("id")))
            else:
                ident = step.get("id")
                if ident not in ids and not _is_dynamic(str(ident)):
                    problems.append("第 %d 步 %s id=%r 不在 index.html" % (index, op, ident))
        elif op in POINT_TARGET_OPS:
            for suffix in ("", "1"):
                sel_key = "selector" + suffix
                id_key = "id" + suffix
                if sel_key in step and not _valid_selector(step.get(sel_key)):
                    problems.append("第 %d 步 %s %s=%r 无效（须以 # / [ / . 开头）"
                                    % (index, op, sel_key, step.get(sel_key)))
                if id_key in step:
                    ident = step.get(id_key)
                    if ident not in ids and not _is_dynamic(str(ident)):
                        problems.append("第 %d 步 %s %s=%r 不在 index.html"
                                        % (index, op, id_key, ident))
        until = step.get("until")
        if isinstance(until, dict) and "visible" in until:
            vis = until.get("visible")
            if not _valid_selector(vis) and vis not in ids and not _is_dynamic(str(vis)):
                problems.append("第 %d 步 until.visible=%r 不在 index.html" % (index, vis))
    return problems


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_every_click_id_exists_in_the_dom(spec):
    problems = _target_problems(spec, _index_ids())
    assert not problems, "旅程里的控件目标校验失败：" + "；".join(problems)


#: `eval` 只能是**读数**：这些形状说明它在替用户点按钮 / 发请求，等于绕过界面。
#: 规则写在结构里，别指望写 json 的人记得（`command` 那条空门被评审点名过）。
ACTION_TOKENS = (".click(", "dispatchEvent", ".submit(", "requestSubmit",
                 "JJS.send", "JSS.send", "fetch(", "XMLHttpRequest",
                 "JJS.draw.feedPoint", "JJS.setScreen", "JJS.draw.arm", "JJS.draw.finish")


def _eval_strings(step: dict) -> list[str]:
    out = []
    for key in ("js", "from_js", "to_js"):
        if isinstance(step.get(key), str):
            out.append(step[key])
    until = step.get("until")
    if isinstance(until, dict) and isinstance(until.get("eval"), str):
        out.append(until["eval"])
    return out


def _has_action_token(text: str, token: str) -> bool:
    if token.endswith("("):
        return token in text
    return bool(re.search(r"(?<![A-Za-z0-9_])" + re.escape(token) + r"(?![A-Za-z0-9_])", text))


def _eval_offenders(spec: dict) -> list[tuple[list[str], str]]:
    offenders = []
    for step in spec.get("steps") or ():
        for text in _eval_strings(step):
            bad = [token for token in ACTION_TOKENS if _has_action_token(text, token)]
            if bad:
                offenders.append((bad, text[:70]))
    return offenders


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_eval_only_reads_never_acts(spec):
    offenders = _eval_offenders(spec)
    assert not offenders, "eval 里出现了动作：" + json.dumps(offenders, ensure_ascii=False)


def _touch_pair_problems(spec: dict) -> list[str]:
    problems: list[str] = []
    pressed = False
    for index, step in enumerate(spec.get("steps") or (), 1):
        op = step.get("op")
        if op == "touch_press":
            if pressed:
                problems.append("第 %d 步 touch_press 时前一个 touch_press 尚未释放" % index)
            pressed = True
        elif op == "touch_move":
            if not pressed:
                problems.append("第 %d 步 touch_move 之前没有 touch_press" % index)
        elif op == "touch_release":
            if not pressed:
                problems.append("第 %d 步 touch_release 之前没有 touch_press" % index)
            pressed = False
    if pressed:
        problems.append("旅程结束时仍有未配对的 touch_press")
    return problems


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_touch_press_release_are_paired(spec):
    problems = _touch_pair_problems(spec)
    assert not problems, "触摸按下/松手配对错误：" + "；".join(problems)


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_journeys_never_bypass_the_ui(spec):
    """旅程只能靠点击驱动：`command` 这类接口入口在旅程里出现就红（用户的要求 3）。"""
    offenders = [step for step in spec["steps"] if step.get("op") in journey.OFF_UI_OPS]
    assert not offenders, "旅程里出现了绕过界面的步骤：" + json.dumps(offenders, ensure_ascii=False)


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_commit_value_only_targets_non_typable_inputs(spec):
    """`commit_value` 只能用于 `range`/`color` 等不可打字控件，可输入控件必须走 `fill`。"""
    html = (journey.ROOT / "juejinshu" / "ui" / "index.html").read_text(encoding="utf-8")
    input_types: dict[str, str] = {}
    for tag in re.findall(r"<input\b[^>]*>", html):
        m_id = re.search(r'data-id="([^"]+)"', tag)
        if not m_id:
            continue
        m_tp = re.search(r'type="([^"]+)"', tag)
        input_types[m_id.group(1)] = (m_tp.group(1) if m_tp else "text").lower()

    bad = []
    for step in spec["steps"]:
        if step.get("op") != "commit_value":
            continue
        ident = step.get("id")
        selector = str(step.get("selector") or "")
        if ident and ident in input_types and input_types[ident] not in ("range", "color"):
            bad.append({"step": step, "reason": "type=%s" % input_types[ident]})
        elif not ident and ("data-slot" in selector or "chart.indicator.params" in selector):
            bad.append({"step": step, "reason": "typable indicator parameter input"})
    assert not bad, "可打字输入框误用 commit_value：" + json.dumps(bad, ensure_ascii=False)


@pytest.mark.parametrize("spec", [s for s in SPECS if s.get("requires_touch")],
                         ids=[s["name"] for s in SPECS if s.get("requires_touch")])
def test_touch_journeys_use_only_touch_ui_actions(spec):
    bad = [step for step in spec["steps"]
           if step.get("op") in ("press", "double_click") or step.get("mouse")]
    assert not bad, "触控旅程不许出现键盘快捷键/双击/鼠标右键绕路：" + json.dumps(bad, ensure_ascii=False)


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
    missing = []
    for step in spec["steps"]:
        if step.get("op") == "expect_text" and step["test"] not in tests:
            missing.append(step["test"])
        until = step.get("until")
        if isinstance(until, dict) and "text" in until and until["text"] not in tests:
            missing.append(str(until["text"]))
    assert not missing, "旅程里的读数键在 index.html 里不存在：" + "、".join(missing)


@pytest.mark.parametrize("spec", SPECS, ids=[spec["name"] for spec in SPECS])
def test_each_click_waits_for_something(spec):
    """点了就要验：要么自带 `until`，要么紧接着一步是断言。

    v1 的教训是「点了不验 = 少走一步」。允许拆成两步（点击 → `expect_snapshot`），
    但中间不许夹别的动作 —— 那样就说不清是哪一下生效的。
    """
    steps = spec["steps"]
    bare = []
    checked = (
        "click", "double_click", "click_chart", "press",
        "touch_tap", "touch_drag", "touch_release", "long_press",
        "pinch", "repeat_click", "commit_value",
    )
    for index, step in enumerate(steps):
        if step.get("op") not in checked or step.get("until"):
            continue
        nxt = steps[index + 1] if index + 1 < len(steps) else {}
        nxt_op = str(nxt.get("op", ""))
        # 手势可以有多点（波段尺要点两下）：中间那一下后面还是点击，允许；
        # 这一串的最后一下必须落在断言上。
        if nxt_op in ("click_chart", "click", "touch_tap", "touch_press", "touch_drag"):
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


class _FakeApp:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.retries = 0
        self.boxes = {
            "#slider": {"x": 100.0, "y": 200.0, "width": 80.0, "height": 20.0},
            "train.start": {"x": 20.0, "y": 30.0, "width": 120.0, "height": 68.0},
            "[data-id='order.submit']": {"x": 300.0, "y": 400.0, "width": 104.0, "height": 68.0},
        }
        self.disabled_targets = {"#locked"}
        self.eval_results: dict[str, object] = {}
        self.hold_render = False
        self.touch_mode = False
        self.menu_visible = False

    def alive(self) -> bool:
        return True

    def exists(self, target: str) -> bool:
        return target in self.boxes or target in self.disabled_targets

    def visible(self, target: str) -> bool:
        if target == "chart.menu":
            return self.menu_visible
        return target in self.boxes

    def wait_until(self, cond, timeout: float = 1.0) -> bool:
        return bool(cond())

    def bounding_box(self, target: str) -> dict[str, float] | None:
        return self.boxes.get(target)

    def eval_js(self, expr: str):
        self.calls.append(("eval_js", expr))
        if "svg.chart-svg" in expr:
            return {"x": 50.0, "y": 100.0, "w": 1000.0, "h": 500.0}
        if "!!el.disabled" in expr:
            return any(t in expr for t in self.disabled_targets)
        if "holdRender(false)" in expr:
            self.hold_render = False
            return None
        for key, val in self.eval_results.items():
            if key in expr:
                return val
        return None

    def snapshot(self) -> dict:
        return {"phase": "training"}

    def click(self, target: str) -> None:
        self.calls.append(("click", target))
        if target == "menu.annotation":
            self.menu_visible = False

    def double_click(self, target: str) -> None:
        self.calls.append(("double_click", target))

    def right_click(self, target: str) -> None:
        self.calls.append(("right_click", target))
        self.menu_visible = True

    def touch_long_press(self, x: float, y: float, *, ms: int = 700) -> None:
        self.calls.append(("touch_long_press", x, y, ms))
        self.menu_visible = True

    def fill(self, target: str, value: str) -> None:
        self.calls.append(("fill", target, value))

    def commit_value(self, target: str, value: str) -> None:
        self.calls.append(("commit_value", target, value))

    def touch_tap_at(self, x: float, y: float) -> None:
        self.calls.append(("touch_tap_at", x, y))

    def touch_press(self, x: float, y: float) -> None:
        self.hold_render = True
        self.calls.append(("touch_press", x, y))

    def touch_move(self, x: float, y: float) -> None:
        self.calls.append(("touch_move", x, y))

    def touch_release(self) -> None:
        self.hold_render = False
        self.calls.append(("touch_release",))

    def touch_pinch(self, x: float, y: float, d0: float, d1: float) -> None:
        self.calls.append(("touch_pinch", x, y, d0, d1))

    def shot(self, name: str) -> str:
        return name + ".png"

    def diagnostics(self, where, *, shot: str = "failure") -> list:
        return []


def test_eval_guard_rejects_banned_tokens_in_from_js_and_to_js():
    for field in ("from_js", "to_js", "js"):
        for token in ("JJS.draw.feedPoint", "JJS.setScreen", "JJS.draw.arm",
                      "JJS.draw.finish", ".click(", "JJS.send", "fetch("):
            spec = {"steps": [{"op": "touch_drag", field: f"{token}(1)"}]}
            assert _eval_offenders(spec), f"{token} in {field} was not caught"
    assert not _eval_offenders({"steps": [{"op": "expect_eval", "js": "JJS.draw.armedTool()"}]})


def test_touch_pair_validator_catches_unbalanced_sequences():
    assert _touch_pair_problems({"steps": [{"op": "touch_press"}]})
    assert _touch_pair_problems({"steps": [{"op": "touch_move"}]})
    assert _touch_pair_problems({"steps": [{"op": "touch_release"}]})
    assert _touch_pair_problems({"steps": [{"op": "touch_press"}, {"op": "touch_press"}, {"op": "touch_release"}]})
    assert not _touch_pair_problems({"steps": [
        {"op": "touch_press"},
        {"op": "expect_eval", "js": "1"},
        {"op": "touch_move"},
        {"op": "touch_release"},
    ]})


def test_target_validator_checks_selectors_and_dynamic_ids():
    ids = _index_ids()
    assert _target_problems({"steps": [{"op": "click", "selector": ""}]}, ids)
    assert _target_problems({"steps": [{"op": "click", "selector": "div.bad"}]}, ids)
    assert _target_problems({"steps": [{"op": "commit_value", "id": "nope"}]}, ids)
    assert _target_problems({"steps": [{"op": "touch_tap", "selector": "bad"}]}, ids)
    assert not _target_problems({"steps": [
        {"op": "click", "selector": "[data-id='settings.field.show_float_pnl_pct']"},
        {"op": "commit_value", "selector": "#slider", "value": "10"},
        {"op": "touch_tap", "id": "train.start"},
    ]}, ids)


def test_run_step_touch_commit_and_selector_ops():
    app = _FakeApp()
    app.eval_results["[210, 320]"] = [210, 320]
    app.eval_results["[410, 360]"] = [410, 360]
    probes = probe_mod.Probes(app)
    ctx: dict = {"clicks": 0, "shots": []}

    journey.run_step(app, probes, {"op": "click", "selector": "[data-id='order.submit']"}, ctx)
    journey.run_step(app, probes, {"op": "double_click", "id": "train.start"}, ctx)
    app.touch_mode = True
    journey.run_step(app, probes, {"op": "right_click_menu", "item": "menu.annotation", "mouse": True}, ctx)
    assert ("double_click", "train.start") in app.calls
    assert ("right_click", "chart.canvas") in app.calls
    app.touch_mode = False
    journey.run_step(app, probes, {"op": "right_click_menu", "item": "menu.annotation", "touch": True}, ctx)
    assert any(c[0] == "touch_long_press" for c in app.calls)
    journey.run_step(app, probes, {"op": "expect_visible", "selector": "#slider"}, ctx)
    journey.run_step(app, probes, {"op": "expect_disabled", "selector": "#locked"}, ctx)
    app.eval_results['"#slider"'] = "range"
    journey.run_step(app, probes, {"op": "commit_value", "selector": "#slider", "value": "16"}, ctx)
    journey.run_step(app, probes, {"op": "touch_tap", "id": "train.start", "dx": 5, "dy": -4}, ctx)
    journey.run_step(app, probes, {"op": "touch_tap", "from_js": "[210, 320]"}, ctx)
    journey.run_step(app, probes, {"op": "touch_press", "from_js": "[210, 320]"}, ctx)
    assert ctx["touch_held"] is True
    journey.run_step(app, probes, {"op": "touch_move", "to_js": "[410, 360]", "steps": 2}, ctx)
    assert ctx["touch_pos"] == (410.0, 360.0)
    journey.run_step(app, probes, {"op": "touch_release"}, ctx)
    assert ctx["touch_held"] is False

    assert ("click", "[data-id='order.submit']") in app.calls
    assert ("commit_value", "#slider", "16") in app.calls
    assert ("touch_tap_at", 85.0, 60.0) in app.calls
    assert ("touch_tap_at", 210.0, 320.0) in app.calls
    assert ("touch_press", 210.0, 320.0) in app.calls
    assert ("touch_move", 310.0, 340.0) in app.calls
    assert ("touch_move", 410.0, 360.0) in app.calls
    assert ("touch_release",) in app.calls


def test_failure_releases_held_touch_in_journey_and_tablet_journey(tmp_path, monkeypatch):
    spec = {
        "name": "held_fail",
        "title": "held touch cleanup",
        "lib": "none",
        "steps": [
            {"op": "touch_press", "rx": 0.4, "ry": 0.4},
            {"op": "expect_eval", "js": "false", "equals": "true", "ms": 20},
        ],
    }
    app1 = _FakeApp()

    @contextlib.contextmanager
    def fake_uiapp(*args, **kwargs):
        yield app1

    monkeypatch.setattr(journey.uiapp, "App", fake_uiapp)
    monkeypatch.setattr(journey, "SHOT_DIR", tmp_path / "shots")
    res1 = journey.run_journey(spec, _args(tmp_path, lib=None), "t1")
    assert res1["ok"] is False
    assert app1.hold_render is False
    assert ("touch_release",) in app1.calls

    app2 = _FakeApp()

    @contextlib.contextmanager
    def fake_sim(lib, seed, keep):
        yield app2

    monkeypatch.setattr(tablet_journey, "_open_sim", fake_sim)
    monkeypatch.setattr(tablet_journey, "_sample", lambda app, allow: ({}, []))
    monkeypatch.setattr(journey, "SHOT_DIR", tmp_path / "tshots")
    res2 = tablet_journey.run_one(
        spec, mode="sim", lib=None, seed=42,
        args=_args(tmp_path, keep=False, embedded=False),
    )
    assert res2["ok"] is False
    assert app2.hold_render is False
    assert ("touch_release",) in app2.calls


def test_touch_move_resolves_ry1_selector1_and_dx1_uniformly():
    app = _FakeApp()
    app.boxes["#dest"] = {"x": 400.0, "y": 500.0, "width": 40.0, "height": 20.0}
    probes = journey.probe_mod.Probes(app)

    ctx1 = {"clicks": 0, "touch_held": True, "touch_pos": (100.0, 200.0)}
    journey.run_step(app, probes, {"op": "touch_move", "ry1": 0.5, "steps": 1}, ctx1)
    assert ctx1["touch_pos"] == (550.0, 350.0)

    ctx2 = {"clicks": 0, "touch_held": True, "touch_pos": (100.0, 200.0)}
    journey.run_step(app, probes, {"op": "touch_move", "selector1": "#dest", "steps": 1}, ctx2)
    assert ctx2["touch_pos"] == (420.0, 510.0)

    ctx3 = {"clicks": 0, "touch_held": True, "touch_pos": (100.0, 200.0)}
    journey.run_step(app, probes, {"op": "touch_move", "dx1": 15, "dy1": -25, "steps": 1}, ctx3)
    assert ctx3["touch_pos"] == (115.0, 175.0)


def test_pinch_noop_until_records_finding():
    app = _FakeApp()
    app.eval_results["pinch_ready"] = True
    probes = journey.probe_mod.Probes(app)
    ctx = {"clicks": 0}
    msg = journey.run_step(
        app,
        probes,
        {"op": "pinch", "rx": 0.5, "ry": 0.4, "d0": 120, "d1": 240,
         "until": {"eval": "pinch_ready"}},
        ctx,
    )
    assert "动作前条件已成立" in msg
    assert any(f.probe == "click.noop" for f in probes.findings)


def test_journey_commit_value_rejects_number_input():
    app = _FakeApp()
    app.boxes["order.qty"] = {"x": 100.0, "y": 200.0, "width": 80.0, "height": 20.0}
    app.eval_results['[data-id="order.qty"]'] = "number"
    probes = journey.probe_mod.Probes(app)
    with pytest.raises(journey.StepFail, match="commit_value"):
        journey.run_step(app, probes, {"op": "commit_value", "id": "order.qty", "value": "200"},
                         {"clicks": 0})


def test_tablet_journey_preserves_non_high_findings_detail(tmp_path, monkeypatch):
    spec = {
        "name": "noop_warn",
        "title": "preserve medium finding detail",
        "lib": "none",
        "steps": [
            {"op": "pinch", "rx": 0.5, "ry": 0.4, "d0": 120, "d1": 240,
             "until": {"eval": "pinch_ready"}},
        ],
    }
    app = _FakeApp()
    app.eval_results["pinch_ready"] = True

    @contextlib.contextmanager
    def fake_sim(lib, seed, keep):
        yield app

    monkeypatch.setattr(tablet_journey, "_open_sim", fake_sim)
    monkeypatch.setattr(tablet_journey, "_sample", lambda _a, _allow: ({}, []))
    monkeypatch.setattr(journey, "SHOT_DIR", tmp_path / "tshots")
    res = tablet_journey.run_one(
        spec, mode="sim", lib=None, seed=42,
        args=_args(tmp_path, keep=False, embedded=False),
    )
    assert res["ok"] is True
    assert res["findings"]["total"] == 1
    assert res["findings"]["high"] == []
    assert res["findings"]["items"][0]["probe"] == "click.noop"
    assert res["findings"]["items"][0]["severity"] == "medium"


def test_uiapp_wait_ui_phase_checks_browser_snapshot_phase_and_screen():
    seen: list[str] = []

    class _FakeApp:
        def wait_until(self, cond, timeout: float = 8.0) -> bool:
            return bool(cond())

        def eval_js(self, expr: str):
            seen.append(expr)
            return True

    fake = journey.uiapp.App.__new__(journey.uiapp.App)
    fake.wait_until = _FakeApp().wait_until
    fake.eval_js = _FakeApp().eval_js
    assert fake.wait_ui_phase("training", screen="live", timeout=3.0) is True
    assert "JJS.state.snap.phase === \"training\"" in seen[0]
    assert "document.body.dataset.screen === \"live\"" in seen[0]


def test_cdp_open_ws_passes_legacy_flag_when_supported(monkeypatch):
    cdp_mod = journey.uiapp.cdp

    captured: dict = {}

    def fake_connect(uri, *, max_size=None, open_timeout=None, legacy=None):
        captured["uri"] = uri
        captured["max_size"] = max_size
        captured["open_timeout"] = open_timeout
        captured["legacy"] = legacy
        return object()

    monkeypatch.setattr(cdp_mod, "_ws_connect", fake_connect)
    cdp_mod._open_ws("ws://127.0.0.1:9222/devtools/page/1", timeout=5.0)
    assert captured == {
        "uri": "ws://127.0.0.1:9222/devtools/page/1",
        "max_size": None,
        "open_timeout": 5.0,
        "legacy": True,
    }


def test_uiapp_kill_kernel_runs_taskkill_before_terminate_on_nt(monkeypatch):
    uiapp_mod = journey.uiapp

    order: list[str] = []

    class _FakeProc:
        pid = 4321

        def poll(self):
            return None

        def terminate(self):
            order.append("terminate")

        def wait(self, timeout=10):
            order.append("wait")
            return 0

        def kill(self):
            order.append("kill")

    def fake_run(argv, **kwargs):
        order.append("taskkill:" + " ".join(argv))
        return None

    monkeypatch.setattr(uiapp_mod.os, "name", "nt")
    monkeypatch.setattr(uiapp_mod.subprocess, "run", fake_run)
    fake = uiapp_mod.App.__new__(uiapp_mod.App)
    fake._proc = _FakeProc()
    fake.pid = 4321
    fake._kill_kernel()
    assert order[0] == "taskkill:taskkill /F /T /PID 4321"

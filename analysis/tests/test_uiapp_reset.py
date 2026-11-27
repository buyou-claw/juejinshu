# -*- coding: utf-8 -*-
"""`uiapp` 的会话复位与证据口（设计 3a-1：只给宿主长能力，`accept_v0` 一行不改）。

判据三条（`docs/05` §5）：

1. `reset_to_home()` 能从「实战屏 + 开着右键菜单」回到 `phase=idle` / `screen=home` /
   `pinned=null` —— 这三条是共享实例的入场券，缺一条下一条用例就被上一条污染；
2. `click_until()` 只重试「输入没送达」：谓词成真就一次收工，谓词永假就按 `tries` 收手，
   每一次尝试都留在 `last_action` 里；
3. `diagnostics(where)` 落出前四件（`docs/05` §6），且都落在传入的目录下。

这里断言的是**行为**（真点真看），不调 `_home_state()` 这种内部口。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-reset")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=30)
        yield instance


def _终态(app: uiapp.App) -> tuple[str | None, str | None, str | None]:
    """一次 eval 读屏幕与 pin，相位取内核真值（T5：分两次读会被重绘换掉）。"""
    dom = app.eval_js(
        "({screen: document.body.dataset.screen || null,"
        " pinned: (window.JJS && JJS.state && JJS.state.pinned === undefined)"
        "   ? null : (window.JJS.state.pinned)})")
    return app.snapshot().get("phase"), dom.get("screen"), dom.get("pinned")


def test_reset_to_home_from_a_live_session_with_the_menu_open(app):
    """实战屏 + 右键菜单开着 → 三条终态，且菜单真的收了。"""
    app.click("train.start")
    assert app.wait_until(lambda: app.snapshot().get("phase") == "training", timeout=40), \
        "开局后没进 training（phase=%r）" % app.snapshot().get("phase")
    # 相位先变、DOM 后到（4 Hz 重绘，T5）：右键之前要等画布真的在。盒子不稳由
    # `cdp.settle` 一份重试兜住 —— 这里不再自己写循环（同一处两份重试的下场是两边都摸）。
    shown = app.expect(lambda: app.visible("chart.canvas"), bool, timeout=15,
                       what="实战屏画出 chart.canvas")
    assert shown is True, "实战屏没画出来（chart.canvas 不可见），screen=%r" % app.eval_js(
        "document.body.dataset.screen")
    app.right_click("chart.canvas")
    assert app.wait_until(lambda: app.visible("chart.menu"), timeout=15), "右键没出图菜单"

    app.reset_to_home()

    assert _终态(app) == ("idle", "home", None), \
        "reset_to_home 后终态不对：%r" % (_终态(app),)
    assert not app.visible("chart.menu"), "图菜单还开着"


def test_click_until_stops_after_one_click_when_the_predicate_holds(app):
    """谓词一开始就成真：一次点击收工，不记重试。"""
    retries_before, actions_before = app.retries, len(app.last_action)

    assert app.click_until("nav.settings", lambda: True, tries=3, per=0.1) is True

    assert app.retries == retries_before, "谓词成真却记了重试"
    assert len(app.last_action) == actions_before + 1, "应该只点一下"
    assert app.last_action[-1]["id"] == "nav.settings"
    assert set(app.last_action[-1]) == {"verb", "id", "ts"}

    app.reset_to_home()
    assert _终态(app) == ("idle", "home", None)


def test_click_until_gives_up_after_tries_and_records_every_attempt(app):
    """谓词永假：点 `tries` 次、返回 False、`last_action` 里有 `tries` 条、重试记 `tries-1`。"""
    app.reset_to_home()
    retries_before, actions_before = app.retries, len(app.last_action)

    assert app.click_until("nav.settings", lambda: False, tries=3, per=0.05) is False

    attempts = [item for item in app.last_action[actions_before:] if item["id"] == "nav.settings"]
    assert len(attempts) == 3, "每次尝试都要留痕：%r" % (app.last_action[actions_before:],)
    assert app.retries == retries_before + 2, "重试次数该是「多试的那几次」"

    app.reset_to_home()


def test_diagnostics_writes_the_first_four_pieces(app, tmp_path):
    """四件都在传入目录下；`snapshot.json` 能解析、`state.sent` 是 JSON 数组。"""
    bundle = tmp_path / "bundle"

    written = app.diagnostics(bundle)

    names = {path.name for path in written}
    assert {"snapshot.json", "state.sent", "kernel.log.tail", "shot-failure.png"} <= names, \
        "诊断包缺件：%r" % sorted(names)
    assert all(path.parent == bundle for path in written), "有文件落到了目录外"

    snapshot = json.loads((bundle / "snapshot.json").read_text(encoding="utf-8"))
    assert "phase" in snapshot and snapshot["phase"] in ("idle", "training", "reviewing")
    assert isinstance(json.loads((bundle / "state.sent").read_text(encoding="utf-8")), list)
    assert (bundle / "shot-failure.png").stat().st_size > 0

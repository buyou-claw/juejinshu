# -*- coding: utf-8 -*-
"""票 13 · 工具窗门（真内核 + 真 headless Edge）：交易记录 / 交易日志 / 原版明细。

判据（票面 6）：
* 三个窗口都能打开、能关，开哪个由快照 `tools.open` 说了算（界面不自己记）；
* 06/07/09 还没交付时给空态：「暂无成交记录」/「暂无交易日志」，不编数据；
* 原版明细读 `<JJS_ROOT>/records/history.ini`（票 11 写、本票只读），
  11 列表格照 `docs/04` §7，窗里没有任何可编辑控件。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

SEED = 20260101
HISTORY_INI = """[System]
RecordNum=2
[JyData1]
JyDate=2026-11-21
StartDate=20130308
Startid=121
EndDate=20140624
FileName=jyRec1.ini
CSZJ=100000
YkNum=-594
Days=313
[JyData2]
JyDate=2026-11-20
StartDate=20240301
Startid=200
EndDate=20250131
FileName=jyRec2.ini
CSZJ=50000
YkNum=1200
Days=220
"""
ARCHIVE_COLUMNS = ["存档编号", "训练日期", "起止K线", "天数", "初始资金",
                   "结束资金", "盈亏", "月收益率", "年收益率", "本次总收益",
                   "当前状态"]


def visible(app: uiapp.App, data_id: str) -> bool:
    """看得见 = 没 hidden + 真占了地方（`position: fixed` 的元素 `offsetParent` 恒为 null）。"""
    return bool(app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
        "if (!el || el.hidden) return false;"
        "var r=el.getBoundingClientRect();return r.width>1 && r.height>1;})()" % data_id))


def pane_visible(app: uiapp.App, name: str) -> bool:
    return bool(app.eval_js(
        "(function(){var el=document.querySelector('.tools-pane[data-pane=\"%s\"]');"
        "return !!el && !el.hidden && el.offsetParent !== null;})()" % name))


def text_of(app: uiapp.App, test_key: str) -> str:
    value = app.eval_js(
        "(function(){var el=document.querySelector('[data-test=\"%s\"]');"
        "return el ? el.textContent : '';})()" % test_key)
    return "" if value is None else str(value).strip()


def open_tools(app: uiapp.App) -> None:
    """工具入口：顶部「工具」把窗打开（窗口本身的开合是壳的事，票 02）。"""
    assert app.wait_until(lambda: bool(app.eval_js(
        "!!(window.JJS && JJS.state && JJS.state.snap)")), timeout=20), "界面没起来（没有快照）"
    if not visible(app, "tools.window"):
        app.click("nav.tools")
    assert app.wait_until(lambda: visible(app, "tools.window"), timeout=6), "工具窗没打开"


@pytest.fixture(scope="module")
def app_root(tmp_path_factory):
    """一台真窗口 + 它的 `JJS_ROOT`（原版明细要用后者放 `records/history.ini`）。"""
    base = tmp_path_factory.mktemp("jjs-tools")
    root = base / "run"
    with uiapp.App(root=root, resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance, root


@requires_lib
def test_three_tool_windows_open_and_close_with_empty_states(app_root):
    """三个窗口逐个开合；空态文案就是票面要求的那两句（不编数据）。"""
    app, _root = app_root
    app.eval_js("JJS.state.pinned = null")
    cases = [("tools.trade_history", "trade_history", "暂无成交记录"),
             ("tools.journal", "journal", "暂无交易日志"),
             ("tools.orig_detail", "orig_detail", None)]
    for button_id, name, empty_text in cases:
        open_tools(app)
        app.click(button_id)
        assert app.wait_until(lambda: visible(app, "tools.window"), timeout=6), \
            button_id + " 没打开工具窗"
        assert app.wait_until(lambda: pane_visible(app, name), timeout=6), \
            button_id + " 没切到它那一页"
        assert app.eval_js(
            "document.querySelector('[data-id=\"%s\"]').getAttribute('aria-selected')"
            % button_id) == "true", button_id + " 没高亮"
        assert app.snapshot()["tools"]["open"] == name
        if empty_text:
            assert app.wait_until(lambda: text_of(app, button_id) == empty_text, timeout=6), \
                (button_id, text_of(app, button_id))

        app.click("tools.close")
        assert app.wait_until(lambda: not visible(app, "tools.window"), timeout=6), \
            button_id + " 关不掉"
        assert app.snapshot()["tools"]["open"] is None


@requires_lib
def test_orig_detail_shows_the_eleven_column_read_only_table(app_root):
    """原版明细：读 `records/history.ini` → 11 列只读表格（票 11 写、本票只读）。"""
    app, root = app_root
    target = Path(root) / "records" / "history.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(HISTORY_INI.replace("\n", "\r\n").encode("gbk"))

    open_tools(app)
    app.click("tools.orig_detail")
    assert app.wait_until(lambda: pane_visible(app, "orig_detail"), timeout=6)
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelectorAll('[data-role=\"orig_detail\"] tbody tr').length") == 2,
        timeout=8), "表格没读出来"

    headers = app.eval_js(
        "Array.from(document.querySelectorAll('[data-role=\"orig_detail\"] th'))"
        ".map(function(th){return th.textContent;})")
    assert headers == ARCHIVE_COLUMNS, headers
    first = app.eval_js(
        "Array.from(document.querySelectorAll('[data-role=\"orig_detail\"] tbody tr'))"
        ".map(function(tr){return Array.from(tr.children).map(function(td){"
        "return td.textContent;});})")
    assert first[0][0] == "B2" and first[0][9] == "2.40%", first[0]
    assert first[1][0] == "B1" and first[1][5] == "99406元", first[1]
    head = text_of(app, "tools.orig_detail.head")
    assert "只读" in head and "共 2 条" in head, head

    # 只读：窗里没有可编辑控件
    assert app.eval_js(
        "document.querySelectorAll('.tools-pane[data-pane=\"orig_detail\"] "
        "input, .tools-pane[data-pane=\"orig_detail\"] textarea, "
        ".tools-pane[data-pane=\"orig_detail\"] button').length") == 0, "原版明细里出现了可点/可编辑控件"
    # 空态文案这时候该收起来
    assert app.eval_js(
        "document.querySelector('[data-test=\"tools.orig_detail\"]').hidden") is True

    app.click("tools.close")
    assert app.wait_until(lambda: not visible(app, "tools.window"), timeout=6)


@requires_lib
def test_tools_window_data_comes_from_the_snapshot(app_root):
    """界面不自己造数据：三个窗口的数组就是 `tools` 分区的那三份。"""
    app, _root = app_root
    snap = app.snapshot()
    section = snap["tools"]
    for key in ("trade_history", "journal"):
        assert section[key] == [], (key, section[key])
    detail = section["orig_detail"]
    assert detail["readonly"] is True
    assert detail["columns"] == ARCHIVE_COLUMNS
    open_tools(app)
    app.click("tools.trade_history")
    assert app.wait_until(lambda: pane_visible(app, "trade_history"), timeout=6)
    assert json.dumps(app.snapshot()["tools"]["trade_history"]) == "[]"
    app.click("tools.close")
    assert app.wait_until(lambda: not visible(app, "tools.window"), timeout=6)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

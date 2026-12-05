# -*- coding: utf-8 -*-
"""票 09 · 结算屏（真内核 + 真 headless Edge + 真资源库）。

判据（票面 2/3/4/5，`docs/02` §5）：
* 「结束并结算」（Enter）→ 三选一确认框（`confirm.settle/abandon/continue`）；
* 选「结算」→ 屏切到结算屏，`settle.return` / 一行摘要 / 6 项指标 / 14 项展开
  全部与快照的 `settlement` 一致（界面不算口径，只加 `¥` 和 `%`）；
* 右卡买卖点列表按 `settlement.markers` 一行一条，空理由就是空；
* **点一行 → 屏切回实战屏，且 `session.index` 等于那一行的下标**（判据 5）；
* 底部三按钮：回看 K 线 → 实战屏；再来一局 → 回首页；导出 CSV → 落盘并把路径
  报在提示条里（票 10 接上之后；逐格格式在 `test_csv_*` 里钉）；0 笔成交走空态「无成交（0 笔）」。

需要真成交的几条（右卡列表、点行跳转）用 `order.submit` 造单：那条命令归票 07，
本票分支上没有时**明确跳过并说明缺什么**（不是静默通过）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from analysis import uiapp

from juejinshu.core import format as fmt

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

ROOT = Path(__file__).resolve().parents[2]
CSV_NOT_READY = "导出功能未就绪"


def money_text(value: float) -> str:
    """`docs/02` §9：金额 2 位小数、`¥` 由界面加（负数把符号放最前）。"""
    number = float(value)
    sign = "-" if number < 0 else ""
    return sign + "¥" + "{:,.2f}".format(abs(number))


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-settle")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


@pytest.fixture(scope="module")
def orders_ready(app):
    """票 07 的 `order.submit` 接上了没有（没接就跳过需要真成交的用例）。"""
    res = app.command("order.submit", {"side": "buy", "qty": 0, "price": 0})
    code = (res.get("error") or {}).get("code")
    if res.get("ok") is not True and code == "NOT_IMPLEMENTED":
        pytest.skip("需要票 07 的 order.submit（真成交）才能验结算屏的买卖点判据")
    return True


def _start(app: uiapp.App, span: int = 6) -> dict:
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=6)
    app.eval_js("JJS.state.pinned = null")
    res = app.command("train.start", {"cash": 100000, "span_days": span,
                                      "allow_short": True, "hide_date": True,
                                      "hide_name": True, "random_pick": True})
    assert res.get("ok") is True, res
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=8)
    return app.snapshot()


def _two_trades(app: uiapp.App) -> None:
    """造两笔成交（一开一平），让结算有东西可算。"""
    app.command("replay.next", {})
    price = app.snapshot()["session"]["bar"]["close"]
    assert app.command("order.submit", {"side": "buy", "qty": 1000,
                                        "price": price}).get("ok") is True
    app.command("replay.next", {})
    assert app.command("order.submit", {"side": "sell", "qty": 1000,
                                        "price": price}).get("ok") is True


def _finish_with_settle(app: uiapp.App) -> dict:
    """点「结束并结算」→ 三选一 → 结算；返回结算后的快照。"""
    app.click("session.finish")
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelector('[data-id=\"confirm.dialog\"]').hidden") is False,
        timeout=6), "按「结束并结算」没弹三选一"
    for cid in ("confirm.settle", "confirm.abandon", "confirm.continue"):
        assert app.eval_js(
            "document.querySelector('[data-id=\"%s\"]').offsetParent !== null" % cid), cid
    app.click("confirm.settle")
    assert app.wait_until(lambda: app.snapshot()["phase"] == "reviewing", timeout=8)
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "settle", timeout=8), \
        "结算后没切到结算屏"
    got = app.snapshot()
    assert got["settlement"] is not None
    return got


def _settle_through_the_ui(app: uiapp.App, span: int = 6) -> dict:
    _start(app, span)
    _two_trades(app)
    return _finish_with_settle(app)


# ---------------------------------------------------------------- 主数 / 摘要

@requires_lib
def test_finish_asks_first_then_settles_onto_the_settle_screen(app, orders_ready):
    payload = _settle_through_the_ui(app)["settlement"]
    assert payload["full"]["trades"] == 2
    assert payload["markers"], "结算屏要有买卖点"
    ret = payload["summary"]["return_pct"]
    assert app.text("settle.return") == "{}{:.2f}%".format("+" if ret > 0 else "", ret)
    summary_text = app.text("settle.summary")
    assert "跨度" in summary_text and "持仓" in summary_text
    assert "{} 笔".format(payload["summary"]["trades"]) in summary_text


@requires_lib
def test_six_metrics_match_the_snapshot(app, orders_ready):
    summary = _settle_through_the_ui(app)["settlement"]["summary"]
    shown = {
        "win": app.eval_js("document.getElementById('settle-win').textContent"),
        "pf": app.eval_js("document.getElementById('settle-pf').textContent"),
        "dd": app.eval_js("document.getElementById('settle-dd').textContent"),
        "trades": app.eval_js("document.getElementById('settle-trades').textContent"),
        "dur": app.eval_js("document.getElementById('settle-dur').textContent"),
        "flat": app.eval_js("document.getElementById('settle-flat').textContent"),
    }
    assert shown["win"] == "{:.2f}%".format(summary["win_rate"])
    assert shown["pf"] == "{:.3f}".format(summary["profit_factor"])
    assert shown["dd"] == "-{:.2f}%".format(abs(summary["max_drawdown"]))
    assert shown["trades"] == str(summary["trades"])
    assert shown["dur"] == "{} 天".format(summary["duration_days"])
    assert shown["flat"] == str(summary["flat_days"])


@requires_lib
def test_fourteen_rows_expand_and_match_the_snapshot(app, orders_ready):
    full = _settle_through_the_ui(app)["settlement"]["full"]
    assert app.eval_js(
        "document.querySelector('[data-id=\"settle.stats.toggle\"]').getAttribute"
        "('aria-expanded')") == "false", "14 项默认收起"
    app.click("settle.stats.toggle")
    assert app.wait_until(
        lambda: app.eval_js("document.getElementById('settle-full').hidden") is False,
        timeout=6), "点「完整统计（14 项）」没展开"
    rows = app.eval_js(
        "Array.from(document.querySelectorAll('#settle-full .fs-row')).map(function (row) {"
        " return [row.querySelector('span').textContent,"
        "         row.querySelector('b').textContent]; })")
    assert len(rows) == 14
    labels = [row[0] for row in rows]
    assert labels[0] == "资金余额" and labels[-1] == "训练历时"
    assert labels[5] == "收益率" and labels[10] == "胜率" and labels[12] == "平均盈亏"
    values = dict(rows)
    assert values["资金余额"] == money_text(full["cash"])
    assert values["持仓市值"] == money_text(full["market_value"])
    assert values["总资产"] == money_text(full["equity"])
    assert values["帐户盈亏"] == money_text(full["account_pnl"])
    assert values["收益率"] == "{:.2f}%".format(full["return_pct"])
    assert values["胜率"] == "{:.2f}%".format(full["win_rate"])
    assert values["最大回撤"] == "{:.2f}%".format(full["max_drawdown"])
    assert values["交易次数"] == str(full["trades"])
    assert values["训练历时"] == "{} 天".format(full["duration_days"])
    assert values["平均盈亏"] == money_text(full["avg_pnl"])


# ---------------------------------------------------------------- 右卡 / 跳转

@requires_lib
def test_trade_list_shows_every_marker_and_keeps_empty_reason_empty(app, orders_ready):
    markers = _settle_through_the_ui(app)["settlement"]["markers"]
    rows = app.eval_js(
        "Array.from(document.querySelectorAll('#trade-list .trade-row')).map(function (r) {"
        " return {seq: r.getAttribute('data-seq'),"
        "         cells: Array.from(r.querySelectorAll('span')).map(function (s) {"
        "           return s.textContent; })}; })")
    assert len(rows) == len(markers)
    assert [row["seq"] for row in rows] == [str(m["seq"]) for m in markers]
    for row, marker in zip(rows, markers):
        assert row["cells"][1] == marker["action"]
        assert row["cells"][3] == marker["reason"], "理由列要照原样（空就是空串）"
        if marker["action"] in ("买开仓", "卖开仓"):
            assert row["cells"][4] == "", "开仓行的收益率留空（v1 CSV 同口径）"
        else:
            assert row["cells"][4] == "{}{:.2f}%".format(
                "+" if marker["return_pct"] > 0 else "", marker["return_pct"])


@requires_lib
def test_clicking_a_row_jumps_to_that_candle_on_the_live_screen(app, orders_ready):
    """判据 5：点一行 → 屏切到实战屏，且 `session.index` 等于那一行的下标。"""
    markers = _settle_through_the_ui(app)["settlement"]["markers"]
    target = markers[0]
    assert target["index"] >= 1, "第一笔成交至少要推进过一根，才看得出定位"

    app.eval_js(
        "(function () { var rows = document.querySelectorAll('#trade-list .trade-row');"
        " for (var i = 0; i < rows.length; i++) {"
        "   if (rows[i].getAttribute('data-seq') === '%s') { rows[i].click(); return; }"
        " } })()" % target["seq"])

    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=8), \
        "点一行没切回实战屏"
    assert app.wait_until(
        lambda: app.snapshot()["session"]["index"] == target["index"], timeout=8), \
        "游标没定位到那一根（{} != {}）".format(
            app.snapshot()["session"]["index"], target["index"])
    bar = app.snapshot()["session"]["bar"]
    # 状态条价格照 `core/format.py` 取位（票 08：<1 元三位）
    assert app.text("status.price") == str(bar.get("text", {}).get("close")
                                           or fmt.price_text(bar["close"]))


# ---------------------------------------------------------------- 底部三按钮

@requires_lib
def test_replay_button_goes_back_to_the_live_screen(app, orders_ready):
    _settle_through_the_ui(app)
    app.click("settle.replay")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=8), \
        "「回看 K 线」没回实战屏"
    assert app.snapshot()["phase"] == "reviewing", "回看不该把这一局变成训练中"


@requires_lib
def test_csv_button_exports_and_reports_the_path(app, orders_ready):
    """票 10 接上之后：点「导出 CSV」真的落盘，路径进 `settlement.csv_path` 与提示条。

    （这里原来断言的是「导出功能未就绪」的桩期行为；桩拆掉就换断言 —— 先例见
    `test_domain_stubs.py`。内容层面的逐格格式在 `test_csv_*` 里钉。）
    """
    _settle_through_the_ui(app)
    app.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden = true")
    app.click("settle.csv")
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelector('[data-id=\"app.toast\"]').hidden") is False,
        timeout=6), "点导出 CSV 没有任何反应"
    path = app.snapshot()["settlement"]["csv_path"]
    assert path and Path(path).is_file(), "导出的文件要真的在盘上"
    assert app.text("toast.text") == "已导出：" + path


@requires_lib
def test_again_button_returns_home(app, orders_ready):
    _settle_through_the_ui(app)
    app.click("settle.again")
    assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=8)
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=8), \
        "「再来一局」要回首页（参数在开局面板上，点「开始训练」才真开）"


# ---------------------------------------------------------------- 空态

@requires_lib
def test_settle_screen_empty_state_without_trades(app):
    """一局一笔没做：结算屏走空态「无成交（0 笔）」（`docs/03` §11）。"""
    _start(app, span=3)
    _finish_with_settle(app)
    empty = app.eval_js(
        "(function () { var el = document.querySelector('#trade-list .state-slot');"
        " var node = el && el.querySelector('[data-id=\"state.empty\"]');"
        " return node ? [node.hidden, node.textContent] : null; })()")
    assert empty is not None and empty[0] is False, "0 笔成交时该显示结算空态"
    assert "无成交（0 笔）" in empty[1]


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

# -*- coding: utf-8 -*-
"""票 08 · 真窗口：浮盈那一行显示「金额 (比例)」，设置里关掉就只剩金额。

判据（票面）：

* 持仓时那一行是 `+1,280.00 (+2.35%)`（金额两位、比例两位带符号、括号里带 `%`）；
* 空仓只显示 `—`（不显示 0 / 0%）；
* 设置里「显示浮盈比例」默认开；关掉就只显示金额，**内核那一份比例还在**
  （关的是显示，不是计算 —— 再打开立刻又出现，不需要重新下单）。

界面与内核的分工：比例是内核算的（`account.float_pnl_pct`，票 08 的 `live.py`），
界面只负责按单位摆上去（`docs/03` §7：百分比 2 位、`%` 由界面加）。所以这里的期望值
**从快照的数当场复算**（`docs` 的口径），再与 DOM 上的那一行比。

本文件是 ui 层（起真内核 + headless Edge）：要开一局真训练，所以需要行情资源库，
没有库的机器上 `requires_lib` 会跳过并在报告里写明原因。
"""
from __future__ import annotations

import re
import sys

import pytest

from analysis import uiapp
from v1_golden import requires_lib

pytestmark = pytest.mark.ui

#: 金额＋比例的定稿样式：`+¥1,280.00 (+2.35%)`（符号在前、千分位、两位小数）
WITH_PCT = re.compile(r"^([+-])¥([\d,]+\.\d{2}) \(([+-]?\d+\.\d{2})%\)$")
#: 关掉开关后只剩金额：`+¥1,280.00`
MONEY_ONLY = re.compile(r"^([+-])¥([\d,]+\.\d{2})$")

ROW = "stats.float_pnl"
TOGGLE = "settings.field.show_float_pnl_pct"


def _row(app: uiapp.App) -> str:
    """读那一行的文本。

    走 `eval_js` 而不是 `app.text`：点完开关的下一拍（<50 ms）读 DOM 会被 `docs/05` §6 的
    「读早了」守卫记一笔并判红；这里等的是界面自己重画，用不着再叠一层告警。
    """
    return str(app.eval_js(
        "((document.querySelector('[data-test=\"%s\"]') || {}).textContent || '').trim()" % ROW))


def _cmd(app: uiapp.App, cmd: str, args: dict) -> dict:
    data = app.command(cmd, args)
    assert data.get("ok") is True, "%s 失败：%r" % (cmd, data)
    return data


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def _expected(acc: dict, price: float) -> tuple[float, float]:
    """按口径当场复算：浮盈 = 两条腿各自的 (现价−成本)×股数；比例 = 浮盈 ÷ 持仓总市值。"""
    long_qty = int(acc["long"]["qty"])
    short_qty = int(acc["short"]["qty"])
    pnl = (long_qty * (price - float(acc["long"]["cost"]))
           + short_qty * (float(acc["short"]["cost"]) - price))
    total_value = long_qty * price + short_qty * price
    return pnl, pnl / total_value * 100.0 if total_value else 0.0


def _open_settings(app: uiapp.App) -> None:
    app.click("nav.settings")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "settings",
        timeout=15), "设置屏没打开（screen=%r）" % app.eval_js("document.body.dataset.screen")
    app.click("settings.tab.training")
    assert app.wait_until(
        lambda: app.eval_js(
            "(function(){var el=document.querySelector('[data-pane=\"training\"]');"
            "return !!(el && el.hidden === false);})()"), timeout=10), "训练段没展开"


def _pending_toggle(app: uiapp.App) -> dict:
    return app.eval_js(
        "(function(){var el=document.querySelector('[data-id=\"%s\"]');"
        "return el ? {text: el.textContent.trim(), pressed: el.getAttribute('aria-pressed')} : null;})()"
        % TOGGLE)


def _agrees(app: uiapp.App, want_pct: bool) -> bool:
    """DOM 那一行与**当前快照**当场复算的结果是否一致（两边在同一个谓词里读）。

    界面 4 Hz 轮询，断言里分两次读（先读快照、再读 DOM）会读到隔一帧的两个世界：
    2026-12-03 第一次跑这条就是「金额 118.79 vs 99.79」——差的是一个交易日。
    """
    snap = app.snapshot()
    acc = snap.get("account") or {}
    bar = (snap.get("session") or {}).get("bar") or {}
    pnl, pct = _expected(acc, float(bar.get("close") or 0.0))
    match = (WITH_PCT if want_pct else MONEY_ONLY).match(_row(app))
    if not match:
        return False
    if abs(_num(match.group(2)) - abs(pnl)) > 0.01:
        return False
    if not want_pct:
        return True
    return (abs(float(match.group(3)) - pct) <= 0.01
            and match.group(1) == ("+" if pnl >= 0 else "-"))


@requires_lib
def test_stats_row_shows_the_pct_and_the_setting_hides_it(tmp_path):
    """一局有多空两腿：先验「金额 (比例)」，再验关掉后只剩金额、再打开又回来。"""
    with uiapp.App(root=tmp_path / "run") as app:
        app.wait_for("train.start", timeout=20)
        # 空仓：只显示「—」（不是 0，也不是 0%）
        assert _row(app) == "—", "空仓那一行应该是「—」：%r" % _row(app)

        _cmd(app, "train.start", {
            "cash": 1_000_000, "span_days": 313, "allow_short": True, "allow_t0": True,
            "price_limit": False,
            "hide_date": True, "hide_name": True, "random_pick": True,
        })
        assert app.wait_until(lambda: app.snapshot()["phase"] == "training", timeout=20), \
            "开局没进训练相位"

        # 多空同时持仓（同一价位建仓），再推三根让现价动起来 —— 比例才不是 0
        _cmd(app, "order.submit", {"side": "buy", "qty": 200})
        _cmd(app, "order.submit", {"side": "short", "qty": 100})
        _cmd(app, "replay.next", {})
        _cmd(app, "replay.next", {})
        _cmd(app, "replay.next", {})
        assert app.wait_until(
            lambda: int(app.snapshot()["account"]["long"]["qty"]) == 200
            and int(app.snapshot()["account"]["short"]["qty"]) == 100, timeout=10), \
            "两腿没同时建起来"

        acc = app.snapshot()["account"]
        assert isinstance(acc["float_pnl_pct"], (int, float)), "内核没给浮盈比例"
        assert app.wait_until(lambda: _agrees(app, True), timeout=10), \
            "浮动盈亏那一行不是「金额 (比例)」或与快照对不上：%r" % _row(app)

        # 设置里默认开；关掉 → 只剩金额（内核那份比例不变）
        _open_settings(app)
        state = _pending_toggle(app)
        assert state is not None, "设置里没有「显示浮盈比例」这一项"
        assert state["text"] == "开" and state["pressed"] == "true", "默认应该是开：%r" % state
        before = app.snapshot()["account"]["float_pnl_pct"]

        app.click(TOGGLE)
        assert app.wait_until(lambda: _agrees(app, False), timeout=10), \
            "关掉开关后那一行应该只剩金额：%r" % _row(app)
        assert not WITH_PCT.match(_row(app)), "关掉开关后还有百分比：%r" % _row(app)
        assert app.snapshot()["account"]["float_pnl_pct"] == pytest.approx(before), \
            "开关不该动内核算出来的比例"
        assert _pending_toggle(app)["text"] == "关"
        assert app.eval_js("localStorage.getItem('jjs.show_pnl_pct')") == "0", \
            "开关没记住（刷新会回到默认）"

        # 再点回来：比例立刻回来（不用重新下单、不用等新的一帧快照）
        app.click(TOGGLE)
        assert app.wait_until(lambda: _agrees(app, True), timeout=10), \
            "再打开后比例没回来：%r" % _row(app)
        assert _pending_toggle(app)["text"] == "开"


@requires_lib
def test_finish_flat_shows_the_dash_again(tmp_path):
    """平掉两条腿之后回到「—」（不是最后一笔的比例留在屏幕上）。"""
    with uiapp.App(root=tmp_path / "run") as app:
        app.wait_for("train.start", timeout=20)
        _cmd(app, "train.start", {
            "cash": 1_000_000, "span_days": 313, "allow_short": True, "allow_t0": True,
            "price_limit": False,
            "hide_date": True, "hide_name": True, "random_pick": True,
        })
        assert app.wait_until(lambda: app.snapshot()["phase"] == "training", timeout=20)

        _cmd(app, "order.submit", {"side": "buy", "qty": 200})
        _cmd(app, "order.submit", {"side": "short", "qty": 100})
        _cmd(app, "replay.next", {})
        _cmd(app, "replay.next", {})
        _cmd(app, "replay.next", {})
        assert app.wait_until(lambda: WITH_PCT.match(_row(app)) is not None, timeout=10)

        _cmd(app, "order.submit", {"side": "sell", "qty": 200})
        _cmd(app, "order.submit", {"side": "cover", "qty": 100})
        assert app.wait_until(
            lambda: int(app.snapshot()["account"]["long"]["qty"]) == 0
            and int(app.snapshot()["account"]["short"]["qty"]) == 0, timeout=10), "没平干净"
        assert app.wait_until(lambda: _row(app) == "—", timeout=10), \
            "平仓后那一行应该回到「—」：%r" % _row(app)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))


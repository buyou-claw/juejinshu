# -*- coding: utf-8 -*-
"""票 20 · 下单框的**界面路径**与**内核命令路径**必须给出同一结果。

判据（票面第 2 条「修完加一条用例钉住这个一致性」）：

1. 同一根 K 上，点 `order.short` → 填 200 → 提交（真点击/真键盘）与
   `order.open` + `order.submit`（内核命令，等价 `bridge.dispatch`）成交出**同方向、
   同价、同量**的两笔 —— 界面路径不许因为「框里的价/量/状态」另说一套；
2. 真跌停那根（−5.00%，当期名 ST 的 5% 档）两条路径**都**被拒（框留着、账不动）：
   修的是「历史那天不是 5% 档」这一种误杀，不是把涨跌停关掉。

夹具 `seed20_lib` 把三根 K 的形状与窗口起点都定死（20.00 → 19.00 → 17.86），
所以这两条判据不依赖真库、不依赖随机。
"""
from __future__ import annotations

import pytest

from analysis import uiapp

import seed20_lib as fx

pytestmark = pytest.mark.ui

START_ARGS = {
    "cash": fx.INITIAL_CASH,
    "span_days": 313,
    "allow_short": True,
    "hide_date": True,
    "hide_name": True,
    "random_pick": True,
    "price_limit": True,
}


def _js(app: uiapp.App, script: str):
    return app.eval_js(script)


def _dialog_visible(app: uiapp.App) -> bool:
    return bool(_js(app, "(() => { const d = document.querySelector("
                         "'[data-id=\"order.dialog\"]'); return !!d && !d.hidden; })()"))


def _error_text(app: uiapp.App) -> str:
    return str(_js(app, "(() => { const el = document.querySelector("
                        "'[data-test=\"order.error\"]');"
                        " return el ? el.textContent.trim() : ''; })()") or "")


def _trades(app: uiapp.App) -> list[dict]:
    return list(app.snapshot().get("trades") or [])


def _index(app: uiapp.App) -> int:
    return int(app.snapshot()["session"]["index"])


def _ready(app: uiapp.App, timeout: float = 60.0) -> None:
    assert app.wait_until(
        lambda: _js(app, "(() => { const b = document.querySelector("
                         "'[data-id=\"train.start\"]');"
                         " const d = document.querySelector('[data-test=\"data.summary\"]');"
                         " return !!b && !!d && b.disabled === false"
                         " && (d.textContent || '').indexOf('资源库就绪') >= 0; })()"),
        timeout=timeout), "首页没就绪"


def _start(app: uiapp.App) -> None:
    """开一局（夹具只有一只票；窗口起点由 `blind.pick` 的放宽分支定死为 122）。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", 15)
    app.command("train.start", dict(START_ARGS))
    assert app.wait_until(lambda: app.snapshot()["phase"] == "training", 30), "没进 training"
    assert app.wait_until(lambda: _js(app, "document.body.dataset.screen") == "live", 30), \
        "没到实战屏"


def _advance(app: uiapp.App, want: int) -> None:
    while _index(app) < want:
        app.command("replay.next")
    assert app.wait_until(lambda: _index(app) == want, 15), \
        "游标没到第 %d 根（实际 %d）" % (want, _index(app))


def _submit_via_dialog(app: uiapp.App, side: str, qty: int) -> None:
    """界面路径：点操作条 → 填数量 → 点提交（真点击/真键盘）。"""
    app.click(side)
    assert app.wait_until(lambda: _dialog_visible(app), 15), "%s：下单框没弹出来" % side
    app.fill("order.qty", str(qty))
    app.click("order.submit")
    assert app.wait_until(lambda: not _dialog_visible(app), 15), \
        "%s：提交后框没关（order.error=%r）" % (side, _error_text(app))


def test_dialog_and_kernel_paths_fill_the_same_trade(tmp_path):
    lib = fx.build(tmp_path / "lib")
    # `conftest` 会把真库桥到 `YF_RESOURCE_LIB`（v1 旧名字，探测顺序**在** `JJS_RESOURCE_LIB`
    # 前面）；这里显式摘掉，否则夹具库被真库盖掉（实测成交价 23.12 而不是夹具的 17.86）
    with uiapp.App(root=tmp_path / "run", resource_lib=lib, seed=1,
                   window_size=(1440, 900), timeout=90.0,
                   env={"YF_RESOURCE_LIB": "", "JJS_PACK": ""}) as app:
        app.wait_for("train.start", timeout=30)
        _ready(app)
        _start(app)
        _advance(app, 2)                    # 窗口第 3 根：19.00 → 17.86（历史那天的 −6%）

        # ① 界面路径
        _submit_via_dialog(app, "order.short", 200)
        assert app.wait_until(lambda: len(_trades(app)) == 1, 15), "界面路径没成交"

        # ② 内核命令路径（等价 `bridge.dispatch`：order.open + order.submit）
        app.command("order.open", {"side": "short"})
        assert app.wait_until(lambda: _dialog_visible(app), 15), "内核路径：下单框没弹出来"
        app.command("order.submit", {"side": "short", "qty": 200})
        assert app.wait_until(lambda: len(_trades(app)) == 2, 15), "内核路径没成交"
        assert app.wait_until(lambda: not _dialog_visible(app), 15), "内核路径：框没关"

        trades = _trades(app)
        assert [trade["action"] for trade in trades] == ["卖开仓", "卖开仓"]
        assert trades[0]["price"] == pytest.approx(fx.HISTORY_CLOSE)
        assert trades[1]["price"] == pytest.approx(fx.HISTORY_CLOSE)
        assert trades[0]["qty"] == trades[1]["qty"] == 200
        assert trades[0]["price"] == trades[1]["price"], \
            "界面路径与内核路径的成交价不一致：%r vs %r" % (
                trades[0]["price"], trades[1]["price"])


def test_real_st_limit_down_is_still_rejected_by_both_paths(tmp_path):
    lib = fx.build(tmp_path / "lib")
    with uiapp.App(root=tmp_path / "run", resource_lib=lib, seed=1,
                   window_size=(1440, 900), timeout=90.0,
                   env={"YF_RESOURCE_LIB": "", "JJS_PACK": ""}) as app:
        app.wait_for("train.start", timeout=30)
        _ready(app)
        _start(app)
        _advance(app, 1)                    # 窗口第 2 根：20.00 → 19.00（真跌停 −5.00%）

        # 界面路径：提交被拒 → 框留着、框里写原因、账不动
        app.click("order.short")
        assert app.wait_until(lambda: _dialog_visible(app), 15), "下单框没弹出来"
        app.fill("order.qty", "200")
        app.click("order.submit")
        assert app.wait_until(lambda: "跌停" in _error_text(app), 15), \
            "界面路径：期望框里说「跌停」，实际 %r" % _error_text(app)
        assert _dialog_visible(app), "被拒的那一单不该把框关掉"
        assert _trades(app) == [], "被拒的那一单不该产生成交"
        app.click("order.cancel")
        assert app.wait_until(lambda: not _dialog_visible(app), 15)

        # 内核命令路径：同一根、同一价，同样被拒（框开着、账不动、错误码带「跌停」）
        opened = app.command("order.open", {"side": "short"})
        assert opened.get("ok") is True, opened
        assert app.wait_until(lambda: _dialog_visible(app), 15)
        refused = app.command("order.submit", {"side": "short", "qty": 200})
        assert refused.get("ok") is False, refused
        assert "跌停" in str((refused.get("error") or {}).get("text")), refused
        assert _trades(app) == []
        app.command("order.cancel")
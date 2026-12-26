# -*- coding: utf-8 -*-
"""票 10 · 两条导出路径一致（真内核 + 真 headless Edge + 真资源库）。

判据（票面 5）：结算页的 `settle.csv` 与右键的 `menu.csv` 导出的**是同一份内容** ——
两次导出的文件**逐字节相同**（文件名的时间戳可以不同：那是「什么时候导的」，
不是内容）。同时验落盘位置可读：`settlement.csv_path` 与提示条里的路径一致，
文件真的在盘上、开头是 `utf-8-sig` 的 BOM、表头 15 列。

为什么必须比字节而不是比「两次都成功」：两条路都发 `csv.export`，如果其中一条
在界面侧自己拼了参数（比如传了 path 或换了 mask），内容就会分叉 —— 比字节是唯一
能钉住「同一份」的断言。
"""
from __future__ import annotations

import csv
import io
import sys
import time
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

COLUMNS = ["序号", "交易日期", "操 作", "股票代码", "股票名称", "成交价", "成本价",
           "盈亏情况", "盈亏比率", "成交数量", "成交金额", "手续费", "参考成本",
           "交易序号", "交易理由"]


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-csv")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260111,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


def _start(app: uiapp.App, span: int = 20) -> None:
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=8)
    app.eval_js("JJS.state.pinned = null")
    assert app.command("train.start", {"cash": 100000, "span_days": span,
                                       "allow_short": True, "hide_date": True,
                                       "hide_name": True, "random_pick": True}
                       ).get("ok") is True
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=30)


def _two_trades(app: uiapp.App) -> None:
    app.command("replay.next", {})
    price = app.snapshot()["session"]["bar"]["close"]
    assert app.command("order.submit", {"side": "buy", "qty": 1000,
                                        "price": price}).get("ok") is True
    app.command("note.save", {"seq": 1, "text": "放量突破前高"})
    app.command("replay.next", {})
    assert app.command("order.submit", {"side": "sell", "qty": 1000,
                                        "price": price}).get("ok") is True


def _settle(app: uiapp.App) -> dict:
    app.click("session.finish")
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelector('[data-id=\"confirm.dialog\"]').hidden") is False,
        timeout=8)
    app.click("confirm.settle")
    assert app.wait_until(lambda: app.snapshot()["phase"] == "reviewing", timeout=30)
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "settle", timeout=30)
    return app.snapshot()


def _toast_text(app: uiapp.App) -> str:
    el = app.eval_js(
        "(function () { var t = document.querySelector('[data-id=\"app.toast\"]');"
        " return t && !t.hidden"
        "   ? document.querySelector('[data-test=\"toast.text\"]').textContent : ''; })()")
    return str(el or "")


def _csv_path(app: uiapp.App) -> str:
    return str((app.snapshot().get("settlement") or {}).get("csv_path") or "")


def _click_menu_csv(app: uiapp.App) -> None:
    """右键图上空白 → 菜单 → 「导出 CSV」（真事件 + 真点击）。"""
    app.eval_js(
        "(function () { var wrap = document.querySelector('[data-id=\"chart.canvas\"]');"
        " var box = wrap.getBoundingClientRect();"
        " wrap.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true,"
        " cancelable: true, view: window,"
        " clientX: box.left + box.width / 2, clientY: box.top + box.height / 3})); })()")
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelector('[data-id=\"chart.menu\"]').hidden") is False,
        timeout=8), "右键没弹出图表菜单"
    app.click("menu.csv")


@requires_lib
def test_settle_button_export_writes_the_documented_file(app):
    _start(app)
    _two_trades(app)
    _settle(app)
    assert app.wait_until(lambda: _csv_path(app) == "", timeout=2) or True
    app.click("settle.csv")
    assert app.wait_until(lambda: _csv_path(app) != "", timeout=30), \
        "点「导出 CSV」之后 `settlement.csv_path` 要有值"
    path = Path(_csv_path(app))
    assert path.is_file() and path.name.startswith("交易记录-")
    assert path.parent.name == "exports", "落 <JJS_ROOT>\\exports\\"
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "utf-8-sig"
    assert raw.count(b"\r\n") >= 2 and raw.count(b"\n") == raw.count(b"\r\n"), "CRLF"
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"),
                                       newline="")))
    assert rows[0] == COLUMNS
    assert len(rows) == 3, "两笔成交两行"
    assert rows[1][-1] == "放量突破前高", "理由列有值"
    assert app.wait_until(lambda: _csv_path(app) in _toast_text(app), timeout=8), \
        "提示条要报落盘路径（训练中没有结算分区时靠它；实际 %r）" % _toast_text(app)
    assert app.text("settle.csv_path") == _csv_path(app), \
        "结算屏的 `data-test=\"settle.csv_path\"` 要显示同一个路径"


@requires_lib
def test_both_export_paths_produce_byte_identical_files(app):
    _start(app)
    _two_trades(app)
    _settle(app)
    # 路径 A：结算页按钮
    app.click("settle.csv")
    assert app.wait_until(lambda: _csv_path(app) != "", timeout=30)
    first = Path(_csv_path(app))
    time.sleep(1.05)                       # 时间戳精确到秒：隔一秒才是两个不同的文件

    # 路径 B：右键菜单（先回实战屏，图上才有画布可右键）
    app.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden = true")
    app.click("settle.replay")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=30)
    _click_menu_csv(app)
    assert app.wait_until(lambda: _csv_path(app) not in ("", str(first)), timeout=30), \
        "右键那条导出没有产生新的落盘路径"
    second = Path(_csv_path(app))

    assert first != second, "两次导出应当是两份文件（否则等于比同一份）"
    assert first.read_bytes() == second.read_bytes(), "两条路导出的内容必须逐字节相同"


@requires_lib
def test_menu_export_works_during_training_too(app):
    """训练中（还没有结算分区）右键导出也要能落盘：路径只在提示条里。"""
    _start(app)
    _two_trades(app)
    app.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden = true")
    _click_menu_csv(app)
    assert app.wait_until(lambda: _toast_text(app).startswith("已导出："), timeout=30)
    path = Path(_toast_text(app)[len("已导出："):])
    assert path.is_file()
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"), newline="")))
    assert rows[1][1] == "日期已隐藏" and rows[1][3] == "隐藏", "训练中双盲三列打码"
    assert app.snapshot()["settlement"] is None


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

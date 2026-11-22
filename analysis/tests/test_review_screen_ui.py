# -*- coding: utf-8 -*-
"""票 03 · 复盘界面（真内核 + 真 headless Edge + 真资源库）。

判据（`.scratch/v0.1/issues/03-review-screen.md` 10 条 + `docs/02` §7.5、`adr/0011`）：

* 首页存档行**整行点击**直接进复盘：`live` 屏、徽标 `复盘 · B<n>`、`session.index == 0`；
* 训练外壳**不在 DOM 里**（逐个 id 查 `querySelectorAll(...).length === 0`，不是看截图）；
* 底部换成 `review.stats` / `review.csv` / `review.exit` 三个；
* 缩放三种入口（工具条 −/+、滚轮、↑↓）都改可见根数，且不改存档、不改游标；
* 8 个周期都能切，切到 5m 时买卖点**按日期映射**（同一交易日取该周期最后一根）——
  同一笔成交在两个周期下各点一次，位置不同、都能开同一条理由；
* 29 个指标与参数面板可用；右键层 6 项可用，「止损线」置灰 + 悬停「复盘不改交易状态」，
  点了不改止损价；
* `review.exit` 回首页，存档文件 sha256 不变；
* 结算页「回看 K 线」进的是**同一个**复盘画面（有徽标、无 `order.buy`）；
* 降级复盘：存档里的股票代码在当前资源库里找不到 → 进复盘屏、图区中文提示、
  「看统计」仍可点、页面不白、存档一个字节不动。

真值来源：快照（内核）+ 真 DOM（浏览器）+ 盘上的存档文件（sha256）。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

#: 复盘态必须**不在 DOM 里**的 11 个训练控件（`docs/02` §7.5「移除」那一条）
TRAIN_SHELL_IDS = (
    "order.buy", "order.sell", "order.short", "order.cover", "order.hold",
    "replay.next", "replay.play",
    "replay.speed.1", "replay.speed.2", "replay.speed.4",
    "session.finish",
)
#: 复盘态底部三键（`docs/03` §6）
REVIEW_IDS = ("review.stats", "review.csv", "review.exit")
#: 止损线的悬停文案（`docs/02` §7.5；逐字）
STOP_TITLE = "复盘不改交易状态"
#: 右键层里必须**可用**的 6 项（`docs/02` §7.3 去掉止损线与指标参数以外的全生命）
MENU_USABLE = ("menu.annotation", "menu.ruler.wave", "menu.ruler.measure",
               "menu.overlay", "menu.chart.settings", "menu.csv")
PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")
PERIOD_LABELS = {"5m": "5分", "15m": "15分", "30m": "30分", "60m": "60分",
                 "120m": "120分", "1d": "日", "1w": "周", "1M": "月"}
REASON_BUY = "第一笔：突破"
REASON_SELL = "第二笔：走弱"
#: 真资源库里确实取不到行情的代码（降级复盘用；`sh999999` 在库里是有的）
MISSING_CODE = "sh999998"


# ---------------------------------------------------------------- 小工具

def _screen(app: uiapp.App) -> str:
    return str(app.eval_js("document.body.dataset.screen"))


MUTE_TOAST = """
(() => {
  const snap = JJS.state.snap || {};
  const toast = (snap.ui && snap.ui.toast) || {};
  /* 把当前这条提示的 seq 记成「已看过」，轮询就不会再把它弹回来 */
  if (toast.seq) JJS.state.toastSeq = Number(toast.seq);
  const el = document.querySelector('[data-id="app.toast"]');
  if (el) el.hidden = true;
  return true;
})()
"""


def _mute_toast(app: uiapp.App) -> None:
    """收掉底部提示条。

    它是 `position: fixed` 压在页面底部，而票 01 之后首页变高了，存档行正好落在那一块
    —— 不收掉的话点「整行」会点在提示条上（`ui.dismiss`），复盘根本没开。
    """
    app.eval_js(MUTE_TOAST)


def _goto_home(app: uiapp.App) -> None:
    """回首页（`nav.home` 在最上面一层；pin 清掉，别让下一次换屏被钉住）。"""
    app.eval_js("JJS.state.pinned = null")
    if _screen(app) != "home":
        app.click("nav.home")
    assert app.wait_until(lambda: _screen(app) == "home", timeout=15), "回不了首页"
    _mute_toast(app)


def _reset(app: uiapp.App) -> None:
    """把内核收摊回 idle + 回首页（每条用例都从同一个起点开始）。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=15)
    _goto_home(app)


def _records_dir(app: uiapp.App) -> Path:
    return Path(app._root) / "records"          # noqa: SLF001 — 门要看盘上的档


def _fingerprint(directory: Path) -> dict[str, str]:
    """存档目录里每个文件的 sha256（判据「一个字节都没动」）。"""
    return {entry.name: hashlib.sha256(entry.read_bytes()).hexdigest()
            for entry in sorted(directory.iterdir()) if entry.is_file()}


def _start_training(app: uiapp.App, span: int = 90) -> dict:
    res = app.command("train.start", {"cash": 100000, "span_days": span,
                                      "allow_short": True, "hide_date": True,
                                      "hide_name": True, "random_pick": True})
    assert res.get("ok") is True, res
    assert app.wait_until(lambda: app.snapshot()["phase"] == "training", timeout=20)
    assert app.wait_until(lambda: _screen(app) == "live", timeout=15), "开局后没到实战屏"
    return app.snapshot()


def _advance(app: uiapp.App, steps: int = 1) -> None:
    for _ in range(int(steps)):
        res = app.command("replay.next", {})
        assert res.get("ok") is True, res


def _trade(app: uiapp.App, side: str, qty: int) -> dict:
    price = float(app.snapshot()["session"]["bar"]["close"])
    res = app.command("order.submit", {"side": side, "qty": qty, "price": price})
    assert res.get("ok") is True, res
    return res


def _newest_archive(app: uiapp.App) -> str:
    rows = app.snapshot()["home"]["archives"]
    assert rows, "没有存档行"
    return max(rows, key=lambda row: int(row["number"]))["id"]


def _make_snapshot_archive(app: uiapp.App, *, steps: int = 40, span: int = 90) -> str:
    """训练中按 Ctrl+S 存一档（B 状态「快照」）：两笔成交、各带一条理由。"""
    _reset(app)
    _start_training(app, span=span)
    _advance(app, steps)
    _trade(app, "buy", 1000)
    app.command("note.save", {"seq": 1, "text": REASON_BUY})
    _advance(app, 1)
    _trade(app, "sell", 1000)
    app.command("note.save", {"seq": 2, "text": REASON_SELL})
    _advance(app, 1)
    res = app.command("archive.save", {})
    assert res.get("ok") is True, res
    ident = _newest_archive(app)
    _reset(app)
    return ident


def _row_selector(ident: str) -> str:
    return '[data-id="home.archive.row"][data-archive-id="%s"]' % ident


def _open_review(app: uiapp.App, ident: str) -> dict:
    """首页点整行 → 复盘（判据 1 的入口）。返回复盘态的快照。

    先进 idle 再点：界面按 `phase` 换屏，`idle → reviewing` 这一跳才有「从首页进复盘」
    这件事（连着读第二条档时 phase 不变，屏幕得靠 pin 决定 —— 那是另一条路径）。
    """
    _reset(app)
    assert app.wait_until(lambda: app.visible(_row_selector(ident)), timeout=20), \
        "首页没有这条存档的行：%s" % ident
    _mute_toast(app)                 # 点之前再收一次：提示条会盖住行（票 01 之后首页变高）
    app.click(_row_selector(ident))
    assert app.wait_until(lambda: app.snapshot()["phase"] == "reviewing", timeout=20), \
        "点存档行没进复盘（phase=%r，screen=%r，sent=%r，toast=%r）" % (
            app.snapshot()["phase"], _screen(app),
            app.eval_js("JSON.stringify((JJS.state.sent || []).slice(-4))"),
            app.eval_js("((JJS.state.snap && JJS.state.snap.ui"
                        " && JJS.state.snap.ui.toast) || {}).text"))
    assert app.wait_until(lambda: _screen(app) == "live", timeout=20), \
        "复盘不在实战屏（screen=%r）" % _screen(app)
    return app.snapshot()


def _marker_selector(seq: int) -> str:
    return '[data-id="chart.marker"][data-seq="%d"]' % seq


def _marker_count(app: uiapp.App) -> int:
    return app.count('[data-id="chart.marker"]')


def _wait_markers(app: uiapp.App, least: int = 1, timeout: float = 25.0) -> bool:
    return app.wait_until(lambda: _marker_count(app) >= least, timeout=timeout)


def _note_text(app: uiapp.App) -> str:
    return str(app.eval_js(
        "(() => { const el = document.querySelector('[data-test=\"note.reason\"]');"
        " return el ? el.textContent : ''; })()") or "")


def _zoom_label(app: uiapp.App) -> str:
    return app.text("chart.zoom_label")


def _set_zoom_full(app: uiapp.App) -> None:
    """把可见根数放回「全部已揭示」（百分比 100%），让缩放判据从同一个起点开始。"""
    total = int(app.snapshot()["chart"]["zoom"]["total"])
    res = app.command("chart.zoom", {"visible": max(1, total)})
    assert res.get("ok") is True, res


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-review")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=30)
        yield instance


@pytest.fixture(scope="module")
def archive_id(app):
    """B1：训练中存的「快照」档（两笔成交 + 两条理由）。"""
    return _make_snapshot_archive(app)


# ---------------------------------------------------------------- 1 入口与徽标

@requires_lib
def test_home_row_opens_review_on_the_first_bar(app, archive_id):
    """判据 1/2：整行点击 → live 屏、徽标带档号、游标在窗口第 1 根、真日期真名。"""
    got = _open_review(app, archive_id)
    assert app.text("review.badge") == "复盘 · " + archive_id, \
        "徽标要写「复盘 · B<n>」，实际 %r" % app.text("review.badge")
    assert int(got["session"]["index"]) == 0, "初始视口要停在窗口第 1 根"
    assert got["session"]["hide_date"] is False and got["session"]["hide_name"] is False, \
        "复盘要解除双盲（真日期 / 真名）"
    assert got["session"]["symbol"], "复盘态要给真代码"
    assert got["session"]["bar"]["time"].count("-") == 2, "状态条要有真日期"
    assert got["review"]["active"] is True and got["review"]["number"] == int(archive_id[1:])
    assert got["review"]["label"] == archive_id
    assert got["chart"]["bars"], "图上是那一局的 K 线"


@requires_lib
def test_drawer_review_button_opens_the_archive_instead_of_resuming(app, archive_id):
    """存档抽屉只剩「复盘」（`adr/0010`）：点它进同一屏复盘，**不**回训练态。"""
    _reset(app)
    app.eval_js("JJS.state.pinned = null")
    app.click("nav.archive")
    assert app.wait_until(lambda: app.visible("archive.detail"), timeout=15), "抽屉没打开"
    assert not app.exists("archive.resume"), "「继续训练」按钮要删掉"
    assert app.exists("archive.review"), "抽屉里要有「复盘」"
    label = (app.eval_js("(document.querySelector('[data-id=\"archive.review\"]')"
                         " || {}).textContent || ''") or "").strip()
    assert label == "复盘", "抽屉里的按钮文案：期望「复盘」，实际 %r" % label

    app.click("archive.review")
    assert app.wait_until(lambda: app.snapshot()["phase"] == "reviewing", timeout=20), \
        "点抽屉里的「复盘」没进复盘（phase=%r）" % app.snapshot()["phase"]
    got = app.snapshot()
    assert got["review"]["active"] is True, got["review"]
    assert got["review"]["label"] == archive_id, got["review"]
    assert int(got["session"]["index"]) == 0, "复盘停在窗口第 1 根"
    assert app.wait_until(lambda: not app.visible("archive.detail"), timeout=15), \
        "点完「复盘」抽屉要收起来"


# ---------------------------------------------------------------- 2 训练外壳不在 DOM
@requires_lib
def test_training_shell_is_absent_from_the_dom_in_review(app, archive_id):
    """判据 7：11 个训练控件**在 DOM 里不存在**（不是置灰、不是 hidden）。"""
    _open_review(app, archive_id)
    quoted = ",".join('[data-id="%s"]' % name for name in
                      ("order.buy", "replay.next", "session.finish"))
    assert int(app.eval_js(
        "document.querySelectorAll(%s).length" % json.dumps(quoted))) == 0, \
        "判据点名的那三个 id 还在 DOM 里"
    counts = app.eval_js(
        "JSON.parse(JSON.stringify(Array.from(%s).map(function (id) {"
        " return [id, document.querySelectorAll('[data-id=\"' + id + '\"]').length]; })))"
        % json.dumps(TRAIN_SHELL_IDS))
    left = [row for row in counts if int(row[1]) != 0]
    assert not left, "复盘态还有这些训练控件：%r" % left


# ---------------------------------------------------------------- 3 底部三键

@requires_lib
def test_review_bottom_bar_has_the_three_buttons(app, archive_id):
    """判据 8：底部换成 `看统计` / `导出 CSV` / `退出复盘`，都在 DOM 里且可点。"""
    _open_review(app, archive_id)
    for ident in REVIEW_IDS:
        assert app.exists(ident), "复盘底部少了 %s" % ident
        assert app.visible(ident), "%s 在 DOM 里但看不见" % ident
        assert app.attr(ident, "disabled") in (None, ""), "%s 不该置灰" % ident
    labels = {ident: (app.eval_js(
        "(document.querySelector('[data-id=\"%s\"]') || {}).textContent || ''" % ident) or "").strip()
        for ident in REVIEW_IDS}
    assert "看统计" in labels["review.stats"], labels
    assert "导出" in labels["review.csv"], labels
    assert "退出" in labels["review.exit"], labels


# ---------------------------------------------------------------- 4 缩放

@requires_lib
def test_zoom_buttons_and_wheel_change_the_visible_count_only(app, archive_id):
    """判据 3：−/+、滚轮、↑↓ **三种入口**都改可见根数；不改存档、不改游标。"""
    before_archive = _fingerprint(_records_dir(app))
    got = _open_review(app, archive_id)
    cursor = int(got["session"]["index"])
    _set_zoom_full(app)
    start = _zoom_label(app)

    app.click("chart.zoom.in")
    assert app.wait_until(lambda: _zoom_label(app) != start, timeout=15), \
        "点 + 之后可见根数没变（还是 %r）" % _zoom_label(app)
    after_in = _zoom_label(app)

    app.wheel("chart.canvas", -120)
    assert app.wait_until(lambda: _zoom_label(app) != after_in, timeout=15), \
        "滚轮向上之后可见根数没变（还是 %r）" % _zoom_label(app)
    after_wheel = _zoom_label(app)

    app.click("chart.zoom.out")
    assert app.wait_until(lambda: _zoom_label(app) != after_wheel, timeout=15), \
        "点 − 之后可见根数没变（还是 %r）" % _zoom_label(app)
    after_out = _zoom_label(app)

    # ↑ 放大（可见根数变少）→ ↓ 缩小（变多）：票面判据写的是三种入口都要有效
    app.press("ArrowUp")
    assert app.wait_until(lambda: _zoom_label(app) != after_out, timeout=15), \
        "按 ↑ 之后可见根数没变（还是 %r）" % _zoom_label(app)
    after_up = _zoom_label(app)
    app.press("ArrowDown")
    assert app.wait_until(lambda: _zoom_label(app) != after_up, timeout=15), \
        "按 ↓ 之后可见根数没变（还是 %r）" % _zoom_label(app)

    snap = app.snapshot()
    assert int(snap["session"]["index"]) == cursor, "缩放不许动游标"
    assert _fingerprint(_records_dir(app)) == before_archive, "缩放不许动存档"


# ---------------------------------------------------------------- 5 周期与按日期映射

@requires_lib
def test_markers_map_by_date_across_periods_and_open_the_same_reason(app, archive_id):
    """判据 4：切到 5m 后买卖点还在（同一交易日取该周期最后一根），点得开同一条理由。"""
    _open_review(app, archive_id)
    _set_zoom_full(app)
    assert _wait_markers(app), "日线复盘里没有买卖点标记"

    day_box = app.bounding_box(_marker_selector(2))
    assert day_box is not None, "日线里找不到第 2 笔（平仓）的标记"
    app.click(_marker_selector(2))
    assert app.wait_until(lambda: app.visible("note.bubble"), timeout=15), \
        "点日线标记没开理由气泡"
    assert _note_text(app) == REASON_SELL
    app.press("Escape")
    app.wait_until(lambda: not app.visible("note.bubble"), timeout=10)

    app.click("chart.period.5m")
    assert app.wait_until(
        lambda: app.snapshot()["chart"]["period"] == "5m" and _marker_count(app) > 0,
        timeout=30), "切到 5m 之后买卖点没了（标记 %d 个）" % _marker_count(app)
    five = app.snapshot()["chart"]
    picked = [m for m in five["markers"] if int(m["seq"]) == 2][0]
    assert picked["chart_index"] is not None, "5m 下第 2 笔算不出落笔位置"
    bars = five["bars"]
    traded = [row for row in app.snapshot()["trades"] if int(row["seq"]) == 2][0]
    landed = str(bars[int(picked["chart_index"])]["t"])
    assert landed.startswith(str(traded["time"])), \
        "5m 落笔位置不在成交那一天：落 %r，成交 %r" % (landed, traded["time"])
    same_day = [row for row in bars if str(row["t"]).startswith(str(traded["time"]))]
    assert landed == str(same_day[-1]["t"]), "同一交易日要取该周期的最后一根"

    five_box = app.bounding_box(_marker_selector(2))
    assert five_box is not None, "5m 里找不到第 2 笔的标记"
    assert round(five_box["x"], 1) != round(day_box["x"], 1), \
        "两个周期的标记位置一模一样（说明没按日期映射）"
    app.click(_marker_selector(2))
    assert app.wait_until(lambda: app.visible("note.bubble"), timeout=15), \
        "点 5m 标记没开理由气泡"
    assert _note_text(app) == REASON_SELL, "同一条成交在两个周期下要开同一条理由"


# ---------------------------------------------------------------- 6 周期 / 指标 / 右键层

@requires_lib
def test_periods_indicators_and_context_menu_stay_usable(app, archive_id):
    """判据 4/5：8 个周期都能切、指标面板 29 项、右键层 6 项可用。"""
    _open_review(app, archive_id)
    for period in PERIODS:
        app.click("chart.period." + period)
        assert app.wait_until(
            lambda: (app.snapshot()["chart"]["period"] == period
                     and app.text("chart.period_label") == PERIOD_LABELS[period]),
            timeout=20), "复盘里切不到 %s（label=%r）" % (period, app.text("chart.period_label"))
    app.click("chart.period.1d")
    app.wait_until(lambda: app.snapshot()["chart"]["period"] == "1d", timeout=15)

    app.click("chart.indicator.menu")
    assert app.wait_until(lambda: app.visible("chart.indicator.panel"), timeout=15), \
        "指标面板打不开"
    items = int(app.eval_js("document.querySelectorAll('.im-item').length") or 0)
    assert items == 29, "指标菜单期望 29 项，实际 %d" % items
    catalog = app.snapshot()["chart"]["indicators"]["catalog"]
    key = catalog["sub"][1]
    app.click("chart.indicator.sub." + key)
    assert app.wait_until(
        lambda: app.snapshot()["chart"]["indicators"]["sub"] == key, timeout=20), \
        "复盘里换不了副图指标"
    app.click("chart.indicator.menu")           # 收起面板（它悬在图上会吃掉右键）

    app.right_click("chart.canvas")
    assert app.wait_until(lambda: app.visible("chart.menu"), timeout=15), "右键菜单没弹出来"
    disabled = {ident: app.attr(ident, "disabled") for ident in MENU_USABLE}
    assert not any(value is True or value == "true" for value in disabled.values()), \
        "复盘里右键层这几项该可用：%r" % disabled

    # 右键「指标参数」也要能开（票面判据「29 个指标可切、参数面板可开」）
    app.click("menu.indicator.params")
    assert app.wait_until(lambda: app.visible("chart.indicator.params"), timeout=15), \
        "复盘里右键「指标参数」打不开参数面板"
    app.press("Escape")


# ---------------------------------------------------------------- 7 止损线置灰

@requires_lib
def test_stop_line_is_greyed_out_and_does_not_touch_the_book(app, archive_id):
    """判据 6：止损线置灰 + 悬停原因；点了不改止损价。"""
    _open_review(app, archive_id)
    before = app.snapshot()["account"]["stop_price"]
    app.right_click("chart.canvas")
    assert app.wait_until(lambda: app.visible("chart.menu"), timeout=15)
    assert app.eval_js(
        "(document.querySelector('[data-id=\"menu.stop\"]') || {}).disabled") is True, \
        "复盘态「止损线」要置灰（disabled=true）"
    assert app.attr("menu.stop", "title") == STOP_TITLE, \
        "悬停文案要逐字「%s」，实际 %r" % (STOP_TITLE, app.attr("menu.stop", "title"))
    app.click("menu.stop")
    time.sleep(0.4)
    assert app.snapshot()["account"]["stop_price"] == before, "点了「止损线」不该改止损价"
    assert before is None, "这一档本来没有止损位（判据要有意义）"
    app.press("Escape")


# ---------------------------------------------------------------- 8 看统计 / 退出

@requires_lib
def test_stats_opens_this_games_settlement_panel(app, archive_id):
    """判据 8：`看统计` 打开这一局的 6 项 + 14 项（复用结算面板）。"""
    _open_review(app, archive_id)
    app.click("review.stats")
    assert app.wait_until(lambda: _screen(app) == "settle", timeout=20), \
        "点「看统计」没打开结算面板（screen=%r）" % _screen(app)
    rows = app.eval_js(
        "Array.from(document.querySelectorAll('#settle-full .fs-row')).length")
    assert int(rows) == 14, "完整统计期望 14 行，实际 %r" % rows
    values = app.eval_js(
        "Array.from(document.querySelectorAll('#settle-full .fs-row b'))"
        ".map(function (el) { return el.textContent.trim(); })")
    assert not [v for v in values if v in ("", "—")], "复盘里的统计不该是空的：%r" % values
    summary = app.snapshot()["settlement"]["summary"]
    assert app.eval_js("document.getElementById('settle-trades').textContent") == \
        str(int(summary["trades"])), "6 项里的交易次数要与快照一致"
    _goto_home(app)


@requires_lib
def test_review_exit_returns_home_and_leaves_the_archive_untouched(app, archive_id):
    """判据 9：退出复盘回首页；存档 sha256 不变；列表里那条记录状态与统计不变。"""
    before = _fingerprint(_records_dir(app))
    rows_before = {row["id"]: (row["status"], row["return_pct"], row["win_rate"])
                   for row in app.snapshot()["home"]["archives"]}
    _open_review(app, archive_id)
    app.click("review.exit")
    assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=20), \
        "退出复盘没回 idle（phase=%r）" % app.snapshot()["phase"]
    assert app.wait_until(lambda: _screen(app) == "home", timeout=20), \
        "退出复盘没回首页（screen=%r）" % _screen(app)
    assert _fingerprint(_records_dir(app)) == before, "退出复盘动了存档"
    rows_after = {row["id"]: (row["status"], row["return_pct"], row["win_rate"])
                  for row in app.snapshot()["home"]["archives"]}
    assert rows_after == rows_before, "退出复盘之后列表里的状态/统计变了"
    assert not app.exists("review.badge") or app.eval_js(
        "document.querySelector('[data-id=\"review.badge\"]').hidden") is True, \
        "回到首页后徽标该收起来"


# ---------------------------------------------------------------- 9 结算页进来

@requires_lib
def test_settle_replay_opens_the_same_review_screen(app):
    """判据 10：结算页「回看 K 线」进的是同一个复盘画面。"""
    _reset(app)
    _start_training(app, span=60)
    _advance(app, 3)
    _trade(app, "buy", 1000)
    _advance(app, 1)
    _trade(app, "sell", 1000)
    app.click("session.finish")
    assert app.wait_until(lambda: app.visible("confirm.dialog"), timeout=20), \
        "按「结束并结算」没弹三选一"
    app.click("confirm.settle")
    assert app.wait_until(lambda: app.snapshot()["phase"] == "reviewing", timeout=30)
    assert app.wait_until(lambda: _screen(app) == "settle", timeout=20), \
        "刚结算那一局要停在结算屏（screen=%r）" % _screen(app)

    app.click("settle.replay")
    assert app.wait_until(lambda: _screen(app) == "live", timeout=20), \
        "「回看 K 线」没进实战屏（screen=%r）" % _screen(app)
    assert app.wait_until(lambda: app.visible("review.badge"), timeout=20), \
        "从结算页进来的复盘没有徽标"
    assert app.text("review.badge") == "复盘", \
        "从结算页进来没有档号，徽标要退化成「复盘」，实际 %r" % app.text("review.badge")
    assert int(app.eval_js(
        "document.querySelectorAll('[data-id=\"order.buy\"]').length")) == 0, \
        "从结算页进来的复盘仍是训练外壳（有 order.buy）"
    for ident in REVIEW_IDS:
        assert app.exists(ident), "从结算页进来的复盘少了 %s" % ident
    _reset(app)


# ---------------------------------------------------------------- 10 降级复盘

@requires_lib
def test_missing_code_degrades_to_stats_only_with_a_chinese_hint(app):
    """判据：存档里的票在当前资源库里找不到 → 进复盘屏、中文提示、看统计仍可点、页面不白。"""
    ident = _make_snapshot_archive(app, steps=12, span=60)
    path = _records_dir(app) / ("jyRec%d.json" % int(ident[1:]))
    detail = json.loads(path.read_text("utf-8"))
    # 真资源库里确实没有这个代码（实测 `sh999999` 是**有**的：6331 根，别拿它当反例）
    detail["stock"]["code"] = MISSING_CODE
    path.write_text(json.dumps(detail, ensure_ascii=False, indent=1), "utf-8")
    before = _fingerprint(_records_dir(app))

    _goto_home(app)
    _mute_toast(app)
    app.click(_row_selector(ident))
    assert app.wait_until(lambda: app.snapshot()["phase"] == "reviewing", timeout=20), \
        "缺票时应当降级进复盘，而不是抛错（phase=%r）" % app.snapshot()["phase"]
    assert app.wait_until(lambda: _screen(app) == "live", timeout=20), \
        "缺票时没进复盘屏（screen=%r）" % _screen(app)

    review = app.snapshot()["review"]
    assert review["active"] is True and review["label"] == ident
    assert review["error"] and review["error"]["code"] == "RESOURCE_MISSING", \
        "降级复盘的 review.error 要填 RESOURCE_MISSING，实际 %r" % (review.get("error"),)
    hint = app.text("review.hint")
    assert "只给统计" in hint, "图区提示要含「只给统计」，实际 %r" % hint
    assert ident in hint or MISSING_CODE in hint, "提示要能说清是哪一档/哪只票：%r" % hint
    assert app.visible('[data-test="review.hint"]'), "提示条在图区要看得见"
    assert len(app.body_text()) > 50, "降级复盘的页面白了"

    assert app.exists("review.stats"), "降级复盘也要有「看统计」"
    app.click("review.stats")
    assert app.wait_until(lambda: _screen(app) == "settle", timeout=20), \
        "降级复盘点「看统计」打不开结算面板"
    rows = int(app.eval_js(
        "Array.from(document.querySelectorAll('#settle-full .fs-row')).length"))
    assert rows == 14, "降级复盘的统计期望 14 行，实际 %d" % rows
    assert _fingerprint(_records_dir(app)) == before, "降级复盘不许动存档一个字节"
    _reset(app)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

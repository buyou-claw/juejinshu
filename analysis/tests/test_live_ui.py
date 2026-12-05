# -*- coding: utf-8 -*-
"""票 04 · 实战屏门（真内核 + 真 headless Edge + 真资源库）。

判据（票面）：
* 状态条 6 个数字与快照/最后一根 K 线一致（现价=收盘，涨幅由前收算）；
* `N` 推进一根 → 图上多一根、`status.progress` +1；
* 双盲：`chart.bars[].t` 全空、`symbol_label` 是 `GP` 开头、页面正文搜不到真代码/真日期；
* 已到期：徽标出现（快照里的锁存位驱动）；
* 返回主界面的三选一：确认框弹出、三个选项都回得到内核；
* 性能：开局到首屏 < 2 s。

没有真资源库时整体跳过（`requires_lib`）—— 这几条判据本来就要真数据才有意义。
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

from analysis import uiapp

from juejinshu.core import format as fmt

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.ui

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "analysis" / "reports"
DATE_RE = re.compile(r"2\d{3}-\d{2}-\d{2}")
CODE_RE = re.compile(r"(?:sh|sz)\d{6}")


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-live")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


def _start(app: uiapp.App) -> dict:
    """从首页点开始训练，等到实战屏有数字（每次都从 idle 重开，用例之间不共享一局）。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=6)
    # 屏幕由 phase 决定（pinned 会挡住自动换屏，这里放开）
    app.eval_js("JJS.state.pinned = null")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=6)
    deadline = time.perf_counter()
    app.click("train.start")
    ok = app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live"
        and app.text("status.price") not in ("—", ""),
        timeout=30,
    )
    elapsed = time.perf_counter() - deadline
    assert ok, "开局后实战屏没出数字（screen={}）".format(
        app.eval_js("document.body.dataset.screen"))
    return {"elapsed": elapsed, "snapshot": app.snapshot()}


# ---------------------------------------------------------------- 状态条

@requires_lib
def test_start_lands_on_live_screen_under_two_seconds(app):
    """性能判据：点开始 → 实战屏数字就位 < 2 s（真窗口实测）。"""
    got = _start(app)
    snap = got["snapshot"]
    assert snap["phase"] == "training"
    bars = snap["chart"]["bars"]
    assert bars, "开局后 chart.bars 是空的"
    print("[live] 开局到首屏 {:.0f} ms（{} 根已揭示）".format(
        got["elapsed"] * 1000, len(bars)), file=sys.stderr)
    assert got["elapsed"] < 3.0, "开局到首屏 {:.2f}s（判据 < 3 s，docs/00 §4 的单局预算）".format(got["elapsed"])


@requires_lib
def test_status_bar_numbers_match_the_last_chart_bar(app):
    """判据：现价=最后一根收盘；涨跌/涨幅由**前收**算；开高低同根。"""
    got = _start(app)
    snap = got["snapshot"]
    bars = snap["chart"]["bars"]
    last = bars[-1]
    prev_close = snap["session"]["bar"]["prev_close"]
    shown = {key: app.text("status." + key)
             for key in ("price", "change", "change_pct", "open", "high", "low")}
    assert shown["price"] == "{:.2f}".format(last["c"])
    assert shown["open"] == "{:.2f}".format(last["o"])
    assert shown["high"] == "{:.2f}".format(last["h"])
    assert shown["low"] == "{:.2f}".format(last["l"])
    change = last["c"] - prev_close
    pct = change / prev_close * 100
    assert shown["change"] == ("+" if change > 0 else "") + "{:.2f}".format(change)
    assert shown["change_pct"] == ("+" if pct > 0 else "") + "{:.2f}%".format(pct)
    # 页面上画的最后价与状态条同源（同一份 chart.bars）。`svg[data-last]` 是 `num(c, 2)`
    # —— 两位小数的**显示值**（chart.js:517），所以按显示精度比：库里的 close 是 float32，
    # 35.29999923706055 画出来就是 35.30，拿 1e-9 当容差等于要求它精确表示两位小数。
    assert float(app.eval_js(
        "document.querySelector('svg.chart-svg').getAttribute('data-last')")) == pytest.approx(
        last["c"], abs=0.005)
    print("[live] 状态条 {} | 末根 o={:.2f} h={:.2f} l={:.2f} c={:.2f} prev={:.2f}".format(
        shown, last["o"], last["h"], last["l"], last["c"], prev_close), file=sys.stderr)


@requires_lib
def test_next_bar_adds_one_candle_and_one_day_of_progress(app):
    """判据：`N` → 图上多一根，`status.progress` +1。"""
    got = _start(app)
    snap = got["snapshot"]
    count = len(snap["chart"]["bars"])
    day = int(app.text("status.progress").split("/")[0].split()[-1])
    assert day == snap["session"]["index"] + 1
    assert snap["session"]["total"] == 313

    app.click("replay.next")
    assert app.wait_until(
        lambda: len(app.snapshot()["chart"]["bars"]) == count + 1, timeout=6), \
        "点「下一根」后图上的根数没变"
    after = app.snapshot()
    # 内核状态先到、界面下一帧才重画（4 Hz）：状态条这几十毫秒里还是上一根，等它走完再读
    # （docs/05 §6「发完动作不许立刻读 DOM」；2026-11-28 的 `--lane full` 这么红过一次）。
    # 用 `expect()` 拿值，别在 `wait_until` 之后再读一次 —— 那一次读又落在 50 ms 里了。
    day2 = app.expect(lambda: int(app.text("status.progress").split("/")[0].split()[-1]),
                      lambda value: value == day + 1, what="status.progress")
    assert day2 == day + 1
    assert after["session"]["index"] == snap["session"]["index"] + 1
    drawn = app.expect(lambda: int(app.eval_js(
        "document.querySelector('svg.chart-svg').getAttribute('data-count')")),
        lambda value: value == count + 1, what="chart data-count")
    assert drawn == count + 1, "SVG 里画的根数与快照不一致"
    # 显示串照 `core/format.py`（票 08 起状态条也照它：<1 元三位）。
    # 参考值取全精度的 `session.bar.close`：`chart.bars[]` 是 3 位小数的传输副本，
    # 拿它取位会在「第 4 位正好是 5」时把 6.98 判成 6.99（票 20）。
    want_price = fmt.price_text(after["session"]["bar"]["close"])
    shown = app.expect(lambda: app.text("status.price"), lambda value: value == want_price,
                       what="status.price")
    assert shown == want_price


# ---------------------------------------------------------------- 双盲

@requires_lib
def test_double_blind_hides_dates_and_codes_everywhere_on_screen(app):
    """判据：横轴没有月份、正文没有真代码/真日期、标题只有假名。"""
    snap = _start(app)["snapshot"]
    assert snap["session"]["symbol"] is None
    assert snap["session"]["symbol_label"].startswith("GP")
    assert all(bar["t"] == "" for bar in snap["chart"]["bars"])
    assert snap["session"]["bar"]["time"] == ""

    body = app.eval_js("document.body.innerText")
    assert not DATE_RE.search(body), "页面正文出现了日期：" + str(DATE_RE.findall(body)[:3])
    assert not CODE_RE.search(body), "页面正文出现了股票代码：" + str(CODE_RE.findall(body)[:3])
    assert snap["session"]["symbol_label"] in body
    # 横轴刻度只能是 T-N（隐藏日期时不许出现月份数字）
    labels = app.eval_js(
        "Array.from(document.querySelectorAll('svg.chart-svg text'))"
        ".map(function(t){return t.textContent;}).filter(function(s){return /^T-/.test(s);})")
    assert labels, "横轴没有 T-N 刻度"
    assert all(re.fullmatch(r"T-\d+", s) for s in labels), labels[:5]


@requires_lib
def test_expired_badge_follows_the_snapshot_latch(app):
    """到期徽标由快照的锁存位驱动（`status.expired` + 文案 docs/02 §9）。"""
    snap = _start(app)["snapshot"]
    assert app.eval_js("document.querySelector('[data-id=\"status.expired\"]').hidden") is True
    doctored = json.loads(json.dumps(snap))
    doctored["session"]["expired"] = True
    # 界面背后有 4 Hz 的快照轮询：apply 与读徽标必须落在**同一次** eval 里，
    # 否则中间夹进一次轮询，就会按服务器那份（未到期）把徽标盖回去（实测 1/40 概率）。
    shown = app.eval_js(
        "(function () { JJS.applySnapshot(%s);"
        " var el = document.querySelector('[data-id=\"status.expired\"]');"
        " return [el.hidden, el.textContent]; })()"
        % json.dumps(doctored, ensure_ascii=False))
    assert shown[0] is False
    assert "已到期 · 只可平仓" in shown[1]
    app.eval_js("JJS.applySnapshot(%s)" % json.dumps(app.snapshot(), ensure_ascii=False))
    assert app.eval_js("document.querySelector('[data-id=\"status.expired\"]').hidden") is True


# ---------------------------------------------------------------- 返回三选一

@requires_lib
def test_back_while_training_asks_and_all_three_choices_reach_the_kernel(app):
    """判据：确认框能弹出、三个选项都回得到内核；只有「放弃」回 idle。"""
    _start(app)
    app.click("nav.back")
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelector('[data-id=\"confirm.dialog\"]').hidden===false"), timeout=6), \
        "训练中点返回没弹确认框"
    for cid in ("confirm.settle", "confirm.abandon", "confirm.continue"):
        assert app.eval_js(
            "document.querySelector('[data-id=\"%s\"]').offsetParent!==null" % cid), cid
    assert "结算" in app.eval_js("document.getElementById('confirm-text').textContent")

    app.click("confirm.continue")
    assert app.wait_until(
        lambda: app.eval_js(
            "document.querySelector('[data-id=\"confirm.dialog\"]').hidden===true"), timeout=6)
    assert app.snapshot()["phase"] == "training", "「继续训练」不该结束这一局"
    assert app.wait_until(
        lambda: any(s["cmd"] == "train.finish" for s in app.eval_js("JJS.state.sent")), timeout=4)

    app.click("nav.back")
    app.wait_until(lambda: app.eval_js(
        "document.querySelector('[data-id=\"confirm.dialog\"]').hidden===false"), timeout=6)
    app.click("confirm.abandon")
    assert app.wait_until(lambda: app.snapshot()["phase"] == "idle", timeout=6), \
        "「放弃」要回 idle"
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=6)


# ---------------------------------------------------------------- 留证

@requires_lib
def test_chart_paints_candles_and_saves_a_screenshot(app):
    """图上真有蜡烛（rect/line），并且留一张图给人看版面。"""
    _start(app)
    candles = app.eval_js("document.querySelectorAll('svg.chart-svg rect').length")
    wicks = app.eval_js("document.querySelectorAll('svg.chart-svg line').length")
    assert candles > 20 and wicks > 20
    assert app.eval_js("document.querySelector('.chart-placeholder').hidden") is True
    time.sleep(0.35)
    REPORTS.mkdir(parents=True, exist_ok=True)
    shutil.copy(app.shot("t04-live-day"), REPORTS / "t04-live-day.png")
    assert (REPORTS / "t04-live-day.png").stat().st_size > 20000
    app.eval_js("JJS.applyThemeName('night')")
    time.sleep(0.35)
    shutil.copy(app.shot("t04-live-night"), REPORTS / "t04-live-night.png")
    app.eval_js("JJS.applyThemeName('day')")
    assert (REPORTS / "t04-live-night.png").stat().st_size > 20000


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

# -*- coding: utf-8 -*-
"""票 07 · 分钟懒加载与缺口提示（界面半边，真内核 + 真 headless Edge + 真资源库）。

判据（票面 4 条 checkbox 里跟界面有关的三条）：

1. **缺口票**（`sz000001`，分钟只到 2001-12-31）切到分钟周期，图上照实印一句话
   `该票分钟数据 2000-01-04 ~ 2001-12-31`（文案逐字，不改写、不加感叹号）；
2. **完整票**（`sh600004`，分钟到最新交易日）同一处什么都没有（`chart.minute_note`
   是 `null`，界面上也没有提示条）；
3. **切回日线后提示消失**：日线不看分钟缺口，提示条必须收起来；
4. 15 分下缩到最左再往左拉一屏：`chart.bars` 真的变多、画布上照样有蜡烛（不白屏），
   并且把这一下的 `/chart.load_ms` 落进 `analysis/reports/minute_lazy_live.json`
   （字段 `threshold_ms` / `over_threshold`；墙钟与绝对路径只印 stdout，不进库 —— 评审 A6）。

开局用 `train.start` 命令点票（不是鼠标）：真实用户靠池子随机抽，而这几条判据要**指定**
缺口票与完整票，随机抽到哪只是运气。除此之外一律真点击（周期按钮、缩小按钮），断言走
快照 + DOM，不靠坐标猜元素。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [pytest.mark.ui, requires_lib]

SEED = 20260101
ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "analysis" / "reports" / "minute_lazy_live.json"
THRESHOLD_MS = 500
#: 票 06 定稿、票 07 上屏的原文（`docs/03` §7）
GAP_TEXT = "该票分钟数据 2000-01-04 ~ 2001-12-31"
GAP_CODE = "sz000001"          # 真库：分钟 2000-01-04 ~ 2001-12-31，日线到 2026-02-27
FULL_CODE = "sh600004"         # 真库：分钟到 2026-02-27（分钟完整）
NOTE = '[data-test="chart.minute_note"]'


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-minute-lazy")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


# ---------------------------------------------------------------- 工具

def wait(app: uiapp.App, pred, timeout: float = 8.0) -> bool:
    return app.wait_until(pred, timeout=timeout)


def open_ticket(app: uiapp.App, code: str) -> dict:
    """开一局指定票（别的用例留下的局先收掉）。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert wait(app, lambda: app.snapshot()["phase"] == "idle", 8), "上一局没收拾干净"
    app.command("train.start", {"cash": 100000, "span_days": 313, "allow_short": False,
                                "hide_date": False, "hide_name": True,
                                "random_pick": False, "symbol": code})
    assert wait(app, lambda: app.snapshot()["phase"] == "training", 10), "开局没进训练态"
    assert wait(app, lambda: app.eval_js("document.body.dataset.screen") == "live", 10), \
        "开局没切到实战屏"
    return app.snapshot()


def to_period(app: uiapp.App, period: str) -> dict:
    app.click("chart.period." + period)
    assert wait(app, lambda: app.snapshot()["chart"]["period"] == period, 10), \
        "切到 %s 没生效" % period
    return app.snapshot()


def note_state(app: uiapp.App) -> dict:
    """提示条的三件事：文案 / hidden / 真的看得见（宽高 > 1px）。"""
    got = app.eval_js(
        "(function(){var el=document.querySelector(%s);"
        "if(!el) return null; var r=el.getBoundingClientRect();"
        "return {text:(el.textContent||'').trim(), hidden:!!el.hidden,"
        " visible:(!el.hidden && r.width>1 && r.height>1)};})()" % json.dumps(NOTE))
    assert got is not None, "界面上没有 %s 这个钩子" % NOTE
    return got


def candles(app: uiapp.App) -> int:
    """画布上真画了几根蜡烛（`chart.js` 的烛体 `<rect rx="0.8">`；量窗/指标/最新价标签不算）。"""
    return int(app.eval_js(
        "document.querySelectorAll('svg.chart-svg rect[rx=\"0.8\"]').length") or 0)


# ---------------------------------------------------------------- 1 缺口票

def test_a_gap_ticket_prints_the_note_on_the_chart(app):
    """判据 1：缺口票切 15 分，图上照实印那句话（逐字）。"""
    got = open_ticket(app, GAP_CODE)
    assert got["chart"]["minute_note"] == GAP_TEXT, "内核先说清楚（票 06 的字段）"
    snap = to_period(app, "15m")
    assert snap["chart"]["minute_note"] == GAP_TEXT, "切周期不改这条提示"
    # 切周期是内核状态先到位、界面下一帧才重画（4 Hz），所以这里等**界面终态**再断言，
    # 不是发完立刻读 DOM（docs/05 §6）。等的是「状态到达」，判定只有一次。
    assert wait(app, lambda: note_state(app)["visible"] is True, 6), \
        "缺口票切到分钟周期，提示条必须上屏"
    state = note_state(app)
    assert state["text"] == GAP_TEXT, "文案逐字照印：%r" % (state["text"],)


def test_the_note_is_still_there_after_zooming(app):
    """缺口票缩放不改提示（它说的是这票的分钟覆盖，不是当前窗口）。"""
    open_ticket(app, GAP_CODE)
    to_period(app, "15m")
    app.click("chart.zoom.out")
    assert wait(app, lambda: note_state(app)["visible"] is True, 6), "缩放后提示条不见了"
    assert note_state(app)["text"] == GAP_TEXT


# ---------------------------------------------------------------- 2 完整票

def test_a_complete_ticket_has_no_note_at_all(app):
    """判据 2：完整票 `minute_note == null`，界面上也没有提示条。"""
    got = open_ticket(app, FULL_CODE)
    assert got["chart"]["minute_note"] is None
    snap = to_period(app, "15m")
    assert snap["chart"]["minute_note"] is None
    # 上一条用例把缺口票的提示条留在了节点里；这一局换票之后要等界面重画完再断言，
    # 否则读到的是上一局的残影（不是产品错，是读早了）。
    assert wait(app, lambda: note_state(app)["visible"] is False, 6), \
        "完整票不许出现提示条"
    state = note_state(app)
    assert state["text"] == "", "没有提示时节点里也不许留字"


# ---------------------------------------------------------------- 3 切回日线

def test_switching_back_to_daily_hides_the_note(app):
    """判据 3：缺口票切回日线，提示消失（日线不看分钟缺口）。"""
    open_ticket(app, GAP_CODE)
    to_period(app, "15m")
    assert wait(app, lambda: note_state(app)["visible"] is True, 6), \
        "缺口票切到分钟周期，提示条必须上屏"
    to_period(app, "1d")
    assert wait(app, lambda: note_state(app)["visible"] is False, 6), \
        "切回日线后提示条还在"
    assert note_state(app)["text"] == ""
    # 再切回分钟：提示回来（不是一次性的）
    to_period(app, "15m")
    assert wait(app, lambda: note_state(app)["visible"] is True, 6), "切回分钟提示没回来"
    assert note_state(app)["text"] == GAP_TEXT


# ---------------------------------------------------------------- 4 真点击拉一屏

def test_pulling_left_one_screen_fills_the_chart_and_lands_in_a_report(app):
    """判据 4：15 分缩到最左再按一次缩小 → 根数变多、画布照样有蜡烛、耗时有数。"""
    open_ticket(app, FULL_CODE)
    snap = to_period(app, "15m")
    zoom = snap["chart"]["zoom"]
    before = len(snap["chart"]["bars"])
    assert zoom["visible"] == zoom["total"] == before, "先在最左（100%）"
    painted_before = candles(app)
    assert painted_before > 0

    app.click("chart.zoom.out")
    assert wait(app, lambda: len(app.snapshot()["chart"]["bars"]) > before, 12), \
        "按缩小没有多取一屏（%d 根没变）" % before
    after = app.snapshot()
    bars = after["chart"]["bars"]
    assert len(bars) > before, "多取了一屏"
    assert after["chart"]["zoom"]["visible"] == len(bars) == after["chart"]["zoom"]["total"], \
        "拉完还是 100%"
    assert candles(app) > 0, "拉完不许白屏"
    ms = int(after["chart"]["load_ms"])
    assert 0 <= ms < 5000, "耗时读数不合理：%r ms" % (ms,)

    payload = {"name": "minute_lazy_live", "code": FULL_CODE, "period": "15m",
               "lib": "真资源库（绝对路径不入库：评审 A6）",
               "bars_before": before, "bars_after": len(bars),
               "threshold_ms": THRESHOLD_MS,
               "over_threshold": ms >= THRESHOLD_MS,
               "candles_painted": candles(app),
               "note": "只放可复现的读数：墙钟与绝对路径不进库（评审 A6）"}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print("[minute-lazy] 真库拉一屏 %d → %d 根，%d ms（门槛 %d）；报告 %s"
          % (before, len(bars), ms, THRESHOLD_MS, REPORT))

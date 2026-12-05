# -*- coding: utf-8 -*-
"""票 01 · 分钟档全量（界面半边，真内核 + 真 headless Edge + 真资源库）。

判据（票面 1–4 里跟界面有关的那几条，全部真点击 / 真读 DOM）：

1. **8 个级别同区间**：真点 8 个周期按钮，每次 `chart.bars` 都非空、SVG 上照常画出
   几何（不白屏），5 个分钟级别的首尾日期逐字相同且都等于日线那一段；
2. **最左一根 = 开局第一根**：5 分档缩到 100% 时 `chart.bars[0]` 的日期 = 日线图最左
   那一根（这一条在票 07 的懒加载下是红的：那时只有最近 480 根，起点差十来个交易日）；
3. **不逐根建节点**：5 分档 100% 时步长 < 1px，`data-count`（根数）远大于
   `data-columns`（真画出来的屏幕列数），`rect` 节点数跟着列数走 —— 不是跟着根数；
4. **回填后真库上不该再出现缺口提示**：原来那句「缺口票照实印」的样例（`sz000001` 的分钟只到
   2001-12-31）已被 1.0.0 的全量回填补全，真退市票（`sh600005`）自己的整段也是完整的 ——
   两种票都必须**不印**那句话。文案逐字仍由 `test_view_cursor.py`（合成缺口库）与
   `test_minute_full.py`（裁剪分支）钉着。

开局用 `train.start` 命令点票（不是鼠标）：真实用户靠池子随机抽，而这几条判据要**指定**
一张分钟完整、且段首有分钟数据的票。除此之外一律真点击（周期按钮、缩放按钮），断言走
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
REPORT = ROOT / "analysis" / "reports" / "minute_full_live.json"
#: 1.0.0 全量回填**之前**的缺口样例：那时它是 `该票分钟数据 2000-01-04 ~ 2001-12-31`。
#: 回填后它也有全程分钟（2000-01-04 ~ 2026-02-27）—— 现在只用来证「**不该**再印那句话」。
FORMER_GAP_CODE = "sz000001"
#: 真退市票（`tools/scan_lib.py` 的 B 名单里的一只）：末根 2017-01-23。
#: **不是缺陷**（它自己那一段分钟是完整的），所以同样不该印缺口提示。
DELISTED_CODE = "sh600005"
FULL_CODE = "sh600004"         # 真库：日线 / 分钟都从 2003-04-28 起，26 万根 5 分钟
NOTE = '[data-test="chart.minute_note"]'
SVG = "document.querySelector('svg.chart-svg')"
PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-minute-full")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=SEED,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


# ---------------------------------------------------------------- 工具

def wait(app: uiapp.App, pred, timeout: float = 8.0) -> bool:
    return app.wait_until(pred, timeout=timeout)


def open_ticket(app: uiapp.App, code: str, **args) -> dict:
    """开一局指定票（别的用例留下的局先收掉）。"""
    if app.snapshot()["phase"] != "idle":
        app.command("train.finish", {"choice": "abandon"})
        assert wait(app, lambda: app.snapshot()["phase"] == "idle", 20), "上一局没收拾干净"
    payload = {"cash": 100000, "span_days": 313, "allow_short": False,
               "hide_date": False, "hide_name": True,
               "random_pick": False, "symbol": code}
    payload.update(args)
    app.command("train.start", payload)
    assert wait(app, lambda: app.snapshot()["phase"] == "training", 20), "开局没进训练态"
    assert wait(app, lambda: app.eval_js("document.body.dataset.screen") == "live", 20), \
        "开局没切到实战屏"
    return app.snapshot()


def to_period(app: uiapp.App, period: str) -> dict:
    """真点周期按钮，并等到**界面自己**把那一段画出来（`data-period` 由重画写入）。"""
    app.click("chart.period." + period)
    assert wait(app, lambda: app.snapshot()["chart"]["period"] == period, 20), \
        "切到 %s 没生效" % period
    assert wait(app, lambda: app.eval_js(SVG + ".getAttribute('data-period')") == period,
                20), "%s 那一帧没画出来（首帧白屏）" % period
    return app.snapshot()


def day_of(stamp: str) -> int:
    """快照里的 `t`（`YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM`）→ 8 位日期。"""
    text = str(stamp).replace("-", "").replace(":", "").replace(" ", "")
    return int(text[:8])


def painted(app: uiapp.App) -> dict:
    """画布上的读数：根数 / 屏幕列数 / 蜡烛与影线的节点数。"""
    return app.eval_js(
        "(() => {var s = %s; return {count: Number(s.getAttribute('data-count')),"
        " columns: Number(s.getAttribute('data-columns')),"
        " rects: s.querySelectorAll('rect').length,"
        " lines: s.querySelectorAll('line').length};})()" % SVG)


def note_state(app: uiapp.App) -> dict:
    """提示条的三件事：文案 / hidden / 真的看得见（宽高 > 1px）。"""
    got = app.eval_js(
        "(function(){var el=document.querySelector(%s);"
        "if(!el) return null; var r=el.getBoundingClientRect();"
        "return {text:(el.textContent||'').trim(), hidden:!!el.hidden,"
        " visible:(!el.hidden && r.width>1 && r.height>1)};})()" % json.dumps(NOTE))
    assert got is not None, "界面上没有 %s 这个钩子" % NOTE
    return got


# ---------------------------------------------------------------- 1/2 八个级别与整段

def test_eight_periods_draw_the_same_range_and_never_blank(app):
    """判据 1/2：8 个级别来回切，每一帧都画得出来，首尾日期同一段。"""
    open_ticket(app, FULL_CODE)
    daily = app.snapshot()["chart"]["bars"]
    first, last = day_of(daily[0]["t"]), day_of(daily[-1]["t"])
    seen: dict[str, tuple[int, int]] = {}
    counts: dict[str, int] = {}
    for period in PERIODS:
        span = to_period(app, period)
        bars = span["chart"]["bars"]
        assert bars, "%s 一根都没有" % period
        drawn = painted(app)
        assert drawn["rects"] > 0 and drawn["lines"] > 0, \
            "%s 一帧都没画（白屏）：%r" % (period, drawn)
        assert day_of(bars[-1]["t"]) == last, "%s 的末根不是游标日" % period
        head = day_of(bars[0]["t"])
        seen[period] = (head, last)
        counts[period] = len(bars)
        if period in ("5m", "15m", "30m", "60m", "120m"):
            assert head == first, "%s 的起点不是开局第一根 %r" % (period, first)
        else:
            assert first <= head <= last, "%s 的起点不在这一局里" % period
    assert seen["5m"] == seen["15m"] == seen["30m"] == seen["60m"] == seen["120m"]
    # 5 分钟后回到日线：还是同一天开头、同一天结尾
    back = to_period(app, "1d")
    assert day_of(back["chart"]["bars"][0]["t"]) == first
    assert day_of(back["chart"]["bars"][-1]["t"]) == last

    payload = {"name": "minute_full_live", "code": FULL_CODE,
               "lib": "真资源库（绝对路径不入库：评审 A6）",
               "first_day": first, "last_day": last,
               "bars": {period: counts[period] for period in PERIODS},
               "range": {period: [seen[period][0], seen[period][1]] for period in PERIODS},
               "note": "只放可复现的读数：墙钟、随机种子与绝对路径不进库（评审 A6）"}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print("[minute-full] 8 个级别的首尾日期：%s；报告 %s"
          % (json.dumps(seen, ensure_ascii=False), REPORT))


def test_full_zoom_starts_on_the_first_bar_of_the_game(app):
    """判据 2：5 分档 100% 时最左一列 = 开局第一根所在的那一天（不是「最近十来个交易日」）。

    票 19 起「100%」说的是**已揭示的真根数**（`zoom.total` / `chart.frame.total`），
    而 `chart.bars` 是这一帧的**图元**（一列最多盖 `frame.every` 根）：`len(bars) ==
    frame.bars`，真根数读 `frame.total`。所以「最左一根」判的是日期 —— 图元的时间戳是
    组内末根，同一天里仍落在**开局第一天**。
    """
    open_ticket(app, FULL_CODE)
    first = day_of(app.snapshot()["chart"]["bars"][0]["t"])
    span = to_period(app, "5m")
    chart = span["chart"]
    zoom, frame, bars = chart["zoom"], chart["frame"], chart["bars"]
    assert zoom["visible"] == zoom["total"] == frame["total"], "100% = 开局至今全部已揭示"
    assert len(bars) == frame["bars"], "`chart.bars` 的条数是图元数（票 19）"
    assert day_of(bars[0]["t"]) == first, "最左一列不是开局第一根那一天"
    assert frame["total"] > 10_000, (
        "整段应有上万根（票 19 的左侧上下文封顶 `CONTEXT_BARS` 300 天 → 5 分钟约 1.4 万根；"
        "实际 %d 根）" % frame["total"])
    assert frame["every"] * len(bars) >= frame["total"], "图元盖不住整段"
    # 缩到最左之后再按一次缩小：范围不变（没有「再往左拉一屏」）
    app.click("chart.zoom.out")
    assert wait(app, lambda: app.snapshot()["chart"]["zoom"]["visible"] == frame["total"], 20)
    after = app.snapshot()["chart"]
    assert after["frame"] == frame and after["bars"][0]["t"] == bars[0]["t"], \
        "按缩小改了数据范围"


def test_a_dense_minute_chart_paints_columns_not_bars(app):
    """判据 3：步长 < 1px 时按屏幕列合并 —— 节点数跟列数走，不跟根数走。

    票 19 之后合并点在**内核**：14 401 根真 bar 先并成 ≤`FRAME_COLUMNS` 个图元
    （`chart.frame.every` = 13），界面一格一根地画（步长回到 ≥1px，`compact` 走不到）。
    所以「根数 → 列数」这条判据读 `frame.total / frame.bars`：节点数不跟真根数走，
    而是跟一屏的列数走。
    """
    open_ticket(app, FULL_CODE)
    span = to_period(app, "5m")
    chart = span["chart"]
    frame = chart["frame"]
    drawn = painted(app)
    assert drawn["count"] == len(chart["bars"]) == frame["bars"], "`data-count` 应是图元数"
    assert drawn["columns"] > 0 and drawn["columns"] < 2000, \
        "几何列数应在一屏的量级（实际 %r）" % drawn["columns"]
    assert frame["bars"] * 4 < frame["total"], (
        "一根不到 1px 却没按列合并：%d 根真 bar 画了 %d 个图元"
        % (frame["total"], frame["bars"]))
    assert drawn["rects"] <= drawn["columns"] + 40, \
        "蜡烛节点数应当 ≈ 列数（%d），实际 %d —— 还在逐根建节点" % (
            drawn["columns"], drawn["rects"])


# ---------------------------------------------------------------- 4 缺口提示

def test_no_gap_note_on_the_real_library_after_the_backfill(app):
    """回填后真库**没有缺口票**：历史缺口样例与真退市票都不印那句话。

    这条原来断言「缺口票切 15 分照实印 `该票分钟数据 2000-01-04 ~ 2001-12-31`」。1.0.0 的
    全量回填把那 1,043 只补全后，真库上 `minute_range.last` 只剩 261 只真退市 / 停牌，
    而它们**自己的整段是完整的** —— 于是这条提示在真库上不该出现。文案逐字仍由
    `test_view_cursor.py::test_minute_note_reports_the_real_coverage_when_the_window_is_not_covered`
    （合成缺口库）与 `test_minute_full.py::test_over_budget_keeps_the_tail_and_says_so`
    （裁剪分支）钉着；这里钉的是「补全之后不会再闪出来」。
    """
    for code in (FORMER_GAP_CODE, DELISTED_CODE):
        got = open_ticket(app, code)
        assert got["chart"]["minute_note"] is None, "回填后真库不该再有缺口提示：%s" % code
        span = to_period(app, "15m")
        assert span["chart"]["minute_note"] is None, "切周期也不许编：%s" % code
        assert wait(app, lambda: note_state(app)["visible"] is False, 20), \
            "提示条不许上屏：%s" % code
        assert note_state(app)["text"] == "", "DOM 上不许留着那句话：%s" % code


def test_a_complete_ticket_has_no_note_on_any_period(app):
    """完整票在 8 个级别上都不印提示（回填后真库没有「有缺口的完整票」这种东西了）。

    原版还在这里断言「缺口票切回日线收起」—— 那需要一个真的缺口票，回填后真库上已经
    不存在（见上一条）；「切日线收起」这一跳由 `test_minute_full.py` 的裁剪分支覆盖。
    """
    open_ticket(app, FULL_CODE)
    assert app.snapshot()["chart"]["minute_note"] is None
    for period in PERIODS:
        assert to_period(app, period)["chart"]["minute_note"] is None, period
        assert wait(app, lambda: note_state(app)["visible"] is False, 20), \
            "%s 上不该有提示条" % period
        assert note_state(app)["text"] == ""

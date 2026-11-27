# -*- coding: utf-8 -*-
"""票 07 · 分钟懒加载（内核半边）：缩到最左再往左拉，一屏一屏往前取。

判据（票面 4 条 checkbox 里跟内核有关的三条）：

1. 15 分下**缩到最左**（100% = 看得见全部已取）还能继续往前拉：再拉一下多取一屏，
   图左边界往回走、右边界（视图根）不动、还是 100%，**任何一下都不许白屏**；
2. 拉到这一局的起点就停住：根数不再涨、不报错、也不重复读库；
3. 拉一屏的耗时可测：`chart.load_ms`（`docs/03` §7，票 07 只增不改）记这一下取数的
   墙钟毫秒；把资源库拖慢到 0.62 s，它必须跟着越过 0.5 s，并落进
   `analysis/reports/minute_lazy.json`（字段名 `threshold_ms` / `over_threshold`；
   墙钟本身只印 stdout，不进库 —— 评审 A6）。

第 4 条（切回日线提示消失）是界面那半边，在 `test_minute_lazy_ui.py`。

根数真值全部手算，不读实现里的中间量：

* 基础窗口 = `live.MINUTE_CONTEXT_BARS`（480 根 = 15 分的 30 个交易日，`docs/02` §4
  「往左翻 ≥ 240 根」的缓冲）；当日只揭示第 1 根，所以图上先看到 480 − (16 − 1) = 465 根；
* 一次拉取 = 现在看得见的那些根（一屏），按整天取整：**至少多一屏，最多多两天**；
* 拉到「这一局已揭示的天数」为止（`Session.bars` 的长度），再拉不动。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from juejinshu.data.pack import Bar
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from sample_bars import _minutes_of_session, daily

pytestmark = pytest.mark.kernel

#: `docs/04` §4.1 的 15 分钟桶：一天 16 根
PER_DAY = {"5m": 48, "15m": 16, "30m": 8, "60m": 4, "120m": 2}
ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "analysis" / "reports" / "minute_lazy.json"
THRESHOLD_MS = 500
BASE_BARS = live.MINUTE_CONTEXT_BARS
FIRST_VIEW = BASE_BARS - (PER_DAY["15m"] - 1)      # 480 − 15 = 465（当日只揭示第 1 根）


# ---------------------------------------------------------------- 假资源库

def _build_minutes(dailies: list[Bar]) -> list[Bar]:
    """每个交易日 48 根 5 分钟（与 `test_view_cursor` 同一份造法：收盘对齐当日日线）。"""
    times = _minutes_of_session(48)
    out: list[Bar] = []
    for bar in dailies:
        prev = bar.open
        for index, time in enumerate(times):
            close = bar.close if index == len(times) - 1 else round(
                prev + (bar.close - prev) * 0.1, 4)
            out.append(Bar(bar.date, time, prev, max(prev, close) + 0.01,
                           min(prev, close) - 0.01, close, 1000.0, prev, 1))
            prev = close
    return out


class FakeLib:
    """够 `blind.pick` 与 8 周期用：`stocks()` / `daily_bars()` / `minute_bars()`。

    `delay_ms` 是「这一下读库有多慢」的旋钮：0.5 s 的门要能被验证，就不能只靠真库的
    实际速度（那在本机是几毫秒，门等于永远走不到）。
    `no_minutes=True` 造一只「这段窗口里一根分钟 K 都没有」的票（缺口票的极端情形）。
    """

    def __init__(self, code: str = "sh600000", days: int = 900,
                 delay_ms: float = 0.0, no_minutes: bool = False,
                 minute_range: tuple[int, int] | None = None) -> None:
        self.code = code
        self.daily = daily(days)
        self._minute = [] if no_minutes else _build_minutes(self.daily)
        self.delay_ms = float(delay_ms)
        self.no_minutes = bool(no_minutes)
        self.reads = 0
        self.path = "C:/fake/resource_lib"
        self._range = minute_range or (self.daily[0].date, self.daily[-1].date)

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self.code, "name": "浦发银行", "market": "sh"}]

    def summary(self) -> dict:
        return {"symbols": 1, "daily_start": "2020-01-02", "daily_end": "2023-06-30",
                "minute_start": "2020-01-02", "minute_end": "2023-06-30",
                "resource_path": str(self.path), "bytes": 1}

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self.daily) if code == self.code else []

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list[Bar]:
        if code != self.code:
            return []
        self.reads += 1
        if self.delay_ms:
            time.sleep(self.delay_ms / 1000.0)
        lo = hi = None
        if day is not None:
            lo = hi = int(str(day).replace("-", ""))
        else:
            if start is not None:
                lo = int(str(start).replace("-", ""))
            if end is not None:
                hi = int(str(end).replace("-", ""))
        return [bar for bar in self._minute
                if (lo is None or bar.date >= lo) and (hi is None or bar.date <= hi)]

    def minute_ranges(self) -> dict[str, tuple[int, int]]:
        return {self.code: self._range}


# ---------------------------------------------------------------- 夹具

@pytest.fixture()
def ctx(tmp_path):
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(),
                                seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


@pytest.fixture()
def slow_ctx(tmp_path):
    """读一次库 0.62 s：拉一屏必然越过 0.5 s 的门。"""
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run",
                                resource_lib=FakeLib(delay_ms=620.0), seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


@pytest.fixture()
def gap_ctx(tmp_path):
    """缺口票：这段窗口里一根分钟 K 都没有（资源库只报 2000-01-04 ~ 2001-12-31）。"""
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(
        root=tmp_path / "run", seed=20260101,
        resource_lib=FakeLib(no_minutes=True, minute_range=(20000104, 20011231)))
    yield context
    bridge._HANDLERS.update(saved)


def snap(ctx) -> dict:
    return api.snapshot(ctx)


def open_session(ctx, **args) -> dict:
    payload = {"cash": 100000, "span_days": 313, "allow_short": False,
               "hide_date": False, "hide_name": True, "random_pick": False,
               "symbol": "sh600000"}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return snap(ctx)


def switch(ctx, period: str) -> dict:
    bridge.dispatch(ctx, "chart.period", {"period": period})
    return snap(ctx)


def pull(ctx) -> dict:
    """「缩到最左再往左拉一下」= 已经 100% 时再按一次缩小。"""
    bridge.dispatch(ctx, "chart.zoom", {"delta": 1})
    return snap(ctx)


# ---------------------------------------------------------------- 1 再往左拉

def test_pulling_left_at_the_left_edge_loads_another_screen(ctx):
    """判据 1：100% 之后再拉一下 → 多取一屏，左边界往回走、右边界不动、不白屏。"""
    open_session(ctx)
    got = switch(ctx, "15m")
    zoom = got["chart"]["zoom"]
    bars = got["chart"]["bars"]
    assert len(bars) == FIRST_VIEW, "初始窗口 480 根，当日只揭示第 1 根 → 465"
    assert zoom["visible"] == zoom["total"] == len(bars), "初始就是最左（100%，看得见全部已取）"
    oldest, newest = bars[0]["t"], bars[-1]["t"]

    got = pull(ctx)
    after = got["chart"]["bars"]
    zoom_after = got["chart"]["zoom"]
    grown = len(after) - len(bars)
    assert grown > 0, "再往左拉要多取一屏，不是原地不动"
    assert grown >= zoom["visible"], "至少多一屏（一屏 = 拉之前看得见的那些根）"
    assert grown <= zoom["visible"] + 2 * PER_DAY["15m"], "按整天取整：最多多两天"
    assert after[0]["t"] < oldest, "新取的那一屏在左边"
    assert after[-1]["t"] == newest, "右边界不动：还是视图根"
    assert zoom_after["visible"] == zoom_after["total"] == len(after), "拉完仍是 100%"
    assert zoom_after["pct"] == 100.0


def test_every_pull_keeps_earlier_context_and_the_same_tail(ctx):
    """连拉两次：左边界一次比一次早，末根始终是同一根（视图根没被推走）。"""
    open_session(ctx)
    switch(ctx, "15m")
    tail = snap(ctx)["chart"]["bars"][-1]
    edges = [snap(ctx)["chart"]["bars"][0]["t"]]
    lengths = [len(snap(ctx)["chart"]["bars"])]
    for _ in range(2):
        got = pull(ctx)
        bars = got["chart"]["bars"]
        edges.append(bars[0]["t"])
        lengths.append(len(bars))
        assert bars[-1] == tail, "拉历史不改视图根"
    assert lengths[0] < lengths[1] < lengths[2], "每次都比上一次多：%r" % (lengths,)
    assert edges[0] > edges[1] > edges[2], "左边界一次比一次早：%r" % (edges,)


def test_a_pull_never_touches_the_cursor_or_the_book(ctx):
    """懒加载只动「取了多远」：交易游标、视图游标、账本一个都不许动。"""
    open_session(ctx, allow_short=True)
    switch(ctx, "15m")
    before = snap(ctx)
    got = pull(ctx)
    assert len(got["chart"]["bars"]) > len(before["chart"]["bars"]), "这一下真的取了数"
    assert got["session"]["index"] == before["session"]["index"]
    assert got["chart"]["view"] == before["chart"]["view"]
    assert got["account"] == before["account"]


# ---------------------------------------------------------------- 2 起点停住

def test_pulls_stop_at_the_session_start_without_blanking(ctx):
    """判据 1 的边界：拉到这一局的起点就停住，根数不再涨，也不报错、不白屏。"""
    open_session(ctx)
    switch(ctx, "15m")
    lengths = [len(snap(ctx)["chart"]["bars"])]
    for _ in range(12):
        got = pull(ctx)
        bars = got["chart"]["bars"]
        assert bars, "拉到最左也不许白屏"
        assert got["chart"]["zoom"]["visible"] == len(bars), "每次拉完都是 100%"
        lengths.append(len(bars))
    days = len(live.current_session(ctx).bars)
    assert lengths[1] > lengths[0], "第一下就要真的多取一屏：%r" % (lengths,)
    assert lengths == sorted(lengths), "根数单调不减：%r" % (lengths,)
    assert lengths[-1] <= days * PER_DAY["15m"], "不会取到「已揭示的日子」以外"
    assert lengths[-1] == lengths[-2] == lengths[-3], \
        "到这一局的起点就停住（后几次不再变）：%r" % (lengths,)


def test_the_next_bar_still_advances_after_a_pull(ctx):
    """拉完历史再按「下一根」照样往前走（懒加载不抢视图游标的活）。"""
    open_session(ctx)
    got = switch(ctx, "15m")
    per_day = got["chart"]["view"]["bars_in_day"]
    pull(ctx)
    got = snap(ctx)
    base = len(got["chart"]["bars"])
    index_before = got["chart"]["view"]["index"]
    bridge.dispatch(ctx, "replay.next", {})
    after = snap(ctx)
    assert after["chart"]["view"]["index"] == index_before + 1
    assert after["chart"]["view"]["bars_in_day"] == per_day
    assert len(after["chart"]["bars"]) == base + 1, "推一根只多这一根"


# ---------------------------------------------------------------- 3 耗时

def test_the_pull_is_measured_in_chart_load_ms(ctx):
    """判据 4：`chart.load_ms` 记这一下取数的墙钟毫秒；没拉过时是 0。"""
    open_session(ctx)
    assert snap(ctx)["chart"]["load_ms"] == 0, "还没拉过：0（不是 None，界面不用判空）"
    switch(ctx, "15m")
    assert snap(ctx)["chart"]["load_ms"] == 0, "切周期不算拉"
    got = pull(ctx)
    assert isinstance(got["chart"]["load_ms"], int)
    assert 0 <= got["chart"]["load_ms"] < THRESHOLD_MS, \
        "假库在内存里，拉一屏不该慢：%r ms" % (got["chart"]["load_ms"],)


def test_a_slow_library_shows_a_number_over_the_half_second_threshold(slow_ctx):
    """判据 4 的牙齿：读库拖到 0.62 s，`chart.load_ms` 必须跟着越过 500。"""
    open_session(slow_ctx)
    switch(slow_ctx, "15m")
    base = len(snap(slow_ctx)["chart"]["bars"])
    got = pull(slow_ctx)
    ms = got["chart"]["load_ms"]
    assert ms >= THRESHOLD_MS, "读库 620 ms，快照里却只有 %r ms（没测或测错了）" % (ms,)
    assert ms < 5000, "别把整个用例的墙钟算进来：%r ms" % (ms,)
    assert len(got["chart"]["bars"]) > base


def test_the_screen_load_lands_in_a_report_with_the_threshold(ctx, slow_ctx, tmp_path):
    """判据 4 的落点：报告里给字段名与判据值，超过 0.5 s 时一眼能看出来。

    字段（`analysis/reports/minute_lazy.json`）：
      `threshold_ms` / `samples[].over_threshold` / `samples[].bars_before|bars_after`

    **报告必须幂等**（评审 A6）：这份文件在库里当证据，所以只能放**每次跑都一样**的值。
    墙钟（`screen_load_ms`）与绝对路径一律不进文件 —— 它们每次跑都不同，写进去就是
    「跑一遍 `pytest` 工作树必脏」，而 `gate.json` 的 `dirty` 非 0 会让整份报告作废
    （`docs/05` §1「报告钉 SHA」）。实测毫秒仍打在 stdout（跟着 pytest 输出走）。
    """
    samples = []
    for ctx_one, label in ((ctx, "fake-fast"), (slow_ctx, "fake-slow")):
        open_session(ctx_one)
        got = switch(ctx_one, "15m")
        before = len(got["chart"]["bars"])
        after = pull(ctx_one)
        ms = int(after["chart"]["load_ms"])
        samples.append({"lib": label, "period": "15m",
                        "bars_before": before, "bars_after": len(after["chart"]["bars"]),
                        "threshold_ms": THRESHOLD_MS,
                        "over_threshold": ms >= THRESHOLD_MS})
        print("[minute-lazy] %s：这一下读库 %d ms（%s 门槛 %d）"
              % (label, ms, "越过" if ms >= THRESHOLD_MS else "未越过", THRESHOLD_MS))

    payload = {"name": "minute_lazy", "threshold_ms": THRESHOLD_MS,
               "period": "15m", "screen": "现在看得见的根数（按整天取整）",
               "note": "只放可复现的读数：墙钟与绝对路径不进库（评审 A6）",
               "samples": samples}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print("[minute-lazy] 报告 %s：%s" % (REPORT, json.dumps(samples, ensure_ascii=False)))

    fast, slow = samples
    assert fast["over_threshold"] is False
    assert slow["over_threshold"] is True, "慢库那一条必须在报告里标成越过 0.5 s"


# ---------------------------------------------------------------- 4 边界

def test_switching_period_forgets_the_lazy_window(ctx):
    """换周期不继承上一级的懒加载深度（回到该周期的默认窗口）。"""
    open_session(ctx)
    switch(ctx, "15m")
    pull(ctx)
    assert len(snap(ctx)["chart"]["bars"]) > FIRST_VIEW
    back = switch(ctx, "1d")
    assert back["chart"]["period"] == "1d"
    again = switch(ctx, "15m")
    assert len(again["chart"]["bars"]) == FIRST_VIEW, "切回 15 分从默认窗口重新开始"


def test_daily_period_never_loads_anything_extra(ctx):
    """日/周/月没有「更早的一屏」可拉：100% 再按缩小仍是原地不动。"""
    open_session(ctx)
    got = snap(ctx)
    bars = got["chart"]["bars"]
    assert got["chart"]["zoom"]["visible"] == len(bars) == got["chart"]["zoom"]["total"]
    after = pull(ctx)
    assert len(after["chart"]["bars"]) == len(bars), "日线不因为按缩小去读分钟数据"
    assert after["chart"]["load_ms"] == 0
    assert after["chart"]["zoom"]["visible"] == len(bars)


def test_a_complete_ticket_still_has_no_note_after_pulling(ctx):
    """完整票（分钟覆盖整段窗口）再往左拉也不冒出提示；两个分区的形状不变。"""
    open_session(ctx)
    switch(ctx, "15m")
    got = pull(ctx)
    assert got["chart"]["minute_note"] is None
    assert set(got["chart"]["zoom"]) == {"visible", "total", "pct"}
    assert set(got["chart"]["view"]) == {"period", "index", "day",
                                         "bars_in_day", "at_day_end"}


def test_a_gap_ticket_cannot_pull_and_keeps_its_note(gap_ctx):
    """缺口票（这段窗口一根分钟 K 都没有）：拉不动、不白屏、也不把提示吃掉。

    「没有更早的可拉」和「拉到了起点」是同一件事的两端：两种都不许报错，也不许把
    `load_ms` 记成一个假的动作（一次库都没读）。
    """
    got = open_session(gap_ctx)
    assert got["chart"]["minute_note"] == "该票分钟数据 2000-01-04 ~ 2001-12-31"
    assert switch(gap_ctx, "15m")["chart"]["bars"] == [], "这段窗口确实没有分钟数据"
    after = pull(gap_ctx)
    assert after["chart"]["bars"] == []
    assert after["chart"]["load_ms"] == 0, "没得拉就不该记一次耗时"
    assert after["chart"]["minute_note"] == "该票分钟数据 2000-01-04 ~ 2001-12-31"

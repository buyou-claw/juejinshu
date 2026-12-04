# -*- coding: utf-8 -*-
"""票 01 · 分钟档全量（`adr/0020`）：8 个级别与日线同区间。

票面的判据里跟内核有关的三条，一条一条钉住：

1. **起点**：5 分档缩到 100% 时，`chart.bars[0]` 的日期 = **开局第一根**（日线图最左
   那根）；根数 = 已揭示交易日 × 当日根数（半天市按实际，末段只到视图根）；
2. **8 个级别同区间**：来回切 8 个级别，首尾日期不变（分钟起点 = 日线起点，末根 =
   视图/游标日；周/月的首根是首组的结束日，落在同一个 ISO 周 / 月份里）；
3. **没有懒加载了**：100% 之后按缩小只改「看得见几根」，不取数、不改范围、不记耗时
   （`chart.load_ms` 已删）；
4. **预算**：根数上限 `MINUTE_BARS_LIMIT`（200 000），超了只留尾部（更早的分钟不取），
   并在 `chart.minute_note` 里说一句 —— 图不许假装左边界就是开局第一根。

真值全部来自「已揭示的日线」与 `docs/04` §4.1 的桶表（下面的 `PER_DAY` 就是那张表），
不读实现里的中间量。假资源库 = 200 根日线 + 每天 48 根 5 分钟，不碰 7 GB 真库。
"""
from __future__ import annotations

import datetime

import pytest

from juejinshu.data.pack import Bar
from juejinshu.domain import periods
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

from sample_bars import _minutes_of_session, daily

pytestmark = pytest.mark.kernel

#: `docs/04` §4.1 的桶表：每个交易日几根
PER_DAY = {"5m": 48, "15m": 16, "30m": 8, "60m": 4, "120m": 2}
#: 票面建议的根数上限（`adr/0020` 决定 3）
LIMIT = 200_000


# ---------------------------------------------------------------- 假资源库

def _build_minutes(dailies: list[Bar]) -> list[Bar]:
    """每个交易日 48 根 5 分钟（收盘对齐当日日线收盘，与其它分钟用例同一份造法）。"""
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
    """`stocks()` / `daily_bars()` / `minute_bars()` / `minute_ranges()` 四个口。

    `days` 故意小（200 根日线 = 最多 9,600 根 5 分钟）：判据要的是「整段」，不是「大」；
    整段真跑 15,000 根会让这条用例变成几秒，快车道不该为它买单。
    """

    def __init__(self, code: str = "sh600000", days: int = 200) -> None:
        self.code = code
        self.daily = daily(days)
        self._minute = _build_minutes(self.daily)
        self.path = "C:/fake/resource_lib"

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self.code, "name": "浦发银行", "market": "sh"}]

    def summary(self) -> dict:
        return {"symbols": 1, "daily_start": "2020-01-02", "daily_end": "2020-10-09",
                "minute_start": "2020-01-02", "minute_end": "2020-10-09",
                "resource_path": str(self.path), "bytes": 1}

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self.daily) if code == self.code else []

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list[Bar]:
        if code != self.code:
            return []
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
        return {self.code: (self.daily[0].date, self.daily[-1].date)}


@pytest.fixture()
def ctx(tmp_path):
    saved = dict(bridge._HANDLERS)
    context = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(),
                                seed=20260101)
    yield context
    bridge._HANDLERS.update(saved)


# ---------------------------------------------------------------- 工具

def snap(ctx) -> dict:
    return api.snapshot(ctx)


def open_session(ctx, **args) -> dict:
    payload = {"cash": 100000, "span_days": 30, "allow_short": False,
               "hide_date": False, "hide_name": True, "random_pick": False,
               "symbol": "sh600000"}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return snap(ctx)


def switch(ctx, period: str) -> dict:
    bridge.dispatch(ctx, "chart.period", {"period": period})
    return snap(ctx)


def zoom(ctx, **args) -> dict:
    bridge.dispatch(ctx, "chart.zoom", args)
    return snap(ctx)


def press(ctx, times: int = 1) -> dict:
    for _ in range(times):
        bridge.dispatch(ctx, "replay.next", {})
    return snap(ctx)


def _bar_date(bar: dict) -> int:
    """快照里那一根的日期（`t` 形如 `YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM`）。"""
    text = str(bar["t"]).replace("-", "").replace(":", "").replace(" ", "")
    return int(text[:8])


def _iso_week(date: int) -> tuple[int, int]:
    day = datetime.date(date // 10000, (date // 100) % 100, date % 100)
    iso = day.isocalendar()
    return (iso[0], iso[1])


def _first_day(ctx) -> int:
    """开局第一根：日线图上最左那根（= 已揭示日线的第一根）。

    票 19：`chart.bars` 是一帧的图元，日线图左边界 = `live._revealed()`（已揭示 +
    `CONTEXT_BARS` 根左侧上下文）的第一根 —— 与 `chart.bars[0]` 同一个日期。
    """
    kept = live._revealed(live.current_session(ctx))
    return int(kept[0].date) if kept else 0


def _revealed_days(ctx) -> int:
    """日线图上那一段有几天（票 19 起 = 已揭示 + 左侧上下文，不再是「上市至今」）。"""
    return len(live._revealed(live.current_session(ctx)))


def _chart_total(got: dict) -> int:
    """这一帧「已经揭示」的真 bar 根数（票 19：`chart.frame.total`）。

    `chart.bars` 的**长度**从票 19 起是一帧的图元个数（见 `chart.frame`），
    不是已揭示根数 —— 判「整段」要读 `frame.total`，判「画几根」才读 `len(bars)`。
    """
    return int(got["chart"]["frame"]["total"])


# ---------------------------------------------------------------- 1 起点

def test_five_minute_at_full_zoom_starts_on_the_first_bar_of_the_game(ctx):
    """判据 1：5 分档 100% 时最左一根 = 开局第一根，根数 = 已揭示交易日 × 48。

    旧实现（票 07 的懒加载）在这里只有最近 480 根、起点在游标日之前的第 11 个交易日，
    所以这一条在旧代码上是红的 —— 它钉的就是「整段」这件事本身。
    """
    open_session(ctx)
    first, days = _first_day(ctx), _revealed_days(ctx)
    got = switch(ctx, "5m")
    bars, view_zoom = got["chart"]["bars"], got["chart"]["zoom"]
    assert bars, "5 分钟一根都没有"
    assert view_zoom["visible"] == view_zoom["total"] == _chart_total(got), \
        "100% = 开局至今全部已揭示（不是最近 480 根；票 19：真根数在 chart.frame.total）"
    assert _bar_date(bars[0]) == first, "最左一根必须是开局第一根 %r" % (first,)
    assert _bar_date(bars[-1]) == live.current_session(ctx).bar().date, "末根是视图根"
    # 根数：前 days-1 天整天，当日只到视图根（开局停在当日起点 → 1 根）
    assert _chart_total(got) == PER_DAY["5m"] * (days - 1) + got["chart"]["view"]["index"] + 1
    # 票 19：图元数 = 真根数按屏幕列合并后的那一份（100% 时一屏最多 `FRAME_COLUMNS` 个）
    frame = got["chart"]["frame"]
    assert len(bars) == frame["bars"] and frame["every"] >= 1
    assert len(bars) <= live.FRAME_COLUMNS + 2, "一帧的图元数不许超过屏宽列数"


def test_five_minute_at_day_end_is_exactly_days_times_48(ctx):
    """判据 1 的另一半：推到当日末根，根数 = 交易日 × 48（半天市按实际，这里全 48）。"""
    open_session(ctx)
    days = _revealed_days(ctx)
    switch(ctx, "5m")
    got = press(ctx, PER_DAY["5m"] - 1)          # 当日起点 → 当日末根
    bars = got["chart"]["bars"]
    assert got["chart"]["view"]["at_day_end"] is True
    assert _chart_total(got) == PER_DAY["5m"] * days, "末根 = 末根，一天不落 = %d 根" % (
        PER_DAY["5m"] * days)
    assert _bar_date(bars[0]) == _first_day(ctx)


# ---------------------------------------------------------------- 2 8 个级别

def test_all_eight_levels_share_the_same_range(ctx):
    """判据 2：8 个级别来回切，首尾日期不变（分钟与日线同一个左边界）。

    分钟 5 档逐字相同；日线同一条；周/月的首根是**首组的结束交易日**，所以钉「落在
    同一个 ISO 周 / 月份里」，末根一律 = 游标日。
    """
    open_session(ctx)
    first = _first_day(ctx)
    last = int(live.current_session(ctx).bar().date)
    seen: dict[str, tuple[int, int]] = {}
    for period in periods.PERIODS:
        got = switch(ctx, period)
        bars = got["chart"]["bars"]
        assert bars, "%s 一根都没有" % period
        head, tail = _bar_date(bars[0]), _bar_date(bars[-1])
        assert tail == last, "%s 的末根不是游标日" % period
        if period in ("5m", "15m", "30m", "60m", "120m", "1d"):
            assert head == first, "%s 的起点不是开局第一根" % period
        elif period == "1w":
            assert _iso_week(head) == _iso_week(first), "周线首根不在开局那一周里"
            assert first <= head <= last
        else:                                    # 1M
            assert head // 100 == first // 100, "月线首根不在开局那个月里"
            assert first <= head <= last
        seen[period] = (head, tail)
    # 转一圈再回来：5 分与 60 分的首尾日期同一个（票面判据原文）
    assert seen["5m"] == seen["60m"]
    assert switch(ctx, "5m")["chart"]["bars"][0]["t"] and seen["5m"][0] == first


def test_switching_back_and_forth_keeps_the_same_range(ctx):
    """5 分 → 60 分 → 5 分：首尾日期与根数都不变（只有清晰度会变）。"""
    open_session(ctx)
    five = switch(ctx, "5m")["chart"]["bars"]
    switch(ctx, "60m")
    again = switch(ctx, "5m")["chart"]["bars"]
    assert [_bar_date(again[0]), len(again)] == [_bar_date(five[0]), len(five)]
    assert again[-1] == five[-1]


def test_the_window_follows_the_cursor_day(ctx):
    """推进一天：分钟窗口的右边界跟着走到新的一天，左边界一厘米不动。"""
    open_session(ctx)
    first = _first_day(ctx)
    switch(ctx, "15m")
    press(ctx, PER_DAY["15m"])                    # 推到当日末根 + 1 → 换日
    got = snap(ctx)
    bars = got["chart"]["bars"]
    day = live.current_session(ctx).bar().date
    assert _bar_date(bars[0]) == first, "左边界还是开局第一根"
    assert _bar_date(bars[-1]) == day, "右边界跟着交易游标走"
    # 新的一天只揭到当日起点：前 days-1 天整天 + 1（票 19：真根数看 chart.frame.total）
    assert _chart_total(got) == PER_DAY["15m"] * (_revealed_days(ctx) - 1) + 1


# ---------------------------------------------------------------- 3 没有懒加载

def test_zooming_out_at_full_zoom_changes_only_the_visible_count(ctx):
    """判据 3：100% 之后再按缩小 —— 不取数、不改范围，`chart.load_ms` 这一族已删。"""
    open_session(ctx)
    got = switch(ctx, "15m")
    bars = got["chart"]["bars"]
    assert got["chart"]["zoom"]["visible"] == _chart_total(got), "100%：可见 = 已揭示"
    assert "load_ms" not in got["chart"], "票 07 的 `chart.load_ms` 已经删掉"
    after = zoom(ctx, delta=1)
    assert after["chart"]["bars"] == bars, "范围不因为按缩小而变（没有懒加载再取一屏）"
    assert (after["chart"]["zoom"]["visible"] == _chart_total(after)
            == after["chart"]["zoom"]["total"])
    assert "load_ms" not in after["chart"]


def test_zooming_in_then_back_to_100_returns_the_whole_range(ctx):
    """放大只看尾部，回到 100% 又是整段（`chart.zoom.total` 按当前级别根数算）。"""
    open_session(ctx)
    got = switch(ctx, "5m")
    total, first = _chart_total(got), _bar_date(got["chart"]["bars"][0])
    zoomed = zoom(ctx, delta=-6)
    assert zoomed["chart"]["zoom"]["total"] == total, "总量按这一级的根数"
    assert zoomed["chart"]["zoom"]["visible"] < total, "放大：看得见的更少"
    # 票 19：放大不改「已揭示」范围（`frame.total` 不变），只把图元的粒度变细
    assert _chart_total(zoomed) == total, "快照仍给整段（渲染层裁视口）"
    assert zoomed["chart"]["frame"]["every"] <= got["chart"]["frame"]["every"]
    back = zoom(ctx, visible=total)
    assert back["chart"]["zoom"]["visible"] == back["chart"]["zoom"]["total"] == total
    assert _bar_date(back["chart"]["bars"][0]) == first


# ---------------------------------------------------------------- 4 预算

def test_the_budget_is_two_hundred_thousand_bars():
    """票面给的上限：200 000 根（`adr/0020` 决定 3）。"""
    assert live.MINUTE_BARS_LIMIT == LIMIT


def test_over_budget_keeps_the_tail_and_says_so(ctx, monkeypatch):
    """超预算：只留最近 N 根（更早的分钟不取），并在 `chart.minute_note` 里说一句。"""
    monkeypatch.setattr(live, "MINUTE_BARS_LIMIT", 100)
    open_session(ctx)
    got = switch(ctx, "5m")
    bars = got["chart"]["bars"]
    assert len(bars) == 100, "超了只留尾部 100 根，收到 %d 根" % len(bars)
    assert _bar_date(bars[-1]) == live.current_session(ctx).bar().date, "尾部 = 最新那根"
    note = got["chart"]["minute_note"]
    assert note and "更早" in note and "100" in note, "图上要说清「更早的没取」：%r" % (note,)


def test_a_full_window_has_no_note(ctx):
    """没超预算、分钟也盖住整段：一句提示都不给。"""
    open_session(ctx)
    got = switch(ctx, "15m")
    assert got["chart"]["minute_note"] is None

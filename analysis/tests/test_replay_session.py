# -*- coding: utf-8 -*-
"""票 05 · 域层：播放状态（playing/speed）与缩放窗口（zoom）。

判据（票面 3/4 + `docs/02` §7.1）：
* 播放/暂停/速度是**会话状态**，快照里读得到，速度只认 1/2/4；
* 缩放范围 = **30 根 ~ 全部已揭示**；百分比 = 全部已揭示 / 可见根数（整数）；
* 缩放**不改游标、不改数据**；
* 走到终点锁存 `expired`，且不再自动往前（播放自动停）。

期望值一律来自规格（`docs/02` §7.1 的 30 根下限与百分比公式、`docs/03` §5 的 1/2/4），
不把实现重算一遍：只断言「返回的 visible」与「返回的 pct」两个独立出口互相一致，
以及边界/单调性/不变式。
"""
from __future__ import annotations

import datetime
import sys

import pytest

from juejinshu.core.config import Settings
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar, DataPack
from juejinshu.domain.session import MIN_VISIBLE, Session, zoom_bounds

pytestmark = pytest.mark.domain


# ---------------------------------------------------------------- 假数据源

def _dates(n: int, first: int = 20240102) -> list[int]:
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def make_bars(n: int, first_close: float = 10.0) -> list[Bar]:
    out = []
    prev = first_close
    for date in _dates(n):
        close = round(prev * 1.01, 2)
        out.append(Bar(date, 0, round(prev * 1.002, 2), close + 0.05, round(prev * 0.995, 2),
                       close, 1000.0, prev, 1))
        prev = close
    return out


class FakeLib:
    def __init__(self, bars_by_code: dict[str, list[Bar]]) -> None:
        self._bars = bars_by_code

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": code, "name": code, "market": "sh"} for code in self._bars]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars.get(code, []))


class FakePack(DataPack):
    def __init__(self, lib: FakeLib) -> None:
        self.lib = lib

    def bars(self, symbol, period, start=None, end=None):
        return self.lib.daily_bars(symbol)


def settings(**kw) -> Settings:
    base = {"initial_cash": 100000.0, "span_days": 313}
    base.update(kw)
    return Settings(**base).validated()


@pytest.fixture()
def pack() -> FakePack:
    return FakePack(FakeLib({"sh600000": make_bars(900)}))


def opened(pack, **kw) -> Session:
    session = Session()
    session.open(settings(**kw), pack, seed=7)
    return session


def revealed(session: Session) -> int:
    return len(session.bars)


def expected_pct(visible: int, total: int) -> float:
    """`docs/02` §7.1：缩放百分比 = 全部已揭示根数 / 当前可见根数（整数百分比）。"""
    return float(round(total / visible * 100))


# ---------------------------------------------------------------- 播放状态

def test_play_pause_and_speed_are_session_state(pack):
    session = opened(pack)
    assert session.snapshot()["playing"] is False
    session.play()
    assert session.snapshot()["playing"] is True
    session.pause()
    assert session.snapshot()["playing"] is False
    session.set_speed(4)
    assert session.snapshot()["speed"] == 4
    assert session.snapshot()["playing"] is False, "调速不改变播放开关"


def test_speed_only_accepts_1_2_and_4(pack):
    session = opened(pack)
    for good in (1, 2, 4):
        session.set_speed(good)
        assert session.snapshot()["speed"] == good
    with pytest.raises(KernelError) as exc:
        session.set_speed(3)
    assert exc.value.code == "BAD_CHOICE"
    assert session.snapshot()["speed"] == 4, "坏速度不许改掉当前速度"


def test_play_and_pause_need_an_open_session():
    with pytest.raises(KernelError) as exc:
        Session().play()
    assert exc.value.code == "BAD_PHASE"
    with pytest.raises(KernelError) as exc:
        Session().pause()
    assert exc.value.code == "BAD_PHASE"


def test_reaching_the_end_auto_pauses_the_session(pack):
    """到期就停：播放不许一路推过终点（票面判据 1）。"""
    session = opened(pack, span_days=3)
    session.play()
    for _ in range(10):
        snap = session.next_bar()
    assert snap["expired"] is True
    assert snap["playing"] is False, "到终点要自动暂停"
    assert snap["index"] == snap["total"] - 1


def test_play_at_the_end_does_not_start(pack):
    session = opened(pack, span_days=3)
    for _ in range(5):
        session.next_bar()
    assert session.expired is True
    snap = session.play()
    assert snap["playing"] is False
    assert session.next_bar()["index"] == snap["index"], "到期后推进不越界"


# ---------------------------------------------------------------- 缩放窗口

def test_zoom_starts_at_all_revealed(pack):
    session = opened(pack)
    view = session.zoom_view()
    assert view["visible"] == revealed(session)
    assert view["total"] == revealed(session)
    assert view["pct"] == 100.0


def test_zoom_in_shows_fewer_bars_and_raises_the_percentage(pack):
    session = opened(pack)
    total = revealed(session)
    before = session.zoom_view()
    view = session.zoom(-1)                       # −1 = 放大一档（可见更少）
    assert view["visible"] < before["visible"]
    assert view["total"] == total
    assert view["pct"] == expected_pct(view["visible"], total)
    assert view["pct"] > 100.0
    # 再放大一档：继续变小、百分比继续变大
    again = session.zoom(-1)
    assert again["visible"] <= view["visible"]
    assert again["pct"] >= view["pct"]


def test_zoom_never_goes_below_thirty_bars(pack):
    session = opened(pack)
    for _ in range(60):
        session.zoom(-1)
    view = session.zoom_view()
    assert view["visible"] == max(MIN_VISIBLE, min(revealed(session), MIN_VISIBLE))
    assert view["visible"] == MIN_VISIBLE, "下限就是 30 根（docs/02 §7.1）"
    assert view["pct"] == expected_pct(MIN_VISIBLE, revealed(session))


def test_zoom_out_returns_to_every_revealed_bar(pack):
    session = opened(pack)
    for _ in range(5):
        session.zoom(-1)
    for _ in range(30):
        view = session.zoom(1)                    # +1 = 缩小一档（可见更多）
    assert view["visible"] == revealed(session), "上限 = 全部已揭示"
    assert view["pct"] == 100.0


def test_set_visible_clamps_into_the_range(pack):
    session = opened(pack)
    total = revealed(session)
    assert session.set_visible(1)["visible"] == MIN_VISIBLE
    assert session.set_visible(10 ** 6)["visible"] == total
    assert session.set_visible(total)["pct"] == 100.0
    mid = session.set_visible(10 ** 6)["total"] // 2
    view = session.set_visible(mid)
    assert view["visible"] == mid
    assert view["pct"] == expected_pct(mid, total)


def test_zoom_bounds_for_a_short_history():
    """已揭示不足 30 根时，下限跟着已揭示走（不能比已揭示还多）。"""
    assert zoom_bounds(10) == (10, 10)
    assert zoom_bounds(MIN_VISIBLE) == (MIN_VISIBLE, MIN_VISIBLE)
    assert zoom_bounds(122) == (MIN_VISIBLE, 122)


def test_zoom_never_touches_the_cursor_or_the_data(pack):
    session = opened(pack)
    index_before = session.snapshot()["index"]
    bars_before = [(b.date, b.close) for b in session.bars]
    cursor_before = session.cursor
    for step in (-1, -1, 1, -3, 4):
        session.zoom(step)
    assert session.snapshot()["index"] == index_before, "缩放不改游标"
    assert session.cursor == cursor_before
    assert [(b.date, b.close) for b in session.bars] == bars_before, "缩放不改数据"
    assert len(session.all_bars) == len(make_bars(900)), "整条日线也没被动过"


def test_advancing_after_zoom_keeps_the_window_and_grows_the_percentage(pack):
    session = opened(pack)
    for _ in range(60):
        session.zoom(-1)
    view = session.zoom_view()
    assert view["visible"] == MIN_VISIBLE
    total = view["total"]
    for _ in range(5):
        session.next_bar()
    after = session.zoom_view()
    assert after["visible"] == MIN_VISIBLE, "推进不重置用户的缩放"
    assert after["total"] == total + 5
    assert after["pct"] == expected_pct(MIN_VISIBLE, total + 5)


def test_a_new_session_resets_playback_and_zoom(pack):
    session = opened(pack)
    session.play()
    session.set_speed(2)
    session.zoom(-2)
    session.close()
    snap = session.open(settings(span_days=120), pack, seed=8)
    assert snap["playing"] is False and snap["speed"] == 1
    assert session.zoom_view()["pct"] == 100.0


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

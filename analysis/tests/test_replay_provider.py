# -*- coding: utf-8 -*-
"""票 05 · 内核：`replay.play/pause/speed` 与 `chart.zoom` 命令 + `chart.zoom` 分区。

判据（票面 1/2/3/5）：
* 三条推进路径（N / 空格 / 按钮）走的是**同一条** `replay.next`，播放只是状态；
* 速度只认 1/2/4，坏值报 `BAD_CHOICE`；
* `chart.zoom` 只改可见窗口：`session.index` 与 `chart.bars.length` 不变；
* `chart.zoom.visible ∈ [30, chart.bars.length]`，`pct` = 已揭示 / 可见（整数）；
* 快照永远只有已揭示的 bar（`chart.bars.length == index + 左侧上下文 + 1`）。

真值来自规格，不来自实现：边界（30 / 全量）与百分比公式都是 `docs/02` §7.1 的原文。
"""
from __future__ import annotations

import datetime
import sys
from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.domain import blind
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

pytestmark = pytest.mark.kernel


# ---------------------------------------------------------------- 假资源库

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
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": code, "name": code, "market": "sh"} for code in self._bars]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars.get(code, []))

    def summary(self) -> dict:
        return {"symbols": len(self._bars), "daily_start": "2024-01-02",
                "daily_end": "2026-02-27", "minute_start": "2024-01-02",
                "minute_end": "2026-02-27", "resource_path": str(self.path), "bytes": 1}


_SAVED = dict(bridge._HANDLERS)


@pytest.fixture()
def lib() -> FakeLib:
    return FakeLib({"sh600000": make_bars(900)})


@pytest.fixture()
def ctx(tmp_path, lib):
    context = api.KernelContext(root=tmp_path, resource_lib=lib)
    yield context
    bridge._HANDLERS.update(_SAVED)


def snap(ctx) -> dict:
    return api.snapshot(ctx)


def open_session(ctx, **args) -> dict:
    payload = {"cash": 100000, "span_days": 313, "allow_short": False,
               "hide_date": True, "hide_name": True, "random_pick": True}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return snap(ctx)


# ---------------------------------------------------------------- 播放

def test_play_and_pause_switch_the_snapshot_flag(ctx):
    open_session(ctx)
    assert snap(ctx)["session"]["playing"] is False
    bridge.dispatch(ctx, "replay.play", {})
    assert snap(ctx)["session"]["playing"] is True
    bridge.dispatch(ctx, "replay.pause", {})
    assert snap(ctx)["session"]["playing"] is False


def test_speed_command_only_takes_1_2_4(ctx):
    open_session(ctx)
    for speed in (2, 4, 1):
        bridge.dispatch(ctx, "replay.speed", {"speed": speed})
        assert snap(ctx)["session"]["speed"] == speed
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "replay.speed", {"speed": 5})
    assert exc.value.code == "BAD_CHOICE"
    assert snap(ctx)["session"]["speed"] == 1


def test_play_pause_and_speed_need_an_open_session(ctx):
    for cmd, args in (("replay.play", {}), ("replay.pause", {}),
                      ("replay.speed", {"speed": 2}), ("chart.zoom", {"delta": -1})):
        with pytest.raises(KernelError) as exc:
            bridge.dispatch(ctx, cmd, args)
        assert exc.value.code == "BAD_PHASE", cmd


def test_playing_stops_at_the_end_and_never_advances_past_it(ctx):
    got = open_session(ctx, span_days=4)
    bridge.dispatch(ctx, "replay.play", {})
    for _ in range(8):
        bridge.dispatch(ctx, "replay.next", {})
    got = snap(ctx)
    assert got["session"]["expired"] is True
    assert got["session"]["playing"] is False, "到期自动暂停"
    assert got["session"]["index"] == got["session"]["total"] - 1
    session = live.current_session(ctx)
    # 票 19：已揭示的真根数在 `chart.frame.total`（`chart.bars` 是一帧的图元）
    assert got["chart"]["frame"]["total"] == min(
        session.cursor + 1, got["session"]["index"] + 1 + live.CONTEXT_BARS)
    assert session.cursor == session.stop_index, "游标停在窗口终点，没有越到未来"


# ---------------------------------------------------------------- 缩放

def test_chart_zoom_changes_only_the_window(ctx):
    got = open_session(ctx)
    before_total = got["chart"]["zoom"]["total"]
    before_bars = len(got["chart"]["bars"])
    before_index = got["session"]["index"]
    bridge.dispatch(ctx, "chart.zoom", {"delta": -1})
    after = snap(ctx)
    assert after["chart"]["zoom"]["visible"] < before_total
    assert after["chart"]["zoom"]["total"] == before_total, "已揭示全量不变"
    assert after["chart"]["zoom"]["pct"] == float(round(before_total / after["chart"]["zoom"]["visible"] * 100))
    assert len(after["chart"]["bars"]) == before_bars, "缩放不许裁 k 线数据（渲染层截取）"
    assert after["session"]["index"] == before_index, "缩放不改游标"
    assert after["chart"]["bars"][-1] == got["chart"]["bars"][-1]


def test_chart_zoom_keeps_the_thirty_bar_floor_and_the_revealed_ceiling(ctx):
    got = open_session(ctx)
    total = got["chart"]["zoom"]["total"]
    for _ in range(40):
        bridge.dispatch(ctx, "chart.zoom", {"delta": -1})
    assert snap(ctx)["chart"]["zoom"]["visible"] == 30
    bridge.dispatch(ctx, "chart.zoom", {"visible": 10 ** 6})
    upper = snap(ctx)["chart"]["zoom"]
    assert upper["visible"] == total and upper["pct"] == 100.0
    bridge.dispatch(ctx, "chart.zoom", {"visible": 1})
    assert snap(ctx)["chart"]["zoom"]["visible"] == 30


def test_chart_zoom_never_exposes_future_bars(ctx):
    """判据 5：`chart.frame.total == 已揭示根数`，且 `zoom.visible <= frame.total`（票 19）。

    `chart.bars` 从票 19 起是一帧的图元（`chart.frame`：一屏最多 `live.FRAME_COLUMNS`
    个，超了按屏幕列合并），已揭示的真根数读 `chart.frame.total`。
    """
    got = open_session(ctx, span_days=40)
    for _ in range(6):
        bridge.dispatch(ctx, "replay.next", {})
    bridge.dispatch(ctx, "chart.zoom", {"delta": -1})
    got = snap(ctx)
    session = live.current_session(ctx)
    zoom = got["chart"]["zoom"]
    frame = got["chart"]["frame"]
    assert frame["total"] == min(session.cursor + 1,
                                 got["session"]["index"] + 1 + live.CONTEXT_BARS)
    assert zoom["total"] == frame["total"]
    assert zoom["visible"] <= frame["total"]
    assert all(bar["t"] == "" for bar in got["chart"]["bars"])


def test_advancing_after_zoom_keeps_the_window_but_grows_the_percentage(ctx):
    open_session(ctx)
    for _ in range(40):
        bridge.dispatch(ctx, "chart.zoom", {"delta": -1})
    zoom = snap(ctx)["chart"]["zoom"]
    assert zoom["visible"] == 30
    bridge.dispatch(ctx, "replay.next", {})
    bridge.dispatch(ctx, "replay.next", {})
    after = snap(ctx)["chart"]["zoom"]
    assert after["visible"] == 30
    assert after["total"] == zoom["total"] + 2
    assert after["pct"] == float(round(after["total"] / 30 * 100))


def test_bad_zoom_args_are_reported(ctx):
    open_session(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "chart.zoom", {})
    assert exc.value.code == "BAD_REQUEST"
    assert snap(ctx)["chart"]["zoom"]["pct"] == 100.0


# ---------------------------------------------------------------- 注册

def test_the_playback_and_zoom_commands_are_registered():
    for cmd in ("replay.next", "replay.play", "replay.pause", "replay.speed", "chart.zoom"):
        assert cmd in bridge._HANDLERS, cmd
        assert callable(bridge._HANDLERS[cmd])


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

# -*- coding: utf-8 -*-
"""票 13 · 图表右键层的内核口径（标注 / 尺子 / 止损 / 大盘对照）。

判据（票面）：
* `mark.annotation {index,text}` → 落 `<JJS_ROOT>/annotations.json`（原子写），
  **重起内核后同一局仍在原位**（同 seed 同一只票同一段窗口）；
* 波段尺 / 量度尺：`mark.ruler` → 快照 `chart.ruler` 里给价格差 / 涨跌幅 / 根数，
  数值与 v1 `ruler.py` 的口径一致（幅度 = 价差/起点价，交易日 = 根数差）；
* 止损线：`mark.stop {price|null}` 可设可清，读 `account.stop_price`；
* 大盘对照：`chart.overlay {index}` 把指数归一化到**同一窗口起点**（起点恒 1.0），
  独立真值用 v1 的解码器（`v1_golden.v1_daily`）现算，关闭后回到 `null`。

这些用例只碰内核（`KernelContext` + `bridge.dispatch`），不起浏览器 —— 快层。
"""
from __future__ import annotations

import bisect
import json
import sys
from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.kernel import api as kernel_api
from juejinshu.kernel import bridge
from juejinshu.kernel.api import KernelContext
from juejinshu.kernel.providers import live

from v1_golden import LIB_PATH, requires_lib, v1_daily

SEED = 20260101          # 票 04 的门用的种子：同一只票、同一段窗口
SPAN = 313
START_ARGS = {"cash": 100000, "span_days": SPAN, "allow_short": False,
              "hide_date": True, "hide_name": True, "random_pick": True}


# ---------------------------------------------------------------- 夹具

def make_ctx(tmp_path: Path, seed: int = SEED) -> KernelContext:
    """一个新内核（同一个 root 再建一次 = 重启）。"""
    return KernelContext(root=tmp_path, seed=seed)


def start(ctx: KernelContext, **overrides) -> dict:
    payload = dict(START_ARGS)
    payload.update(overrides)
    bridge.dispatch(ctx, "train.start", payload)
    return kernel_api.snapshot(ctx)


def snap(ctx: KernelContext) -> dict:
    return kernel_api.snapshot(ctx)


# ---------------------------------------------------------------- 文字标注

def test_annotation_is_written_to_disk_and_read_back_by_a_fresh_kernel(tmp_path):
    """落盘 + 重起仍在原位（票面判据 2）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": "放量突破前高"})
    assert snap(ctx)["chart"]["annotations"] == [{"index": 3, "text": "放量突破前高"}]

    path = tmp_path / "annotations.json"
    assert path.is_file(), "标注没落到 <JJS_ROOT>/annotations.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] >= 1
    assert any(note["text"] == "放量突破前高" and note["index"] == 3
               for note in payload["notes"]), payload

    # 重起内核：同一个 root、同一个 seed → 同一只票同一段窗口 → 标注还在原位
    ctx2 = make_ctx(tmp_path)
    assert snap(ctx2)["chart"]["annotations"] == [], "未开局时不该有标注"
    start(ctx2)
    assert snap(ctx2)["chart"]["annotations"] == [{"index": 3, "text": "放量突破前高"}]


def test_annotation_on_the_same_bar_replaces_and_empty_text_removes_it(tmp_path):
    """同一根再标 = 覆盖；空文本 = 删掉那一条（一根一根写日志的直觉）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    bridge.dispatch(ctx, "mark.annotation", {"index": 7, "text": "第一版"})
    bridge.dispatch(ctx, "mark.annotation", {"index": 7, "text": "第二版"})
    assert snap(ctx)["chart"]["annotations"] == [{"index": 7, "text": "第二版"}]
    bridge.dispatch(ctx, "mark.annotation", {"index": 7, "text": ""})
    assert snap(ctx)["chart"]["annotations"] == []


def test_annotation_outside_the_revealed_range_is_rejected(tmp_path):
    """越界不静默：写不进去就报错（界面按 error.text 提示）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    revealed = len(snap(ctx)["chart"]["bars"])
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "mark.annotation",
                        {"index": revealed + 5, "text": "未来"})
    assert exc.value.code == "BAD_ARGS"


def test_annotation_needs_an_open_session(tmp_path):
    ctx = make_ctx(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "mark.annotation", {"index": 0, "text": "还没开局"})
    assert exc.value.code == "BAD_PHASE"


# ---------------------------------------------------------------- 尺子

def _ruler_case(ctx, metric: str) -> tuple[dict, dict, dict]:
    bars = snap(ctx)["chart"]["bars"]
    i1, i2 = 5, 25
    p1, p2 = float(bars[i1]["c"]), float(bars[i2]["c"])
    bridge.dispatch(ctx, "mark.ruler", {"index1": i1, "price1": p1,
                                        "index2": i2, "price2": p2,
                                        "metric": metric})
    return snap(ctx)["chart"]["ruler"], bars[i1], bars[i2]


def test_wave_ruler_reports_price_change_pct_and_bar_count(tmp_path):
    """波段尺：价差 / 涨跌幅 / 根数都在，数值按 v1 口径（票面判据 3）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    ruler, first, second = _ruler_case(ctx, "wave")
    p1, p2 = float(first["c"]), float(second["c"])
    assert ruler["metric"] == "time"            # 波段尺看「多久」
    assert ruler["bars"] == 20 and ruler["trading_days"] == 20
    assert ruler["price1"] == pytest.approx(p1)
    assert ruler["price2"] == pytest.approx(p2)
    assert ruler["diff"] == pytest.approx(p2 - p1, abs=1e-9)
    assert ruler["pct"] == pytest.approx((p2 - p1) / p1 * 100.0, abs=1e-9)
    assert ruler["unit"] == "交易日"
    assert "幅度" in ruler["label"] and "个交易日" in ruler["label"]
    assert ruler["label"].startswith("时间")     # 口径排第一的是时间


def test_measure_ruler_puts_the_pct_first(tmp_path):
    """量度尺：同一段区间，口径排第一的是幅度（价差 / 幅度）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    ruler, first, second = _ruler_case(ctx, "measure")
    p1, p2 = float(first["c"]), float(second["c"])
    assert ruler["metric"] == "price"
    assert ruler["diff"] == pytest.approx(p2 - p1, abs=1e-9)
    assert ruler["pct"] == pytest.approx((p2 - p1) / p1 * 100.0, abs=1e-9)
    assert ruler["bars"] == 20
    assert ruler["label"].startswith("起 ")


def test_ruler_result_stays_until_the_next_measurement(tmp_path):
    """松手后保留到下一次操作（票 04 的推进不擦掉它）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    _ruler_case(ctx, "measure")
    before = snap(ctx)["chart"]["ruler"]
    bridge.dispatch(ctx, "replay.next", {})
    assert snap(ctx)["chart"]["ruler"]["label"] == before["label"]


# ---------------------------------------------------------------- 止损线

def test_stop_price_can_be_set_and_cleared(tmp_path):
    """可设、可清，读 `account.stop_price`（票面判据 4 的后半）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    assert snap(ctx)["account"]["stop_price"] is None
    bridge.dispatch(ctx, "mark.stop", {"price": 12.34})
    assert snap(ctx)["account"]["stop_price"] == pytest.approx(12.34)
    bridge.dispatch(ctx, "mark.stop", {"price": None})
    assert snap(ctx)["account"]["stop_price"] is None


def test_stop_price_rejects_non_positive_values(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "mark.stop", {"price": -1})
    assert exc.value.code == "BAD_ARGS"


def test_set_stop_on_buy_is_readable_from_the_snapshot(tmp_path):
    """买入时提示与否由设置项 `set_stop_on_buy` 决定 —— 快照里读得到。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    assert snap(ctx)["settings"]["set_stop_on_buy"] is False


# ---------------------------------------------------------------- 大盘对照

@requires_lib
def test_overlay_normalizes_the_index_to_the_same_window_start(tmp_path):
    """起点恒 1.0；每一格的比值 = 指数收盘/起点收盘（独立真值：v1 解码器）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    bridge.dispatch(ctx, "chart.overlay", {"index": "sh000001"})
    chart = snap(ctx)["chart"]
    overlay = chart["overlay"]
    bars = chart["bars"]
    assert overlay["index"] == "sh000001"
    assert overlay["covered"] is True
    assert len(overlay["ratios"]) == len(bars)
    assert overlay["ratios"][0] == pytest.approx(1.0)
    assert overlay["pct"][0] == pytest.approx(0.0)

    # 独立真值：日期只在会话里（不进快照），用内核自己的 bars + v1 的索引日线现算
    session = live.current_session(ctx)
    dates = [bar.date for bar in session.bars]
    golden = sorted((int(bar.date), float(bar.close)) for bar in v1_daily("sh000001"))

    def close_at_or_before(day: int) -> float:
        """缺日按前值填充（指数序列不是每个交易日都有）。"""
        keys = [d for d, _c in golden]
        k = bisect.bisect_right(keys, day)
        assert k > 0, day
        return golden[k - 1][1]

    base = close_at_or_before(dates[0])
    for i in (0, 1, len(dates) // 2, len(dates) - 1):
        assert overlay["ratios"][i] == pytest.approx(close_at_or_before(dates[i]) / base,
                                                     rel=1e-9), i
    assert overlay["last"] == pytest.approx(close_at_or_before(dates[-1]) / base, rel=1e-9)
    # 双盲：叠加里没有任何日期字样
    assert "date" not in json.dumps(overlay) and "dates" not in json.dumps(overlay)


@requires_lib
def test_overlay_can_be_turned_off_and_rejects_an_unknown_index(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    bridge.dispatch(ctx, "chart.overlay", {"index": "sh000001"})
    assert snap(ctx)["chart"]["overlay"] is not None
    bridge.dispatch(ctx, "chart.overlay", {"index": None})
    assert snap(ctx)["chart"]["overlay"] is None
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "chart.overlay", {"index": "sh000300"})
    assert exc.value.code == "INDEX_MISSING"


@requires_lib
def test_overlay_without_coverage_is_honest_instead_of_a_flat_line(tmp_path):
    """指数在这一段没有行情 → `covered=false`，不给一条假的平线。"""
    ctx = make_ctx(tmp_path)
    start(ctx)                      # seed 20260101 的窗口在 2013-2014，指数有覆盖
    bridge.dispatch(ctx, "chart.overlay", {"index": "sh000001"})
    assert snap(ctx)["chart"]["overlay"]["covered"] is True
    # 换一段指数覆盖不到的窗口（同一只票、跨度拉到最长：窗口落在 2019 之后）
    ctx2 = make_ctx(tmp_path / "late", seed=2024)
    start(ctx2)
    bridge.dispatch(ctx2, "chart.overlay", {"index": "sh000001"})
    overlay = snap(ctx2)["chart"]["overlay"]
    assert overlay["covered"] is False
    assert overlay["ratios"] == []


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

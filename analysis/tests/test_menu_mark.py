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

pytestmark = pytest.mark.kernel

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


def _base(ctx: KernelContext) -> int:
    """图元下标 → 会话下标（票 19）的偏移：帧首在 `session.bars` 里的位置。"""
    session = live.current_session(ctx)
    frame = snap(ctx)["chart"]["frame"]
    return max(0, len(session.bars) - (frame["from"] + frame["total"]))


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
    # 票 19：盘上存的是**会话下标**（绝对，`session.bars` 里第几根）—— 帧窗口会随推进滑动，
    # 存相对下标隔一根就指错；快照那一侧的 `index` 仍是 `chart.bars` 的下标（界面语义）。
    assert any(note["text"] == "放量突破前高" and note["index"] == 3 + _base(ctx)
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

def test_overlay_ratios_normalize_to_the_window_start_and_refuse_gaps():
    """纯口径（独立字面量）：起点恒 1.0；缺口不画平线；不给点位不给日期。"""
    index_pairs = [(20240102, 3000.0), (20240103, 3030.0), (20240104, 2970.0)]
    got = live.overlay_ratios([20240102, 20240103, 20240104], index_pairs)
    assert got["covered"] is True
    assert got["ratios"] == pytest.approx([1.0, 1.01, 0.99])
    assert got["pct"] == pytest.approx([0.0, 1.0, -1.0])
    assert got["first"] == pytest.approx(1.0) and got["last"] == pytest.approx(0.99)

    # 缺日 → 前值填充（同一段里指数没那天，用之前最后一根）
    got = live.overlay_ratios([20240102, 20240103, 20240105], index_pairs)
    assert got["covered"] is True and got["ratios"][-1] == pytest.approx(0.99)

    # 起点之前没有指数 → 不覆盖
    assert live.overlay_ratios([20231229, 20240102], index_pairs)["covered"] is False
    # 缺口太大（指数缺了很久）→ 不覆盖，也不给一条平线
    gap = live.overlay_ratios([20240102, 20250102], index_pairs)
    assert gap["covered"] is False and gap["ratios"] == [] and gap["note"]
    # 一格都不给日期/点位
    assert "date" not in json.dumps(gap) and "closes" not in json.dumps(gap)


@requires_lib
def test_overlay_normalizes_the_index_to_the_same_window_start(tmp_path):
    """真数据：挑一段指数覆盖得住的窗口（`sh601066` @ seed 20260101），
    比值与 v1 解码器现算的一致。"""
    ctx = make_ctx(tmp_path)
    start(ctx, symbol="sh601066")
    bridge.dispatch(ctx, "chart.overlay", {"index": "sh000001"})
    chart = snap(ctx)["chart"]
    overlay = chart["overlay"]
    bars = chart["bars"]
    assert overlay["index"] == "sh000001"
    assert overlay["covered"] is True, overlay.get("note")
    assert len(overlay["ratios"]) == len(bars)
    assert overlay["ratios"][0] == pytest.approx(1.0)
    assert overlay["pct"][0] == pytest.approx(0.0)

    # 独立真值：日期只在会话里（不进快照），用内核自己的 bars + v1 的索引日线现算
    session = live.current_session(ctx)
    dates = [bar.date for bar in session.bars]
    golden = sorted((int(bar.date), float(bar.close)) for bar in v1_daily("sh000001"))
    keys = [d for d, _c in golden]

    def close_at_or_before(day: int) -> float:
        """缺日按前值填充（指数序列不是每个交易日都有）。"""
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
    print("[overlay] {} {} → {} | 指数 {:d}({:.2f}) → {:d}({:.2f}) | 归一化 1.0000 → "
          "{:.4f}（{:+.2f}%）".format(
              overlay["label"], dates[0], dates[-1],
              dates[0], close_at_or_before(dates[0]),
              dates[-1], close_at_or_before(dates[-1]),
              overlay["last"], (overlay["last"] - 1) * 100), file=sys.stderr)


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
    """指数在这一段没有行情 → `covered=false` + 一句中文，不给一条假的平线。

    资源库里的 `sh000001` 只有 2003 与 2018-2019 两段：默认种子那一局（2011-2013
    的窗口）跨着这个缺口，所以必须**画不出来**而不是平推。
    """
    ctx = make_ctx(tmp_path)
    start(ctx)                                   # seed 20260101 → 窗口 2011..2013
    bridge.dispatch(ctx, "chart.overlay", {"index": "sh000001"})
    overlay = snap(ctx)["chart"]["overlay"]
    assert overlay is not None and overlay["covered"] is False
    assert overlay["ratios"] == []
    assert overlay["note"] == live.OVERLAY_HINT


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

# -*- coding: utf-8 -*-
"""票 09 · 大盘对照默认指数换深证成指（`adr/0025`）的内核判据。

票面判据（本文件守的几条）：
* 2020 年之后的窗口：默认指数 `sz399001` 的 `covered` 为真，`ratios` 与 `bars` 等长；
* 归一化口径不变：起点恒 1.0、只给比值/百分比，不给点位与日期；
* 10 自然日容差不变（常量 + 纯函数都钉住）；
* 命令层仍可按代码开任意指数（`sh000001` 在有覆盖的窗口里照样能开）。

界面默认值（右键点出来的就是 `sz399001`）与「右键层仍是 8 项」由
`test_menu_ui.py` 用真点击守；本文件只碰内核，跑得快，进 `fast` 车道。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.kernel import api as kernel_api
from juejinshu.kernel import bridge
from juejinshu.kernel.api import KernelContext
from juejinshu.kernel.providers import live

from v1_golden import requires_lib

pytestmark = pytest.mark.kernel

ROOT = Path(__file__).resolve().parents[2]
MENU_JS = ROOT / "juejinshu" / "ui" / "menu.js"

#: 这一组参数随机到的窗口是 **2024-01-23…2025-05-15**（`blind.pick` 实测）：
#: 整段在 2020 年之后，旧默认 `sh000001`（止于 2019-11-29）在这段必然无覆盖。
POST_2020_SEED = 42
POST_2020_SYMBOL = "sh600519"
START_ARGS = {"cash": 100000, "span_days": 313, "allow_short": False,
              "hide_date": True, "hide_name": True,
              "random_pick": False, "symbol": POST_2020_SYMBOL}


def make_ctx(tmp_path: Path, seed: int = POST_2020_SEED) -> KernelContext:
    return KernelContext(root=tmp_path, seed=seed)


def start(ctx: KernelContext) -> dict:
    bridge.dispatch(ctx, "train.start", dict(START_ARGS))
    return kernel_api.snapshot(ctx)


def snap(ctx: KernelContext) -> dict:
    return kernel_api.snapshot(ctx)


def test_ui_default_index_is_shenzhen_component():
    """默认值只有一个落点（`menu.js` 的 `OVERLAY_INDEX`）：写回 `sh000001` 这条先红。

    行为证明在 `test_menu_ui.py::test_overlay_draws_a_normalized_line_and_can_be_turned_off`
    （右键 → 快照 `index == "sz399001"`）；这条只是把「默认值」变成快车道能守的契约，
    不替代那条真点击。
    """
    found = re.search(r'var OVERLAY_INDEX = "([^"]+)"', MENU_JS.read_text(encoding="utf-8"))
    assert found, "menu.js 里找不到 OVERLAY_INDEX"
    assert found.group(1) == "sz399001", found.group(1)
    # 表里仍保留上证：命令层要能按代码开它（判据 3），删掉这一项就会从「默认不用」变成「开不了」
    assert live.OVERLAY_LABELS.get("sh000001") == "上证指数"


@requires_lib
def test_default_index_really_draws_on_a_post_2020_window(tmp_path):
    """2020 年之后的窗口：深证成指 `covered=true`，每一根都有归一化读数。

    同一个窗口里顺手证明「为什么换」：旧默认 `sh000001` 在这段 `covered=false`、不给平线。
    """
    ctx = make_ctx(tmp_path)
    start(ctx)
    session = live.current_session(ctx)
    assert session.all_bars[session.stop_index].date >= 20200101, \
        "夹具窗口不在 2020 年之后（%d）" % session.all_bars[session.stop_index].date

    # 推到窗口后段：走用户会走的那条路（`replay.next` 一次一根），让已揭示序列跨进 2025
    for _ in range(300):
        bridge.dispatch(ctx, "replay.next", {})
    assert session.bars[-1].date >= 20200101, session.bars[-1].date

    bridge.dispatch(ctx, "chart.overlay", {"index": "sz399001"})
    chart = snap(ctx)["chart"]
    overlay = chart["overlay"]
    assert overlay["index"] == "sz399001"
    assert overlay["label"] == "深证成指"
    assert overlay["covered"] is True, overlay.get("note")
    assert len(overlay["ratios"]) == len(chart["bars"])
    assert len(overlay["ratios"]) > 300
    assert overlay["ratios"][0] == pytest.approx(1.0)
    assert overlay["pct"][0] == pytest.approx(0.0)
    assert overlay["first"] == pytest.approx(1.0)
    assert overlay["last"] == pytest.approx(overlay["ratios"][-1])

    # 双盲：叠加里没有日期，也没有指数点位（`close` 这种字段名同样不许出现）
    blob = json.dumps(overlay, ensure_ascii=False)
    assert "date" not in blob and "dates" not in blob
    assert "close" not in blob and "closes" not in blob

    # 旧默认在这个窗口的真实读数：没覆盖、不画平线（换默认的理由，不是「按钮坏了」）
    bridge.dispatch(ctx, "chart.overlay", {"index": "sh000001"})
    old = snap(ctx)["chart"]["overlay"]
    assert old["covered"] is False, old.get("note")
    assert old["ratios"] == [] and old["note"] == live.OVERLAY_HINT


def test_ten_natural_day_tolerance_is_unchanged():
    """10 自然日容差是定稿口径（`adr/0025` 明确保留）：第 10 天还算覆盖，第 11 天不画平线。"""
    assert live.OVERLAY_MAX_GAP_DAYS == 10
    pairs = [(20240102, 100.0)]
    edge = live.overlay_ratios([20240112], pairs)          # 01-02 → 01-12 = 第 10 天
    assert edge["covered"] is True
    assert edge["ratios"] == pytest.approx([1.0])
    gap = live.overlay_ratios([20240113], pairs)           # 01-02 → 01-13 = 第 11 天
    assert gap["covered"] is False
    assert gap["ratios"] == [] and gap["note"] == live.OVERLAY_HINT


@requires_lib
def test_command_layer_can_still_open_any_index_by_code(tmp_path):
    """右键层不加选择器，但 `chart.overlay {index}` 按代码开任意指数的能力保留（判据 3）。"""
    ctx = make_ctx(tmp_path, seed=20260101)
    # `sh601066` 的窗口（2018-06 起）整段落在上证 2018–2019 那一段里：按代码开它照样有线
    bridge.dispatch(ctx, "train.start", {"cash": 100000, "span_days": 313,
                                         "allow_short": False, "hide_date": True,
                                         "hide_name": True, "random_pick": False,
                                         "symbol": "sh601066"})
    bridge.dispatch(ctx, "chart.overlay", {"index": "sh000001"})
    got = snap(ctx)["chart"]["overlay"]
    assert got["index"] == "sh000001" and got["label"] == "上证指数"
    assert got["covered"] is True, got.get("note")
    assert len(got["ratios"]) == len(snap(ctx)["chart"]["bars"])

    # 库里另一只指数（创业板指）也能按代码开
    bridge.dispatch(ctx, "chart.overlay", {"index": "sz399006"})
    got = snap(ctx)["chart"]["overlay"]
    assert got["index"] == "sz399006" and got["label"] == "创业板指"
    assert got["covered"] is True, got.get("note")

    # 关掉 → null；库里没有的代码 → `INDEX_MISSING`（命令层不是「只认默认那一只」）
    bridge.dispatch(ctx, "chart.overlay", {"index": None})
    assert snap(ctx)["chart"]["overlay"] is None
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "chart.overlay", {"index": "sh000300"})
    assert exc.value.code == "INDEX_MISSING"


def test_minute_overlay_aligns_on_intraday_timestamp():
    """分钟周期按 `YYYYMMDDHHMM` 精确对齐，缺这段时 `covered=False` 交给日线兜底（`adr/0028`）。"""
    assert live.OVERLAY_LABELS.get("sz399005") == "中小板指"
    got = live.overlay_minute_ratios(
        [202401020935, 202401020940, 202401020945],
        [(202401020935, 1000.0), (202401020940, 1010.0), (202401020945, 990.0)],
    )
    assert got["covered"] is True
    assert got["ratios"] == pytest.approx([1.0, 1.01, 0.99])
    assert live.overlay_minute_ratios([202401020930], [(202401020935, 1000.0)])["covered"] is False


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

# -*- coding: utf-8 -*-
"""票 11 · 画线八项（`chart.drawings` + `draw.add/delete/undo`，`adr/0014`）。

判据（票面 4 条里的 1–3 条，内核那一半）：

* 八种画线的种类名与右键菜单一一对应，快照能数出「画了几条、都是什么种类」；
* 黄金分割能读出五档价位（0.236 / 0.382 / 0.5 / 0.618 / 1，按起→终方向在两点之间）；
* 撤销栈最多 20 步；**结算之后线上还在（复盘只读），换局 / 读档换票时清空**（票 10 按
  `adr/0021` 决定 7/8 改了 `adr/0014` 的「结算清空」）；
* 删除删的是最近一条，且删除本身可撤销（`adr/0014`：删除不做二次确认）。

真值是 `adr/0014` 的交互表与 `docs/03` §7 的 `chart` 分区形状，不读实现里的常量。
"""
from __future__ import annotations

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.kernel import api, bridge

import archive_lab as lab

pytestmark = pytest.mark.kernel

#: 八项（`adr/0014` 的表；顺序即菜单顺序）
KINDS = ("horizontal", "vertical", "segment", "ray", "trend", "channel", "rect", "golden")
#: 每种要几个点（`adr/0014`：水平/垂直单击；线段/射线/趋势/矩形两点；通道三点；黄金两点）
POINTS = {"horizontal": 1, "vertical": 1, "segment": 2, "ray": 2, "trend": 2,
          "channel": 3, "rect": 2, "golden": 2}


def chart(ctx) -> dict:
    return lab.snapshot(ctx)["chart"]


def drawings(ctx) -> list[dict]:
    return chart(ctx)["drawings"]


def undo_depth(ctx) -> int:
    return int(chart(ctx)["undo_depth"])


def add(ctx, kind: str, points: list[tuple[int, float]]) -> dict:
    payload = [{"index": index, "price": price} for index, price in points]
    bridge.dispatch(ctx, "draw.add", {"kind": kind, "points": payload})
    return drawings(ctx)[-1]


def points_for(kind: str) -> list[tuple[int, float]]:
    """给每种线一组够用的点（两点给 10→30，三点再多一个）。"""
    base = [(10, 10.0), (30, 20.0), (20, 15.0)]
    return base[:POINTS[kind]]


@pytest.fixture()
def ctx(tmp_path):
    return lab.make_ctx(tmp_path)


@pytest.fixture()
def opened(ctx):
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    return ctx


# ---------------------------------------------------------------- 形状

def test_chart_section_starts_with_no_drawings(ctx):
    """没画过的时候也给空表 + 撤销深度 0（`docs/03` §7「字段只增不改」）。"""
    got = chart(ctx)
    assert got["drawings"] == []
    assert got["undo_depth"] == 0


def test_every_kind_lands_in_the_snapshot_with_its_points(opened):
    """八项逐个画一条：种类名与菜单一致，点数与 `adr/0014` 的表一致，能数清几条。"""
    for kind in KINDS:
        row = add(opened, kind, points_for(kind))
        assert row["kind"] == kind
        assert [point["index"] for point in row["points"]] == \
               [index for index, _price in points_for(kind)]
        assert all(isinstance(point["price"], (int, float)) for point in row["points"])

    rows = drawings(opened)
    assert [row["kind"] for row in rows] == list(KINDS)
    assert len(rows) == 8, "画了 8 条就该数出 8 条"
    assert [row["id"] for row in rows] == sorted({row["id"] for row in rows})


def test_horizontal_has_one_price_and_vertical_has_one_index(opened):
    """水平线给一条价位；垂直线给一个下标（`prices` 为空也能读出竖在哪一根）。"""
    flat = add(opened, "horizontal", [(12, 10.5)])
    assert flat["prices"] == [10.5]
    up = add(opened, "vertical", [(12, 10.5)])
    assert up["points"][0]["index"] == 12
    assert up["prices"] == []


def test_add_rejects_an_unknown_kind_and_a_wrong_point_count(opened):
    """写错种类名 / 点数不对 → `BAD_REQUEST`（不许静默画半条线）。"""
    with pytest.raises(KernelError) as bad_kind:
        bridge.dispatch(opened, "draw.add",
                        {"kind": "ellipse", "points": [{"index": 1, "price": 1.0}]})
    assert bad_kind.value.code == "BAD_REQUEST"

    with pytest.raises(KernelError) as bad_count:
        bridge.dispatch(opened, "draw.add",
                        {"kind": "channel", "points": [{"index": 1, "price": 1.0}]})
    assert bad_count.value.code == "BAD_REQUEST"
    assert drawings(opened) == [], "被拒的那次不该留下半条线"


# ---------------------------------------------------------------- 黄金分割

def test_golden_reads_five_levels_from_start_to_end(opened):
    """五档价位：`price = 起点价 + (终点价 - 起点价) × 比例`（起→终方向）。"""
    row = add(opened, "golden", [(10, 10.0), (30, 20.0)])
    ratios = [level["ratio"] for level in row["levels"]]
    assert ratios == [0.236, 0.382, 0.5, 0.618, 1.0]
    # 手算：10 + 10×比例（终点 20 = 100% 档）
    assert [level["price"] for level in row["levels"]] == [12.36, 13.82, 15.0, 16.18, 20.0]
    assert row["prices"] == [12.36, 13.82, 15.0, 16.18, 20.0]


def test_golden_levels_follow_a_downward_move_too(opened):
    """方向反过来（终点比起点低）时，五档照样落在两点之间，1.0 就是终点。"""
    row = add(opened, "golden", [(10, 20.0), (30, 10.0)])
    prices = [level["price"] for level in row["levels"]]
    assert prices == [17.64, 16.18, 15.0, 13.82, 10.0]
    assert prices == sorted(prices, reverse=True), "向下的一段：档位从起点往终点递减"


# ---------------------------------------------------------------- 撤销 / 删除

def test_undo_stack_keeps_at_most_twenty_steps(opened):
    """画 25 条 → 只能撤 20 步（最早 5 条撤不掉），再撤就是 `BAD_REQUEST`。"""
    for index in range(25):
        add(opened, "horizontal", [(index + 1, 10.0 + index)])
    assert undo_depth(opened) == 20, "撤销栈上限 20 步"

    for _ in range(20):
        bridge.dispatch(opened, "draw.undo", {})
    rows = drawings(opened)
    assert len(rows) == 5, "画 25 条撤 20 步该剩 5 条"
    assert [row["prices"][0] for row in rows] == [10.0, 11.0, 12.0, 13.0, 14.0]
    assert undo_depth(opened) == 0

    with pytest.raises(KernelError) as empty:
        bridge.dispatch(opened, "draw.undo", {})
    assert empty.value.code == "BAD_REQUEST"
    assert len(drawings(opened)) == 5, "空栈再撤不该动任何一条"


def test_delete_removes_the_latest_and_is_itself_undoable(opened):
    """删除删最近一条；删完还能撤回来（原位、原种类）。"""
    add(opened, "trend", [(10, 10.0), (30, 20.0)])
    add(opened, "rect", [(12, 11.0), (28, 19.0)])
    assert [row["kind"] for row in drawings(opened)] == ["trend", "rect"]

    bridge.dispatch(opened, "draw.delete", {})
    assert [row["kind"] for row in drawings(opened)] == ["trend"]

    bridge.dispatch(opened, "draw.undo", {})
    rolled = drawings(opened)
    assert [row["kind"] for row in rolled] == ["trend", "rect"], "撤销删除要放回原位"


def test_delete_by_id_and_empty_rejection(opened):
    """按 `id` 删那一条；图上没线的时候删 → `BAD_REQUEST`。"""
    first = add(opened, "segment", [(10, 10.0), (20, 12.0)])
    add(opened, "ray", [(11, 11.0), (21, 13.0)])
    bridge.dispatch(opened, "draw.delete", {"id": first["id"]})
    assert [row["kind"] for row in drawings(opened)] == ["ray"]

    bridge.dispatch(opened, "draw.undo", {})
    bridge.dispatch(opened, "draw.undo", {})
    bridge.dispatch(opened, "draw.undo", {})
    assert drawings(opened) == []
    with pytest.raises(KernelError) as empty:
        bridge.dispatch(opened, "draw.delete", {})
    assert empty.value.code == "BAD_REQUEST"


# ---------------------------------------------------------------- 清空：结算 / 换局 / 切票

def test_settle_keeps_the_lines_for_review_and_clears_the_undo_stack(tmp_path):
    """结算：线留在图上给复盘看，撤销栈清空（票 10 按 `adr/0021` 决定 7 改了 `adr/0014`
    的「结算清空」：复盘只读，但**要看得见**）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    add(ctx, "trend", [(10, 10.0), (30, 20.0)])
    assert len(drawings(ctx)) == 1

    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    assert lab.snapshot(ctx)["phase"] == "reviewing"
    assert [row["kind"] for row in drawings(ctx)] == ["trend"], "复盘里还看得见这一条"
    assert undo_depth(ctx) == 0


def test_drawings_clear_when_a_new_round_starts(tmp_path):
    """换局：上一局的线不进下一局。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    add(ctx, "golden", [(10, 10.0), (30, 20.0)])
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})

    lab.start_session(ctx)
    assert drawings(ctx) == [], "新一局从零开始画"
    assert undo_depth(ctx) == 0


def test_resuming_an_archive_shows_that_games_lines_not_the_current_ones(tmp_path):
    """切票：读档续训到那只票 → 图上是**那一局**的线，当前这一局的一条不留。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 3)
    add(ctx, "channel", [(10, 10.0), (30, 20.0), (20, 15.0)])
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    assert len(drawings(ctx)) == 1, "放弃这一局不清（票 10：下一局开局才清）"

    lab.start_session(ctx)                       # 另一局：图上换成它自己的线
    add(ctx, "horizontal", [(12, 10.4)])
    assert [row["kind"] for row in drawings(ctx)] == ["horizontal"]
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})     # 要读档得先回 idle

    bridge.dispatch(ctx, "archive.resume", {"id": "B1"})
    assert lab.snapshot(ctx)["phase"] == "training"
    rows = drawings(ctx)
    assert [row["kind"] for row in rows] == ["channel"], "读档读回的是那一局的线"
    assert [point["price"] for point in rows[0]["points"]] == [10.0, 20.0, 15.0]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

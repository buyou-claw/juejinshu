# -*- coding: utf-8 -*-
"""P2-04 · 连续线段（第九种 `polyline` + `draw.vertex`，`adr/0018` 决定 4）。

判据（票面勾选项，内核那一半）：

* `polyline` 是**第九种** kind，点数规则「≥2」而不是「恰好 N」；1 个顶点 → `BAD_REQUEST`；
* `draw.vertex` 只对 `polyline` 有效：`add` 追加、`move` 改第 `at` 个，越界/别的 kind 都报错；
* 撤销按用户画它的顺序回退：先退最后一个顶点，退到 2 个之后再撤一步**整条消失**；
* 撤销栈上限仍是 20；换局时清空（票 10 后：结算留着给复盘看、只读，见 `test_draw_persist`）。

真值：`adr/0018` 决定 4、`docs/03` §5 的命令行与 §7 的 `chart.drawings` 形状。
"""
from __future__ import annotations

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.kernel import bridge

import archive_lab as lab

pytestmark = pytest.mark.kernel


def chart(ctx) -> dict:
    return lab.snapshot(ctx)["chart"]


def drawings(ctx) -> list[dict]:
    return chart(ctx)["drawings"]


def depth(ctx) -> int:
    return int(chart(ctx)["undo_depth"])


def add_polyline(ctx, points: list[tuple[int, float]]) -> dict:
    bridge.dispatch(ctx, "draw.add", {"kind": "polyline",
                                      "points": [{"index": i, "price": p} for i, p in points]})
    return drawings(ctx)[-1]


@pytest.fixture()
def ctx(tmp_path):
    return lab.make_ctx(tmp_path)


@pytest.fixture()
def opened(ctx):
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    return ctx


# ---------------------------------------------------------------- 契约

def test_polyline_is_the_ninth_kind_and_keeps_its_points(opened):
    """三个顶点能成形：`kind=polyline`、`points` 逐点保留、`prices` 与顶点一一对应。"""
    row = add_polyline(opened, [(10, 10.0), (20, 12.5), (30, 9.75)])
    assert row["kind"] == "polyline"
    assert [p["index"] for p in row["points"]] == [10, 20, 30]
    assert row["prices"] == [10.0, 12.5, 9.75]


def test_polyline_needs_at_least_two_vertices(opened):
    """1 个顶点不成形（`adr/0018` 决定 4「顶点 ≥2 才成形」），且不留下半条线。"""
    with pytest.raises(KernelError) as err:
        bridge.dispatch(opened, "draw.add", {"kind": "polyline",
                                             "points": [{"index": 10, "price": 10.0}]})
    assert err.value.code == "BAD_REQUEST"
    assert "2 个顶点" in err.value.text
    assert drawings(opened) == []


def test_polyline_accepts_more_than_two_and_each_add_is_undoable(opened):
    """顶点逐加：`draw.vertex{add}` 后点数 +1；撤销一步退一个顶点（不是整条）。"""
    row = add_polyline(opened, [(10, 10.0), (20, 12.5)])
    bridge.dispatch(opened, "draw.vertex", {"id": row["id"], "op": "add",
                                            "point": {"index": 30, "price": 9.5}})
    assert len(drawings(opened)[0]["points"]) == 3
    assert depth(opened) == 2

    bridge.dispatch(opened, "draw.undo", {})
    after = drawings(opened)[0]
    assert len(after["points"]) == 2
    assert after["prices"] == [10.0, 12.5]


def test_undo_walks_back_to_the_add_and_then_removes_the_whole_line(opened):
    """退到 2 个顶点之后再撤一步 = 整条消失（栈里那条 `add` 负责，决定 4）。"""
    row = add_polyline(opened, [(10, 10.0), (20, 12.5)])
    bridge.dispatch(opened, "draw.vertex", {"id": row["id"], "op": "add",
                                            "point": {"index": 30, "price": 9.5}})
    bridge.dispatch(opened, "draw.undo", {})          # 退掉第 3 个顶点
    assert len(drawings(opened)) == 1
    bridge.dispatch(opened, "draw.undo", {})          # 退掉「加一条」
    assert drawings(opened) == []
    assert depth(opened) == 0


def test_vertex_move_changes_the_given_index_only(opened):
    """`op=move` 改的是第 `at` 个顶点，其它顶点一个不动；撤销把它还原。"""
    row = add_polyline(opened, [(10, 10.0), (20, 12.5), (30, 9.75)])
    bridge.dispatch(opened, "draw.vertex", {"id": row["id"], "op": "move", "at": 1,
                                            "point": {"index": 22, "price": 11.25}})
    got = drawings(opened)[0]
    assert [p["index"] for p in got["points"]] == [10, 22, 30]
    assert got["prices"] == [10.0, 11.25, 9.75]

    bridge.dispatch(opened, "draw.undo", {})
    back = drawings(opened)[0]
    assert [p["index"] for p in back["points"]] == [10, 20, 30]
    assert back["prices"] == [10.0, 12.5, 9.75]


def test_vertex_ops_reject_other_kinds_and_bad_indexes(opened):
    """别的 kind 没有可变顶点；`at` 越界、`op` 写错都报 `BAD_REQUEST`（不静默）。"""
    bridge.dispatch(opened, "draw.add", {"kind": "segment",
                                         "points": [{"index": 10, "price": 10.0},
                                                    {"index": 30, "price": 20.0}]})
    seg_id = drawings(opened)[-1]["id"]
    with pytest.raises(KernelError) as err:
        bridge.dispatch(opened, "draw.vertex", {"id": seg_id, "op": "add",
                                                "point": {"index": 15, "price": 12.0}})
    assert err.value.code == "BAD_REQUEST"

    row = add_polyline(opened, [(10, 10.0), (20, 12.5)])
    with pytest.raises(KernelError) as err2:
        bridge.dispatch(opened, "draw.vertex", {"id": row["id"], "op": "move", "at": 9,
                                                "point": {"index": 15, "price": 12.0}})
    assert err2.value.code == "BAD_REQUEST"
    with pytest.raises(KernelError):
        bridge.dispatch(opened, "draw.vertex", {"id": row["id"], "op": "flip",
                                                "point": {"index": 15, "price": 12.0}})


def test_undo_stack_still_caps_at_twenty(opened):
    """顶点加多了会挤掉最早的撤销步（栈 20 不变，`adr/0018` 决定 6 的口径）。"""
    row = add_polyline(opened, [(10, 10.0), (20, 12.5)])
    for step in range(25):
        bridge.dispatch(opened, "draw.vertex", {"id": row["id"], "op": "add",
                                                "point": {"index": 30 + step,
                                                          "price": 10.0 + step}})
    assert len(drawings(opened)[0]["points"]) == 27
    assert depth(opened) == 20


def test_polyline_is_cleared_by_settle_and_new_session(opened):
    """画线仍是内存态：结算 / 换局清空（`adr/0014` 的口径，P2 不改）。"""
    add_polyline(opened, [(10, 10.0), (20, 12.5)])
    assert drawings(opened)
    bridge.dispatch(opened, "train.finish", {"choice": "abandon"})   # 换局：放弃并回 idle
    lab.start_session(opened)
    assert drawings(opened) == []
    assert depth(opened) == 0

# -*- coding: utf-8 -*-
"""票 10 · 画线按级别持久化、进存档、复盘只读（`adr/0021` 决定 4–8）。

票面四条判据，一条用例一条：

1. 画三条线 → 切到周线 → 切回日线，三条线的 `kind` / 顶点 / 级别**完全一致**，
   且存的是「级别 + 日期 + 价」而不是数组下标（盘上的 `resume.drawings` 里没有 `index`）；
2. 结算 → 回看，`chart.drawings` 条数与顶点跟结算前一致；拖动 / 加 / 删 / 撤全被拒，
   坐标一个字节不动（复盘只读，`adr/0021` 决定 7）；
3. 结算写档带 `resume.drawings`，内核重起后 `archive.resume` 能把同一批线读回来，
   且 v1 的 18 个键、`settings` 的 15 项一字不动；
4. 新开一局清空（上一局的线不跟过来，`spec` 决定 24）。

另外两条是这个口径的边界（票面没写、但会被人问到）：

* 日期不在当前图上（坏档 / 换了窗口 / 手工改过的存档）→ **不画那一条**，但要在
  `chart.drawings_missing` 里数出来（图例据此标出），而不是悄悄丢掉；
* 旧存档**没有** `resume.drawings`（这一版之前写的档）→ 读回来是空表，其余照常。

真值是 `adr/0021` 的决定与 `docs/03` §7 的 `chart` 分区形状，不读实现里的常量。
"""
from __future__ import annotations

import json

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import archive
from juejinshu.kernel import bridge

import archive_lab as lab

pytestmark = pytest.mark.kernel

#: v1 `engine.to_dict()` 的 18 个键（`docs/04` §7 逐字；本票一个都不许动）
V1_KEYS = ("version", "stock", "period", "start_index", "cursor", "cash",
           "long", "short", "realized", "current_date", "finished",
           "span_end_reached", "settings", "trades", "equity_curve",
           "stop_price", "stop_timing", "take_profit_pct")
#: 一条画线进档的四个键（`adr/0021` 决定 6 逐字）
ROW_KEYS = {"id", "kind", "period", "points", "levels"}


def chart(ctx) -> dict:
    return lab.snapshot(ctx)["chart"]


def drawings(ctx) -> list[dict]:
    return chart(ctx)["drawings"]


def shape(rows: list[dict]) -> list[tuple]:
    """拿「看得见的东西」比对：种类 + 每个顶点的 (下标, 价) + 黄金五档。"""
    return [(row["kind"],
             [(point.get("index"), point["price"]) for point in row["points"]],
             [(level["ratio"], level["price"]) for level in row.get("levels") or []])
            for row in rows]


def add(ctx, kind: str, points: list[tuple[int, float]]) -> dict:
    payload = [{"index": index, "price": price} for index, price in points]
    bridge.dispatch(ctx, "draw.add", {"kind": kind, "points": payload})
    return drawings(ctx)[-1]


def three_lines(ctx) -> list[dict]:
    add(ctx, "horizontal", [(10, 10.5)])
    add(ctx, "segment", [(12, 10.2), (40, 10.9)])
    add(ctx, "golden", [(14, 10.1), (60, 11.0)])
    rows = drawings(ctx)
    assert [row["kind"] for row in rows] == ["horizontal", "segment", "golden"]
    return rows


def detail_of(ctx, number: int = 1) -> dict:
    path = lab.records_dir_of(ctx) / f"jyRec{number}.json"
    return json.loads(path.read_text("utf-8"))


def write_detail(ctx, detail: dict, number: int = 1) -> None:
    path = lab.records_dir_of(ctx) / f"jyRec{number}.json"
    path.write_text(json.dumps(detail, ensure_ascii=False, indent=1), "utf-8")


def settle(ctx) -> None:
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    assert lab.snapshot(ctx)["phase"] == "reviewing"


@pytest.fixture()
def opened(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    return ctx


# ---------------------------------------------------------------- 1. 级别往返

def test_three_lines_come_back_identical_after_a_period_round_trip(opened):
    """画三条 → 周线 → 回日线：`kind` / 顶点 / 级别 / `id` 完全一致（票面判据 1）。"""
    before = three_lines(opened)
    assert [row["period"] for row in before] == ["1d", "1d", "1d"]

    bridge.dispatch(opened, "chart.period", {"period": "1w"})
    assert chart(opened)["period"] == "1w"
    assert drawings(opened) == [], "别级别的线不画（`adr/0021` 决定 5：不做跨级别换算）"

    bridge.dispatch(opened, "chart.period", {"period": "1d"})
    after = drawings(opened)
    assert after == before, "切走再切回来，`chart.drawings` 与顶点必须逐项一致"


def test_each_period_keeps_its_own_lines(opened):
    """各周期各存：日线一条 + 周线一条，两边各看各的，`drawings_total` 数得到两条。"""
    three_lines(opened)
    bridge.dispatch(opened, "chart.period", {"period": "1w"})
    weekly = add(opened, "trend", [(2, 10.4), (6, 10.9)])
    assert weekly["period"] == "1w"
    assert [row["period"] for row in drawings(opened)] == ["1w"]
    assert chart(opened)["drawings_total"] == 4, "四条线都在，只是当前级别只画自己那一条"

    bridge.dispatch(opened, "chart.period", {"period": "1d"})
    rows = drawings(opened)
    assert [row["kind"] for row in rows] == ["horizontal", "segment", "golden"]
    assert chart(opened)["drawings_total"] == 4


def test_the_saved_point_is_a_date_not_an_array_index(tmp_path):
    """盘上的点只有 `{date, price}`（`adr/0021` 决定 4）——下标是渲染期反查出来的。

    这一条关掉「隐藏日期」：训练中快照本来就不许带真日期（`docs/04` §10），而这里要对的
    正是「盘上那个日期 = 图上第 10 根的那一天」。
    """
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_date=False)
    lab.advance(ctx, 5)
    row = add(ctx, "horizontal", [(10, 10.5)])
    bar_date = int(chart(ctx)["bars"][10]["t"].replace("-", ""))
    assert row["points"][0]["index"] == 10
    assert row["points"][0]["date"] == bar_date, "日期可见时快照也带 date（与盘上同一个值）"

    bridge.dispatch(ctx, "archive.save", {})
    stored = detail_of(ctx)["resume"]["drawings"]
    assert stored == [{"id": row["id"], "kind": "horizontal", "period": "1d",
                       "points": [{"date": bar_date, "price": 10.5}], "levels": []}]
    assert "index" not in json.dumps(stored), "存档里不许出现数组下标"


# ---------------------------------------------------------------- 2. 复盘画线同构与写回（adr/0028）

def test_review_keeps_the_lines_and_allows_editing_and_persists(tmp_path):
    """结算 → 回看：保留原线；增/改/删/撤与局内同构，并自动写回绑定存档（`adr/0028`）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    before = three_lines(ctx)
    add(ctx, "polyline", [(8, 10.1), (18, 10.6)])
    before = drawings(ctx)
    settle(ctx)

    rows = drawings(ctx)
    assert shape(rows) == shape(before), "结算后回看必须还能看见那四条线"
    assert [row["id"] for row in rows] == [row["id"] for row in before]

    # 复盘中撤销栈从空开始：直接撤应报 BAD_REQUEST（不误删局内旧动作）
    with pytest.raises(KernelError) as empty_undo:
        bridge.dispatch(ctx, "draw.undo", {})
    assert empty_undo.value.code == "BAD_REQUEST"

    # 复盘中改折线顶点、加水平线、删线再撤销：与局内完全一致
    poly_id = rows[3]["id"]
    bridge.dispatch(ctx, "draw.vertex", {"id": poly_id, "op": "move", "at": 0,
                                         "point": {"index": 13, "price": 10.8}})
    added = add(ctx, "horizontal", [(12, 10.45)])
    assert len(drawings(ctx)) == 5
    bridge.dispatch(ctx, "draw.delete", {"id": added["id"]})
    assert len(drawings(ctx)) == 4
    bridge.dispatch(ctx, "draw.undo", {})
    assert len(drawings(ctx)) == 5
    assert detail_of(ctx)["resume"]["drawings"][-1]["points"][0]["price"] == 10.45

    # 清空全部之后再次进存档也不会「僵尸复活」上一局的线
    for row in list(drawings(ctx)):
        bridge.dispatch(ctx, "draw.delete", {"id": row["id"]})
    assert drawings(ctx) == []
    assert detail_of(ctx)["resume"]["drawings"] == []
    bridge.dispatch(ctx, "draw.undo", {})
    assert len(drawings(ctx)) == 1

    # 重新启动内核从盘上读取同一存档：复盘增删改后的线原样还在
    expected = shape(drawings(ctx))
    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    assert shape(drawings(again)) == expected


# ---------------------------------------------------------------- 3. 进存档 / 读档

def test_settle_writes_resume_drawings_without_touching_the_v1_keys(opened):
    """写档：`resume.drawings` 四条键逐字；v1 的 18 键与 `settings` 的 15 项一个不动。"""
    three_lines(opened)
    settle(opened)

    detail = detail_of(opened)
    for key in V1_KEYS:
        assert key in detail, key
    assert len(detail["settings"]) == 15
    resume = detail["resume"]
    assert "drawings" in archive.RESUME_KEYS, "`resume` 是 v2 的分区：新字段要进 RESUME_KEYS"
    rows = resume["drawings"]
    assert [row["kind"] for row in rows] == ["horizontal", "segment", "golden"]
    for row in rows:
        assert set(row) == ROW_KEYS, row
        assert row["period"] == "1d"
        for point in row["points"]:
            assert set(point) == {"date", "price"}, point
        assert isinstance(row["points"][0]["date"], int)
    assert [level["ratio"] for level in rows[2]["levels"]] == [0.236, 0.382, 0.5, 0.618, 1.0]


def test_resume_reads_the_drawings_back_after_a_restart(tmp_path):
    """关程序再打开：`archive.resume` 把同一批线读回图上（票面判据 2 的「打开该存档」）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    before = three_lines(ctx)
    settle(ctx)

    again = lab.make_ctx(tmp_path)                 # 内核重起：内存全丢，只剩盘上的档
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    assert lab.snapshot(again)["phase"] == "training"
    assert shape(drawings(again)) == shape(before)
    assert [row["kind"] for row in drawings(again)] == ["horizontal", "segment", "golden"]


def test_a_line_whose_date_is_not_on_the_chart_is_skipped_but_counted(tmp_path):
    """日期不在图上 → 不画那一条，`drawings_missing` 数出来（图例据此标出）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    three_lines(ctx)
    settle(ctx)

    detail = detail_of(ctx)
    stale = {"id": 99, "kind": "horizontal", "period": "1d", "levels": [],
             "points": [{"date": 29990101, "price": 10.0}]}
    detail["resume"]["drawings"].append(stale)
    write_detail(ctx, detail)

    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    got = chart(again)
    assert len(got["drawings"]) == 4, "那一条仍要留在 `chart.drawings` 里（图例要数得到它）"
    assert got["drawings_missing"] == 1
    assert got["drawings"][-1]["visible"] is False, "日期不在图上 → 渲染层跳过"
    assert all(row["visible"] is True for row in got["drawings"][:-1])


def test_an_old_archive_without_drawings_reads_back_empty(tmp_path):
    """旧档（这一版之前写的）没有 `resume.drawings`：读档不炸，线是空的，别的照旧。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    three_lines(ctx)
    settle(ctx)

    detail = detail_of(ctx)
    detail["resume"].pop("drawings")
    write_detail(ctx, detail)

    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    assert lab.snapshot(again)["phase"] == "training"
    assert drawings(again) == []
    assert chart(again)["drawings_missing"] == 0
    assert lab.session_of(again).cursor == lab.session_of(ctx).cursor


def test_keep_lines_off_means_do_not_show_them_when_reopening(tmp_path):
    """`keep_lines` 的新语义：回看时显示画线（默认开）；关掉只是**不显示**，不许丢。

    这条要钉的是「关一次开关 = 永久丢线」那个坑：读档时不把线装回来，这一局一结算/存档
    （按 bound number 覆盖同一条档）就会拿空表盖掉盘上那份。
    """
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    three_lines(ctx)
    settle(ctx)
    assert len(detail_of(ctx)["resume"]["drawings"]) == 3

    # 关掉：读档不显示
    (tmp_path / "config.json").write_text(json.dumps({"keep_lines": False}), "utf-8")
    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    assert drawings(again) == [], "关掉开关后回看还画着线"

    # 关着的时候再存一次档：盘上那三条不许被空表覆盖
    bridge.dispatch(again, "archive.save", {})
    assert len(detail_of(again)["resume"]["drawings"]) == 3, "关显示把盘上的线冲掉了"

    # 再打开：三条线原样回来
    (tmp_path / "config.json").write_text(json.dumps({"keep_lines": True}), "utf-8")
    third = lab.make_ctx(tmp_path)
    bridge.dispatch(third, "archive.resume", {"id": "B1"})
    assert len(drawings(third)) == 3, "重新打开后线没回来"


# ---------------------------------------------------------------- 4. 新局清空

def test_a_new_session_clears_the_lines_from_the_reviewed_game(tmp_path):
    """新开一局：上一局的线不跟过来（`spec` 决定 24）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    three_lines(ctx)
    settle(ctx)
    assert len(drawings(ctx)) == 3, "复盘里还看得见"

    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})     # 回 idle（复盘 → idle）
    lab.start_session(ctx)
    assert lab.snapshot(ctx)["phase"] == "training"
    assert drawings(ctx) == []
    assert chart(ctx)["undo_depth"] == 0
    assert chart(ctx)["drawings_missing"] == 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

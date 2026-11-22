# -*- coding: utf-8 -*-
"""票 02 · 复盘读档命令（`review.open` / `review.exit`）与只读态守卫。

判据（票面 11 条 + `docs/03` §5/§7/§9.1、`docs/02` §7.5、`adr/0011`）：

* `review.open {id}`：阶段 → `reviewing`；游标停在**这一局窗口的第 1 根**（`session.index == 0`）；
  双盲解除（真代码 / 真日期 / 真名）；买卖点条数与逐项值等于存档里的成交；
* 复盘态下**下单 / 推进 / 结算 / 删成交 / 改止损**一律 `BAD_PHASE`，文案逐字
  `复盘只能看：交易与推进已关闭`，账本一个数都不动；缩放 / 周期 / 理由 / 标注 / 尺子 /
  点行跳转 / 导出 CSV 仍然可用；
* 统计：结算时算出的 14 项与「关掉内核 → 读档进复盘」重算的 14 项逐值相等；
* `review.exit`：回 `idle`，存档文件的字节不变（比 sha256）；
* 同一档连开两次幂等；缺票给 `RESOURCE_MISSING` 且不改档；「快照」档与「已完成」档行为一致。

真值来源：存档明细 `jyRec1.json`（盘上的原始值）与结算时的那一份 `settlement.full`，
不从实现反推。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import archive
from juejinshu.kernel import bridge
from juejinshu.kernel.providers import live

import archive_lab as lab

CODE = "sh600000"
#: `archive_lab.FakeLib` 给 `sh600000` 造的名字（`blind.symbol_name` 的入参面）
NAME = "测试000"
#: 复盘态的只读口径（`docs/02` §7.5「移除」那一条；逐字）
READ_ONLY_TEXT = "复盘只能看：交易与推进已关闭"
#: 会改账本或游标的命令（票面点名的那九条；`train.finish` 只放行「放弃」）
BLOCKED = (
    ("order.open", {"side": "buy"}),
    ("order.submit", {"side": "buy", "qty": 100, "price": 10.0}),
    ("order.hold", {}),
    ("replay.next", {}),
    ("replay.play", {}),
    ("replay.speed", {"speed": 2}),
    ("train.finish", {}),
    ("train.finish", {"choice": "settle"}),
    ("train.finish", {"choice": "continue"}),
    ("trade.delete", {"seq": 1}),
    ("mark.stop", {"price": 9.0}),
)


# ---------------------------------------------------------------- 夹具

def snap(ctx: Any) -> dict[str, Any]:
    return lab.snapshot(ctx)


def records_dir(tmp_path: Path) -> Path:
    return Path(tmp_path) / "records"


def fingerprint(tmp_path: Path) -> dict[str, str]:
    """存档目录里每个文件的 sha256（判据「一个字节都没变」）。"""
    directory = records_dir(tmp_path)
    return {entry.name: hashlib.sha256(entry.read_bytes()).hexdigest()
            for entry in sorted(directory.iterdir()) if entry.is_file()}


def detail_of(tmp_path: Path, number: int = 1) -> dict[str, Any]:
    return json.loads((records_dir(tmp_path) / f"jyRec{number}.json").read_text("utf-8"))


def fmt(date: int) -> str:
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def trade(ctx: Any, side: str, qty: int, reason: str = "") -> dict[str, Any]:
    return lab.session_of(ctx).submit_order(side, qty, None, reason=reason)


def build_snapshot(tmp_path: Path, *, steps: int = 12) -> None:
    """训练中按 Ctrl+S 存一档（状态「快照」），然后回 idle。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, span_days=313, hide_date=True, hide_name=True)
    lab.advance(ctx, steps)
    trade(ctx, "buy", 100, "第一笔：突破")
    lab.advance(ctx, 2)
    trade(ctx, "sell", 100, "第二笔：走弱")
    lab.advance(ctx, 1)
    trade(ctx, "buy", 200)                       # 没写理由的那一笔也要在
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})


def build_finished(tmp_path: Path) -> None:
    """再开一局、结算（自动存成第 2 条，状态「已完成」）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, span_days=20, hide_date=True, hide_name=True)
    lab.advance(ctx, 4)
    trade(ctx, "buy", 500, "结算档的一笔")
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})


def reopen(tmp_path: Path, ident: str = "B1") -> Any:
    """关掉内核重开（内存全丢，只剩盘上的档）→ 读档进复盘。"""
    ctx = lab.make_ctx(tmp_path)
    bridge.dispatch(ctx, "review.open", {"id": ident})
    return ctx


def ledger(snapshot: dict[str, Any]) -> dict[str, Any]:
    """账本与游标的可观察面（只读守卫的判据「改了没有」）。"""
    return {
        "phase": snapshot["phase"],
        "index": snapshot["session"]["index"],
        "expired": snapshot["session"]["expired"],
        "cash": snapshot["account"]["cash"],
        "equity": snapshot["account"]["equity"],
        "long": snapshot["account"]["long"],
        "short": snapshot["account"]["short"],
        "stop": snapshot["account"]["stop_price"],
        "trades": snapshot["trades"],
        "bars": snapshot["chart"]["bars"],
        "markers": snapshot["chart"]["markers"],
    }


# ---------------------------------------------------------------- 命令存在

def test_review_commands_are_the_only_way_into_an_archive():
    """存档的唯一读法 = 复盘；续训（`archive.resume`）连命令层一起删（`adr/0010`）。

    「有没有人手接这条命令」不在这里断言（那要看 `bridge` 的内部表）：下面每一条
    `review.open` / `review.exit` 的用例走一次真命令，没人接就会以 `NOT_IMPLEMENTED` 红。
    """
    assert bridge.is_known("review.open")
    assert bridge.is_known("review.exit")
    assert not bridge.is_known("archive.resume"), "续训由票 05 删掉了"


# ---------------------------------------------------------------- 进复盘

def test_review_open_lands_on_the_first_bar_with_the_blind_lifted(tmp_path):
    """判据 2/3：阶段 `reviewing`、游标在窗口第 1 根、真代码 + 真日期 + 真名。"""
    build_snapshot(tmp_path, steps=12)
    ctx = reopen(tmp_path)

    got = snap(ctx)
    assert got["phase"] == "reviewing"
    session = got["session"]
    assert session["index"] == 0, "游标要在这一局窗口的第 1 根"
    assert session["symbol"] == CODE, "双盲解除：真代码"
    assert session["symbol_label"] == NAME, "双盲解除：真名"
    assert session["hide_date"] is False and session["hide_name"] is False
    saved = detail_of(tmp_path)
    assert session["bar"]["time"] == fmt(int(saved["archive"]["start_date"])), \
        "状态条那根 = 窗口第 1 根（存档里记的起止日期）"
    # 图上的那一段也带真日期（不是 T-100），末尾是存档时的游标那根
    assert got["chart"]["bars"], "复盘要有 K 线"
    assert all(bar["t"] == "" or bar["t"].count("-") == 2
               for bar in got["chart"]["bars"])
    assert got["chart"]["bars"][-1]["t"] == fmt(int(saved["current_date"]))
    # 训练中攒下的仓位还在（读档恢复，不是重开一局）
    assert got["account"]["long"]["qty"] == 200


def test_review_markers_match_the_archived_trades_row_by_row(tmp_path):
    """判据 4：条数 = 成交笔数；时间 / 动作 / 价格 / 理由逐项相等。"""
    build_snapshot(tmp_path)
    archived = detail_of(tmp_path)["trades"]
    start = int(detail_of(tmp_path)["start_index"])
    assert len(archived) == 3

    ctx = reopen(tmp_path)
    got = snap(ctx)
    markers = got["chart"]["markers"]
    rows = {int(row["seq"]): row for row in got["trades"]}
    assert len(markers) == len(archived), "买卖点条数 = 存档成交笔数"
    for saved, marker in zip(archived, markers):
        assert int(marker["seq"]) == int(saved["seq"])
        assert float(marker["price"]) == pytest.approx(float(saved["price"]))
        assert marker["reason"] == saved["reason"]
        # 窗口相对下标（`docs/03` §9.1 的第二套），点气泡与门都用它
        assert int(marker["index"]) == int(saved["index"]) - start
        row = rows[int(saved["seq"])]
        assert row["time"] == saved["time"], "时间与存档逐字相等"
        assert row["action"] == saved["action"], "动作与存档逐字相等"
        assert float(row["price"]) == pytest.approx(float(saved["price"]))
        assert row["reason"] == saved["reason"]

    # 「看统计」右卡用的是同一份账本（时间 / 动作 / 价格 / 理由）
    settled = got["settlement"]
    assert settled is not None, "复盘要能看这一档的统计"
    for saved, marker in zip(archived, settled["markers"]):
        assert (marker["time"], marker["action"], marker["reason"]) == (
            saved["time"], saved["action"], saved["reason"])
        assert float(marker["price"]) == pytest.approx(float(saved["price"]))


def test_review_open_refuses_while_training(tmp_path):
    """判据：训练中不给读档（先结束或放弃这一局）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "review.open", {"id": "B1"})
    assert exc.value.code == "BAD_PHASE"
    assert exc.value.text == "正在训练中；先结束或放弃这一局，再看存档"
    assert snap(ctx)["phase"] == "training", "被拒时不动这一局"


def test_review_of_an_index_only_archive_says_what_is_missing(tmp_path):
    """老档只有 ini：沿用 `review_payload` 的中文错误，不崩、不改档。"""
    ctx = lab.make_ctx(tmp_path)
    archive.write_index(records_dir(tmp_path), [archive.Record(
        number=2, jy_date="2026-11-20", start_date=20200102, end_date=20201231,
        file_name="jyRec2.ini", initial_cash=100000.0, pnl=100.0, status="已完成")],
        record_num=2)
    before = fingerprint(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "review.open", {"id": "B2"})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert "jyRec2.json" in exc.value.text
    assert fingerprint(tmp_path) == before
    assert snap(ctx)["phase"] == "idle"


# ---------------------------------------------------------------- 只读态

def test_review_refuses_every_command_that_moves_the_book_or_the_cursor(tmp_path):
    """判据 5/6：逐条被拒 + 文案相等 + 账本与游标一动不动。"""
    build_snapshot(tmp_path)
    ctx = reopen(tmp_path)
    before = ledger(snap(ctx))
    assert before["long"]["qty"] == 200, "这一档本来有仓：拒绝要有意义"

    for cmd, args in BLOCKED:
        with pytest.raises(KernelError) as exc:
            bridge.dispatch(ctx, cmd, dict(args))
        assert exc.value.code == "BAD_PHASE", cmd
        assert exc.value.text == READ_ONLY_TEXT, cmd
        assert ledger(snap(ctx)) == before, f"{cmd} 被拒时账本动了"


def test_review_keeps_the_window_actions_working(tmp_path):
    """允许名单：缩放 / 周期 / 理由 / 标注 / 尺子 / 点行跳转 / 导出 CSV。"""
    build_snapshot(tmp_path)
    ctx = reopen(tmp_path)

    bridge.dispatch(ctx, "chart.zoom", {"delta": -1})
    bridge.dispatch(ctx, "chart.period", {"period": "1w"})
    bridge.dispatch(ctx, "chart.period", {"period": "1d"})
    bridge.dispatch(ctx, "note.open", {"seq": 1})
    bridge.dispatch(ctx, "note.save", {"seq": 1, "text": "复盘补一句"})
    bridge.dispatch(ctx, "mark.annotation", {"index": 0, "text": "这里放量"})
    bridge.dispatch(ctx, "mark.ruler", {"index1": 0, "price1": 10.0,
                                        "index2": 2, "price2": 10.5})
    bridge.dispatch(ctx, "settle.jump", {"seq": 1})
    bridge.dispatch(ctx, "csv.export", {})

    got = snap(ctx)
    assert got["phase"] == "reviewing"
    assert [row["reason"] for row in got["trades"]][0] == "复盘补一句"
    assert [note["text"] for note in got["chart"]["annotations"]] == ["这里放量"]
    assert got["chart"]["ruler"]["index1"] == 0
    assert got["chart"]["zoom"]["pct"] >= 100.0
    assert got["settlement"]["csv_path"], "导出路径要落回结算分区"


# ---------------------------------------------------------------- 统计

def test_review_stats_equal_the_fourteen_items_computed_at_settlement(tmp_path):
    """判据 7：同一份数据两次算，14 项逐值相等；账本一个数都不变。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, span_days=20, hide_date=True, hide_name=True)
    lab.advance(ctx, 4)
    trade(ctx, "buy", 500, "开一笔")
    lab.advance(ctx, 1)
    trade(ctx, "sell", 500, "平一笔")
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    settled = snap(ctx)
    before = settled["settlement"]["full"]
    assert len(before) == 14
    cash_before = settled["account"]["cash"]
    trades_before = settled["trades"]

    reviewed = snap(reopen(tmp_path))
    after = reviewed["settlement"]["full"]
    assert set(after) == set(before), "14 项的键要一模一样"
    for key in before:
        assert after[key] == pytest.approx(before[key], abs=1e-9), key
    assert reviewed["account"]["cash"] == pytest.approx(cash_before)
    assert reviewed["trades"] == trades_before, "投影出来的成交一字不差"


# ---------------------------------------------------------------- 退出复盘

def test_review_exit_returns_home_and_leaves_the_archive_bytes_alone(tmp_path):
    """判据 8：回 idle；存档文件（索引 + 明细）字节不变。"""
    build_snapshot(tmp_path)
    ctx = lab.make_ctx(tmp_path)
    before = fingerprint(tmp_path)
    bridge.dispatch(ctx, "review.open", {"id": "B1"})
    assert snap(ctx)["phase"] == "reviewing"

    bridge.dispatch(ctx, "review.exit", {})

    got = snap(ctx)
    assert got["phase"] == "idle"
    assert got["session"]["symbol"] is None and got["session"]["index"] == 0
    assert got["session"]["bar"]["time"] == ""
    assert fingerprint(tmp_path) == before, "退出复盘不许动存档一个字节"

    # 首页的「开始训练」要能直接开新局（内存里那一局已经收干净了，盘上的档还在）
    bridge.dispatch(ctx, "train.start", {"cash": 100000, "span_days": 313,
                                         "random_pick": True})
    assert snap(ctx)["phase"] == "training"
    assert fingerprint(tmp_path) == before, "开新局也不该改写已有的档"


# ---------------------------------------------------------------- 幂等

def test_opening_the_same_archive_twice_is_idempotent(tmp_path):
    """判据 9：连开两次，游标 / 买卖点 / 双盲状态完全一致。"""
    build_snapshot(tmp_path)
    ctx = lab.make_ctx(tmp_path)

    def observe() -> dict[str, Any]:
        got = snap(ctx)
        session = got["session"]
        return {
            "phase": got["phase"],
            "index": session["index"],
            "symbol": session["symbol"],
            "label": session["symbol_label"],
            "hide_date": session["hide_date"],
            "hide_name": session["hide_name"],
            "total": session["total"],
            "expired": session["expired"],
            "bar": session["bar"],
            "bars": got["chart"]["bars"],
            "markers": got["chart"]["markers"],
            "trades": got["trades"],
        }

    bridge.dispatch(ctx, "review.open", {"id": "B1"})
    first = observe()
    bridge.dispatch(ctx, "review.open", {"id": "B1"})
    assert observe() == first


# ---------------------------------------------------------------- 缺票（降级复盘）

def test_review_of_a_delisted_code_says_stats_only_and_keeps_the_archive(tmp_path):
    """判据 10（票 03 改写）：资源库里没有这只票 → **降级复盘**，不抛错、不改档。

    新契约（票面「取数失败走降级复盘」）：`review.open` 照进 `reviewing`，
    `review.active = true`、`review.error = RESOURCE_MISSING` + 中文 title/hint
    （含「只给统计」）；游标/成交能恢复多少恢复多少（bars 为空就空），
    `settlement` 用存档里存的 summary（这一档是训练中存的快照档，没有 summary → 空形状），
    存档一个字节都不动。
    """
    build_snapshot(tmp_path)
    path = records_dir(tmp_path) / "jyRec1.json"
    detail = json.loads(path.read_text("utf-8"))
    detail["stock"]["code"] = "sh999999"
    path.write_text(json.dumps(detail, ensure_ascii=False, indent=1), "utf-8")
    before = fingerprint(tmp_path)
    saved = detail

    ctx = lab.make_ctx(tmp_path)
    bridge.dispatch(ctx, "review.open", {"id": "B1"})          # 不再抛（降级复盘）

    got = snap(ctx)
    assert got["phase"] == "reviewing", "降级复盘也要进复盘态"
    review = got["review"]
    assert review["active"] is True
    assert review["number"] == 1 and review["label"] == "B1"
    error = review["error"]
    assert error is not None and error["code"] == "RESOURCE_MISSING"
    assert "找不到 B1 的行情（sh999999）" in error["title"], error
    assert "只给统计" in error["hint"], error

    # 游标与成交能恢复多少恢复多少；bars 为空就空
    assert got["session"]["index"] == 0, "降级复盘也停在窗口第 1 根"
    assert got["session"]["symbol"] == "sh999999", "双盲已解除：真代码照给"
    assert got["chart"]["bars"] == [], "取不到票就没有 K 线"
    assert len(got["chart"]["markers"]) == len(saved["trades"]), "成交照旧恢复"
    assert [row["reason"] for row in got["trades"]] == [
        row.get("reason", "") for row in saved["trades"]]
    assert got["settlement"] is not None, "「只给统计」：settlement 要有形状"
    assert len(got["settlement"]["full"]) == 14
    assert all(value in (0, 0.0) for value in got["settlement"]["full"].values()), \
        "快照档没有存 summary：14 项给空形状，不重算"
    assert fingerprint(tmp_path) == before, "降级复盘不许动存档一个字节"


def test_review_section_marks_the_archive_and_is_cleared_by_the_next_game(tmp_path):
    """`review` 分区（`docs/03` §7 票 03 增补）：记住档号，开新局 / 退出就清掉。"""
    build_snapshot(tmp_path)
    ctx = lab.make_ctx(tmp_path)
    assert snap(ctx)["review"] == {"active": False, "label": None,
                                   "number": None, "error": None}, "未复盘时是默认值"

    bridge.dispatch(ctx, "review.open", {"id": "B1"})
    got = snap(ctx)["review"]
    assert (got["active"], got["label"], got["number"], got["error"]) == (True, "B1", 1, None)

    bridge.dispatch(ctx, "review.exit", {})
    assert snap(ctx)["review"]["active"] is False, "退出复盘要收掉"
    assert snap(ctx)["review"]["label"] is None

    # 再从存档进来一次，然后开新局：训练态不是复盘，分区要清
    bridge.dispatch(ctx, "review.open", {"id": "B1"})
    assert snap(ctx)["review"]["active"] is True
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    bridge.dispatch(ctx, "train.start", {"cash": 100000, "span_days": 20,
                                         "random_pick": True})
    assert snap(ctx)["phase"] == "training"
    assert snap(ctx)["review"]["active"] is False, "开新局之后不该还挂着上一条档"


# ---------------------------------------------------------------- 两种档

def test_snapshot_and_finished_archives_open_the_same_way(tmp_path):
    """判据 11：训练中存的「快照」档与结算后的「已完成」档行为一致。"""
    build_snapshot(tmp_path)                     # B1：训练中存（快照）
    build_finished(tmp_path)                     # B2：结算后存（已完成）

    assert detail_of(tmp_path, 1)["archive"]["status"] == archive.STATUS_SNAPSHOT
    assert detail_of(tmp_path, 2)["archive"]["status"] == archive.STATUS_DONE

    for ident, number in (("B1", 1), ("B2", 2)):
        ctx = reopen(tmp_path, ident)
        got = snap(ctx)
        session = got["session"]
        assert got["phase"] == "reviewing", ident
        assert session["index"] == 0, ident
        assert session["symbol"] == CODE, ident
        assert session["hide_date"] is False, ident
        assert len(got["chart"]["markers"]) == len(
            detail_of(tmp_path, number)["trades"]), ident
        assert [row["reason"] for row in got["trades"]] == [
            row.get("reason", "") for row in detail_of(tmp_path, number)["trades"]], ident


def test_review_of_a_snapshot_stops_at_the_saved_cursor(tmp_path):
    """`docs/02` §7.5：快照档进复盘只到按下那一刻的游标，后面的 K 线不出现也不剧透。"""
    build_snapshot(tmp_path, steps=12)
    saved = detail_of(tmp_path)
    ctx = reopen(tmp_path)
    bars = snap(ctx)["chart"]["bars"]
    assert len(bars) == int(saved["cursor"]) + 1, "全览只到存档时的游标"
    assert bars[-1]["t"] == fmt(int(saved["current_date"]))
    session = snap(ctx)["session"]
    assert session["index"] == 0
    assert session["total"] >= len(bars) - int(saved["start_index"]), "窗口不长于这一段"


def test_switching_archives_recomputes_the_revealed_segment(tmp_path):
    """连着读两条档：全览按**这一档**的游标重算，不把上一条的末端带过来。"""
    build_snapshot(tmp_path, steps=200)          # B1：游标很远
    build_snapshot(tmp_path, steps=1)            # B2：游标很近
    ctx = reopen(tmp_path, "B1")
    first = len(snap(ctx)["chart"]["bars"])

    bridge.dispatch(ctx, "review.open", {"id": "B2"})

    got = snap(ctx)
    second = len(got["chart"]["bars"])
    assert second == int(detail_of(tmp_path, 2)["cursor"]) + 1
    assert second < first, "上一条档的全览末端不许带过来"
    assert got["session"]["index"] == 0 and got["phase"] == "reviewing"


def test_review_reads_a_later_game_without_revealing_the_earlier_one(tmp_path):
    """读完一条档再读另一条：全览按**这一档**的游标重算，上一条的末端不带过来。

    （续训时代那条判据的另一半 ——「训练态不带全览末端」——随续训一起消失；
    这里守的是仍然存在的那一半：换档只换这一档的已揭示段。）
    """
    build_snapshot(tmp_path, steps=200)          # B1（游标远）
    build_snapshot(tmp_path, steps=1)            # B2（游标近：先读它）
    ctx = reopen(tmp_path, "B2")
    first = len(snap(ctx)["chart"]["bars"])

    bridge.dispatch(ctx, "review.open", {"id": "B1"})

    got = snap(ctx)
    assert got["phase"] == "reviewing"
    assert len(got["chart"]["bars"]) == int(detail_of(tmp_path, 1)["cursor"]) + 1
    assert len(got["chart"]["bars"]) > first, "换到游标更远的那一档：全览要跟着长"
    assert got["session"]["index"] == 0


# ---------------------------------------------------------------- 从续训搬过来的判据

def test_review_falls_back_to_the_v1_cursor_when_the_resume_block_is_empty(tmp_path):
    """`resume` 子对象坏了还有 v1 顶层的 `cursor` 兜底（老档 / 手改档都走这条）。"""
    build_snapshot(tmp_path, steps=4)
    path = records_dir(tmp_path) / "jyRec1.json"
    detail = json.loads(path.read_text("utf-8"))
    assert detail["resume"]["cursor"] == detail["cursor"]
    detail["resume"] = {}                                   # 只剩 v1 的键
    path.write_text(json.dumps(detail, ensure_ascii=False), "utf-8")

    got = snap(reopen(tmp_path))
    assert got["phase"] == "reviewing"
    assert got["session"]["index"] == 0
    # 全览只到 v1 的 cursor 那一根（窗口末端 = 存档那一刻）
    assert len(got["chart"]["bars"]) == int(detail["cursor"]) + 1


def test_review_keeps_the_expired_latch(tmp_path):
    """到期位是锁存位：存档里存过 `span_end_reached`，读档进复盘仍然是到期的。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, span_days=40, hide_name=False)
    lab.advance(ctx, 60)                                    # 40 天窗口很快就到底
    assert lab.session_of(ctx).expired is True
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})

    assert snap(reopen(tmp_path))["session"]["expired"] is True


def test_review_restores_the_stop_price(tmp_path):
    """止损位存在明细里：读档进复盘时账本里读得到（复盘态改不了，但要看得到）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 3)
    bridge.dispatch(ctx, "mark.stop", {"price": 9.87})       # 票 13 的止损位
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})

    again = reopen(tmp_path)
    assert live.stop_price(again) == pytest.approx(9.87)
    assert snap(again)["account"]["stop_price"] == pytest.approx(9.87)


def test_review_keeps_the_cash_and_the_two_legs_written_in_the_archive(tmp_path):
    """账本与游标三项（现金 / 多头 / 空头）与明细里那一份逐值相等。"""
    build_snapshot(tmp_path, steps=12)
    saved = detail_of(tmp_path)
    got = snap(reopen(tmp_path))
    assert got["account"]["cash"] == pytest.approx(float(saved["cash"]))
    assert got["account"]["long"]["qty"] == int(saved["long"]["qty"])
    assert got["account"]["long"]["cost"] == pytest.approx(float(saved["long"]["cost"]))
    assert got["account"]["short"]["qty"] == int(saved["short"]["qty"])
    assert len(got["trades"]) == len(saved["trades"])


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

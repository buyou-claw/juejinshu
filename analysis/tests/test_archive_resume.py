# -*- coding: utf-8 -*-
"""票 11 · 续训（`archive.resume`）：保存 → 关程序（内核重起）→ 继续训练。

判据（票面第 2 条）：游标、持仓、资金三项一致。

`docs/04` §7 末尾那条口径也在本文件里钉住：
* **v1 不落 bars** —— 续训时用 `stock.code` + `period` 重新向数据源要；
* **双盲假名不落档** —— 续训后重新生成假名，快照里不许出现真名与真日期。
"""
from __future__ import annotations

import json
import sys

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.domain import archive
from juejinshu.kernel import bridge
from juejinshu.kernel.providers import live

import archive_lab as lab

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.kernel


def open_a_position(ctx):
    """开一手多单，好让「持仓」这一项有内容可对。"""
    session = lab.session_of(ctx)
    session.submit_order("buy", 100, None, reason="测试用开仓")
    return session


# ---------------------------------------------------------------- 三项一致

def test_resume_after_restart_keeps_cursor_position_and_cash(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)      # 关掉双盲：先只验「一致」
    lab.advance(ctx, 12)
    open_a_position(ctx)
    lab.advance(ctx, 3)

    session = lab.session_of(ctx)
    before = {
        "cursor": session.cursor,
        "start": session.start_index,
        "stop": session.stop_index,
        "code": session.code,
        "cash": session.cash,
        "long": session.long.to_dict(),
        "trades": len(session.trades),
        "equity": session.equity(),
    }
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})   # 关程序前的收摊

    again = lab.make_ctx(tmp_path)               # 内核重起：内存全丢，只剩盘上的档
    assert lab.session_of(again).opened is False
    bridge.dispatch(again, "archive.resume", {"id": "B1"})

    restored = lab.session_of(again)
    assert restored.opened is True
    assert restored.cursor == before["cursor"]
    assert restored.start_index == before["start"]
    assert restored.stop_index == before["stop"]
    assert restored.code == before["code"]
    assert restored.cash == pytest.approx(before["cash"])
    assert restored.long.to_dict() == before["long"]
    assert len(restored.trades) == before["trades"]
    assert restored.equity() == pytest.approx(before["equity"])
    # phase 回到训练中（界面据此换屏）
    assert lab.snapshot(again)["phase"] == "training"


def test_resume_continues_advancing_from_the_saved_bar(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "archive.save", {})
    cursor = lab.session_of(ctx).cursor

    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    lab.advance(again, 1)
    assert lab.session_of(again).cursor == cursor + 1
    assert lab.snapshot(again)["session"]["index"] >= 0


def test_resume_keeps_the_expired_latch(tmp_path):
    """到期位是锁存位：存档里存过 `span_end_reached`，续回来仍然只拦开仓。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, span_days=40, hide_name=False)
    lab.advance(ctx, 60)                          # 走到底（40 天窗口很快就到）
    assert lab.session_of(ctx).expired is True
    bridge.dispatch(ctx, "archive.save", {})

    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    assert lab.session_of(again).expired is True
    with pytest.raises(KernelError) as exc:
        lab.session_of(again).submit_order("buy", 100, None)
    assert exc.value.code == "EXPIRED"


def test_resume_restores_the_stop_price(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 3)
    bridge.dispatch(ctx, "mark.stop", {"price": 9.87})       # 票 13 的止损位
    bridge.dispatch(ctx, "archive.save", {})

    again = lab.make_ctx(tmp_path)
    assert live.stop_price(again) is None
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    assert live.stop_price(again) == pytest.approx(9.87)


def test_resume_uses_the_resume_subobject_for_the_cursor(tmp_path):
    """`resume` 子对象是 v2 自己的那一份：它坏了还有 v1 的 `cursor` 兜底。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 4)
    bridge.dispatch(ctx, "archive.save", {})
    path = lab.records_dir_of(ctx) / "jyRec1.json"
    detail = json.loads(path.read_text("utf-8"))
    assert detail["resume"]["cursor"] == detail["cursor"]
    detail["resume"] = {}                                   # 只剩 v1 的键
    path.write_text(json.dumps(detail, ensure_ascii=False), "utf-8")

    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    assert lab.session_of(again).cursor == detail["cursor"]


# ---------------------------------------------------------------- 双盲

def test_resume_regenerates_the_alias_and_never_leaks_the_real_name(tmp_path):
    """`docs/04` §7 末尾：假名不落档；续训后重新生成，快照里仍是 `GP########`。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=True, hide_date=True)
    lab.advance(ctx, 6)
    first_alias = lab.session_of(ctx).label
    bridge.dispatch(ctx, "archive.save", {})

    detail_text = (lab.records_dir_of(ctx) / "jyRec1.json").read_text("utf-8")
    assert first_alias not in detail_text                    # 假名没落档

    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    session = lab.session_of(again)
    assert session.label.startswith("GP")
    assert session.label != first_alias                      # 重新生成
    snap = lab.snapshot(again)
    assert snap["session"]["symbol"] is None                 # 真代码不进快照
    assert snap["session"]["symbol_label"] == session.label
    assert snap["session"]["bar"]["time"] == ""              # 真日期也不进
    assert "sh600000" not in json.dumps(snap["session"], ensure_ascii=False)
    assert "2019" not in json.dumps(snap["session"], ensure_ascii=False)


def test_resume_without_hiding_shows_the_real_name(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "archive.save", {})
    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    assert lab.session_of(again).label == "测试000"
    assert lab.snapshot(again)["session"]["symbol"] == "sh600000"


# ---------------------------------------------------------------- 拒绝路径

def test_resume_refuses_while_training(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.resume", {"id": "B1"})
    assert exc.value.code == "BAD_PHASE"


def test_resume_of_a_missing_archive_says_so(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.resume", {"id": "B9"})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert "B9" in exc.value.text


def test_resume_of_an_index_only_archive_says_what_is_missing(tmp_path):
    """v1 的老档可能只有 `jyRecN.ini`（Delphi 转储）：能列、不能续，且说清为什么。"""
    ctx = lab.make_ctx(tmp_path)
    archive.write_index(lab.records_dir_of(ctx), [archive.Record(
        number=2, jy_date="2026-11-20", start_date=20200102, end_date=20201231,
        file_name="jyRec2.ini", initial_cash=100000.0, pnl=100.0, status="已完成")],
        record_num=2)
    bridge.dispatch(ctx, "archive.list", {})
    assert lab.snapshot(ctx)["home"]["archives"][0]["has_detail"] is False
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.resume", {"id": "B2"})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert "jyRec2.json" in exc.value.text


@requires_lib
def test_resume_against_the_real_resource_lib(tmp_path):
    """真数据一条：真库里随机一局 → 存 → 重起 → 续训，游标/持仓/现金三项一致。"""
    from juejinshu.kernel.api import KernelContext     # noqa: PLC0415

    ctx = KernelContext(root=tmp_path, seed=11)
    lab.start_session(ctx, span_days=300, hide_name=False)
    lab.advance(ctx, 8)
    open_a_position(ctx)
    session = lab.session_of(ctx)
    before = (session.cursor, session.long.qty, round(session.cash, 2))
    bridge.dispatch(ctx, "archive.save", {})

    again = KernelContext(root=tmp_path, seed=11)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    restored = lab.session_of(again)
    assert (restored.cursor, restored.long.qty, round(restored.cash, 2)) == before
    assert restored.code == session.code


def test_resume_restores_finished_flag_and_unlocks_name_only_when_settled(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=True, hide_date=True)
    lab.advance(ctx, 3)
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    lab.start_session(ctx, span_days=200, hide_name=True, hide_date=True)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "archive.save", {})

    settled_ctx = lab.make_ctx(tmp_path)
    bridge.dispatch(settled_ctx, "archive.resume", {"id": "B1"})
    settled_snap = lab.snapshot(settled_ctx)
    assert lab.session_of(settled_ctx).finished is True
    assert settled_snap["session"]["finished"] is True
    assert settled_snap["session"]["hide_name"] is False
    assert settled_snap["session"]["hide_date"] is False
    assert settled_snap["session"]["symbol"] == "sh600000"
    assert settled_snap["session"]["symbol_label"] == "测试000"

    active_ctx = lab.make_ctx(tmp_path)
    bridge.dispatch(active_ctx, "archive.resume", {"id": "B2"})
    active_snap = lab.snapshot(active_ctx)
    assert lab.session_of(active_ctx).finished is False
    assert active_snap["session"]["finished"] is False
    assert active_snap["session"]["hide_name"] is True
    assert active_snap["session"]["symbol"] is None
    assert active_snap["session"]["symbol_label"].startswith("GP")


def test_settled_archive_resume_exits_cleanly_on_nav_back_and_blocks_trading_and_replay(tmp_path):
    """已结算档读回的回看态：点返回直接回首页（不弹确认框），且下单/推进/止损均被内核拒绝。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=True, hide_date=True)
    lab.advance(ctx, 3)
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    before_cursor = lab.session_of(again).cursor

    for cmd, args in (
        ("order.open", {"side": "buy"}),
        ("order.plan", {"side": "buy", "fraction": 0.25}),
        ("order.submit", {"side": "buy", "qty": 100}),
        ("order.hold", {}),
        ("replay.next", {}),
        ("replay.play", {}),
        ("replay.speed", {"speed": 2}),
        ("mark.stop", {"price": 10.0}),
        ("train.finish", {}),
    ):
        with pytest.raises(KernelError) as exc:
            bridge.dispatch(again, cmd, args)
        assert exc.value.code == "BAD_PHASE", (cmd, exc.value.code)

    assert lab.session_of(again).cursor == before_cursor
    assert lab.snapshot(again)["chart"]["markers"] == []

    # 复盘画线仍通并自动落盘，返回直回 idle 且不弹三选一确认框
    bridge.dispatch(again, "draw.add", {
        "kind": "horizontal", "period": "1d",
        "points": [{"date": 20190102, "price": 10.5}],
    })
    bridge.dispatch(again, "nav.back", {})
    snap_after = lab.snapshot(again)
    assert snap_after["phase"] == "idle"
    assert not (snap_after.get("dialogs") or {}).get("confirm")

    reopened = lab.make_ctx(tmp_path)
    bridge.dispatch(reopened, "archive.resume", {"id": "B1"})
    assert len(lab.snapshot(reopened)["chart"]["drawings"]) == 1


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

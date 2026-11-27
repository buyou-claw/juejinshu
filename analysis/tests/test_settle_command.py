# -*- coding: utf-8 -*-
"""票 09 · 内核命令：结束三选一 + `settlement` 分区 + `settle.jump`（`docs/03` §5/§8）。

判据（票面 2/3/4/5）：
* `train.finish` 不带 `choice` = 「结束并结算」按下那一下：**只问不动**（三选一进
  `dialogs.confirm`，阶段与持仓都不变）；
* `settle`：**先强平 → 再算统计 → 再写存档**，阶段进 `reviewing`；
* `abandon`：回 `idle`、会话关掉、**不写存档**；
* `continue`：留在 `training`，`expired` 锁存位不回落；
* 写存档归票 11，本票只调它的接口（把调用参数钉死，11 照着实现）；
* `settle.jump`：把游标定位到某条买卖点所在的那根（复盘定位）。

真值来源：`docs/03` §8 的形状与 `docs/04` §6 的口径（14 项的具体数字由
`test_stats_*.py` 的手算与 v1 对照钉住，这里只钉**命令层**的行为与副作用）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import archive
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live, settle as settle_provider

from settle_helpers import FakeLib, flat_bars

pytestmark = pytest.mark.kernel

_SAVED = dict(bridge._HANDLERS)

START_ARGS = {"cash": 100000, "span_days": 8, "allow_short": True,
              "hide_date": True, "hide_name": True, "random_pick": False}


@pytest.fixture()
def ctx(tmp_path):
    context = api.KernelContext(root=tmp_path, resource_lib=FakeLib(flat_bars(400)))
    yield context
    bridge._HANDLERS.update(_SAVED)


def snap(ctx) -> dict:
    return api.snapshot(ctx)


def start(ctx, **extra) -> dict:
    args = dict(START_ARGS)
    args.update(extra)
    bridge.dispatch(ctx, "train.start", args)
    return snap(ctx)


def trade_some(ctx) -> None:
    """在窗口里做两笔（一开一平），让结算有东西可算。"""
    bridge.dispatch(ctx, "replay.next", {})
    session = live.current_session(ctx)
    session.submit_order("buy", 1000, session.price())
    bridge.dispatch(ctx, "replay.next", {})
    session.submit_order("sell", 1000, session.price())


# ---------------------------------------------------------------- 只问不动

def test_finish_without_choice_only_asks_and_changes_nothing(ctx):
    """「结束并结算」按下的那一下：三选一进确认框，阶段/持仓/成交都不动。"""
    start(ctx)
    trade_some(ctx)
    before = snap(ctx)
    assert before["dialogs"]["confirm"] is None

    bridge.dispatch(ctx, "train.finish", {})

    got = snap(ctx)
    confirm = got["dialogs"]["confirm"]
    assert confirm is not None, "按「结束并结算」要弹三选一"
    assert confirm["choices"] == ["settle", "abandon", "continue"]
    assert "结算" in confirm["text"] or "结算" in confirm["title"]
    assert got["phase"] == "training", "还没选，不该离开训练"
    assert got["account"]["long"]["qty"] == before["account"]["long"]["qty"]
    assert len(got["trades"]) == len(before["trades"])
    assert got["settlement"] is None


def test_finish_without_choice_needs_an_open_session(ctx):
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "train.finish", {})
    assert exc.value.code == "BAD_PHASE"


# ---------------------------------------------------------------- 结算

def test_settle_force_closes_then_publishes_the_settlement(ctx):
    start(ctx)
    trade_some(ctx)
    # 留一笔多头开着，验证「先强平」
    session = live.current_session(ctx)
    session.submit_order("buy", 500, session.price())
    assert session.long.qty == 500

    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    got = snap(ctx)
    assert got["phase"] == "reviewing", "结算后进复盘态（结算屏）"
    assert got["account"]["long"]["qty"] == 0, "结算要先强平"
    assert got["account"]["short"]["qty"] == 0
    payload = got["settlement"]
    assert payload is not None
    assert set(payload) == {"summary", "full", "markers", "csv_path"}
    assert len(payload["full"]) == 14
    assert set(payload["summary"]) == set(settle_provider.settlement.SUMMARY_KEYS)
    # 三笔成交（买开/卖平/买开）+ 强平一笔 = 4 笔
    assert payload["full"]["trades"] == 4
    assert [m["action"] for m in payload["markers"]] == ["买开仓", "卖平仓", "买开仓", "卖平仓"]
    assert all("index" in m for m in payload["markers"])
    assert payload["full"]["market_value"] == 0.0, "强平之后没有持仓市值"
    assert got["dialogs"]["confirm"] is None, "选完就不该还挂着确认框"


def test_settle_clears_the_confirm_dialog(ctx):
    start(ctx)
    bridge.dispatch(ctx, "train.finish", {})
    assert snap(ctx)["dialogs"]["confirm"] is not None
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    assert snap(ctx)["dialogs"]["confirm"] is None


def test_settle_reveals_the_real_symbol_and_dates_for_the_review(ctx):
    """`docs/04` §8 / `docs/03` §10：结算后才给真代码与真日期（回看要用）。"""
    start(ctx)
    training = snap(ctx)
    assert training["session"]["symbol"] is None
    assert training["session"]["bar"]["time"] == ""
    assert all(row["t"] == "" for row in training["chart"]["bars"])

    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    got = snap(ctx)
    assert got["session"]["symbol"] == "sh600000"
    assert got["session"]["bar"]["time"].count("-") == 2
    assert got["chart"]["bars"][-1]["t"].count("-") == 2


# ---------------------------------------------------------------- 放弃 / 继续

def test_abandon_returns_to_idle_and_writes_nothing(ctx, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(archive, "save_record",
                        lambda **kw: calls.append(kw) or {"id": "B1"})
    start(ctx)
    trade_some(ctx)

    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})

    got = snap(ctx)
    assert got["phase"] == "idle"
    assert got["settlement"] is None, "放弃不结算"
    assert got["session"]["symbol"] is None and got["session"]["index"] == 0
    assert calls == [], "放弃不写存档"


def test_continue_stays_in_training_and_the_expired_latch_does_not_fall_back(ctx):
    start(ctx)
    for _ in range(12):                       # 推过窗口终点
        bridge.dispatch(ctx, "replay.next", {})
    got = snap(ctx)
    assert got["session"]["expired"] is True

    bridge.dispatch(ctx, "train.finish", {"choice": "continue"})

    got = snap(ctx)
    assert got["phase"] == "training"
    assert got["session"]["expired"] is True, "「继续」不许把到期锁存位放回假"
    assert got["settlement"] is None


# ---------------------------------------------------------------- 写存档接口（归票 11）

def test_settle_writes_one_archive_through_the_archive_save_command(ctx, monkeypatch):
    """结算写**一条**存档，且走的是票 11 的 `archive.save` 命令（唯一写档入口）。

    早期版本这里钉的是「直接调 `archive.save_record(session=…, settlement=…, root=…)`」——
    那是票 09 单方面假设的接口，票 11 落地后真实签名是 `save_record(records_dir, session, *, …)`，
    两个并行分支各自「测过了」，合起来却一次都没真写盘（幸好被这条用例逮到）。
    现在钉的是**行为**：结算后 `records/` 里必须多出一条存档、且只多一条。
    """
    calls: list[str] = []
    real = bridge._HANDLERS.get("archive.save")
    assert real is not None, "archive.save 必须已经挂上（票 11）"

    def spy(state, args):
        calls.append("archive.save")
        return real(state, args)

    monkeypatch.setitem(bridge._HANDLERS, "archive.save", spy)
    start(ctx)
    trade_some(ctx)

    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    assert calls == ["archive.save"], "结算要且只写一次存档"
    records = Path(str(ctx.root)) / "records"
    history = records / "history.ini"
    assert history.is_file(), "结算后必须落 history.ini"
    text = history.read_bytes().decode("gbk")
    assert "[System]" in text and "RecordNum=1" in text, text
    session = live.current_session(ctx)
    assert session.opened is True, "存档要用会话终态（游标/起止/成交）"
    assert session.long.qty == 0 and session.short.qty == 0, "存档前必须已经强平"
    assert snap(ctx)["settlement"]["full"]["trades"] == 2


def test_settle_still_works_when_writing_the_archive_fails(ctx, monkeypatch):
    """写档失败不是结算失败：`archive.save` 抛错时结算屏照出（票 09 判据）。

    票 11 落地后 `save_record` 不再是桩，所以这里直接把 `archive.save` 命令打成
    `ARCHIVE_FAILED`（真实失败形态：目录不可写），断言的意图与桩期完全一样。
    """
    start(ctx)
    trade_some(ctx)

    def boom(_ctx, _args):
        raise KernelError("ARCHIVE_FAILED", "写不了存档目录，这一局还在；检查目录权限后重试")

    monkeypatch.setitem(bridge._HANDLERS, "archive.save", boom)   # 只在这一条用例里坏掉

    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    got = snap(ctx)
    assert got["phase"] == "reviewing"
    assert got["settlement"] is not None


# ---------------------------------------------------------------- 点行跳转

def test_settle_jump_moves_the_cursor_to_the_marker(ctx):
    start(ctx)
    trade_some(ctx)
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    markers = snap(ctx)["settlement"]["markers"]
    traded_bar = snap(ctx)["trades"][0]["time"]

    bridge.dispatch(ctx, "settle.jump", {"seq": markers[0]["seq"]})

    got = snap(ctx)
    assert got["phase"] == "reviewing", "跳转不该结束复盘态"
    assert got["session"]["index"] == markers[0]["index"]
    # 游标真的落在那笔成交所在的那根上（图上的末根就是它）
    assert got["session"]["bar"]["time"] == traded_bar
    assert got["chart"]["bars"][-1]["t"] == traded_bar

    bridge.dispatch(ctx, "settle.jump", {"seq": markers[-1]["seq"]})
    assert snap(ctx)["session"]["index"] == markers[-1]["index"]


def test_settle_jump_refuses_before_settlement(ctx):
    start(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "settle.jump", {"seq": 1})
    assert exc.value.code == "BAD_PHASE"


def test_settle_jump_rejects_an_unknown_marker(ctx):
    start(ctx)
    trade_some(ctx)
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "settle.jump", {"seq": 99})
    assert exc.value.code == "BAD_REQUEST"


# ---------------------------------------------------------------- 一次一局

def test_a_new_game_does_not_show_the_previous_settlement(ctx):
    start(ctx)
    trade_some(ctx)
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    assert snap(ctx)["settlement"] is not None

    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    start(ctx)

    assert snap(ctx)["settlement"] is None

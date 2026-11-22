# -*- coding: utf-8 -*-
"""票 10 · 买卖点理由的**单源**与**删除成交**（内核侧，`note.*` / `chart.markers` / `trade.delete`）。

判据（票面 1/2/3）：
1. `note.open {seq}` → `dialogs.note = {seq, text, editing}`；`note.close` 收起；
   `note.save {seq, text}` 写进**那笔成交的 `reason`**；
2. 四处同源（`adr/0005`）：`trades[].reason`、`chart.markers[].reason`、
   `settlement.markers[].reason`、`tools.journal[].reason` —— 改一次全变；
3. `trade.delete {seq}`：那笔的 reason 在任何地方都不再出现，资金/持仓/统计同步
   （结算 payload 走 `settlement.build` 重算一遍）。

坐标口径（lead 2026-11-21 定）：
* `chart.markers[].index` = `trades[].index − session.start_index`（与 `settlement.markers`、
  `session.index` 同一套窗口相对下标）；
* `chart.markers[].chart_index` = 它在 `chart.bars` 数组里的位置（`chart.js` 只按
  `chart_index − windowInfo().from` 落笔）；算不出来（还没揭示/滚出窗口）给 `null`。

期望值手算，不从实现反推：横盘 10.00、1000 股、费率 0.003 →
买开 `cash = 100000 − 10000 − 30 = 89970`；卖平 `pnl = 10000 − 30 − 10030 = −60`、
`cash = 89970 + 10000 − 30 = 99940`。
"""
from __future__ import annotations

import datetime
import sys

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.kernel import api, bridge

CODE = "sh600000"
NAME = "浦发银行"
PRICE = 10.0
QTY = 1000
#: 从存档进的复盘里的拒绝文案（`docs/02` §7.5；逐字）
READ_ONLY_TEXT = "复盘只能看：交易与推进已关闭"


def _dates(n: int, first: int = 20240102) -> list[int]:
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def flat_bars(n: int = 900, price: float = PRICE) -> list[Bar]:
    return [Bar(date, 0, price, price, price, price, 1000.0, price, 1)
            for date in _dates(n)]


class FakeLib:
    """一只票的假资源库（`blind.pick` 与 `_symbol_meta` 要的那几口）。"""

    def __init__(self, bars: list[Bar], code: str = CODE, name: str = NAME,
                 market: str = "sh") -> None:
        from pathlib import Path

        self._bars = list(bars)
        self._code, self._name, self._market = code, name, market
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self._code, "name": self._name, "market": self._market}]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars) if code == self._code else []


def make_ctx(tmp_path, *, hide_date: bool = False, hide_name: bool = False) -> api.KernelContext:
    lib = FakeLib(flat_bars())
    ctx = api.KernelContext(root=tmp_path / "run", resource_lib=lib, seed=7)
    ctx.settings = config.Settings(initial_cash=100000.0, span_days=313,
                                   allow_short=True, hide_date=hide_date,
                                   hide_name=hide_name)
    return ctx


def start(ctx: api.KernelContext, *, span: int = 40) -> dict:
    bridge.dispatch(ctx, "train.start", {
        "cash": 100000.0, "span_days": span, "allow_short": True,
        "hide_date": False, "hide_name": False, "symbol": CODE})
    return api.snapshot(ctx)


def buy(ctx: api.KernelContext, reason: str = "") -> dict:
    bridge.dispatch(ctx, "replay.next", {})
    bridge.dispatch(ctx, "order.submit", {"side": "buy", "qty": QTY, "price": PRICE})
    if reason:
        bridge.dispatch(ctx, "note.save", {"seq": 1, "text": reason})
    return api.snapshot(ctx)


def sell(ctx: api.KernelContext) -> None:
    bridge.dispatch(ctx, "replay.next", {})
    bridge.dispatch(ctx, "order.submit", {"side": "sell", "qty": QTY, "price": PRICE})


def settle(ctx: api.KernelContext) -> dict:
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    return api.snapshot(ctx)


# ---------------------------------------------------------------- note.*

def test_note_open_on_a_trade_without_reason_shows_empty_text(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    snap = buy(ctx)
    assert snap["dialogs"]["note"] is None, "默认折叠：没有理由气泡"

    bridge.dispatch(ctx, "note.open", {"seq": 1})
    note = api.snapshot(ctx)["dialogs"]["note"]
    assert note == {"seq": 1, "text": "", "editing": False}
    # 空理由点开 = 「添加理由」（文案由界面按 text 是否为空决定，内核只给空串）
    assert note["text"] == ""


def test_note_open_with_editing_flag_is_the_double_click_state(tmp_path):
    """双击（PC）进编辑：同一条 `note.open`，多一个 `editing`（契约只增不改）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    bridge.dispatch(ctx, "note.open", {"seq": 1, "editing": True})
    assert api.snapshot(ctx)["dialogs"]["note"]["editing"] is True
    # 取消 = 再发一次不带 editing 的 note.open（气泡留着、回到看的那一态）
    bridge.dispatch(ctx, "note.open", {"seq": 1})
    assert api.snapshot(ctx)["dialogs"]["note"]["editing"] is False


def test_note_close_folds_the_bubble(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    bridge.dispatch(ctx, "note.open", {"seq": 1})
    bridge.dispatch(ctx, "note.close", {})
    assert api.snapshot(ctx)["dialogs"]["note"] is None


def test_note_save_writes_the_trade_reason_and_closes_the_bubble(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    bridge.dispatch(ctx, "note.open", {"seq": 1, "editing": True})
    bridge.dispatch(ctx, "note.save", {"seq": 1, "text": "  回踩 20 日线支撑  "})
    snap = api.snapshot(ctx)
    assert snap["trades"][0]["reason"] == "回踩 20 日线支撑", "理由写进那笔成交（两端空白去掉）"
    assert snap["dialogs"]["note"] is None, "保存后收起来（docs/02 §7.2 的四态）"


def test_note_save_on_an_unknown_seq_is_an_error(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "note.save", {"seq": 99, "text": "没有这一笔"})
    assert exc.value.code == "BAD_ARGS"


# ---------------------------------------------------------------- markers 形状

def test_chart_markers_carry_both_coordinate_sets(tmp_path):
    """`index` 窗口相对、`chart_index` 是 `chart.bars` 的数组下标（lead 定的口径）。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    snap = buy(ctx)
    session = snap["session"]
    marker = snap["chart"]["markers"][0]
    trade = snap["trades"][0]
    # 窗口起点在整条日线里的绝对下标（快照不外露它，但 bars 根数 + index 能反推出）
    start_index = len(snap["chart"]["bars"]) - 1 - session["index"]
    assert start_index > 0, "随机开局应从 warmup 之后起步（起点不是 0）"
    assert marker["seq"] == 1
    assert marker["side"] == "buy"
    assert marker["price"] == pytest.approx(PRICE)
    assert session["index"] == 1, "推进过一根之后成交"
    assert marker["index"] == 1, "窗口相对 = 与 session.index / settlement.markers 同一套"
    assert marker["chart_index"] == trade["index"] == start_index + 1, \
        "chart.bars 从绝对 0 起（含左侧 warmup），数组下标 = 绝对下标（标注/尺子同一套）"
    assert marker["reason"] == "" and marker["has_reason"] is False
    assert marker["collapsed"] is True


def test_marker_turns_expanded_and_dotted_when_the_reason_is_saved(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx, reason="放量突破")
    bridge.dispatch(ctx, "note.open", {"seq": 1})
    snap = api.snapshot(ctx)
    marker = snap["chart"]["markers"][0]
    assert marker["has_reason"] is True and marker["reason"] == "放量突破"
    assert marker["collapsed"] is False, "开着的那一条 = 展开态（其余折叠）"


# ---------------------------------------------------------------- 四处同源

def test_one_reason_shows_up_in_four_places_and_changing_it_changes_all(tmp_path):
    """`adr/0005`：图上气泡 / 成交记录 / CSV（这里看列数据）/ 交易日志 / 结算右卡 同一字段。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx, reason="第一句理由")
    sell(ctx)
    snap = settle(ctx)

    def four(text):
        got = api.snapshot(ctx)
        rows = {str(row["seq"]): row for row in got["trades"]}
        markers = {str(row["seq"]): row for row in got["chart"]["markers"]}
        journal = {str(row["seq"]): row for row in got["tools"]["journal"]}
        settlement_markers = {str(row["seq"]): row for row in got["settlement"]["markers"]}
        assert rows["1"]["reason"] == text
        assert markers["1"]["reason"] == text
        assert journal["1"]["reason"] == text
        assert settlement_markers["1"]["reason"] == text
        return got

    four("第一句理由")

    # 结算之后再改一次：四处一起跟着变（结算 payload 走 settlement.build 重算）
    bridge.dispatch(ctx, "note.save", {"seq": 1, "text": "复盘改写：追高"})
    got = four("复盘改写：追高")
    assert got["settlement"]["markers"][0]["reason"] == "复盘改写：追高"


# ---------------------------------------------------------------- 删除成交

def test_delete_trade_removes_the_reason_everywhere(tmp_path):
    """结算屏删一笔：理由与那笔成交一起消失，账本与 14 项统计跟着重算。

    `docs/02` §5：结算页交易记录每行末尾的「删」，点了就删（没有二次确认）。
    只读守卫只在**从存档进的复盘**里拦 `trade.delete`（`review.active`），结算屏
    （`reviewing` 但 `review.active == false`）照删 —— 删完 `_refresh_settlement`
    按剩下的成交重算，14 项随之变化。
    """
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    sell(ctx)
    bridge.dispatch(ctx, "note.save", {"seq": 2, "text": "要删掉的理由"})
    snap = settle(ctx)
    assert any(row["reason"] == "要删掉的理由"
               for row in snap["settlement"]["markers"])
    assert snap["review"]["active"] is False, "这是结算屏，不是从存档进的复盘（判据要有意义）"
    before = dict(snap["settlement"]["full"])
    assert len(before) == 14
    assert before["trades"] == 2 and before["market_value"] == pytest.approx(0.0)

    bridge.dispatch(ctx, "trade.delete", {"seq": 2})      # 删最后一笔（平仓）：账本仍然成立
    got = api.snapshot(ctx)
    assert [row["seq"] for row in got["trades"]] == [1]
    assert all("要删掉的理由" not in str(row.get("reason"))
               for row in got["trades"])
    assert all("要删掉的理由" not in str(row.get("reason"))
               for row in got["chart"]["markers"])
    assert all("要删掉的理由" not in str(row.get("reason"))
               for row in got["tools"]["journal"])
    assert all("要删掉的理由" not in str(row.get("reason"))
               for row in got["settlement"]["markers"])
    assert len(got["settlement"]["markers"]) == 1, "结算右卡跟着少一行（重算过）"

    # 14 项要跟着重算（不是停在删之前那一份）：删掉卖平之后还持着 1000 股——
    # 横盘 10.00、费率 0.003：买开 cash = 100000 − 10000 − 30 = 89970、
    # 持仓市值 = 1000 × 10.00 = 10000、总资产 = 99970、帐户盈亏 = −30、交易次数 = 1。
    after = got["settlement"]["full"]
    assert set(after) == set(before), "14 项的键要一模一样"
    assert after != before, "结算屏删成交之后 14 项必须重算"
    assert after["cash"] == pytest.approx(89970.0)
    assert after["market_value"] == pytest.approx(10000.0)
    assert after["equity"] == pytest.approx(99970.0)
    assert after["account_pnl"] == pytest.approx(-30.0)
    assert after["trades"] == 1
    assert got["account"]["long"]["qty"] == QTY, "账本按剩下的成交重放"


def test_trade_delete_is_still_refused_in_an_archive_review(tmp_path):
    """从存档进的复盘（`review.active`）里删成交仍被拒：`BAD_PHASE` + 逐字文案。

    只读的是「一篇已经结束的历史」——删成交会改账本（`adr/0011`、`docs/02` §7.5）。
    """
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    sell(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})

    again = make_ctx(tmp_path)                            # 关内核重开：只剩盘上的档
    bridge.dispatch(again, "review.open", {"id": "B1"})
    before = api.snapshot(again)
    assert before["review"]["active"] is True, "判据要有意义：这是从存档进的复盘"
    assert before["session"]["index"] == 0

    with pytest.raises(KernelError) as exc:
        bridge.dispatch(again, "trade.delete", {"seq": 2})
    assert exc.value.code == "BAD_PHASE"
    assert exc.value.text == READ_ONLY_TEXT, "拒绝文案逐字（docs/02 §7.5）"

    after = api.snapshot(again)
    assert after["trades"] == before["trades"], "被拒时账本一个字都不动"
    assert after["account"] == before["account"]
    assert after["settlement"]["full"] == before["settlement"]["full"]


def test_delete_a_trade_that_later_trades_depend_on_is_refused(tmp_path):
    """先买后卖：删掉那笔开仓会让后面的平仓变成「无仓平仓」——拒绝，并说清先删哪一笔。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx, reason="买")
    sell(ctx)
    before = api.snapshot(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "trade.delete", {"seq": 1})
    assert exc.value.code == "ORDER_REJECTED"
    assert "平仓" in exc.value.text
    after = api.snapshot(ctx)
    assert after["trades"] == before["trades"], "拒绝时账本一动不动"
    assert after["account"] == before["account"]


def test_delete_the_last_trade_restores_the_opening_state(tmp_path):
    """删掉最后一笔（卖平）：现金/持仓回退到「还持有 1000 股」的那一态。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    sell(ctx)
    bridge.dispatch(ctx, "trade.delete", {"seq": 2})
    got = api.snapshot(ctx)
    assert [row["seq"] for row in got["trades"]] == [1]
    assert got["trades"][0]["pnl"] is None, "开仓笔没有盈亏"
    assert got["account"]["cash"] == pytest.approx(89970.0)
    assert got["account"]["long"]["qty"] == QTY
    assert got["account"]["long"]["cost"] == pytest.approx(10.03)


def test_delete_a_close_that_funded_a_later_buy_is_refused(tmp_path):
    """买 1000 → 卖平 → 拿这笔钱满仓买 9900：删中间那笔平仓，后面的买入就没钱了。

    期望值手算（横盘 10.00、1000 股、费率 0.003）：
    `100000 − 10000 − 30 = 89970`；`89970 + 10000 − 30 = 99940`；`99940 − 99000 − 297 = 643`。
    删掉那笔平仓后重放只剩 `89970 − 99297 = −9327` —— 过去 `_check_replay`
    只查持仓，负现金放过去了（评审 §5.1 的实测）。
    """
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)                                             # 1 买开 1000 → cash 89,970
    sell(ctx)                                            # 2 卖平 1000 → cash 99,940
    bridge.dispatch(ctx, "replay.next", {})
    bridge.dispatch(ctx, "order.submit",
                    {"side": "buy", "qty": 9900, "price": PRICE})   # 3 满仓买 → cash 643
    before = api.snapshot(ctx)
    assert before["account"]["cash"] == pytest.approx(643.0)

    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "trade.delete", {"seq": 2})
    assert exc.value.code == "ORDER_REJECTED"
    assert "资金" in exc.value.text and "买入" in exc.value.text, exc.value.text

    after = api.snapshot(ctx)
    assert after["trades"] == before["trades"], "拒绝时账本一动不动"
    assert after["account"] == before["account"]
    assert after["account"]["cash"] > 0, "不许重放出负现金"


def test_delete_the_last_trade_keeps_the_cash_chain_sound(tmp_path):
    """删**最后一笔**不影响资金链（前面每笔买入的钱都在）：允许删。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)                                             # 1
    sell(ctx)                                            # 2
    bridge.dispatch(ctx, "replay.next", {})
    bridge.dispatch(ctx, "order.submit",
                    {"side": "buy", "qty": 9900, "price": PRICE})   # 3 最后一笔
    bridge.dispatch(ctx, "trade.delete", {"seq": 3})
    got = api.snapshot(ctx)
    assert [row["seq"] for row in got["trades"]] == [1, 2]
    assert got["account"]["cash"] == pytest.approx(99940.0), "回到卖平之后那一态"
    assert got["account"]["long"]["qty"] == 0


def test_delete_the_only_open_trade_returns_the_account_to_idle(tmp_path):
    """只有一笔开仓、还持着仓：删掉它就是「这一笔没发生过」。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx, reason="写错了的一句")
    bridge.dispatch(ctx, "trade.delete", {"seq": 1})
    got = api.snapshot(ctx)
    assert got["trades"] == []
    assert got["chart"]["markers"] == []
    assert got["tools"]["journal"] == []
    assert got["account"]["cash"] == pytest.approx(100000.0)
    assert got["account"]["long"]["qty"] == 0


def test_delete_trade_closes_a_bubble_pointing_at_it(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx, reason="要删")
    bridge.dispatch(ctx, "note.open", {"seq": 1})
    assert api.snapshot(ctx)["dialogs"]["note"]["seq"] == 1
    bridge.dispatch(ctx, "trade.delete", {"seq": 1})
    assert api.snapshot(ctx)["dialogs"]["note"] is None, "指着被删那笔的气泡要一起收掉"


def test_delete_trade_on_an_unknown_seq_is_an_error(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "trade.delete", {"seq": 42})
    assert exc.value.code == "BAD_ARGS"


def test_trade_delete_is_a_known_command():
    assert bridge.is_known("trade.delete"), "只增不改：新命令要进 KNOWN_COMMANDS"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

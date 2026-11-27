# -*- coding: utf-8 -*-
"""票 13 · 工具窗的数据面（`tools` 分区：交易记录 / 交易日志 / 原版明细）。

判据（票面 6、7 条）：
* `tools.open {name}` / `tools.close` 能开能关，名字只认三个；
* 三个窗口的数据都从快照 `tools` 分区来；06/07/09 还没交付时给**空态**，
  不编数据（`暂无成交记录` / `暂无交易日志`）；
* `tools.orig_detail` 读 `<JJS_ROOT>/records/history.ini`（票 11 写、本票只读），
  展示 11 列只读表格，格式逐字照 `docs/04` §7（`{:.0f}元`、`盈/亏`、全角破折号）；
* 没有这个文件 → 空态，不崩。

这些用例只碰内核（不起浏览器），快层。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data import resource as resource_mod
from juejinshu.kernel import api as kernel_api
from juejinshu.kernel import bridge
from juejinshu.kernel.api import KernelContext
from juejinshu.kernel.providers import live

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.kernel

#: 一份手写的 `history.ini`（GBK + CRLF，照 `docs/04` §7 的样例形状）。
#: 值都是死数：断言的是格式化口径，不是算出来的数（避免自证）。
HISTORY_INI = """[System]
RecordNum=2
[JyData1]
JyDate=2026-11-21
StartDate=20130308
Startid=121
EndDate=20140624
FileName=jyRec1.ini
CSZJ=100000
YkNum=-594
Days=313
[JyData2]
JyDate=2026-11-20
StartDate=20240301
Startid=200
EndDate=20250131
FileName=jyRec2.ini
CSZJ=50000
YkNum=1200
Status=已完成
"""

ARCHIVE_COLUMNS = ["存档编号", "训练日期", "起止K线", "天数", "初始资金",
                   "结束资金", "盈亏", "月收益率", "年收益率", "本次总收益",
                   "当前状态"]


def make_ctx(tmp_path: Path) -> KernelContext:
    ctx = KernelContext(root=tmp_path, seed=20260101)
    return ctx


def make_ctx_without_lib(tmp_path: Path) -> KernelContext:
    """没有资源库的内核：日历读不到 → 天数只能靠 `history.ini` 自己带（格式用例用它）。"""
    return KernelContext(root=tmp_path, seed=20260101,
                         resource_lib=resource_mod.ResourceLibrary(tmp_path / "空库"))


def write_history(tmp_path: Path, text: str = HISTORY_INI) -> Path:
    target = tmp_path / "records" / "history.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.replace("\n", "\r\n").encode("gbk"))
    return target


# ---------------------------------------------------------------- 开关

def test_tools_open_and_close_move_only_the_open_field(tmp_path):
    ctx = make_ctx(tmp_path)
    assert kernel_api.snapshot(ctx)["tools"]["open"] is None
    bridge.dispatch(ctx, "tools.open", {"name": "trade_history"})
    assert kernel_api.snapshot(ctx)["tools"]["open"] == "trade_history"
    bridge.dispatch(ctx, "tools.open", {"name": "orig_detail"})
    assert kernel_api.snapshot(ctx)["tools"]["open"] == "orig_detail"
    bridge.dispatch(ctx, "tools.close", {})
    assert kernel_api.snapshot(ctx)["tools"]["open"] is None


def test_tools_open_rejects_an_unknown_window(tmp_path):
    ctx = make_ctx(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "tools.open", {"name": "tradesummary"})
    assert exc.value.code == "BAD_ARGS"


# ---------------------------------------------------------------- 空态

def test_trade_history_and_journal_are_empty_until_trading_lands(tmp_path):
    """06/07/09 还没交付：空数组，界面按「暂无成交记录」显示，不编数据。"""
    ctx = make_ctx(tmp_path)
    bridge.dispatch(ctx, "train.start", {"cash": 100000, "span_days": 313,
                                         "random_pick": True})
    section = kernel_api.snapshot(ctx)["tools"]
    assert section["trade_history"] == []
    assert section["journal"] == []
    assert kernel_api.snapshot(ctx)["trades"] == []


def test_journal_rows_follow_the_trades_that_carry_a_reason(tmp_path):
    """交易日志 = 有理由的成交（数据源是 `trades`，只此一份）。"""
    ctx = make_ctx(tmp_path)
    bridge.dispatch(ctx, "train.start", {"cash": 100000, "span_days": 313,
                                         "random_pick": True})
    session = live.current_session(ctx)
    session.trades = [                                    # 假装 06/07 已经成交
        {"seq": 1, "time": "2024-05-06", "action": "买开仓", "price": 10.0,
         "qty": 100, "reason": "放量突破"},
        {"seq": 2, "time": "2024-05-07", "action": "卖平仓", "price": 10.5,
         "qty": 100, "reason": ""},
    ]
    section = kernel_api.snapshot(ctx)["tools"]
    assert [row["seq"] for row in section["trade_history"]] == [1, 2]
    assert section["journal"] == [{"seq": 1, "time": "2024-05-06",
                                   "action": "买开仓", "price": 10.0,
                                   "reason": "放量突破"}]
    del session.trades


# ---------------------------------------------------------------- 原版明细

def test_orig_detail_shows_the_eleven_columns_of_history_ini(tmp_path):
    """11 列 + 逐列格式照 `docs/04` §7；列表按编号**降序**。

    这里用「没有资源库」的内核：天数只能来自 `history.ini` 自带的 `Days`，
    断言就与机器上的资源库无关（日历现算那一条在下面单列）。
    """
    write_history(tmp_path)
    ctx = make_ctx_without_lib(tmp_path)
    detail = kernel_api.snapshot(ctx)["tools"]["orig_detail"]
    assert detail["exists"] is True
    assert detail["readonly"] is True
    assert detail["columns"] == ARCHIVE_COLUMNS
    assert detail["path"].endswith("history.ini")
    assert detail["rows"] == [
        ["B2", "2026-11-20", "2024-03-01—2025-01-31", "—", "50000元",
         "51200元", "盈", "—", "—", "2.40%", "已完成"],
        ["B1", "2026-11-21", "2013-03-08—2014-06-24", "313", "100000元",
         "99406元", "亏", "-0.04%", "-0.46%", "-0.59%", "已完成"],
    ], detail["rows"]


@requires_lib
def test_orig_detail_counts_the_trading_days_when_the_ini_has_none(tmp_path):
    """`history.ini` 不存天数时按交易日历现算（v1 也是写档时算，不落盘）。"""
    write_history(tmp_path)
    ctx = make_ctx(tmp_path)
    rows = kernel_api.snapshot(ctx)["tools"]["orig_detail"]["rows"]
    second = [row for row in rows if row[0] == "B2"][0]
    days = int(second[3])
    assert 200 < days < 260, days                      # 2024-03-01 ~ 2025-01-31 的交易日
    total = 1200 / 50000 * 100.0                       # 本次总收益 = 盈亏/初始资金
    assert second[9] == "{:.2f}%".format(total)
    assert second[7] == "{:.2f}%".format(total / (days / 20))     # 月收益率（简单除）
    assert second[8] == "{:.2f}%".format(total / (days / 240))    # 年收益率（简单除）


def test_orig_detail_without_the_file_is_an_empty_state(tmp_path):
    ctx = make_ctx(tmp_path)
    detail = kernel_api.snapshot(ctx)["tools"]["orig_detail"]
    assert detail["exists"] is False
    assert detail["rows"] == []
    assert detail["columns"] == ARCHIVE_COLUMNS
    assert detail["path"].endswith("history.ini")


def test_orig_detail_survives_a_garbage_file(tmp_path):
    """坏文件 / 读不动 → 空态 + 一句原因，不崩（AGENTS 硬规矩 3）。"""
    target = tmp_path / "records" / "history.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\x00\xff not an ini at all")
    ctx = make_ctx(tmp_path)
    detail = kernel_api.snapshot(ctx)["tools"]["orig_detail"]
    assert detail["exists"] is True
    assert detail["rows"] == []
    assert detail["note"]


def test_orig_detail_keeps_records_with_missing_fields(tmp_path):
    """少字段的那条也要露出来（缺的列给 `—`），不能因为一条坏记录整份丢掉。"""
    write_history(tmp_path, "[System]\nRecordNum=1\n[JyData7]\nJyDate=2026-01-02\n"
                            "CSZJ=20000\n")
    ctx = make_ctx_without_lib(tmp_path)
    rows = kernel_api.snapshot(ctx)["tools"]["orig_detail"]["rows"]
    assert len(rows) == 1
    row = rows[0]
    assert row[0] == "B7" and row[1] == "2026-01-02"
    assert row[2] == "—" and row[4] == "20000元"
    # 没有 YkNum → 盈亏/结束资金/收益率都给 `—`，不按 0 猜
    assert row[5] == "—" and row[6] == "—" and row[9] == "—"


def test_history_ini_parser_accepts_utf8_with_bom(tmp_path):
    target = tmp_path / "records" / "history.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\xef\xbb\xbf" + HISTORY_INI.replace("\n", "\r\n").encode("utf-8"))
    ctx = make_ctx(tmp_path)
    rows = kernel_api.snapshot(ctx)["tools"]["orig_detail"]["rows"]
    assert [row[0] for row in rows] == ["B2", "B1"]


def test_ui_section_still_carries_the_toast(tmp_path):
    """`tools` provider 同时是 `ui` 分区的产地（票 02 的提示条）——别拆散。"""
    ctx = make_ctx(tmp_path)
    ctx.ui["toast"] = {"text": "导出功能未就绪", "seq": 3}
    assert kernel_api.snapshot(ctx)["ui"]["toast"]["text"] == "导出功能未就绪"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

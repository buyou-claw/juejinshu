# -*- coding: utf-8 -*-
"""票 11 · 写档（`archive.save`）与首页存档列表 / 4 项统计。

判据（票面 1、4 条的一半）：
* 一局结束写下去，首页 `home.archives` 能看到，11 列在 `columns` 里；
* `jyRec<k>.json` 是 v1 `to_dict()` 的键 + `archive` + `summary` + `resume`；
* 首页 4 项统计（累计局数 / 胜率 / 累计收益率 / 最大回撤）跟着存档变；
* 双盲：训练中不把真实起止日期与真名漏进快照（`docs/03` §10、`docs/04` §7 末尾）。
"""
from __future__ import annotations

import json
import sys

import pytest

from juejinshu.domain import archive
from juejinshu.kernel import bridge

import archive_lab as lab

from v1_golden import LIB_PATH, requires_lib


# ---------------------------------------------------------------- 写档

def test_save_writes_both_files_and_the_index_row(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 3)
    bridge.dispatch(ctx, "archive.save", {})

    records_dir = lab.records_dir_of(ctx)
    ini = records_dir / "history.ini"
    detail = records_dir / "jyRec1.json"
    assert ini.is_file() and detail.is_file()

    text = ini.read_bytes().decode("gbk")
    assert "[System]" in text and "RecordNum=1" in text and "[JyData1]" in text
    assert "FileName=jyRec1.ini" in text

    records, record_num = archive.load_index(records_dir)
    assert record_num == 1
    assert len(records) == 1
    row = records[0].row()
    assert row[0] == "B1" and row[4] == "100000元"
    assert row[6] in ("盈", "亏")


def test_detail_keeps_the_v1_keys_plus_archive_summary_and_resume(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "archive.save", {})

    detail = json.loads((lab.records_dir_of(ctx) / "jyRec1.json").read_text("utf-8"))
    # v1 `engine.to_dict()` 的 18 个键（`docs/04` §7 逐字：version/stock/period/...）
    for key in ("version", "stock", "period", "start_index", "cursor", "cash",
                "long", "short", "realized", "current_date", "finished",
                "span_end_reached", "settings", "trades", "equity_curve",
                "stop_price", "stop_timing", "take_profit_pct"):
        assert key in detail, key
    assert set(detail["long"]) == {"qty", "cost", "today", "code", "mark_price"}
    assert set(detail["stock"]) == {"code", "name", "market"}
    # v1 有 15 项设置；v0.1 删了 `keep_lines`，新档写 14 项（老档读入时那一项被忽略）
    assert len(detail["settings"]) == 14
    assert "keep_lines" not in detail["settings"]
    # v2 增补的三块
    assert detail["archive"]["number"] == 1
    assert detail["archive"]["days"] > 0
    assert "summary" in detail
    assert "resume" in detail and detail["resume"]["cursor"] == detail["cursor"]
    # 双盲假名**不落档**（`docs/04` §7 末尾）：明细里不许出现 `GP########`
    assert "GP" not in json.dumps(detail, ensure_ascii=False)


def test_saving_the_same_game_twice_updates_the_same_record(tmp_path):
    """Ctrl+S 按两次不该凭空多出一条存档：同一局更新同一条。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "archive.save", {})
    first = lab.snapshot(ctx)["home"]["archives"][0]
    lab.advance(ctx, 3)
    bridge.dispatch(ctx, "archive.save", {})
    archives = lab.snapshot(ctx)["home"]["archives"]
    assert [item["id"] for item in archives] == ["B1"]
    assert archives[0]["days"] > first["days"]        # 多走了三根：天数是新的
    records, record_num = archive.load_index(lab.records_dir_of(ctx))
    assert len(records) == 1 and record_num == 1


def test_a_new_game_gets_a_new_number(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    lab.start_session(ctx, span_days=200)         # 换一局（跨度不同 → 指纹不同）
    bridge.dispatch(ctx, "archive.save", {})
    records, record_num = archive.load_index(lab.records_dir_of(ctx))
    assert [r.number for r in records] == [2, 1]
    assert record_num == 2


def test_save_without_a_session_is_a_phase_error(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    with pytest.raises(Exception) as exc:
        bridge.dispatch(ctx, "archive.save", {})
    assert getattr(exc.value, "code", "") == "BAD_PHASE"


# ---------------------------------------------------------------- 首页列表

def test_home_archives_carry_the_eleven_columns_and_four_stats(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 5)
    bridge.dispatch(ctx, "archive.save", {})

    snap = lab.snapshot(ctx)
    archives = snap["home"]["archives"]
    assert len(archives) == 1
    item = archives[0]
    # `docs/03` §7 的 6 个键
    for key in ("id", "time", "span", "return_pct", "win_rate", "symbol"):
        assert key in item, key
    assert item["id"] == "B1"
    # 只增的字段：11 列就在这里，界面的抽屉直接摆
    assert len(item["columns"]) == 11
    assert item["columns"][0] == "B1"
    # 训练中按 Ctrl+S 存的是**快照**（只能复盘；结算之后再存才变「已完成」）
    assert item["columns"][-1] == "快照"
    assert item["has_detail"] is True
    assert item["status"] == archive.STATUS_SNAPSHOT

    stats = snap["home"]["stats"]
    assert set(stats) == {"sessions", "win_rate", "cum_return", "max_drawdown"}
    assert stats["sessions"] == 1


def test_status_flips_to_done_once_the_same_game_is_settled(tmp_path):
    """同一局：训练中存一次（快照）→ 结算（票 09 把 phase 推到 reviewing）→ 再存。

    再存**更新同一条**而不是新开一条 —— 指纹（代码 + 起点 + 跨度）没变。
    """
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "archive.save", {})
    assert lab.snapshot(ctx)["home"]["archives"][0]["status"] == archive.STATUS_SNAPSHOT

    ctx.state.finish()                       # 这一步由票 09 做（settle）
    bridge.dispatch(ctx, "archive.save", {})
    archives = lab.snapshot(ctx)["home"]["archives"]
    assert [item["id"] for item in archives] == ["B1"]
    assert archives[0]["status"] == archive.STATUS_DONE
    assert archives[0]["columns"][-1] == "已完成"


def test_status_words_are_only_done_and_snapshot():
    """`docs/04` §7 第 11 列：取值只有 `已完成` / `快照`，`续训中` 不再产生。"""
    assert archive.STATUS_DONE == "已完成"
    assert archive.STATUS_SNAPSHOT == "快照"
    assert not hasattr(archive, "STATUS_RESUMING"), "续训中的常量要删掉（票 05）"


LEGACY_INI = (
    "[System]\r\nRecordNum=1\r\n[JyData1]\r\n"
    "JyDate=2026-11-20\r\nStartDate=20190102\r\nStartid=1\r\nEndDate=20190301\r\n"
    "FileName=jyRec1.ini\r\nCSZJ=100000\r\nYkNum=100\r\nStatus=续训中\r\n"
)


def test_legacy_resuming_archive_is_read_as_snapshot_without_touching_the_file(tmp_path):
    """老档里写着「续训中」：读出来不崩、按「快照」同等对待，盘上一个字都不改。"""
    ctx = lab.make_ctx(tmp_path)
    records_dir = lab.records_dir_of(ctx)
    records_dir.mkdir(parents=True, exist_ok=True)
    ini = records_dir / "history.ini"
    ini.write_bytes(LEGACY_INI.encode("gbk"))
    before = ini.read_bytes()

    records, _num = archive.load_index(records_dir)
    assert records[0].status == archive.STATUS_SNAPSHOT
    listed = archive.list_records(records_dir)
    assert listed[0].row()[-1] == "快照"
    assert listed[0].payload()["status"] == "快照"

    got = lab.snapshot(ctx)["home"]["archives"][0]
    assert got["status"] == "快照"
    assert got["columns"][-1] == "快照"
    assert ini.read_bytes() == before, "读一遍不许改盘上的字"


def test_legacy_resuming_status_shows_as_snapshot_in_the_orig_detail(tmp_path):
    """`tools.orig_detail`（原版明细）读同一个 `Status` 键：老值也按「快照」摆。"""
    ctx = lab.make_ctx(tmp_path)
    records_dir = lab.records_dir_of(ctx)
    records_dir.mkdir(parents=True, exist_ok=True)
    (records_dir / "history.ini").write_bytes(LEGACY_INI.encode("gbk"))

    bridge.dispatch(ctx, "tools.open", {"name": "orig_detail"})
    rows = lab.snapshot(ctx)["tools"]["orig_detail"]["rows"]
    assert rows and rows[0][-1] == "快照", rows


def test_ctrl_s_toast_says_snapshot_while_training_and_saved_after_settle(tmp_path):
    """提示条文案：训练中「已存快照 B<n>」，结算之后仍是「已存档 B<n>」。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "archive.save", {})
    assert lab.snapshot(ctx)["ui"]["toast"]["text"] == "已存快照 B1"
    detail = json.loads((lab.records_dir_of(ctx) / "jyRec1.json").read_text("utf-8"))
    assert detail["finished"] is False, "快照还没练完：finished=false（v1 同义）"

    ctx.state.finish()                       # 票 09 的结算把 phase 推到 reviewing
    bridge.dispatch(ctx, "archive.save", {})
    assert lab.snapshot(ctx)["ui"]["toast"]["text"] == "已存档 B1"
    detail = json.loads((lab.records_dir_of(ctx) / "jyRec1.json").read_text("utf-8"))
    assert detail["finished"] is True


def test_list_is_newest_first_and_the_index_survives_a_restart(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    lab.start_session(ctx, span_days=200)
    bridge.dispatch(ctx, "archive.save", {})

    again = lab.make_ctx(tmp_path)          # 内核重起：只有盘上的东西还在
    ids = [item["id"] for item in lab.snapshot(again)["home"]["archives"]]
    assert ids == ["B2", "B1"]


def test_archive_list_command_rescans_the_directory(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    assert lab.snapshot(ctx)["home"]["archives"] == []
    # 内核外有人丢了一份 history.ini（导入/拷盘）：`archive.list` 之后要能看见
    records_dir = lab.records_dir_of(ctx)
    archive.write_index(records_dir, [archive.Record(
        number=4, jy_date="2026-11-19", start_date=20200102, end_date=20201231,
        file_name="jyRec4.ini", initial_cash=80000.0, pnl=800.0, status="已完成")],
        record_num=4)
    bridge.dispatch(ctx, "archive.list", {})
    items = lab.snapshot(ctx)["home"]["archives"]
    assert [item["id"] for item in items] == ["B4"]
    assert items[0]["initial_cash"] == 80000.0


# ---------------------------------------------------------------- 双盲

def test_training_hides_the_real_dates_of_past_archives(tmp_path):
    """训练中把真实起止日期摆在存档列表里 = 直接告诉受训者今天是哪天（v1 同口径）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})     # 回到 idle，先存一条

    lab.start_session(ctx, hide_date=True)                          # 新的一局：训练中
    item = lab.snapshot(ctx)["home"]["archives"][0]
    assert item["masked"] is True
    assert item["time"] == "日期已隐藏"
    assert item["columns"][1] == "日期已隐藏"
    assert item["columns"][2] == "日期已隐藏"
    assert item["columns"][3] == "\u2014"
    assert item["start_date"] == "" and item["end_date"] == ""

    # 结算/放弃之后回到真值（同一条记录，不换数据）
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    item = lab.snapshot(ctx)["home"]["archives"][0]
    assert item["masked"] is False
    assert item["columns"][1] != "日期已隐藏"


def test_training_hides_the_stock_code_of_archives(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})

    idle = lab.snapshot(ctx)["home"]["archives"][0]
    assert idle["symbol"] == "sh600000"            # 空闲时给真代码

    lab.start_session(ctx, hide_name=True)
    masked = lab.snapshot(ctx)["home"]["archives"][0]
    assert masked["symbol"] is None                # 训练中不露真名


# ---------------------------------------------------------------- 真数据一条

@requires_lib
def test_one_real_archive_writes_a_readable_history_ini(tmp_path):
    """带真资源库跑一遍：写出来的 `history.ini` 能被 v1 的解析器读出来。"""
    from juejinshu.kernel.api import KernelContext     # noqa: PLC0415

    ctx = KernelContext(root=tmp_path, seed=7)
    lab.start_session(ctx, span_days=300)
    lab.advance(ctx, 4)
    bridge.dispatch(ctx, "archive.save", {})
    records = archive.list_records(lab.records_dir_of(ctx))   # 补明细：天数从这来
    assert len(records) == 1
    row = records[0].row()
    assert row[0] == "B1" and row[3] != "\u2014"
    assert row[5].endswith("元")


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

# -*- coding: utf-8 -*-
"""票 11 · 存档 11 列（`docs/04` §7 逐字）。

判据：`docs/04` §7 的 11 列逐格格式化 ——
`存档编号 B{n}` / `训练日期 YYYY-MM-DD` / `起止K线 起—止`（**全角破折号 U+2014**）/
`天数` / `初始资金 {:.0f}元` / `结束资金 {:.0f}元` / `盈亏 盈|亏` /
`月收益率 {:.2f}%`（**简单除** `总收益/(days/20)`）/ `年收益率 {:.2f}%`（`/(days/240)`）/
`本次总收益 {:.2f}%` / `当前状态`。

期望值是**手算的死数**，不是拿被测函数再算一遍（`docs/04` §7 的样例 + 已提交的
`test_tools_provider.py` 同一份 `history.ini` 期望，两处独立写、逐字相同）。
月/年收益率用简单除、不是幂公式 —— 这一点与结算页的 14 项**故意不同**（`docs/04` §6.4）。
"""
from __future__ import annotations

import sys

import pytest

from juejinshu.domain import archive

pytestmark = pytest.mark.domain

#: 全角破折号（U+2014）：`起—止` 的连接符，`docs/04` §7 第 3 列
DATE_DASH = "\u2014"
#: 列里的「没有这个值」占位（`docs/03` §11 的约定）
DASH = "\u2014"


def rec(**kwargs):
    base = dict(number=3, jy_date="2026-11-21", start_date=20130308, start_id=121,
                end_date=20140624, file_name="jyRec3.ini", initial_cash=100000.0,
                pnl=-594.0, days=313, status="已完成")
    base.update(kwargs)
    return archive.Record(**base)


# ---------------------------------------------------------------- 11 列逐格

def test_the_eleven_columns_are_the_v1_names_in_order():
    assert [name for name, _w in archive.ARCHIVE_COLUMNS] == [
        "存档编号", "训练日期", "起止K线", "天数", "初始资金", "结束资金", "盈亏",
        "月收益率", "年收益率", "本次总收益", "当前状态",
    ]
    assert archive.ARCHIVE_NAMES == tuple(name for name, _w in archive.ARCHIVE_COLUMNS)


def test_row_formats_a_losing_record_exactly_as_the_doc_says():
    """死数：`-594 / 100000 = -0.59%`；月 = `-0.59 / (313/20) = -0.04%`；年 = `-0.46%`。"""
    assert rec().row() == [
        "B3", "2026-11-21", "2013-03-08" + DATE_DASH + "2014-06-24", "313",
        "100000元", "99406元", "亏", "-0.04%", "-0.46%", "-0.59%", "已完成",
    ]


def test_row_formats_a_winning_record():
    """`+1200 / 50000 = 2.40%`；`days=250` → 月 `0.19%`、年 `2.30%`（简单除，不取幂）。"""
    row = rec(number=2, jy_date="2026-11-20", start_date=20240301, end_date=20250131,
              file_name="jyRec2.ini", initial_cash=50000.0, pnl=1200.0, days=250).row()
    assert row[0] == "B2"
    assert row[3] == "250"
    assert row[4] == "50000元"
    assert row[5] == "51200元"
    assert row[6] == "盈"
    assert row[9] == "2.40%"
    assert row[7] == "%0.2f%%" % (2.40 / (250 / 20))     # 0.19%
    assert row[8] == "%0.2f%%" % (2.40 / (250 / 240))    # 2.30%


def test_the_dash_between_start_and_end_is_the_full_width_one():
    text = rec().row()[2]
    assert DATE_DASH in text
    assert text.split(DATE_DASH) == ["2013-03-08", "2014-06-24"]
    # 半角连字符只出现在日期内部（`2013-03-08`），不能拿它当连接符
    assert text.count("-") == 4


def test_monthly_and_yearly_are_plain_division_not_the_power_formula():
    """幂公式 `(1+r)^(1/(days/20))-1` 在这里必须**不**出现（`docs/04` §6.4 三套收益率别合并）。"""
    row = rec(pnl=50000.0, initial_cash=100000.0, days=250).row()
    total_pct = 50.0
    assert row[9] == "50.00%"
    assert row[7] == "%0.2f%%" % (total_pct / (250 / 20))          # 4.00%
    assert row[8] == "%0.2f%%" % (total_pct / (250 / 240))         # 48.00%
    power = ((1 + 0.5) ** (1 / (250 / 20)) - 1) * 100              # ≈3.30%
    assert row[7] != "%0.2f%%" % power


def test_profit_word_is_only_the_two_characters():
    assert rec(pnl=-1.0).row()[6] == "亏"
    assert rec(pnl=0.0).row()[6] == "亏"      # v1：`pnl > 0` 才算盈
    assert rec(pnl=1.0).row()[6] == "盈"


def test_zero_days_does_not_divide_by_zero():
    row = rec(days=0).row()
    assert row[3] == DASH
    assert row[7] == "0.00%" and row[8] == "0.00%"
    assert row[9] == "-0.59%"


def test_missing_end_date_still_shows_a_dash_column():
    row = rec(end_date=0).row()
    assert row[2] == DASH
    assert row[0] == "B3"


# ---------------------------------------------------------------- 双盲打码

def test_row_masks_the_two_date_columns_and_the_day_count():
    """训练中把真实起止日期摆在存档列表里 = 直接告诉受训者今天是哪天（v1 同口径）。"""
    row = rec().row(hide_date=True)
    assert row[0] == "B3"
    assert row[1] == "日期已隐藏"
    assert row[2] == "日期已隐藏"
    assert row[3] == DASH
    # 资金/盈亏/收益率不含时点，照常显示
    assert row[4:7] == ["100000元", "99406元", "亏"]
    assert row[9] == "-0.59%"


# ---------------------------------------------------------------- 落盘形状

def test_record_carries_the_eight_ini_keys_in_the_v1_order():
    """`docs/04` §7 的 `[JyDataN]` 八个键；前 7 个是 v1 逐字，`Status` 是 v2 增补的第八个。"""
    assert archive.INI_KEYS == ("JyDate", "StartDate", "Startid", "EndDate",
                                "FileName", "CSZJ", "YkNum", "Status")


def test_record_round_trips_through_its_own_ini_block():
    """八个键读回来逐格一致；**天数不落 ini**（`docs/04` §7：写入时算、不落盘），
    所以天数那一格要等明细/日历补上，这里单独钉住它。"""
    block = rec().section()
    assert list(block) == list(archive.INI_KEYS)
    assert block["JyDate"] == "2026-11-21"
    assert block["StartDate"] == "20130308"
    assert block["Startid"] == "121"
    assert block["EndDate"] == "20140624"
    assert block["FileName"] == "jyRec3.ini"
    assert block["CSZJ"] == "100000"
    assert block["YkNum"] == "-594"
    assert block["Status"] == "已完成"
    again = archive.record_from_section(block, 3)
    assert again.days == 0                      # ini 里没有天数
    assert again.row()[3] == DASH
    # 与天数无关的那几格逐格一致（月/年收益率要等天数，单独看）
    for index in (0, 1, 2, 4, 5, 6, 9, 10):
        assert again.row()[index] == rec().row()[index], index
    # 补上天数之后逐格一致（月/年收益率的简单除也回来了）
    again.days = 313
    assert again.row() == rec().row()


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

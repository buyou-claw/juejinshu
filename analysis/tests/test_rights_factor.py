# -*- coding: utf-8 -*-
"""`juejinshu/data/rights.py` 因子层 + `tools/factor_build.py` 落盘/校验的纯逻辑用例（票 04）。

这一组钉的是**口径**，不是实现细节：

1. 单次送转、多次送转、含派息、含配股（含溢价配股 `ratio > 1`）的因子值；
2. **除权日当天的边界**：`f(除权日) = ∏{比它晚的 ratio}`，于是「原始价 × 因子」在除权日
   两侧连续（这是前复权唯一说得通的边界，写错会造出 −30%~−50% 的假缺口）；
3. 上市首日之前取 `head`；零根票（无记录）因子恒 1.0；全 0 占位记录不参与连乘；
4. 三道丢弃闸（无前收 / 记录与价格矛盾 / 同一次除权拆成多条）各自计数；
5. 落盘形状可往返、内容戳能把「被手改过的表」判红。
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from juejinshu.data import rights as rt
from tools import factor_build as fb

from test_rights_parse import build_dat, build_idx, build_table

pytestmark = pytest.mark.domain

#: 一年的交易日（造 `days` 用：连续整数，够 `bisect` 用；真实日历不进这一层的判据）
DAYS = [20240100 + i for i in range(1, 29)]


# ---------------------------------------------------------------- 交易所口径

def test_ratio_of_a_single_bonus():
    """10 送 10：前收 10 → 参考价 5，摊薄乘数 0.5。"""
    record = rt.RightsRecord(20240110, 10000, 0, 0, 0)
    assert rt.ref_price(10.0, record) == pytest.approx(5.0)
    assert rt.ratio_of(10.0, record) == pytest.approx(0.5)


def test_ratio_of_a_dividend_only():
    """10 派 3：前收 10 → 9.7（派息是分子减项，不动股本）。"""
    record = rt.RightsRecord(20240110, 0, 0, 0, 3000)
    assert rt.ref_price(10.0, record) == pytest.approx(9.7)
    assert rt.ratio_of(10.0, record) == pytest.approx(0.97)


def test_ratio_of_a_discount_rights_issue_pulls_the_price_down():
    """10 配 3、配股价 8（低于市价）：`(10 + 8×0.3) / 1.3 = 9.538`。"""
    record = rt.RightsRecord(20240110, 0, 3000, 8000, 0)
    assert rt.ref_price(10.0, record) == pytest.approx(9.53846, rel=1e-5)
    assert rt.ratio_of(10.0, record) < 1.0


def test_ratio_of_a_premium_rights_issue_lifts_the_price():
    """10 配 3、配股价 20（**高于**市价）：`(10 + 20×0.3) / 1.3 = 12.31` → ratio > 1。

    口径上不许写死「有配股就一定跌」：方向由配股价与市价的相对位置决定。
    """
    record = rt.RightsRecord(20240110, 0, 3000, 20000, 0)
    assert rt.ref_price(10.0, record) == pytest.approx(12.30769, rel=1e-5)
    assert rt.ratio_of(10.0, record) > 1.0


def test_ratio_of_refuses_a_non_positive_previous_close():
    with pytest.raises(ValueError):
        rt.ratio_of(0.0, rt.RightsRecord(20240110, 0, 0, 0, 100))


# ---------------------------------------------------------------- 选事件

def test_select_events_keeps_a_clean_bonus_and_records_its_price_evidence():
    records = [rt.RightsRecord(20240110, 10000, 0, 0, 0)]
    days = [20240109, 20240110, 20240111]
    closes = {20240109: 10.0, 20240110: 5.0}
    plan = rt.select_events(records, days, closes)

    assert len(plan.kept) == 1
    event = plan.kept[0]
    assert event.prev_close == 10.0
    assert event.ref == pytest.approx(5.0)
    assert event.error_vs(5.05) == pytest.approx(0.01)      # 开盘 5.05 → +1%
    assert plan.drops.total == 0 and plan.placeholder == 0


def test_select_events_counts_placeholders_apart_from_events():
    records = [rt.RightsRecord(20240110, 0, 0, 0, 0), rt.RightsRecord(20240110, 0, 0, 0, 0)]
    plan = rt.select_events(records, [20240109, 20240110], {20240109: 10.0})
    assert plan.placeholder == 2
    assert plan.kept == () and plan.drops.total == 0
    assert plan.live == 0


def test_select_events_drops_a_record_with_no_trading_day_before_it():
    records = [rt.RightsRecord(19950510, 5000, 0, 0, 0)]
    plan = rt.select_events(records, [20240109, 20240110], {20240109: 10.0})
    assert plan.drops.no_prev == 1 and plan.kept == ()


def test_select_events_drops_a_record_whose_previous_close_is_missing():
    records = [rt.RightsRecord(20240110, 0, 0, 0, 3000)]
    plan = rt.select_events(records, [20240109, 20240110], {})
    assert plan.drops.bad_prev == 1 and plan.kept == ()


def test_select_events_drops_an_implausible_date():
    records = [rt.RightsRecord(2024_13_45, 0, 0, 0, 3000)]
    plan = rt.select_events(records, DAYS, {20240109: 10.0})
    assert plan.drops.bad_date == 1 and plan.kept == ()


def test_select_events_drops_a_record_the_price_refuses_to_follow():
    """股改/换股：记录说 10 送 10，可那天收盘根本没动 → 记录与价格不同源，丢。"""
    records = [rt.RightsRecord(20240110, 10000, 0, 0, 0)]
    closes = {20240109: 10.0, 20240110: 10.0}               # 收盘 10（≈前收，不是 5）
    plan = rt.select_events(records, [20240109, 20240110], closes)
    assert plan.drops.mismatch == 1 and plan.kept == ()


def test_select_events_drops_the_earlier_copy_of_a_split_event():
    """一次除权拆成三条（600519 2006-05）：两条记录之间没有交易日 → 只留最后一条。"""
    records = [rt.RightsRecord(20240110, 11200, 0, 0, 23660),
               rt.RightsRecord(20240111, 1200, 0, 0, 5910),
               rt.RightsRecord(20240112, 12400, 0, 0, 44320)]
    days = [20240109, 20240112, 20240115]                   # 1010/1011 停牌，无 K 线
    closes = {20240109: 91.41, 20240112: 40.0}
    plan = rt.select_events(records, days, closes)
    assert plan.drops.dup == 2
    assert [event.date for event in plan.kept] == [20240112]


def test_select_events_keeps_two_events_that_are_separated_by_a_trading_day():
    records = [rt.RightsRecord(20240110, 0, 0, 0, 3000), rt.RightsRecord(20240112, 0, 0, 0, 2000)]
    days = [20240109, 20240110, 20240111, 20240112, 20240115]
    closes = {20240109: 10.0, 20240110: 9.7, 20240111: 9.8, 20240112: 9.6}
    plan = rt.select_events(records, days, closes)
    assert [event.date for event in plan.kept] == [20240110, 20240112]
    assert plan.drops.dup == 0


def test_select_events_refuses_unsorted_days():
    with pytest.raises(ValueError, match="升序"):
        rt.select_events([], [20240110, 20240109], {})


# ---------------------------------------------------------------- 按日因子

def _row(records, closes, base=20240128, days=None):
    days = days or DAYS
    plan = rt.select_events(records, days, closes)
    return rt.factor_row("sh600000", plan, base)


def test_single_bonus_factor_at_the_ex_date_boundary():
    """除权日当天用**新**因子：前一天 10.0×0.5=5.0，当天 5.0×1=5.0 —— 两侧连续。

    写成 `e >= d` 会让除权日当天再乘一次 0.5（价格变 2.5），造出 −50% 的假缺口。
    """
    row = _row([rt.RightsRecord(20240110, 10000, 0, 0, 0)],
               {20240109: 10.0, 20240110: 5.0})
    assert row.factor(20240109) == pytest.approx(0.5)
    assert row.factor(20240110) == pytest.approx(1.0)        # 除权日当天就是新因子
    assert row.apply(20240109, 10.0) == pytest.approx(5.0)
    assert row.apply(20240110, 5.0) == pytest.approx(5.0)    # 判据 A 的连续性
    assert row.points[-1] == (20240110, 1.0)


def test_two_bonus_events_chain_from_the_base_date_backwards():
    """f(首日) = 两个 ratio 连乘；中间段只含后一个 ratio；基准日 = 1。"""
    records = [rt.RightsRecord(20240110, 10000, 0, 0, 0),      # 10 送 10，前收 10 → 0.5
               rt.RightsRecord(20240120, 0, 0, 0, 3000)]        # 10 派 3，前收 5 → 0.94
    row = _row(records, {20240109: 10.0, 20240110: 5.0, 20240119: 5.0, 20240120: 4.85})
    assert row.head == pytest.approx(0.5 * 0.94)
    assert row.factor(20240109) == pytest.approx(0.94 * 0.5)
    assert row.factor(20240110) == pytest.approx(0.94)       # 只含晚的那一个
    assert row.factor(20240120) == pytest.approx(1.0)
    assert row.factor(20260101) == pytest.approx(1.0)        # 基准日之后恒 1
    assert [date for date, _value in row.points] == [20240110, 20240120]


def test_dates_before_the_first_event_use_the_head_factor():
    """上市首日之前的日期同样取 `head`（不插值、不外推）。"""
    row = _row([rt.RightsRecord(20240110, 10000, 0, 0, 0), rt.RightsRecord(20240120, 0, 0, 0, 3000)],
               {20240109: 10.0, 20240110: 5.0, 20240119: 5.0, 20240120: 4.85})
    assert row.factor(19900101) == pytest.approx(row.head)


def test_a_stock_without_records_has_factor_one_anywhere():
    row = _row([], {})
    assert row.head == 1.0 and row.points == () and row.events == 0
    assert row.factor(20000104) == 1.0 and row.apply(20260227, 9.72) == 9.72


def test_placeholder_only_records_do_not_touch_the_factor():
    row = _row([rt.RightsRecord(20240110, 0, 0, 0, 0), rt.RightsRecord(20240120, 0, 0, 0, 0)], {})
    assert row.head == 1.0 and row.points == ()
    assert row.drops == rt.Drops(after_base=0)


def test_events_after_the_base_date_are_counted_but_not_applied():
    """`--base-date` 落在中间时，后面的除权不该体现在今天的价格上。"""
    records = [rt.RightsRecord(20240110, 10000, 0, 0, 0), rt.RightsRecord(20240120, 0, 0, 0, 3000)]
    row = _row(records, {20240109: 10.0, 20240110: 5.0, 20240119: 5.0, 20240120: 4.85},
               base=20240115)
    assert row.events == 1 and row.drops.after_base == 1
    assert row.head == pytest.approx(0.5)
    assert row.factor(20240120) == pytest.approx(1.0)        # 基准日之后发生的事不算


def test_row_rejects_a_broken_point_list():
    with pytest.raises(ValueError):
        rt.FactorRow(code="sh600000", head=0.5, points=((20240110, 1.0), (20240109, 0.5)))
    with pytest.raises(ValueError):
        rt.FactorRow(code="sh600000", head=0.5, points=((20240110, 0.5),))   # 末条必须 1.0
    with pytest.raises(ValueError):
        rt.FactorRow(code="sh600000", head=0.5, points=())                   # 无断点却 head≠1


def test_the_row_shape_round_trips_and_keeps_full_precision():
    row = _row([rt.RightsRecord(20240110, 10000, 0, 0, 0), rt.RightsRecord(20240120, 0, 0, 0, 3000)],
               {20240109: 10.0, 20240110: 5.0, 20240119: 5.0, 20240120: 4.85})
    text = json.dumps(row.as_row())
    back = rt.row_from_parts("sh600000", *json.loads(text))
    assert back == row
    assert back.head == row.head                     # repr 往返不丢位


def test_row_from_parts_rejects_a_wrong_shape():
    with pytest.raises(rt.RightsFormatError):
        rt.row_from_parts("sh600000", 1.0, [0, 0], [])
    with pytest.raises(rt.RightsFormatError):
        rt.row_from_parts("sh600000", 1.0, [0, 0, 0, 0, 0, 0], [["x", 1.0]])


# ---------------------------------------------------------------- 落盘与校验

def _table_text(rows, base_date=20240128, codes_limit=None, records: int | None = None) -> str:
    """一份最小的因子表文本（头 + 一票一行），`stamp` 与内容一致。"""
    source = {"rights_entries": 3773}
    if records is not None:
        source["rights_records"] = records
    header = {"schema": fb.SCHEMA, "generator": fb.GENERATOR, "base_date": base_date,
              "source": source,
              "universe": {"source": "daily.db/daily_range", "codes": len(rows),
                           "codes_limit": codes_limit},
              "policy": {"price_mismatch": rt.PRICE_MISMATCH}}
    header["stamp"] = fb.table_digest(base_date, source, rows)
    return fb.render_table(header, rows)


def test_a_table_written_twice_is_byte_identical(tmp_path):
    """幂等：同一份输入 → 同一串字节（产物里没有时间戳，`stamp` 是内容戳）。"""
    row = _row([rt.RightsRecord(20240110, 10000, 0, 0, 0)], {20240109: 10.0, 20240110: 5.0})
    first = _table_text([("sh600000", row)])
    second = _table_text([("sh600000", row)])
    assert first == second
    path = tmp_path / "factors.json"
    path.write_text(first, encoding="utf-8")
    payload = fb.load_table_file(path)
    assert fb.rows_from_file(payload)["sh600000"] == row


def test_check_is_red_when_a_row_was_edited_by_hand(tmp_path):
    row = _row([rt.RightsRecord(20240110, 10000, 0, 0, 0)], {20240109: 10.0, 20240110: 5.0})
    text = _table_text([("sh600000", row)])
    path = tmp_path / "factors.json"
    path.write_text(text.replace("0.5", "0.55", 1), encoding="utf-8")   # 手改 head
    payload = fb.load_table_file(path)
    red, skipped, _hints = fb.check_table(payload, fb.rows_from_file(payload),
                                          None, None, None)
    assert any("内容戳" in line for line in red)
    assert skipped                                    # 没有库/RIGHTS 时必须说「跳过」不是「绿」


def test_check_is_red_when_the_drop_counts_do_not_add_up():
    """结构自洽式：断点数 + 丢弃数 = 该票的有效记录数（有 RIGHTS 才核）。"""
    table = build_table({600000: [(20240110, 0, 0, 0, 3000), (20240120, 0, 0, 0, 2000)]})
    plan = rt.select_events(table.records_of("sh600000"), [20240109, 20240110, 20240120],
                            {20240109: 10.0, 20240110: 9.7})
    row = rt.factor_row("sh600000", plan, 20240128)
    assert row.events + row.drops.total == 2
    spoilt = rt.FactorRow(code="sh600000", head=1.0, points=())   # 假装这只票没有除权
    payload = json.loads(_table_text([(spoilt.code, spoilt)], records=2))
    red, _skipped, _hints = fb.check_table(payload, {"sh600000": spoilt}, table, None, None)
    assert any("结构自洽式" in line for line in red)


def test_check_is_red_when_a_point_is_not_an_ex_date():
    table = build_table({600000: [(20240110, 0, 0, 0, 3000)]})
    bogus = rt.FactorRow(code="sh600000", head=0.97,
                         points=((20240303, 1.0),), drops=rt.Drops(no_prev=0))
    payload = json.loads(_table_text([("sh600000", bogus)], records=1))
    red, _skipped, _hints = fb.check_table(payload, {"sh600000": bogus}, table, None, None)
    assert any("不是该票的除权日" in line for line in red)


def test_check_accepts_a_clean_table_and_skips_what_it_cannot_see():
    table = build_table({600000: [(20240110, 0, 0, 0, 3000)]})
    plan = rt.select_events(table.records_of("sh600000"), [20240109, 20240110],
                            {20240109: 10.0, 20240110: 9.7})
    row = rt.factor_row("sh600000", plan, 20240128)
    payload = json.loads(_table_text([("sh600000", row)], records=1))
    red, skipped, hints = fb.check_table(payload, {"sh600000": row}, table, None, None)
    assert red == [] and hints == []
    assert len(skipped) == 1 and "库" in skipped[0]


def test_check_hints_about_a_table_older_than_the_library():
    """表比库旧（回填期 `daily.db` 会长大）：提示不判红，`--strict` 才判。"""
    class _Lib:
        path = Path("synthetic")

        def trade_day_last(self):
            return 20240128

        def daily_ranges(self):
            return {"sh600000": (20240102, 20240128), "sz000001": (20240102, 20240128)}

    table = build_table({600000: [(20240110, 0, 0, 0, 3000)]})
    plan = rt.select_events(table.records_of("sh600000"), [20240109, 20240110],
                            {20240109: 10.0, 20240110: 9.7})
    row = rt.factor_row("sh600000", plan, 20240128)
    payload = json.loads(_table_text([("sh600000", row)], records=1))
    red, skipped, hints = fb.check_table(payload, {"sh600000": row}, table, _Lib(), None)
    assert red == [] and skipped == []
    assert len(hints) == 1 and "表比库旧" in hints[0]


def test_cohort_rule_separates_stock_reform_and_series_breaks():
    """报告里的三队列规则（先写死再算，不按读数挑好看的）。"""
    reform = {"record": rt.RightsRecord(20060511, 3200, 0, 0, 0), "prev": 6.7,
              "ref": 5.0758, "open": 6.99, "err": 0.3771}
    broken = {"record": rt.RightsRecord(20090417, 0, 0, 0, 2000), "prev": 0.98,
              "ref": 0.78, "open": 8.82, "err": 10.3077}
    normal = {"record": rt.RightsRecord(20130620, 6000, 0, 0, 1700), "prev": 19.24,
              "ref": 11.9187, "open": 11.93, "err": 0.0009}
    assert fb.cohort_of(reform) == "stock_reform"
    assert fb.cohort_of(broken) == "series_break"
    assert fb.cohort_of(normal) == "served"


def test_quantile_is_the_upper_order_statistic():
    """上分位、不插值：能被别人用「排序取第 ceil(q×n) 个」原样复算。"""
    values = [5.0, 1.0, 3.0, 2.0, 4.0]
    assert fb._quantile(values, 0.5) == 3.0
    assert fb._quantile(values, 0.95) == 5.0
    assert fb._quantile([], 0.5) == 0.0


def test_build_dat_and_idx_fixtures_are_self_consistent():
    """夹具自身也钉一下：区间首尾相接、DAT 记录数 = count 之和。"""
    idx = build_idx([(2, 600000), (1, 600001)])
    dat = build_dat([(20240102, 0, 0, 0, 100), (20240103, 0, 0, 0, 200),
                     (20240104, 0, 0, 0, 300)])
    assert len(dat) == rt.DAT_HEADER + 3 * rt.DAT_RECORD
    table = rt.parse_table(idx, dat)
    assert [record.div for record in table.records_of("sh600001")] == [300]
    assert struct.unpack_from("<I", dat, rt.DAT_HEADER)[0] == 20240102

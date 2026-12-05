# -*- coding: utf-8 -*-
"""包内复权核对（`tools/pack_probe.py`，票 11）：抽样逐根对库 + 包上重扫 21% 断言。

两条判据都落在**包读出来的数**上：

* 抽样：`FilePack.bars()` 与「库的取数口」逐根相等（价与量按 f32 投影比，`adr/0017` §1.2）；
  库那一侧改一个价就要红 —— 这条防的是「包里落的是原始价，核对却拿包自证」；
* 扫描：包内 5 分钟折叠成日 K，**相邻交易日且当日因子变化 ⇒ |收益| > 21% 的根 = 0**；
  因子只用来分类，**不再乘到价格上**（包里已经是复权价，再乘一次就是 f²）。

合成夹具：两天的价差 40%，一天安排在「因子变化」、一天安排在「因子没变」，两个分类各命中一次。
"""
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from juejinshu.data import filepack, pack
from tools import pack_build, pack_probe

pytestmark = pytest.mark.domain

DAYS = (20250102, 20250103, 20250106)


def _f32(value: float) -> float:
    return struct.unpack(">f", struct.pack(">f", float(value)))[0]


def _minutes(day: int, close: float) -> list[pack.Bar]:
    """一天两根 5 分钟（09:35 / 09:40），末根 close = 当日收盘。"""
    return [pack.Bar(day, 935, close, close, close, close - 0.02, 100.0, 0.0),
            pack.Bar(day, 940, close, close, close, close, 120.0, 0.0)]


class MiniLib:
    """鸭子类型的资源库（`pack_build` 只认那七个方法，`pack_probe` 只用读数的两个）。"""

    path = "<mini>"

    def __init__(self) -> None:
        self.daily = {
            "sh600000": [pack.Bar(DAYS[0], 0, 10.0, 10.0, 10.0, 10.0, 200.0, 9.9),
                         pack.Bar(DAYS[1], 0, 14.0, 14.0, 14.0, 14.0, 200.0, 10.0),
                         pack.Bar(DAYS[2], 0, 14.0, 14.0, 14.0, 14.0, 200.0, 14.0)],
            "sh600001": [pack.Bar(DAYS[0], 0, 5.0, 5.0, 5.0, 5.0, 100.0, 4.9),
                         pack.Bar(DAYS[1], 0, 5.0, 5.0, 5.0, 5.0, 100.0, 5.0),
                         pack.Bar(DAYS[2], 0, 7.0, 7.0, 7.0, 7.0, 100.0, 5.0)],
        }
        self.minute = {
            # 第二天 +40%：这一天的因子会变（见 `_table`）→ 必须被判成「因子变化」
            "sh600000": (_minutes(DAYS[0], 10.0) + _minutes(DAYS[1], 14.0)
                         + _minutes(DAYS[2], 14.0)),
            # 第三天 +40%：这只票没有因子 → 只能算「个股异常」
            "sh600001": (_minutes(DAYS[0], 5.0) + _minutes(DAYS[1], 5.0)
                         + _minutes(DAYS[2], 7.0)),
        }

    def codes(self) -> list[str]:
        return sorted(self.daily)

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": code, "name": "测试" + code[2:], "market": code[:2]}
                for code in self.codes()]

    def calendar_values(self) -> list[int]:
        return list(DAYS)

    def daily_bars(self, code: str) -> list[pack.Bar]:
        return list(self.daily.get(code, ()))

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list[pack.Bar]:
        return list(self.minute.get(code, ())) if day is None else [
            bar for bar in self.minute.get(code, ()) if bar.date == int(day)]

    def minute_ranges(self):
        return {code: (bars[0].date, bars[-1].date) for code, bars in self.minute.items()}

    def daily_ranges(self):
        return {code: (bars[0].date, bars[-1].date) for code, bars in self.daily.items()}

    def trade_day_last(self):
        return DAYS[-1]

    def meta(self):
        return {"built_at": "2026-01-01T00:00:00"}


class _Row:
    """`rights.FactorRow` 的最小子集：`pack_probe` 只用 `head` / `points` / `events`。"""

    def __init__(self, head: float, points: list[tuple[int, float]]) -> None:
        self.head = float(head)
        self.points = [(int(day), float(value)) for day, value in points]
        self.events = len(self.points)


class _Table:
    def __init__(self, rows: dict[str, _Row]) -> None:
        self.rows = dict(rows)
        self.schema = "jjs-adjust-1"
        self.base_date = DAYS[-1]
        self.stamp = "0" * 64

    def row(self, code: str):
        return self.rows.get(str(code))


@pytest.fixture()
def mini() -> MiniLib:
    return MiniLib()


@pytest.fixture()
def built(tmp_path, mini):
    out = tmp_path / "mini.jjspack"
    pack_build.build_pack(mini, mini.codes(), out, chunk_size=2)
    return filepack.FilePack(out)


# ---------------------------------------------------------------- 抽样逐根比

def test_sample_compare_reads_the_same_bars_from_pack_and_library(built, mini):
    """包的读法与库的读法逐根相等（日线 + 5 分钟）。"""
    report = pack_probe.sample_compare(built, mini, mini.codes())
    assert report["green"], report["bad"]
    assert report["daily_rows"] == sum(len(rows) for rows in mini.daily.values())
    assert report["minute_rows"] == sum(len(rows) for rows in mini.minute.values())


def test_sample_compare_catches_one_changed_price(built, mini):
    """库里改一个收盘价：包那一侧还是老数 → 必须红（否则这条核对是自证）。"""
    code = "sh600000"
    rows = mini.minute[code]
    last = rows[-1]
    mini.minute[code] = rows[:-1] + [last._replace(close=last.close + 0.01)]
    report = pack_probe.sample_compare(built, mini, [code])
    assert not report["green"]
    assert code in report["bad"][0]["code"]


# ---------------------------------------------------------------- 包上重扫 21%

def test_scan_flags_a_jump_on_a_factor_change_day(built):
    """+40% 落在「因子变化」那天 → 红（判据原文：这一条必须 0 根）。"""
    table = _Table({"sh600000": _Row(0.7, [(DAYS[1], 1.0)])})
    report = pack_probe.scan_pack(built, table)
    assert report["residual"][pack_probe.KIND_FACTOR] == 1
    assert report["residual"][pack_probe.KIND_ADJACENT] == 1     # sh600001 那天因子没变
    assert report["residual"][pack_probe.KIND_SUSPENDED] == 0
    assert not report["green"]
    hit = [row for row in report["residual_rows"] if row["kind"] == pack_probe.KIND_FACTOR][0]
    assert hit["code"] == "sh600000" and hit["date"] == DAYS[1]


def test_scan_is_green_when_no_jump_lands_on_a_factor_change(built):
    """同一只票把因子表拿掉（= 没有除权）→ 那一根降级成「个股异常」，判据转绿。"""
    report = pack_probe.scan_pack(built, _Table({}))
    assert report["residual"][pack_probe.KIND_FACTOR] == 0
    assert report["residual"][pack_probe.KIND_ADJACENT] == 2
    assert report["green"]


def test_scan_counts_suspension_as_its_own_bucket(tmp_path, mini):
    """相隔两个交易日的 +40%：日历下标差 ≠ 1 → 停复牌桶，不算因子变化。"""
    mini.daily["sh600000"] = [mini.daily["sh600000"][0], mini.daily["sh600000"][2]]
    mini.minute["sh600000"] = _minutes(DAYS[0], 10.0) + _minutes(DAYS[2], 14.0)
    out = tmp_path / "gap.jjspack"
    pack_build.build_pack(mini, ["sh600000"], out, chunk_size=2)
    table = _Table({"sh600000": _Row(0.7, [(DAYS[1], 1.0)])})
    report = pack_probe.scan_pack(filepack.FilePack(out), table)
    assert report["residual"][pack_probe.KIND_SUSPENDED] == 1
    assert report["residual"][pack_probe.KIND_FACTOR] == 0
    assert report["green"]


def test_scan_does_not_multiply_the_factor_twice(tmp_path, mini):
    """包里已经是复权价：因子只在分类里用，乘到价格上会造出 11 根假缺口（票 11 踩过）。

    这段夹具的因子从 0.7 变到 1.0；若扫描再乘一次因子，第二天那根会变成 −30%/… 的假跳空。
    """
    out = tmp_path / "once.jjspack"
    pack_build.build_pack(mini, ["sh600000"], out, chunk_size=2)
    table = _Table({"sh600000": _Row(0.7, [(DAYS[1], 1.0)])})
    report = pack_probe.scan_pack(filepack.FilePack(out), table)
    assert report["packed"]["hits"] == 1, "包内只有夹具里那一根 +40%"
    assert report["residual"][pack_probe.KIND_FACTOR] == 1


if __name__ == "__main__":                                # pragma: no cover - 手工单跑
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

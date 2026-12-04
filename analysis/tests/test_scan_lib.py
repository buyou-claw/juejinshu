# -*- coding: utf-8 -*-
"""票 03 的主证据：`tools/scan_lib.py` 的五条断言**会红**，报告**入户但不带绝对路径**。

为什么要在合成库上验：真库 7 GB、回填要 40 分钟，而这张票的判据是「断言能不能变红」——
红了才知道它盯着东西（`docs/05` §4「门要有牙齿」）。所以夹具 = `pack_lab` 的三个合成包 +
`rebuild_lib` 现建的小库，每个用例再按需把库掰坏一处：

| 断言 | 绿的样子 | 红怎么造 |
|---|---|---|
| A | 5 分钟 1,536 根 / 日线 15 根 | `--expect-total` 改错一个数 |
| B | 没有票停在 2001 年 | 全量夹具里的 `sh000001` 末根 20010108（只有 2001 那个包） |
| C | 抽 4 只四项全等 | 改某票末根 close 一个值 |
| D | `trade_day` = `calendar.json` | 多插一个周六 / 把某天 `prev` 改坏 |
| E | 命中 0（基线 0） | 把某票末根 close 改成 9999（+4 万 %） |

`sql()` 直接改 `coverage.db`、`patch_last_close()` 直接改 `bars/*.bin.z`：坏现场由**用例
自己**造，不借被测代码（`scan_lib` 只读）。
"""
from __future__ import annotations

import json
import sqlite3
import struct
import zlib
from pathlib import Path

import pytest

from tools import rebuild_lib as rb
from tools import scan_lib as scan

from pack_lab import (DAY_BARS, decompress, empty_lib, lib_file, build_packs)

pytestmark = pytest.mark.domain

#: 每票有几个包（夹具表，**不由被测代码算**）：与 `test_rebuild_lib.py` 同一张
CODE_PACKS = {
    "sh600000": ("fv2000", "fvn2001", "fv2002"),
    "sh600601": ("fv2000", "fv2002"),
    "sz000001": ("fv2000", "fv2002"),
    "sh000001": ("fvn2001",),
}
#: 每个包 5 个交易日，根数 48 / 24 交替 → 192 根
BARS_PER_PACK = sum(DAY_BARS[i % 2] for i in range(5))
TOTAL_BARS = BARS_PER_PACK * sum(len(packs) for packs in CODE_PACKS.values())   # 1,536
TOTAL_DAILY_BARS = 5 * 3 + 5 * 2 + 5 * 2 + 5 * 1                               # 40（每票的天数之和）
#: 三只票（去掉只有 2001 那个包的 `sh000001`）的合计：B 要绿就只能用这一版夹具
BARS_3 = BARS_PER_PACK * (3 + 2 + 2)                                          # 1,344
DAILY_3 = 5 * 3 + 5 * 2 + 5 * 2                                               # 35
#: 三个包的日期并集（`calendar.json` 就照它写）
ALL_DAYS = (20000104, 20000105, 20000106, 20000107, 20000110,
            20010102, 20010103, 20010104, 20010105, 20010108,
            20020104, 20020107, 20020108, 20020109, 20020110)

STOCKS = [
    {"code": "sh600000", "name": "浦发银行", "market": "sh"},
    {"code": "sh600601", "name": "方正科技", "market": "sh"},
    {"code": "sz000001", "name": "平安银行", "market": "sz"},
    {"code": "sh000001", "name": "上证指数", "market": "sh"},
]


def write_meta_files(lib: Path, days=ALL_DAYS) -> None:
    """把 `stocks.json` / `calendar.json` 补进夹具库（真库也带这两个文件）。"""
    (lib / "stocks.json").write_text(json.dumps(STOCKS, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    (lib / "calendar.json").write_text(json.dumps(list(days), ensure_ascii=False),
                                       encoding="utf-8")


def build(tmp_path: Path, codes: str = "") -> tuple[Path, Path]:
    """造 `(源包, 库)`。`codes` 非空时只建那几只（造 B 的绿：一只都不停在 2001）。"""
    packs = build_packs(tmp_path)
    lib = empty_lib(tmp_path)
    args = ["--pack-root", str(packs), "--out", str(lib)]
    args += ["--codes", codes] if codes else ["--all"]
    assert rb.main(args) == rb.EXIT_OK
    write_meta_files(lib)
    return packs, lib


def run(lib: Path, *args: str) -> int:
    return scan.main(["--lib", str(lib), *args])


def sql(lib: Path, statement: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(str(lib / "coverage.db"))
    try:
        conn.execute(statement, params)
        conn.commit()
    finally:
        conn.close()


def patch_last_close(lib: Path, code: str, value: float) -> None:
    """把某票**末根**的 close 改掉（载荷结构不动，只动一个 f32）。"""
    path = lib_file(lib, "bars", code)
    payload = bytearray(decompress(path))
    n = struct.unpack_from("<I", payload, 8)[0]
    base = 12 + n * rb.ENTRY_INDEX
    struct.pack_into("<f", payload, base + (n - 1) * rb.ENTRY_DATA + 12, float(value))
    path.write_bytes(zlib.compress(bytes(payload), 6))


def patch_day_close(lib: Path, code: str, day_pos: int, value: float) -> None:
    """把某票**第 day_pos 个交易日**的末根 close 改掉（F 的邻接族要中间日）。"""
    path = lib_file(lib, "bars", code)
    payload = bytearray(decompress(path))
    n = struct.unpack_from("<I", payload, 8)[0]
    dates = [struct.unpack_from("<I", payload, 12 + i * rb.ENTRY_INDEX)[0]
             for i in range(n)]
    day = sorted(set(dates))[day_pos]
    last = max(i for i, value_ in enumerate(dates) if value_ == day)
    base = 12 + n * rb.ENTRY_INDEX
    struct.pack_into("<f", payload, base + last * rb.ENTRY_DATA + 12, float(value))
    path.write_bytes(zlib.compress(bytes(payload), 6))


# ---------------------------------------------------------------- A

def test_a_is_green_on_a_lib_built_from_the_packs(tmp_path):
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "A", "--expect-total", str(TOTAL_BARS),
               "--expect-daily", str(TOTAL_DAILY_BARS)) == 0


def test_a_turns_red_when_the_total_is_off_by_one(tmp_path):
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "A", "--expect-total", str(TOTAL_BARS + 1),
               "--expect-daily", str(TOTAL_DAILY_BARS)) == 1


def test_a_counts_the_daily_side_too(tmp_path):
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "A", "--expect-total", str(TOTAL_BARS),
               "--expect-daily", str(TOTAL_DAILY_BARS + 1)) == 1


def test_a_reconciles_against_the_source_pack_when_it_is_given(tmp_path):
    packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "A", "--pack-root", str(packs),
               "--expect-total", str(TOTAL_BARS), "--expect-daily", str(TOTAL_DAILY_BARS),
               "--expect-source-total", str(TOTAL_BARS)) == 0


# ---------------------------------------------------------------- B

def test_b_is_green_when_no_code_stops_in_2001(tmp_path):
    _packs, lib = build(tmp_path, codes="sh600000,sh600601,sz000001")
    assert run(lib, "--assertions", "B") == 0


def test_b_flags_the_code_that_stops_in_2001(tmp_path):
    """`sh000001` 只在 2001 那个月包里 → 全量夹具的 B 必须红，并逐条点名。"""
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "B") == 1


def test_b_lists_real_delistings_without_calling_them_defects(tmp_path):
    """末根早于最新交易日、但源包也就到那儿 → 只是「列出」，不进红名单。

    把 `calendar.json` 的末日往后推一天（那天谁都没有数据）：三只票于是都「早于最新
    交易日」，而源包也止于 `20020110` —— B 看的是「库里比源包早」，不是「不等于最新」。
    """
    packs, lib = build(tmp_path, codes="sh600000,sh600601,sz000001")
    write_meta_files(lib, days=ALL_DAYS + (20020111,))
    assert run(lib, "--assertions", "B", "--pack-root", str(packs)) == 0


def test_b_turns_red_when_the_lib_stops_before_the_source(tmp_path):
    """库里末根比源包早 → 这才是「停在 2001」的真身（回填缺陷）。"""
    packs, lib = build(tmp_path)
    sql(lib, "UPDATE minute_range SET last=? WHERE code=?", (20010108, "sh600000"))
    assert run(lib, "--assertions", "B", "--pack-root", str(packs)) == 1


# ---------------------------------------------------------------- C

def test_c_is_green_on_the_sample(tmp_path):
    packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "C", "--pack-root", str(packs), "--sample", "4") == 0


def test_c_turns_red_when_the_last_close_differs(tmp_path):
    packs, lib = build(tmp_path)
    patch_last_close(lib, "sh600000", 99.0)
    assert run(lib, "--assertions", "C", "--pack-root", str(packs), "--sample", "4") == 1


def test_c_turns_red_when_a_file_is_missing(tmp_path):
    packs, lib = build(tmp_path)
    lib_file(lib, "bars", "sh600601").unlink()
    assert run(lib, "--assertions", "C", "--pack-root", str(packs), "--sample", "4") == 1


# ---------------------------------------------------------------- D

def test_d_is_green_when_trade_day_matches_the_calendar(tmp_path):
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "D") == 0


def test_d_turns_red_on_a_stray_saturday(tmp_path):
    """现库那条脏点：`20100327`（周六）在 `minute_day` 里有、`calendar.json` 里没有。"""
    _packs, lib = build(tmp_path)
    sql(lib, "INSERT INTO trade_day(date, prev) VALUES(?, ?)", (20100327, 20020110))
    assert run(lib, "--assertions", "D") == 1


def test_d_turns_red_when_a_prev_link_is_wrong(tmp_path):
    _packs, lib = build(tmp_path)
    sql(lib, "UPDATE trade_day SET prev=0 WHERE date=?", (20020104,))
    assert run(lib, "--assertions", "D") == 1


def test_d_reports_the_missing_days(tmp_path):
    _packs, lib = build(tmp_path)
    sql(lib, "DELETE FROM trade_day WHERE date IN (20020104, 20020107)")
    lib_path = lib / "coverage.db"
    conn = sqlite3.connect(str(lib_path))
    try:
        days = [row[0] for row in conn.execute("SELECT date FROM trade_day ORDER BY date")]
    finally:
        conn.close()
    assert 20020104 not in days and 20020107 not in days
    assert run(lib, "--assertions", "D") == 1


# ---------------------------------------------------------------- E

def test_e_is_a_baseline_not_a_verdict_by_default(tmp_path):
    _packs, lib = build(tmp_path)
    patch_last_close(lib, "sh600000", 9999.0)
    # 不判 0：基线有命中也要退 0（票 05 之前这个数本来就不为 0）
    assert run(lib, "--assertions", "E") == 0


def test_e_turns_red_under_strict(tmp_path):
    _packs, lib = build(tmp_path)
    patch_last_close(lib, "sh600000", 9999.0)
    assert run(lib, "--assertions", "E", "--strict-e") == 1


def test_e_leaves_non_stock_codes_out_of_the_universe(tmp_path):
    """`sh000001`（上证指数）与不在 `stocks.json` 里的号不进 E 的宇宙。"""
    _packs, lib = build(tmp_path)
    report = tmp_path / "e.json"
    assert run(lib, "--assertions", "E", "--report", str(report)) == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    universe = payload["assertions"]["E"]["universe"]
    assert universe["skipped_not_main"] >= 1          # 上证指数
    assert not any(row["code"] == "sh000001"
                   for row in payload["assertions"]["E"]["by_code"])


# ---------------------------------------------------------------- 报告 / 用法

def test_report_and_text_are_written_without_absolute_paths(tmp_path):
    """五条全绿的一份报告：结构、`结论 全绿`、标签里没有盘上路径。"""
    packs, lib = build(tmp_path, codes="sh600000,sh600601,sz000001")
    report = tmp_path / "out" / "data-invariants.json"
    assert run(lib, "--pack-root", str(packs), "--report", str(report),
               "--expect-total", str(BARS_3), "--expect-daily", str(DAILY_3),
               "--expect-source-total", str(TOTAL_BARS)) == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["name"] == "data-invariants"
    assert payload["verdict"]["green"] is True
    assert set(payload["assertions"]) == {"A", "B", "C", "D", "E", "F", "Q"}
    text = report.with_suffix(".txt").read_text(encoding="utf-8")
    assert "结论 全绿" in text
    for path in (report, report.with_suffix(".txt")):
        body = path.read_text(encoding="utf-8")
        assert str(tmp_path).replace("\\", "/") not in body
        assert str(tmp_path) not in body
    assert payload["lib"]["label"].startswith("<")


def test_report_marks_the_red_assertions(tmp_path):
    _packs, lib = build(tmp_path)
    sql(lib, "INSERT INTO trade_day(date, prev) VALUES(?, ?)", (20100327, 20020110))
    report = tmp_path / "red.json"
    assert run(lib, "--assertions", "D", "--report", str(report)) == 1
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["verdict"]["green"] is False
    assert payload["verdict"]["reds"] == ["D"]
    assert payload["assertions"]["D"]["extra_in_trade_day"] == [20100327]


def test_missing_lib_is_a_usage_error(tmp_path):
    assert scan.main(["--lib", str(tmp_path / "nope"), "--assertions", "A"]) == 2


def test_c_without_a_pack_root_is_a_usage_error(tmp_path):
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "C") == 2


def test_unknown_assertion_is_a_usage_error(tmp_path):
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "A,Z") == 2


def test_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc:
        scan.main(["--help"])
    assert exc.value.code == 0
    assert "usage" in capsys.readouterr().out.lower()


def test_scan_writes_nothing_into_the_lib(tmp_path):
    _packs, lib = build(tmp_path)
    before = {name: (lib / name).stat().st_size for name in
              ("coverage.db", "daily.db", "meta.json", "stocks.json", "calendar.json")}
    assert run(lib, "--assertions", "A,D,E", "--expect-total", str(TOTAL_BARS),
               "--expect-daily", str(TOTAL_DAILY_BARS)) == 0
    after = {name: (lib / name).stat().st_size for name in before}
    assert before == after


# ---------------------------------------------------------------- F / Q（票 07）

def test_f_is_green_on_a_clean_lib(tmp_path):
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "F") == 0


def test_f_turns_red_on_a_single_day_spike(tmp_path):
    """中间日末根飞到 9999（前后邻根 ~10 元、彼此衔接）→ F1 必须红。"""
    _packs, lib = build(tmp_path)
    patch_day_close(lib, "sh600000", 2, 9999.0)
    assert run(lib, "--assertions", "F") == 1


def test_f_ignores_the_declared_exemption(tmp_path):
    """清单里声明的豁免不计红：造一个 sz000008@20180705 的命中，带清单跑 F 应绿。"""
    _packs, lib = build(tmp_path)
    patch_day_close(lib, "sz000001", 2, 9999.0)
    quality = tmp_path / "quality.json"
    quality.write_text(json.dumps({
        "summary": {"exempt": [{"code": "sz000001", "date": 20000106}],
                    "before": {}, "after": {}},
        "entries": []}, ensure_ascii=False), encoding="utf-8")
    assert run(lib, "--assertions", "F", "--quality", str(quality)) == 0
    assert run(lib, "--assertions", "F") == 1


def test_q_without_a_quality_file_is_red(tmp_path):
    _packs, lib = build(tmp_path)
    assert run(lib, "--assertions", "Q", "--quality", str(tmp_path / "nope.json")) == 1


def test_q_skips_when_the_quality_belongs_to_another_lib(tmp_path):
    _packs, lib = build(tmp_path)
    quality = tmp_path / "quality.json"
    quality.write_text(json.dumps({
        "lib": {"minute_total_before": 1, "minute_total_after": 0,
                "daily_total_before": 1, "daily_total_after": 0},
        "summary": {"removed": {"minute_bars": 1, "daily_bars": 1},
                    "entries": [], "exempt": []},
        "entries": []}, ensure_ascii=False), encoding="utf-8")
    report = tmp_path / "q.json"
    assert run(lib, "--assertions", "Q", "--quality", str(quality),
               "--report", str(report)) == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["assertions"]["Q"]["skipped"] is True


def test_clean_quality_drops_one_bad_bar_and_rebuilds_the_daily(tmp_path):
    """票 07 的清洗入口：日内坏根删 1 根（不是整日），日线按同源 5 分钟重算。"""
    packs, lib = build(tmp_path)
    before = rb.decode_file(lib_file(lib, "bars", "sh600000"))
    patch_day_close(lib, "sh600000", 2, 9999.0)
    report = tmp_path / "quality.json"
    doc = tmp_path / "quality.md"
    code = rb.clean_quality(str(lib), str(packs), backup=str(tmp_path / "backup"),
                            report_path=str(report), doc_path=str(doc))
    assert code == rb.EXIT_OK
    after = rb.decode_file(lib_file(lib, "bars", "sh600000"))
    assert after.n == before.n - 1
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["summary"]["removed"]["minute_bars"] == 1
    assert payload["summary"]["removed"]["partial_bars"] == 1
    assert payload["summary"]["after"]["hits"] == 0
    assert doc.exists()
    # 当天日线的 close 不再是 9999（重算后回到日内正常价位）
    daily = rb.decode_file(lib_file(lib, "daily", "sh600000"))
    dates = [int(value) for value in rb.payload_dates(daily)]
    index = dates.index(20000106)
    base = 12 + daily.n * rb.ENTRY_INDEX
    close = struct.unpack_from("<5f", daily.payload, base + index * rb.ENTRY_DATA)[3]
    assert close < 100

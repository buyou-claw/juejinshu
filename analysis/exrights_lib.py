# -*- coding: utf-8 -*-
"""除权日夹具库（票 06）：一条 `10 送 10` 的除权记录 + 一段**定死**的窗口。

为什么单独一个模块：`analysis/accept_v0.py` 的「除权日交易」那一步与
`analysis/tests/test_exrights_trading.py` 必须看**同一份**夹具、**同一组**期望值 ——
各写一份，门与用例证明的就不是同一件事了（`docs/03` §2：算术只有一处口径）。

## 夹具口径

* 日线 400 根；**未复权**：除权日前 20.00、除权日起 10.25；
* 因子表 `head = 0.5`（10 送 10）+ 一条断点 `(除权日, 1.0)`（`adr/0023` 决定 1：`e > d` 严格大于）
  → **复权后** 10.00 / 10.25，除权日 **+2.50%**；
* 同一段数据按未复权读是 20.00 → 10.25 = **−48.75%**，正是票面那个「假跌七成」的形状 ——
  用例拿它当反证：复权口径下这个数**不许**再出现。

## 窗口为什么是定死的

`blind.pick` 的跨度默认 313 个交易日；400 根装不下 → 走「放宽」分支
（`capacity = 400 − 122 = 278 ≥ need = 156`），起点取 `window_start_range` 的下限
`low = max(WARMUP+1, 1) = 122`，`pick_start_index` 的 `hi <= lo` 直接返回 `lo`。
所以**起点恒为 122、窗口恒为 [122, 399]、共 278 根**，除权日（下标 123）恒是窗口第 2 根：
第 1 根下底仓、`replay.next` 一根就站到除权日上。换跨度/换票都不必改这一步的断言。

## 数字都是二进制精确值

20、10.25、0.5、10.00 在 float64 里都是精确值，费用 `100 × 10.00 × 0.003 = 3.00` 也精确，
所以「到分」的期望值可以写 `==`，不需要 `approx`（票面判据：「不许约等于」）。
"""
from __future__ import annotations

import datetime
import json
import struct
import zlib
from pathlib import Path

#: 夹具票（主板、非 ST → 涨跌停 ±10%，`trading.limit_pct_for`）
CODE = "sh600000"
NAME = "除权夹具"
MARKET = "sh"
#: 夹具代码 `sh600000` 的涨跌停档位（主板 10%）
LIMIT_PCT = 0.10
#: 费率 / 每手股数（与 `Settings` 的默认值一致：门与用例都不改设置）
FEE_RATE = 0.003
LOT = 100

#: 日线根数
N_BARS = 400
#: 窗口起点（`blind.pick` 在跨度 313 下的确定性结果，见模块头）
START_INDEX = 122
#: 除权日在日线里的绝对下标（= 窗口第 2 根，0 基）
EVENT_INDEX = 123
#: 窗口根数（`[122, 399]`）
WINDOW_TOTAL = N_BARS - START_INDEX

#: 未复权价：除权日前 / 除权日起
RAW_BEFORE = 20.0
RAW_ON_EVENT = 10.25
#: 除权前的因子（10 送 10 = 0.5）；除权日起 1.0（表里的断点）
FACE_BEFORE = 0.5

#: 复权价：`RAW × 因子`
ADJ_BEFORE = RAW_BEFORE * FACE_BEFORE        # 10.00
ADJ_ON_EVENT = RAW_ON_EVENT                  # 10.25（除权日起因子 1.0）

#: 除权日那根的涨跌（复权口径 = 真涨跌）
EVENT_CHANGE = ADJ_ON_EVENT - ADJ_BEFORE     # +0.25
EVENT_CHANGE_PCT = EVENT_CHANGE / ADJ_BEFORE * 100.0       # +2.50
#: 同一根按**未复权**读的涨跌（反证：复权之后这个数不许再出现）
RAW_CHANGE_PCT = (RAW_ON_EVENT / RAW_BEFORE - 1.0) * 100.0  # −48.75

#: 涨跌停（按复权后的前收算，`trading.limit_prices` 一个字没改）
LIMIT_UP = round(ADJ_BEFORE * (1 + LIMIT_PCT) + 1e-9, 2)    # 11.00
LIMIT_DOWN = round(ADJ_BEFORE * (1 - LIMIT_PCT) + 1e-9, 2)  # 9.00
#: 若按**未复权**的前收算，跌停价会落在哪（反证：这条线会误杀除权日的开空）
RAW_LIMIT_DOWN = round(RAW_BEFORE * (1 - LIMIT_PCT) + 1e-9, 2)   # 18.00

#: 本金 10 万、买 100 股：现金 / 权益 / 跨除权日权益（都精确到分）
INITIAL_CASH = 100000.0
CASH_AFTER_BUY = INITIAL_CASH - LOT * ADJ_BEFORE * (1 + FEE_RATE)          # 98997.00
EQUITY_AFTER_BUY = INITIAL_CASH - LOT * ADJ_BEFORE * FEE_RATE               # 99997.00
EQUITY_ON_EVENT = CASH_AFTER_BUY + LOT * ADJ_ON_EVENT                       # 100022.00
#: 多空各 100 股（对冲）跨过除权日：两腿同因子 → 权益一分不动
CASH_AFTER_HEDGE = CASH_AFTER_BUY + LOT * ADJ_BEFORE * (1 - FEE_RATE)       # 99994.00
EQUITY_ON_EVENT_HEDGE = CASH_AFTER_HEDGE                                     # 99994.00
#: 多头那笔的成本（含费用摊薄）：`10.00 × 1.003`
LONG_COST = ADJ_BEFORE * (1 + FEE_RATE)                                     # 10.03
#: 跨除权日那根的多头浮盈（`stats.float_pnl` 的期望前缀）
FLOAT_PNL = LOT * (ADJ_ON_EVENT - LONG_COST)                                # 22.00


def dates(n: int = N_BARS, first: int = 20240102) -> list[int]:
    """`n` 个连续自然日的 `YYYYMMDD`（只当日期标签用，不查交易日历）。"""
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out: list[int] = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


#: 夹具的交易日序列（`base_date` = 最后一根 = 因子 1.0 的基准日）
DAYS = dates()
EVENT_DATE = DAYS[EVENT_INDEX]
BASE_DATE = DAYS[-1]


def _daily_payload() -> bytes:
    """`daily/<code>.bin.z` 的载荷：`YF5M` + `flags=1`（扩展列带 `pre_close`，`docs/04` §10）。"""
    head = b"YF5M" + struct.pack("<HHI", 1, 1, N_BARS)
    index = data = ext = b""
    for i, date in enumerate(DAYS):
        close = RAW_BEFORE if i < EVENT_INDEX else RAW_ON_EVENT
        index += struct.pack("<III", date, 0, i * 20)
        data += struct.pack("<5f", close, close + 0.1, close - 0.1, close, 1000.0)
        pre_close = 0.0 if i == 0 else (RAW_BEFORE if i - 1 < EVENT_INDEX else RAW_ON_EVENT)
        ext += struct.pack("<4f", 0.0, 0.0, pre_close, 0.0)
    return head + index + data + ext


def factor_table() -> dict:
    """旁路因子表（`jjs-adjust-1`）：`head` = 除权前的因子，断点只有一条 `(除权日, 1.0)`。"""
    return {
        "schema": "jjs-adjust-1",
        "generator": "analysis/exrights_lib.py",
        "base_date": BASE_DATE,
        "stamp": "ticket-06",
        "adjust": {CODE: [FACE_BEFORE, [0, 0, 0, 0, 0, 0], [[EVENT_DATE, 1.0]]]},
    }


def build(root: str | Path) -> Path:
    """在 `root` 写一个能被产品读的最小资源库，返回它的路径。

    四件（`docs/03` §3 的窄口）：`coverage.db`（`ready` 的判据；空文件就够 ——
    `_db_pairs` / `_db_range` 的 sqlite 异常一律吞掉，训练池退回「不做分钟过滤」）、
    `stocks.json`、`calendar.json`、`daily/<code>.bin.z`，外加 `adjust/factors.json`。
    **不写 `bars/`**：本夹具只跑日线，5 分钟缺口由 `data.minute_pack` 照实报空。
    """
    path = Path(root)
    path.mkdir(parents=True, exist_ok=True)
    (path / "coverage.db").write_bytes(b"")
    (path / "stocks.json").write_text(
        json.dumps([{"code": CODE, "name": NAME, "market": MARKET}], ensure_ascii=False),
        encoding="utf-8")
    (path / "calendar.json").write_text(json.dumps(DAYS), encoding="utf-8")
    (path / "daily").mkdir(exist_ok=True)
    (path / "daily" / f"{CODE}.bin.z").write_bytes(zlib.compress(_daily_payload()))
    (path / "adjust").mkdir(exist_ok=True)
    (path / "adjust" / "factors.json").write_text(
        json.dumps(factor_table(), ensure_ascii=False), encoding="utf-8")
    return path

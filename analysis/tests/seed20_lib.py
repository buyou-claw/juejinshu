# -*- coding: utf-8 -*-
"""票 20 的下单路径夹具库：一只**当期名是 ST、窗口里有一段历史不是 ST** 的主板票。

## 为什么要有它

`accept_v0 --seed 1297748210` 的 `order.short` 红在「当期名 ST → ±5%」套到 2015 年
（当时主板 ±10%）的一根 −5.85% 的 K 线上：跌停价算成 15.26，收盘 15.12 在它下面，
开空被内核判「已至跌停价」。这个夹具把那根 K 的形状固定下来，UI 用例与内核用例看同一份：

```
下标 122  20.00  窗口第 1 根
下标 123  19.00  −5.00%（真跌停：5% 档必须拦）
下标 124  17.86  −6.00%（历史那天：5% 档会误杀，10% 档放行）
```

## 窗口为什么是定死的

400 根、跨度 313：`window_start_range` 的 `high = 87 < low = 122` → 走「放宽」分支，
起点恒为 `low = 122`、窗口 `[122, 399]` 共 278 根（与 `exrights_lib` 同一条路）。
所以窗口下标 1 = 真跌停、2 = 历史那天，用例不必猜起点。

## 库的四件

`coverage.db`（空文件；sqlite 读不动就退回「不做分钟过滤」）、`stocks.json`、
`calendar.json`、`daily/<code>.bin.z`（`flags=1`，扩展列带 `pre_close`）。不写 `bars/`、
不写 `adjust/`：这一票只跑日线、只用不复权价。
"""
from __future__ import annotations

import datetime
import json
import struct
import zlib
from pathlib import Path

#: 主板代码 + **当期名带 ST**（`trading.limit_pct_for` 走 5% 档）
CODE = "sh600234"
NAME = "ST夹具"
MARKET = "sh"

#: 日线根数（与 `exrights_lib` 同一个窗口算法）
N_BARS = 400
#: 窗口起点（跨度 313 下的确定性结果）
START_INDEX = 122
#: 真跌停那根（窗口第 2 根，0 基 1）
LIMIT_INDEX = 123
#: 历史那天 −6% 的那根（窗口第 3 根，0 基 2）
HISTORY_INDEX = 124
#: 历史那天的收盘：19.00 × (1 − 6%) = 17.86
HISTORY_CLOSE = 17.86
#: 真跌停价：20.00 × (1 − 5%) = 19.00
LIMIT_CLOSE = 19.00

#: 本金 / 每手 / 费率（与 `Settings` 默认值一致；用例不改设置）
INITIAL_CASH = 100000.0
LOT = 100


def dates(n: int = N_BARS, first: int = 20240102) -> list[int]:
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out: list[int] = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


DAYS = dates()


def closes() -> list[float]:
    out = [20.0] * N_BARS
    out[LIMIT_INDEX] = LIMIT_CLOSE
    for i in range(HISTORY_INDEX, N_BARS):
        out[i] = HISTORY_CLOSE
    return out


def _daily_payload() -> bytes:
    """`daily/<code>.bin.z`：`YF5M` + `flags=1`（扩展列第 3 个 float 是 `pre_close`）。"""
    values = closes()
    head = b"YF5M" + struct.pack("<HHI", 1, 1, N_BARS)
    index = data = ext = b""
    for i, date in enumerate(DAYS):
        close = values[i]
        index += struct.pack("<III", date, 0, i * 20)
        data += struct.pack("<5f", close, close, close, close, 1000.0)
        pre_close = 0.0 if i == 0 else values[i - 1]
        ext += struct.pack("<4f", 0.0, 0.0, pre_close, 0.0)
    return head + index + data + ext


def build(root: str | Path) -> Path:
    """写一个能被产品读的最小资源库，返回它的路径。"""
    path = Path(root)
    path.mkdir(parents=True, exist_ok=True)
    (path / "coverage.db").write_bytes(b"")
    (path / "stocks.json").write_text(
        json.dumps([{"code": CODE, "name": NAME, "market": MARKET}], ensure_ascii=False),
        encoding="utf-8")
    (path / "calendar.json").write_text(json.dumps(DAYS), encoding="utf-8")
    (path / "daily").mkdir(exist_ok=True)
    (path / "daily" / f"{CODE}.bin.z").write_bytes(zlib.compress(_daily_payload()))
    return path

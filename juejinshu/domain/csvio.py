"""CSV 导出（票 10 实现）：列名/顺序/编码/单元格格式逐字照 `docs/04` §9。

v1 引擎 `export_csv` = `["序号"] + TRADE_COLUMNS` 14 列；v2 定稿在其后**追加一列
`交易理由`** = 15 列（`adr/0005` 单源）。编码 `utf-8-sig`、逗号分隔、CRLF 行尾。

## 逐格格式（`docs/04` §9.1 = v1 `engine.py:229-239`）

```
序号 str(seq)          交易日期 YYYYMMDD（分钟周期 "YYYYMMDD HH:MM"）
操 作 四字动作名        股票代码 / 股票名称（双盲时打码）
成交价 .2f             成本价 .3f              参考成本 .3f
盈亏情况 .2f（开仓行空） 盈亏比率 ×100 .2f%（开仓行空）
成交数量 int           成交金额 .2f            手续费 .2f
交易序号 str(seq)       交易理由 = 该笔成交的 reason（空则空串）
```

「成本价 / 参考成本」= 那一笔成交时这条腿的**单位成本**（v1 是两个字段、值相同：
开仓取成交后的 `leg.cost`，平仓取平仓前的 `leg.cost`）。会话在记账时把它记进
`trades[].cost_basis / ref_cost`（`Session._record_trade`），本文件只负责格式化 ——
不再从 `pnl` 反推，免得出现第二份成本口径。

## 双盲（`docs/04` §8）

打码只由调用方给的 `mask` 决定（内核按「训练中且开了双盲」算好递进来）：

```python
mask = {"code": "隐藏", "name": "GP########", "date": "日期已隐藏"}
```

三列各自可选；缺哪一项就写真值。结算后（`finished`）内核不再给 `mask`，于是这
三列自动回到真实值 —— 本文件不认识 `finished`，也不该认识。
"""
from __future__ import annotations

import csv
import datetime
from pathlib import Path
from typing import Any, Sequence

ENCODING = "utf-8-sig"
DELIMITER = ","
LINE_TERMINATOR = "\r\n"

# 13 列逐字照抄 v1（注意「操 作」中间有一个空格）；不重排、不改名
TRADE_COLUMNS: tuple[str, ...] = (
    "交易日期", "操 作", "股票代码", "股票名称", "成交价", "成本价",
    "盈亏情况", "盈亏比率", "成交数量", "成交金额", "手续费", "参考成本", "交易序号",
)
CSV_COLUMNS: tuple[str, ...] = ("序号",) + TRADE_COLUMNS + ("交易理由",)
REASON_COLUMN = "交易理由"

#: 双盲打码串（`docs/04` §8 的 `MASK_CODE` / `MASK_DATE`；名称是会话假名）
MASK_CODE = "隐藏"
MASK_DATE = "日期已隐藏"
#: 默认导出目录与文件名前缀（`docs/03` §9：`<JJS_ROOT>\exports\交易记录-<时间戳>.csv`）
EXPORT_DIR = "exports"
FILE_PREFIX = "交易记录-"
FILE_STAMP = "%Y%m%d-%H%M%S"

#: 平仓侧（只有这两行的「盈亏情况/盈亏比率」有值；`docs/04` §11 的四字动作名）
CLOSING_ACTIONS = ("卖平仓", "买平仓")


def default_path(root: Path | str, now: datetime.datetime | None = None) -> Path:
    """不传 `path` 时导到哪：`<root>\\exports\\交易记录-<YYYYMMDD-HHMMSS>.csv`。"""
    stamp = (now or datetime.datetime.now()).strftime(FILE_STAMP)
    return Path(root) / EXPORT_DIR / f"{FILE_PREFIX}{stamp}.csv"


def _date_cell(trade: dict[str, Any]) -> str:
    """`YYYYMMDD`；带盘中时刻的成交给 `YYYYMMDD HH:MM`（`docs/04` §9.1）。"""
    raw_date = trade.get("date")
    try:
        text = str(int(raw_date))
    except (TypeError, ValueError):
        text = "".join(ch for ch in str(trade.get("time") or "") if ch.isdigit())
    if not text:
        return ""
    clock = trade.get("clock")
    if clock not in (None, ""):
        try:
            value = int(clock)
        except (TypeError, ValueError):
            return text
        return f"{text} {value // 100:02d}:{value % 100:02d}"
    stamp = str(trade.get("time") or "")
    if len(stamp) >= 16 and " " in stamp:                 # 已经带 "YYYY-MM-DD HH:MM"
        tail = stamp.split(" ", 1)[1]
        return f"{text} {tail}"
    return text


def _num(trade: dict[str, Any], key: str, default: float = 0.0) -> float:
    value = trade.get(key)
    if value is None:
        return float(default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _basis(trade: dict[str, Any]) -> float:
    """单位成本：`cost_basis` 优先，其次 `ref_cost`（会话记账时两者同值）。"""
    for key in ("cost_basis", "ref_cost"):
        if trade.get(key) is not None:
            return _num(trade, key)
    return 0.0


def row_of(trade: dict[str, Any], fallback_name: str = "") -> list[str]:
    """一笔成交 → 15 个单元格（**不含打码**；打码在 `rows()` 里统一做）。"""
    action = str(trade.get("action") or "")
    seq = trade.get("seq")
    seq_text = "" if seq is None else str(int(seq))
    pnl = trade.get("pnl")
    pnl_pct = trade.get("pnl_pct")
    closing = action in CLOSING_ACTIONS
    cells = [
        seq_text,
        _date_cell(trade),
        action,
        str(trade.get("code") or ""),
        str(trade.get("name") or fallback_name),
        f"{_num(trade, 'price'):.2f}",
        f"{_basis(trade):.3f}",
        f"{float(pnl):.2f}" if (closing and pnl is not None) else "",
        f"{float(pnl_pct) * 100:.2f}%" if (closing and pnl_pct is not None) else "",
        str(int(_num(trade, "qty"))),
        f"{_num(trade, 'amount'):.2f}",
        f"{_num(trade, 'fee_total', _num(trade, 'fee')):.2f}",
        f"{_basis(trade):.3f}",
        seq_text,
        str(trade.get("reason") or ""),
    ]
    return cells


def rows(trades: Sequence[Any], *, name: str = "",
         mask: dict[str, Any] | None = None) -> list[list[str]]:
    """成交明细 → 15 列的数据行（列名见 `CSV_COLUMNS`）。"""
    out: list[list[str]] = []
    for trade in trades or ():
        if not isinstance(trade, dict):
            continue
        cells = row_of(trade, name)
        if mask:
            # 列位固定：1=日期 3=代码 4=名称（打码只看调用方给不给这一项）
            for position, key in ((1, "date"), (3, "code"), (4, "name")):
                value = mask.get(key)
                if value not in (None, ""):
                    cells[position] = str(value)
        out.append(cells)
    return out


def export(path: str | Path, trades: Sequence[Any], *, name: str = "",
           mask: dict[str, Any] | None = None) -> str:
    """把成交明细写成 CSV，返回落盘路径（票 10）。

    `newline=""` + `lineterminator="\\r\\n"`：CSV 的行尾由我们定（不能跟着平台走）。
    `OSError` 不吞：那是「写不了目标文件」，上层包 `CSV_FAILED` 说一句人话。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding=ENCODING, newline="") as handle:
        writer = csv.writer(handle, delimiter=DELIMITER, lineterminator=LINE_TERMINATOR)
        writer.writerow(list(CSV_COLUMNS))
        for cells in rows(trades, name=name, mask=mask):
            writer.writerow(cells)
    return str(target)

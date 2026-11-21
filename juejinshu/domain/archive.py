"""存档（票 11）：11 列、`history.ini` 兼容镜像、`jyRec<k>.json` 明细、续训、`.zip` 存档包。

## 两件落盘物（`docs/03` §9）

| 文件 | 内容 | 谁读 |
|---|---|---|
| `<records_dir>\\history.ini` | 索引：`[System]RecordNum=n` + 每条 `[JyData{k}]` **八个键** | v1 `records.py`、本版、票 13 的「原版明细」 |
| `<records_dir>\\jyRec<k>.json` | 明细：v1 `session.to_dict()` 的键 + `archive` + `summary` + `journal` + v2 的 `resume` | 续训、统计、导出 |

11 列名与宽度逐字照 v1 `records.ARCHIVE_COLUMNS`（`docs/00` D09、`adr/0005` 单源）。

## `history.ini` 的格式事实（`docs/04` §7）

GBK + CRLF。**注意两处文档与 v1 代码的出入，本实现按 v1 走**：

1. `[JyData{k}]` 的键是 **7 个**（`JyDate/StartDate/Startid/EndDate/FileName/CSZJ/YkNum`），
   不是 7 以外的数；票面写「八个键」—— 第八个是 v2 增补的 `Status`（见下），
   前 7 个键名与顺序与 v1 `save_archives()` 逐字一致，v1 读得回来。
2. `docs/04` 说 `to_dict()` 20 个键，v1 `engine.py:1321-1346` 实际是 **18 个**；
   本版按 v1 的 18 个键逐字写（少一个键 v1 的 `from_dict` 就 KeyError）。

读盘：先判 UTF-8 BOM 否则按 GBK；节名 `JyData(\\d+)` 大小写不敏感；坏条目跳过不致命；
列表按 number **降序**；`RecordNum` 只增不减。

## 三套收益率里的第二套（`docs/04` §6.4）

存档列表用**简单除** `总收益/(days/20)`、`总收益/(days/240)`，与结算页 14 项的幂公式
`(1+r)^(1/(days/20.4))-1` **不是一个东西**，别统一。
"""
from __future__ import annotations

import codecs
import datetime as _dt
import io
import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..core.errors import KernelError
from ..core.store import append_log, read_json, write_json_atomic
from . import blind, trading

# ---------------------------------------------------------------- 常量（逐字）

#: (列名, 列宽) —— 与 v1 的 ListView 列宽一致
ARCHIVE_COLUMNS: tuple[tuple[str, int], ...] = (
    ("存档编号", 80), ("训练日期", 150), ("起止K线", 120), ("天数", 70),
    ("初始资金", 90), ("结束资金", 90), ("盈亏", 100), ("月收益率", 80),
    ("年收益率", 80), ("本次总收益", 100), ("当前状态", 32),
)
ARCHIVE_NAMES: tuple[str, ...] = tuple(name for name, _w in ARCHIVE_COLUMNS)

#: 存档列表的收益率口径：每月 20 个交易日、每年 240 个（`docs/04` §6.4 第二行）
TRADING_DAYS_PER_MONTH = 20.0
TRADING_DAYS_PER_YEAR = 240.0

#: `[JyData{k}]` 的键，顺序即 v1 `save_archives()` 的写盘顺序；
#: 前 7 个是 v1 逐字，`Status` 是 v2 增补（v1 忽略，`tools.py` 会读）。
INI_KEYS: tuple[str, ...] = ("JyDate", "StartDate", "Startid", "EndDate",
                            "FileName", "CSZJ", "YkNum", "Status")

HISTORY_INI = "history.ini"
#: 明细文件名模板（v1 `ArchiveStore.detail_path`：`jyRec1.ini` → `jyRec1.json`）
DETAIL_TEMPLATE = "jyRec{number}.json"
LEGACY_DETAIL_TEMPLATE = "jyRec{number}.ini"

#: 起止 K 线的连接符：**全角**破折号（`docs/04` §7 第 3 列）
DATE_DASH = "\u2014"
#: 「没有这个值」占位（`docs/03` §11 的约定；v1 在 days=0 时给空串，v2 给破折号）
DASH = "\u2014"
#: 隐藏日期时，存档列表里两列日期的替换串（`docs/04` §8 的 `MASK_DATE`）
MASK_DATE = blind.MASK_DATE

#: 当前状态的两档（`docs/04` §7 第 11 列：v2 用「已完成 / 续训中」）
STATUS_DONE = "已完成"
STATUS_RESUMING = "续训中"

#: 存档包版本号（`docs/03` §9：包内带 `2.0.0`，导入先校验）
PACK_VERSION = "2.0.0"
#: 只要主版本号一致就认（2.x 不破坏存档字段，`GLOSSARY` 的语义化约定）
PACK_MAJOR = 2
PACK_KIND = "juejinshu.archive"
MANIFEST_NAME = "manifest.json"
DETAIL_NAME = "detail.json"
REASONS_NAME = "reasons.json"

_SECTION_RE = re.compile(r"jydata\s*(\d+)", re.IGNORECASE)


# ---------------------------------------------------------------- 小型工具

def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _date_text(value: Any) -> str:
    """`20230103` → `2023-01-03`；认不出（0 / 空）→ 空串。"""
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) != 8:
        return ""
    return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"


# ---------------------------------------------------------------- 一条存档

@dataclass
class Record:
    """一条存档的索引侧（`history.ini` 的一节）+ 从明细补出来的只读列。

    `days` / `code` / `win_rate` / `drawdown` / `has_detail` **不落 ini**：
    前四个由明细（或交易日历）现算，`has_detail` 看文件在不在。
    """

    number: int
    jy_date: str = ""
    start_date: int = 0
    start_id: int = 0
    end_date: int = 0
    file_name: str = ""
    initial_cash: float = 0.0
    pnl: float = 0.0
    status: str = ""
    # -- 从明细补的（不落 ini）----------------------------------------
    days: int = 0
    code: str = ""
    win_rate: float = 0.0
    drawdown: float = 0.0
    has_detail: bool = False

    # -- 派生 ---------------------------------------------------------
    @property
    def label(self) -> str:
        return f"B{self.number}"

    @property
    def end_cash(self) -> float:
        """结束资金 = 初始资金 + 盈亏（`docs/04` §7 第 6 列）。"""
        return self.initial_cash + self.pnl

    @property
    def total_return(self) -> float:
        """本次总收益（小数）：`pnl / initial_cash`。"""
        return self.pnl / self.initial_cash if self.initial_cash else 0.0

    @property
    def monthly_return(self) -> float:
        """月收益率（小数）：**简单除** `总收益 / (days/20)`（`docs/04` §6.4 第二行）。"""
        if self.days <= 0:
            return 0.0
        return self.total_return / (self.days / TRADING_DAYS_PER_MONTH)

    @property
    def yearly_return(self) -> float:
        """年收益率（小数）：**简单除** `总收益 / (days/240)`。"""
        if self.days <= 0:
            return 0.0
        return self.total_return / (self.days / TRADING_DAYS_PER_YEAR)

    @property
    def win(self) -> bool:
        return self.pnl > 0

    # -- 11 列 ---------------------------------------------------------
    def row(self, hide_date: bool = False) -> list[str]:
        """列表 11 列（`docs/04` §7 逐格）。

        `hide_date=True` 时「训练日期 / 起止K线」换成 `日期已隐藏`、天数给 `—`
        （v1 `records.ArchiveRecord.row()` 同口径）：训练中把真实起止日期摆在
        存档列表里，等于直接告诉受训者今天是哪天 —— 双盲就漏了。
        资金/盈亏/收益率/状态不含时点，照常显示。
        """
        dates_known = bool(self.start_date and self.end_date)
        span = (f"{_date_text(self.start_date)}{DATE_DASH}{_date_text(self.end_date)}"
                if dates_known else DASH)
        days = DASH if not self.days else str(int(self.days))
        return [
            self.label,
            MASK_DATE if hide_date else (self.jy_date or DASH),
            MASK_DATE if hide_date else span,
            DASH if hide_date else days,
            f"{self.initial_cash:.0f}元",
            f"{self.end_cash:.0f}元",
            "盈" if self.win else "亏",
            f"{self.monthly_return * 100:.2f}%",
            f"{self.yearly_return * 100:.2f}%",
            f"{self.total_return * 100:.2f}%",
            self.status or STATUS_DONE,
        ]

    # -- 落盘 ---------------------------------------------------------
    def section(self) -> dict[str, str]:
        """`[JyData{k}]` 的八个键（顺序 = `INI_KEYS`，v1 前 7 个逐字）。"""
        return {
            "JyDate": self.jy_date,
            "StartDate": str(int(self.start_date) or ""),
            "Startid": str(int(self.start_id) or ""),
            "EndDate": str(int(self.end_date) or ""),
            "FileName": self.file_name or f"jyRec{self.number}.ini",
            "CSZJ": f"{self.initial_cash:.0f}",
            "YkNum": f"{self.pnl:.0f}",
            "Status": self.status or STATUS_DONE,
        }

    def payload(self, hide_date: bool = False, hide_name: bool = False) -> dict[str, Any]:
        """给快照 `home.archives[]` 的一项（`docs/03` §7 的键 + 只增字段）。"""
        real_return = self.total_return * 100.0
        return {
            # `docs/03` §7 定稿的 6 个键
            "id": self.label,
            "time": MASK_DATE if hide_date else (self.jy_date or DASH),
            "span": int(self.days) or None,
            "return_pct": real_return,
            "win_rate": float(self.win_rate),
            "symbol": None if hide_name else (self.code or None),
            # 只增：11 列、状态、金额、明细在不在
            "number": int(self.number),
            "columns": self.row(hide_date=hide_date),
            "status": self.status or STATUS_DONE,
            "days": int(self.days),
            "initial_cash": float(self.initial_cash),
            "end_cash": float(self.end_cash),
            "pnl": float(self.pnl),
            "start_date": "" if hide_date else _date_text(self.start_date),
            "end_date": "" if hide_date else _date_text(self.end_date),
            "has_detail": bool(self.has_detail),
            "masked": bool(hide_date),
        }


def record_from_section(section: dict[str, str], number: int) -> Record:
    """一段 `[JyDataN]` → `Record`（键名大小写不敏感；缺的键给默认值，不抛）。"""
    folded = {str(key).strip().lower(): str(value).strip()
              for key, value in (section or {}).items()}
    take = lambda name: folded.get(name.lower(), "")  # noqa: E731
    return Record(
        number=int(number),
        jy_date=take("JyDate"),
        start_date=_as_int(take("StartDate")),
        start_id=_as_int(take("Startid")),
        end_date=_as_int(take("EndDate")),
        file_name=take("FileName") or f"jyRec{int(number)}.ini",
        initial_cash=_as_float(take("CSZJ")),
        pnl=_as_float(take("YkNum")),
        status=take("Status") or STATUS_DONE,
    )


# ---------------------------------------------------------------- ini 读

def read_text(path: Path | str) -> str:
    """`history.ini` 的编码：UTF-8 BOM → UTF-8 → GBK（`docs/04` §7 的读盘顺序）。

    带 BOM 时不剥就会把 `[System]` 解成 `锘縖System]`，然后整份读成 0 条 ——
    这是真实用户拿记事本另存一次就会踩到的情况（v1 `records._read_ini` 同口径）。
    """
    raw = Path(path).read_bytes()
    if raw.startswith(codecs.BOM_UTF8):
        return raw[len(codecs.BOM_UTF8):].decode("utf-8", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", errors="replace")


def parse_sections(text: str) -> dict[str, dict[str, str]]:
    """迷你 ini 解析：`[节]` + `键=值`；坏行跳过（不用 configparser 的严格模式）。"""
    sections: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1].strip(), {})
            continue
        if current is None or "=" not in line:
            continue
        key, _, value = line.partition("=")
        current[key.strip()] = value.strip()
    return sections


def load_index(records_dir: Path | str) -> tuple[list[Record], int]:
    """读 `history.ini` → `(按 number 降序的 records, RecordNum)`。

    文件不在 / 读不动 / 整份是垃圾 → `([], 0)`，不抛（AGENTS 硬规矩 3）。
    单条解析失败只跳那一条。
    """
    path = Path(records_dir) / HISTORY_INI
    try:
        if not path.is_file():
            return [], 0
        text = read_text(path)
    except OSError as exc:
        append_log(f"[WARN] 读不了 {path}：{exc}；当作没有存档")
        return [], 0
    sections = parse_sections(text)
    # 节名大小写不敏感（`docs/04` §7）：`[System]` / `[system]` 都算
    system: dict[str, str] = {}
    for name, section in sections.items():
        if name.strip().lower() == "system":
            system = {key.lower(): value for key, value in section.items()}
            break
    record_num = _as_int(system.get("recordnum"))
    records: list[Record] = []
    for name, section in sections.items():
        match = _SECTION_RE.fullmatch(name.strip())
        if not match:
            continue
        records.append(record_from_section(section, int(match.group(1))))
    records.sort(key=lambda item: item.number, reverse=True)      # 降序（docs/04 §7）
    return records, max(record_num, max((r.number for r in records), default=0))


# ---------------------------------------------------------------- ini 写

def ini_text(records: Sequence[Record], record_num: int) -> str:
    """整份 `history.ini` 的文本（CRLF 由调用方/`_write_bytes` 保证）。

    `RecordNum` **只增不减**：取 `max(给的值, 现存最大编号)` —— 中间删过记录时
    重算会把计数器改小，于是下次分配撞上已有编号（v1 注释里同一个坑）。
    """
    top = max(int(record_num or 0), max((r.number for r in records), default=0))
    lines = ["[System]", f"RecordNum={top}"]
    for record in sorted(records, key=lambda item: item.number):
        lines.append(f"[JyData{record.number}]")
        block = record.section()
        for key in INI_KEYS:
            lines.append(f"{key}={block[key]}")
    return "\r\n".join(lines) + "\r\n"


def _write_bytes(path: Path | str, payload: bytes) -> None:
    """原子写字节（临时文件 + `os.replace`）：写盘失败一律抛 `OSError` 给上层收口。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, target)


def write_index(records_dir: Path | str, records: Sequence[Record],
                record_num: int) -> Path:
    """写 `history.ini`（GBK + CRLF）。`OSError` 原样抛给调用方包 `ARCHIVE_FAILED`。"""
    path = Path(records_dir) / HISTORY_INI
    text = ini_text(records, record_num)
    _write_bytes(path, text.encode("gbk", errors="replace"))
    return path

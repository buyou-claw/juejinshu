"""存档（票 11）：11 列、`history.ini` 兼容镜像、`jyRec<k>.json` 明细、读档（复盘）、`.zip` 存档包。

## 两件落盘物（`docs/03` §9）

| 文件 | 内容 | 谁读 |
|---|---|---|
| `<records_dir>\\history.ini` | 索引：`[System]RecordNum=n` + 每条 `[JyData{k}]` **八个键** | v1 `records.py`、本版、票 13 的「原版明细」 |
| `<records_dir>\\jyRec<k>.json` | 明细：v1 `session.to_dict()` 的键 + `archive` + `summary` + `journal` + v2 的 `resume` | 复盘（`review.open`）、统计、导出 |

11 列名与宽度逐字照 v1 `records.ARCHIVE_COLUMNS`（`docs/00` D09、`adr/0005` 单源）。

## `history.ini` 的格式事实（`docs/04` §7）

GBK + CRLF。**注意两处文档与 v1 代码的出入，本实现按 v1 走**：

1. `[JyData{k}]` 的键是 **8 个**：前 7 个（`JyDate/StartDate/Startid/EndDate/FileName/CSZJ/YkNum`）
   与 v1 `save_archives()` 逐字同序、v1 读得回来；第 8 个 `Status` 是 v2 增补，
   读写口径与兼容性见 `adr/0009`（v1 读盘忽略未知键、回写会抹掉；本版缺键按 `已完成` 兜底）。
2. `docs/04` 说 `to_dict()` 20 个键，v1 `engine.py:1321-1346` 实际是 **18 个**；
   本版按 v1 的 18 个键逐字写（少一个键 v1 的 `from_dict` 就 KeyError）。

读盘：先判 UTF-8 BOM 否则按 GBK；节名 `JyData(\\d+)` 大小写不敏感；坏条目跳过不致命；
列表按 number **降序**；`RecordNum` 只增不减。

## 三套收益率里的第二套（`docs/04` §6.4）

存档列表用**简单除** `总收益/(days/20)`、`总收益/(days/240)`，与结算页 14 项的幂公式
`(1+r)^(1/(days/20.4))-1` **不是一个东西**，别统一。
"""
from __future__ import annotations

import bisect
import codecs
import datetime as _dt
import io
import json
import os
import re
import zipfile
from dataclasses import dataclass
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

#: 当前状态的两档（`docs/04` §7 第 11 列：v2 用「已完成 / 快照」）。
#: 训练中按 Ctrl+S 存的是**快照**（只能复盘，`adr/0010`）；结算之后才写「已完成」。
STATUS_DONE = "已完成"
STATUS_SNAPSHOT = "快照"
#: 老档里可能已经写着这个值（v2 早期版本产生过）：**只在读侧**归一化成「快照」，
#: 盘上的字一个都不改（`adr/0010` 的 Consequences）。
LEGACY_STATUS_RESUMING = "续训中"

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


def normalize_status(value: Any) -> str:
    """读侧的取值归一化：缺键 → `已完成`；老值「续训中」→「快照」；其余原样。

    **只改读出来的这份**，不写盘（`adr/0010`：老档里的旧值留着，界面上按「快照」同等对待）。
    """
    text = str(value or "").strip()
    if not text:
        return STATUS_DONE
    if text == LEGACY_STATUS_RESUMING:
        return STATUS_SNAPSHOT
    return text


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
        status=normalize_status(take("Status")),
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


# ---------------------------------------------------------------- 明细读

def detail_path(records_dir: Path | str, record: Record) -> Path:
    """明细文件名：`FileName` 换后缀（v1 `ArchiveStore.detail_path` 同口径）。"""
    base = record.file_name or f"jyRec{record.number}.ini"
    stem = os.path.splitext(base)[0] or f"jyRec{record.number}"
    return Path(records_dir) / f"{stem}.json"


def detail_file(records_dir: Path | str, record: Record) -> Path:
    """这条明细**实际**在哪个文件：`FileName` 那份在就用它，否则退回 `jyRec<number>.json`。

    `load_detail()` 一直有这条回落；写盘必须落到**读出来的那一份**上，否则「改这一条」
    会变成在它旁边另开一个文件（票面判据「只写回这一条」）。
    """
    path = detail_path(records_dir, record)
    if path.is_file():
        return path
    fallback = Path(records_dir) / DETAIL_TEMPLATE.format(number=record.number)
    return fallback if fallback.is_file() else path


def load_detail(records_dir: Path | str, record: Record) -> dict[str, Any] | None:
    """读一条明细；文件不在 / 坏 JSON / 顶层不是对象 → `None`（列表照常显示）。"""
    path = detail_file(records_dir, record)
    if not path.is_file():
        return None
    data = read_json(path, dict)
    return data if isinstance(data, dict) and data else None


# ---------------------------------------------------------------- 明细：外科手术式更新（票 04）

#: 明细顶层的新键：这一档的文字标注
#: （`[{index,text,date?}]`；`index` = 写它的那一刻 `chart.annotations[].index`，
#: `date` 是那一根的真日期 —— 读侧按它跨周期重算下标，见 `detail_annotations`）
ANNOTATIONS_KEY = "annotations"
#: 复盘里写盘失败的那半句中文（`docs/02` §7.5 逐字；判据按它断言）
WRITE_FAILED_TEXT = "这次改动没存上"


def update_detail(records_dir: Path | str, ident: Any,
                  mutate: Any) -> dict[str, Any]:
    """对**这一条**明细做外科手术：读出来 → `mutate(detail)` → 原子写回。

    为什么不走 `save_record()`：那条路是「整档重写」（训练与结算用，按会话重建
    全部键）。复盘里改的是一个理由 / 一条标注，重建等于把所有键都过一遍手 ——
    老档里本版不认识的键、`journal`、`summary` 都可能被悄悄改掉。这里只做三件事：

    1. `find_record` 认档（认不出 → `ARCHIVE_FAILED`，不猜）；
    2. 读**实际那一份**明细（`detail_file`：`FileName` 那份优先，退回 `jyRec<k>.json`）；
    3. `json.dumps(…, indent=1)` + `store.write_json_atomic`（忙等重试，AGENTS T6）
       写回同一个文件 —— **不写 `history.ini`、不碰别的档、不新增记录**。

    写盘失败抛 `OSError`（上层包 `ARCHIVE_FAILED` + 中文）；失败时盘上原档不变
    （原子替换），临时文件顺手清掉。
    """
    directory = Path(records_dir)
    record = find_record(directory, ident)
    if record is None:
        raise KernelError("ARCHIVE_FAILED", f"找不到这条存档：{ident}")
    path = detail_file(directory, record)
    detail = load_detail(directory, record)
    if not isinstance(detail, dict) or not detail:
        raise KernelError("ARCHIVE_FAILED",
                          f"{WRITE_FAILED_TEXT}：{record.label} 的明细读不出来"
                          f"（{path.name}）")
    mutate(detail)
    try:
        write_json_atomic(path, detail)
    except OSError:
        _drop_tmp(path)
        raise
    return detail


def _drop_tmp(path: Path) -> None:
    """写失败后清掉临时文件（目录被顶成同名文件 / 被占住时 `unlink` 也会失败，忽略）。"""
    try:
        tmp = path.with_name(path.name + ".tmp")
        if tmp.is_file():
            tmp.unlink()
    except OSError:
        pass


def detail_annotations(detail: dict[str, Any]) -> list[dict[str, Any]]:
    """明细里的 `annotations` → `[{index,text,date?}]`（没有 / 坏行都按「没有标注」跳过）。

    `date`（`YYYYMMDD`）是**只增**的可选字段：写标注时从当根 K 线取真日期，复盘切周期
    之后按它重新映射下标（`live._annotations_for`）。老数据没有这个键，读侧按 `index` 原样用。
    """
    raw = detail.get(ANNOTATIONS_KEY) if isinstance(detail, dict) else None
    rows: list[dict[str, Any]] = []
    for row in raw if isinstance(raw, list) else ():
        if not isinstance(row, dict) or "index" not in row:
            continue
        try:
            index = int(row["index"])
        except (TypeError, ValueError):
            continue
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        item: dict[str, Any] = {"index": index, "text": text}
        date = _as_int(row.get("date"), 0)
        if date:
            item["date"] = date
        rows.append(item)
    rows.sort(key=lambda row: row["index"])
    return rows


def _same_bar(row: dict[str, Any], index: int, date: int | None) -> bool:
    """这条标注是不是「同一根 K 线」：两边都有真日期就按**日期**比，否则按数组下标。

    为什么不能一律按下标：`index` 只在写它的那个周期里有意义（1d 的第 3 根与 5m 的第 3 根
    不是同一根）。有日期的按日期认，才不会跨周期误覆盖/误删。
    """
    if date and row.get("date"):
        return int(row["date"]) == int(date)
    return int(row["index"]) == int(index)


def set_detail_annotation(detail: dict[str, Any], index: Any,
                          text: Any, date: Any = None) -> list[dict[str, Any]]:
    """写/改/删一根 K 线的标注（空文本 = 删掉那一条），返回写后的列表。

    同一根再标就覆盖（与 `mark.annotation` 同一个直觉：一根一段文字，不堆一屏）。
    `date` 是这一根的真日期（`YYYYMMDD`，调用方从当前周期的 `chart.bars` 取；拿不到就不传）：
    落盘时一起写进这一条，读侧据此跨周期映射下标。**只动 `annotations` 这一个键**，
    别的键原地不动。
    """
    wanted = int(index)
    body = str(text or "").strip()
    day = _as_int(date, 0) or None
    rows = [row for row in detail_annotations(detail) if not _same_bar(row, wanted, day)]
    if body:
        item: dict[str, Any] = {"index": wanted, "text": body}
        if day:
            item["date"] = int(day)
        rows.append(item)
    rows.sort(key=lambda row: row["index"])
    detail[ANNOTATIONS_KEY] = rows
    return rows


def set_detail_reason(detail: dict[str, Any], seq: Any, text: Any) -> dict[str, Any]:
    """把理由写进**这一条**明细的 `trades[].reason`（`adr/0005` 单源）。

    明细里若带着 `journal`（「有理由的成交」副本，`archive.save` 写的），同一次写盘里
    一起更新：改了字的跟着改，理由清空的从副本里去掉，新写理由的那一笔补进副本 ——
    否则盘上就有两份对不上的理由。返回被改的那笔成交。
    """
    wanted = _as_int(seq, -1)
    body = str(text or "").strip()
    trades = detail.get("trades")
    hit: dict[str, Any] | None = None
    for row in trades if isinstance(trades, list) else ():
        if isinstance(row, dict) and _as_int(row.get("seq"), -2) == wanted:
            hit = row
            break
    if hit is None:
        raise KernelError("BAD_ARGS", f"存档里没有这一笔成交：{wanted}")
    hit["reason"] = body
    rows = detail.get("journal")
    if isinstance(rows, list):
        kept: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if _as_int(row.get("seq"), -2) == wanted:
                if not body:
                    continue                      # 理由没了：这一笔不再属于「有理由的成交」
                kept.append(dict(row, reason=body))
                continue
            kept.append(row)
        if body and not any(_as_int(row.get("seq"), -2) == wanted for row in kept):
            kept.append(dict(hit))
        detail["journal"] = kept
    return hit


def _curve_days(curve: Iterable[Any], start: int, end: int) -> int:
    """权益曲线在 `[start, end]`（8 位日期）里的**不同日期**数 = 交易日数。

    按日期去重而不是数根数：同一交易日可能有多根 bar（`params/v1`
    `records.count_trading_days` 的理由），日线上两者相同。
    """
    seen: set[int] = set()
    for pair in curve or ():
        try:
            date = int(pair[0])
        except (TypeError, ValueError, IndexError):
            continue
        if start <= date <= end:
            seen.add(date)
    return len(seen)


def _detail_days(detail: dict[str, Any], record: Record) -> int:
    """天数：明细里写了的优先；否则用权益曲线现算（`docs/04` §7：不落 ini）。"""
    block = detail.get("archive") if isinstance(detail.get("archive"), dict) else {}
    try:
        written = int(block.get("days") or 0)
    except (TypeError, ValueError):
        written = 0
    if written > 0:
        return written
    return _curve_days(detail.get("equity_curve"), record.start_date, record.end_date)


def _win_rate(trades: Sequence[Any]) -> float:
    """那一局的胜率（百分数）：平仓笔里 `pnl>0` 算胜、`<0` 算负、`==0` 不计。"""
    wins = losses = 0
    for trade in trades or ():
        if not isinstance(trade, dict):
            continue
        if trade.get("pnl") is None:
            continue
        pnl = _as_float(trade.get("pnl"))
        if pnl > 0:
            wins += 1
        elif pnl < 0:
            losses += 1
    total = wins + losses
    return round(wins / total * 100.0, 2) if total else 0.0


def drawdown(curve: Sequence[Any]) -> float:
    """最大回撤（百分数）：`max((peak-v)/peak)`，`peak>0` 才计（`docs/04` §6.1 #9）。"""
    peak = 0.0
    worst = 0.0
    for pair in curve or ():
        try:
            value = float(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if value <= 0:
            if value > peak:
                peak = value
            continue
        if value > peak:
            peak = value
        elif peak > 0:
            worst = max(worst, (peak - value) / peak)
    return round(worst * 100.0, 4)


def attach_details(records_dir: Path | str, records: Sequence[Record],
                   calendar: Sequence[int] | None = None) -> list[Record]:
    """把明细里的天数 / 真代码 / 胜率 / 回撤补到索引行上（只读，不改盘）。

    `calendar`（交易日列表）只给「明细里既没有天数也没有曲线」的老存档兜底用。
    """
    days: list[int] | None = None
    if calendar is not None:
        days = sorted({int(value) for value in calendar})
    for record in records:
        detail = load_detail(records_dir, record)
        if detail is None:
            record.has_detail = False
            if days:
                record.days = _calendar_days(days, record.start_date, record.end_date)
            continue
        record.has_detail = True
        record.days = _detail_days(detail, record)
        stock = detail.get("stock") if isinstance(detail.get("stock"), dict) else {}
        record.code = str(stock.get("code") or "")
        record.win_rate = _win_rate(detail.get("trades") or ())
        record.drawdown = drawdown(detail.get("equity_curve") or ())
        if not record.days and days:
            # 明细里没曲线（老存档）：退回交易日历数区间
            record.days = _calendar_days(days, record.start_date, record.end_date)
    return list(records)


def _calendar_days(calendar: Sequence[int] | None, start: int, end: int) -> int:
    if not start or not end or end < start or not calendar:
        return 0
    return max(0, bisect.bisect_right(calendar, end) - bisect.bisect_left(calendar, start))


def list_records(records_dir: Path | str, calendar: Sequence[int] | None = None
                 ) -> list[Record]:
    """列表用：读索引 + 补明细（降序）。`calendar` 给了就给缺天数的老存档兜底。"""
    records, _num = load_index(records_dir)
    return attach_details(records_dir, records, calendar)


# ---------------------------------------------------------------- 会话 ↔ 明细

#: v2 在明细里的自己的分区（`docs/04` §7：可以多存 v2 字段，但不许删 v1 的键）
RESUME_KEYS = ("cursor", "start_index", "days", "stop_price", "status", "saved_at",
               "period", "label_hidden")


def _leg(value: Any) -> trading.Leg:
    data = value if isinstance(value, dict) else {}
    return trading.Leg(qty=_as_int(data.get("qty")), cost=_as_float(data.get("cost")),
                       today=_as_int(data.get("today")),
                       code=str(data.get("code") or ""),
                       mark_price=_as_float(data.get("mark_price")))


def session_to_dict(session: Any, *, record: Record, name: str = "", market: str = "",
                    period: str = "1d", stop_price: float | None = None,
                    status: str = STATUS_DONE, saved_at: str | None = None,
                    summary: dict[str, Any] | None = None,
                    journal: Sequence[Any] | None = None) -> dict[str, Any]:
    """把一局会话写成明细的字典（v1 `engine.to_dict()` 的 18 键逐字 + v2 三块）。

    **假名不进这里**（`docs/04` §7 末尾「双盲假名不落档」）：真代码要落（复盘要重新取
    bars），假名每次开局现生成，落档就等于给了一条关联信道。
    """
    settings = getattr(session, "settings", None)
    bar = session.bar() if hasattr(session, "bar") else None
    current = int(getattr(bar, "date", 0) or 0)
    payload: dict[str, Any] = {
        "version": 2,
        "stock": {"code": getattr(session, "code", "") or "", "name": name,
                  "market": market},
        "period": period,
        "start_index": int(session.start_index),
        "cursor": int(session.cursor),
        "cash": float(session.cash),
        "long": session.long.to_dict(),
        "short": session.short.to_dict(),
        "realized": float(getattr(session, "realized", 0.0)),
        "current_date": current,
        "finished": bool(status != STATUS_SNAPSHOT),
        "span_end_reached": bool(getattr(session, "expired", False)),
        "settings": settings.to_dict() if hasattr(settings, "to_dict") else {},
        "trades": [dict(row) for row in getattr(session, "trades", ()) or ()],
        "equity_curve": [[int(date), float(value)]
                         for date, value in (getattr(session, "equity_curve", ()) or ())],
        # v1 的这三个键在 v2 没有对应状态：**键要在**，值老实给 None（不编）
        "stop_price": float(stop_price) if stop_price is not None else None,
        "stop_timing": None,
        "take_profit_pct": None,
        "archive": {
            "number": int(record.number),
            "jy_date": record.jy_date,
            "start_date": int(record.start_date),
            "end_date": int(record.end_date),
            "initial_cash": float(record.initial_cash),
            "pnl": float(record.pnl),
            "days": int(record.days),
            "status": record.status,
        },
        "summary": dict(summary) if isinstance(summary, dict) else {},
        "resume": {
            "cursor": int(session.cursor),
            "start_index": int(session.start_index),
            "days": int(record.days),
            "stop_price": float(stop_price) if stop_price is not None else None,
            "status": record.status,
            "saved_at": saved_at or _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "period": period,
            "label_hidden": bool(getattr(settings, "hide_name", True)),
        },
    }
    rows = [dict(row) for row in (journal or ()) if isinstance(row, dict)]
    if rows:
        payload["journal"] = rows
    return payload


def next_number(records: Sequence[Record], record_num: int) -> int:
    """下一个编号：`max(计数器, 现存最大+1, 1)`（v1 `next_record_number` 同义）。"""
    top = max([int(record_num or 0), 1] + [int(r.number) + 1 for r in records])
    return top


def save_record(records_dir: Path | str, session: Any, *, number: int | None = None,
                name: str = "", market: str = "", period: str = "1d",
                stop_price: float | None = None, status: str = STATUS_DONE,
                summary: dict[str, Any] | None = None,
                journal: Sequence[Any] | None = None) -> Record:
    """把一局写成存档：明细 JSON + 索引行。返回落盘后的 `Record`。

    写盘失败抛 `OSError`（上层包 `ARCHIVE_FAILED`）；**失败前不动任何会话状态**。
    """
    records_dir = Path(records_dir)
    records, record_num = load_index(records_dir)
    by_number = {row.number: row for row in records}
    if number is not None and int(number) in by_number:
        target = int(number)
        existing = by_number[target]
        record = Record(
            number=target,
            jy_date=existing.jy_date or _dt.date.today().isoformat(),
            start_date=int(existing.start_date), start_id=int(existing.start_id),
            end_date=int(existing.end_date), file_name=existing.file_name,
            initial_cash=float(getattr(session.settings, "initial_cash", 0.0)),
            pnl=0.0, status=status)
    else:
        target = next_number(records, record_num) if number is None else int(number)
        record = Record(number=target, jy_date=_dt.date.today().isoformat(),
                        file_name=f"jyRec{target}.ini", status=status,
                        initial_cash=float(
                            getattr(session.settings, "initial_cash", 0.0)))

    bars = list(getattr(session, "all_bars", ()) or ())
    start = int(session.start_index)
    cursor = int(session.cursor)
    stop = int(getattr(session, "stop_index", cursor))
    record.number = target
    record.file_name = record.file_name or f"jyRec{target}.ini"
    record.start_date = int(getattr(bars[start], "date", 0)) if bars else record.start_date
    record.start_id = start
    record.end_date = int(getattr(bars[cursor], "date", 0)) if bars else record.end_date
    record.pnl = round(float(session.equity()) - float(record.initial_cash), 2)
    record.status = status
    record.days = int(blind.window_days(bars, start, cursor)) if bars else 0

    detail = session_to_dict(session, record=record, name=name, market=market,
                             period=period, stop_price=stop_price, status=status,
                             summary=summary, journal=journal)
    detail["stop_index"] = stop
    payload = json.dumps(detail, ensure_ascii=False, indent=1)
    _write_bytes(detail_path(records_dir, record), payload.encode("utf-8"))

    others = [row for row in records if row.number != target]
    others.append(record)
    write_index(records_dir, others, max(record_num, target))
    return record


def delete_record(records_dir: Path | str, number: int) -> bool:
    """删一条（索引 + 明细）。删不到返回 `False`；写盘失败抛 `OSError`。"""
    records_dir = Path(records_dir)
    records, record_num = load_index(records_dir)
    keep = [row for row in records if int(row.number) != int(number)]
    if len(keep) == len(records):
        return False
    doomed = [row for row in records if int(row.number) == int(number)][0]
    write_index(records_dir, keep, max(record_num, max((r.number for r in keep),
                                                      default=0)))
    path = detail_path(records_dir, doomed)
    try:
        if path.is_file():
            path.unlink()
    except OSError as exc:
        append_log(f"[WARN] 删不掉明细 {path}：{exc}")
    return True


# ---------------------------------------------------------------- 读档（复盘）

def find_record(records_dir: Path | str, ident: Any) -> Record | None:
    """按 `B3` / `3` / `3.0` 找一条存档（界面两种写法都送过）。"""
    target = parse_ident(ident)
    if target is None:
        return None
    records, _num = load_index(records_dir)
    for record in records:
        if int(record.number) == target:
            return record
    return None


def parse_ident(ident: Any) -> int | None:
    """`"B3"` / `"b3"` / `3` / `"3"` → `3`；认不出 → `None`。"""
    if ident is None or isinstance(ident, bool):
        return None
    text = str(ident).strip()
    if not text:
        return None
    if text[:1] in ("B", "b"):
        text = text[1:]
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits) if digits and digits == text.strip() else None


def review_payload(records_dir: Path | str, ident: Any) -> dict[str, Any]:
    """读档要的东西：`{"record": Record, "detail": dict, "code": str, "period": str}`。

    名字里的 `resume` 是**明细里那个子对象**（`docs/04` §7 的 v2 键），与"接着训练"无关：
    复盘（`review.open`）就吃这一份。

    明细缺失（老存档只有 `jyRecN.ini` 的 Delphi 转储）→ 抛 `ARCHIVE_FAILED`：
    「没有明细，只能看不能复盘」比「复盘进去了但是空的」诚实。
    """
    record = find_record(records_dir, ident)
    if record is None:
        raise KernelError("ARCHIVE_FAILED", f"找不到这条存档：{ident}")
    detail = load_detail(records_dir, record)
    if detail is None:
        raise KernelError(
            "ARCHIVE_FAILED",
            f"{record.label} 只有索引没有明细（jyRec{record.number}.json），"
            "复盘要的游标与持仓没存过；只能看列表与 11 列")
    stock = detail.get("stock") if isinstance(detail.get("stock"), dict) else {}
    code = str(stock.get("code") or "") or record.code
    if not code:
        raise KernelError("ARCHIVE_FAILED", f"{record.label} 的明细里没有股票代码，打不开")
    resume = detail.get("resume") if isinstance(detail.get("resume"), dict) else {}
    period = str(resume.get("period") or detail.get("period") or "1d")
    return {"record": record, "detail": detail, "code": code, "period": period}


def restore_session(session: Any, detail: dict[str, Any], bars: Sequence[Any], *,
                    settings: Any, alias: str | None = None,
                    name: str = "", allow_empty_bars: bool = False) -> Any:
    """把明细搬回一个**已经构造好**的 `Session`（`domain/session.py` 是别的票的地盘）。

    为什么要摸私有属性：`Session` 对外只有 `open()`（随机选段），没有「定位到某根」的
    入口。复盘读档恰恰要「精确回到某一根 + 两本账 + 成交」，所以这里按 v1
    `TrainingSession.from_dict()` 的顺序逐项搬：窗口 → 游标 → 现金 → 两条腿 → 成交
    → 权益曲线。**幂等**：同一份明细搬两次结果一样。

    `allow_empty_bars=True` 是**降级复盘**（票 03）的通道：存档指向的票在当前资源库里
    找不到时，一根 K 线也没有；这时按存档里记的 `start_index/stop_index` 摆窗口、账本与
    成交照搬，图留空、原因由 `review.error` 说清 —— 而不是抛错把整条读档路堵死
    （`docs/02` §7.5「取数失败：只给统计与 11 列」）。
    """
    from . import session as session_mod  # noqa: PLC0415 — 只取默认周期常量

    pack = getattr(session, "pack", None)
    code = str(((detail.get("stock") or {}) if isinstance(detail.get("stock"), dict)
                else {}).get("code") or "")
    span = int(getattr(settings, "span_days", 0) or 0)
    others = list(bars or ())
    if not others and not allow_empty_bars:
        raise KernelError("ARCHIVE_FAILED", "取不到这只票的行情，打不开这一局")

    if others:
        start = max(0, min(int(detail.get("start_index") or 0), len(others) - 1))
        stop = blind.window_stop_index(others, start, span)
        raw_cursor = int(detail.get("cursor") or start)
        # 越界存档（旧版本写的 cursor 超出本窗口终点）钳回；落在后面的那一截不丢（v1 同口径）
        if stop < raw_cursor <= len(others) - 1:
            stop = raw_cursor
        cursor = max(start, min(raw_cursor, stop))
    else:
        start = max(0, int(detail.get("start_index") or 0))
        stop = max(start, int(detail.get("stop_index") or 0))
        cursor = max(start, min(int(detail.get("cursor") or start), stop))

    session.settings = settings
    session.pack = pack
    session.code = code or None
    session._bars = others
    session._start = start
    session._stop = stop
    session._cursor = cursor
    session._opened = True
    session._expired = bool(detail.get("span_end_reached")) or cursor >= stop
    session.playing = False
    session.speed = 1
    session._zoom = None
    session._meta = None
    # 复盘态的「已揭示末端」（票 02 的 `mark_review()`）是**一次看盘**的状态，不跨档：
    # 不清掉的话，读完 A 档再读 B 档会把 A 的全览末端带过来（训练中 = 剧透未来 K 线）。
    session._reveal = None
    session.cash = _as_float(detail.get("cash"), float(
        getattr(settings, "initial_cash", 0.0)))
    session.long = _leg(detail.get("long"))
    session.short = _leg(detail.get("short"))
    session.realized = _as_float(detail.get("realized"))
    session.trades = [dict(row) for row in (detail.get("trades") or ())
                      if isinstance(row, dict)]
    session.equity_curve = [(int(pair[0]), float(pair[1]))
                            for pair in (detail.get("equity_curve") or ())
                            if isinstance(pair, (list, tuple)) and len(pair) >= 2]
    session.watch_count = int(detail.get("watch_count") or 0)
    # 双盲假名**重新生成**（落档的只有真代码）：每次开局 / 读档都是一个新假名
    if bool(getattr(settings, "hide_name", True)):
        session.label = alias or blind.new_alias()
    else:
        session.label = name or code or session_mod.IDLE_LABEL
    return session


# ---------------------------------------------------------------- 存档包（.zip）

def default_export_path(records_dir: Path | str, number: int) -> Path:
    """不给 `path` 时导到哪：`<records_dir>\\B{number}.zip`（一眼能认出来）。"""
    return Path(records_dir) / f"B{int(number)}.zip"


def _reasons_of(detail: dict[str, Any]) -> list[dict[str, Any]]:
    """「理由」= 成交里写了理由的那几笔（`adr/0005`：与 CSV 的交易理由同源）。"""
    out: list[dict[str, Any]] = []
    for trade in detail.get("trades") or ():
        if not isinstance(trade, dict):
            continue
        reason = str(trade.get("reason") or "").strip()
        if not reason:
            continue
        out.append({"seq": trade.get("seq"), "time": trade.get("time") or DASH,
                    "action": trade.get("action") or DASH,
                    "price": trade.get("price"), "reason": reason})
    return out


def export_pack(records_dir: Path | str, ident: Any,
                target: Path | str | None = None) -> Path:
    """把一条存档打成 `.zip`：11 列 + 明细 + 理由 + 版本号（`docs/03` §9）。

    包内三个文件：`manifest.json`（版本 + 索引行 + 11 列）、`detail.json`（明细）、
    `reasons.json`（成交理由）。`OSError` 抛给上层包 `ARCHIVE_FAILED`。
    """
    records_dir = Path(records_dir)
    record = find_record(records_dir, ident)
    if record is None:
        raise KernelError("ARCHIVE_FAILED", f"找不到这条存档：{ident}")
    detail = load_detail(records_dir, record) or {}
    rows = attach_details(records_dir, [record])[0]
    manifest = {
        "version": PACK_VERSION,
        "kind": PACK_KIND,
        "created": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "record": {key: value for key, value in rows.section().items()},
        "number": int(rows.number),
        "columns": rows.row(),
        "has_detail": rows.has_detail,
    }
    path = Path(target) if target is not None else default_export_path(records_dir,
                                                                      rows.number)
    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=1))
        if detail:
            bundle.writestr(DETAIL_NAME,
                            json.dumps(detail, ensure_ascii=False, indent=1))
        bundle.writestr(REASONS_NAME,
                        json.dumps(_reasons_of(detail), ensure_ascii=False, indent=1))
    _write_bytes(path, buffer.getvalue())
    return path


def read_pack(path: Path | str | None = None, payload: bytes | None = None
              ) -> dict[str, Any]:
    """读一个存档包 → `(manifest, detail)`。版本不对 / 少文件 → `ARCHIVE_FAILED`。"""
    raw = payload
    if raw is None:
        if path is None:
            raise KernelError("ARCHIVE_FAILED", "没有给存档包")
        try:
            raw = Path(path).read_bytes()
        except FileNotFoundError:
            raise KernelError("ARCHIVE_FAILED", f"找不到存档包：{path}") from None
        except OSError as exc:
            raise KernelError("ARCHIVE_FAILED", f"读不了存档包：{exc}") from None
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
            names = set(bundle.namelist())
            if MANIFEST_NAME not in names:
                raise KernelError("ARCHIVE_FAILED", "这不是存档包（缺 manifest.json）")
            manifest = json.loads(bundle.read(MANIFEST_NAME).decode("utf-8"))
            detail = (json.loads(bundle.read(DETAIL_NAME).decode("utf-8"))
                      if DETAIL_NAME in names else {})
    except zipfile.BadZipFile:
        raise KernelError("ARCHIVE_FAILED", "这不是存档包（不是 zip）") from None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KernelError("ARCHIVE_FAILED", f"存档包内容坏了：{exc}") from None
    if not isinstance(manifest, dict) or manifest.get("kind") != PACK_KIND:
        raise KernelError("ARCHIVE_FAILED", "这不是本产品的存档包")
    _check_version(manifest.get("version"))
    record = manifest.get("record")
    if not isinstance(record, dict):
        raise KernelError("ARCHIVE_FAILED", "存档包里没有索引行（record）")
    return {"manifest": manifest, "detail": detail if isinstance(detail, dict) else {}}


def _check_version(raw: Any) -> str:
    """版本号校验：主版本一致就收（`2.x` 不破坏存档字段）。"""
    text = str(raw or "")
    head = text.split(".")[0]
    try:
        major = int(head)
    except ValueError:
        raise KernelError("ARCHIVE_FAILED",
                          f"存档包版本号看不懂：{text!r}（要 {PACK_VERSION}）") from None
    if major != PACK_MAJOR:
        raise KernelError(
            "ARCHIVE_FAILED",
            f"存档包版本不对：要 {PACK_VERSION}，这个包是 {text or '（空）'}")
    return text


def import_pack(records_dir: Path | str, *, path: Path | str | None = None,
                payload: bytes | None = None) -> Record:
    """把存档包落到 `<records_dir>`：编号照包里的，被占了就往后排。

    导入**不删**任何东西；写盘顺序 = 明细先、索引后（中途失败不会留下半条索引）。
    `OSError` 抛给上层包 `ARCHIVE_FAILED`。
    """
    records_dir = Path(records_dir)
    bundle = read_pack(path=path, payload=payload)
    manifest, detail = bundle["manifest"], bundle["detail"]
    records, record_num = load_index(records_dir)
    taken = {row.number for row in records}
    try:
        wanted = int(manifest.get("number") or 0)
    except (TypeError, ValueError):
        wanted = 0
    number = wanted if wanted and wanted not in taken else next_number(records, record_num)
    record = record_from_section(manifest.get("record") or {}, number)
    record.number = number
    record.file_name = f"jyRec{number}.ini"
    rows = attach_details(records_dir, [record])   # 只为拿到 has_detail 语义（不写盘）
    record.has_detail = bool(detail)

    if detail:
        detail = dict(detail)
        reserve = detail.get("archive") if isinstance(detail.get("archive"), dict) else {}
        reserve.update({"number": number, "status": record.status})
        detail["archive"] = reserve
        _write_bytes(detail_path(records_dir, record),
                     json.dumps(detail, ensure_ascii=False, indent=1).encode("utf-8"))
    else:
        # 没有明细的包：至少把 11 列落盘（列表能看到，复盘会明确说「没有明细」）
        append_log(f"[INFO] 导入 {record.label}：包内没有明细，只落索引行")
    keep = [row for row in records if row.number != number]
    keep.append(record)
    write_index(records_dir, keep, max(record_num, number))
    return record


def summary_of(records: Sequence[Record]) -> dict[str, Any]:
    """首页 4 项统计（`docs/03` §7）：累计局数 / 胜率 / 累计收益率 / 最大回撤。

    口径全部来自存档本身，不编：局数 = 存档条数；胜率 = 盈的局 / 总局（百分数）；
    累计收益率 = 各局「本次总收益」之和；最大回撤 = 各局回撤里的最大者。
    """
    total = len(records)
    wins = sum(1 for record in records if record.pnl > 0)
    return {
        "sessions": total,
        "win_rate": round(wins / total * 100.0, 2) if total else 0.0,
        "cum_return": round(sum(record.total_return * 100.0 for record in records), 2),
        "max_drawdown": round(max((record.drawdown for record in records), default=0.0), 4),
    }

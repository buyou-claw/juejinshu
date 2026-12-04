"""单文件数据包（`.jjspack`）的读侧：格式常量、文件头、索引、块读取与校验。

**格式真值**是 `docs/adr/0017-数据包格式与自足APK口径.md`（字段与语义）；**常量真值**就是本模块。数值只写在
这里：打包器（`tools/pack_build.py`）从本模块 import 常量，ADR 只写字段表 —— 三处不
许各自记一份数字。

为什么在 `data` 层（`docs/03` §2）：包只提供**原始** `5m` / `1d` 与覆盖索引，8 级别聚合
仍由 `domain.periods.wire()` 注入；`data` 不 import `domain`（`test_skeleton` 卡着）。

坏包一律抛 `PackError`（`KernelError` 的子类，`adr/0017` §4 的五个错误码），
**不返回半截数据** —— 读到哪一步出错就在那一步抛，不吞成空列表。
唯一不算坏包的是「这只票不在包里」：`bars()` 给 `[]`、`minute_range()` 给 `None`。

两层校验各管一段（别合并）：

* `file_digest`：整个文件的 sha256（本字段按 32 个 0x00 参与），只在 `verify()` 上比；
* 块 CRC32：索引里每块一个，覆盖**该块的全部字节**（块头 + 全部 chunk），每次读块前验，
  抓「块被截断 / 字节被改」。微秒级，读取路径上跑。
"""
from __future__ import annotations

import bisect
import hashlib
import struct
import zlib
from pathlib import Path
from typing import Any, NamedTuple, Sequence

from ..core.errors import KernelError
from .calendar import TradingCalendar, to_date
from .pack import RAW_DAILY_PERIOD, RAW_MINUTE_PERIOD, Bar, DataPack

# ---------------------------------------------------------------- 格式常量（真值）
MAGIC = b"JJSPACK1"
FORMAT_VERSION = 1
PACKER_VERSION = 1
#: 文件头定长（`adr/0017` §1.1）
HEADER_LEN = 160
#: 证券索引单条记录（`adr/0017` §5）
INDEX_REC = 112
#: K 线单条记录（`adr/0017` §1.2）
REC = 36
#: 每 chunk 的名义根数（`adr/0017` §1.2；chunk 只在日边界切）
CHUNK_SIZE = 4096
CODE_LEN = 8
NAME_LEN = 24
MARKET_LEN = 4
DIGEST_LEN = 32
#: 块头里每个 chunk 的定长帧：`first_date / comp_len / raw_len`
CHUNK_FRAME = 12
#: zlib 压缩级别 —— **打包器也 import 这一个**（`adr/0017` §1.3：格式常量只在数据层定义一次）。
#: 固定不换：同一份数据、同一 zlib 版本下包要能逐字节复现（`adr/0017` §1.2 最后一条）。
ZLIB_LEVEL = 6

# ---------------------------------------------------------------- 错误码（`adr/0017` §4）
PACK_BAD_MAGIC = "PACK_BAD_MAGIC"
PACK_BAD_VERSION = "PACK_BAD_VERSION"
PACK_INDEX_OUT_OF_RANGE = "PACK_INDEX_OUT_OF_RANGE"
PACK_BLOCK_TRUNCATED = "PACK_BLOCK_TRUNCATED"
PACK_CHECKSUM_MISMATCH = "PACK_CHECKSUM_MISMATCH"

PACK_ERRORS = (PACK_BAD_MAGIC, PACK_BAD_VERSION, PACK_INDEX_OUT_OF_RANGE,
               PACK_BLOCK_TRUNCATED, PACK_CHECKSUM_MISMATCH)


class PackError(KernelError):
    """坏包（五个错误码）。`text` 一律说清「哪一段、哪个偏移」—— 排查只靠这一句。"""


#: 文件头：`> 8s magic | I format | I packer | Q built_at | 8I | 9Q | 32s digest`
HEADER_STRUCT = struct.Struct(">8sIIQ8I9Q32s")
#: 索引记录：`8s code | 24s name | 4s market | 9I | Q | 2I | Q | 2I | 2I`
#:
#: 字段顺序按**字节偏移**（`adr/0017` §5 的那张表）：同类的列并排（两块各有 first/last、
#: rows、crc32），不是按「分钟组 / 日线组」整块排 —— `adr/0017` §5 那句「自上而下」是
#: 誊写格式表时的表述，**以 §5 的偏移为准**（格式真值在 `docs/adr/0017-数据包格式与自足APK口径.md`，常量在本模块）。
INDEX_STRUCT = struct.Struct(">8s24s4s9IQ2IQ2I2I")
#: 块头：`I chunk_count | I chunk_size`
BLOCK_HEAD_STRUCT = struct.Struct(">II")
CHUNK_FRAME_STRUCT = struct.Struct(">III")
#: K 线记录：`I date | I time | 6f o/h/l/c/v/pre_close | I trading_days`
RECORD_STRUCT = struct.Struct(">II6fI")

assert HEADER_STRUCT.size == HEADER_LEN, "文件头长度与 adr/0017 §1.1 不符"
assert INDEX_STRUCT.size == INDEX_REC, "索引记录长度与 adr/0017 §5 不符"
assert RECORD_STRUCT.size == REC, "K 线记录长度与 adr/0017 §1.2 不符"


# ---------------------------------------------------------------- 结构体

class PackHeader(NamedTuple):
    """`adr/0017` §1.1 的 22 个字段（偏移即声明顺序）。"""

    magic: bytes
    format_version: int
    packer_version: int
    built_at: int
    code_count: int
    latest_trade_day: int
    first_minute_date: int
    last_minute_date: int
    first_daily_date: int
    last_daily_date: int
    since_date: int
    flags: int
    calendar_offset: int
    calendar_length: int
    index_offset: int
    index_length: int
    data_offset: int
    file_length: int
    reserved0: int
    reserved1: int
    reserved2: int
    file_digest: bytes


class PackEntry(NamedTuple):
    """`adr/0017` §5 的一条证券索引记录（一票一行）。"""

    code: str
    name: str
    market: str
    minute_first: int
    minute_last: int
    minute_complete: int
    daily_first: int
    daily_last: int
    minute_rows: int
    daily_rows: int
    daily_crc32: int
    minute_crc32: int
    daily_offset: int
    daily_length: int
    daily_chunks: int
    minute_offset: int
    minute_length: int
    minute_chunks: int

    @property
    def has_minute(self) -> bool:
        return bool(self.minute_rows and self.minute_length and self.minute_offset)

    @property
    def has_daily(self) -> bool:
        return bool(self.daily_rows and self.daily_length and self.daily_offset)


# ---------------------------------------------------------------- 底层读

def _open(target: Path):
    """以只读方式打开包；不存在 / 读不了 → `RESOURCE_MISSING`（不是坏包，是没包）。"""
    try:
        return target.open("rb")
    except FileNotFoundError:
        raise KernelError(
            "RESOURCE_MISSING",
            f"数据包不存在：{target}（JJS_PACK 指向的文件不在）") from None
    except OSError as exc:
        raise KernelError(
            "RESOURCE_MISSING",
            f"数据包读不了：{target}（{exc}）") from None


def _read_region(target: Path, offset: int, length: int, what: str,
                 file_length: int | None = None) -> bytes:
    """读 `[offset, offset+length)`；越界 → `PACK_INDEX_OUT_OF_RANGE`，短读 → 截断。"""
    if offset < 0 or length < 0:
        raise PackError(PACK_INDEX_OUT_OF_RANGE,
                        f"{what}的偏移/长度是负数（offset={offset}, length={length}）：{target}")
    if file_length is not None and offset + length > file_length:
        raise PackError(
            PACK_INDEX_OUT_OF_RANGE,
            f"{what}越界：offset={offset} + length={length} > file_length={file_length}：{target}")
    with _open(target) as handle:
        handle.seek(offset)
        blob = handle.read(length)
    if len(blob) != length:
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"{what}被截断：要 {length} B，只读到 {len(blob)} B（offset={offset}）：{target}")
    return blob


def _unpack(payload: bytes, what: str, where: str) -> bytes:
    try:
        return zlib.decompress(payload)
    except zlib.error as exc:
        raise PackError(PACK_BLOCK_TRUNCATED,
                        f"{what}解压失败（{where}）：{exc}") from None


def file_digest(path: Path | str) -> bytes:
    """整个文件的 sha256，**文件头里那 32 字节按 0x00 参与**（`adr/0017` §1.1）。

    只在 `verify()` / 装包路径上跑（4 GB 约 10–20 s）：读取路径上验的是块 CRC32。
    """
    target = Path(path)
    hasher = hashlib.sha256()
    with _open(target) as handle:
        head = handle.read(HEADER_LEN)
        if len(head) == HEADER_LEN:
            hasher.update(head[:128] + bytes(DIGEST_LEN))
        else:
            hasher.update(head)
        while True:
            block = handle.read(1 << 20)
            if not block:
                break
            hasher.update(block)
    return hasher.digest()


# ---------------------------------------------------------------- 文件头

def read_header(path: Path | str) -> PackHeader:
    """读并校验文件头：魔数 → 格式版本 → 三段偏移 / 文件长度。

    只读前 160 字节（`find` 与 `open_pack` 都靠它把坏包挡在门外）。
    """
    target = Path(path)
    with _open(target) as handle:
        raw = handle.read(HEADER_LEN)
    if len(raw) < HEADER_LEN:
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"数据包头只有 {len(raw)} B（要 {HEADER_LEN} B）：{target}")
    if raw[:len(MAGIC)] != MAGIC:
        raise PackError(
            PACK_BAD_MAGIC,
            f"数据包魔数不对：{raw[:len(MAGIC)]!r}（要 {MAGIC!r}）：{target}")
    header = PackHeader(*HEADER_STRUCT.unpack(raw))
    if header.format_version > FORMAT_VERSION:
        raise PackError(
            PACK_BAD_VERSION,
            f"数据包格式版本 {header.format_version} 比本实现（{FORMAT_VERSION}）新，"
            f"装不了：{target}")
    _check_header(header, target)
    return header


def peek_version(path: Path | str) -> int | None:
    """只读文件头里的 `format_version`（8 B 魔数之后 4 B 大端）；读不出来给 `None`。

    为什么要有它：`read_header()` 在版本高于本实现时**抛**（`adr/0017` §2 决定 3），
    而设置页要能说清「包是 v2、本版只认 v1」—— 报错之外还得报出**那个版本号**。
    只读 12 字节，不校验任何东西，**不构成第二条校验路径**（读取/装包仍只走
    `read_header` 与 `FilePack.verify`）。
    """
    target = Path(path)
    try:
        with _open(target) as handle:
            raw = handle.read(len(MAGIC) + struct.calcsize(">I"))
    except KernelError:
        return None
    if len(raw) < len(MAGIC) + struct.calcsize(">I"):
        return None
    return int(struct.unpack_from(">I", raw, len(MAGIC))[0])


def head_facts(raw: bytes) -> tuple[bytes, int]:
    """一段**文件头字节** → `(magic, format_version)`；魔数 / 版本不对就按 §4 的错误码抛。

    浏览器那条路（`data.import_pack {head_b64}`）只送得上来文件头：magic 与版本在前
    12 字节里，判得了；索引与整文件摘要要整包，判不了（`adr/0017` §3 的两层分工没变，
    「验不了」这件事由调用方照实说，不许当成验过）。
    """
    need = len(MAGIC) + struct.calcsize(">I")
    if len(raw) < need:
        raise PackError(PACK_BLOCK_TRUNCATED,
                        f"文件头不足 {need} B（只有 {len(raw)} B：magic {len(MAGIC)} B + "
                        f"版本 4 B）")
    if raw[:len(MAGIC)] != MAGIC:
        raise PackError(PACK_BAD_MAGIC,
                        f"数据包魔数不对：{raw[:len(MAGIC)]!r}（要 {MAGIC!r}）")
    version = int(struct.unpack_from(">I", raw, len(MAGIC))[0])
    if version > FORMAT_VERSION:
        raise PackError(PACK_BAD_VERSION,
                        f"数据包格式版本 {version} 比本实现（{FORMAT_VERSION}）新，装不了")
    return MAGIC, version


def _check_header(header: PackHeader, target: Path) -> None:
    """三段的偏移/长度与文件长度对得上（`adr/0017` §3 的两条判据）。"""
    try:
        actual = target.stat().st_size
    except OSError as exc:
        raise KernelError("RESOURCE_MISSING",
                          f"数据包读不了：{target}（{exc}）") from None
    if actual < header.file_length:
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"文件比文件头声明的短：file_length={header.file_length}，盘上只有 {actual} B：{target}")
    if header.calendar_offset < HEADER_LEN or header.index_offset < HEADER_LEN:
        raise PackError(
            PACK_INDEX_OUT_OF_RANGE,
            f"日历/索引偏移落在文件头里（calendar_offset={header.calendar_offset}, "
            f"index_offset={header.index_offset}，头部到 {HEADER_LEN}）：{target}")
    if header.data_offset != header.index_offset + header.index_length:
        raise PackError(
            PACK_INDEX_OUT_OF_RANGE,
            f"data_offset={header.data_offset} 与 index_offset+index_length="
            f"{header.index_offset + header.index_length} 不符：{target}")
    for what, offset, length in (("交易日历", header.calendar_offset, header.calendar_length),
                                 ("证券索引", header.index_offset, header.index_length),
                                 ("数据区", header.data_offset,
                                  header.file_length - header.data_offset)):
        if offset + length > header.file_length:
            raise PackError(
                PACK_INDEX_OUT_OF_RANGE,
                f"{what}越界：offset={offset} + length={length} > file_length="
                f"{header.file_length}：{target}")


# ---------------------------------------------------------------- 日历与索引

def _decode_calendar(path: Path, header: PackHeader) -> list[int]:
    if not header.calendar_length:
        return []
    raw = _read_region(path, header.calendar_offset, header.calendar_length,
                       "交易日历", header.file_length)
    payload = _unpack(raw, "交易日历", f"offset={header.calendar_offset}")
    if len(payload) < 4:
        raise PackError(PACK_BLOCK_TRUNCATED,
                        f"交易日历长度 {len(payload)} B 不足 4 B 的条数：{path}")
    count = struct.unpack_from(">I", payload, 0)[0]
    if len(payload) != 4 + count * 4:
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"交易日历长度 {len(payload)} 与 {count} 条 × 4 B 不符（offset="
            f"{header.calendar_offset}）：{path}")
    return list(struct.unpack_from(f">{count}I", payload, 4))


def _text(raw: bytes) -> str:
    """定长 ASCII/UTF-8 字段 → 字符串（NUL 补齐，尾部空白去掉）。"""
    text = raw.split(b"\x00", 1)[0]
    return text.decode("utf-8", "replace")


def read_index(path: Path | str, header: PackHeader | None = None) -> list[PackEntry]:
    """读证券索引（`adr/0017` §5）：条数必须等于 `code_count`，每条偏移必须落在包里。"""
    target = Path(path)
    head = header if header is not None else read_header(target)
    raw = _read_region(target, head.index_offset, head.index_length, "证券索引",
                       head.file_length)
    payload = _unpack(raw, "证券索引", f"offset={head.index_offset}")
    if len(payload) < 4:
        raise PackError(PACK_BLOCK_TRUNCATED,
                        f"证券索引长度 {len(payload)} B 不足 4 B 的条数：{target}")
    count = struct.unpack_from(">I", payload, 0)[0]
    if count != head.code_count:
        raise PackError(
            PACK_INDEX_OUT_OF_RANGE,
            f"索引条数 {count} 与文件头的 code_count {head.code_count} 不符（offset="
            f"{head.index_offset}）：{target}")
    if len(payload) != 4 + count * INDEX_REC:
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"证券索引长度 {len(payload)} 与 {count} 条 × {INDEX_REC} B 不符（offset="
            f"{head.index_offset}）：{target}")
    entries: list[PackEntry] = []
    for index in range(count):
        fields = INDEX_STRUCT.unpack_from(payload, 4 + index * INDEX_REC)
        # 最后两个 u32 是 reserved（`adr/0017` §5），PackEntry 不收
        entry = PackEntry(_text(fields[0]), _text(fields[1]), _text(fields[2]),
                          *fields[3:18])
        _check_entry(entry, head, target)
        entries.append(entry)
    return entries


def _check_entry(entry: PackEntry, header: PackHeader, target: Path) -> None:
    """一条索引记录的两块必须落在 `[data_offset, file_length)` 里（越界一律不读）。"""
    for what, offset, length, chunks in (
            ("日线块", entry.daily_offset, entry.daily_length, entry.daily_chunks),
            ("5 分钟块", entry.minute_offset, entry.minute_length, entry.minute_chunks)):
        if offset == 0 and length == 0:
            continue
        if offset < header.data_offset or offset + length > header.file_length:
            raise PackError(
                PACK_INDEX_OUT_OF_RANGE,
                f"{entry.code} 的{what}越界：offset={offset} + length={length} 不在 "
                f"[{header.data_offset}, {header.file_length}) 里：{target}")
        if chunks and length < 8 + chunks * CHUNK_FRAME:
            raise PackError(
                PACK_BLOCK_TRUNCATED,
                f"{entry.code} 的{what}装不下 {chunks} 个 chunk 的块头（length={length}，"
                f"offset={offset}）：{target}")


# ---------------------------------------------------------------- 块读取

def _block_frames(block: bytes, code: str, what: str, offset: int) -> list[tuple[int, int, int, int]]:
    """块头 → `[(first_date, chunk_offset_in_block, comp_len, raw_len)]`；长度必须闭合。"""
    if len(block) < BLOCK_HEAD_STRUCT.size:
        raise PackError(PACK_BLOCK_TRUNCATED,
                        f"{code} 的{what}块头不足 {BLOCK_HEAD_STRUCT.size} B（offset={offset}）")
    count, _chunk_size = BLOCK_HEAD_STRUCT.unpack_from(block, 0)
    head_len = BLOCK_HEAD_STRUCT.size + count * CHUNK_FRAME_STRUCT.size
    if head_len > len(block):
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"{code} 的{what}要 {head_len} B 装 {count} 个 chunk 的块头，块只有 "
            f"{len(block)} B（offset={offset}）")
    frames: list[tuple[int, int, int, int]] = []
    cursor = head_len
    for index in range(count):
        first_date, comp_len, raw_len = CHUNK_FRAME_STRUCT.unpack_from(
            block, BLOCK_HEAD_STRUCT.size + index * CHUNK_FRAME_STRUCT.size)
        frames.append((first_date, cursor, comp_len, raw_len))
        cursor += comp_len
    if cursor != len(block):
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"{code} 的{what}长度 {len(block)} 与块头声明不符（块头 + Σcomp_len = "
            f"{cursor}，offset={offset}）")
    return frames


def _decode_chunk(block: bytes, frame: tuple[int, int, int, int], code: str, what: str,
                  offset: int) -> bytes:
    """解一个 chunk：长度对得上、`raw_len` 对得上，才交出去（不做「尽力而为」）。"""
    _first_date, start, comp_len, raw_len = frame
    payload = _unpack(block[start:start + comp_len], f"{code} 的{what} chunk",
                      f"offset={offset + start}")
    if len(payload) != raw_len:
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"{code} 的{what} chunk 解出 {len(payload)} B，块头声明 raw_len={raw_len}"
            f"（offset={offset + start}）")
    if len(payload) < 4:
        raise PackError(PACK_BLOCK_TRUNCATED,
                        f"{code} 的{what} chunk 不足 4 B 的条数（offset={offset + start}）")
    count = struct.unpack_from(">I", payload, 0)[0]
    if len(payload) != 4 + count * REC:
        raise PackError(
            PACK_BLOCK_TRUNCATED,
            f"{code} 的{what} chunk 长度 {len(payload)} 与 {count} 条 × {REC} B 不符"
            f"（offset={offset + start}）")
    return payload


def _chunk_bars(payload: bytes, lo: int | None, hi: int | None) -> list[Bar]:
    """`u32 n | n × 36 B` → `Bar`（只留 `[lo, hi]` 里的那些）。"""
    out: list[Bar] = []
    for row in RECORD_STRUCT.iter_unpack(payload[4:]):
        date = row[0]
        if lo is not None and date < lo:
            continue
        if hi is not None and date > hi:
            continue
        out.append(Bar(*row))
    return out


# ---------------------------------------------------------------- 资源库目录（鸭子类型）

class PackCatalog:
    """包自带的「资源库目录」：与 `ResourceLibrary` 同名同义的只读方法。

    于是 `domain/pool.py`（训练池过滤）、`domain/blind.py`（选票）、
    `kernel/providers/home.py`（`data` 分区 / `summary` / `calendar_values`）**一行不改**
    就能在包上跑（`adr/0017` §5 末段）。

    `daily_bars()` 是**必需**的那一个（不在 `adr/0017` §7 的 `DataPack` 契约里，但 `blind.pick` /
    `session._symbol_meta()` 都问它：「资源库」这个词的入参面本来就有它）；
    `minute_bars()` 只为「谁把目录实现套在这个清单上」留的对称方法，本批没人用。
    """

    def __init__(self, path: Path, header: PackHeader,
                 entries: Sequence[PackEntry],
                 reader: Any = None) -> None:
        self.path = Path(path)
        self.header = header
        self._entries: tuple[PackEntry, ...] = tuple(entries)
        self._by_code: dict[str, PackEntry] = {row.code: row for row in self._entries}
        self._reader = reader
        self._stocks: list[dict[str, str]] | None = None
        self._calendar: list[int] | None = None
        self._calendar_obj: TradingCalendar | None = None
        self._calendar_loaded = False

    def __repr__(self) -> str:
        return f"PackCatalog({str(self.path)!r}, {len(self._entries)} codes)"

    # -- 位置 ---------------------------------------------------------
    @property
    def ready(self) -> bool:
        """构造成功就是可读：文件头与索引都已经验过（`adr/0017` §3）。"""
        return True

    def entries(self) -> tuple[PackEntry, ...]:
        return self._entries

    def entry(self, code: str) -> PackEntry | None:
        return self._by_code.get(str(code))

    def codes(self) -> list[str]:
        return [row.code for row in self._entries]

    # -- 元数据 -------------------------------------------------------
    def stocks(self) -> list[dict[str, str]]:
        """`[{code, name, market}]`（包索引原样；这是**训练池**，与 `stocks.json` 同义）。"""
        if self._stocks is None:
            self._stocks = [{"code": row.code,
                             "name": row.name or row.code,
                             "market": row.market} for row in self._entries]
        return [dict(row) for row in self._stocks]

    def calendar_values(self) -> list[int]:
        """包自带的交易日历（升序 int 列表；平板上没有 `calendar.json`）。"""
        if self._calendar is None:
            self._calendar = _decode_calendar(self.path, self.header)
        return list(self._calendar)

    @property
    def calendar(self) -> TradingCalendar | None:
        with_calendar = self._calendar_loaded
        if not with_calendar:
            days = self.calendar_values()
            self._calendar_obj = TradingCalendar(days) if days else None
            self._calendar_loaded = True
        return self._calendar_obj

    def minute_ranges(self) -> dict[str, tuple[int, int]]:
        """`code -> (minute_first, minute_last)`；没有分钟的票**不在表里**（与目录同义）。"""
        return {row.code: (row.minute_first, row.minute_last)
                for row in self._entries if row.minute_first and row.minute_last}

    def daily_ranges(self) -> dict[str, tuple[int, int]]:
        return {row.code: (row.daily_first, row.daily_last)
                for row in self._entries if row.daily_first and row.daily_last}

    def trade_day_last(self) -> int | None:
        """打包时认定的最新交易日（`coverage.db.trade_day` 与日历末日的大者）。"""
        return self.header.latest_trade_day or None

    # -- 取数（`blind.pick` 的入参面）---------------------------------
    def daily_bars(self, code: str) -> list[Bar]:
        """整段日线（含 `pre_close`）—— 与 `ResourceLibrary.daily_bars()` 同义。"""
        if self._reader is None:                          # pragma: no cover - 只有包会给 reader
            return []
        return list(self._reader(str(code), RAW_DAILY_PERIOD))

    def minute_bars(self, code: str, day: Any = None, start: Any = None,
                    end: Any = None) -> list[Bar]:
        """5 分钟（可按一天或一个区间裁）—— 与 `ResourceLibrary.minute_bars()` 同义。"""
        if self._reader is None:                          # pragma: no cover
            return []
        if day is not None:
            start = end = day
        return list(self._reader(str(code), RAW_MINUTE_PERIOD, start, end))

    def disk_bytes(self) -> int:
        return int(self.header.file_length)

    def summary(self) -> dict[str, Any]:
        """与 `ResourceLibrary.summary()` 同形的 7 个键（`docs/03` §7 的 `data` 分区用）。"""
        return {
            "symbols": int(self.header.code_count),
            "daily_start": _fmt(self.header.first_daily_date),
            "daily_end": _fmt(self.header.last_daily_date),
            "minute_start": _fmt(self.header.first_minute_date),
            "minute_end": _fmt(self.header.last_minute_date),
            "resource_path": str(self.path),
            "bytes": self.disk_bytes(),
        }

    def close(self) -> None:
        """放掉日历缓存（与其它数据源同名的收尾动作）。"""
        self._calendar = None
        self._calendar_obj = None
        self._calendar_loaded = False


def _fmt(date: int) -> str | None:
    """`20250102` → `"2025-01-02"`；0 / 负数 → `None`（与 `resource.summary` 同口径）。"""
    if not date:
        return None
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


# ---------------------------------------------------------------- DataPack 实现

class FilePack(DataPack):
    """单文件包的 `DataPack`：只认 `5m` / `1d`（8 级别由 `periods.wire()` 注入）。

    * `bars()`：查索引 → 只解命中区间的 chunk（chunk 只切在日边界，最多两个）；
    * `minute_range()`：**照索引如实报**；包里没有这只票 → `None`（`adr/0015`）；
    * `lib` 属性 = `catalog`：`session._resource()` 与 provider 的
      `stocks()/calendar_values()/summary()` 因此一行不改就能跑。
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.header = read_header(self.path)
        rows = read_index(self.path, self.header)
        self.entries: dict[str, PackEntry] = {row.code: row for row in rows}
        self.catalog = PackCatalog(self.path, self.header, rows, reader=self.bars)

    def __repr__(self) -> str:
        return f"FilePack({str(self.path)!r}, {len(self.entries)} codes)"

    @property
    def lib(self) -> PackCatalog:
        """资源库目录的替身（`session._resource()` 读的就是这个）。"""
        return self.catalog

    @property
    def calendar(self) -> TradingCalendar | None:
        return self.catalog.calendar

    # -- DataPack -----------------------------------------------------
    def minute_range(self, symbol: str) -> tuple[int, int] | None:
        entry = self.entries.get(str(symbol))
        if entry is None or not (entry.minute_first and entry.minute_last):
            return None
        return (int(entry.minute_first), int(entry.minute_last))

    def bars(self, symbol: str, period: str, start: str | None = None,
             end: str | None = None) -> list[Bar]:
        if period == RAW_DAILY_PERIOD:
            return self._read(symbol, "daily", start, end)
        if period == RAW_MINUTE_PERIOD:
            return self._read(symbol, "minute", start, end)
        raise KernelError("BAD_REQUEST", f"{period} 不是原始级别（只有 5m / 1d）")

    def verify(self) -> None:
        """整体完整性（`adr/0017` §1.1）：只在装包 / 搬包路径上调，不挂在读取路径上。"""
        got = file_digest(self.path)
        if got != self.header.file_digest:
            raise PackError(
                PACK_CHECKSUM_MISMATCH,
                f"数据包 file_digest 不符：文件头写 {self.header.file_digest.hex()}，"
                f"实际 {got.hex()}：{self.path}")

    def close(self) -> None:
        self.catalog.close()

    # -- 读一块 -------------------------------------------------------
    def _read(self, symbol: str, kind: str, start: Any, end: Any) -> list[Bar]:
        entry = self.entries.get(str(symbol))
        if entry is None:
            return []
        lo, hi = to_date(start), to_date(end)
        if kind == "daily":
            offset, length = entry.daily_offset, entry.daily_length
            rows, crc, what = entry.daily_rows, entry.daily_crc32, "日线块"
        else:
            offset, length = entry.minute_offset, entry.minute_length
            rows, crc, what = entry.minute_rows, entry.minute_crc32, "5 分钟块"
        if rows <= 0 or length <= 0 or offset <= 0:
            return []
        if lo is not None and hi is not None and lo > hi:
            return []
        block = self._block(entry.code, what, offset, length, crc)
        frames = _block_frames(block, entry.code, what, offset)
        if not frames:
            return []
        first_dates = [frame[0] for frame in frames]
        begin = 0 if lo is None else max(0, bisect.bisect_right(first_dates, lo) - 1)
        stop = len(frames) if hi is None else bisect.bisect_right(first_dates, hi)
        out: list[Bar] = []
        for frame in frames[begin:stop]:
            payload = _decode_chunk(block, frame, entry.code, what, offset)
            out.extend(_chunk_bars(payload, lo, hi))
        return out

    def _block(self, code: str, what: str, offset: int, length: int, crc: int) -> bytes:
        """读整块并先验 CRC32（覆盖块头 + 全部 chunk）；不符 → `PACK_CHECKSUM_MISMATCH`。"""
        if offset < self.header.data_offset or offset + length > self.header.file_length:
            raise PackError(
                PACK_INDEX_OUT_OF_RANGE,
                f"{code} 的{what}越界：offset={offset} + length={length} 不在 "
                f"[{self.header.data_offset}, {self.header.file_length}) 里：{self.path}")
        raw = _read_region(self.path, offset, length, f"{code} 的{what}",
                           self.header.file_length)
        got = zlib.crc32(raw) & 0xFFFFFFFF
        if got != int(crc):
            raise PackError(
                PACK_CHECKSUM_MISMATCH,
                f"{code} 的{what} CRC32 不符：索引写 {int(crc):#010x}，实际 {got:#010x}"
                f"（offset={offset}, length={length}）：{self.path}")
        return raw

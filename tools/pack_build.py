# -*- coding: utf-8 -*-
"""打包器：资源库目录 → 单文件数据包 `.jjspack`（`tablet-p3b` 票 04 的产品化版本）。

为什么需要它
------------
P3b 的平板要断网开局，就得把一个**单文件包**装进应用私有目录；包由本工具从资源库目录
（7 GB、7,708 个小文件）生成。票 02 给了一条能跑通的最小路径，但它把 3,808 只票的 K 线
全攒在内存里再拼成一个 `payload` —— 全量会吃掉几 GB 并 OOM，`--since` / 续写 / 摘要也
都没有。本票把它改成**流式**：逐票读 → 逐票写进 `<out>.part` → 只留 112 B 一条的索引
条目在内存里 → 最后组装成包。

三件事（现在的形状就是为这三件事定的）
--------------------------------------
1. **流式写**：一票的 bars 在内存里，前一票当场扔掉（峰值 = 最大的那一只票）。
2. **能续写**：`<out>.part` 是数据区，`<out>.part.state.json` 记每票两块的长度 / 校验 /
   索引条目；`--resume` 读 state 跳过已完成的票、从文件尾接着写。中断最多重做
   `CHECKPOINT` 票（25 只，~4 s）。
3. **格式一字不改**：包里每个字节都由 `juejinshu/data/filepack.py` 的常量与 `docs/adr/0017-数据包格式与自足APK口径.md` 的字段表
   决定；本文件只负责**写**，不另记一套数值（`adr/0017` §1.3）。

为什么是「先写数据区、再组装」两次写
------------------------------------
索引每条记录带**块的绝对偏移**，而数据区起点 = 文件头 + 日历 + **压后的索引长度** ——
压后长度又要等索引拼好才知道。所以数据先按**数据区相对偏移**写进 `<out>.part`；收尾时
按 `data_offset = 160 + 日历 + 索引` 迭代到收敛，再把「头 + 日历 + 索引 + 数据区」顺序
写出 `<out>.build`，fsync 后 `os.replace` 成 `<out>`（`core/store.replace_with_retry`
的忙等重试，`AGENTS.md` T6：一次 `WinError 5` 不是永久失败）。

这样最终文件的四段与 `adr/0017` §1 的四段完全一致（段与段之间没有补零、没有预留洞），续写只碰
数据区；代价是数据要多读一遍（`part` → `build`，实测全量约 10 s）。**不做**「在数据区前
预留一段索引空间」那一套：那会在包里留下一个洞，而洞不是格式的一部分。

落盘（三件东西同名同目录）
--------------------------
* `<out>`：包本体；
* `<out>.sha256`：`sha256sum` 兼容的一行「摘要 + 两个空格 + 文件名」；
* `<out>.txt`：中文摘要（票数 / 覆盖区间 / 字节数 / 耗时 / 打包器版本 / chunk 大小）。

幂等：同一版资源库、同一批票、同一个 `--since`，两次打出来的包除文件头 `built_at`
（偏移 16..24）**与随它变的 `file_digest`（偏移 128..160）**外字节一致 —— 索引顺序、块切法、
压缩级别都不依赖时钟或随机数。`built_at` 是「打包完成时间」（`adr/0017` §1.1），所以不同次打包它会变，
而整体摘要覆盖它，两者必须一起抹掉再比（票 04 实测：50 只票一次打完 vs `--resume` 续完，
抹掉这两段后逐字节相等；`adr/0017` §1.2 记了这条口径）。

用法
----
```
python tools\\pack_build.py --out <输出>.jjspack          # 全量（stocks.json 里的全部票）
python tools\\pack_build.py --codes smoke                       # 冒烟包：小规模池那 10 只
python tools\\pack_build.py --codes sh600000,sz000001 --out .tmp_pack\\one.jjspack
python tools\\pack_build.py --since 2020-01-01 --out .tmp_pack\\since.jjspack
python tools\\pack_build.py --resume --out <输出>.jjspack  # 中断接着写
python tools\\pack_build.py --check --out <输出>.jjspack   # 只校验不写（含逐块 CRC）
python tools\\pack_build.py --check --quick --out <包>     # 只判头 / 索引 / 摘要（不读数据区）
```

退出码：`0` 成功 / 一致；`1` `--check` 发现盘上不一致（含没有包可比对）；`2` 找不到资源库、
没票可打、`--resume` 的状态与这次参数对不上；`3` 写不动（目标文件被别的进程开着 / 没权限 /
索引长度不收敛）。**`3` 与 `2` 分开**：一次 `WinError 5` 不该被归成「缺库」去查
（`tools/pool_build.py` 同一条，`AGENTS.md` T6）。

约定
----
* 只用标准库；T1（控制台 GBK）靠模块顶部 `sys.stdout.reconfigure`。
* **单进程**：一票一票顺序写（本模块 docstring 的「单进程」那条；`--jobs` 本轮不做 —— 打包是 IO 与内存受限，
  多进程只会把峰值内存乘以进程数，而全量的瓶颈在压缩与读盘）。
* 生成物不进 git：缺省落 `<仓库>\\.tmp_pack\\`（`.gitignore` 的 `.tmp*` 覆盖）；全量包写仓库外
  （本机落在仓库外的共享目录）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import time
import zlib
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

sys.stdout.reconfigure(encoding="utf-8")            # T1：控制台是 GBK

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from juejinshu.core import paths                                     # noqa: E402
from juejinshu.core.errors import KernelError                        # noqa: E402
from juejinshu.core.store import (replace_with_retry, write_json_atomic,   # noqa: E402
                                  write_text_atomic)
from juejinshu.data import filepack                                  # noqa: E402
from juejinshu.data import resource as resource_mod                  # noqa: E402
from juejinshu.data.calendar import to_date                          # noqa: E402
from juejinshu.data.pack import Bar                                  # noqa: E402
from juejinshu.domain import pool                                    # noqa: E402

EXIT_OK = 0
#: `--check` 发现盘上不一致（含「没有包可比对」）
EXIT_CHECK = 1
#: 找不到资源库 / 没票可打 / 续写状态与这次参数对不上
EXIT_NO_LIB = 2
#: 写不动（目标被占用、没权限、索引长度不收敛）
EXIT_WRITE = 3

#: 缺省产物落 `<仓库>\.tmp_pack\smoke.jjspack`（`.gitignore` 覆盖 `.tmp*`）
DEFAULT_DIR = ".tmp_pack"
DEFAULT_NAME = "smoke.jjspack"

#: 数据区（`.part`）与状态（`.part.state.json`）的后缀；组装时的中间文件是 `.build`
PART_SUFFIX = ".part"
STATE_SUFFIX = ".part.state.json"
BUILD_SUFFIX = ".build"

#: 每写完这么多票落一次 state（续写最多重做这么多票）
CHECKPOINT = 25
#: 组装时从 `.part` 搬到 `.build` 的读块大小
COPY_BLOCK = 8 << 20
#: 索引偏移的迭代上限（实测 2–3 轮收敛；不收敛就是打包器自己的 bug）
INDEX_ROUNDS = 8

#: 本机 v1 仓库（资源库在它里面；与 `tools\pool_build.py`、`tools\exp.py` 同一套探测）
V1_ROOT_ENV = "JJS_V1_ROOT"
DEFAULT_V1_ROOT = r"E:\ai_project\trader-pratice"


class PackRefused(RuntimeError):
    """这次打包不能开始：缺库、没票、`--since` 写错、续写状态与参数对不上（退出码 2）。"""


class PackFailed(RuntimeError):
    """包写不出来：索引不收敛、布局对不上、`.part` 与 state 不一致（退出码 3）。"""


# ---------------------------------------------------------------- 编码

def _fit(text: Any, size: int) -> bytes:
    """定长 ASCII/UTF-8 字段：按**字符**边界截断（半个汉字会把整条记录读成乱码），NUL 补齐。"""
    raw = str(text if text is not None else "").encode("utf-8")
    if len(raw) > size:
        raw = raw[:size].decode("utf-8", "ignore").encode("utf-8")
    return raw.ljust(size, b"\x00")


def _chunks(bars: Sequence[Bar], chunk_size: int) -> list[list[Bar]]:
    """按 `chunk_size` 切块，**只切在日边界上**（同一交易日的根不许跨 chunk，`adr/0017` §1.2）。"""
    size = max(1, int(chunk_size))
    out: list[list[Bar]] = []
    current: list[Bar] = []
    for bar in bars:
        if current and bar.date != current[0].date and len(current) >= size:
            out.append(current)
            current = []
        current.append(bar)
    if current:
        out.append(current)
    return out


def _pack_chunk(chunk: Sequence[Bar]) -> bytes:
    """一个 chunk 的**未压**载荷：`u32 n | n × 36 B`（`adr/0017` §1.2）。

    快路 `pack(*bar)` 一次装完一根（`Bar` 是 9 元组）；库里读出来的字段本来就是
    `int` / `float`，慢路只在替身给了 `int` 价时兜底。
    """
    try:
        rows = b"".join([filepack.RECORD_STRUCT.pack(*bar) for bar in chunk])
    except struct.error:
        rows = b"".join([
            filepack.RECORD_STRUCT.pack(
                int(bar.date), int(bar.time), float(bar.open), float(bar.high),
                float(bar.low), float(bar.close), float(bar.volume),
                float(bar.pre_close), int(bar.trading_days))
            for bar in chunk])
    return struct.pack(">I", len(chunk)) + rows


def _pack_block(bars: Sequence[Bar], chunk_size: int) -> bytes:
    """一块 = 块头（不压）+ 若干独立 zlib 流；没有数据就是 `b""`（索引里长度 0）。"""
    if not bars:
        return b""
    frames = bytearray()
    payload = bytearray()
    chunks = _chunks(bars, chunk_size)
    for chunk in chunks:
        raw = _pack_chunk(chunk)
        blob = zlib.compress(raw, filepack.ZLIB_LEVEL)
        frames += filepack.CHUNK_FRAME_STRUCT.pack(int(chunk[0].date), len(blob), len(raw))
        payload += blob
    return (filepack.BLOCK_HEAD_STRUCT.pack(len(chunks), max(1, int(chunk_size)))
            + bytes(frames) + bytes(payload))


def _chunk_count(block: bytes) -> int:
    """块头里记的 chunk 数（空块 = 0）。"""
    if not block:
        return 0
    return int(filepack.BLOCK_HEAD_STRUCT.unpack_from(block, 0)[0])


def _pack_calendar(days: Iterable[int]) -> bytes:
    """`zlib.compress(u32 n | n × u32 date)`（`adr/0017` §1 的日历段）。"""
    flat = [int(day) for day in days]
    payload = struct.pack(">I", len(flat)) + b"".join(struct.pack(">I", day) for day in flat)
    return zlib.compress(payload, filepack.ZLIB_LEVEL)


def _absolute(offset: int, length: int, base: int) -> int:
    """数据区相对偏移 → 文件绝对偏移；**空块一律 0**（索引里 `offset == 0` 就是「没有这块」）。"""
    return (int(base) + int(offset)) if int(length) else 0


def _pack_index(entries: Sequence[dict[str, Any]], base: int) -> bytes:
    """`zlib.compress(u32 n | n × 112 B)`（`adr/0017` §5）；`base` 是数据区起点。"""
    body = bytearray(struct.pack(">I", len(entries)))
    for row in entries:
        body += filepack.INDEX_STRUCT.pack(
            _fit(row["code"], filepack.CODE_LEN),
            _fit(row["name"], filepack.NAME_LEN),
            _fit(row["market"], filepack.MARKET_LEN),
            int(row["minute_first"]), int(row["minute_last"]), int(row["minute_complete"]),
            int(row["daily_first"]), int(row["daily_last"]),
            int(row["minute_rows"]), int(row["daily_rows"]),
            int(row["daily_crc32"]), int(row["minute_crc32"]),
            _absolute(row["daily_offset"], row["daily_length"], base),
            int(row["daily_length"]), int(row["daily_chunks"]),
            _absolute(row["minute_offset"], row["minute_length"], base),
            int(row["minute_length"]), int(row["minute_chunks"]),
            0, 0)
    return zlib.compress(bytes(body), filepack.ZLIB_LEVEL)


# ---------------------------------------------------------------- 取数

def _spans(getter: Any) -> dict[str, tuple[int, int]]:
    """`minute_ranges()` / `daily_ranges()` 的形状归一；没有这个接口就给 `{}`。"""
    if not callable(getter):
        return {}
    try:
        rows = getter() or {}
    except Exception:                                    # noqa: BLE001 — 假资源库/坏库都当没有
        return {}
    out: dict[str, tuple[int, int]] = {}
    for code, span in rows.items():
        try:
            out[str(code)] = (int(span[0]), int(span[1]))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _latest_trade_day(lib: Any) -> int:
    """文件头里的「最新交易日」= `pool.latest_trade_day()` 的口径，**一行都不自己算**。

    口径唯一（`domain/pool.py`：`calendar.json` 末日与 `coverage.db.trade_day` 末日取大者；
    评审 R1 · F4 之前这里抄了第二份）。本函数只补一个形状：池子给 `None`（假库 / 空库）时
    写 `0` —— 头部那个字段是 `u32`，`None` 塞不进去（`_date_text(0)` 也把 0 显示成「—」）。
    """
    return int(pool.latest_trade_day(lib) or 0)


def _span_of(bars: Sequence[Bar]) -> tuple[int, int]:
    return (int(bars[0].date), int(bars[-1].date)) if bars else (0, 0)


def _ordered(bars: Iterable[Any]) -> list[Bar]:
    """按 `(date, time)` 升序（记录必须有序，否则读侧的二分失效）。

    正常数据本来就是有序的：先用 `sorted(rows)` 探一次（Timsort 对有序输入是 O(n)，
    实测 26 万根 20 ms），确实乱序才按 `(date, time)` 重排 —— 全量上这一条省掉一半时间。
    """
    rows = [bar if isinstance(bar, Bar) else Bar(*bar) for bar in bars]
    probe = sorted(rows)
    if probe != rows:
        rows = sorted(rows, key=lambda bar: (int(bar.date), int(bar.time)))
    return rows


def _date_text(value: int) -> str:
    """`20250102` → `"2025-01-02"`；0 → `"—"`（摘要里「没有」比编一个日期诚实）。"""
    day = int(value or 0)
    if not day:
        return "—"
    text = str(day)
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _split_codes(raw: str | None) -> list[str]:
    """`--codes` 的三种写法都认：逗号、空格、都带。"""
    if not raw:
        return []
    return [piece.strip() for piece in str(raw).replace(",", " ").split() if piece.strip()]


def smoke_codes_for(lib: Any) -> list[str]:
    """小规模池的名单：`cache\\smoke.json` 先（`pool.smoke_codes()`），没有就现算。

    「现算」= `pool.build_smoke(pool.codes(lib))` —— 与 `tools\\smoke_build.py` 同一个抽签口，
    所以**开发冒烟那 10 只**与冒烟包里的 10 只永远是同一批（`docs/04` §1.1）。
    """
    chosen = pool.smoke_codes()
    if chosen:
        return sorted({str(code) for code in chosen if str(code)})
    return sorted(pool.build_smoke(pool.codes(lib))["codes"])


# ---------------------------------------------------------------- 流式写

class PackWriter:
    """一票一票把数据区写进 `<out>.part`，最后组装成包。

    生命周期三段（`build_pack()` 就是这三段的顺序调用）：

    * `start()` → 读 state（`--resume`）、把 `.part` 定位到要接着写的地方；
    * `add(code)` → 一票：读 → 切块 → 压缩 → 追加 → 记索引条目（每 `checkpoint` 票落一次 state）；
    * `finish()` → 写日历 / 索引 / 文件头 / `file_digest` → `os.replace` → `.sha256` + 摘要。

    中途放手（`close()` 而不 `finish()`）留下的 `<out>.part` + `<out>.part.state.json` 就是
    续写的全部依据；`add()` 写完一票就把这一票的 bars 释放掉，所以峰值内存是**一票**。
    """

    def __init__(self, lib: Any, codes: Iterable[str], out: Path | str, *,
                 chunk_size: int = filepack.CHUNK_SIZE, since: Any = None,
                 resume: bool = False, checkpoint: int = CHECKPOINT,
                 latest_trade_day: int | None = None,
                 on_progress: Callable[[int, int, str, dict[str, Any]], None] | None = None,
                 ) -> None:
        self.lib = lib
        self.codes: list[str] = [str(code) for code in codes]
        self.out = Path(out)
        self.part = self.out.with_name(self.out.name + PART_SUFFIX)
        self.state_path = self.out.with_name(self.out.name + STATE_SUFFIX)
        self.chunk_size = max(1, int(chunk_size))
        self.since = _since_int(since)
        self.resume = bool(resume)
        self.checkpoint = max(1, int(checkpoint))
        self.on_progress = on_progress
        self._latest_override = latest_trade_day

        self.entries: list[dict[str, Any]] = []
        self.data_bytes = 0
        self.resumed_from = 0
        self.latest = 0
        self.calendar: list[int] = []
        self.summary: dict[str, Any] | None = None
        self._handle: Any = None
        self._started = time.perf_counter()
        self._stocks: dict[str, dict[str, str]] = {}
        self._minute_spans: dict[str, tuple[int, int]] = {}
        self._daily_spans: dict[str, tuple[int, int]] = {}

    def __repr__(self) -> str:
        return "PackWriter(%r, %d 票, %s)" % (str(self.out), len(self.codes),
                                              "resume" if self.resume else "fresh")

    # -- 第一段：准备 -------------------------------------------------
    def start(self) -> int:
        """准备好数据区与索引条目；返回**已经写完的票数**（续写时 > 0）。"""
        if not self.codes:
            raise PackRefused("一只票都没有，没东西可打")
        rows = {}
        for row in (self.lib.stocks() or ()):
            if isinstance(row, dict) and row.get("code"):
                rows[str(row["code"])] = row
        self._stocks = rows
        unknown = [code for code in self.codes if code not in rows]
        if unknown:
            raise PackRefused(
                "这些票不在资源库的 stocks.json 里：%s%s —— 名字打错了？"
                % (" ".join(unknown[:10]), "（共 %d 只）" % len(unknown) if len(unknown) > 10 else ""))

        self.latest = (int(self._latest_override) if self._latest_override
                       else _latest_trade_day(self.lib))
        self._minute_spans = _spans(getattr(self.lib, "minute_ranges", None))
        self._daily_spans = _spans(getattr(self.lib, "daily_ranges", None))
        try:
            self.calendar = sorted({int(day) for day in (self.lib.calendar_values() or ())})
        except Exception:                                # noqa: BLE001 — 坏库当作没有日历
            self.calendar = []

        self.part.parent.mkdir(parents=True, exist_ok=True)
        if self.resume:
            state = self._load_state()
            if state is not None:
                self._adopt(state)
        if self.entries:
            self._reopen_for_resume()
        else:
            self._handle = open(self.part, "wb", buffering=COPY_BLOCK)
        self._save_state()
        return len(self.entries)

    def _reopen_for_resume(self) -> None:
        """续写：`.part` 必须至少有 state 记的那么多字节；多出来的（没进 state）截掉。"""
        if not self.part.is_file():
            raise PackRefused(
                "state 说已经写完 %d 票（%d B），但数据区不见了：%s —— 删掉 state 重打，或换个 --out"
                % (len(self.entries), self.data_bytes, self.part))
        size = self.part.stat().st_size
        if size < self.data_bytes:
            raise PackRefused(
                "数据区比 state 声明的短（盘上 %d B < state %d B）：%s —— 这一票的数据不完整，"
                "删掉 .part 与 .part.state.json 重打" % (size, self.data_bytes, self.part))
        if size > self.data_bytes:
            with open(self.part, "r+b") as handle:
                handle.truncate(self.data_bytes)          # 中断时多写的那几票：没进 state 就不算
        self._handle = open(self.part, "r+b", buffering=COPY_BLOCK)
        self._handle.seek(self.data_bytes)

    # -- 第二段：一票 -------------------------------------------------
    def pending(self) -> list[str]:
        """还没写的票（顺序就是写入顺序）。"""
        return self.codes[len(self.entries):]

    def add(self, code: str) -> dict[str, Any]:
        """写一票的两块，返回这一票的索引条目（数据区相对偏移）。"""
        if self._handle is None:
            raise PackFailed("writer 还没 start()：不能直接 add()")
        left = self.pending()
        if not left:
            raise PackFailed("计划里的票已经写完了，多出来的是 %s" % code)
        if str(code) != left[0]:
            raise PackFailed("写入顺序与计划不符：该写 %s，来了 %s" % (left[0], code))

        row = self._stocks.get(str(code)) or {}
        daily = _ordered(self.lib.daily_bars(code) or ())
        minute = _ordered(self.lib.minute_bars(code) or ())
        if self.since:
            minute = [bar for bar in minute if int(bar.date) >= self.since]
        daily_rows, minute_rows = len(daily), len(minute)
        daily_block = _pack_block(daily, self.chunk_size)
        minute_block = _pack_block(minute, self.chunk_size)
        entry = self._entry(code, row, daily, minute, daily_block, minute_block,
                            daily_rows, minute_rows)
        blob = daily_block + minute_block
        self._handle.write(blob)
        self.data_bytes += len(blob)
        self.entries.append(entry)
        # 这一票的 bars 到此为止：下一票会重新读（峰值内存 = 一票）
        del daily, minute, daily_block, minute_block, blob
        if len(self.entries) % self.checkpoint == 0:
            self._checkpoint()
        if self.on_progress is not None:
            self.on_progress(len(self.entries), len(self.codes), str(code), entry)
        return entry

    def _entry(self, code: str, row: dict[str, Any], daily: Sequence[Bar],
               minute: Sequence[Bar], daily_block: bytes, minute_block: bytes,
               daily_rows: int, minute_rows: int) -> dict[str, Any]:
        """一条索引记录（`adr/0017` §5 的 18 个字段 + 偏移/长度/chunk 数）。"""
        base = self.data_bytes
        span = self._daily_spans.get(code)
        daily_first, daily_last = (span if span and span[0] and span[1] else _span_of(daily))
        span = self._minute_spans.get(code)
        minute_first, minute_last = (span if span and span[0] and span[1] else _span_of(minute))
        if not daily_rows:
            daily_first = daily_last = 0
        if not minute_rows:
            minute_first = minute_last = 0
        elif self.since:
            # 裁过就得如实报裁过的起点：说 2000-01-04 就把「前面有一截」撒出去了
            minute_first = max(int(minute_first or self.since), self.since)
        return {
            "code": str(code),
            "name": str(row.get("name") or code),
            "market": str(row.get("market") or (code[:2] if code[:2].isalpha() else "")),
            "minute_first": int(minute_first), "minute_last": int(minute_last),
            "minute_complete": int(bool(minute_last) and int(minute_last) >= self.latest),
            "daily_first": int(daily_first), "daily_last": int(daily_last),
            "minute_rows": int(minute_rows), "daily_rows": int(daily_rows),
            "daily_crc32": zlib.crc32(daily_block) & 0xFFFFFFFF,
            "minute_crc32": zlib.crc32(minute_block) & 0xFFFFFFFF,
            "daily_offset": base if daily_block else 0,
            "daily_length": len(daily_block), "daily_chunks": _chunk_count(daily_block),
            "minute_offset": (base + len(daily_block)) if minute_block else 0,
            "minute_length": len(minute_block), "minute_chunks": _chunk_count(minute_block),
        }

    # -- 旁路状态 -----------------------------------------------------
    def _state_payload(self) -> dict[str, Any]:
        return {
            "tool": "pack_build.py",
            "packer_version": filepack.PACKER_VERSION,
            "format_version": filepack.FORMAT_VERSION,
            "lib": str(getattr(self.lib, "path", "")),
            "out": str(self.out),
            "chunk_size": self.chunk_size,
            "since": self.since,
            "latest_trade_day": self.latest,
            "planned": list(self.codes),
            "done": len(self.entries),
            "data_bytes": self.data_bytes,
            # 每票一条：code + 两块 offset/length/rows/crc + 索引条目（数据区相对偏移）
            "entries": self.entries,
        }

    def _save_state(self) -> None:
        write_json_atomic(self.state_path, self._state_payload())

    def _checkpoint(self) -> None:
        """数据先落盘、再落 state（state 绝不声明盘上没有的字节）。"""
        if self._handle is not None:
            self._handle.flush()
            os.fsync(self._handle.fileno())
        self._save_state()

    def _load_state(self) -> dict[str, Any] | None:
        try:
            raw = self.state_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            print("（没有 %s：从头开始）" % self.state_path.name)
            return None
        except OSError as exc:
            print("（state 读不了：%s；从头开始）" % exc)
            return None
        try:
            payload = json.loads(raw)
        except ValueError:
            print("（state 不是合法 JSON：%s；从头开始）" % self.state_path.name)
            return None
        return payload if isinstance(payload, dict) else None

    def _adopt(self, state: dict[str, Any]) -> None:
        """核对 state 与这次参数是不是同一件事；是的话接上它记的进度。"""
        want = {"lib": str(getattr(self.lib, "path", "")), "out": str(self.out),
                "chunk_size": self.chunk_size, "since": self.since,
                "planned": list(self.codes)}
        # 报错里用人话说「哪一项对不上」（`chunk_size` / `planned` 这种键名对用户没有意义）
        labels = {"lib": "资源库", "out": "输出路径", "chunk_size": "chunk 大小",
                  "since": "起点 since", "planned": "票的清单"}
        wrong = [labels.get(key, key) for key, value in want.items() if state.get(key) != value]
        if wrong:
            raise PackRefused(
                "state 与这次的参数对不上（%s）：%s 是上一次留下的 —— 删掉 %s 与 %s 重打，"
                "或换一个 --out" % ("、".join(wrong), self.state_path.name,
                                   self.part.name, self.state_path.name))
        entries = state.get("entries") or []
        if not isinstance(entries, list) or len(entries) > len(self.codes):
            raise PackRefused("state 里的 entries 形状不对（%d 条）：%s"
                              % (len(entries or []), self.state_path))
        self.entries = [dict(row) for row in entries]
        self.data_bytes = int(state.get("data_bytes") or 0)
        self.resumed_from = len(self.entries)

    # -- 第三段：收尾 -------------------------------------------------
    def finish(self) -> dict[str, Any]:
        """写日历 + 索引 + 文件头 + `file_digest` → 原子替换 → `.sha256` 与中文摘要。"""
        left = self.pending()
        if left:
            raise PackFailed("还有 %d 只票没写（从 %s 起）：finish() 只在全部写完之后调"
                             % (len(left), left[0]))
        self.close()
        cal_blob = _pack_calendar(self.calendar)
        data_offset, index_blob = self._resolve_index(cal_blob)
        file_length = data_offset + self.data_bytes
        tmp = self.out.with_name(self.out.name + BUILD_SUFFIX)
        built_at = int(time.time())
        # 头里**除摘要以外**的字段先定稿：`file_digest` 是「整个文件，本字段按 32 个 0x00 参与」
        # （`adr/0017` §1.1），所以先写一个摘要为 0 的头、边写边哈希，最后只补那 32 B。
        header = self._header(cal_blob, index_blob, data_offset, file_length, built_at,
                              bytes(filepack.DIGEST_LEN))
        digest = self._write_build(tmp, header, cal_blob, index_blob, data_offset, file_length)
        try:
            with open(tmp, "r+b") as handle:
                handle.seek(filepack.HEADER_LEN - filepack.DIGEST_LEN)
                handle.write(bytes(digest))
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise PackFailed("写文件头失败：%s（%s）" % (tmp, exc)) from None
        if tmp.stat().st_size != file_length:
            raise PackFailed("组装出来的包是 %d B，文件头说 %d B：%s"
                             % (tmp.stat().st_size, file_length, tmp))
        replace_with_retry(tmp, self.out)                 # 忙等重试（T6）；失败抛给调用方

        head = filepack.read_header(self.out)             # 产物必须能被同一份格式读回来
        entries = filepack.read_index(self.out, head)
        if len(entries) != len(self.entries):
            raise PackFailed("%s 写出去读回来索引条数不对：%d != %d"
                             % (self.out, len(entries), len(self.entries)))

        sha = _sha256_hex(self.out)
        write_text_atomic(self.out.with_name(self.out.name + ".sha256"),
                          sha256_line(self.out, sha))
        summary = self._summary(head, sha, built_at)
        self.summary = summary
        write_text_atomic(self.out.with_name(self.out.name + ".txt"), summary_text(summary))
        self._cleanup()
        return summary

    def _resolve_index(self, cal_blob: bytes) -> tuple[int, bytes]:
        """`data_offset = 160 + 日历 + 压后索引长度`，而索引里的偏移又依赖 `data_offset`。

        迭代到**放得下**为止（实测大包 2–3 轮就相等）：先按「索引 0 字节」猜一个 `base`，
        压一次，看压后长度把 `base` 往前推，再压。一旦 `base` 装得下这一版索引就收工 ——
        相等是常态，极小的包（索引只有几十字节）会出现 f(b)=b±1 的来回跳（369 种字节值
        让 zlib 长度差 1 字节，而偏移又恰好跨过那个边界），这时补零到 `base` 让偏移自洽：
        读侧 `zlib.decompress` 忽略流尾的零字节（`filepack._unpack` 同一条路），段的长度与
        偏移仍然严格相等。**不收敛就炸** —— 宁可不出包，也不出一个偏移错位的包。
        """
        head_len = filepack.HEADER_LEN
        base = head_len + len(cal_blob)
        seen: set[int] = set()
        blob = b""
        for _round in range(INDEX_ROUNDS):
            blob = _pack_index(self.entries, base)
            want = head_len + len(cal_blob) + len(blob)
            if want <= base:                              # 装得下（含「刚好相等」）
                return base, blob + bytes(base - want)
            if want in seen:
                break                                     # 2-循环：没有精确解，走补零那条
            seen.add(base)
            base = want
        for _extra in range(64):                          # 极小包：把 base 一点点往前挪，直到装得下
            blob = _pack_index(self.entries, base)
            room = base - head_len - len(cal_blob)
            if len(blob) <= room:
                return base, blob + bytes(room - len(blob))
            base += 1
        raise PackFailed("证券索引的压缩长度 %d 轮找不到一个装得下的 data_offset："
                         "打包器有 bug，没有写出文件" % (INDEX_ROUNDS + 64))

    def _write_build(self, tmp: Path, header: bytes, cal_blob: bytes, index_blob: bytes,
                     data_offset: int, file_length: int) -> bytes:
        """顺序写「头（摘要位是 0）+ 日历 + 索引 + 数据区」，顺手算 `file_digest`。

        `file_digest` = sha256(整个文件，本字段按 32 个 0x00 参与)（`adr/0017` §1.1）：
        写进去的头除了末尾 32 B 摘要之外**已经是最终值**，所以边写边算就是它，不必写完之后
        再扫一遍整个包（全量 4 GB，多扫一遍约 10–20 s）。票 02 那条最小路径先写全 0 的头、
        最后才补 `built_at` / 长度等字段，于是哈希覆盖的是「0 头 + 后面三段」，`--check`
        一律报 `file_digest` 不符 —— 票 04 修的就是这个。
        """
        if filepack.HEADER_LEN + len(cal_blob) + len(index_blob) != data_offset:
            raise PackFailed("布局对不上：160 + %d + %d != data_offset %d"
                             % (len(cal_blob), len(index_blob), data_offset))
        if len(header) != filepack.HEADER_LEN or header[-filepack.DIGEST_LEN:].strip(b"\x00"):
            raise PackFailed("文件头不是 160 B 或摘要位不是 0：%d B" % len(header))
        hasher = hashlib.sha256()
        written = 0
        try:
            with open(tmp, "wb", buffering=COPY_BLOCK) as dest:
                dest.write(header)
                hasher.update(header)
                written += len(header)
                for blob in (cal_blob, index_blob):
                    dest.write(blob)
                    hasher.update(blob)
                    written += len(blob)
                with open(self.part, "rb", buffering=COPY_BLOCK) as src:
                    while True:
                        block = src.read(COPY_BLOCK)
                        if not block:
                            break
                        dest.write(block)
                        hasher.update(block)
                        written += len(block)
                dest.flush()
                os.fsync(dest.fileno())
        except OSError as exc:
            raise PackFailed("写不动 %s：%s（目标文件正被别的进程读着？等一拍重跑）"
                             % (tmp, exc)) from None
        if written != file_length:
            raise PackFailed("数据区 + 前三段 = %d B，文件头算出来 %d B" % (written, file_length))
        return hasher.digest()

    def _header(self, cal_blob: bytes, index_blob: bytes, data_offset: int,
                file_length: int, built_at: int, digest: bytes) -> bytes:
        minutes = [row for row in self.entries if row["minute_rows"]]
        dailies = [row for row in self.entries if row["daily_rows"]]
        return filepack.HEADER_STRUCT.pack(
            filepack.MAGIC, filepack.FORMAT_VERSION, filepack.PACKER_VERSION,
            int(built_at), len(self.entries), int(self.latest),
            min((row["minute_first"] for row in minutes), default=0),
            max((row["minute_last"] for row in minutes), default=0),
            min((row["daily_first"] for row in dailies), default=0),
            max((row["daily_last"] for row in dailies), default=0),
            int(self.since),                              # since_date：0 = 分钟未裁剪
            0,                                            # flags：冒烟包也置 0
            filepack.HEADER_LEN, len(cal_blob),
            filepack.HEADER_LEN + len(cal_blob), len(index_blob),
            int(data_offset), int(file_length),
            0, 0, 0,
            bytes(digest))

    def _summary(self, head: filepack.PackHeader, sha: str, built_at: int) -> dict[str, Any]:
        return {
            "path": str(self.out),
            "name": self.out.name,
            "codes": len(self.entries),
            "daily_rows": sum(row["daily_rows"] for row in self.entries),
            "minute_rows": sum(row["minute_rows"] for row in self.entries),
            "bytes": int(head.file_length),
            "latest_trade_day": int(head.latest_trade_day),
            "calendar_days": len(self.calendar),
            "first_minute_date": int(head.first_minute_date),
            "last_minute_date": int(head.last_minute_date),
            "first_daily_date": int(head.first_daily_date),
            "last_daily_date": int(head.last_daily_date),
            "since_date": int(self.since),
            "chunk_size": int(self.chunk_size),
            "index_bytes": int(head.index_length),
            "packer_version": int(filepack.PACKER_VERSION),
            "format_version": int(filepack.FORMAT_VERSION),
            "elapsed_s": time.perf_counter() - self._started,
            "built_at": int(built_at),
            "sha256": sha,
            "resumed_from": int(self.resumed_from),
            "part_bytes": int(self.data_bytes),
        }

    def _cleanup(self) -> None:
        """成功之后收拾旁路文件（`part` / `state` / 组装残留）；收拾不掉只是留垃圾，不算失败。"""
        for path in (self.part, self.state_path,
                     self.out.with_name(self.out.name + BUILD_SUFFIX)):
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:                         # noqa: BLE001 — 垃圾清不掉不改变结论
                print("（清不掉 %s：%s；不影响包本身）" % (path, exc))

    def close(self) -> None:
        """落盘并关掉数据区（不组装）。中断/异常路径也走这里，可重复调用。"""
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            handle.close()


# ---------------------------------------------------------------- 侧车：sha256 与摘要

def _sha256_hex(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(COPY_BLOCK)
            if not block:
                break
            hasher.update(block)
    return hasher.hexdigest()


def sha256_line(path: Path | str, digest: str | None = None) -> str:
    """`sha256sum` 兼容的一行：`摘要 + 两个空格 + 文件名`（`sha256sum -c` 认这一种）。"""
    target = Path(path)
    return "%s  %s\n" % ((digest or _sha256_hex(target)).lower(), target.name)


def _span_text(first: int, last: int) -> str:
    if not first or not last:
        return "（没有数据）"
    return "%s .. %s" % (_date_text(first), _date_text(last))


def summary_text(summary: dict[str, Any]) -> str:
    """中文摘要（`<out>.txt` 与命令行报的是同一份，免得两处数字打架）。"""
    since = int(summary.get("since_date") or 0)
    megabytes = summary["bytes"] / (1024 * 1024)
    elapsed = float(summary.get("elapsed_s") or 0.0)
    resumed = int(summary.get("resumed_from") or 0)
    lines = [
        "- 数据包 ------------------------------------------------",
        "文件          %s" % summary["path"],
        "票数          %d" % summary["codes"],
        "覆盖区间      分钟 %s；日线 %s"
        % (_span_text(summary["first_minute_date"], summary["last_minute_date"]),
           _span_text(summary["first_daily_date"], summary["last_daily_date"])),
        "字节数        %s B（%.1f MB）" % (f"{summary['bytes']:,}", megabytes),
        "耗时          %.1f s%s" % (elapsed,
                                    "（续写：从第 %d 票接上）" % resumed if resumed else ""),
        "打包器版本    %d（格式版本 %d）" % (summary["packer_version"], summary["format_version"]),
        "chunk 大小    %d 根（只在日边界切）" % summary["chunk_size"],
        "since         %s" % ("全量（分钟未裁剪）" if not since
                              else "%s 起（只裁分钟）" % _date_text(since)),
        "行数          日线 %s 根 / 5 分钟 %s 根"
        % (f"{summary['daily_rows']:,}", f"{summary['minute_rows']:,}"),
        "索引          %s B 压后（%d 条 × %d B 未压）"
        % (f"{summary['index_bytes']:,}", summary["codes"], filepack.INDEX_REC),
        "最新交易日    %s" % _date_text(summary["latest_trade_day"]),
        "生成时间      %s" % time.strftime("%Y-%m-%d %H:%M:%S",
                                        time.localtime(summary["built_at"])),
        "sha256        %s" % summary["sha256"],
        "--------------------------------------------------------",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 一次打一个包

def build_pack(lib: Any, codes: Iterable[str], out: Path | str, *,
               chunk_size: int = filepack.CHUNK_SIZE, latest_trade_day: int | None = None,
               since: Any = None, resume: bool = False, checkpoint: int = CHECKPOINT,
               on_progress: Callable[[int, int, str, dict[str, Any]], None] | None = None,
               ) -> dict[str, Any]:
    """把 `codes` 这几只票打成 `out` 这个包（流式；返回摘要字典）。

    `lib` 是鸭子类型的资源库（`ResourceLibrary` 或测试替身）：只用
    `path / stocks / calendar_values / daily_bars / minute_bars / minute_ranges /
    daily_ranges / trade_day_last` 八个口。
    """
    writer = PackWriter(lib, codes, out, chunk_size=chunk_size, since=since, resume=resume,
                        checkpoint=checkpoint, latest_trade_day=latest_trade_day,
                        on_progress=on_progress)
    writer.start()
    try:
        for code in writer.pending():
            writer.add(code)
        return writer.finish()
    finally:
        writer.close()


# ---------------------------------------------------------------- `--check`

def read_region(path: Path, offset: int, length: int) -> bytes:
    """读包的 `[offset, offset + length)`（整块；调用方已经按索引判过范围）。"""
    with open(path, "rb", buffering=0) as handle:
        handle.seek(int(offset))
        data = handle.read(int(length))
    if len(data) != int(length):
        raise PackFailed("读块读短了：%s 要 %d B，读到 %d B（offset=%d）"
                         % (path, int(length), len(data), int(offset)))
    return data


def block_crc32(path: Path, offset: int, length: int) -> int:
    """流式算一块的 CRC32（`adr/0017` §1.2：索引里那一个覆盖块头 + 全部 chunk）。

    不把整块读进内存：全量包的分钟块单块可以到几十 MB，7,616 块一起读就是 7 GB。
    """
    crc = 0
    remaining = int(length)
    with open(path, "rb") as handle:
        handle.seek(int(offset))
        while remaining > 0:
            chunk = handle.read(min(COPY_BLOCK, remaining))
            if not chunk:
                raise PackFailed("读块读短了：%s 还差 %d B（offset=%d）"
                                 % (path, remaining, int(offset)))
            crc = zlib.crc32(chunk, crc)
            remaining -= len(chunk)
    return crc & 0xFFFFFFFF


def scan_blocks(out: Path, header: filepack.PackHeader,
                entries: Sequence[Any]) -> dict[str, Any]:
    """逐块 CRC32 + 索引区间连续性：**数据区必须正好被索引里的块盖满**。

    三件事（票 11 的「--check 全绿 = 整文件 sha256 + 逐块 CRC + 索引范围」）：

    1. 每个非空块的 CRC32 == 索引里记的那一个（`PackEntry.daily_crc32` /
       `minute_crc32`；读侧 `FilePack._block()` 用的就是同一条判据）；
    2. 块的 `[offset, offset+length)` 首尾相接、从 `data_offset` 一直盖到 `file_length`
       —— 留洞会让「索引范围合法」变成一句空话（洞里的字节谁都不认，也没人校验）；
    3. 空块（`length == 0`）的偏移必须是 0（`_absolute()` 的约定）。

    返回的 `bad` 只留前 10 条（真坏了的话，报告里不需要 7,616 行同样的错）。
    """
    blocks = bad = 0
    checked = 0
    gaps: list[str] = []
    cursor = int(header.data_offset)
    for entry in entries:
        for what, offset, length, crc in (
                ("日线块", int(entry.daily_offset), int(entry.daily_length),
                 int(entry.daily_crc32)),
                ("5 分钟块", int(entry.minute_offset), int(entry.minute_length),
                 int(entry.minute_crc32))):
            if not length:
                if offset:
                    bad += 1
                    if len(gaps) < 10:
                        gaps.append("%s 的%s空块却带偏移 %d" % (entry.code, what, offset))
                continue
            if offset != cursor and len(gaps) < 10:
                gaps.append("%s 的%s从 %d 起，上一块停在 %d（%s %d B）"
                            % (entry.code, what, offset, cursor,
                               "重叠" if offset < cursor else "留洞", abs(offset - cursor)))
            cursor = offset + length
            got = block_crc32(out, offset, length)
            blocks += 1
            checked += length
            if got != crc:
                bad += 1
                if len(gaps) < 10:
                    gaps.append("%s 的%s CRC32 不符：索引 %#010x，实际 %#010x（offset=%d）"
                                % (entry.code, what, crc, got, offset))
    tail_ok = cursor == int(header.file_length)
    return {"blocks": blocks, "bytes": checked, "bad": bad,
            "contiguous": not gaps and tail_ok,
            "problems": gaps,
            "data_span": [int(header.data_offset), cursor],
            "tail_ok": tail_ok}


def check_pack(out: Path, *, blocks: bool = True) -> int:
    """只校验不写：文件头 / 索引范围 / 整文件 sha256 / 逐块 CRC / `.sha256`（0 一致 / 1 不一致）。

    `blocks=False`（`--quick`）只做前三件与侧车：那是「包还能不能打开」的判据，
    全量包约 1 s；逐块 CRC 要把整个数据区读一遍（7.5 GB 约 20–40 s），但它是
    「索引说这块是哪块」的唯一证据 —— 发版验收走缺省的深检。
    """
    if not out.is_file():
        print("没有可比对的包：%s" % out)
        return EXIT_CHECK
    try:
        header = filepack.read_header(out)
        entries = filepack.read_index(out, header)
    except KernelError as exc:
        print("包读不回来：%s %s" % (getattr(exc, "code", "?"), getattr(exc, "text", exc)))
        return EXIT_CHECK
    size = out.stat().st_size
    length_ok = size == header.file_length
    real = filepack.file_digest(out)
    digest_ok = real == header.file_digest
    sha = _sha256_hex(out)
    side = out.with_name(out.name + ".sha256")
    claimed: str | None = None
    if side.is_file():
        try:
            claimed = side.read_text(encoding="utf-8").split()[0].strip().lower()
        except (OSError, IndexError):
            claimed = None
    side_ok = claimed == sha
    scan: dict[str, Any] | None = None
    if blocks:
        try:
            scan = scan_blocks(out, header, entries)
        except (OSError, PackFailed) as exc:
            print("逐块校验读不动：%s" % exc)
            scan = {"blocks": 0, "bytes": 0, "bad": 1, "contiguous": False,
                    "problems": [str(exc)], "data_span": [0, 0], "tail_ok": False}
    print("- 数据包校验 --------------------------------------------")
    print("文件        %s" % out)
    print("票数        %d" % len(entries))
    print("字节        %s B（文件头 %s）" % (f"{size:,}", f"{header.file_length:,}"))
    print("覆盖        分钟 %s；日线 %s"
          % (_span_text(header.first_minute_date, header.last_minute_date),
             _span_text(header.first_daily_date, header.last_daily_date)))
    if scan is not None:
        megabytes = scan["bytes"] / (1024 * 1024)
        print("逐块 CRC    %s 块 / %.1f MB：%s"
              % (f"{scan['blocks']:,}", megabytes,
                 "全对" if not scan["bad"] else "%d 块不符" % scan["bad"]))
        first, last = scan["data_span"]
        print("索引范围    数据区 [%s, %s) %s"
              % (f"{first:,}", f"{last:,}",
                 "被索引正好盖满（无洞 / 无重叠）" if scan["contiguous"]
                 else "不连续 / 没盖到文件尾"))
        for line in scan["problems"]:
            print("            %s" % line)
    else:
        print("逐块 CRC    跳过（--quick）")
    print("file_digest %s（%s）" % (real.hex(), "与文件头一致" if digest_ok else "与文件头不符"))
    print("sha256      %s（%s）" % (sha, "与 .sha256 一致" if side_ok
                                   else "没有 .sha256" if claimed is None else "与 .sha256 不符"))
    if not length_ok:
        print("长度        盘上 %d B 与文件头的 file_length 不符" % size)
    print("--------------------------------------------------------")
    ok = digest_ok and side_ok and length_ok
    if scan is not None:
        ok = ok and not scan["bad"] and scan["contiguous"]
    return EXIT_OK if ok else EXIT_CHECK


# ---------------------------------------------------------------- 命令行

def _candidates(explicit: str | None) -> list[Path]:
    """探测顺序：`--lib` → 环境变量/数据根（产品自己的四跳）→ v1 仓库（同 `pool_build.py`）。"""
    out: list[Path] = []
    if explicit:
        out.append(Path(explicit).expanduser())
    out.extend(paths.resource_lib_candidates())
    v1_root = Path(os.environ.get(V1_ROOT_ENV, "").strip() or DEFAULT_V1_ROOT)
    out.append(v1_root / "resource_lib")
    return out


def _find_lib(explicit: str | None) -> Any:
    """按候选顺序找库，判据与内核一致（目录里有 `coverage.db`）。"""
    for candidate in _candidates(explicit):
        try:
            lib = resource_mod.ResourceLibrary(candidate)
        except (OSError, ValueError, TypeError):
            continue
        if lib.ready:
            return lib
    return None


def _since_int(value: Any) -> int:
    """`--since` 的归一：`"2025-01-03"` / `"20250103"` / `20250103` / 空 → `YYYYMMDD` 整数。

    归一**只做一次**、放在 `PackWriter` 里：命令行走 `--since`、测试与别的工具直接调
    `build_pack(since=...)`，两条路都得认 `YYYY-MM-DD`（`adr/0017` §8 的写法是带横杠的）。
    以前这里是 `int(since)`，于是 `--since 2025-01-03` 在 `int()` 上炸成 ValueError —— 一条
    只在真数据上才会踩到的红（`tools/pack_build.py` 票 04 修）。
    """
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, int):
        if value < 0:
            raise PackRefused("--since 不能是负数（收到 %r）" % (value,))
        return value
    text = str(value).strip()
    if not text:
        return 0
    day = to_date(text)
    if not day:
        raise PackRefused("--since 要 YYYY-MM-DD（收到 %r" % (value,) + "）")
    return int(day)


def _parse_since(raw: str | None) -> int:
    """命令行那一层：空串 = 全量，其余交给 `_since_int`（口径只有一份）。"""
    return _since_int(raw)


def _resolve_codes(lib: Any, raw: str | None) -> list[str]:
    """`--codes` → 票的清单（升序去重）；`smoke` 是小规模池那 10 只；不给就全库。"""
    parts = _split_codes(raw)
    if len(parts) == 1 and parts[0].lower() == "smoke":
        chosen = smoke_codes_for(lib)
        if not chosen:
            raise PackRefused("小规模池里一只票都没有（cache\\smoke.json 与抽签都没给出名单）")
        return chosen
    if parts:
        return sorted({piece for piece in parts})
    codes = [str(row.get("code")) for row in (lib.stocks() or ())
             if isinstance(row, dict) and row.get("code")]
    if not codes:
        raise PackRefused("资源库的 stocks.json 里一只票都没有，没东西可打：%s"
                          % getattr(lib, "path", "?"))
    return sorted(set(codes))


def _progress(done: int, total: int, code: str, entry: dict[str, Any]) -> None:
    """命令行进度：每 100 票一行（全量约 38 行），跑起来看得见、日志不吵闹。"""
    if done % 100 and done != total:
        return
    print("  [%5d/%5d] %-10s 日线 %6d 根 / 5 分钟 %7d 根"
          % (done, total, code, entry["daily_rows"], entry["minute_rows"]), flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pack_build.py",
        description="资源库目录 → 单文件数据包 `.jjspack`（流式、可续写、落 .sha256 与中文摘要）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lib", metavar="DIR", help="资源库目录（缺省走产品四跳探测 + v1 仓库）")
    parser.add_argument("--out", metavar="FILE",
                        help=f"输出文件（缺省 {DEFAULT_DIR}\\{DEFAULT_NAME}）")
    parser.add_argument("--codes", metavar="LIST",
                        help="只打这几只票（逗号或空格分隔；写 `smoke` 打小规模池那 10 只；缺省全库）")
    parser.add_argument("--since", metavar="YYYY-MM-DD",
                        help="只打这个日期之后的分钟（日线始终全量）")
    parser.add_argument("--resume", action="store_true",
                        help="接着 `<out>.part` 写（读 `<out>.part.state.json` 跳过已完成的票）")
    parser.add_argument("--chunk-size", type=int, default=filepack.CHUNK_SIZE,
                        help=f"每 chunk 名义根数（缺省 {filepack.CHUNK_SIZE}；只在日边界切）")
    parser.add_argument("--checkpoint", type=int, default=CHECKPOINT,
                        help=f"每写完这么多票落一次 state（缺省 {CHECKPOINT}；续写最多重做这么多票）")
    parser.add_argument("--check", action="store_true",
                        help="只校验盘上的包（头 / 索引范围 / file_digest / 逐块 CRC / .sha256），"
                             "不读库不写盘")
    parser.add_argument("--quick", action="store_true",
                        help="与 --check 同用时跳过逐块 CRC（只给「包还能不能打开」的快速判据）")
    args = parser.parse_args(argv)

    out = (Path(args.out).expanduser() if args.out
           else paths.repo_root() / DEFAULT_DIR / DEFAULT_NAME)
    if args.check:
        return check_pack(out, blocks=not args.quick)

    lib = _find_lib(args.lib)
    if lib is None:
        print("找不到行情资源库（判据：目录里有 coverage.db）。试过：")
        for candidate in _candidates(args.lib):
            print("  %s" % candidate)
        print("修法：--lib 指定资源库目录，或设 JJS_RESOURCE_LIB / YF_RESOURCE_LIB。")
        return EXIT_NO_LIB

    try:
        since = _parse_since(args.since)
        codes = _resolve_codes(lib, args.codes)
    except PackRefused as exc:
        print(str(exc))
        return EXIT_NO_LIB

    print("- 打包 --------------------------------------------------")
    print("资源库      %s" % getattr(lib, "path", "?"))
    print("票          %d 只%s" % (len(codes), "（小规模池）"
                                   if args.codes and _split_codes(args.codes) == ["smoke"] else ""))
    print("落到        %s" % out)
    if args.resume:
        print("续写        读 %s" % out.with_name(out.name + STATE_SUFFIX).name)
    try:
        summary = build_pack(lib, codes, out, chunk_size=args.chunk_size, since=since,
                             resume=args.resume, checkpoint=args.checkpoint,
                             on_progress=_progress)
    except PackRefused as exc:
        print(str(exc))
        return EXIT_NO_LIB
    except PermissionError as exc:
        print("写不动 %s：%s" % (out, exc))
        print("这不是「找不到资源库」（那一条退 2）。多半是目标文件正被别的进程读着："
              "等一拍重跑，或换个 --out。")
        return EXIT_WRITE
    except (PackFailed, OSError) as exc:
        print("包没打出来：%s" % exc)
        return EXIT_WRITE
    print(summary_text(summary), end="")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())

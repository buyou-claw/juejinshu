# -*- coding: utf-8 -*-
"""打包器（`tablet-p3b` 票 02 的最小版）：资源库目录 → 单文件数据包 `.jjspack`。

格式真值在 `juejinshu/data/filepack.py` 的常量（`format.md` §1–§4）；本文件只负责
**写**，不另记一套数值。

票 02 只要能打出「少量票、`5m` + `1d`」的包，让内核用 `JJS_PACK` 指着它读出来；
`--since` / `--resume` / 摘要文件 / `.sha256` 归票 04（别在这里抢）。

```
python tools\\pack_build.py --out .tmp_pack\\smoke.jjspack --codes sh600000,sz000001
python tools\\pack_build.py                      # 全库 → .tmp_pack\\smoke.jjspack
```

两条口径写在这里，别再各自发明：

* **打的是产品读到的字节**：分钟走 `lib.minute_bars(code)`（资源库对少数票做过
  「分钟 × 日收盘/当日末根收盘」的折算，`docs/04` §10），日线走 `lib.daily_bars(code)`。
  这样包里的数与目录读法逐根相等（票 02 的核心判据）。
* **索引里的覆盖区间照抄 `coverage.db` / `daily.db`**（`minute_ranges()` /
  `daily_ranges()`），没有这两张表时才退回「按实际 bars 算」—— `minute_range()` 在
  两种实现下同值就是靠这一条。

退出码：`0` 打成 / `2` 找不到资源库或没票可打 / `3` 写不动。
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
import time
import zlib
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from juejinshu.core import paths                                     # noqa: E402
from juejinshu.data import filepack                                  # noqa: E402
from juejinshu.data import resource as resource_mod                  # noqa: E402
from juejinshu.data.pack import Bar                                  # noqa: E402

EXIT_NO_LIB = 2
EXIT_WRITE = 3

#: 缺省产物落 `<仓库>\.tmp_pack\smoke.jjspack`（`.gitignore` 覆盖 `.tmp*`）
DEFAULT_DIR = ".tmp_pack"
DEFAULT_NAME = "smoke.jjspack"


# ---------------------------------------------------------------- 编码

def _fit(text: Any, size: int) -> bytes:
    """定长 ASCII/UTF-8 字段：按**字符**边界截断（半个汉字会把整条记录读成乱码），NUL 补齐。"""
    raw = str(text if text is not None else "").encode("utf-8")
    if len(raw) > size:
        raw = raw[:size].decode("utf-8", "ignore").encode("utf-8")
    return raw.ljust(size, b"\x00")


def _chunks(bars: Sequence[Bar], chunk_size: int) -> list[list[Bar]]:
    """按 `chunk_size` 切块，**只切在日边界上**（同一交易日的根不许跨 chunk，`format.md` §4）。"""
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
    """一个 chunk 的**未压**载荷：`u32 n | n × 36 B`（`format.md` §4）。"""
    body = bytearray(struct.pack(">I", len(chunk)))
    for bar in chunk:
        body += filepack.RECORD_STRUCT.pack(
            int(bar.date), int(bar.time),
            float(bar.open), float(bar.high), float(bar.low),
            float(bar.close), float(bar.volume), float(bar.pre_close),
            int(bar.trading_days))
    return bytes(body)


def _pack_block(bars: Sequence[Bar], chunk_size: int) -> bytes:
    """一块 = 块头（不压）+ 若干独立 zlib 流；没有数据就是 `b""`（索引里长度 0）。"""
    rows = len(bars)
    if not rows:
        return b""
    chunks = _chunks(bars, chunk_size)
    frames = bytearray()
    payload = bytearray()
    for chunk in chunks:
        raw = _pack_chunk(chunk)
        blob = zlib.compress(raw, 6)
        frames += filepack.CHUNK_FRAME_STRUCT.pack(int(chunk[0].date), len(blob), len(raw))
        payload += blob
    head = filepack.BLOCK_HEAD_STRUCT.pack(len(chunks), max(1, int(chunk_size)))
    return head + bytes(frames) + bytes(payload)


def _pack_calendar(days: Iterable[int]) -> bytes:
    """`zlib.compress(u32 n | n × u32 date)`（`format.md` §2）。"""
    flat = [int(day) for day in days]
    payload = struct.pack(">I", len(flat)) + b"".join(struct.pack(">I", day) for day in flat)
    return zlib.compress(payload, 6)


def _pack_index(entries: Sequence[dict[str, Any]]) -> bytes:
    """`zlib.compress(u32 n | n × 112 B)`（`format.md` §3）；记录按 `code` 升序。"""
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
            int(row["daily_offset"]), int(row["daily_length"]), int(row["daily_chunks"]),
            int(row["minute_offset"]), int(row["minute_length"]), int(row["minute_chunks"]),
            0, 0)
    return zlib.compress(bytes(body), 6)


# ---------------------------------------------------------------- 取数

def _spans(getter: Callable[[], dict[str, tuple[int, int]]] | Any) -> dict[str, tuple[int, int]]:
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
    """出道与 `pool.latest_trade_day()` 同口径：日历末日 与 `trade_day` 末日**取大者**。"""
    days: list[int] = []
    try:
        values = list(lib.calendar_values() or ())
    except Exception:                                    # noqa: BLE001
        values = []
    if values:
        try:
            days.append(int(values[-1]))
        except (TypeError, ValueError):
            pass
    getter = getattr(lib, "trade_day_last", None)
    if callable(getter):
        try:
            got = getter()
        except Exception:                                # noqa: BLE001
            got = None
        if got is not None:
            try:
                days.append(int(got))
            except (TypeError, ValueError):
                pass
    return max(days) if days else 0


def _span_of(bars: Sequence[Bar]) -> tuple[int, int]:
    return (int(bars[0].date), int(bars[-1].date)) if bars else (0, 0)


def _ordered(bars: Iterable[Any]) -> list[Bar]:
    """按 `(date, time)` 升序（记录必须有序，否则二分失效）。"""
    rows = sorted(bars, key=lambda bar: (int(bar.date), int(bar.time)))
    return [bar if isinstance(bar, Bar) else Bar(*bar) for bar in rows]


# ---------------------------------------------------------------- 打包

def build_pack(lib: Any, codes: Iterable[str], out: Path | str,
               *, chunk_size: int = filepack.CHUNK_SIZE,
               latest_trade_day: int | None = None) -> dict[str, Any]:
    """把 `codes` 这几只票打成 `out` 这个包；返回一段可打印的摘要（不含 sha256，票 04 再补）。

    `lib` 是鸭子类型的资源库（`ResourceLibrary` 或测试替身）：只用
    `stocks / calendar_values / daily_bars / minute_bars / minute_ranges / daily_ranges /
    trade_day_last` 七个方法。
    """
    target = Path(out)
    wanted = sorted({str(code) for code in codes if str(code)})
    if not wanted:
        raise ValueError("build_pack 至少要一只票（--codes 给了空名单）")
    known = {str(row.get("code")): row for row in (lib.stocks() or ())
             if isinstance(row, dict) and row.get("code")}
    minute_spans = _spans(getattr(lib, "minute_ranges", None))
    daily_spans = _spans(getattr(lib, "daily_ranges", None))
    latest = int(latest_trade_day) if latest_trade_day else _latest_trade_day(lib)
    try:
        calendar = sorted({int(day) for day in (lib.calendar_values() or ())})
    except Exception:                                    # noqa: BLE001
        calendar = []

    bodies: list[dict[str, Any]] = []
    for code in wanted:
        row = known.get(code) or {}
        daily = _ordered(lib.daily_bars(code) or ())
        minute = _ordered(lib.minute_bars(code) or ())
        bodies.append({
            "code": code,
            "name": str(row.get("name") or code),
            "market": str(row.get("market") or (code[:2] if code[:2].isalpha() else "")),
            "daily": daily,
            "minute": minute,
            "daily_block": _pack_block(daily, chunk_size),
            "minute_block": _pack_block(minute, chunk_size),
            "daily_span": daily_spans.get(code) or _span_of(daily),
            "minute_span": minute_spans.get(code) or _span_of(minute),
        })

    calendar_blob = _pack_calendar(calendar)
    index_offset = filepack.HEADER_LEN + len(calendar_blob)
    # 索引里带数据块偏移，而 `data_offset` 又取决于压后索引的长度 —— 迭代到长度收敛
    # （实测两轮；收敛不了就是打包器自己的 bug，直接炸，不写出一个偏移错位的包）。
    index_blob = b""
    entries: list[dict[str, Any]] = []
    data_offset = index_offset
    for _attempt in range(8):
        data_offset = index_offset + len(index_blob)
        cursor = data_offset
        entries = []
        for body in bodies:
            daily_block, minute_block = body["daily_block"], body["minute_block"]
            daily_offset = cursor if daily_block else 0
            cursor += len(daily_block)
            minute_offset = cursor if minute_block else 0
            cursor += len(minute_block)
            minute_first, minute_last = body["minute_span"] if body["minute"] else (0, 0)
            daily_first, daily_last = body["daily_span"] if body["daily"] else (0, 0)
            entries.append({
                "code": body["code"], "name": body["name"], "market": body["market"],
                "minute_first": minute_first, "minute_last": minute_last,
                "minute_complete": int(bool(minute_last) and minute_last >= latest),
                "daily_first": daily_first, "daily_last": daily_last,
                "minute_rows": len(body["minute"]), "daily_rows": len(body["daily"]),
                "daily_crc32": zlib.crc32(daily_block) & 0xFFFFFFFF,
                "minute_crc32": zlib.crc32(minute_block) & 0xFFFFFFFF,
                "daily_offset": daily_offset, "daily_length": len(daily_block),
                "daily_chunks": _chunk_count(daily_block),
                "minute_offset": minute_offset, "minute_length": len(minute_block),
                "minute_chunks": _chunk_count(minute_block),
            })
        candidate = _pack_index(entries)
        if len(candidate) == len(index_blob):
            index_blob = candidate
            break
        index_blob = candidate
    else:                                                # pragma: no cover - 结构上不会发生
        raise RuntimeError("证券索引的压缩长度不收敛：装包失败，没有写出文件")

    file_length = data_offset + sum(len(body["daily_block"]) + len(body["minute_block"])
                                    for body in bodies)
    minute_rows = [bar.date for body in bodies for bar in body["minute"]]
    daily_rows = [bar.date for body in bodies for bar in body["daily"]]
    header = filepack.HEADER_STRUCT.pack(
        filepack.MAGIC, filepack.FORMAT_VERSION, filepack.PACKER_VERSION,
        int(time.time()), len(entries), latest,
        min(minute_rows) if minute_rows else 0,
        max(minute_rows) if minute_rows else 0,
        min(daily_rows) if daily_rows else 0,
        max(daily_rows) if daily_rows else 0,
        0,                                               # since_date：全量（票 04 才裁）
        0,                                               # flags：冒烟包也置 0
        filepack.HEADER_LEN, len(calendar_blob),
        index_offset, len(index_blob),
        data_offset, file_length,
        0, 0, 0,
        bytes(filepack.DIGEST_LEN))                       # file_digest 先按 32 个 0x00 参与
    payload = header[:128] + bytes(filepack.DIGEST_LEN) + header[160:]
    payload += calendar_blob + index_blob
    for body in bodies:
        payload += body["daily_block"] + body["minute_block"]
    payload = header[:128] + hashlib.sha256(payload).digest() + payload[160:]
    if len(payload) != file_length:                       # 布局与文件头对不上就别落盘
        raise RuntimeError(f"装包布局错位：文件头说 {file_length} B，实际 {len(payload)} B")

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.write_bytes(payload)
    except OSError as exc:
        raise RuntimeError(f"写不动 {target}：{exc}") from None
    check = filepack.read_header(target)                  # 产物必须能被读回来（同一份格式）
    if check.file_length != len(payload):                 # pragma: no cover - 防御
        raise RuntimeError(f"{target} 写出去后读回来对不上：{check.file_length} != {len(payload)}")
    return {
        "path": str(target),
        "codes": len(entries),
        "daily_rows": sum(entry["daily_rows"] for entry in entries),
        "minute_rows": sum(entry["minute_rows"] for entry in entries),
        "bytes": len(payload),
        "latest_trade_day": latest,
        "calendar_days": len(calendar),
    }


def _chunk_count(block: bytes) -> int:
    """块头里记的 chunk 数（空块 = 0）。"""
    if not block:
        return 0
    return int(filepack.BLOCK_HEAD_STRUCT.unpack_from(block, 0)[0])


def _split_codes(raw: str | None) -> list[str]:
    """`--codes` 的三种写法都认：逗号、空格、都带。"""
    if not raw:
        return []
    return [piece.strip() for piece in str(raw).replace(",", " ").split() if piece.strip()]


# ---------------------------------------------------------------- 命令行

def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")            # T1：控制台是 GBK

    parser = argparse.ArgumentParser(
        prog="pack_build.py",
        description="资源库目录 → 单文件数据包（票 02 的最小版：少量票、5m + 1d）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lib", metavar="DIR", help="资源库目录（缺省走产品四跳探测）")
    parser.add_argument("--out", metavar="FILE",
                        help=f"输出文件（缺省 {DEFAULT_DIR}\\{DEFAULT_NAME}）")
    parser.add_argument("--codes", metavar="LIST",
                        help="只打这几只票（逗号或空格分隔；缺省全库）")
    parser.add_argument("--chunk-size", type=int, default=filepack.CHUNK_SIZE,
                        help=f"每 chunk 名义根数（缺省 {filepack.CHUNK_SIZE}）")
    args = parser.parse_args(argv)

    if args.lib:
        lib = resource_mod.ResourceLibrary.find(args.lib)
    else:
        lib = resource_mod.find_resource_lib()
    if lib is None:
        print("找不到行情资源库：%s（判据：目录里有 coverage.db）"
              % (args.lib or "YF_RESOURCE_LIB / JJS_RESOURCE_LIB / <数据根>\\resource_lib"))
        return EXIT_NO_LIB

    out = Path(args.out) if args.out else paths.repo_root() / DEFAULT_DIR / DEFAULT_NAME
    codes = _split_codes(args.codes)
    if not codes:
        codes = [str(row.get("code")) for row in lib.stocks() if row.get("code")]
    if not codes:
        print("资源库的 stocks.json 里一只票都没有，没东西可打：%s" % lib.path)
        return EXIT_NO_LIB

    started = time.perf_counter()
    try:
        summary = build_pack(lib, codes, out, chunk_size=args.chunk_size)
    except RuntimeError as exc:
        print(str(exc))
        return EXIT_WRITE
    elapsed = time.perf_counter() - started
    print("- 数据包 ------------------------------------------------")
    print("资源库      %s" % lib.path)
    print("落到        %s" % summary["path"])
    print("票数        %d" % summary["codes"])
    print("日线/分钟   %d 根 / %d 根" % (summary["daily_rows"], summary["minute_rows"]))
    print("覆盖        %d 交易日（最新 %s）"
          % (summary["calendar_days"], summary["latest_trade_day"]))
    print("体积        %.1f MB（%d 字节）" % (summary["bytes"] / (1024 * 1024), summary["bytes"]))
    print("耗时        %.1f s" % elapsed)
    print("--------------------------------------------------------")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

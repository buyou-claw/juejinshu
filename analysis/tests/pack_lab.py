# -*- coding: utf-8 -*-
"""合成原版包夹具（票 02）：在 `tmp_path` 里造 `.idx`/`.dat`，不碰 14.5 GB 真包。

为什么要自己写包：票 02 的主证据是「中断后重跑 == 一次跑完」，那要能在几秒内造出
「源包 + 空库 / 坏库」的现场。真包在这台机器上是 14.51 GB、84 对文件，跑一轮 40 分钟，
既不能进 git 也不能进用例。

夹具的形状（够覆盖票面三类场景）：

| 包 | 魔数 | 日期 | 有谁 |
|---|---|---|---|
| `fv2000` | `YINF5\\0`（整年） | 20000104…20000110，5 天 | `sh600000` / `sh600601` / 裸号 `1`（= 平安银行，收 10 元档） |
| `fvn2001` | `YFINXS`（月包） | 20010102…20010108，5 天 | `sh600000` / 裸号 `1`（= **上证指数**，收 3000 点） |
| `fv2002` | `YINF5\\0` | 20020104…20020110，5 天 | `sh600000` / `sh600601` / 裸号 `1`（= 平安银行） |

于是三只票各是一种场景：`sh600000` 三段都全、`sh600601` **只有 2000 与 2002 两个包**
（票面的「只有部分月份」）、裸号 `1` **按包分别归属两个市场**（BRIEF §2.2 的
「同号不同市」）。每个包里每天的根数在 48 / 24 之间交替 —— 「每日根数」这条判据才不会
被「每天都满格」掩盖。
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import struct
from pathlib import Path

#: 一天 5 分钟满格根数（与 `docs/04` §10 同口径）
FULL_DAY_BARS = 48
#: 让「每日根数」不均匀：偶数天 48 根、奇数天 24 根
DAY_BARS = (FULL_DAY_BARS, 24)

#: 三个包的日期（每个包 5 个交易日）
PACK_DAYS = {
    "fv2000": (20000104, 20000105, 20000106, 20000107, 20000110),
    "fvn2001": (20010102, 20010103, 20010104, 20010105, 20010108),
    "fv2002": (20020104, 20020107, 20020108, 20020109, 20020110),
}
PACK_MAGIC = {
    "fv2000": b"YINF5\x00",
    "fvn2001": b"YFINXS",
    "fv2002": b"YINF5\x00",
}
#: 每个包里有谁：`{裸号: 基准价}`。裸号 `1` 在 2001 那个包里是指数（价高、量大）
PACK_KEYS = {
    "fv2000": {600000: 20.0, 600601: 8.0, 1: 10.0},
    "fvn2001": {600000: 21.0, 1: 3000.0},
    "fv2002": {600000: 22.0, 600601: 9.0, 1: 12.0},
}
#: 证券表（真包里 `000001` 是唯一一个同号不同市的号）
STOCKTABLE = (
    ",\n"
    "sh000001,上证指数\n"
    "sz000001,平安银行\n"
    "sh600000,浦发银行\n"
    "sh600601,方正科技\n"
)

#: 期望值（由上面的夹具直接写死，**不由被测代码算**）
EXPECT = {
    "sh600000": {"packs": 3, "days": 15},
    "sh600601": {"packs": 2, "days": 10},
    "sz000001": {"packs": 2, "days": 10},
    "sh000001": {"packs": 1, "days": 5},
}


def bar_times(count: int = FULL_DAY_BARS) -> tuple[int, ...]:
    """一个交易日的 `count` 个 5 分钟时刻（`HHMM`，区间终点：09:35…11:30 / 13:05…15:00）。"""
    out: list[int] = []
    for start, end in ((9 * 60 + 35, 11 * 60 + 30), (13 * 60 + 5, 15 * 60)):
        minute = start
        while minute <= end:
            out.append((minute // 60) * 100 + minute % 60)
            minute += 5
    return tuple(out[:count])


def day_bars(base: float, day_index: int, count: int) -> list[tuple[int, float, float,
                                                                    float, float, int]]:
    """一天的 5 分钟根：`(HHMM, o, h, l, c, v)`，价随天与根缓慢变化（确定性）。

    `v` 是**整数手数**：原版 `.dat` 里 volume 是 `u32`（`<H4fI`），夹具照它写。
    """
    rows = []
    for i, moment in enumerate(bar_times(count)):
        o = base + 0.1 * day_index + 0.01 * i
        rows.append((moment, o, o + 0.2, o - 0.1, o + 0.05,
                     1000 + 10 * day_index + i))
    return rows


def _pack_layout(blocks: dict[int, dict[int, list]], magic: bytes) -> tuple[bytes, bytes]:
    """把 `{裸号: {日期: [根…]}}` 排成 `.idx` 与 `.dat` 的字节。

    `.idx` = 34 B 头 + n×11 B 目录 + 每票的第 2 段（`n_days × 10 B`）；
    `.dat` = 22 B/根，按**票、日期**顺序连续摆，偏移写进第 2 段。
    """
    keys = sorted(blocks)
    dates = [day for key in keys for day in sorted(blocks[key])]
    if not dates:
        raise ValueError("一个包至少要有一天")
    sections: list[bytes] = []
    payload = bytearray()
    for key in keys:
        entries = bytearray()
        for day in sorted(blocks[key]):
            rows = blocks[key][day]
            # `dat_off` 是**整个 .dat 里的绝对偏移**（不是每票相对），所以用已写长度
            entries += struct.pack("<IIH", day, len(payload), len(rows))
            for moment, o, h, l, c, v in rows:
                marker = (moment // 100) << 8 | (moment % 100)
                payload += struct.pack("<H4fI", marker, o, h, l, c, v)
        sections.append(bytes(entries))
    cursor = 34 + len(keys) * 11
    offsets = []
    for section in sections:
        offsets.append((cursor, len(section)))
        cursor += len(section)
    header = magic + struct.pack("<7I", min(dates), max(dates), len(keys), 1, 1, 1, 1)
    directory = b"".join(struct.pack("<IBIH", key, 0, offset, length)
                         for key, (offset, length) in zip(keys, offsets))
    return header + directory + b"".join(sections), bytes(payload)


def write_pack(min5: Path, name: str, blocks: dict[int, dict[int, list]]) -> None:
    """写一对 `<name>.idx` + `<name>.dat`。"""
    min5.mkdir(parents=True, exist_ok=True)
    index, data = _pack_layout(blocks, PACK_MAGIC[name])
    (min5 / f"{name}.idx").write_bytes(index)
    (min5 / f"{name}.dat").write_bytes(data)


def build_packs(tmp_path: Path) -> Path:
    """造好 `<tmp>/packs/stockdata/{min5,stocktable.txt}`，返回包根目录。"""
    root = tmp_path / "packs"
    min5 = root / "stockdata" / "min5"
    for name, days in PACK_DAYS.items():
        blocks: dict[int, dict[int, list]] = {}
        for key, base in PACK_KEYS[name].items():
            blocks[key] = {day: day_bars(base, index, DAY_BARS[index % len(DAY_BARS)])
                           for index, day in enumerate(days)}
        write_pack(min5, name, blocks)
    (root / "stockdata" / "stocktable.txt").write_text(STOCKTABLE, encoding="gbk")
    return root


def empty_lib(tmp_path: Path) -> Path:
    """一个空资源库目录（只有目录本身，没有任何产物）。"""
    lib = Path(tmp_path) / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    return lib


def snapshot(root: Path, *, skip_wal: bool = True) -> dict[str, tuple[int, int, str]]:
    """`{相对路径: (字节数, mtime_ns, sha256)}` —— 同一个库「连跑两次」比这一张表。"""
    out: dict[str, tuple[int, int, str]] = {}
    for path in sorted(Path(root).rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if skip_wal and (rel.endswith("-wal") or rel.endswith("-shm")):
            continue
        stat = path.stat()
        out[rel] = (stat.st_size, stat.st_mtime_ns,
                    hashlib.sha256(path.read_bytes()).hexdigest())
    return out


def artifact_snapshot(root: Path) -> dict[str, tuple[int, str]]:
    """逐字节比对的产物：`bars/`、`daily/`、账本（`{路径: (字节数, sha256)}`）。

    跨两个库对照时不能带 mtime（两次跑的时刻本来就不同），也**不含 `meta.json`** ——
    它里面有一个「这次跑出来的时间戳」（`built_at`），比字节会把「换了一秒」当成差异；
    它的**计数**另用 `meta_counts()` 比（票面要的就是计数相等）。
    """
    return {name: (size, digest) for name, (size, _mtime, digest) in snapshot(root).items()
            if name.startswith(("bars/", "daily/")) or name == "rebuild-ledger.jsonl"}


def meta_counts(lib: Path) -> dict:
    """`meta.json` 里**会随内容变**的那些计数（`built_at` 不算）。"""
    import json
    try:
        meta = json.loads((Path(lib) / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    daily = meta.get("daily") or {}
    return {
        "codes": meta.get("codes"),
        "total_bars": meta.get("total_bars"),
        "zip_bytes": meta.get("zip_bytes"),
        "trade_days": meta.get("trade_days"),
        "covered_from": meta.get("covered_from"),
        "covered_to": meta.get("covered_to"),
        "daily_codes": daily.get("codes"),
        "daily_total_bars": daily.get("total_bars"),
        "daily_zip_bytes": daily.get("zip_bytes"),
    }


def table_rows(db_path: Path, sql: str) -> list[tuple]:
    """把一条查询的结果取成可比较的行列表（库不在 → 空）。"""
    if not Path(db_path).exists():
        return []
    conn = sqlite3.connect(str(db_path))
    try:
        return [tuple(row) for row in conn.execute(sql)]
    finally:
        conn.close()


def index_digest(lib: Path) -> dict[str, list[tuple]]:
    """两张索引表 + `trade_day` + `daily_range` 的行集合（按 (code,date) 排序）。"""
    path = Path(lib)
    return {
        "minute_range": table_rows(path / "coverage.db",
                                   "SELECT code, first, last, days, bars FROM minute_range "
                                   "ORDER BY code"),
        "minute_day": table_rows(path / "coverage.db",
                                 "SELECT code, date, bars FROM minute_day ORDER BY code, date"),
        "trade_day": table_rows(path / "coverage.db",
                                "SELECT date, prev FROM trade_day ORDER BY date"),
        "daily_range": table_rows(path / "daily.db",
                                  "SELECT code, first, last, bars FROM daily_range ORDER BY code"),
    }


def lib_file(lib: Path, kind: str, code: str) -> Path:
    return Path(lib) / kind / f"{code}.bin.z"


def decompress(path: Path) -> bytes:
    import zlib
    return zlib.decompress(Path(path).read_bytes())


def payload_rows(payload: bytes) -> list[tuple]:
    """未压缩载荷 → `[(date, time, o, h, l, c, v)]`（测试自己解，不借被测代码）。"""
    magic, version, flags, n = payload[:4], *struct.unpack_from("<HHI", payload, 4)
    assert magic == b"YF5M" and version == 1, (magic, version)
    index_off = 12
    data_off = index_off + n * 12
    rows = []
    for i in range(n):
        date, moment, offset = struct.unpack_from("<III", payload, index_off + i * 12)
        o, h, l, c, v = struct.unpack_from("<5f", payload, data_off + offset)
        rows.append((date, moment, o, h, l, c, v))
    return rows


def payload_ext(payload: bytes) -> list[tuple]:
    """日线载荷的扩展列 `[(turnover, vol_ratio, pre_close, float_share)]`。"""
    _magic = payload[:4]
    version, flags, n = struct.unpack_from("<HHI", payload, 4)
    assert flags == 1, "日线应该是 flags=1（带扩展列）"
    ext_off = 12 + n * 12 + n * 20
    return [struct.unpack_from("<4f", payload, ext_off + i * 16) for i in range(n)]

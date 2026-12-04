# -*- coding: utf-8 -*-
r"""包内就是复权价：抽样逐根对「包内读取 vs 库内读取」，并在包上重扫一遍 21% 断言。

两件事（票 11 的判据）
----------------------
1. **`--sample N`（缺省 200）**：从包里抽 N 只票，把 `FilePack.bars(code, "1d"|"5m")` 与
   `ResourceLibrary.daily_bars/minute_bars(code)` **逐根比**。库那一侧是票 05 的复权取数口，
   包那一侧是票 11 打进去的字节 —— 两边相等，才说明「包里落的确实是复权价」。
   相等按 **f32 投影**比：包里每根是 36 B（6 个 `>f`，`adr/0017` §1.2），拿库里的 double 去要求
   位级相等是在断言格式没承诺过的精度（与 `analysis/tests/test_pack_build.py::_rows` 同一口径）。
2. **`--scan`**：在**包**上重跑票 05 的断言 —— 5 分钟折叠成日 K、只比相邻交易日（包的日历下标差 = 1），
   **相邻交易日且当日因子变化 ⇒ |收益| > 21% 的根 = 0**。因子变化按库的 `adjust/factors.json` 判
   （包不带因子表：`adr/0023`「因子表不塞进包」），价格序列则**完全从包里读**。

   宇宙与折叠照 `tools/scan_adjust.py`（主板 ∩ 非指数 ∩ `pool.is_stock`；`daily_edges` 同一条
   「当日末根 close」），因子向量化函数直接 import 它那一份（`_factors_np`）——口径只写一次。

为什么单独一个文件
------------------
`scan_adjust.py` 读的是资源库目录（`bars/*.bin.z`），本文件读的是单文件包（块 + chunk 帧），
两者的读法没有一行相同；共用的是判据与因子函数，不是读盘路径。`juejinshu/data/**` 一个字节不动。

用法
----
```
python tools\pack_probe.py --pack <包>.jjspack                 # 抽样 200 + 全包扫描
python tools\pack_probe.py --pack <包>.jjspack --sample 50 --scan
python tools\pack_probe.py --pack <包>.jjspack --sample-only
python tools\pack_probe.py --pack <包>.jjspack --scan --report analysis\reports\pack-probe.json
```

退出码：`0` 全绿 / `1` 有红（抽样不等、或「相邻交易日且因子变化」> 0）/ `2` 用法或环境
（包不在、没有因子表、numpy 没装）。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import struct
import sys
import time
import zlib
from pathlib import Path
from typing import Any, Iterable, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
for _path in (_REPO, _HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import numpy as np                                        # noqa: E402

try:                                                      # 包内 import（pytest 里 `from tools import …`）
    from . import pack_build as pb                        # noqa: E402
    from .scan_adjust import KIND_ADJACENT, KIND_FACTOR, KIND_SUSPENDED, SURGE_THRESHOLD, _factors_np
    from .scan_lib import looks_like_index                # noqa: E402
except ImportError:                                       # 直接当脚本跑
    import pack_build as pb                               # noqa: E402
    from scan_adjust import (KIND_ADJACENT, KIND_FACTOR,  # noqa: E402
                             KIND_SUSPENDED, SURGE_THRESHOLD, _factors_np)
    from scan_lib import looks_like_index                 # noqa: E402

from juejinshu.core import paths                          # noqa: E402
from juejinshu.data import filepack                       # noqa: E402
from juejinshu.data import resource as resource_mod       # noqa: E402
from juejinshu.data import rights as rt                   # noqa: E402
from juejinshu.domain import pool as pool_mod             # noqa: E402
from juejinshu.domain import trading                      # noqa: E402

EXIT_OK = 0
EXIT_RED = 1
EXIT_USAGE = 2

#: 报告里最多塞多少条残差（与 `scan_adjust.ROWS_CAP` 同一条理由）
ROWS_CAP = 2000
#: 包里一根记录的 numpy 视图（`>II6fI`，36 B；`adr/0017` §1.2）
REC_DTYPE = np.dtype([("date", ">u4"), ("time", ">u4"), ("open", ">f4"), ("high", ">f4"),
                      ("low", ">f4"), ("close", ">f4"), ("volume", ">f4"),
                      ("pre_close", ">f4"), ("trading_days", ">u4")])


# ---------------------------------------------------------------- 小工具

def _f32(value: float) -> float:
    """一个浮点投影到 f32（`>f`）—— 包里存的就是这个位型。"""
    return struct.unpack(">f", struct.pack(">f", float(value)))[0]


def _row(bar: Any) -> tuple:
    """一根的外部可观察字段，价与量按 f32 投影（与 `test_pack_build._rows` 同一口径）。"""
    return (int(bar.date), int(bar.time), _f32(bar.open), _f32(bar.high), _f32(bar.low),
            _f32(bar.close), _f32(bar.volume), _f32(bar.pre_close), int(bar.trading_days))


def _find_lib(explicit: str | None) -> str | None:
    """找资源库：`--lib` → 产品四跳探测 → v1 仓库（与 `pack_build._find_lib` 同一套）。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.extend(paths.resource_lib_candidates())
    v1_root = Path(os.environ.get(pb.V1_ROOT_ENV, "").strip() or pb.DEFAULT_V1_ROOT)
    candidates.append(v1_root / "resource_lib")
    for candidate in candidates:
        try:
            if (candidate / "coverage.db").is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def _label(path: str | Path) -> str:
    return "<%s>" % (os.path.basename(os.path.normpath(str(path))) or "pack")


def _sidecar_sha256(path: Path) -> str | None:
    """`<pack>.sha256` 里声明的整包摘要（报告直接引用它，不再把 7 GB 读一遍去算）。"""
    try:
        return path.with_name(path.name + ".sha256").read_text(
            encoding="utf-8").split()[0].strip().lower()
    except (OSError, IndexError):
        return None


# ---------------------------------------------------------------- 1. 抽样逐根比

def sample_compare(pack: filepack.FilePack, lib: Any, codes: Sequence[str]) -> dict[str, Any]:
    """逐根比「包内读取」vs「库内读取」（日线 + 5 分钟，全字段）。"""
    started = time.perf_counter()
    checked: list[dict[str, Any]] = []
    bad: list[dict[str, Any]] = []
    daily_rows = minute_rows = 0
    for code in codes:
        item: dict[str, Any] = {"code": code, "ok": True, "daily": 0, "minute": 0}
        for period, getter, kind in (("1d", lib.daily_bars, "daily"),
                                     ("5m", lib.minute_bars, "minute")):
            mine = pack.bars(code, period)
            want = getter(code)
            item[kind] = len(mine)
            if kind == "daily":
                daily_rows += len(mine)
            else:
                minute_rows += len(mine)
            if len(mine) != len(want):
                item.update({"ok": False,
                             "reason": "%s 根数 %d != %d" % (kind, len(mine), len(want))})
                bad.append(item)
                break
            for index, (got, expect) in enumerate(zip(mine, want)):
                if _row(got) != _row(expect):
                    item.update({"ok": False,
                                 "reason": "%s 第 %d 根不等（%s vs %s）"
                                           % (kind, index, _row(got), _row(expect))})
                    bad.append(item)
                    break
            if not item["ok"]:
                break
        checked.append(item)
    return {"sample": len(codes), "daily_rows": daily_rows, "minute_rows": minute_rows,
            "checked": checked, "bad": bad, "green": not bad,
            "spent_s": round(time.perf_counter() - started, 1)}


# ---------------------------------------------------------------- 2. 包上的 21% 扫描

def _block_bytes(pack: filepack.FilePack, code: str, kind: str) -> tuple[bytes, dict[str, int]]:
    """读一块（顺手验索引里记的 CRC32）并返回块字节 + 统计。"""
    entry = pack.entries[code]
    if kind == "minute":
        offset, length, crc, rows = (entry.minute_offset, entry.minute_length,
                                     entry.minute_crc32, entry.minute_rows)
    else:
        offset, length, crc, rows = (entry.daily_offset, entry.daily_length,
                                     entry.daily_crc32, entry.daily_rows)
    if not rows or not length or not offset:
        return b"", {"blocks": 0, "bytes": 0}
    raw = pb.read_region(pack.path, offset, length)
    got = zlib.crc32(raw) & 0xFFFFFFFF
    if got != int(crc):
        raise ValueError("%s 的%s块 CRC32 不符：索引 %#010x，实际 %#010x"
                         % (code, kind, int(crc), got))
    return raw, {"blocks": 1, "bytes": int(length)}


def _day_edges(block: bytes, code: str) -> tuple[np.ndarray, np.ndarray] | None:
    """5 分钟块 → `(每个交易日的日期, 当日末根 close)`（与 `scan_lib.daily_edges` 同一条折叠）。

    块布局（`pack_build._pack_block`）：块头 8 B + `count × 12 B` 帧，**然后**才是各 chunk 的
    zlib 流 —— 帧在块头之后连续排，不能边读帧边解压（那是 `_decode_chunk` 之外的第二种读法，
    写错了会把帧当成压缩流）。
    """
    if len(block) < filepack.BLOCK_HEAD_STRUCT.size:
        return None
    count, _chunk_size = filepack.BLOCK_HEAD_STRUCT.unpack_from(block, 0)
    if count <= 0:
        return None
    head = filepack.BLOCK_HEAD_STRUCT.size + count * filepack.CHUNK_FRAME_STRUCT.size
    if head > len(block):
        raise ValueError("%s 的分钟块装不下 %d 个 chunk 帧（%d B）" % (code, count, len(block)))
    frames = [filepack.CHUNK_FRAME_STRUCT.unpack_from(
        block, filepack.BLOCK_HEAD_STRUCT.size + index * filepack.CHUNK_FRAME_STRUCT.size)
        for index in range(count)]
    cursor = head
    dates_parts: list[np.ndarray] = []
    closes_parts: list[np.ndarray] = []
    for _first, comp_len, raw_len in frames:
        payload = zlib.decompress(block[cursor:cursor + comp_len])
        cursor += comp_len
        if len(payload) != raw_len or len(payload) < 4:
            raise ValueError("%s 的 chunk 解出 %d B，块头说 %d B"
                             % (code, len(payload), raw_len))
        n = struct.unpack_from(">I", payload, 0)[0]
        if len(payload) != 4 + n * filepack.REC:
            raise ValueError("%s 的 chunk 条数 %d 与长度 %d B 不符"
                             % (code, n, len(payload)))
        if n <= 0:
            continue
        rows = np.frombuffer(payload, dtype=REC_DTYPE, count=n, offset=4)
        dates_parts.append(rows["date"].astype(np.int64))
        closes_parts.append(rows["close"].astype(np.float64))
    if not dates_parts:
        return None
    dates = np.concatenate(dates_parts)
    closes = np.concatenate(closes_parts)
    ends = np.flatnonzero(dates[1:] != dates[:-1])
    ends = np.append(ends, len(dates) - 1)
    return dates[ends], closes[ends]


def _main_board(pack: filepack.FilePack) -> list[tuple[str, str]]:
    """主板个股宇宙（与 `scan_adjust.main_board_universe` 同一套判据，入口换成包索引）。"""
    universe: list[tuple[str, str]] = []
    for entry in pack.entries.values():
        code, name, market = str(entry.code), str(entry.name), str(entry.market)
        if trading.board_of(code, market) != trading.BOARD_MAIN:
            continue
        if looks_like_index(name, code) or not pool_mod.is_stock({"code": code,
                                                                  "market": market}):
            continue
        universe.append((code, name))
    return universe


def scan_pack(pack: filepack.FilePack, table: Any) -> dict[str, Any]:
    """全包重扫：|日收益| > 21% 的根按「停复牌 / 个股异常 / 因子变化」分类。

    **价格只从包里读、不再乘因子**：包里已经是复权价（票 11 打包时折过），再乘一次就是
    `f(价)²`（`adr/0023` 决定 5 / 票 05 落地第 5 条）。因子表在这里只有一个用途 ——
    判「这一天的因子和上一交易日比变没变」，用来给残差分类。
    """
    started = time.perf_counter()
    calendar = [int(day) for day in pack.catalog.calendar_values()]
    cal_index = {day: index for index, day in enumerate(calendar)}
    universe = _main_board(pack)
    hits_total = codes_with_hits = days_counted = 0
    blocks = block_bytes = 0
    worst = 0.0
    rows: list[dict[str, Any]] = []
    broken: list[str] = []
    no_events = no_minute = 0
    for code, _name in universe:
        if not pack.entries[code].minute_rows:
            no_minute += 1                     # 只有日线的票（退市早于 2000）：不是坏块
            continue
        try:
            block, stats = _block_bytes(pack, code, "minute")
            blocks += stats["blocks"]
            block_bytes += stats["bytes"]
            edges = _day_edges(block, code) if block else None
        except (OSError, ValueError, zlib.error):
            broken.append(code)
            continue
        if edges is None or len(edges[0]) < 2:
            broken.append(code)
            continue
        day_dates, day_close = edges
        days_counted += len(day_dates)
        row = table.row(code)
        if row is None or not row.events:
            no_events += 1
        factor = _factors_np(row, day_dates.astype(np.int64))   # 只用来分类，不碰价格
        with np.errstate(divide="ignore", invalid="ignore"):
            ret = day_close[1:] / day_close[:-1] - 1.0
        valid = np.isfinite(ret) & (day_close[:-1] > 0)
        hit = np.abs(ret[valid]) > SURGE_THRESHOLD
        n = int(hit.sum())
        if not n:
            continue
        hits_total += n
        codes_with_hits += 1
        worst = max(worst, float(np.max(np.abs(ret[valid]))))
        for i in np.flatnonzero(valid)[hit]:
            date_prev, date_cur = int(day_dates[i]), int(day_dates[i + 1])
            face_prev, face_cur = float(factor[i]), float(factor[i + 1])
            changed = face_prev != face_cur
            gap = (cal_index[date_cur] - cal_index[date_prev]
                   if date_prev in cal_index and date_cur in cal_index else None)
            kind = (KIND_SUSPENDED if gap != 1 else
                    KIND_FACTOR if changed else KIND_ADJACENT)
            rows.append({"code": code, "date": date_cur, "prev_date": date_prev,
                         "ret": float(ret[i]),
                         "factor_prev": face_prev, "factor_cur": face_cur,
                         "factor_changed": bool(changed), "gap": gap, "kind": kind,
                         "no_events": bool(row is None or not row.events)})
    rows.sort(key=lambda item: (-abs(item["ret"]), item["date"], item["code"]))
    counts = {kind: sum(1 for item in rows if item["kind"] == kind)
              for kind in (KIND_FACTOR, KIND_ADJACENT, KIND_SUSPENDED)}
    return {
        "green": counts[KIND_FACTOR] == 0,
        "threshold": SURGE_THRESHOLD,
        "definition": ("包内 5 分钟折叠成日 K（价格不再乘因子）；只比相邻交易日（包的日历下标差 = 1）；"
                       "「相邻交易日且因子变化」必须 0，其余两类单列不藏"),
        "calendar_days": len(calendar),
        "universe": {"codes": len(universe), "days_counted": days_counted,
                     "broken": len(broken), "no_events": no_events,
                     "no_minute": no_minute,
                     "blocks_read": blocks, "block_bytes": block_bytes},
        "packed": {"hits": hits_total, "codes": codes_with_hits, "max_abs": worst},
        "residual": {"total": len(rows), **counts,
                     "adjacent": counts[KIND_ADJACENT] + counts[KIND_FACTOR]},
        "residual_rows": rows[:ROWS_CAP],
        "spent_s": round(time.perf_counter() - started, 1),
    }


# ---------------------------------------------------------------- 报告

def _text(report: dict[str, Any]) -> str:
    mark = lambda green: "绿" if green else "红"          # noqa: E731
    lines = ["包内复权核对（票 11）", ""]
    sample = report.get("sample") or {}
    if sample.get("enabled"):
        lines.append("抽样 %d 只：日线 %s 根 + 5 分钟 %s 根，逐根与库内读取比 → %s（%.1f s）"
                     % (sample["sample"], f"{sample['daily_rows']:,}",
                        f"{sample['minute_rows']:,}", mark(sample["green"]),
                        sample["spent_s"]))
        for item in (sample.get("bad") or [])[:5]:
            lines.append("    %s：%s" % (item.get("code"), item.get("reason")))
    scan = report.get("scan") or {}
    if scan.get("enabled"):
        universe = scan["universe"]
        packed = scan["packed"]
        res = scan["residual"]
        lines.append("全包扫描：%d 只主板 / %s 个交易日 / 读了 %s 块 %.1f MB"
                     % (universe["codes"], f"{universe['days_counted']:,}",
                        f"{universe['blocks_read']:,}", universe["block_bytes"] / (1024 * 1024)))
        lines.append("  |日收益| > 21%%：包内 %d 根 / %d 只票 → 相邻交易日且因子变化 %d 根 → %s"
                     % (packed["hits"], packed["codes"], res.get(KIND_FACTOR, 0),
                        mark(scan["green"])))
        lines.append("  残差 %d 根 = 停复牌 %d + 个股异常 %d + 因子变化 %d（%.1f s）"
                     % (res["total"], res.get(KIND_SUSPENDED, 0), res.get(KIND_ADJACENT, 0),
                        res.get(KIND_FACTOR, 0), scan["spent_s"]))
        for row in (scan.get("residual_rows") or [])[:6]:
            lines.append("    %s %d 包内收益 %+9.2f%%（%s，gap=%s）"
                         % (row["code"], row["date"], row["ret"] * 100,
                            row["kind"], row["gap"]))
    lines.append("")
    lines.append("结论 %s" % ("全绿" if report["verdict"]["green"] else "有红"))
    return "\n".join(lines) + "\n"


def _write_text(path: str, text: str) -> None:
    tmp = f"{path}.tmp"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pack_probe.py",
        description="包内复权核对：抽样逐根对库 + 包上重扫 21% 断言",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 全绿 / 1 有红 / 2 用法或环境")
    parser.add_argument("--pack", metavar="FILE", required=True, help="要核对的包")
    parser.add_argument("--lib", metavar="DIR",
                        help="资源库目录（缺省走产品四跳探测 + v1 仓库；因子表与抽样都从这来）")
    parser.add_argument("--sample", type=int, default=200, metavar="N",
                        help="抽样几只票逐根比（缺省 200；0 = 不比）")
    parser.add_argument("--seed", type=int, default=2026, metavar="N",
                        help="抽样种子（缺省 2026：同包同种子永远是同一批票）")
    parser.add_argument("--scan", action="store_true",
                        help="在包上重扫 21% 断言（要与库的因子表比，所以仍要 --lib）")
    parser.add_argument("--sample-only", action="store_true", help="只抽样，不扫全包")
    parser.add_argument("--report", default="", metavar="FILE",
                        help="写 JSON 报告（同目录同名 .txt 是人读摘要）")
    parser.add_argument("--no-text", action="store_true", help="不写人读摘要")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    pack_path = Path(args.pack).expanduser()
    if not pack_path.is_file():
        print("没有这个包：%s" % pack_path)
        return EXIT_USAGE
    lib_path = _find_lib(args.lib)
    if lib_path is None:
        print("找不到行情资源库（判据：目录里有 coverage.db）。--lib 指一下，或设 JJS_RESOURCE_LIB。")
        return EXIT_USAGE
    try:
        pack = filepack.FilePack(pack_path)
    except Exception as exc:                              # noqa: BLE001 — 坏包就是用法/环境问题
        print("包读不回来：%s" % exc)
        return EXIT_USAGE
    try:
        lib = resource_mod.ResourceLibrary(lib_path)
    except (OSError, ValueError) as exc:
        print("资源库打不开：%s" % exc)
        return EXIT_USAGE

    report: dict[str, Any] = {"name": "pack-probe", "version": 1,
                              "pack": {"path": str(pack_path), "label": _label(pack_path),
                                       "bytes": int(pack.header.file_length),
                                       "codes": len(pack.entries),
                                       "sha256": _sidecar_sha256(pack_path)},
                              "lib": {"label": _label(lib_path)},
                              "params": {"sample": int(args.sample), "seed": int(args.seed)},
                              "verdict": {"green": True}}

    codes = sorted(pack.entries)
    if args.sample and args.sample > 0:
        chosen = sorted(random.Random(int(args.seed)).sample(codes, min(int(args.sample), len(codes))))
        print("抽样 %d 只……" % len(chosen), flush=True)
        sample = sample_compare(pack, lib, chosen)
        sample["enabled"] = True
        report["sample"] = sample
        report["verdict"]["green"] = report["verdict"]["green"] and sample["green"]
    else:
        report["sample"] = {"enabled": False}

    if args.scan or (not args.sample_only and not args.sample):
        table_path = os.path.join(lib_path, rt.ADJUST_DIR, rt.TABLE_NAME)
        table = rt.load_factor_table(table_path)
        if table is None:
            print("没有因子表 %s：跑 tools/factor_build.py 生成（否则「因子变化」无从判）"
                  % table_path)
            return EXIT_USAGE
        print("全包扫描（%d 只主板）……" % len(_main_board(pack)), flush=True)
        scan = scan_pack(pack, table)
        scan["enabled"] = True
        scan["adjust"] = {"schema": table.schema, "base_date": int(table.base_date),
                          "codes": len(table.rows), "stamp": table.stamp}
        report["scan"] = scan
        report["verdict"]["green"] = report["verdict"]["green"] and scan["green"]
    else:
        report["scan"] = {"enabled": False}

    text = _text(report)
    print(text, end="")
    if args.report:
        path = os.path.abspath(args.report)
        _write_text(path, json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        if not args.no_text:
            text_path = os.path.splitext(path)[0] + ".txt"
            _write_text(text_path, text)
            print("JSON  %s" % path)
            print("摘要  %s" % text_path)
    return EXIT_OK if report["verdict"]["green"] else EXIT_RED


if __name__ == "__main__":
    raise SystemExit(main())

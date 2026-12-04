# -*- coding: utf-8 -*-
r"""复权口径扫描（票 05 建）：**相邻交易日且当日因子变化 ⇒ |收益| > 21% 的根 = 0** + 残差清单。

    $env:JJS_PYTHON = "E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe"
    $py tools\scan_adjust.py --check                                   # 门里的那条
    $py tools\scan_adjust.py --check --report analysis\reports\adjust.json
    $py tools\scan_adjust.py --check --skip-read-check                 # 只算残差，不穿读层
    $py tools\scan_adjust.py --check --sample 12 --seed 7              # 换一批读层抽样
    $py tools\scan_adjust.py --help

## 这条断言判什么（票面原文 → 判据）

票面：**「只在『相邻交易日且该票前后根连续（不是停复牌跳空）』的那一段上断言」，外加一张
残差清单**。落成三条：

1. 序列 = `bars/` 的 5 分钟按日折叠（**与 `tools/scan_lib.py` 的断言 E 同一个宇宙、同一条折叠**），
   乘上 `<库>/adjust/factors.json` 的按日因子；
2. 命中（|日收益| > 21%）分三类：
   * **因子变化**：相邻交易日、而当天因子变了 —— **真残余，必须 0 根**（判红）；
   * **个股异常**：相邻交易日、因子没变 —— 价格串码 / `docs/00` D3 的脏点 / 复权之外的东西；
   * **停复牌**：该票的上一根不是上一交易日（`calendar.json` 下标差 > 1）—— 复牌重估是真行情；
3. **残差清单**逐条写进报告（代码 / 日期 / 原始收益 / 折算后收益 / 前后因子 / gap / 分类），
   不为了凑 0 把它们藏掉；摘要只列最离谱的几条。

票 04 在**完整库**上的实测（`adr/0023`「判据 C」那一节，E 口径）：未复权 **6,473** 根 →
复权后 **488** 根（359 只票），其中 **334 根跨停牌**、**151 根相邻交易日但因子没变**
（15 根来自完全没有除权记录的票）、**0 根落在因子变化那天**。本工具就是那条结论的可重跑版本；
库如果被别的票重建过（票 07 在修脏点），绝对值会变，`0 根因子相关` 这一条不变。

## 还要穿一次产品读层

只算数证明不了「因子接进了取数入口」。所以默认随机抽几只票，走**产品自己的**读层
（`ResourceLibrary.daily_bars` / `minute_bars`），逐位核对：

* 日线每一根 = 原始载荷那一根 × `f(date)`（`pre_close` 用上一根的因子）；
* 基准日那根与原始价**完全相同**（`f(base_date) = 1.0`，票面「误差 0」）；
* 单日 5 分钟（那条「索引二分 + 只解该日」的快路）同样逐位等于原始价 × `f(day)`。

## 为什么是独立脚本（不塞进 `tools/scan_lib.py`）

`scan_lib.py` 判的是「库自己该成立的恒等式」（根数 / 日历 / 脏点基线），票 07 正在同一份文件上
加「坏根」断言；复权这条口径的判据、口径与报告形状都不一样（因子表、读层抽样、残差分类），
所以另起一个文件，**只 import 它已有的两个纯函数**（`daily_edges` / `looks_like_index`），
不改它一个字节。收口时要不要把六条并成一张表，由集成的人定。

## 退出码

`0` 全绿 / `1` 有红（因子变化 > 0、读层抽样不等、或**没有可用的因子表**）/ `2` 用法或环境
（库不在、`--lib` 指错、numpy 没装）。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys
import time
import zlib
from pathlib import Path
from typing import Any, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
for _path in (_REPO, _HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import numpy as np                                        # noqa: E402

try:                                                      # 包内 import（pytest 里 `from tools import …`）
    from . import rebuild_lib as rb                       # noqa: E402
    from .scan_lib import daily_edges, looks_like_index   # noqa: E402  ← 只借纯函数，不改那个文件
except ImportError:                                       # 直接当脚本跑
    import rebuild_lib as rb                              # noqa: E402
    from scan_lib import daily_edges, looks_like_index    # noqa: E402

from juejinshu.core import paths                          # noqa: E402
from juejinshu.data import resource as resource_mod       # noqa: E402
from juejinshu.data import rights as rt                   # noqa: E402
from juejinshu.domain import pool as pool_mod             # noqa: E402
from juejinshu.domain import trading                      # noqa: E402

try:
    from ._console import rule, say, utf8_console        # noqa: E402
except ImportError:
    from _console import rule, say, utf8_console          # noqa: E402

#: 日 K 的单日收益阈值（票面 21%：主板涨停 10%、ST 5%，越过 21% 只可能是数据坏了）
SURGE_THRESHOLD = 0.21
#: 因子表在资源库里的位置（`adr/0023` 决定 3：旁路目录）
ADJUST_DIR = rt.ADJUST_DIR
ADJUST_TABLE = rt.TABLE_NAME
#: 残差分类（报告与摘要用同一串，别另起名字）
KIND_FACTOR = "因子变化"
KIND_ADJACENT = "个股异常"
KIND_SUSPENDED = "停复牌"
#: 报告里最多塞多少条残差（真库现在是几百条；上限只是别让报告无限大）
ROWS_CAP = 2000

EXIT_OK = 0
EXIT_RED = 1
EXIT_USAGE = 2


# ---------------------------------------------------------------- 小工具

def resolve_lib(explicit: str | None) -> str | None:
    """找资源库：`--lib` → 产品的四跳探测 → v1 仓库（与 `tools/scan_lib.py` 同一套）。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.extend(paths.resource_lib_candidates())
    v1_root = Path(os.environ.get("JJS_V1_ROOT", "").strip() or r"E:\ai_project\trader-pratice")
    candidates.append(v1_root / "resource_lib")
    for candidate in candidates:
        try:
            if (candidate / rb.COVERAGE_DB).is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def _label(path: str) -> str:
    """报告里的库标签：**不写绝对路径**（仓库惯例，评审 A6）。"""
    return f"<{os.path.basename(os.path.normpath(path)) or 'resource_lib'}>"


def main_board_universe(conn: sqlite3.Connection, stocks: dict[str, dict]
                        ) -> tuple[list[tuple[str, str]], int, int]:
    """主板个股宇宙：`minute_range` ∩ `stocks.json` ∩ 主板 ∩ 非指数 ∩ 是股票。

    与 `tools/scan_lib.py::scan_e` 的宇宙**逐条同口径**（同一份 intends：E 与 F 比的是同一条
    序列，宇宙一宽一窄就是两套数）。那边是内联的一段，这边不改它的文件所以照抄一遍；
    收口时若要合并，把它抽成公共函数由集成的人做。
    """
    codes = [str(row[0]) for row in conn.execute("SELECT code FROM minute_range")]
    universe: list[tuple[str, str]] = []
    skipped_not_in_stocks = skipped_not_main = 0
    for code in codes:
        row = stocks.get(code)
        if row is None:
            skipped_not_in_stocks += 1
            continue
        name = str(row.get("name") or "")
        market = str(row.get("market") or "")
        if trading.board_of(code, market) != trading.BOARD_MAIN:
            skipped_not_main += 1
            continue
        if looks_like_index(name, code) or not pool_mod.is_stock(
                {"code": code, "market": market}):
            skipped_not_main += 1
            continue
        universe.append((code, name))
    return universe, skipped_not_in_stocks, skipped_not_main


def _factors_np(row: Any, dates: np.ndarray) -> np.ndarray:
    """`FactorRow.factor(d)` 的向量化版（同一份断点，一次 `searchsorted` 算完一天一片）。

    语义与 `rights.FactorRow.factor()` **逐字对应**：`d < 首个断点 → head`，否则取
    「日期 ≤ d 的最后一条」。逐日调 `.factor()` 是 6,000 次 Python 调用/票，全库就是
    2,000 万次；这里一次 `searchsorted` 出全表。
    """
    n = len(dates)
    if row is None or not row.points:
        return np.ones(n, dtype=np.float64)
    points = np.asarray([date for date, _value in row.points], dtype=np.int64)
    values = np.asarray([value for _date, value in row.points], dtype=np.float64)
    slot = np.searchsorted(points, dates, side="right")
    out = np.where(slot == 0, float(row.head), values[np.maximum(slot - 1, 0)])
    return out.astype(np.float64, copy=False)


# ---------------------------------------------------------------- 残差清单

def scan_residuals(lib: str, conn: sqlite3.Connection, stocks: dict[str, dict],
                   threshold: float = SURGE_THRESHOLD) -> dict[str, Any]:
    """扫全库：未复权 / 复权后的命中数 + 逐条残差（分类见模块文档第 1 条）。"""
    table_path = os.path.join(lib, ADJUST_DIR, ADJUST_TABLE)
    try:
        table = rt.load_factor_table(table_path)
    except rt.RightsFormatError as exc:
        return {"green": False, "error": f"{type(exc).__name__}: {exc}",
                "fix": "重跑 tools/factor_build.py 生成因子表", "threshold": threshold}
    if table is None:
        return {"green": False, "error": f"没有 {ADJUST_DIR}/{ADJUST_TABLE}",
                "fix": "跑 tools/factor_build.py 生成因子表（缺表的产品行为是「按 1.0 降级」，"
                       "但那不是这条断言要的「接上了」）", "threshold": threshold}

    lib_obj = resource_mod.ResourceLibrary(lib)
    calendar = lib_obj.calendar_values()
    cal_index = {day: i for i, day in enumerate(calendar)}
    universe, skipped_not_in_stocks, skipped_not_main = main_board_universe(conn, stocks)

    raw_hits = raw_codes = adj_hits = adj_codes = 0
    days_counted = 0
    worst_raw = worst_adj = 0.0
    rows: list[dict[str, Any]] = []
    no_events = 0
    broken: list[str] = []
    for code, _name in universe:
        path = os.path.join(lib, rb.BARS_DIR, f"{code}.bin.z")
        try:
            with open(path, "rb") as fh:
                payload = zlib.decompress(fh.read())
        except (OSError, zlib.error):
            broken.append(code)
            continue
        edges = daily_edges(payload)
        if edges is None or len(edges[0]) < 2:
            broken.append(code)
            continue
        day_dates, day_close = edges
        days_counted += len(day_dates)
        row = table.row(code)
        if row is None or not row.events:
            no_events += 1
        factor = _factors_np(row, day_dates.astype(np.int64))
        adj = day_close * factor
        for series, label in ((day_close, "raw"), (adj, "adj")):
            prev, cur = series[:-1], series[1:]
            with np.errstate(divide="ignore", invalid="ignore"):
                ret = cur / prev - 1.0
            valid = np.isfinite(ret) & (prev > 0)
            hit = np.abs(ret[valid]) > threshold
            n = int(hit.sum())
            if label == "raw":
                raw_hits += n
                raw_codes += 1 if n else 0
                if n:
                    worst_raw = max(worst_raw, float(np.max(np.abs(ret[valid]))))
                continue
            if not n:
                continue
            adj_hits += n
            adj_codes += 1
            worst_adj = max(worst_adj, float(np.max(np.abs(ret[valid]))))
            idx = np.flatnonzero(valid)[hit]
            for i in idx:
                date_prev = int(day_dates[i])
                date_cur = int(day_dates[i + 1])
                face_prev = float(factor[i])
                face_cur = float(factor[i + 1])
                changed = face_prev != face_cur
                gap = (cal_index.get(date_cur, 0) - cal_index.get(date_prev, 0)
                       if date_prev in cal_index and date_cur in cal_index else None)
                if gap is None or gap != 1:
                    kind = KIND_SUSPENDED
                elif changed:
                    kind = KIND_FACTOR
                else:
                    kind = KIND_ADJACENT
                rows.append({
                    "code": code, "date": date_cur, "prev_date": date_prev,
                    # 这一根是「第 i 根 → 第 i+1 根」的收益：两边用同一对下标（别错一格）
                    "raw": float(ret[i]), "adj": float(adj[i + 1] / adj[i] - 1.0),
                    "factor_prev": face_prev, "factor_cur": face_cur,
                    "factor_changed": bool(changed), "gap": gap, "kind": kind,
                    "no_events": bool(row is None or not row.events),
                })

    rows.sort(key=lambda item: (-abs(item["adj"]), item["date"], item["code"]))
    counts = {kind: sum(1 for item in rows if item["kind"] == kind)
              for kind in (KIND_FACTOR, KIND_ADJACENT, KIND_SUSPENDED)}
    return {
        "green": counts[KIND_FACTOR] == 0,
        "threshold": threshold,
        "definition": ("日 K 根（5 分钟折叠）× 按日因子；只比相邻交易日（日历下标差 = 1）；"
                       "「因子变化」必须 0，其余两类单列不藏"),
        "adjust": {"path": _label(table_path), "schema": table.schema,
                   "base_date": int(table.base_date), "codes": len(table.rows),
                   "stamp": table.stamp},
        "universe": {"codes": len(universe), "days_counted": days_counted,
                     "skipped_not_in_stocks": skipped_not_in_stocks,
                     "skipped_not_main": skipped_not_main,
                     "broken": len(broken), "no_events": no_events},
        "baseline_raw": {"hits": raw_hits, "codes": raw_codes, "max_abs": worst_raw},
        "adjusted": {"hits": adj_hits, "codes": adj_codes, "max_abs": worst_adj},
        "residual": {"total": len(rows), **counts,
                     "adjacent": counts[KIND_ADJACENT] + counts[KIND_FACTOR]},
        "residual_rows": rows[:ROWS_CAP],
    }


# ---------------------------------------------------------------- 穿产品读层

def read_layer_probe(lib: str, table: Any, codes: Sequence[str]) -> dict[str, Any]:
    """抽几只票走**产品读层**，逐位核对「读出来的值 == 原始价 × 因子」。

    判据三条（都按**逐位相等**，不比容差）：

    1. 日线每一根的 `open/high/low/close` == 原始载荷那一根 × `f(date)`；
       `pre_close` 用它**自己那一天**（= 上一根）的因子（昨收属于上一交易日）；
    2. 基准日那根与原始价**完全相同**（`f(base_date) = 1.0` 的直接后果，票面「误差 0」）；
    3. 单日 5 分钟（`minute_bars(code, day=…)`，走「索引二分 + 只解该日」那条快路）
       同样逐位等于原始价 × `f(day)`。

    这一条是「因子接进了取数入口」的证据：残差可以靠脚本自己乘出来，读层要是没接上，
    用户看到的还是未复权价 —— 那个必须被抓住。
    """
    lib_obj = resource_mod.ResourceLibrary(lib)
    checked: list[dict[str, Any]] = []
    bad: list[dict[str, Any]] = []
    for code in codes:
        row = table.row(code)
        item: dict[str, Any] = {"code": code, "daily_bars": 0, "minute_bars": 0,
                                "base_date_identical": None, "ok": True}
        try:
            with open(os.path.join(lib, rb.DAILY_DIR, f"{code}.bin.z"), "rb") as fh:
                raw_daily = resource_mod.unpack_lib_bars(zlib.decompress(fh.read()))
        except (OSError, zlib.error):
            item.update({"ok": False, "reason": "日线文件读不动"})
            bad.append(item)
            checked.append(item)
            continue
        got_daily = lib_obj.daily_bars(code)
        item["daily_bars"] = len(got_daily)
        if len(got_daily) != len(raw_daily):
            item.update({"ok": False,
                         "reason": f"日线根数 {len(got_daily)} != {len(raw_daily)}"})
            bad.append(item)
            checked.append(item)
            continue
        mismatch = 0
        pre_face = 1.0
        for raw, got in zip(raw_daily, got_daily):
            face = 1.0 if row is None else row.factor(int(raw.date))
            want = (raw.open * face, raw.high * face, raw.low * face, raw.close * face,
                    (raw.pre_close * pre_face) if raw.pre_close else raw.pre_close)
            mine = (got.open, got.high, got.low, got.close, got.pre_close)
            if mine != want:
                mismatch += 1
                if mismatch == 1:
                    item["first_mismatch"] = {"date": int(raw.date), "factor": face,
                                              "want": list(want), "got": list(mine)}
            pre_face = face
        item["daily_mismatch"] = mismatch
        if mismatch:
            item["ok"] = False
            bad.append(item)
        base_bar = next((bar for bar in raw_daily
                         if int(bar.date) == int(table.base_date)), None)
        if base_bar is not None:
            same = base_bar in got_daily
            item["base_date_identical"] = same
            if not same:
                item["ok"] = False
                bad.append(item)
        day = int(raw_daily[-1].date) if raw_daily else None
        if day is not None:
            try:
                with open(os.path.join(lib, rb.BARS_DIR, f"{code}.bin.z"), "rb") as fh:
                    raw_day = resource_mod.unpack_lib_bars(zlib.decompress(fh.read()), day, day)
            except (OSError, zlib.error):
                raw_day = []
            got_day = lib_obj.minute_bars(code, day=day)
            item["minute_bars"] = len(got_day)
            face = 1.0 if row is None else row.factor(day)
            bad_day = sum(1 for raw, got in zip(raw_day, got_day)
                          if (got.open, got.high, got.low, got.close)
                          != (raw.open * face, raw.high * face, raw.low * face,
                              raw.close * face))
            item["minute_mismatch"] = bad_day
            if bad_day or len(raw_day) != len(got_day):
                item.update({"ok": False,
                             "reason": f"单日 {day} 5 分钟 {len(got_day)} != {len(raw_day)}"
                                       f" 或 {bad_day} 根不等"})
                bad.append(item)
        checked.append(item)
    return {"sample": len(codes), "checked": checked, "bad": bad, "green": not bad}


# ---------------------------------------------------------------- 报告

def build_report(lib: str, conn: sqlite3.Connection, stocks: dict[str, dict],
                 sample: int = 6, seed: int = 2026, read_check: bool = True) -> dict[str, Any]:
    """一份完整报告（纯函数，除了读库）：残差 + 读层抽样 + 结论。"""
    started = time.perf_counter()
    scan = scan_residuals(lib, conn, stocks)
    universe_codes = scan.get("universe", {}).get("codes", 0)
    if read_check and scan.get("green") is not None and universe_codes:
        table_path = os.path.join(lib, ADJUST_DIR, ADJUST_TABLE)
        table = rt.load_factor_table(table_path)
        assert table is not None                        # scan 已经确认过它在
        codes = sorted(random.Random(seed).sample(
            [str(row[0]) for row in conn.execute("SELECT code FROM minute_range")],
            min(sample, _count_codes(conn))))
        probe = read_layer_probe(lib, table, codes)
    else:
        probe = {"enabled": False, "green": None, "sample": 0, "checked": [], "bad": []}
        if read_check:
            probe["enabled"] = True
    green = bool(scan.get("green")) and probe.get("green") is not False
    return {
        "name": "adjust-scan",
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "lib": {"label": _label(lib)},
        "params": {"sample": int(sample), "seed": int(seed),
                   "threshold": SURGE_THRESHOLD, "read_check": bool(read_check)},
        "scan": scan,
        "read_layer": probe,
        "verdict": {"green": green, "spent_s": round(time.perf_counter() - started, 1)},
    }


def _count_codes(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM minute_range").fetchone()
    return int(row[0]) if row else 0


def _text(report: dict[str, Any]) -> str:
    """人读摘要：一屏能看完，数字与 JSON 同源。"""
    scan = report["scan"]
    mark = lambda green: "绿" if green else "红"          # noqa: E731
    lines = [
        "复权口径扫描（票 05：相邻交易日且因子变化 ⇒ 0 根）",
        "资源库 %s  生成 %s" % (report["lib"]["label"], report["generated_at"]),
        "",
    ]
    if scan.get("error"):
        lines.append("F 复权口径 → %s（%s；%s）" % (mark(scan["green"]), scan["error"],
                                                   scan.get("fix", "")))
    else:
        base = scan.get("baseline_raw") or {}
        adj = scan.get("adjusted") or {}
        res = scan.get("residual") or {}
        lines.append(
            "因子表 基准 %s / %d 只（%s）" % (scan["adjust"]["base_date"],
                                           scan["adjust"]["codes"],
                                           scan["adjust"]["schema"]))
        lines.append(
            "未复权 %d 根 / %d 只票 → 复权后 %d 根 / %d 只票（日 K %d 根，宇宙 %d 只）"
            % (base.get("hits", 0), base.get("codes", 0), adj.get("hits", 0),
               adj.get("codes", 0), scan["universe"]["days_counted"],
               scan["universe"]["codes"]))
        lines.append(
            "残差 %d 根 = 停复牌 %d + 个股异常 %d + 因子变化 %d；"
            "「相邻交易日且因子变化」= %s → %s"
            % (res.get("total", 0), res.get(KIND_SUSPENDED, 0), res.get(KIND_ADJACENT, 0),
               res.get(KIND_FACTOR, 0), mark(res.get(KIND_FACTOR, 0) == 0), mark(scan["green"])))
        for row in (scan.get("residual_rows") or [])[:8]:
            lines.append("    %s %d 原始 %+9.2f%% → 复权后 %+9.2f%%（%s，gap=%s）"
                         % (row["code"], row["date"], row["raw"] * 100, row["adj"] * 100,
                            row["kind"], row["gap"]))
    probe = report.get("read_layer") or {}
    if probe.get("enabled"):
        lines.append("读层抽样 %d 只（日线 + 单日 5 分钟逐位等于「原始价×因子」）→ %s"
                     % (probe.get("sample", 0),
                        mark(probe.get("green")) if probe.get("green") is not None else "跳过"))
        for item in (probe.get("bad") or [])[:4]:
            lines.append("    %s 不等：%s" % (item.get("code"), item.get("reason")
                                              or f"日线 {item.get('daily_mismatch')} 根"))
    lines.append("")
    lines.append("结论 %s  %.1fs" % ("全绿" if report["verdict"]["green"] else "有红",
                                    report["verdict"]["spent_s"]))
    return "\n".join(lines) + "\n"


def _write_text(path: str, text: str) -> None:
    """报告落盘：临时文件 + `os.replace`（与 `rebuild_lib` 同一套原子写）。"""
    tmp = f"{path}.tmp"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scan_adjust.py",
        description="复权口径扫描：相邻交易日且当日因子变化 ⇒ |收益| > 21% 的根 = 0，"
                    "并输出残差清单",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 全绿 / 1 有红（因子变化 > 0、读层不等、没有因子表）/ "
               "2 用法或环境（库不在、--lib 指错）")
    parser.add_argument("--lib", default=os.environ.get("YF_RESOURCE_LIB", ""), metavar="DIR",
                        help="资源库目录（默认 $YF_RESOURCE_LIB → 四跳探测 → v1 仓库）")
    parser.add_argument("--check", action="store_true",
                        help="只判断据（默认动作；显式写出来与 rebuild_lib / scan_lib 同一套肌肉记忆）")
    parser.add_argument("--sample", type=int, default=6, metavar="N",
                        help="读层抽几只票核对（默认 6；0 = 不抽样）")
    parser.add_argument("--seed", type=int, default=2026, metavar="N",
                        help="抽样种子（默认 2026：同库同种子永远是同一批票）")
    parser.add_argument("--skip-read-check", action="store_true",
                        help="跳过读层抽样（只算残差清单；门的默认动作**要**核对）")
    parser.add_argument("--report", default="", metavar="FILE",
                        help="写 JSON 报告（同目录同名 .txt 是人读摘要）")
    parser.add_argument("--text", default="", metavar="FILE",
                        help="人读摘要路径（默认 = --report 换 .txt）")
    parser.add_argument("--no-text", action="store_true", help="不写人读摘要")
    parser.add_argument("--quiet", action="store_true", help="只打结论行（脚本里用）")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    utf8_console()
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    lib = resolve_lib(args.lib or None)
    if lib is None:
        print("找不到资源库（判据：目录里有 coverage.db）。试过 --lib / 四跳探测 / v1 仓库。",
              file=sys.stderr)
        return EXIT_USAGE
    if args.lib and not os.path.isfile(os.path.join(os.path.abspath(args.lib), rb.COVERAGE_DB)):
        # 显式给了 --lib 就**不**回落：扫错库比扫不到库危险得多
        print(f"--lib 指到的地方没有 {rb.COVERAGE_DB}：{os.path.abspath(args.lib)}",
              file=sys.stderr)
        return EXIT_USAGE

    conn = rb.open_db(os.path.join(lib, rb.COVERAGE_DB), create=False, writable=False)
    if conn is None:
        print(f"打不开 {os.path.join(lib, rb.COVERAGE_DB)}", file=sys.stderr)
        return EXIT_USAGE
    stocks_rows = _read_json(os.path.join(lib, rb.STOCKS_JSON)) or []
    stocks = {str(row["code"]): row for row in stocks_rows
              if isinstance(row, dict) and row.get("code")}
    try:
        report = build_report(lib, conn, stocks, sample=int(args.sample),
                              seed=int(args.seed), read_check=not args.skip_read_check)
    finally:
        conn.close()

    text = _text(report)
    if not args.quiet:
        rule("scan_adjust")
        say(f"资源库 {lib}")
        say("")
        say(text.rstrip())
    else:
        say(text.strip().splitlines()[-1])
    if args.report:
        _write_text(os.path.abspath(args.report),
                    json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        if not args.no_text:
            text_path = os.path.abspath(args.text) if args.text else os.path.splitext(
                os.path.abspath(args.report))[0] + ".txt"
            _write_text(text_path, text)
            say(f"JSON  {os.path.abspath(args.report)}")
            say(f"摘要  {text_path}")
    return EXIT_OK if report["verdict"]["green"] else EXIT_RED


def _read_json(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


if __name__ == "__main__":
    sys.exit(main())

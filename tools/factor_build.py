# -*- coding: utf-8 -*-
r"""扫全库出**旁路因子表**（前复权的唯一依据）：`<资源库>/adjust/factors.json`。

    $env:JJS_PYTHON = "E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe"
    $py tools\factor_build.py                              # 全库构建（写 factors.json）
    $py tools\factor_build.py --check                      # 只校验不写（门里那条）
    $py tools\factor_build.py --check --strict              # 缺 RIGHTS / 缺库也判红
    $py tools\factor_build.py --codes sh600000,sz300750     # 限票（调试）
    $py tools\factor_build.py --base-date 20240101          # 换基准（测试用；默认库冻结点）
    $py tools\factor_build.py --report                      # 另落一份构建报告 JSON
    $py tools\factor_build.py --events <tsv>                # 每个事件的读数（证据）
    $py tools\factor_build.py --out <path>                  # 覆盖落盘位置（测试用）

## 这张票要回答什么

「每只票每天该乘多少」= `f(d) = ∏{ref_e/prev_e : d < e ≤ 基准日}`（`adr/0023`）。因子只由
**离线包的除权记录 + 未复权原始价**决定，落成旁路表，**不改写** `resource_lib/bars/**` 与
`daily/**` 一个字节（v1 与 v2 共用同一份资源库，就地改会让 v1 跟着变）。

## 为什么不从库里读价格

1. 回填期（票 03）库内 1,043 只票的日线还停在 2001-12-31，拿它做「记录 vs 价格」自校准，
   同一份 RIGHTS 会算出不同的表 —— 那不是幂等，是随别人写盘漂移。
2. 源包是厂商制品（只读、14.5 GB、701,558,428 根），是**唯一**不会变的原始价来源。
   本脚本只按需读「每条记录的前一交易日 + 记录日」那两天（每票几十个 22 字节记录），
   不是把 30 万根都解一遍：全库 3,784 只票 ≈ 200k 次小读。

## 幂等（连跑两次字节不变）

产物里**没有时间戳**：`stamp` 是内容摘要（schema + 基准日 + 源摘要 + 每一行），
所以「同一份 RIGHTS + 同一份源包 + 同一个代码集合 + 同一个基准日 → 同一串字节」。
代码集合来自 `<库>/daily.db` 的 `daily_range`；回填期这个集合会长大，重跑得到**更多行**是
正确行为（那是输入变了），不是漂移 —— 报告里写明 `universe.codes`。

## 退出码

`0` 成功 / `--check` 全绿；`1` `--check` 有红，或**构建后**判据 A 的可服务队列超阈
（中位 >1% 或 p95 >3%——表已落盘，但读数不该被放过）；`2` 用法或环境（缺库、缺 RIGHTS、
包结构错、写不动）。`--check` 找不到 RIGHTS / 库时**跳过**那几项并打印 `[跳过]`，
只有 `--strict` 才把「跳过」与「提示」当红。
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
for _path in (_REPO, _HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from juejinshu.core import paths                                   # noqa: E402
from analysis import build_marker                                 # noqa: E402 票 01：施工标记
from juejinshu.core.store import write_text_atomic                 # noqa: E402
from juejinshu.data import rights as rt                           # noqa: E402
from juejinshu.data import yifeipack as yp                        # noqa: E402
from juejinshu.data.resource import ResourceLibrary                # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except (AttributeError, ValueError, OSError):
        pass

from _console import rule, say, utf8_console                       # noqa: E402

#: 因子表的 schema 号（格式变了要改它，读取层据此拒绝旧表）
SCHEMA = "jjs-adjust-1"
#: 生成器标识（不是版本号：产品版本走 `juejinshu/core/version.py`）
GENERATOR = "tools/factor_build.py 1"
#: 旁路目录与文件名（**只在资源库里加一个子目录**，不动既有文件）
ADJUST_DIR = "adjust"
TABLE_NAME = "factors.json"
REPORT_NAME = "build-report.json"

#: 本机兜底：v1 主 clone 的位置（与 `tools/exp.py` 的 `DEFAULT_V1_ROOT` 同一个口径）
DEFAULT_V1_ROOT = r"E:\ai_project\trader-pratice"
#: 本机兜底：原版离线包根（`stockdata/RIGHTS.*` 与 `stockdata/min5` 都在它下面）
DEFAULT_PACK_ROOT = r"E:\逸飞股票操盘训练工具多周期版"

EXIT_OK = 0
EXIT_RED = 1
EXIT_USAGE = 2

#: 报告里单列的票（规格点名的反复除权票）
NAMED_CODES = ("sh600519", "sh600000", "sz000001", "sz300750")

#: 「判据 A」读数超过它就点名（`open/ref − 1`）
LOUD_ERROR = 0.05

#: 股改窗口：这两年里的送股是对价，市场不按除权处理（`rights-format.md` §6.2）
REFORM_YEARS = (2005, 2007)
#: 「序列断点」判据：记录没说要摊薄（|ratio−1| < 0.30）而开盘自己跳了这么多——
#: A 股最大涨跌幅 20%，25% 已经不可能是一个正常交易日的走势
SERIES_BREAK_RATIO = 0.30
SERIES_BREAK_GAP = 0.25


# ---------------------------------------------------------------- 小工具

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _quantile(values: Sequence[float], q: float) -> float:
    """分位数：排序后第 `ceil(q×n)` 个（1 基，**上分位**，不插值）。

    不插值是为了让读数能被别人用「排序取第 k 个」原样复算 —— 中位数取 0.5 时就是上中位数，
    比插值略保守（对「中位 ≤1%」这种判据只会更严）。
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered), max(1, math.ceil(q * len(ordered)))) - 1]


def _stats(values: Sequence[float]) -> dict:
    if not values:
        return {"n": 0}
    return {"n": len(values),
            "median": round(_quantile(values, 0.5), 6),
            "p95": round(_quantile(values, 0.95), 6),
            "max": round(max(values), 6),
            "over_5pct": sum(1 for value in values if value > LOUD_ERROR)}


def _year_bucket(date: int) -> str:
    year = date // 10000
    if year <= 2004:
        return "2000-2004"
    if year <= 2007:
        return "2005-2007"
    if year <= 2014:
        return "2008-2014"
    return "2015+"


# ---------------------------------------------------------------- 定位

def resolve_pack_root(explicit: str | None) -> str | None:
    """`--pack-root` → `$JJS_PACK_ROOT` → `$YF_DATA_ROOT` → 本机兜底；都没有 → `None`。"""
    for raw in (explicit, os.environ.get("JJS_PACK_ROOT", ""),
                os.environ.get("YF_DATA_ROOT", ""), DEFAULT_PACK_ROOT):
        text = str(raw or "").strip()
        if text and os.path.isdir(text):
            return os.path.abspath(text)
    return None


def resolve_rights_root(pack_root: str | None, explicit: str | None = None) -> str | None:
    """除权记录所在目录（`<pack_root>/stockdata`）；哪条路都走不通 → `None`。"""
    for raw in (explicit, os.environ.get("JJS_RIGHTS_ROOT", ""), pack_root):
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            return rt.find_rights_dir(text)
        except rt.RightsFormatError:
            continue
    return None


def resolve_library(explicit: str | None, strict: bool) -> ResourceLibrary | None:
    """资源库：`--lib` → 四跳环境 → v1 主 clone（与 `tools/exp.py` 同一个第五跳）。"""
    if explicit:
        lib = ResourceLibrary.find(explicit)
        if lib is None and strict:
            raise SystemExit(_fail(f"--lib {explicit} 不是可用的资源库（缺 coverage.db）"))
        return lib
    lib = ResourceLibrary.find()
    if lib is not None:
        return lib
    v1_raw = os.environ.get("JJS_V1_ROOT", "").strip()
    fallback = Path(v1_raw) if v1_raw else Path(DEFAULT_V1_ROOT)
    return ResourceLibrary.find(fallback / "resource_lib")


def default_table_path(lib: ResourceLibrary | None, explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    if lib is not None:
        return lib.path / ADJUST_DIR / TABLE_NAME
    env = os.environ.get("JJS_ADJUST_DIR", "").strip()
    return Path(env or Path(_REPO) / "cache") / TABLE_NAME


# ---------------------------------------------------------------- 源包读价

@dataclass
class PackPrices:
    """按票读「某几天的开/收」：每次只 seek 两次 22 字节，不解整段 30 万根。

    逐日目录（`.idx` 里该票的第 2 段）按 `PackRef.offset/length` 直接回读；
    数据偏移相对 `.dat` 文件起点（与 `yifeipack.iter_day_bars` 同一个口径）。
    文件句柄按包缓存，收摊时关。
    """

    source: yp.PackSource
    _handles: dict[int, object] = field(default_factory=dict)

    def close(self) -> None:
        for handle in self._handles.values():
            try:
                handle.close()
            except OSError:
                pass
        self._handles.clear()

    def _open(self, pack: int, kind: str):
        key = (pack, kind)
        handle = self._handles.get(key)
        if handle is None:
            path = self.source.files[pack]
            handle = open(yp.dat_path(path) if kind == "dat" else path, "rb")
            self._handles[key] = handle
        return handle

    def spans(self, code: str) -> list[tuple[int, int, int, int]]:
        """`[(date, pack, offset, bars), …]`，按日期升序（跨包合并、同日取先出现的包）。"""
        rows: dict[int, tuple[int, int, int, int]] = {}
        for ref in self.source.refs(code):
            fh = self._open(ref.pack, "idx")
            fh.seek(ref.offset)
            blob = fh.read(ref.length)
            if len(blob) != ref.length:
                raise yp.PackFormatError(f"{self.source.files[ref.pack]}: 第 2 段读不全"
                                         f"（{len(blob)}/{ref.length}）")
            for i in range(len(blob) // yp.DAY_ENTRY):
                date, offset, bars = struct.unpack_from("<IIH", blob, i * yp.DAY_ENTRY)
                if date not in rows and bars:
                    rows[date] = (date, ref.pack, offset, bars)
        return sorted(rows.values())

    def read(self, pack: int, offset: int, bars: int) -> tuple[float, float]:
        """一天的 `(open, close)`：首根的开、末根的收（都不含任何复权）。"""
        fh = self._open(pack, "dat")
        fh.seek(offset)
        head = yp.unpack_bar(fh.read(yp.BAR_ENTRY))
        fh.seek(offset + (bars - 1) * yp.BAR_ENTRY)
        tail = yp.unpack_bar(fh.read(yp.BAR_ENTRY))
        return head[1], tail[4]


# ---------------------------------------------------------------- 落盘格式

def row_text(code: str, row: rt.FactorRow) -> str:
    """一行：`"sh600000": [head, [丢弃计数…], [[日期, 因子], …]]`（写与算摘要共用）。"""
    payload = json.dumps(row.as_row(), ensure_ascii=False, separators=(", ", ": "),
                         sort_keys=True)
    return f'  {json.dumps(code)}: {payload}'


def table_digest(base_date: int, source: dict, rows: Iterable[tuple[str, rt.FactorRow]]) -> str:
    """内容戳：schema + 基准日 + 源摘要 + 每一行（**不含时间**，所以是戳不是时间）。"""
    digest = hashlib.sha256()
    digest.update(f"{SCHEMA}\n{base_date}\n".encode("utf-8"))
    digest.update(json.dumps(source, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    for code, row in rows:
        digest.update(row_text(code, row).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def render_table(header: dict, rows: Sequence[tuple[str, rt.FactorRow]]) -> str:
    """整份表：头是常规 JSON，`adjust` 一票一行（可 diff、可 `json.load`）。"""
    head = dict(header)
    adjust = head.pop("adjust", {})
    lines = ["{"]
    for key, value in head.items():
        rendered = json.dumps(value, ensure_ascii=False, sort_keys=True)
        lines.append(f'  {json.dumps(key)}: {rendered},')
    lines.append('  "adjust": {')
    body = [row_text(code, row) for code, row in rows]
    lines.append(",\n".join(body))
    lines.append("  }" + ("," if adjust else ""))
    lines.append("}")
    return "\n".join(lines) + "\n"


def load_table_file(path: Path) -> dict:
    """读因子表（坏 JSON / 形状不对 → 抛 `rt.RightsFormatError`）。"""
    try:
        with path.open(encoding="utf-8") as fh:
            got = json.load(fh)
    except OSError as exc:
        raise rt.RightsFormatError(f"{path}: 读不动（{exc}）") from exc
    except ValueError as exc:
        raise rt.RightsFormatError(f"{path}: 不是合法 JSON（{exc}）") from exc
    if not isinstance(got, dict) or not isinstance(got.get("adjust"), dict):
        raise rt.RightsFormatError(f"{path}: 缺 adjust 段")
    return got


def rows_from_file(payload: dict) -> dict[str, rt.FactorRow]:
    out: dict[str, rt.FactorRow] = {}
    for code, row in sorted(payload["adjust"].items()):
        if not isinstance(row, list) or len(row) != 3:
            raise rt.RightsFormatError(f"{code}: 行应当是 [head, 丢弃计数, 断点]")
        out[code] = rt.row_from_parts(code, row[0], row[1], row[2])
    return out


# ---------------------------------------------------------------- 构建

@dataclass
class CodeResult:
    """一只票的构建结果（表里的行 + 报告要的读数）。"""

    code: str
    row: rt.FactorRow
    days: int = 0
    no_data: bool = False
    records: int = 0
    mismatch_bonus: int = 0    # 被价格闸丢掉的送转/配股型（股改对价、换股合并）
    mismatch_div: int = 0      # 被价格闸丢掉的派息型（市场不除权的特别分配）
    events: list[dict] = field(default_factory=list)   # 保留事件的读数
    dropped: list[dict] = field(default_factory=list)  # 被价格自校准丢掉的（报告要量级）


def build_code(code: str, table: rt.RightsTable | None, prices: "PackPrices",
               base_date: int) -> CodeResult:
    """一只票：解析 → 选事件 → 按日因子（+ 留证读数）。"""
    records = table.records_of(code) if table is not None else ()
    spans = prices.spans(code)
    days = [span[0] for span in spans]
    if not records:
        return CodeResult(code=code, row=rt.FactorRow(code=code, head=1.0, points=()),
                          days=len(days), no_data=not days)

    wanted: set[int] = set()
    for record in records:
        slot = bisect.bisect_left(days, record.date)
        if slot:
            wanted.add(days[slot - 1])
        wanted.add(record.date)
    quotes: dict[int, tuple[float, float]] = {}
    for date, pack, offset, bars in spans:
        if date in wanted:
            quotes[date] = prices.read(pack, offset, bars)
    closes = {date: value[1] for date, value in quotes.items()}
    plan = rt.select_events(records, days, closes)
    row = rt.factor_row(code, plan, base_date)

    events = []
    for event in plan.kept:
        quote = quotes.get(event.date)
        events.append({"date": event.date,
                       "err": None if quote is None else event.error_vs(quote[0]),
                       "open": None if quote is None else quote[0], "ref": event.ref,
                       "prev": event.prev_close, "ratio": event.ratio,
                       "record": event.record})
    # 报告只要「被价格自校准丢掉」的那批：它们的误差量级就是「不设这道闸会怎样」
    dropped = []
    bonus_dropped = div_dropped = 0
    for item in plan.dropped:
        if item.reason != "mismatch":
            continue
        if item.record.has_bonus:
            bonus_dropped += 1
        else:
            div_dropped += 1
        quote = quotes.get(item.record.date)
        slot = bisect.bisect_left(days, item.record.date)
        prev_close = closes.get(days[slot - 1]) if slot else None
        if quote is None or not prev_close:
            continue
        dropped.append({"date": item.record.date, "err": quote[0] / rt.ref_price(
            prev_close, item.record) - 1.0, "open": quote[0],
            "ref": rt.ref_price(prev_close, item.record), "prev": prev_close,
            "record": item.record})
    return CodeResult(code=code, row=row, days=len(days), records=len(records),
                      mismatch_bonus=bonus_dropped, mismatch_div=div_dropped,
                      events=events, dropped=dropped)


def group_events(results: Iterable[CodeResult], predicate) -> list[float]:
    """挑出满足条件的事件的 `|open/ref − 1|`（读数与因子无关，见 `rights.RightsEvent`）。"""
    out: list[float] = []
    for result in results:
        for event in result.events:
            if event["err"] is not None and predicate(result.code, event["record"]):
                out.append(abs(event["err"]))
    return out


def cohort_of(event: dict) -> str:
    """这个事件的读数**说的是不是因子的事**（三条互斥队列，规则先写死再算）。

    - `stock_reform`：股改年的送股（对价，市场不除权）→ 读数必然大，因子管不了；
    - `series_break`：记录没说要摊薄（`|ratio−1| < 0.30`）而开盘自己跳了 >25% ——
      A 股没有这么大的单日走势，只可能是**价格序列自己断了**（复牌/重整/源数据换标度）；
    - `served`：其余，读数就是「市场当天的价与记录推出来的价差多少」= 判据 A 的本来意思。
    """
    record = event["record"]
    if record.song and REFORM_YEARS[0] <= record.date // 10000 <= REFORM_YEARS[1]:
        return "stock_reform"
    prev, ref, open_price = event["prev"], event["ref"], event["open"]
    if prev and ref and open_price:
        flat = abs(ref / prev - 1.0) < SERIES_BREAK_RATIO
        jumped = abs(open_price / prev - 1.0) > SERIES_BREAK_GAP
        if flat and jumped:
            return "series_break"
    return "served"


COHORTS = ("served", "stock_reform", "series_break")


def cohort_stats(results: Iterable[CodeResult]) -> dict:
    buckets: dict[str, list[float]] = {name: [] for name in COHORTS}
    unquoted = 0
    for result in results:
        for event in result.events:
            if event["err"] is None:
                unquoted += 1
                continue
            buckets[cohort_of(event)].append(abs(event["err"]))
    out = {name: _stats(values) for name, values in buckets.items()}
    out["no_quote"] = {"n": unquoted}
    return out


def build_report(results: Sequence[CodeResult], header: dict,
                 lib: ResourceLibrary | None) -> dict:
    """构建报告：覆盖度 + 判据 A 的分组读数 + 埋不掉的已知边界（全部确定性排序）。"""
    by_code = {result.code: result for result in results}
    all_kept = [abs(event["err"]) for result in results for event in result.events
                if event["err"] is not None]
    all_dropped = [abs(item["err"]) for result in results for item in result.dropped]
    counts = {
        "codes": len(results),
        "with_events": sum(1 for result in results if result.row.events),
        "no_record": sum(1 for result in results if not result.records),
        "no_pack_data": sum(1 for result in results if result.no_data),
        "records": sum(result.records for result in results),
        "events": sum(result.row.events for result in results),
        "points": sum(len(result.row.points) for result in results),
        "dropped": {reason: sum(getattr(result.row.drops, reason) for result in results)
                    for reason in rt.DROP_REASONS},
        # 价格闸丢掉的记录按类型拆开：送转型（股改/换股）vs 派息型（市场不除权的特别分配）
        "mismatch_by_type": {
            "bonus": sum(result.mismatch_bonus for result in results),
            "dividend": sum(result.mismatch_div for result in results),
        },
    }
    groups = {
        "kept_all": _stats(all_kept),
        "kept_div_only": _stats(group_events(results, lambda _c, r: not r.has_bonus and r.div)),
        "kept_bonus_only": _stats(group_events(results, lambda _c, r: r.song and not r.div
                                               and not r.pei_r)),
        "kept_rights": _stats(group_events(results, lambda _c, r: bool(r.pei_r))),
        "kept_mixed": _stats(group_events(results, lambda _c, r: bool(r.song and r.div))),
        "kept_bonus_2005_2007": _stats(group_events(
            results, lambda _c, r: bool(r.song) and not r.div and 2005 <= r.date // 10000 <= 2007)),
        "dropped_price_mismatch": _stats(all_dropped),
    }
    buckets = {name: _stats(group_events(results,
                                        lambda _c, r, n=name: _year_bucket(r.date) == n))
               for name in ("2000-2004", "2005-2007", "2008-2014", "2015+")}
    named = []
    for code in NAMED_CODES:
        result = by_code.get(code)
        if result is None:
            continue
        errs = [abs(event["err"]) for event in result.events if event["err"] is not None]
        named.append({"code": code, "records": result.records, "events": result.row.events,
                      "points": len(result.row.points), "first_factor": result.row.head,
                      "days": result.days, "dropped": result.row.drops.as_tuple(),
                      "errors": _stats(errs)})
    worst = sorted(
        ({"code": result.code, "date": event["date"], "err": round(event["err"], 6),
          "song": event["record"].song, "div": event["record"].div,
          "pei_r": event["record"].pei_r, "pei_p": event["record"].pei_p}
         for result in results for event in result.events if event["err"] is not None),
        key=lambda item: (-abs(item["err"]), item["code"], item["date"]))[:20]
    big_song = sorted(
        ({"code": result.code, "date": event["record"].date,
          "song": event["record"].song, "div": event["record"].div}
         for result in results for event in result.events if event["record"].song > 20000),
        key=lambda item: (-item["song"], item["code"], item["date"]))
    return {
        "schema": SCHEMA,
        "generator": GENERATOR,
        "stamp": header.get("stamp"),
        "base_date": header.get("base_date"),
        "source": header.get("source"),
        "universe": header.get("universe"),
        "policy": header.get("policy"),
        "library": None if lib is None else {
            "path": str(lib.path),
            "daily_codes": len(lib.daily_ranges()),
            "minute_codes": len(lib.minute_ranges()),
            "trade_day_last": lib.trade_day_last(),
        },
        "counts": counts,
        "validation": {
            "metric": "|除权日开盘 / 交易所参考价 − 1|（与「折算后前收 vs 折算后开盘」等价，无量纲）",
            "quantile_rule": "上分位：排序后第 ceil(q×n) 个，不插值",
            "cohort_rule": {
                "served": "其余全部（读数是因子的事）",
                "stock_reform": f"{REFORM_YEARS[0]}–{REFORM_YEARS[1]} 且 song>0：股改对价，市场不除权",
                "series_break": f"|ref/prev − 1| < {SERIES_BREAK_RATIO} 且 |open/prev − 1| > "
                                f"{SERIES_BREAK_GAP}：价格序列自己断了（不是因子）",
            },
            "cohorts": cohort_stats(results),
            "groups": groups,
            "by_year": buckets,
            "named": named,
            "worst_kept": worst,
        },
        "known_edges": {
            "note": "埋不掉的已知边界，口径见 adr/0023 与 rights-format.md §6",
            "dropped_by_reason": counts["dropped"],
            "mismatch_over_50pct_codes": sorted(
                {result.code for result in results for item in result.dropped
                 if abs(item["err"]) > 0.5}),
            "big_song_records": big_song,
        },
    }


# ---------------------------------------------------------------- 校验

def check_table(payload: dict, rows: dict[str, rt.FactorRow],
                table: rt.RightsTable | None, lib: ResourceLibrary | None,
                base_date: int | None) -> tuple[list[str], list[str], list[str]]:
    """校验落盘的表：`(红, 跳过, 提示)`。**只读**，不写任何东西。

    红 = 表不可信（结构 / 内容戳 / 基准日 / 断点不是除权日 / 结构自洽式）；
    跳过 = 手边没有 RIGHTS 或库，那几项没法核；
    提示 = 诚实但不判红的事（**表比库旧**：回填期 `daily.db` 会长大，重跑一次即补上；
    缺行的票只是拿不到复权因子，不会算错数）。`--strict` 把「提示」也算红。
    """
    red: list[str] = []
    skipped: list[str] = []
    hints: list[str] = []
    header_source = payload.get("source") or {}
    if payload.get("schema") != SCHEMA:
        red.append(f"schema {payload.get('schema')!r} ≠ {SCHEMA!r}")
    if not rows:
        red.append("adjust 段是空的")
    stamp = table_digest(int(payload.get("base_date") or 0), header_source,
                         sorted(rows.items()))
    if payload.get("stamp") != stamp:
        red.append(f"内容戳对不上（表里 {str(payload.get('stamp'))[:12]}…，重算 {stamp[:12]}…）："
                   f"表被人手改过，或不是本工具产出的")
    stored_base = int(payload.get("base_date") or 0)
    if base_date is not None and stored_base != base_date:
        red.append(f"基准日 {stored_base} ≠ 期望 {base_date}")
    if lib is not None:
        latest = lib.trade_day_last()
        if latest is not None and stored_base != latest:
            red.append(f"基准日 {stored_base} ≠ 资源库最新交易日 {latest}"
                       f"（因子会随新数据漂移，不是冻结口径）")
        universe = set(lib.daily_ranges())
        outside = sorted(set(rows) - universe)
        if outside:
            red.append(f"表里有 {len(outside)} 只票不在库里（例：{outside[:3]}）")
        if payload.get("universe", {}).get("codes_limit") is None:
            missing = sorted(universe - set(rows))
            if missing:
                hints.append(f"表比库旧：库里有 {len(missing)} 只票没有因子行"
                             f"（例：{missing[:3]}）—— 重跑一次 tools/factor_build.py 即补上")
    else:
        skipped.append("库（无法核对基准日与覆盖集合）")

    if table is not None:
        stored = header_source.get("rights_records")
        if stored is not None and int(stored) != len(table.records):
            red.append(f"源记录数 {stored} ≠ 现读 {len(table.records)}（RIGHTS 换过？）")
        for code, row in sorted(rows.items()):
            records = table.records_of(code)
            if not records:
                if row.events or row.drops.total:
                    red.append(f"{code}: 没有除权记录却有 {row.events} 个断点 / "
                               f"{row.drops.total} 条丢弃")
                continue
            live = sum(1 for record in records if not record.is_placeholder)
            if row.events + row.drops.total != live:
                red.append(f"{code}: {row.events} 断点 + {row.drops.total} 丢弃 ≠ "
                           f"{live} 条有效记录（结构自洽式不成立）")
            known = {record.date for record in records if not record.is_placeholder}
            stray = [date for date, _value in row.points if date not in known]
            if stray:
                red.append(f"{code}: 断点日期 {stray[:3]} 不是该票的除权日")
    else:
        skipped.append("RIGHTS（无法核对断点日期、丢弃计数与结构自洽式）")
    return red, skipped, hints


# ---------------------------------------------------------------- 入口

def _fail(message: str) -> int:
    print(f"[环境] {message}", file=sys.stderr)
    return EXIT_USAGE


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="factor_build.py",
        description="扫全库出前复权旁路因子表（<资源库>/adjust/factors.json）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("## 这张票要回答什么")[0])
    parser.add_argument("--lib", default="", help="资源库目录（默认四跳 + v1 主 clone 兜底）")
    parser.add_argument("--pack-root", default="", help="原版离线包根（默认 $YF_DATA_ROOT → 本机兜底）")
    parser.add_argument("--rights-root", default="",
                        help="RIGHTS.IDX/DAT 所在目录（默认 --pack-root / stockdata）")
    parser.add_argument("--out", default="", help="因子表落盘位置（默认 <库>/adjust/factors.json）")
    parser.add_argument("--base-date", type=int, default=0,
                        help="复权基准日 YYYYMMDD（默认 = 资源库最新交易日）")
    parser.add_argument("--codes", default="", help="只做这几只票（逗号分隔）")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    parser.add_argument("--strict", action="store_true", help="--check 时把「跳过」也判红")
    parser.add_argument("--report", nargs="?", const="", default=None,
                        help="另落一份构建报告 JSON（缺省路径 <库>/adjust/build-report.json）")
    parser.add_argument("--events", default="", help="把逐事件读数写成 TSV（路径）")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    utf8_console()
    args = parse_args(argv)

    lib = resolve_library(args.lib, strict=True)
    pack_root = resolve_pack_root(args.pack_root)
    rights_root = resolve_rights_root(pack_root, args.rights_root)
    table_path = default_table_path(lib, args.out)
    base_date = int(args.base_date or 0)

    # --check：只读，先做（它不要求库 / RIGHTS 在手）
    if args.check:
        return run_check(args, table_path, lib, rights_root, base_date)

    if lib is None:
        return _fail("找不到资源库（--lib / $YF_RESOURCE_LIB / <数据根>/resource_lib / "
                     f"{DEFAULT_V1_ROOT}\\resource_lib 都不成立）")
    if rights_root is None:
        return _fail("找不到 RIGHTS.IDX（--rights-root / --pack-root / $YF_DATA_ROOT）")
    rights_table = rt.load_table(rights_root)
    base_date = base_date or lib.trade_day_last() or max(lib.calendar_values() or [0])
    if not base_date:
        return _fail("读不出资源库最新交易日（coverage.db 的 trade_day 与 calendar.json 都空）")

    if pack_root is None:
        return _fail("找不到原版离线包根（--pack-root / $YF_DATA_ROOT）")

    # 从这里往下会写 `<库>/adjust/factors.json`：登记「施工中」标记（票 01），
    # 别的车道撞上就退 2 —— 它们看到的红是这张表正在被换掉，不是产品缺陷。
    with build_marker.claim("factor_build", build_marker.command_line(), lib.path):
        return _build(args, lib, rights_table, rights_root, pack_root, base_date, table_path)


def _build(args: argparse.Namespace, lib, rights_table: rt.RightsTable, rights_root: str,
           pack_root: str, base_date: int, table_path: Path) -> int:
    """算表 → 落盘 → 判决。写模式的施工标记在 `main` 里裹着这一段。"""
    universe = sorted(lib.daily_ranges())
    codes = [code.strip() for code in args.codes.split(",") if code.strip()] or universe
    if args.codes:
        known = set(universe)
        unknown = [code for code in codes if code not in known]
        if unknown:
            print(f"[注意] {len(unknown)} 只票不在库的 daily_range 里：{unknown[:3]}", flush=True)

    say(f"资源库   {lib.path}")
    say(f"除权记录 {rights_root}  （{rights_table.entries} 只 / {len(rights_table.records)} 条）")
    say(f"源包     {pack_root}")
    rule(f"构建 {len(codes)} 只票 · 基准日 {base_date}")
    results, pack_meta = build_all(codes, rights_table, pack_root, base_date)

    header = make_header(results, rights_table, rights_root, pack_meta, base_date,
                         codes_limit=None if not args.codes else len(codes))
    rows = sorted((result.code, result.row) for result in results)
    text = render_table(header, rows)
    write_text_atomic(table_path, text)
    say(f"因子表   {table_path}  （{len(text.encode('utf-8'))} 字节）")

    report = build_report(results, header, lib)
    if args.report is not None:
        report_path = Path(args.report) if args.report else table_path.parent / REPORT_NAME
        write_text_atomic(report_path, json.dumps(report, ensure_ascii=False, indent=1,
                                                  sort_keys=True) + "\n")
        say(f"构建报告 {report_path}")
    if args.events:
        rows_tsv = render_events(results)
        write_text_atomic(Path(args.events), rows_tsv)
        say(f"事件读数 {args.events}  （{rows_tsv.count(chr(10)) - 1} 行）")

    print_summary(report)
    served = report["validation"]["cohorts"]["served"]
    if served.get("median", 0.0) > 0.01 or served.get("p95", 0.0) > 0.03:
        print(f"[红] 判据 A 超阈（可服务队列 n={served.get('n')}）："
              f"中位 {100 * served.get('median', 0):.2f}%（要求 ≤1%）、"
              f"p95 {100 * served.get('p95', 0):.2f}%（要求 ≤3%）—— 表已落盘，但这个读数不该被放过",
              file=sys.stderr)
        return EXIT_RED
    return EXIT_OK


def build_all(codes: Sequence[str], rights_table: rt.RightsTable, pack_root: str,
              base_date: int) -> tuple[list[CodeResult], dict]:
    """逐票构建（源包只扫一次；每票只读需要的那两天），顺带取包集合的指纹。"""
    source = yp.PackSource(pack_root)
    source.scan()
    pack_meta = {
        "min5_packs": len(source.files),
        "min5_fingerprint_sha256": _sha256(
            json.dumps([list(item) for item in source.fingerprint()],
                       sort_keys=True).encode("utf-8")),
    }
    prices = PackPrices(source=source)
    results: list[CodeResult] = []
    try:
        for index, code in enumerate(codes, 1):
            results.append(build_code(code, rights_table, prices, base_date))
            if index % 500 == 0 or index == len(codes):
                say(f"  … {index}/{len(codes)}")
    finally:
        prices.close()
        source.close()
    return results, pack_meta


def make_header(results: Sequence[CodeResult], rights_table: rt.RightsTable, rights_root: str,
                pack_meta: dict, base_date: int, codes_limit: int | None) -> dict:
    """表的头（全部可复算：字节数、摘要、计数、口径常量）。"""
    source = {
        "rights_idx_bytes": os.path.getsize(os.path.join(rights_root, "RIGHTS.IDX")),
        "rights_idx_sha256": _sha256_file(os.path.join(rights_root, "RIGHTS.IDX")),
        "rights_dat_bytes": os.path.getsize(os.path.join(rights_root, "RIGHTS.DAT")),
        "rights_dat_sha256": _sha256_file(os.path.join(rights_root, "RIGHTS.DAT")),
        "rights_entries": rights_table.entries,
        "rights_records": len(rights_table.records),
        "rights_placeholders": sum(1 for record in rights_table.records if record.is_placeholder),
        "min5_packs": pack_meta["min5_packs"],
        "min5_fingerprint_sha256": pack_meta["min5_fingerprint_sha256"],
    }
    header = {
        "schema": SCHEMA,
        "generator": GENERATOR,
        "base_date": base_date,
        "source": source,
        "universe": {"source": "daily.db/daily_range", "codes": len(results),
                     "codes_limit": codes_limit},
        "policy": {"formula": "f(d) = ∏{ ref_e / prev_e : d < e <= base_date }",
                   "ex_date_boundary": "除权日当天用新因子（e > d 严格大于）",
                   "price_mismatch": rt.PRICE_MISMATCH,
                   "prev_ref_max": rt.PREV_REF_MAX},
        "counts": {"with_events": sum(1 for result in results if result.row.events),
                   "no_record": sum(1 for result in results if not result.records),
                   "points": sum(len(result.row.points) for result in results)},
    }
    rows = sorted((result.code, result.row) for result in results)
    header["stamp"] = table_digest(base_date, source, rows)
    return header


def render_events(results: Sequence[CodeResult]) -> str:
    """逐事件读数（TSV）：票 / 日期 / 送转 / 派息 / 配股 / 配股价 / 前收 / ref / 开盘 / 误差。"""
    lines = ["code\tdate\tsong\tdiv\tpei_r\tpei_p\tprev\tref\topen\terr_open"]
    for result in results:
        for event in result.events:
            record = event["record"]
            lines.append("\t".join(str(item) for item in (
                result.code, event["date"], record.song, record.div, record.pei_r,
                record.pei_p, f"{event['prev']:.4f}", f"{event['ref']:.4f}",
                "" if event["open"] is None else f"{event['open']:.4f}",
                "" if event["err"] is None else f"{event['err']:.6f}")))
    return "\n".join(lines) + "\n"


def print_summary(report: dict) -> None:
    counts = report["counts"]
    groups = report["validation"]["groups"]
    rule("读数")
    say(f"票 {counts['codes']} 只（有事件 {counts['with_events']} / 无记录 {counts['no_record']} / "
        f"无源包行情 {counts['no_pack_data']}）· 断点 {counts['points']} · 丢弃 {counts['dropped']}")
    for name, stats in report["validation"]["cohorts"].items():
        if not stats.get("n"):
            say(f"  {name:<22} n=0")
            continue
        if "median" not in stats:
            say(f"  {name:<22} n={stats['n']}")
            continue
        say(f"  {name:<22} n={stats['n']:<6} 中位 {100 * stats['median']:.2f}%  "
            f"p95 {100 * stats['p95']:.2f}%  最大 {100 * stats['max']:.2f}%  "
            f">5%：{stats['over_5pct']}")
    for name in ("kept_all", "kept_div_only", "kept_bonus_only", "kept_rights", "kept_mixed",
                 "kept_bonus_2005_2007", "dropped_price_mismatch"):
        stats = groups[name]
        if not stats.get("n"):
            say(f"  {name:<22} n=0")
            continue
        say(f"  {name:<22} n={stats['n']:<6} 中位 {100 * stats['median']:.2f}%  "
            f"p95 {100 * stats['p95']:.2f}%  最大 {100 * stats['max']:.2f}%  "
            f">5%：{stats['over_5pct']}")
    for item in report["validation"]["named"]:
        stats = item["errors"]
        if not stats.get("n"):
            say(f"  {item['code']} 事件 {item['events']}（无读数）")
            continue
        say(f"  {item['code']} 记录 {item['records']} → 事件 {item['events']}，"
            f"f(首日) {item['first_factor']:.6f}，中位 {100 * stats['median']:.3f}%，"
            f"最大 {100 * stats['max']:.2f}%")


def run_check(args: argparse.Namespace, table_path: Path, lib: ResourceLibrary | None,
              rights_root: str | None, base_date: int) -> int:
    """`--check`：结构 + 内容戳 + （能拿到就）RIGHTS / 库的交叉核对。"""
    if not table_path.is_file():
        print(f"[红] 没有因子表：{table_path}（先跑一次 python tools\\factor_build.py）",
              file=sys.stderr)
        return EXIT_RED
    try:
        payload = load_table_file(table_path)
        rows = rows_from_file(payload)
    except rt.RightsFormatError as exc:
        print(f"[红] {exc}", file=sys.stderr)
        return EXIT_RED
    rights_table = None
    if rights_root is not None:
        try:
            rights_table = rt.load_table(rights_root)
        except (rt.RightsFormatError, OSError) as exc:
            print(f"[红] RIGHTS 读不动：{exc}", file=sys.stderr)
            return EXIT_RED
    red, skipped, hints = check_table(payload, rows, rights_table, lib, base_date or None)
    for line in skipped:
        print(f"[跳过] {line}")
    for line in hints:
        print(f"[提示] {line}")
    if args.strict:
        if skipped:
            red.append(f"--strict：有 {len(skipped)} 项没法核（{skipped}）")
        red.extend(hints)
    rule(f"校验 {table_path.name}")
    say(f"schema {payload.get('schema')} · 基准日 {payload.get('base_date')} · "
        f"票 {len(rows)} · 断点 {sum(row.events for row in rows.values())} · "
        f"字节 {table_path.stat().st_size}")
    say(f"内容戳 {str(payload.get('stamp'))[:16]}…")
    if red:
        for line in red:
            print(f"[红] {line}", file=sys.stderr)
        return EXIT_RED
    say("红 0")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

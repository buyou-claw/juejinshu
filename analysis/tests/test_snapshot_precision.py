# -*- coding: utf-8 -*-
"""票 02 · 快照浮点收敛（`tablet-p1`）：**派生曲线** ≤3 位小数，其余一个字节都不动。

票 21 把 `chart.bars[].o/h/l/c/v` 从这条收敛里拿掉了（数值全精度，只有文本按
`core/format.py` 取位）—— 所以本文件现在钉的是：柱子线上 == provider 原值、指标仍 ≤3 位。

判据（`.scratch/tablet-p1/issues/02-快照浮点收敛.md` 的六条，票 21 改第 1/2 条）：

1. `chart.bars[*].o/h/l/c/v` 的**响应文本** == 组装结果（一位都不许少，票 21）；
2. `chart.indicators` 下所有数值 ≤3 位（票 02 原样）；
3. `account` / `trades` / `settlement` / `settings` / `session` 与瘦身前逐字段相等
   （数字按字面相等：两份都是 `json.dumps` 的 `repr`，一个字节都不许动）；
4. 整数体量不写成多余小数位（`1000.0` 可以，`1000.000` / `1000.00` 不行）；
5. 最坏情况（跨度填满资源库、MA + MACD）raw ≤400 KiB；
6. 走的是「序列化前的纯函数」：`api.snapshot()`（provider 原值）仍是长浮点，只有线上字节收敛
   —— 于是 `domain` 层单测的期望值一行都不用改（票 21 之后这句只对指标成立，柱子线上就是原值）。

量尺只有一条：**真内核的线上字节**。这里起 `server.KernelServer`（同进程、不起浏览器），
按「一个 `Accept-Encoding` 头都不带」拉 `/api/snapshot` —— 与
`analysis.uiapp.App.snapshot_wire(accept_encoding=None)` 同一个契约，但不必为一次字节测量
付 2 s 的 Edge 启停，用例因此留在 `kernel` 层（`fast` 车道）。票 03 加 gzip 之后，
「不带 `Accept-Encoding` 拿原文」这条路必须原样保留（本文件的 `_snapshot_wire` 断言了这一点）。

**数字 token 怎么读**：`json.loads(text, parse_float=str, parse_int=str)` —— 数字在文本里
长什么样就原样留在字符串里（`json` 模块不会先把它们变成 float），再用正则扫小数位。
既没有「解析后再格式化回去」，也不靠手写 JSON 括号扫描。

**最坏情况的构造**：日线按真资源库的 float32 精度造数（`data/resource.py` 的 `<5f`），
窗口从 `blind.WARMUP + 1` 起、跨度填满整条库，所以画面上是 1902 根 K 线（1780 个交易日的
窗口 + 左侧 122 根上下文），指标默认 MA + MACD —— 与 `spec.md`「最坏 1780 根」同一件事。

报告：`python analysis\\tests\\test_snapshot_precision.py` 会重写
`analysis/reports/snapshot_size.json`（实测数字；pytest 跑它时不会写盘）。
"""
from __future__ import annotations

import json
import platform
import random
import re
import struct
import sys
import tempfile
import time
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Iterable

import pytest

from juejinshu.data.pack import Bar
from juejinshu.domain import blind, indicators
from juejinshu.kernel import api, bridge, server
from juejinshu.kernel.providers import live

pytestmark = pytest.mark.kernel

#: 收敛到几位（票面判据：≤3；`spec.md` 的「接口与契约」）
DECIMALS = 3
#: 最坏情况的窗口交易日数（`spec.md` 的 1780 根）
WINDOW_DAYS = 1780
#: 画面上的 K 线根数 = 窗口 + 左侧上下文（`blind.window_start_range` 的 low = WARMUP+1）
TOTAL_BARS = WINDOW_DAYS + blind.WARMUP + 1
#: 同一 seed 才谈得上「同一局」比较（票面对体积判据的要求）
SEED = 20260101
CODE = "sh600000"
#: 最坏情况的 raw 预算（`spec.md`：最坏 ≤400 KiB 原始）
RAW_BUDGET_BYTES = 400 * 1024
#: 规格里的估算：3 位小数后约 48.7%（745 → 363 KiB）。票 21 之前实测 0.36 上下，按 0.60 留余量；
#: 票 21 把柱子从收敛里拿掉之后，这条比值只剩「指标那一段」（实测 64.0%），限值 0.72。
#: 只增不减就是回退（这条同时挡住「收敛悄悄失效」）。
SIZE_RATIO_LIMIT = 0.72
#: 一张快照里只收敛这两处（`spec.md` 的「接口与契约」）
PROTECTED_SECTIONS = ("account", "trades", "settlement", "settings", "session")
BAR_KEYS = ("o", "h", "l", "c", "v")

#: 数字 token（`parse_float=str` 读出来的那些）；`(?:\.(\d+))?` 捕小数位
NUMBER_RE = re.compile(r"-?\d+(?:\.(\d+))?(?:[eE][-+]?\d+)?$")
#: 直接扫文本用的（只在「夹具真的有长浮点」这类体检上用）
TEXT_NUMBER_RE = re.compile(r"-?\d+\.(\d+)")

#: gzip 侧**不随数据走、随 zlib 构建走**：同一份文本换个 Python/zlib 就是另一个字节数
#: （2026-11-28 实测：3.12.14 + zlib 1.3.2 是 69558 B；3.14.7 + zlib 1.3.1.zlib-ng 是 71286 B，
#: 各自连跑两次都稳定 —— 差的是**压缩实现**，不是我们这份文本）。
#: 这三条都是 **level 6**（当时报告写死 6）；线上是 `server.GZIP_LEVEL = 4`，所以它们只用来
#: 展示「换 zlib 构建会差几千字节」这件事，报告主体（`after_bytes` / `before_bytes`）走线上级别
#: （评审 S11：原来报告用 6、线上用 4，两个数并列极易误读）。
GZIP_SAMPLES: tuple[dict[str, Any], ...] = (
    {"python": "3.12.14", "zlib": "1.3.2", "level": 6, "gzip_after_bytes": 69558},
    {"python": "3.14.7", "zlib": "1.3.1.zlib-ng", "level": 6, "gzip_after_bytes": 71286},
)


# ---------------------------------------------------------------- 夹具：真资源库的精度

def _f32(value: float) -> float:
    """float32 → Python float：`10.0` 会变成 `10.000000000000002` 那种真库位数。"""
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _dates(n: int, first: int = 20100104) -> list[int]:
    import datetime

    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out: list[int] = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def _bars(n: int = TOTAL_BARS) -> list[Bar]:
    """`n` 根日线：价格是 float32 精度（17 位浮点），量是**整数值的浮点**（`39837.0`）。"""
    rng = random.Random(SEED)
    prev = _f32(10.0)
    rows: list[Bar] = []
    for date in _dates(n):
        move = rng.uniform(-0.05, 0.05)
        close = _f32(prev * (1.0 + move))
        rows.append(Bar(date, 0, _f32(prev * (1.0 + move / 2.0)),
                        _f32(max(prev, close) * 1.013), _f32(min(prev, close) * 0.988),
                        close, float(rng.randint(800, 90000)), prev, 1))
        prev = close
    return rows


class FakeLib:
    """`blind.pick` / `DirectoryPack` 要的三个口（与 `test_periods_chart.FakeLib` 同形）。"""

    def __init__(self, rows: list[Bar] | None = None, code: str = CODE) -> None:
        self._rows = list(rows if rows is not None else _bars())
        self._code = code
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self._code, "name": "测试股", "market": "sh"}]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._rows) if code == self._code else []

    def minute_bars(self, code: str, day: Any = None,
                    start: Any = None, end: Any = None) -> list[Bar]:
        return []


def _context(root: Path) -> api.KernelContext:
    return api.KernelContext(root=root, resource_lib=FakeLib(_bars()), seed=SEED)


def _open(ctx: api.KernelContext, span_days: int = TOTAL_BARS) -> None:
    bridge.dispatch(ctx, "train.start", {
        "cash": 100000, "span_days": span_days, "allow_short": False,
        "hide_date": True, "hide_name": True, "random_pick": False, "symbol": CODE,
    })


def _advance_to_end(ctx: api.KernelContext) -> None:
    session = live.current_session(ctx)
    guard = 0
    while not session.expired:
        bridge.dispatch(ctx, "replay.next", {})
        guard += 1
        assert guard <= TOTAL_BARS + 8, "推不到窗口终点：夹具坏了"


def _round_trip_and_settle(ctx: api.KernelContext) -> None:
    """造出成交与结算（`settlement` 非空）——护栏要比较的不是两片空数组。"""
    session = live.current_session(ctx)
    for _ in range(3):
        bridge.dispatch(ctx, "replay.next", {})
    session.submit_order("buy", 1000, session.price())
    for _ in range(2):
        bridge.dispatch(ctx, "replay.next", {})
    session.submit_order("sell", 1000, session.price())
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})


# ---------------------------------------------------------------- 量尺：线上字节

def _snapshot_wire(port: int) -> tuple[str, int]:
    """`GET /api/snapshot`，**一个 `Accept-Encoding` 头都不带**：拿原文 + 线上字节数。

    与 `App.snapshot_wire(accept_encoding=None)` 同一个契约。响应头里出现
    `Content-Encoding` 就说明「原文」这条路被谁动了（票 03 只该在客户端**要**压缩时才压）。
    """
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/snapshot")
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=20) as resp:
        wire = resp.read()
        encoding = (resp.headers.get("Content-Encoding") or "").strip().lower()
        elapsed = (time.monotonic() - started) * 1000.0
    assert not encoding, f"没带 Accept-Encoding 却回了 Content-Encoding={encoding!r}"
    assert resp.status == 200, f"/api/snapshot 状态码 {resp.status}"
    assert elapsed < 5000, f"一帧快照要了 {elapsed:.0f} ms"
    return wire.decode("utf-8"), len(wire)


class Kernel:
    """真内核（同进程）+ 它的地址；`stop()` 收摊。"""

    def __init__(self, ctx: api.KernelContext) -> None:
        self.ctx = ctx
        self.srv = server.KernelServer(ctx=ctx)
        self.srv.start()

    def wire(self) -> tuple[str, int]:
        return _snapshot_wire(self.srv.port)

    def stop(self) -> None:
        self.srv.shutdown()


def _kernel(ctx: api.KernelContext) -> Kernel:
    return Kernel(ctx)


# ---------------------------------------------------------------- token 工具

def _doc(text: str) -> Any:
    """响应文本 → 结构，**数字保持文本原样**（`json` 不把它们变成 float）。"""
    return json.loads(text, parse_float=str, parse_int=str)


def _decimals(token: Any) -> int:
    """token 的小数位（正则扫；整数字面量算 0 位，科学计数法看尾数）。"""
    match = NUMBER_RE.match(str(token))
    assert match is not None, f"不是数字 token：{token!r}"
    return len(match.group(1) or "")


def _number_tokens(obj: Any, path: str = "") -> Iterable[tuple[str, str]]:
    """递归找出所有数字 token（`(路径, token)`）。"""
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _number_tokens(value, f"{path}.{key}" if path else str(key))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            yield from _number_tokens(value, f"{path}[{index}]")
    elif NUMBER_RE.match(str(obj)) is not None and isinstance(obj, str):
        yield path, obj


def _max_decimals(text: str) -> int:
    """文本里最长的那个小数位（体检用：证明夹具 / provider 一侧真有长浮点）。"""
    return max((len(match.group(1)) for match in TEXT_NUMBER_RE.finditer(text)), default=0)


def _repr_token(value: Any) -> str:
    """`float` → 它的 JSON 文本形态（与 `json.dumps` 同一份 `repr`）。"""
    return json.dumps(value)


# ---------------------------------------------------------------- 夹具

def _is_integral(token: str) -> bool:
    """token 的值是不是整数（`39837.0` / `39837.000` 都算 —— 只看值，不看写法）。"""
    fraction = NUMBER_RE.match(str(token)).group(1) or ""
    return set(fraction) <= {"0"}


def _graphic_tokens(doc: Any) -> list[str]:
    """`chart.bars[].o/h/l/c/v` + `chart.indicators` 里的全部数字 token。"""
    chart = doc["chart"]
    return ([row[key] for row in chart["bars"] for key in BAR_KEYS]
            + [token for _path, token in _number_tokens(chart["indicators"])])


def _max_token_decimals(tokens: Iterable[str]) -> int:
    return max((_decimals(token) for token in tokens), default=0)


@pytest.fixture()
def worst(tmp_path):
    """最坏情况：跨度填满整条库 → 1902 根 K 线，MA + MACD，推到末根。"""
    ctx = _context(tmp_path / "run")
    _open(ctx)
    _advance_to_end(ctx)
    kernel = _kernel(ctx)
    try:
        yield kernel
    finally:
        kernel.stop()


# ---------------------------------------------------------------- 判据 1/2：小数位

def test_bars_reach_the_wire_bit_for_bit_while_indicators_stay_rounded(worst):
    """瘦身只发生在序列化之前，且**只落在派生曲线**上（票 02 立、票 21 收窄）。

    票 21 之前这条钉的是「图形数据线上 ≤3 位」；现在钉的是更硬的一件事：
    **`chart.bars[]` 线上与组装结果逐字相等**（一位都不许少），`chart.indicators.*` 仍 ≤3。
    为什么必须这样：柱子的 `c` 就是成交价的来源，一取整，「图上那根」与「账上那笔」就是
    两个数（`test_minute_marker_ui` 的 3.0506341312481666 ≠ 3.051）。口径见 `docs/03` §4。

    这一条同时钉住判据 6（不改 provider 返回值 / `domain` 单测的期望值不用改）。
    """
    local = _doc(json.dumps(api.snapshot(worst.ctx), ensure_ascii=False))
    assert _max_token_decimals(_graphic_tokens(local)) > DECIMALS, \
        "夹具里没有长浮点：这条用例什么都没测到"

    text, _length = worst.wire()
    wire = _doc(text)
    for key in BAR_KEYS:
        assert [row[key] for row in wire["chart"]["bars"]] == \
               [row[key] for row in local["chart"]["bars"]], (
            f"`chart.bars[].{key}` 在线上被改过：组装层与线上不是同一份数（票 21："
            f"数值全精度，只有文本按 `core/format.py` 取位）")
    indicator_tokens = [token for _path, token in _number_tokens(wire["chart"]["indicators"])]
    assert _max_token_decimals(indicator_tokens) <= DECIMALS, (
        f"线上指标仍有 {_max_token_decimals(indicator_tokens)} 位小数")


def test_bar_ohlcv_tokens_are_the_provider_value_verbatim(worst):
    """`chart.bars[*].o/h/l/c/v`：线上 token 就是 provider 那一个 float（不取整、不改写）。

    票 19：`chart.bars` 是一帧的图元（一列最多盖 `chart.frame.every` 根），
    所以「画面上的根数」读 `chart.frame.total`，`len(rows)` 读的是图元个数。
    票 21：图元里的价位全精度 —— 判据从「小数位 ≤3」换成「线上 == provider 原值」。
    """
    text, _length = worst.wire()
    chart = _doc(text)["chart"]
    rows = chart["bars"]
    assert int(chart["frame"]["total"]) == TOTAL_BARS, f"画面上的 K 线根数不对：{len(rows)}"
    assert len(rows) == int(chart["frame"]["bars"]), "图元个数与 frame 对不上"
    assert len(rows) <= live.FRAME_COLUMNS + 2, "一帧的图元数超屏宽（票 19）"
    assert _max_decimals(json.dumps(
        [bar.close for bar in live.current_session(worst.ctx).bars], ensure_ascii=False)
    ) > DECIMALS, "夹具的收盘价本来就是短的：这条用例什么都没测到"

    local = _doc(json.dumps(api.snapshot(worst.ctx), ensure_ascii=False))["chart"]["bars"]
    for index, row in enumerate(rows):
        assert sorted(row) == ["c", "h", "l", "o", "t", "v"], "快照字段形状不许变"
        for key in BAR_KEYS:
            assert row[key] == local[index][key], (
                f"第 {index} 个图元的 {key} 被改写了：线上 {row[key]!r}、"
                f"组装层 {local[index][key]!r}")

    typed = json.loads(text)["chart"]["bars"]        # 类型单独判：小数位只认 token
    assert all(isinstance(row[key], (int, float)) for row in typed for key in BAR_KEYS), \
        "图形数据的类型变成了字符串：字段类型不许变"
    assert _max_decimals(json.dumps([row["c"] for row in typed])) > DECIMALS, \
        "线上收盘价又变回短小数了：`slim()` 是不是把柱子又收回去了？"


def test_indicator_numbers_carry_at_most_three_decimals(worst):
    """`chart.indicators` 下所有数值（含两组序列）同样 ≤3 位。"""
    session = live.current_session(worst.ctx)
    source = indicators.compute("MACD", session.bars)["series"]
    assert max(_decimals(_repr_token(value)) for line in source.values()
               for value in line if value is not None) > DECIMALS, \
        "指标源头本来就是短的：这条用例什么都没测到"

    text, _length = worst.wire()
    got = _doc(text)["chart"]["indicators"]
    assert (got["main"], got["sub"]) == ("MA", "MACD"), "最坏情况该是 MA + MACD"
    tokens = list(_number_tokens(got))
    assert len(tokens) > 2 * TOTAL_BARS, f"指标数值太少（{len(tokens)} 个）：序列没进快照？"

    bad = [(path, token) for path, token in tokens if _decimals(token) > DECIMALS]
    assert not bad, f"{len(bad)} 个指标数值超过 {DECIMALS} 位小数：{bad[:5]}"


def _repr_token(value: Any) -> str:
    """`float` → 它的 JSON 文本形态（与 `json.dumps` 同一份 `repr`）。"""
    return json.dumps(value)


# ---------------------------------------------------------------- 判据 3：其余分区不动

def test_account_trades_settlement_settings_and_session_are_byte_identical(tmp_path):
    """账目 / 成交 / 结算 / 设置 / 会话：与瘦身前**逐字段字面相等**（一个字节都不许动）。"""
    ctx = _context(tmp_path / "run")
    _open(ctx, span_days=313)
    _round_trip_and_settle(ctx)
    kernel = _kernel(ctx)
    try:
        text, _length = kernel.wire()
    finally:
        kernel.stop()

    raw = json.dumps(api.snapshot(ctx), ensure_ascii=False)
    got, want = _doc(text), _doc(raw)
    assert got["trades"], "这一帧没有成交：护栏在比较两片空数组"
    assert got["settlement"], "这一帧没有结算：护栏少了一块"

    for key in PROTECTED_SECTIONS:
        assert got[key] == want[key], f"{key} 被瘦身动了（数字按字面比）"

    long_tokens = [(f"{key}:{path}", token) for key in PROTECTED_SECTIONS
                   for path, token in _number_tokens(got[key]) if _decimals(token) > DECIMALS]
    assert long_tokens, (
        "这几个分区里没有长浮点：`==` 相等证明不了「没被顺手取整」——"
        "把会话里的 float32 价位漏掉了？")


# ---------------------------------------------------------------- 判据 4：整数不补零

def test_integer_values_do_not_gain_padding_decimals(worst):
    """整数体量保持 `1000.0` 这种最短形态：不许出现 `1000.000` / `1000.00`。"""
    text, _length = worst.wire()
    chart = _doc(text)["chart"]
    rows = chart["bars"]
    integral = [row["v"] for row in rows if _is_integral(row["v"])]
    assert len(integral) == len(rows), "夹具里的量不是整数体量：这条用例什么都没测到"

    padded: list[tuple[str, str]] = []
    for row in rows:
        for key in BAR_KEYS:
            fraction = NUMBER_RE.match(row[key]).group(1) or ""
            if len(fraction) > 1 and set(fraction) == {"0"}:
                padded.append((key, row[key]))
    assert not padded, f"{len(padded)} 个数值被补成了整位小数：{padded[:5]}"


# ---------------------------------------------------------------- 判据 5：体积

def _raw_bytes_of_locally_built_snapshot(ctx: api.KernelContext) -> int:
    """同一份状态、同一序列化设置下的「收敛前」字节数（provider 原值的 `json.dumps`）。"""
    return len(json.dumps(api.snapshot(ctx), ensure_ascii=False).encode("utf-8"))


def test_worst_case_raw_bytes_stay_within_the_budget(worst):
    """最坏情况 raw ≤400 KiB，且必须真的比收敛前小一大截（同一 seed / 跨度 / 指标组合）。

    票 19 之后「最狠的那一帧」（5 分钟档几万根）由 `test_snapshot_budget.py` 守；
    这一条钉的是日线 1 902 根那一帧与「收敛前 → 收敛后」的比值。
    """
    before = _raw_bytes_of_locally_built_snapshot(worst.ctx)
    text, length = worst.wire()

    assert before > 200 * 1024, (
        f"夹具不够狠：收敛前只有 {before} B（{before / 1024:.1f} KiB）")
    assert length == len(text.encode("utf-8")), "线上字节与解出来的文本对不上（有编码？）"
    assert length <= RAW_BUDGET_BYTES, (
        f"最坏情况 raw {length} B（{length / 1024:.1f} KiB）超过预算 "
        f"{RAW_BUDGET_BYTES} B（400 KiB）")
    # 票 21：柱子不再走收敛，这条比值量的是**指标那一段**省下来的字节
    # （收敛前 = 全精度柱子 + 全精度指标；收敛后 = 全精度柱子 + 3 位指标）。
    # 实测 189474 / 295835 = 64.0%，限值放到 72%（=「指标收敛至少省 28%」）。
    # 它仍然有牙齿：把 `slim()` 整条删掉 → 比值 100%，这里当场红。
    assert length <= before * SIZE_RATIO_LIMIT, (
        f"只从 {before} B 收到 {length} B（{length / before:.1%}），"
        f"没到实测的量级（≤{SIZE_RATIO_LIMIT:.0%}：指标收敛那一段还在不在？）")


# ---------------------------------------------------------------- 报告（不在 pytest 里跑）

def measure_worst_case() -> dict[str, Any]:
    """最坏情况的一份实测（收敛前 / 收敛后 / 帧曲线 / gzip 参考），给 `analysis/reports/snapshot_size.json`。

    可复现性的口径（2026-11-28 订正，t03 实测踩到）：

    * **raw 侧**（`before` / `after` / `frames` / `decimals`）只取决于数据与小数位，
      同一夹具、同一解释器逐字节可复现；夹具根目录因此用**固定名字**
      （`tempfile.gettempdir()/jjs-snapshot-size-fixture`）—— `records_dir` 这类绝对路径会进快照，
      随机后缀会让字节数跟着抖。代价是同一台机上不能并行跑两份本测量（罕见，重跑即得）。
    * **gzip 侧随 zlib 构建浮动**（同一份文本：zlib 1.3.2 → 69558 B，zlib-ng 1.3.1 → 71286 B，
      都是 level 6 的旧读数，只作构建差异的对照），所以它只作量级参考，判据只看 raw。
      报告主体现在用**线上同一级别** `server.GZIP_LEVEL`（评审 S11：原来写死 6，与线上 4
      并列会让人把 72.0 KiB 读成线上的数）。
    * **可复现的口径 = 「同一数据根下逐字节可复现」**（评审 S10）：快照里有四处根目录派生的
      绝对路径串（`home.records_dir` / `settings.records_dir` / `settings.theme_export_default` /
      `tools.orig_detail.path`），换根目录就换字节 —— 四份历史读数 270956 / 270972 / 270980 /
      270996 差的就是它们。报告因此记下这一次的 `records_dir` 长度（34–79 字符量级）。
    """
    import gzip
    import shutil

    root = Path(tempfile.gettempdir()) / "jjs-snapshot-size-fixture"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    ctx = _context(root / "run")
    _open(ctx)
    session = live.current_session(ctx)
    kernel = _kernel(ctx)
    frames: list[dict[str, int]] = []
    text, length = "", 0
    try:
        # 帧曲线：开出窗口后、1/4、1/2、3/4、末根各拉一次（同一局、同一 seed）
        for numerator, denominator in [(0, 1), (1, 4), (1, 2), (3, 4), (1, 1)]:
            target = session.start_index + int(
                round((session.stop_index - session.start_index) * numerator / denominator))
            while session.cursor < target:
                bridge.dispatch(ctx, "replay.next", {})
            text, length = kernel.wire()
            frames.append({"bars": len(_doc(text)["chart"]["bars"]),
                           "raw_bytes": length})
    finally:
        kernel.stop()
    before = _raw_bytes_of_locally_built_snapshot(ctx)
    raw_text = json.dumps(api.snapshot(ctx), ensure_ascii=False)
    best = max(frames, key=lambda row: row["raw_bytes"])

    doc = _doc(text)
    bar_tokens = [(key, row[key]) for row in doc["chart"]["bars"] for key in BAR_KEYS]
    indicator_tokens = [token for _path, token in _number_tokens(doc["chart"]["indicators"])]
    integral_volumes = sum(1 for key, token in bar_tokens
                           if key == "v" and _is_integral(token))
    gzip_after = len(gzip.compress(text.encode("utf-8"), server.GZIP_LEVEL))
    gzip_before = len(gzip.compress(raw_text.encode("utf-8"), server.GZIP_LEVEL))
    # spread 只用**同一级别（6）**的样本算：把 level 4 的读数混进来就变成「级别差」冒充
    # 「zlib 构建差」（评审 S11 的同一类误读）。
    known = sorted({sample["gzip_after_bytes"] for sample in GZIP_SAMPLES})
    records_dir = str(ctx.root / "records")
    return {
        "version": "1.1",
        "name": "snapshot_size",
        "ok": best["raw_bytes"] <= RAW_BUDGET_BYTES and length <= RAW_BUDGET_BYTES,
        "budget": {"raw_bytes": RAW_BUDGET_BYTES, "raw_kib": RAW_BUDGET_BYTES / 1024},
        "fixture": {
            "seed": SEED,
            "lib": "fake-float32（真资源库的 <5f 精度）",
            "symbol": CODE,
            "span_days": TOTAL_BARS,
            "bars_on_chart": len(doc["chart"]["bars"]),
            "window_days": session.snapshot()["total"],
            "indicators": f"{doc['chart']['indicators']['main']}+"
                          f"{doc['chart']['indicators']['sub']}",
            "hide_date": bool(doc["session"]["hide_date"]),
            # 评审 S10：字节数随这个绝对路径串的长度走，记下来别人才能对上
            "records_dir_len": len(records_dir),
        },
        "before": {"raw_bytes": before, "raw_kib": round(before / 1024, 1)},
        "after": {"raw_bytes": length, "raw_kib": round(length / 1024, 1)},
        "ratio": round(length / before, 4),
        "worst_frame_bytes": best["raw_bytes"],
        "frames": frames,
        "gzip_after_bytes": gzip_after,
        "gzip_before_bytes": gzip_before,
        "gzip": {
            "level": server.GZIP_LEVEL,
            "after_bytes": gzip_after,
            "before_bytes": gzip_before,
            "spread_bytes": [known[0], known[-1]],
            "spread_level": 6,
            "samples": [dict(sample) for sample in GZIP_SAMPLES],
            "reproducible": "raw 侧：同一数据根下逐字节可复现（根目录派生的四处绝对路径串会进快照，"
                            "换根就换字节）；gzip 侧随 zlib 构建浮动；"
                            f"after/before 用线上同一级别（level {server.GZIP_LEVEL}）压，"
                            "samples/spread_bytes 是同一 level 6 下的构建对照",
        },
        "decimals": {
            "limit": DECIMALS,
            "bar_tokens": len(bar_tokens),
            "bar_max": max(_decimals(token) for _key, token in bar_tokens),
            "indicator_tokens": len(indicator_tokens),
            "indicator_max": max(_decimals(token) for token in indicator_tokens),
            "integral_volume_tokens": integral_volumes,
        },
        "environment": {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "sys_version": sys.version.splitlines()[0].strip(),
            "zlib": zlib.ZLIB_VERSION,
            "zlib_runtime": getattr(zlib, "ZLIB_RUNTIME_VERSION", ""),
        },
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "note": "raw 侧（before/after/frames/decimals）在**同一数据根**下逐字节可复现"
                "（根目录派生的四处绝对路径串会进快照：home.records_dir / settings.records_dir /"
                " settings.theme_export_default / tools.orig_detail.path；长度记在 "
                "fixture.records_dir_len，换根会差几十到上百字节）；"
                "gzip 侧（gzip_after_bytes / gzip_before_bytes）用线上同一级别 level "
                f"{server.GZIP_LEVEL} 压、随 zlib 构建浮动，"
                "samples/spread_bytes 是 level 6 的旧对照。墙钟与绝对路径不进库（评审 A6）。",
    }


def _write_report(path: Path | None = None) -> dict[str, Any]:
    target = path or (Path(__file__).resolve().parents[2] / "analysis" / "reports"
                      / "snapshot_size.json")
    payload = measure_worst_case()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return payload


if __name__ == "__main__":                     # 只在直接执行时写盘，pytest 收集时不写
    sys.stdout.reconfigure(encoding="utf-8")
    out = _write_report(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
    print(json.dumps(out, ensure_ascii=False, indent=1))

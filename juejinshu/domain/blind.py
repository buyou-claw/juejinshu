"""双盲选票选段（票 04）：假名、窗口换算、可注入 seed。

三件事，各一处：

1. **字面量**：`MASK_CODE` / `MASK_DATE` / `MASK_NOTE` / `ORIGIN_TICK` 逐字照
   `docs/04` §8（界面、CSV、存档共用这几个串，别在调用点另写一份）。
2. **窗口换算**：`span_days` 的单位是**交易日**，不是根数（`docs/04` §3）。
   逐根累加 `max(1, Bar.trading_days)`、累计首次 `>= span` 的那根是终点；
   `span <= 0` = 数据末根；库比跨度短就停在末根。日线一根 = 一天，周/月线一根
   盖多天 —— 所以只有日线上「span 根 = span 天」成立。唯一的换算入口是
   `window_stop_index()`，`domain.session` 也用它，不许再写第二份。
3. **随机选段**：`docs/04` §8 —— `warmup=121`（起点左侧至少 121 根上下文）、
   `need = max(60, span//2)`、抽 32 次、不够取剩余最多；起点下限
   `low = max(warmup+1, 1)`、上限 `high` = 窗口还能整段落在数据里。

**选票要先筛「该票装得下这个跨度」**（票面判据「不出现进场才发现没数据」）：
逐只候选读该票日线，装不下就换下一只；全部装不下才抛 `DATA_NOT_READY`。
`resource` 的入参面只有 `stocks()` / `daily_bars(code)` 两个方法 —— 测试可以给
假资源库，不必碰 7 GB 的真库。
"""
from __future__ import annotations

import bisect
import random
import secrets
from dataclasses import dataclass
from typing import Any, Sequence

from ..core.errors import KernelError

# ---------------------------------------------------------------- 打码字面量

#: 隐藏名称时给「代码」显示的字串（`docs/04` §8）
MASK_CODE = "隐藏"
#: 隐藏日期时给「日期」显示的字串
MASK_DATE = "日期已隐藏"
#: 「已隐藏」类短标签（板块/简报等处沿用的既有写法）
MASK_NOTE = "已隐藏"
#: 相对刻度（`T` / `T-3`，界面横轴用）。它只表达「隔了几根」，不含绝对时点
ORIGIN_TICK = "T"

#: 一局最多出现多少个假名（映射表的上限，别让它跟着会话无限长）
ALIAS_MAP_LIMIT = 64

# ---------------------------------------------------------------- 选段常量

#: 起点左侧至少留这么多根上下文（指标预热；`docs/04` §8）
WARMUP = 121
#: 一局至少还能往前推的根数（`need` 的下限；`docs/04` §8）
MIN_TRAIN_ROOTS = 60
#: 起点重抽上限：抽不到够长的就取「剩余最多」的那次
DRAWS = 32
#: 换票上限：每只候选只读一次，避免池子里全是次新股时扫全库
MAX_SYMBOL_TRIES = 40

#: 基金/ETF/LOF/债券的代码段（`pool_filter="stock"` 排除它们，保留 ST 个股）
_FUND_BODIES = ("15", "16", "18", "50", "51", "52", "56", "58", "11", "13")
#: 北交所代码段（`pool_filter="stock"` 也排除）
_BJ_MARKETS = ("bj", "bse")


# ---------------------------------------------------------------- 假名

def new_alias(used: Sequence[str] = (), rng: random.Random | None = None) -> str:
    """`GP` + 8 位数字（`docs/04` §8）：与代码无关、每次开局现生成、不落盘。

    有 `rng` 就用它（`JJS_SEED` 固定时同一局可复现，门用），否则用 `secrets`
    —— `random` 的梅森旋转能从输出反推内部状态，看够几十个假名就能预测后续值。
    与 `used` 撞名就重抽（8 位数字空间 10⁸，正常一局不会撞）。
    """
    take = rng.randrange(10 ** 8) if rng is not None else secrets.randbelow(10 ** 8)
    label = f"GP{take:08d}"
    tries = 0
    while label in used and tries < 16:
        take = rng.randrange(10 ** 8) if rng is not None else secrets.randbelow(10 ** 8)
        label = f"GP{take:08d}"
        tries += 1
    return label


# ---------------------------------------------------------------- 窗口换算

def _bar_days(bar: Any) -> int:
    """一根 K 线盖几个交易日（至少 1；日线恒 1，周/月线由 `resample` 累加）。"""
    return max(1, int(getattr(bar, "trading_days", 1) or 1))


def days_prefix(bars: Sequence[Any]) -> list[int]:
    """前缀和：`prefix[i]` = 前 i 根覆盖的交易日合计（长度 `len(bars)+1`）。"""
    out = [0] * (len(bars) + 1)
    total = 0
    for i, bar in enumerate(bars):
        total += _bar_days(bar)
        out[i + 1] = total
    return out


def window_stop_index(bars: Sequence[Any], start_index: int,
                      span_days: int) -> int:
    """`span_days` 个交易日的窗口终点（**唯一换算入口**，`docs/04` §3）。

    逐根累加 `max(1, trading_days)`，累计首次 `>= span` 的那根就是终点
    （该日有多根时取当日末根）；`span <= 0` = 数据末根；库比跨度短 → 末根
    （那是「库比跨度短」，不是错误）。空数据 → 0。
    """
    last = len(bars) - 1
    if last < 0:
        return 0
    start = max(0, min(int(start_index), last))
    span = max(0, int(span_days or 0))
    if span <= 0:
        return last
    covered = 0
    for i in range(start, len(bars)):
        covered += _bar_days(bars[i])
        if covered >= span:
            return i
    return last


def window_days(bars: Sequence[Any], start_index: int, stop_index: int) -> int:
    """`[start, stop]`（含）覆盖的交易日数。"""
    last = len(bars) - 1
    if last < 0:
        return 0
    start = max(0, min(int(start_index), last))
    stop = max(start, min(int(stop_index), last))
    return sum(_bar_days(bars[i]) for i in range(start, stop + 1))


def window_start_range(bars: Sequence[Any], span_days: int) -> tuple[int, int]:
    """随机起点的可行区间 `(low, high)`（闭区间）。

    * `low = max(WARMUP+1, 1)` 且不越过末根：左侧至少 `WARMUP` 根上下文；
    * `high`：从它起窗口还能整段装下 `span` 个交易日（`span<=0` 时 = 末根）。
      `high < low` 表示该票装不下这个跨度（调用方据此换票，别硬开）。
    """
    n = len(bars)
    if n <= 0:
        return (0, 0)
    low = min(max(WARMUP + 1, 1), n - 1)
    span = max(0, int(span_days or 0))
    if span <= 0:
        return (low, n - 1)
    prefix = days_prefix(bars)
    # 最大的 start 使「从 start 起累计 <= 剩余可用的交易日」
    high = bisect.bisect_right(prefix, prefix[n] - span) - 1
    return (low, min(high, n - 1))


def window_capacity(bars: Sequence[Any], start_index: int) -> int:
    """从 `start_index` 起着数据走到底，最多还能覆盖几个交易日。"""
    n = len(bars)
    if n <= 0:
        return 0
    start = max(0, min(int(start_index), n - 1))
    return days_prefix(bars)[n] - days_prefix(bars)[start]


# ---------------------------------------------------------------- 起始下标

def pick_start_index(bars: Sequence[Any], span_days: int = 313,
                     rng: random.Random | None = None,
                     low: int | None = None, high: int | None = None) -> int:
    """随机起点（`docs/04` §8）：在 `[low, high]` 里抽 32 次，取「剩余最多」。

    一次抽中「剩余 >= `need`」就返回；32 次都不够就返回剩余最多的那次
    （次新股：下一个交易日的窗口仍然短，但那是能拿到的最长一段，提示留给调用方）。
    `rng` 传进来就用它（可复现），否则用模块级 `random`。
    """
    n = len(bars)
    if n <= 0:
        return 0
    r_low, r_high = window_start_range(bars, span_days)
    lo = r_low if low is None else max(0, min(int(low), n - 1))
    hi = r_high if high is None else max(0, min(int(high), n - 1))
    if hi <= lo:
        return lo
    span = max(0, int(span_days or 0))
    need = max(MIN_TRAIN_ROOTS, span // 2)
    prefix = days_prefix(bars)
    total = prefix[n]
    draw = rng.randint if rng is not None else random.randint
    best, best_avail = lo, -1
    for _ in range(DRAWS):
        idx = draw(lo, hi)
        avail = total - prefix[idx]
        if span > 0:
            avail = min(span, avail)
        if avail >= need:
            return idx
        if avail > best_avail:
            best, best_avail = idx, avail
    return best


# ---------------------------------------------------------------- 训练池

def _is_stock(row: dict[str, Any]) -> bool:
    """个股判据：基金/ETF/LOF/债券与北交所不算（`docs/04` §1 的 `pool_filter`）。"""
    code = str(row.get("code") or "")
    market = str(row.get("market") or "").lower()
    if market in _BJ_MARKETS:
        return False
    body = code[2:] if code[:2].isalpha() else code
    if not body.isdigit():
        return False
    if body.startswith(_FUND_BODIES):
        return False
    if body[0] in ("4", "8") or body.startswith("92"):
        return False
    return True


def pool_codes(resource: Any, pool_filter: str = "stock") -> list[str]:
    """训练池的代码清单（`stocks.json` 已经是训练池，这里只做 `pool_filter` 那一刀）。

    `all` 不过滤；过滤后为空时退回全池 —— 宁可练，不要「没有可训练的股票」。
    """
    rows = list(resource.stocks() or [])
    codes = [str(row.get("code")) for row in rows if isinstance(row, dict) and row.get("code")]
    if pool_filter != "all":
        kept = [str(row["code"]) for row in rows
                if isinstance(row, dict) and row.get("code") and _is_stock(row)]
        if kept:
            return kept
    return codes


def symbol_name(resource: Any, code: str) -> str:
    """真名（双盲关闭时才显示）。`stocks.json` 里没有这只票 → 用代码兜底，不编名字。"""
    for row in resource.stocks() or []:
        if isinstance(row, dict) and str(row.get("code")) == code:
            return str(row.get("name") or code)
    return code


# ---------------------------------------------------------------- 选票选段

@dataclass(frozen=True)
class BlindPick:
    """一次随机开局的选择结果（真代码只在内核里流转，不进快照）。"""

    symbol: str          # 真代码（双盲时绝不进快照）
    label: str           # 假名 `GP########`
    start_index: int     # 窗口起点在日线里的下标（左侧留了 WARMUP 根上下文）
    stop_index: int      # 窗口终点（含）
    total: int           # 该票日线总根数

    @property
    def window_days(self) -> int:
        """窗口覆盖的交易日数（= `stop - start + 1` 在日线上的样子）。"""
        return self.stop_index - self.start_index + 1


def pick(resource: Any, span_days: int = 313, rng: random.Random | None = None,
         pool_filter: str = "stock", symbol: str | None = None) -> BlindPick:
    """随机挑一只票 + 一段窗口（`docs/04` §8）；`symbol` 给了就用它（开局面板的「指定」）。

    逐只候选读日线，**先确认装得下** `span` 个交易日再定起点 —— 这就是票面判据
    「不出现进场才发现没数据」的落点。

    两轮：
    1. **严格**：窗口整段落在数据里（`high >= low`）→ 直接开局；
    2. **放宽**：全池都装不下跨度时，取「能给出最长窗口」且不短于最短可训练长度
       （`need`）的那只 —— 库比跨度短就停在末根，这不是错误（`docs/04` §3）。

    两轮都没有（池空 / 每只票都没有足够的历史）才抛 `DATA_NOT_READY`，
    界面按 `error.text` 提示，**不换屏**。
    """
    span = max(0, int(span_days or 0))
    need = max(MIN_TRAIN_ROOTS, span // 2)
    if symbol:
        return _pick_one(resource, str(symbol), span, need,
                         rng if rng is not None else random.Random(),
                         only_this=True)
    codes = pool_codes(resource, pool_filter)
    if not codes:
        raise KernelError("DATA_NOT_READY", "资源库里没有可训练的股票")
    chooser = rng if rng is not None else random.Random()
    order = list(codes)
    chooser.shuffle(order)
    best: tuple[int, str, list[Any], int] | None = None
    for code in order[:MAX_SYMBOL_TRIES]:
        bars = resource.daily_bars(code)
        if not bars:
            continue
        low, high = window_start_range(bars, span)
        capacity = window_capacity(bars, low)
        if (high >= low) if span > 0 else (capacity >= need):
            return _make_pick(code, bars, span, chooser, low, high)
        if capacity < need:
            continue                                  # 连最短可训练长度都没有：换下一只
        if best is None or capacity > best[0]:
            best = (capacity, code, bars, low)
    if best is not None:
        _capacity, code, bars, low = best
        return _make_pick(code, bars, span, chooser, low, low)   # 装不下 → 停在末根
    raise KernelError(
        "DATA_NOT_READY",
        f"行情数据不够：没有找到能装下 {span} 个交易日的股票"
        f"（试了 {min(len(order), MAX_SYMBOL_TRIES)} 只；换个小一点的跨度或换资源库）",
    )


def _make_pick(code: str, bars: list[Any], span: int,
               chooser: Any, low: int, high: int) -> BlindPick:
    start = pick_start_index(bars, span, chooser, low=low, high=high)
    stop = window_stop_index(bars, start, span)
    return BlindPick(code, new_alias(rng=chooser), start, stop, len(bars))


def _pick_one(resource: Any, code: str, span: int, need: int,
              chooser: Any, only_this: bool = True) -> BlindPick:
    """指定股票：有数据、且装得下（或至少够最短可训练长度）才开局。"""
    bars = resource.daily_bars(code)
    if not bars:
        raise KernelError("DATA_NOT_READY", f"这只票没有行情数据：{code}")
    low, high = window_start_range(bars, span)
    capacity = window_capacity(bars, low)
    fits = (high >= low) if span > 0 else (capacity >= need)
    if not fits and capacity < need:
        raise KernelError(
            "DATA_NOT_READY",
            f"{code} 的历史太短：装不下 {span} 个交易日（只有 {capacity} 个）",
        )
    return _make_pick(code, bars, span, chooser, low, high if fits else low)


def pick_symbol(symbols: Sequence[Any], span_days: int = 313,
                seed: int | None = None) -> dict[str, Any]:
    """**旧签名**（票 01 的桩，`test_domain_stubs` 钉过）。

    真实现是 `pick(resource, span_days, rng)`：选段要读 bars，只给一串代码列表
    无法判断「装不装得下」。这里保留一个薄适配，给「只有代码清单」的调用方用，
    返回形状与 `BlindPick` 对齐；判断不了窗口时 `start_index=WARMUP+1`。
    """
    if not symbols:
        raise KernelError("DATA_NOT_READY", "资源库里没有可训练的股票")
    chooser = random.Random(seed) if seed is not None else random.Random()
    code = chooser.choice([str(s) for s in symbols])
    start = WARMUP + 1
    return {"symbol": code, "label": new_alias(rng=chooser), "start_index": start,
            "span_days": int(span_days), "seed": seed}

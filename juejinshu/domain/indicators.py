"""29 个指标（票 08 实现）：`REG[key] = {panel, params, lines, compute}`。

## 口径

逐条公式**照 v1 抄**（`yifei_clone/indicators.py:241-827`，HEAD `f4fe513`），别自己推：

* 键、顺序、默认参数逐字照 `docs/04` §5；显示名 = 英文键，中文只在 `Indicator.desc` 里；
* 平滑口径三种，别混：
  - `ma` = 简单均线，**窗口里有一个空值就整根空**（v1 的 `ma()`：`cnt >= n` 才出数）；
  - `ema` = 一阶 IIR，`y[0]=x[0]`，`a=2/(N+1)`；
  - `sma_cn` = 通达信 `SMA(X,N,M)`：`Y=(M·X+(N-M)·Y')/N`，KDJ 用 `seed=50`；
* `ref` 前 N 根空；`hhv/llv` 前 N-1 根空；`rsum` 先 `nan→0` 再滚动和；
* `_safe_div` 分母 `|b| <= 1e-12` → 空（v1 同）；
* 累积型（`OBV`/`ASI`）从**第一根**累加，窗口化会让基线漂移（v1 审计 §4 的教训）。

## 只用标准库

内核只准用标准库（`docs/03` §1），所以这里把 v1 的 numpy/scipy 实现改写成纯 Python；
累加口径与 v1 一致（v1 的 `ma` 也是「前缀和相减」，逐位同源），对照见
`analysis/tests/test_indicators_v1.py`（29 个指标 × 全序列 1e-6）。

## 返回形状

`compute(key, bars, params)` → `{"panel": "main"|"sub", "series": {线名: [值|None,…]}}`，
**每条线长度 = 输入长度**（前导 null 表示预热没走完）。`REG[key]["lines"]` 是
`(线名, 固定色|None, "line"|"bar")`：`MA5/MA10/MA20` 的色由 `docs/02` §1 钉死，
其余交给界面按主题取色（`adr/0003`）。
"""
from __future__ import annotations

import math
from typing import Any, Callable, Sequence

from ..core.errors import KernelError

_NAN = float("nan")
_INF = float("inf")

DEFAULT_MAIN = "MA"
DEFAULT_SUB = "MACD"

# 主图 6 / 副图 23，顺序即 UI 菜单顺序（`docs/04` §5）
MAIN_KEYS: tuple[str, ...] = ("MA", "BOLL", "BBI", "KTN", "EXPMA", "SAR")
SUB_KEYS: tuple[str, ...] = (
    "VOL", "MACD", "KDJ", "RSI", "BIAS", "OBV", "WR", "CCI", "PSY", "ROC", "MTM",
    "DPO", "ATR", "DMA", "TRIX", "VR", "EMV", "MFI", "CR", "MASS", "BRAR", "DMI", "ASI",
)
ALL_KEYS: tuple[str, ...] = MAIN_KEYS + SUB_KEYS

# 默认参数（`docs/04` §5，顺序与 PARAM_NAMES 一一对应）；`BBI` 无参数
DEFAULT_PARAMS: dict[str, tuple[float, ...]] = {
    "MA": (5, 10, 20, 60, 120, 250),
    "EXPMA": (12, 50),
    "VOL": (5, 10, 20),
    "MACD": (12, 26, 9),
    "KDJ": (9, 3, 3),
    "RSI": (6, 12, 24),
    "BOLL": (20, 2),
    "BIAS": (6, 12, 24),
    "SAR": (4, 2, 20),
    "OBV": (30,),
    "WR": (10,),
    "CCI": (14,),
    "PSY": (12, 6),
    "ROC": (12, 6),
    "MTM": (12, 6),
    "DPO": (20, 6),
    "ATR": (14, 6),
    "DMA": (10, 50, 10),
    "TRIX": (12, 9),
    "VR": (26,),
    "EMV": (14, 9),
    "MFI": (14,),
    "CR": (26,),
    "MASS": (25,),
    "BRAR": (26,),
    "DMI": (14, 6),
    "ASI": (6,),
    "KTN": (20, 2),
    "BBI": (),
}

# 参数名（v1 的键名，逐字；UI 的参数编辑框按它排）
PARAM_NAMES: dict[str, tuple[str, ...]] = {
    "MA": ("N", "N2", "N3", "N4", "N5", "N6"),
    "EXPMA": ("N1", "N2"),
    "VOL": ("N1", "N2", "N3"),
    "MACD": ("SHORT", "LONG", "M"),
    "KDJ": ("N", "M1", "M2"),
    "RSI": ("N1", "N2", "N3"),
    "BOLL": ("N", "P"),
    "BIAS": ("N1", "N2", "N3"),
    "SAR": ("N", "STEP", "MAX"),
    "OBV": ("M",),
    "WR": ("N",),
    "CCI": ("N",),
    "PSY": ("N", "M"),
    "ROC": ("N", "M"),
    "MTM": ("N", "M"),
    "DPO": ("N", "M"),
    "ATR": ("N", "M"),
    "DMA": ("N1", "N2", "M"),
    "TRIX": ("N", "M"),
    "VR": ("N",),
    "EMV": ("N", "M"),
    "MFI": ("N",),
    "CR": ("N",),
    "MASS": ("N",),
    "BRAR": ("N",),
    "DMI": ("N", "M"),
    "ASI": ("M",),
    "KTN": ("N", "P"),
    "BBI": (),
}

# 参数范围 = v1 `Indicator.params` 里的 `(default, min, max)`（界面滑块/输入框用它夹值）
PARAM_RANGES: dict[str, tuple[tuple[int, int], ...]] = {
    "MA": ((0, 500),) * 6,
    "EXPMA": ((1, 500),) * 2,
    "VOL": ((1, 200),) * 3,
    "MACD": ((1, 200), (1, 400), (1, 200)),
    "KDJ": ((2, 200), (2, 100), (2, 100)),
    "RSI": ((2, 200),) * 3,
    "BOLL": ((2, 200), (1, 5)),
    "BIAS": ((1, 200),) * 3,
    "SAR": ((1, 60), (1, 100), (1, 100)),
    "OBV": ((2, 200),),
    "WR": ((2, 200),),
    "CCI": ((2, 200),),
    "PSY": ((2, 200), (2, 200)),
    "ROC": ((2, 200), (2, 200)),
    "MTM": ((2, 200), (2, 200)),
    "DPO": ((4, 200), (2, 200)),
    "ATR": ((2, 200), (2, 200)),
    "DMA": ((2, 200), (2, 400), (2, 200)),
    "TRIX": ((2, 200), (2, 200)),
    "VR": ((2, 400),),
    "EMV": ((2, 200), (2, 200)),
    "MFI": ((2, 200),),
    "CR": ((2, 400),),
    "MASS": ((2, 200),),
    "BRAR": ((2, 400),),
    "DMI": ((2, 200), (2, 200)),
    "ASI": ((2, 200),),
    "KTN": ((2, 200), (1, 5)),
    "BBI": (),
}

# 主图 6 / 副图 23（`docs/03` §7 的 `chart.indicators` 用 panel 分派）
PANEL_OF: dict[str, str] = {**{key: "main" for key in MAIN_KEYS},
                            **{key: "sub" for key in SUB_KEYS}}

# 均线色固定、不随主题变（`docs/02` §1：MA5 / MA10 / MA20）
MA_COLORS: tuple[str, ...] = ("#f0b429", "#9b8cff", "#4aa8ff")

#: `REG[key] = {key, panel, params, lines, compute}`
REG: dict[str, dict[str, Any]] = {}


# ---------------------------------------------------------------- 基础运算（纯标准库）

def _finite(v: float) -> bool:
    return v == v and v not in (_INF, -_INF)


def _none(values: Sequence[float]) -> list[float | None]:
    """`nan`/`inf` → `None`（v1 `_none()` 同义；界面按 null 断线）。"""
    return [None if not _finite(v) else v for v in values]


def _nan_to_num(values: Sequence[float]) -> list[float]:
    """`nan → 0`、`±inf → ±大数`（v1 `np.nan_to_num` 的等价物）。"""
    out = []
    for v in values:
        if v != v:
            out.append(0.0)
        elif v == _INF:
            out.append(1.7976931348623157e308)
        elif v == -_INF:
            out.append(-1.7976931348623157e308)
        else:
            out.append(v)
    return out


def _fmax(a: float, b: float) -> float:
    """`np.fmax`：空值让位（两个都空才是空）。"""
    if a != a:
        return b
    if b != b:
        return a
    return a if a >= b else b


def _fmin(a: float, b: float) -> float:
    if a != a:
        return b
    if b != b:
        return a
    return a if a <= b else b


def _ma(x: Sequence[float], n: int) -> list[float]:
    """简单均线：窗口里**有一个空值就整根空**；前 n-1 根空（v1 `ma()`）。"""
    size = len(x)
    out = [_NAN] * size
    if n <= 0:
        return list(x)
    if size < n:
        return out
    # 前缀和 + 有效计数：与 v1 的 `cumsum` 相减逐位同源的累加口径
    sums = [0.0] * (size + 1)
    counts = [0] * (size + 1)
    total = 0.0
    count = 0
    for i, v in enumerate(x):
        if v == v:
            total += v
            count += 1
        sums[i + 1] = total
        counts[i + 1] = count
    for i in range(n - 1, size):
        if counts[i + 1] - counts[i + 1 - n] >= n:
            out[i] = (sums[i + 1] - sums[i + 1 - n]) / n
    return out


def _ema(x: Sequence[float], n: int) -> list[float]:
    """`EMA(X,N)`：`y[0]=x[0]`，`y[i]=a·x[i]+(1-a)·y[i-1]`，`a=2/(N+1)`。"""
    size = len(x)
    if not size:
        return []
    a = 2.0 / (n + 1.0)
    out = [_NAN] * size
    prev = x[0]
    out[0] = prev
    for i in range(1, size):
        prev = a * x[i] + (1.0 - a) * prev
        out[i] = prev
    return out


def _sma_cn(x: Sequence[float], n: int, m: int = 1,
            seed: float | None = None) -> list[float]:
    """通达信 `SMA(X,N,M)`：`Y=(M·X+(N-M)·Y')/N`；`seed` 参与第一根的加权（KDJ 用 50）。"""
    size = len(x)
    out = [_NAN] * size
    if not size or n <= 0:
        return out
    if seed is None:
        prev = x[0]
    else:
        prev = (m * x[0] + (n - m) * float(seed)) / n
    out[0] = prev
    for i in range(1, size):
        prev = (m * x[i] + (n - m) * prev) / n
        out[i] = prev
    return out


def _ref(x: Sequence[float], n: int) -> list[float]:
    """`REF(X,N)`：右移 N 根，前 N 根空。"""
    size = len(x)
    if n <= 0:
        return list(x)
    return ([_NAN] * min(n, size)) + list(x[: size - n]) if size > n else [_NAN] * size


def _hhv(x: Sequence[float], n: int) -> list[float]:
    """N 根内最高（忽略空值；前 n-1 根空）。"""
    size = len(x)
    if n <= 0 or size < n:
        return [_NAN] * size
    out = [_NAN] * (n - 1)
    for i in range(n - 1, size):
        window = x[i - n + 1: i + 1]
        best = _NAN
        for v in window:
            best = _fmax(best, v)
        out.append(best)
    return out


def _llv(x: Sequence[float], n: int) -> list[float]:
    size = len(x)
    if n <= 0 or size < n:
        return [_NAN] * size
    out = [_NAN] * (n - 1)
    for i in range(n - 1, size):
        window = x[i - n + 1: i + 1]
        best = _NAN
        for v in window:
            best = _fmin(best, v)
        out.append(best)
    return out


def _rsum(x: Sequence[float], n: int) -> list[float]:
    """N 根滚动和：先 `nan→0` 再求和，前 n-1 根空（v1 `rsum()`）。"""
    if n <= 0:
        return [0.0] * len(x)
    return [v * n for v in _ma(_nan_to_num(x), n)]


def _std(x: Sequence[float], n: int) -> list[float]:
    """N 根总体标准差（`ddof=0`；窗口里有空值则空）。"""
    size = len(x)
    if n <= 0 or size < n:
        return [_NAN] * size
    out = [_NAN] * (n - 1)
    for i in range(n - 1, size):
        window = x[i - n + 1: i + 1]
        if any(v != v for v in window):
            out.append(_NAN)
            continue
        mean = sum(window) / n
        out.append(math.sqrt(sum((v - mean) ** 2 for v in window) / n))
    return out


def _avedev(x: Sequence[float], n: int) -> list[float]:
    """平均绝对偏差（CCI 用）。"""
    size = len(x)
    if n <= 0 or size < n:
        return [_NAN] * size
    out = [_NAN] * (n - 1)
    for i in range(n - 1, size):
        window = x[i - n + 1: i + 1]
        if any(v != v for v in window):
            out.append(_NAN)
            continue
        mean = sum(window) / n
        out.append(sum(abs(v - mean) for v in window) / n)
    return out


def _safe_div(a: Sequence[float], b: Sequence[float]) -> list[float]:
    """逐元素相除；`|b| <= 1e-12`（或空）→ 空（v1 `_safe_div()`）。"""
    out = []
    for x, y in zip(a, b):
        if x != x or y != y or -1e-12 <= y <= 1e-12:
            out.append(_NAN)
        else:
            out.append(x / y)
    return out


def _clone(values: Sequence[float]) -> list[float]:
    return list(values)


def _cumsum(values: Sequence[float]) -> list[float]:
    out = []
    total = 0.0
    for v in values:
        total += v
        out.append(total)
    return out


def _sign(v: float) -> float:
    if v > 0:
        return 1.0
    if v < 0:
        return -1.0
    return 0.0


def _diff_prepend(values: Sequence[float]) -> list[float]:
    """`np.diff(x, prepend=x[0])`：首根差 0。"""
    if not values:
        return []
    return [0.0] + [values[i] - values[i - 1] for i in range(1, len(values))]


def _field(bars: Sequence[Any], name: str) -> list[float]:
    return [float(getattr(bar, name)) for bar in bars]


def _pos(values: Sequence[float]) -> list[float]:
    """`v > 0 ? v : 0`（空值归 0；v1 里是 `np.where` + `nan_to_num`）。"""
    return [v if (v == v and v > 0) else 0.0 for v in values]


def _neg(values: Sequence[float]) -> list[float]:
    return [v if (v == v and v < 0) else 0.0 for v in values]


def _abs0(values: Sequence[float]) -> list[float]:
    return [abs(v) if v == v else 0.0 for v in values]


def _scale(values: Sequence[float], factor: float) -> list[float]:
    return [v * factor if v == v else _NAN for v in values]


def _sub(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [x - y for x, y in zip(a, b)]


def _add(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [x + y for x, y in zip(a, b)]


# ---------------------------------------------------------------- 指标实现（照 v1 抄）

def _ma_lines(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    """6 条均线；周期 <= 0 的槽位整条空（v1 `_ma_lines()`）。"""
    close = _field(bars, "close")
    names = ("MA", "MA2", "MA3", "MA4", "MA5", "MA6")
    out = {}
    for name, param in zip(names, PARAM_NAMES["MA"]):
        n = p.get(param, 0)
        out[name] = _ma(close, n) if n and n > 0 else [_NAN] * len(close)
    return out


def _expma(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    return {"EMA1": _ema(close, p["N1"]), "EMA2": _ema(close, p["N2"])}


def _vol(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    volume = _field(bars, "volume")
    return {"VOL": _clone(volume),
            "MA1": _ma(volume, p["N1"]),
            "MA2": _ma(volume, p["N2"]),
            "MA3": _ma(volume, p["N3"])}


def _macd(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    dif = _sub(_ema(close, p["SHORT"]), _ema(close, p["LONG"]))
    dea = _ema(dif, p["M"])
    return {"DIF": dif, "DEA": dea, "MACD": _scale(_sub(dif, dea), 2.0)}


def _kdj(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    """RSV 用「已有前缀」极值；K/D 以 50 起推（v1 审计 P1-35 的修法，别改回窗口极值）。"""
    high, low, close = (_field(bars, f) for f in ("high", "low", "close"))
    n = p["N"]
    size = len(close)
    if not size:
        return {"K": [], "D": [], "J": []}
    prefix_low: list[float] = []
    prefix_high: list[float] = []
    lo = _INF
    hi = -_INF
    for i in range(size):
        lo = min(lo, low[i])
        hi = max(hi, high[i])
        prefix_low.append(lo)
        prefix_high.append(hi)
    if size >= n:
        tail_low = _llv(low, n)
        tail_high = _hhv(high, n)
        prefix_low[n - 1:] = tail_low[n - 1:]
        prefix_high[n - 1:] = tail_high[n - 1:]
    rsv = _nan_to_num(_scale(_safe_div(_sub(close, prefix_low),
                                       _sub(prefix_high, prefix_low)), 100.0))
    k = _sma_cn(rsv, p["M1"], 1, seed=50.0)
    d = _sma_cn(k, p["M2"], 1, seed=50.0)
    return {"K": k, "D": d, "J": [3.0 * a - 2.0 * b for a, b in zip(k, d)]}


def _rsi(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    delta = _sub(close, _ref(close, 1))
    up = _nan_to_num(_pos(delta))
    absolute = _abs0(delta)
    out = {}
    for i in range(1, 4):
        n = p[f"N{i}"]
        out[f"RSI{i}"] = _scale(_safe_div(_sma_cn(up, n, 1), _sma_cn(absolute, n, 1)), 100.0)
    return out


def _boll(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    mid = _ma(close, p["N"])
    sd = _std(close, p["N"])
    return {"MID": mid,
            "UPPER": [m + p["P"] * s for m, s in zip(mid, sd)],
            "LOWER": [m - p["P"] * s for m, s in zip(mid, sd)]}


def _bias(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    out = {}
    for i in range(1, 4):
        mean = _ma(close, p[f"N{i}"])
        out[f"BIAS{i}"] = _scale(_safe_div(_sub(close, mean), mean), 100.0)
    return out


def _sar(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    """抛物线转向：上升趋势点在下方、下降趋势点在上方（v1 的逐步递推，逐行照抄）。"""
    high, low = _field(bars, "high"), _field(bars, "low")
    n = int(p.get("N", 4))
    step = float(p.get("STEP", 2)) / 100.0
    cap = float(p.get("MAX", 20)) / 100.0
    total = len(high)
    out = [_NAN] * total
    if total == 0:
        return {"SAR": []}
    if total == 1:
        out[0] = low[0]
        return {"SAR": out}
    up = True
    af = step
    ep = high[0]
    sar = low[0]
    out[0] = sar
    for t in range(1, total):
        prev_sar = sar
        sar = prev_sar + af * (ep - prev_sar)
        if up:
            window = low[max(0, t - n): t]
            if window:
                sar = min(sar, min(window))
            if low[t] < sar:
                up = False
                sar = ep
                ep = low[t]
                af = step
            elif high[t] > ep:
                ep = high[t]
                af = min(af + step, cap)
        else:
            window = high[max(0, t - n): t]
            if window:
                sar = max(sar, max(window))
            if high[t] > sar:
                up = True
                sar = ep
                ep = high[t]
                af = step
            elif low[t] < ep:
                ep = low[t]
                af = min(af + step, cap)
        out[t] = sar
    return {"SAR": out}


def _obv(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    """能量潮：从第一根累加（累积型，别窗口化）。"""
    close, volume = _field(bars, "close"), _field(bars, "volume")
    if not close:
        return {"OBV": [], "MAOBV": []}
    signs = [_sign(v) for v in _diff_prepend(close)]
    out = _cumsum([s * v for s, v in zip(signs, volume)])
    return {"OBV": out, "MAOBV": _ma(out, p["M"])}


def _wr(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    high, low, close = (_field(bars, f) for f in ("high", "low", "close"))
    hh, ll = _hhv(high, p["N"]), _llv(low, p["N"])
    return {"WR": _scale(_safe_div(_sub(hh, close), _sub(hh, ll)), 100.0)}


def _cci(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    high, low, close = (_field(bars, f) for f in ("high", "low", "close"))
    typ = [(h + l + c) / 3.0 for h, l, c in zip(high, low, close)]
    mean = _ma(typ, p["N"])
    ad = _avedev(typ, p["N"])
    return {"CCI": _safe_div(_sub(typ, mean), _scale(ad, 0.015))}


def _psy(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    prev = _ref(close, 1)
    up = [1.0 if (c == c and q == q and c > q) else 0.0 for c, q in zip(close, prev)]
    psy = _scale(_ma(up, p["N"]), 100.0)
    return {"PSY": psy, "PSYMA": _ma(psy, p["M"])}


def _roc(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    ref = _ref(close, p["N"])
    rate = _scale(_safe_div(_sub(close, ref), ref), 100.0)
    return {"ROC": rate, "ROCMA": _ma(rate, p["M"])}


def _mtm(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    mom = _sub(close, _ref(close, p["N"]))
    return {"MTM": mom, "MTMMA": _ma(mom, p["M"])}


def _dpo(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    dpo = _sub(close, _ref(close, p["N"] // 2 + 1))
    # v1 修过的坑：`DPOMA = MA(DPO, M)`，不是 `MA(CLOSE, M)`
    return {"DPO": dpo, "DPOMA": _ma(dpo, p["M"])}


def _atr(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    high, low, close = (_field(bars, f) for f in ("high", "low", "close"))
    prev = _ref(close, 1)
    tr = _nan_to_num([_fmax(h - l, _fmax(abs(h - q), abs(l - q)))
                      for h, l, q in zip(high, low, prev)])
    atr = _ma(tr, p["N"])
    return {"TR": tr, "ATR": atr, "ATRMA": _ma(atr, p["M"])}


def _dma(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    diff = _sub(_ma(close, p["N1"]), _ma(close, p["N2"]))
    return {"DDD": diff, "AMA": _ma(diff, p["M"])}


def _trix(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    n = p["N"]
    triple = _ema(_ema(_ema(close, n), n), n)
    prev = _ref(triple, 1)
    rate = _scale(_safe_div(_sub(triple, prev), prev), 100.0)
    return {"TRIX": rate, "TRMA": _ma(rate, p["M"])}


def _bbi(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    out = []
    for a, b, c, d in zip(_ma(close, 3), _ma(close, 6), _ma(close, 12), _ma(close, 24)):
        out.append((a + b + c + d) / 4.0)
    return {"BBI": out}


def _vr(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close, volume = _field(bars, "close"), _field(bars, "volume")
    prev = _ref(close, 1)
    up = [v if (c == c and q == q and c > q) else 0.0 for c, q, v in zip(close, prev, volume)]
    dn = [v if (c == c and q == q and c < q) else 0.0 for c, q, v in zip(close, prev, volume)]
    eq = [v if (c == c and q == q and c == q) else 0.0 for c, q, v in zip(close, prev, volume)]
    n = p["N"]
    half_up = _add(_rsum(up, n), _scale(_rsum(eq, n), 0.5))
    half_dn = _add(_rsum(dn, n), _scale(_rsum(eq, n), 0.5))
    return {"VR": _scale(_safe_div(half_up, half_dn), 100.0)}


def _emv(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    high, low, volume = (_field(bars, f) for f in ("high", "low", "volume"))
    mid = [(h + l) / 2.0 for h, l in zip(high, low)]
    dm = _sub(mid, _ref(mid, 1))
    product = [d * (h - l) for d, h, l in zip(dm, high, low)]
    e = _nan_to_num(_safe_div(product, volume))
    return {"EMV": _ma(e, p["N"]), "MAEMV": _ma(e, p["M"])}


def _mfi(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    n = p["N"]
    high, low, close, volume = (_field(bars, f) for f in ("high", "low", "close", "volume"))
    typ = [(h + l + c) / 3.0 for h, l, c in zip(high, low, close)]
    delta = _sub(typ, _ref(typ, 1))
    money = [t * v for t, v in zip(typ, volume)]
    pos = [m if (d == d and d > 0) else 0.0 for d, m in zip(delta, money)]
    neg = [m if (d == d and d < 0) else 0.0 for d, m in zip(delta, money)]
    ratio = _safe_div(_rsum(pos, n), _rsum(neg, n))
    hundred = [100.0 if r == r else _NAN for r in ratio]
    return {"MFI": _sub(hundred, _safe_div(hundred, _add([1.0] * len(ratio), ratio)))}


def _cr(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    n = p["N"]
    high, low = _field(bars, "high"), _field(bars, "low")
    mid = [(h + l) / 2.0 for h, l in zip(high, low)]
    prev = _ref(mid, 1)
    up = [_fmax(h - q, 0.0) for h, q in zip(high, prev)]
    dn = [_fmax(q - l, 0.0) for q, l in zip(prev, low)]
    return {"CR": _scale(_safe_div(_rsum(up, n), _rsum(dn, n)), 100.0)}


def _mass(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    high, low = _field(bars, "high"), _field(bars, "low")
    span = _sub(high, low)
    e1 = _ema(span, 9)
    e2 = _ema(e1, 9)
    ratio = _safe_div(e1, e2)
    return {"MASS": _rsum(_nan_to_num(ratio), p["N"])}


def _brar(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    n = p["N"]
    high, low, close, open_ = (_field(bars, f) for f in ("high", "low", "close", "open"))
    prev = _ref(close, 1)
    br_num = [_fmax(h - q, 0.0) for h, q in zip(high, prev)]
    br_den = [_fmax(q - l, 0.0) for q, l in zip(prev, low)]
    ar_num = _nan_to_num([h - o for h, o in zip(high, open_)])
    ar_den = _nan_to_num([o - l for o, l in zip(open_, low)])
    return {"BR": _scale(_safe_div(_rsum(br_num, n), _rsum(br_den, n)), 100.0),
            "AR": _scale(_safe_div(_rsum(ar_num, n), _rsum(ar_den, n)), 100.0)}


def _dmi(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    high, low, close = (_field(bars, f) for f in ("high", "low", "close"))
    n, m = p["N"], p["M"]
    prev_high = _ref(high, 1)
    prev_low = _ref(low, 1)
    prev_close = _ref(close, 1)
    up = [h - q if (h == h and q == q) else _NAN for h, q in zip(high, prev_high)]
    dn = [q - l if (q == q and l == l) else _NAN for q, l in zip(prev_low, low)]
    pdm = [u if (u == u and d == d and u > d and u > 0) else 0.0 for u, d in zip(up, dn)]
    ndm = [d if (u == u and d == d and d > u and d > 0) else 0.0 for u, d in zip(up, dn)]
    tr = _nan_to_num([_fmax(h - l, _fmax(abs(h - q), abs(l - q)))
                      for h, l, q in zip(high, low, prev_close)])
    trs = _ma(tr, n)
    pdi = _scale(_safe_div(_ma(pdm, n), trs), 100.0)
    ndi = _scale(_safe_div(_ma(ndm, n), trs), 100.0)
    dx = _scale(_safe_div([abs(a - b) for a, b in zip(pdi, ndi)], _add(pdi, ndi)), 100.0)
    adx = _ma(_nan_to_num(dx), m)
    adxr = [(a + b) / 2.0 for a, b in zip(adx, _ref(adx, m))]
    return {"PDI": pdi, "MDI": ndi, "ADX": adx, "ADXR": adxr}


def _asi(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    """振动升降：R/K/L 取公开定义（v1 审计 P1-37 的取证结论，别猜原版写法）。

        a=|H-C'|  b=|L-C'|  d=|C'-O'|
        R = max(a,b) + 0.5·min(a,b) + 0.25·d
        K = max(a,b)                                  （就是 `hi`）
        L = max(H-L, H'-L')
        SI = 50 × move / R × K / L    move=(C-C')+0.5(C-O)+0.25(C'-O')
    """
    open_, high, low, close = (_field(bars, f) for f in ("open", "high", "low", "close"))
    prev_close = _ref(close, 1)
    prev_open = _ref(open_, 1)
    a = [abs(h - q) if (h == h and q == q) else _NAN for h, q in zip(high, prev_close)]
    b = [abs(l - q) if (l == l and q == q) else _NAN for l, q in zip(low, prev_close)]
    d = [abs(q - o) if (q == q and o == o) else _NAN for q, o in zip(prev_close, prev_open)]
    hi = [_fmax(x, y) for x, y in zip(a, b)]
    lo = [_fmin(x, y) for x, y in zip(a, b)]
    r = [x + 0.5 * y + 0.25 * z for x, y, z in zip(hi, lo, d)]
    span = _sub(high, low)
    m = [_fmax(x, y) for x, y in zip(span, _ref(span, 1))]
    move = [(c - pc) + 0.5 * (c - o) + 0.25 * (pc - po)
            for c, o, pc, po in zip(close, open_, prev_close, prev_open)]
    si = [50.0 * (mv / rr) * (hh / mm) if (mv == mv and rr == rr and hh == hh and mm == mm
                                           and abs(rr) > 1e-12 and abs(mm) > 1e-12) else _NAN
          for mv, rr, hh, mm in zip(move, r, hi, m)]
    asi = _cumsum(_nan_to_num(si))
    return {"ASI": asi, "ASIT": _ma(asi, p["M"])}


def _ktn(bars: Sequence[Any], p: dict[str, int]) -> dict[str, list[float]]:
    close = _field(bars, "close")
    mid = _ema(close, p["N"])
    deviation = _ema([abs(c - m) for c, m in zip(close, mid)], p["N"])
    return {"MID": mid,
            "UP": [m + p["P"] * s for m, s in zip(mid, deviation)],
            "DN": [m - p["P"] * s for m, s in zip(mid, deviation)]}


# ---------------------------------------------------------------- 注册表

def _lines(names: Sequence[str], colors: Sequence[str | None] = (),
           bars: Sequence[str] = ()) -> tuple[tuple[str, str | None, str], ...]:
    out = []
    for index, name in enumerate(names):
        color = colors[index] if index < len(colors) else None
        out.append((name, color, "bar" if name in bars else "line"))
    return tuple(out)


def _register(key: str, lines: Sequence[tuple[str, str | None, str]],
              func: Callable[[Sequence[Any], dict[str, int]], dict[str, list[float]]]) -> None:
    REG[key] = {
        "key": key,
        "panel": PANEL_OF[key],
        "params": PARAM_NAMES[key],
        "ranges": PARAM_RANGES[key],
        "lines": tuple(lines),
        "compute": func,
    }


_register("MA", _lines(("MA", "MA2", "MA3", "MA4", "MA5", "MA6"), MA_COLORS), _ma_lines)
_register("BOLL", _lines(("MID", "UPPER", "LOWER")), _boll)
_register("BBI", _lines(("BBI",)), _bbi)
_register("KTN", _lines(("MID", "UP", "DN")), _ktn)
_register("EXPMA", _lines(("EMA1", "EMA2")), _expma)
_register("SAR", _lines(("SAR",)), _sar)

_register("VOL", _lines(("VOL", "MA1", "MA2", "MA3"), bars=("VOL",)), _vol)
_register("MACD", _lines(("DIF", "DEA", "MACD"), bars=("MACD",)), _macd)
_register("KDJ", _lines(("K", "D", "J")), _kdj)
_register("RSI", _lines(("RSI1", "RSI2", "RSI3")), _rsi)
_register("BIAS", _lines(("BIAS1", "BIAS2", "BIAS3")), _bias)
_register("OBV", _lines(("OBV", "MAOBV")), _obv)
_register("WR", _lines(("WR",)), _wr)
_register("CCI", _lines(("CCI",)), _cci)
_register("PSY", _lines(("PSY", "PSYMA")), _psy)
_register("ROC", _lines(("ROC", "ROCMA")), _roc)
_register("MTM", _lines(("MTM", "MTMMA")), _mtm)
_register("DPO", _lines(("DPO", "DPOMA")), _dpo)
_register("ATR", _lines(("TR", "ATR", "ATRMA")), _atr)
_register("DMA", _lines(("DDD", "AMA")), _dma)
_register("TRIX", _lines(("TRIX", "TRMA")), _trix)
_register("VR", _lines(("VR",)), _vr)
_register("EMV", _lines(("EMV", "MAEMV")), _emv)
_register("MFI", _lines(("MFI",)), _mfi)
_register("CR", _lines(("CR",)), _cr)
_register("MASS", _lines(("MASS",)), _mass)
_register("BRAR", _lines(("BR", "AR")), _brar)
_register("DMI", _lines(("PDI", "MDI", "ADX", "ADXR")), _dmi)
_register("ASI", _lines(("ASI", "ASIT")), _asi)


# ---------------------------------------------------------------- 对外口

def names() -> list[str]:
    """菜单顺序的 29 个键。"""
    return list(REG)


def panel_of(key: str) -> str:
    spec = REG.get(key)
    return spec["panel"] if spec else "sub"


def defaults(key: str) -> dict[str, int]:
    """`docs/04` §5 的默认参数（v1 参数名 → 值）。"""
    spec = REG.get(key)
    if not spec:
        return {}
    return {name: int(value) for name, value in zip(spec["params"], DEFAULT_PARAMS[key])}


def param_spec(key: str) -> dict[str, dict[str, int]]:
    """参数编辑器要的 `{name: {default, min, max}}`（界面按它出输入框）。"""
    spec = REG.get(key)
    if not spec:
        return {}
    out = {}
    for name, value, (low, high) in zip(spec["params"], DEFAULT_PARAMS[key], spec["ranges"]):
        out[name] = {"default": int(value), "min": int(low), "max": int(high)}
    return out


def params_for(key: str, overrides: dict[str, Any] | None = None) -> dict[str, int]:
    """默认参数 + 覆盖值：未知键丢掉、非数字丢掉、越界夹回 v1 的 `(min,max)`。

    夹值不是「改口径」：v1 界面上的滑块本身就带 `min/max`，这里是把同一条边界
    放到内核侧，避免 `N=0` 这种输入把递推除零炸成 `INTERNAL`。
    """
    spec = REG.get(key)
    if not spec:
        return {}
    out: dict[str, int] = {}
    pairs = zip(spec["params"], DEFAULT_PARAMS[key], spec["ranges"])
    given = overrides or {}
    for name, value, (low, high) in pairs:
        raw = given.get(name, value)
        try:
            number = int(round(float(raw)))
        except (TypeError, ValueError):
            number = int(value)
        if number != number:                       # NaN
            number = int(value)
        out[name] = max(int(low), min(int(high), number))
    return out


def compute(key: str, bars: Sequence[Any],
            params: dict[str, Any] | None = None) -> dict[str, Any]:
    """算一个指标：`{"panel": "main"|"sub", "series": {线名: [值|None,…]}}`。"""
    spec = REG.get(key)
    if spec is None:
        raise KernelError("BAD_REQUEST", f"没有这个指标：{key}")
    series = spec["compute"](list(bars), params_for(key, params))
    size = len(bars)
    out: dict[str, list[float | None]] = {}
    for name, _color, _kind in spec["lines"]:
        values = series.get(name) or []
        if len(values) < size:
            values = list(values) + [_NAN] * (size - len(values))
        out[name] = _none(values[:size])
    return {"panel": spec["panel"], "series": out}

"""显示口径：**价格该显示几位小数**（`adr/0023` 决定 9；票 05 落地）。

复权之后价格会落到一元以下：`sh600000` 2000-01-04 的 25.60 元折成 **2.004** 元，
`sh600519` 35.54 → **4.165**，再往前的票（多次送转）能到分位以下。两位小数对它们是
**看不清的** —— 0.078 与 0.081 都写成「0.08」，形态一眼就错。所以显示按量级自适应：

| 价格 | 小数位 |
|---|---|
| ≥ 1 元 | 2（跟 v1 的 `.2f` 一致） |
| < 1 元 | 3（分位以下才看得出来） |

**只有显示这一层取整**：算账、算指标、算收益、画图都用全精度 `float64`（库内价格是 f32，
因子是 float64，乘出来是 float64）。把这条写在一个模块里，是为了不再出现「界面一处
`.2f`、导出另一处 `.3f`」的第二套口径 —— `docs/04` §10 与 `adr/0023` 都指到这里。

界面（`juejinshu/ui/**`）自己的 `toFixed(2)` 属于 UI 面（票 09/10）；本模块只管**Python
侧把价格写成文字**的地方（成交提示、量度尺、拒单文案）。价格 ≥ 1 元时本模块的输出与
v1 的 `.2f` 逐字相同，所以老用例的期望值一个都不用改。
"""
from __future__ import annotations

from typing import Any

#: ≥ 1 元的价格显示几位（v1 的老口径，`docs/04` §9 的 `.2f`）
PRICE_DECIMALS = 2
#: < 1 元的价格显示几位（复权后才可能出现的量级）
PRICE_SMALL_DECIMALS = 3
#: 一元这条线（`adr/0023` 决定 9 写死的就是它）
PRICE_SMALL_BELOW = 1.0
#: 取不到数时显示什么（与界面同一串，`docs/02`）
DASH = "—"


def price_decimals(value: Any) -> int:
    """一个价格该显示几位：`|value| >= 1` → 2，否则 3（`None` / 非数按 2）。"""
    try:
        got = abs(float(value))
    except (TypeError, ValueError):
        return PRICE_DECIMALS
    return PRICE_DECIMALS if got >= PRICE_SMALL_BELOW else PRICE_SMALL_DECIMALS


def price_text(value: Any, dash: str = DASH) -> str:
    """一个价格 → 显示串（按 `price_decimals` 取位；`None` / 非数 → `dash`）。"""
    try:
        got = float(value)
    except (TypeError, ValueError):
        return dash
    return f"{got:.{price_decimals(got)}f}"

"""交易口径（票 06）：费用、整手、可买/可卖量、涨跌停档位、持仓与成交回报。

**这里是 `docs/04` §2 在 v2 的唯一落点**（v1 `engine.py:844-866` /
`datasource.py:148-194` 的代码事实）。会话只负责「什么时候调用」，算术只写一份。

```
fee   = amount × fee_rate                 # amount = qty × price；**不取整**，全 float
买开  cash -= amount + fee                long.cost  = (old·old_qty + amount + fee) / new_qty
卖开  cash += amount − fee                short.cost = (old·old_qty + amount − fee) / new_qty
卖平  cash += amount − fee                pnl = amount − fee − long.cost·qty
买平  cash -= amount + fee                pnl = short.cost·qty − amount − fee
```

涨跌停（§2.5）：`limit = round(prev_close×(1±pct) + 1e-9, 2)`，档位按**板块**判，
只有主板对 `ST/*ST` 降档到 ±5%；开多 `price >= limit_up − 1e-6` 拒、
开空 `price <= limit_down + 1e-6` 拒，**平仓不判**。`price_limit=False` 时整套跳过。

T+1（§2.4）：`可卖 = qty`（`allow_t0`）否则 `max(0, qty − today)`；
`today` 只在**真的换日**时归零（`domain.session.next_bar` 负责），强平绕过。

仓位四档（票 09，`docs/08` §2「买按可用资金、卖按可卖持仓」）：`position_plan()` 是
**算量与下单共用的唯一一份**算术 —— 界面/命令层不许再写一套。它只**算**，不抛业务异常：
钱不够或可卖为 0 时给 `qty=0` + `reason`（人话，可直接显示）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core import format as fmt
from ..core.errors import KernelError

FEE_RATE_DEFAULT = 0.003
LOT_DEFAULT = 100

#: 四向动作键（技术名）与 v1 的四字动作名（`docs/04` §11：快照/标记/CSV 共用同一串）
SIDES = ("buy", "sell", "short", "cover")
ACTIONS = {"buy": "买开仓", "sell": "卖平仓", "short": "卖开仓", "cover": "买平仓"}
#: 平仓侧（不受到期拦截、不判涨跌停）；另两个是开仓侧
CLOSING_SIDES = ("sell", "cover")
OPENING_SIDES = ("buy", "short")

# ---------------------------------------------------------------- 涨跌停档位

BOARD_MAIN = "主板"
BOARD_CHINEXT = "创业板"
BOARD_STAR = "科创板"
BOARD_BSE = "北交所"
BOARD_FUND = "基金"

BOARD_LIMIT_PCT = {
    BOARD_MAIN: 0.10,
    BOARD_CHINEXT: 0.20,
    BOARD_STAR: 0.20,
    BOARD_BSE: 0.30,
    BOARD_FUND: 0.10,
}
#: 主板 ST/*ST 的降档（只在主板生效：创业板/科创板/北交所不设单独档）
ST_LIMIT_PCT = 0.05

FUND_CODE_PREFIXES = ("15", "16", "18", "50", "51", "52", "53", "55", "56", "58")
BSE_CODE_PREFIXES = ("92", "8", "4")
FUND_NAME_WORDS = ("ETF", "LOF", "基金", "FOF", "REIT")
ST_NAME_PREFIXES = ("*ST", "ST", "SST", "S*ST")


def bare_code(code: str) -> str:
    """去掉 `sh/sz/bj` 前缀的 6 位代码（`sh600000` → `600000`）。"""
    body = str(code or "").strip().lower()
    if body[:2] in ("sh", "sz", "bj"):
        body = body[2:]
    return body[-6:]


def is_st_name(name: str) -> bool:
    """名称是不是 ST/*ST（`startswith` 就够：实测 195 只全部以 `ST`/`*ST` 开头）。"""
    return str(name or "").strip().upper().startswith(ST_NAME_PREFIXES)


def board_of(code: str, market: str = "") -> str:
    """由代码前缀（+ `market` 字段）判板块；判不出来的一律按主板。"""
    num = bare_code(code)
    if num.startswith(BSE_CODE_PREFIXES) or str(market or "").lower() in ("bj", "bse"):
        return BOARD_BSE
    if num.startswith(FUND_CODE_PREFIXES):
        return BOARD_FUND
    if num.startswith("30"):
        return BOARD_CHINEXT
    if num.startswith("68"):
        return BOARD_STAR
    return BOARD_MAIN


def limit_pct_for(code: str, name: str = "", market: str = "") -> float:
    """该标的的涨跌停幅度：板块档位 + **主板** ST 的 ±5%。"""
    board = board_of(code, market)
    pct = BOARD_LIMIT_PCT.get(board, BOARD_LIMIT_PCT[BOARD_MAIN])
    if pct == BOARD_LIMIT_PCT[BOARD_MAIN] and is_st_name(name):
        return ST_LIMIT_PCT
    return pct


def limit_prices(prev_close: float, pct: float) -> tuple[float, float]:
    """`(涨停价, 跌停价)`：`round(prev_close×(1±pct) + 1e-9, 2)`（§2.5 的 +1e-9 别省）。"""
    base = float(prev_close or 0.0)
    return (round(base * (1 + pct) + 1e-9, 2), round(base * (1 - pct) + 1e-9, 2))


#: 涨跌停价按「分」四舍五入：一根真跌停 K 的「收盘 ÷ 前收」最多比档位多出半个分位
#: （`0.005 / prev_close`）。判「这根 K 自己越过了 5% 档」时要把这点噪声让掉。
LIMIT_ROUND_STEP = 0.005
#: 档位阶梯（由小到大）：5% 档被这根 K 自己的涨跌幅否定时，取能装下它的最小档。
LIMIT_TIERS = (ST_LIMIT_PCT, 0.10, 0.20, 0.30)


def limit_pct_for_bar(pct: float, prev_close: float, close: float) -> float:
    """这一根 K **实际适用**的涨跌停档位（票 20：`order.short` 的根因）。

    `stocks.json` 只有**当期**名字。`sh600234` 现在叫「ST山水」，2015 年它还不是 ST
    （主板当时 ±10%）：只按当期名字判，2015-05-05 那根 −5.85% 的正常 K 会被算出
    「跌停价 15.26」，而收盘 15.12 在它下面 —— 开空被误判成「已至跌停价」拒掉
    （`accept_v0 --seed 1297748210` 的 `order.short` 就是这么红的）。

    规则：**只有 5% 这档需要看历史**（10/20/30 是板块属性，不随名字变）。这根 K
    自己的涨跌幅超过 5%（超过按分四舍五入能解释的那点）→ 那天不可能是 ST 的 5% 档，
    取能装下这个涨跌幅的**最小**档。真跌停那根（−5.00% ± 半个分位）仍按 5% 判，
    开空照样被拦 —— 档位只会因为数据证据放宽，不会被这根 K 收紧。

    `limit_prices` 一个字不改：改的只是递进去的档位。`prev_close <= 0`（序列首根
    没有昨收）或非数时原样返回 —— 没有比值就无从判断。
    """
    base = float(pct or 0.0)
    if abs(base - ST_LIMIT_PCT) > 1e-12:
        return base
    try:
        prev = float(prev_close or 0.0)
        last = float(close or 0.0)
    except (TypeError, ValueError):
        return base
    if prev <= 0.0 or last <= 0.0:
        return base
    move = abs(last / prev - 1.0)
    tolerance = LIMIT_ROUND_STEP / prev + 1e-9
    for tier in LIMIT_TIERS:
        if move <= tier + tolerance:
            return tier
    return LIMIT_TIERS[-1]


# ---------------------------------------------------------------- 费用与数量

def calc_fees(amount: float, side: str = "buy",
              rate: float = FEE_RATE_DEFAULT) -> dict[str, Any]:
    """一笔成交的费用：v1 只有一个数 `amount × rate`（没有印花税/过户费/最低佣金）。

    返回 `docs/03` §7 的 `fees` 形状；`stamp`/`transfer` 恒 0 但**键要在**
    （界面与存档都按这几个键取值）。
    """
    total = float(amount) * float(rate)
    return {"rate": float(rate), "commission": total, "stamp": 0.0,
            "transfer": 0.0, "total": total}


def max_open_qty(cash: float, price: float,
                 rate: float = FEE_RATE_DEFAULT, lot: int = LOT_DEFAULT) -> int:
    """这个价位最多能开几手（整手）：先按 `price×(1+rate)` 粗算，再逐手退到付得起。

    `docs/04` §2.2 的原算法：`qty = int(cash / (price×(1+rate)) // lot) × lot`，
    再 `while amount + fee > cash: qty -= lot`；`price <= 0` → `0`。
    """
    p = float(price or 0.0)
    budget = float(cash or 0.0)
    step = max(1, int(lot or LOT_DEFAULT))
    if p <= 0.0 or budget <= 0.0:
        return 0
    qty = int(budget / (p * (1.0 + float(rate))) // step) * step
    while qty > 0:
        amount = qty * p
        if amount + amount * float(rate) <= budget:
            return qty
        qty -= step
    return 0


def sellable(qty: int, today: int, allow_t0: bool = False) -> int:
    """可卖/可平数量（T+1）：`allow_t0` 全可卖，否则今日开仓那部分冻结（§2.4）。"""
    total = max(0, int(qty or 0))
    if allow_t0:
        return total
    return max(0, total - max(0, int(today or 0)))


def frozen(qty: int, today: int, allow_t0: bool = False) -> int:
    """状态条上「T+1 冻结」股数 = 持仓 − 可卖（`allow_t0` 时没有冻结）。"""
    total = max(0, int(qty or 0))
    return total - sellable(total, today, allow_t0)


# ---------------------------------------------------------------- 仓位四档（票 09）

#: 下单框的四档仓位（`docs/08` §2）：分数 → 界面上的说法。只认这四个
FRACTION_LABELS: dict[float, str] = {0.25: "1/4", 0.5: "1/2", 0.75: "3/4", 1.0: "全"}

#: 平仓侧说「可卖/可平」时指的那本账（`sell` 平多、`cover` 平空）
_CLOSING_LEGS = {"sell": "多头", "cover": "空头"}
_CLOSING_VERBS = {"sell": "可卖", "cover": "可平"}


def as_fraction(value: Any) -> float:
    """仓位档位只认 `1/4`(0.25) / `1/2`(0.5) / `3/4`(0.75) / `全`(1)；别的给 `BAD_CHOICE`。

    `1` 与 `1.0` 是同一档（界面按键递过来的是数字，不要因类型报错）。
    """
    try:
        got = float(value)
    except (TypeError, ValueError):
        raise KernelError("BAD_CHOICE",
                          f"仓位档位只有 1/4、1/2、3/4、全：{value!r}") from None
    for known in FRACTION_LABELS:
        if abs(got - known) < 1e-9:
            return known
    raise KernelError("BAD_CHOICE", f"仓位档位只有 1/4、1/2、3/4、全：{value!r}")


def _one_lot_cost(price: float, rate: float, lot: int) -> float:
    """一手的钱 = `lot × price × (1 + rate)`（含费，与 `max_open_qty` 的判据同一个式子）。"""
    return float(lot) * float(price) * (1.0 + float(rate))


def _leg_available(leg: dict[str, Any]) -> int:
    """这条腿现在能动多少股：有 `sellable` 就用它，否则 `qty − frozen`（都不许为负）。"""
    qty = max(0, int(leg.get("qty") or 0))
    if leg.get("sellable") is not None:
        return max(0, min(qty, int(leg["sellable"])))
    return max(0, qty - max(0, int(leg.get("frozen") or 0)))


def _opening_reason(side: str, label: str, budget: float, cash: float,
                    price: float, rate: float, lot: int) -> str:
    """开仓算不出股数时的原因：说清「这档能花多少」与「一手要多少」。"""
    if price <= 0.0:
        return "当前没有价格，算不出可下股数"
    one = _one_lot_cost(price, rate, lot)
    word = "开空" if side == "short" else "买入"
    if abs(budget - cash) < 1e-9:
        return f"可用资金 {cash:.2f} 元不足一手：一手{word}要 {one:.2f} 元"
    return f"{label} 仓位可动用 {budget:.2f} 元不足一手：一手{word}要 {one:.2f} 元"


def _closing_reason(side: str, label: str, leg_qty: int, available: int,
                    lot: int) -> str:
    """平仓算不出股数时的原因：没仓 / 全被 T+1 冻住 / 这一档不足一手。"""
    word = _CLOSING_LEGS.get(side, "持仓")
    verb = _CLOSING_VERBS.get(side, "可平")
    if leg_qty <= 0:
        return f"当前没有{word}持仓"
    if available <= 0:
        return (f"{verb} 0 股：{word} {leg_qty} 股全是今日开仓"
                f"（T+1 冻结，下一个交易日才能动）")
    return f"{verb} {available} 股 × {label} 不足一手（{lot} 股一手）"


def position_plan(account: dict[str, Any], price: float, side: str, fraction: Any,
                  *, lot: int = LOT_DEFAULT) -> dict[str, Any]:
    """给定档位算可下股数（票 09）——**算量与下单共用的唯一一份口径**。

    `account` 要的几个键（`domain.session.Session.account()` 的形状 + 算量补充）：

    ```
    cash       可用资金                       （买/开空按它 × 档位）
    fee_rate   手续费率（缺省 FEE_RATE_DEFAULT）
    long/short {qty, frozen} 或 {qty, sellable}  （卖/平空按它的可卖 × 档位）
    ```

    * 开仓侧（`buy`/`short`）：`预算 = cash × 档位` → `max_open_qty(预算)`（逐手退到付得起）；
    * 平仓侧（`sell`/`cover`）：`可卖 × 档位` 再**向下取整手**（`lot` 默认 100）。

    **永远向下取整、不出现负数、不超过可买上限**；算不出来返回 `qty=0` + `reason`
    （人话，可直接显示），**不抛业务异常** —— 只有方向/档位这些入参错误才是 `KernelError`。
    返回 `{qty, reason, cash, sellable, price}`：`sellable` 是这方向上能动的持仓股数
    （开仓侧不占持仓，恒 0）。
    """
    if side not in SIDES:
        raise KernelError("BAD_REQUEST", f"没有这个方向：{side or '（空）'}")
    step = max(1, int(lot or LOT_DEFAULT))
    unit = float(price or 0.0)
    data = dict(account or {})
    cash = float(data.get("cash") or 0.0)
    raw_rate = data.get("fee_rate", None)
    rate = FEE_RATE_DEFAULT if raw_rate is None else float(raw_rate)
    frac = as_fraction(fraction)
    label = FRACTION_LABELS[frac]

    qty = 0
    available = 0
    reason: str | None = None
    if side in OPENING_SIDES:
        budget = cash * frac
        qty = max_open_qty(budget, unit, rate, step)
        if qty <= 0:
            reason = _opening_reason(side, label, budget, cash, unit, rate, step)
    else:
        leg = dict((data.get("short") if side == "cover" else data.get("long")) or {})
        available = _leg_available(leg)
        qty = (int(available * frac) // step) * step
        if qty <= 0:
            reason = _closing_reason(side, label,
                                     max(0, int(leg.get("qty") or 0)), available, step)
    return {"qty": int(qty), "reason": reason, "cash": float(cash),
            "sellable": int(available), "price": float(unit)}


# ---------------------------------------------------------------- 持仓

@dataclass
class Leg:
    """一条腿的持仓（`docs/04` §2.3 的 `Leg`）：多空各一份，**分开记账**。

    `today` = 当日开仓数量（T+1 判据）；`code`/`mark_price` 只在有仓时非空。
    清仓时 `cost/code/mark_price` 一起归零（§2.1 末条）。
    """

    qty: int = 0
    cost: float = 0.0
    today: int = 0
    code: str = ""
    mark_price: float = 0.0

    @property
    def flat(self) -> bool:
        return self.qty <= 0

    def clear(self) -> None:
        """清仓：数量、成本、代码、标记价全部归零（v1 `engine.py:1008-1011`）。"""
        self.qty = 0
        self.cost = 0.0
        self.today = 0
        self.code = ""
        self.mark_price = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"qty": int(self.qty), "cost": float(self.cost), "today": int(self.today),
                "code": self.code, "mark_price": float(self.mark_price)}


def apply_fill(leg: Leg, cash: float, side: str, qty: int, price: float,
               rate: float = FEE_RATE_DEFAULT, code: str = "") -> dict[str, Any]:
    """把一笔成交落到现金与这条腿上（§2.1 的四行公式，逐条照抄）。

    调用前必须已经过 `validate_order`：本函数**不再**判整手/T+1/涨跌停/资金。
    返回 `amount / fees / fee_total / pnl / pnl_pct / cash_after`；开仓侧 `pnl` 为 None。
    """
    if side not in SIDES:
        raise KernelError("BAD_REQUEST", f"没有这个方向：{side}")
    amount = float(qty) * float(price)
    fees = calc_fees(amount, side, rate)
    fee = fees["total"]
    pnl: float | None = None
    pnl_pct: float | None = None
    if side == "buy":                       # 买开：付出现金，成本并入费用
        cash -= amount + fee
        new_qty = leg.qty + int(qty)
        leg.cost = (leg.cost * leg.qty + amount + fee) / new_qty
        leg.qty = new_qty
        leg.today += int(qty)
    elif side == "short":                   # 卖开：收到净现金，成本按净收入摊
        cash += amount - fee
        new_qty = leg.qty + int(qty)
        leg.cost = (leg.cost * leg.qty + amount - fee) / new_qty
        leg.qty = new_qty
        leg.today += int(qty)
    elif side == "sell":                    # 卖平：现金进、算多头盈亏
        basis = leg.cost * int(qty)
        cash += amount - fee
        pnl = amount - fee - basis
        pnl_pct = pnl / basis if basis else 0.0
        leg.qty -= int(qty)
    else:                                   # 买平：现金出、算空头盈亏
        basis = leg.cost * int(qty)
        cash -= amount + fee
        pnl = basis - amount - fee
        pnl_pct = pnl / basis if basis else 0.0
        leg.qty -= int(qty)
    if side in CLOSING_SIDES and leg.qty <= 0:
        leg.clear()
    elif side in OPENING_SIDES:
        leg.code = code or leg.code
        leg.mark_price = float(price)
    return {"amount": amount, "fees": fees, "fee_total": fee,
            "pnl": pnl, "pnl_pct": pnl_pct, "cash_after": float(cash)}


def validate_order(
    side: str,
    qty: int,
    price: float,
    *,
    lot: int = LOT_DEFAULT,
    rate: float = FEE_RATE_DEFAULT,
    cash: float = 0.0,
    long: Leg | None = None,
    short: Leg | None = None,
    allow_short: bool = False,
    allow_t0: bool = False,
    expired: bool = False,
    price_limit: bool = True,
    prev_close: float = 0.0,
    limit_pct: float = BOARD_LIMIT_PCT[BOARD_MAIN],
    force: bool = False,
) -> dict[str, Any]:
    """校验一单（整手 / 到期 / 做空开关 / T+1 / 涨跌停 / 资金），返回成交参数。

    通过 → `{side, action, qty, price, amount, fees, fee_total}`；不通过 → `KernelError`。
    `force=True`（结束训练强平）只绕过 **T+1**，仍守整手、持仓、资金。
    """
    if side not in SIDES:
        raise KernelError("BAD_REQUEST", f"没有这个方向：{side}")
    action = ACTIONS[side]
    step = max(1, int(lot or LOT_DEFAULT))
    shares = int(qty or 0)
    if shares <= 0:
        raise KernelError("ORDER_REJECTED", "数量必须大于0")
    if shares % step:
        raise KernelError("ORDER_REJECTED", f"数量必须是{step}的整数倍")
    leg = short if side in ("short", "cover") else long
    leg = leg or Leg()
    if side in ("short", "cover") and not allow_short:
        raise KernelError("SHORT_DISABLED", "开局未勾选「允许做空」")
    if side in OPENING_SIDES and expired:
        raise KernelError("EXPIRED",
                          "训练跨度已走完，只能平仓；点「结束并结算」出结果")
    if side in CLOSING_SIDES:
        if leg.qty <= 0:
            raise KernelError("ORDER_REJECTED",
                              f"当前没有{'空头' if side == 'cover' else '多头'}持仓")
        if shares > leg.qty:
            raise KernelError("ORDER_REJECTED", f"平仓数量超过持仓：{leg.qty} 股")
        if not force:
            limit = sellable(leg.qty, leg.today, allow_t0)
            if shares > limit:
                raise KernelError(
                    "ORDER_REJECTED",
                    f"T+1限制：今日开仓 {leg.today} 股不可平，可平 {limit} 股")
    else:
        if not force and price_limit:
            up, down = limit_prices(prev_close, limit_pct)
            if side == "buy" and float(price) >= up - 1e-6:
                raise KernelError("ORDER_REJECTED",
                                  f"价格 {fmt.price_text(price)} 已达涨停价 "
                                  f"{fmt.price_text(up)}，无法买入")
            if side == "short" and float(price) <= down + 1e-6:
                raise KernelError("ORDER_REJECTED",
                                  f"价格 {fmt.price_text(price)} 已至跌停价 "
                                  f"{fmt.price_text(down)}，无法卖出")
        if side == "buy":
            amount = shares * float(price)
            fee = amount * float(rate)
            if amount + fee > float(cash) + 1e-6:
                raise KernelError(
                    "ORDER_REJECTED",
                    f"可用资金不足：需要 {amount + fee:.2f}，可用 {float(cash):.2f}")
    amount = shares * float(price)
    fees = calc_fees(amount, side, rate)
    return {"side": side, "action": action, "qty": shares, "price": float(price),
            "amount": amount, "fees": fees, "fee_total": fees["total"]}

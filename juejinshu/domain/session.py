"""训练会话（票 04 开局/推进/到期；票 05 播放状态与缩放窗口；票 06 四向下单与持仓）。

## 口径（`docs/04` §3，v1 `engine.py:144-173` 的代码事实）

* `span_days` 的单位是**交易日**。窗口终点由 `blind.window_stop_index()` 逐根累加
  `max(1, trading_days)` 求得（唯一换算入口，别在这里写第二份）；`<=0` = 数据末根；
  库比跨度短就停在末根（不是错误）。
* 状态量 `expired` 是**锁存位**：走到终点置真，之后不回落（训练中不许往回翻，
  `forbid_back` 本期恒 True）。它**只拦新开仓**，平仓照常 —— 判定归票 06/09 用。
* `bar` 的 `prev_close` 取**上一根收盘**（日/周/月口径，`docs/04` §2.5），
  涨停/跌停与涨跌额都靠它；只有窗口首根没有上一根时才回落到数据自带的 `pre_close`。

## 四向交易与持仓（票 06，`docs/04` §2）

* 记账的**算术**全在 `domain/trading.py`（费用、成本、盈亏、T+1、涨跌停、整手），
  本文件只负责「什么时候调用它」—— 会话持有 `cash` / `long` / `short` / `trades`。
* 多空是**两本账**（`trading.Leg` 各一份）：平多不动空、平空不动多。
* `today`（当日开仓数量）只在 `next_bar()` 真的换了一根**且换了日期**时归零；
  取快照/缩放/切周期一律不动它（`docs/04` §2.4）。
* 成交记录 `trades[]` 保留**真日期与真代码**（CSV/存档要用，票 10/11），
  **不进快照**：投影与双盲打码在 `kernel/providers/live.py` 的出口处做（`docs/03` §10）。
* `force_close()` 给票 09 的「结束并结算」用：`force=True` 绕过 T+1（`docs/04` §2.4）。
* `mark_finished()`（票 09）：结算之后双盲解除 —— 真代码与真日期放开（`docs/04` §8：
  `hidden_name = hide_name and not finished`），回看 K 线才有日期。

## 结算要的两本日记（票 09，`docs/04` §6.3）

* `day_hold`：每个**到过的交易日**在当日末有没有持仓（每记一次权益就刷新一次，
  所以同一天先买后卖，留下的是「当日末」的那一份）；
* `trade_days`：哪些交易日发生过成交。
  「有持仓的交易日」= `day_hold` 为真 **或** 当日有成交；`空仓天数 = 训练历时 − 这个数`。
  v1 的 `equity_curve` 只有 `(date, 总值)`，这两件事都派生不出来 —— 所以只能会话自己记。
* `seek()`：复盘定位（点结算屏的一行 → 那根 K 线）。**只动游标**，不动账本、不写权益曲线、
  不清 `today`（它不是「换了一根」，是一次跳转）。

## 播放与缩放（票 05，`docs/02` §7.1、`docs/03` §5）


* 播放状态只有两个域：`playing` 与 `speed`（1/2/4）。**定时器在界面**（`docs/03` §4：
  播放由界面定时发 `replay.next`），域层只管状态与到期自动停 —— 走到终点就 `playing=False`，
  因为「到终点后还能继续推」本身就是越界。
* 缩放只改**可见根数**（`_zoom`，`None` = 跟随全部已揭示），范围 30 根 ~ 全部已揭示，
  百分比 = 全部已揭示 / 可见根数（整数）；**不改游标、不改 `_bars`**（判据 3）。
  可见窗口由**渲染层**按 `chart.zoom.visible` 截取（`ui/chart.js`），内核照旧给全量已揭示
  —— 两边都裁会出现「图上一半」的双重截断。

## 视图游标与交易游标（票 06，`adr/0012`、`docs/08` §5）

两条游标，别混：

* **交易游标**（`_cursor`，按交易日）决定 T+1、到期、结算、统计、存档 —— 本文件一条都没改口径；
* **视图游标**（`_view_index`，当日内第几根）决定图上画到哪一根，只对分钟周期有意义。

`step_view()` 是分钟周期的「下一根」：日内 +1；当日走完才调一次 `next_bar()`（交易游标 +1、
记权益、清 T+1、判到期）。

`step_level()` 是日/周/月周期的「下一根」（票 02，`spec.md` 的「『下一根』按级别」）：
推进到**下一根聚合的结束交易日**（周 = 该周最后一个交易日、月 = 该月最后一个交易日；
日线就是下一个交易日），中间逐日调 `next_bar()` —— 跨过的每个交易日按各自收盘记一次权益，
T+1 与到期锁存在真实的日期变化上判定，与「一天一天推」逐值等价。`next_bar()` 的
「推进一个交易日」语义没变（交易游标是它），本层只决定「推到哪一天」。
日/周/月下 `chart.view.index` 仍是交易游标本身（`cursor - start`）。

## 双盲（`docs/03` §10）

快照里不出现未来时间戳、不出现真代码与真名：
* `symbol` 在训练中恒为 `None`（结算后才由票 09 放开）；
* `symbol_label` 是假名 `GP########`；
* 隐藏日期时 `bar.time` 置 `""`，横轴由界面按 `index` 生成 `T-N`。

真代码只留在 `Session.code` 里（内核内部用：取数、存档、CSV），**不进快照**。
"""
from __future__ import annotations

import math
import random
from typing import Any, Sequence

from ..core import format as fmt
from ..core.config import Settings
from ..core.errors import KernelError
from ..data.pack import Bar
from . import blind, periods, trading

#: 未开局时状态条显示的名字（`docs/03` §7 的默认值）
IDLE_LABEL = "股票 A"
#: 训练中的周期：本票只做日线（其余 7 个周期归票 08）
TRAIN_PERIOD = periods.DEFAULT_PERIOD
#: 缩放下限：可见至少 30 根（`docs/02` §7.1）
MIN_VISIBLE = 30
#: 一次缩放档位换掉 20% 的可见根数（与 `design/ui-lab` 原型同口径，1.2 倍）
ZOOM_STEP = 1.2
#: 速度只认这三档（`docs/03` §5）
SPEED_CHOICES = (1, 2, 4)


def zoom_bounds(revealed: int) -> tuple[int, int]:
    """可见根数的合法区间 `(下限, 上限)`：30 根 ~ 已揭示全量（已揭示不足 30 就贴着它）。"""
    total = max(0, int(revealed))
    return (min(MIN_VISIBLE, total), total)


def _fmt_date(date: int) -> str:
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _as_shares(value: Any) -> int:
    """数量必须是整数（`100.0` 可以，`100.5` 与 `"abc"` 不行）。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise KernelError("ORDER_REJECTED", "数量必须是整数") from None
    if number != int(number):
        raise KernelError("ORDER_REJECTED", "数量必须是整数")
    return int(number)


def _as_price(value: Any) -> float:
    """价格必须是正数（成交价不会 <= 0；坏值别混进账本）。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise KernelError("ORDER_REJECTED", "价格必须是数字") from None
    if not (number > 0.0):
        raise KernelError("ORDER_REJECTED", "价格必须大于0")
    return number


class Session:
    """一局训练。

    `open()` 之后才有一局；`close()` 回到未开局。所有读出的都是**副本**，
    调用方改不动会话内部状态（界面每 4 Hz 取一次快照，别让它顺手改坏一局）。
    """

    def __init__(self, settings: Any = None) -> None:
        self.settings = settings if settings is not None else Settings()
        self.pack: Any = None
        self.seed: int | None = None
        # 一局的状态（未开局时全是空值）
        self.code: str | None = None          # 真代码：只在内核里流转
        self.label: str = IDLE_LABEL
        self._bars: list[Bar] = []
        self._start = 0
        self._stop = 0
        self._cursor = 0
        self._opened = False
        self._expired = False
        self.playing = False
        self.speed = 1
        #: 可见根数；`None` = 跟随全部已揭示（用户一放大就变成具体根数）
        self._zoom: int | None = None
        #: 视图游标：当日已揭示到第几根（0 基；只对分钟周期有意义，票 06 / `adr/0012`）
        self._view_index = 0
        #: 结算过了没有（`docs/04` §8：结算后真名/真日期放开）
        self._finished = False
        #: 第几局（每 `open()` 一次 +1；界面靠它认「这是新的一局」，
        #: 比如到期原因「一局只弹一次」要在新局重新算 —— 票 09）
        self.game_id = 0
        # -- 交易状态（票 06）：一局的钱、两本账、成交与权益曲线 --------------
        self.cash: float = float(getattr(self.settings, "initial_cash", 100000.0))
        #: 本局初始资金（票 08 / release-1.0）：开局抓一次，进快照 `account.initial_cash`。
        #: 设置里的 `initial_cash` 是「**下一局**默认值」，局中可改 —— 拿它当这一局的分母会漂。
        self._initial_cash: float = float(self.cash)
        #: 抓上面那个数时的那份 `Settings` 对象。读档（`archive.restore_session`）会把
        #: `settings` 整份换成存档里那一份：对象不再是这一份 → `initial_cash` 改取存档的值。
        self._initial_settings: Any = self.settings
        self.long: trading.Leg = trading.Leg()
        self.short: trading.Leg = trading.Leg()
        self.realized: float = 0.0
        #: 成交记录（**全字段**，含真日期与真代码；不进快照，票 10/11 用）
        self.trades: list[dict[str, Any]] = []
        #: `[(date, 总资产)]`，同一天只保留末点（`docs/04` §6.1）
        self.equity_curve: list[tuple[int, float]] = []
        #: 每日末是否有持仓 / 哪些交易日有成交（`flat_days` 的来源，`docs/04` §6.3）
        self.day_hold: dict[int, bool] = {}
        self.trade_days: set[int] = set()
        #: 「观望」计数（`order.hold` 只记账不成交，`docs/03` §5）
        self.watch_count: int = 0
        #: 真名与市场（涨跌停档位/展示用）；`None` = 还没查过
        self._meta: tuple[str, str] | None = None

    # -- 形状 ---------------------------------------------------------
    def __repr__(self) -> str:
        if not self._opened:
            return "Session(idle)"
        return (f"Session({self.code!r} {self.label} "
                f"{self._cursor - self._start + 1}/{self._stop - self._start + 1})")

    @property
    def opened(self) -> bool:
        return self._opened

    @property
    def expired(self) -> bool:
        """锁存位：走到跨度末端置真，之后不回落（`docs/04` §3）。"""
        return self._expired

    @property
    def finished(self) -> bool:
        """这一局结算过了（结算后就是复盘态：真名与真日期放开，`docs/04` §8）。"""
        return self._finished

    @property
    def start_index(self) -> int:
        """窗口起点在日线里的绝对下标（存档/复盘要用；**不进快照**）。"""
        return self._start

    @property
    def stop_index(self) -> int:
        """窗口终点（含）的绝对下标。"""
        return self._stop

    @property
    def cursor(self) -> int:
        """当前根的绝对下标。"""
        return self._cursor

    @property
    def bars(self) -> list[Bar]:
        """**已揭示**的 bars（含左侧上下文）；双盲的裁剪点就在这里。"""
        if not self._opened:
            return []
        return list(self._bars[: self._cursor + 1])

    @property
    def all_bars(self) -> list[Bar]:
        """整条日线（指标预热/聚合要用；**不许**放进快照）。"""
        return list(self._bars)

    def bar(self) -> Bar | None:
        if not self._opened or not self._bars:
            return None
        return self._bars[self._cursor]

    def revealed_count(self) -> int:
        """已揭示根数（含左侧上下文）；未开局 = 0。"""
        if not self._opened:
            return 0
        return self._cursor + 1

    # -- 开局 ---------------------------------------------------------
    def open(self, settings: Any = None, pack: Any = None,
             seed: int | None = None, symbol: str | None = None) -> dict[str, Any]:
        """开局：随机选票选段、建游标，返回会话快照。

        `settings` 缺省用构造时那份；`pack` 是 `docs/03` §2 的唯一取数入口
        （`periods.directory_pack(lib)`，PC 上就是资源库目录）；`symbol` 给了就
        不随机（开局面板的「指定股票」）。
        **先确认数据装得下再进场** —— 选不出就抛 `DATA_NOT_READY`，界面不换屏。
        """
        if self._opened:
            raise KernelError("BAD_PHASE", "已经在一局里了；先结束或放弃这一局")
        if settings is not None:
            self.settings = settings
        if pack is not None:
            self.pack = pack
        if self.pack is None:
            raise KernelError("DATA_NOT_READY", "没有数据源，开不了局")
        self.seed = seed
        resource = self._resource()
        rng = random.Random(seed) if seed is not None else None
        span = int(getattr(self.settings, "span_days", 0) or 0)
        picked = blind.pick(resource, span, rng,
                            pool_filter=getattr(self.settings, "pool_filter", "stock"),
                            symbol=symbol)
        bars = list(self.pack.bars(picked.symbol, TRAIN_PERIOD))
        if not bars:
            raise KernelError("DATA_NOT_READY",
                              f"取不到 {picked.symbol} 的日线（资源库不完整）")
        self.code = picked.symbol
        self._bars = bars
        self._start = min(picked.start_index, len(bars) - 1)
        self._stop = blind.window_stop_index(bars, self._start, span)
        self._cursor = self._start
        self._opened = True
        self._expired = self._cursor >= self._stop
        self._finished = False
        self.game_id += 1
        self.playing = False
        self.speed = 1
        self._zoom = None
        self._view_index = 0
        self._meta = None
        self._reset_book()
        self._snapshot_equity()
        self.label = self._label_for(picked)
        return self.snapshot()

    def _resource(self) -> Any:
        """从 pack 拿资源库清单（选票要 `stocks()`，`docs/03` §2 的窄口之外的一跳）。"""
        resource = getattr(self.pack, "lib", None)
        if resource is None:
            raise KernelError("DATA_NOT_READY", "数据源不可用：取不到资源库清单")
        return resource

    def _label_for(self, picked: blind.BlindPick) -> str:
        """双盲开启 → 假名；关闭 → 真名（`docs/04` §8）。"""
        if bool(getattr(self.settings, "hide_name", True)):
            return picked.label
        return self._symbol_meta()[0] or picked.symbol

    def close(self) -> None:
        """放弃这一局（票 09 的「结算」不走这里）。"""
        self.code = None
        self.label = IDLE_LABEL
        self._bars = []
        self._start = self._stop = self._cursor = 0
        self._opened = False
        self._expired = False
        self._finished = False
        self.playing = False
        self.speed = 1
        self._zoom = None
        self._view_index = 0
        self._meta = None
        self._reset_book()

    def mark_finished(self) -> None:
        """标记「这一局结算完了」：真名与真日期从此放开（`docs/04` §8、`docs/03` §10）。

        只放宽**展示**：账本、成交、游标一个都不动 —— 结算屏与「回看 K 线」都还要用
        它们（点行跳转靠 `seek()`）。
        """
        self._finished = True
        self.playing = False
        name = self._symbol_meta()[0]
        if name:
            self.label = name

    # -- 交易账本（票 06）----------------------------------------------
    def _reset_book(self) -> None:
        """把一局的钱与账本恢复成初始状态（开新局 / 放弃这一局都走这里）。"""
        self.cash = float(getattr(self.settings, "initial_cash", 100000.0))
        # 票 08：**这一局**的初始资金 = 开局这一刻的钱；`settings.initial_cash` 只是下一局的默认值
        self._initial_cash = float(self.cash)
        self._initial_settings = self.settings
        self.long = trading.Leg()
        self.short = trading.Leg()
        self.realized = 0.0
        self.trades = []
        self.equity_curve = []
        self.day_hold = {}
        self.trade_days = set()
        self.watch_count = 0

    def _fee_rate(self) -> float:
        return float(getattr(self.settings, "fee_rate", trading.FEE_RATE_DEFAULT))

    def _lot(self) -> int:
        return int(getattr(self.settings, "lot", trading.LOT_DEFAULT) or trading.LOT_DEFAULT)

    def _allow_t0(self) -> bool:
        return bool(getattr(self.settings, "allow_t0", False))

    def _allow_short(self) -> bool:
        return bool(getattr(self.settings, "allow_short", False))

    def price(self) -> float:
        """当前成交参考价 = 当前根收盘（`docs/04` §2.1 的 `price` 缺省值）。"""
        bar = self.bar()
        return float(bar.close) if bar is not None else 0.0

    def equity(self) -> float:
        """总资产 = 现金 + 多头市值 − 空头市值（`docs/04` §2.3）。"""
        price = self.price()
        return float(self.cash) + self.long.qty * price - self.short.qty * price

    @property
    def initial_cash(self) -> float:
        """本局初始资金（票 08 / release-1.0）：`open()` 那一刻抓的资金，**不是**设置里那个下一局默认值。

        设置页改的 `initial_cash` 只对**下一局**生效（`docs/02` §6）；这一局的钱在
        `_reset_book()` 里抓一次，之后 `settings` 再换对象也不动它 —— 状态条据此算
        「总资产 − 初始资金」，与结算页第 4 项同一个分母。

        读档（`archive.restore_session`）会把 `settings` 整份换成**存档里那一份**
        （存档写的就是开局时的 `session.settings`），所以这时取它的 `initial_cash`：
        这也是「复盘态从存档里读得到本局初始资金」的那条路。
        """
        if self.settings is not self._initial_settings:
            return float(getattr(self.settings, "initial_cash", 100000.0))
        return float(self._initial_cash)

    def account(self) -> dict[str, Any]:
        """`account` 分区（`docs/03` §7）：现金 / 总资产 / 两本账 / 冻结。"""
        price = self.price()
        return {
            "cash": float(self.cash),
            "equity": self.equity(),
            "long": {"qty": int(self.long.qty), "cost": float(self.long.cost),
                     "frozen": trading.frozen(self.long.qty, self.long.today,
                                              self._allow_t0())},
            "short": {"qty": int(self.short.qty), "cost": float(self.short.cost)},
            "stop_price": None,
        }

    def _symbol_meta(self) -> tuple[str, str]:
        """`(真名, 市场)`：涨跌停档位要判 ST 与北交所，展示要用真名。取不到就给空串。"""
        if self._meta is None:
            name, market = "", ""
            try:
                resource = self._resource()
                name = blind.symbol_name(resource, self.code or "")
                for row in resource.stocks() or []:
                    if str(row.get("code") or "") == (self.code or ""):
                        market = str(row.get("market") or "")
                        break
            except KernelError:
                pass
            self._meta = (name, market)
        return self._meta

    def _limit_pct(self) -> float:
        """这一根适用的涨跌停档位：板块/当期名判一次，再让这根 K 自己的涨跌幅兜底。

        为什么要兜底：`stocks.json` 只有**当期**名字，`ST` 是「今天」的属性；把今天的
        ±5% 套到十年前 ±10% 的 K 线上，会把一根正常的 −5.85% 误判成跌停（票 20）。
        """
        name, market = self._symbol_meta()
        pct = trading.limit_pct_for(self.code or "", name, market)
        return trading.limit_pct_for_bar(pct, self._prev_close(), self.price())

    def _snapshot_equity(self) -> None:
        """把当前总资产记进权益曲线：同一天只更新末点，新的一天追加（`docs/04` §6.1）。

        顺手记下「当日末有没有持仓」（`day_hold`，最后观察到的状态覆盖之前的）：
        `flat_days` 的唯一来源（`docs/04` §6.3）。
        """
        bar = self.bar()
        if bar is None:
            return
        date = int(bar.date)
        value = self.equity()
        if self.equity_curve and self.equity_curve[-1][0] == date:
            self.equity_curve[-1] = (date, value)
        else:
            self.equity_curve.append((date, value))
        self.day_hold[date] = (self.long.qty + self.short.qty) > 0

    def active_day_count(self) -> int:
        """有持仓的交易日数：当日末有仓 **或** 当日有成交（`docs/04` §6.3）。"""
        active = {date for date, held in self.day_hold.items() if held}
        active |= self.trade_days
        return len(active)

    def _record_trade(self, side: str, qty: int, price: float, order: dict[str, Any],
                      fill: dict[str, Any], reason: str,
                      *, basis: float = 0.0,
                      bar_time: int | None = None) -> dict[str, Any]:
        bar = self.bar()
        date = int(bar.date) if bar is not None else 0
        trade = {
            "seq": len(self.trades) + 1,
            # 标记/成交表按 `chart.bars` 的绝对下标定位（`docs/03` §7 的 `index`）
            "index": max(0, self.revealed_count() - 1),
            "date": date,
            "time": _fmt_date(date) if date else "",
            # 「记在哪一根」（票 03，只增）：分钟档 = 视图游标那根分钟 K 的 `HHMM`；
            # 日 / 周 / 月档没有「哪一分钟」可言 → `None`。**不进 CSV**（15 列是硬门），
            # 跟着快照与存档的 `trades[]` 走（`live.TRADE_KEYS`）。
            "bar_time": None if bar_time is None else int(bar_time),
            "action": order["action"],
            "side": side,
            "code": self.code or "",
            "price": float(price),
            "qty": int(qty),
            "amount": float(fill["amount"]),
            "fees": dict(fill["fees"]),
            "fee_total": float(fill["fee_total"]),
            "cash_after": float(fill["cash_after"]),
            "pnl": fill["pnl"],
            "pnl_pct": fill["pnl_pct"],
            # 成本价 / 参考成本（CSV 第 6/12 列，`docs/04` §9.1）：这一笔成交时那条腿的
            # 单位成本 —— 开仓取成交后的 `leg.cost`，平仓取平仓前的 `leg.cost`（v1 同口径）。
            # 只在会话内部流转，**不进快照**（`trades[]` 的键由 `live.TRADE_KEYS` 定）。
            "cost_basis": float(basis),
            "ref_cost": float(basis),
            "reason": str(reason or ""),
        }
        self.trades.append(trade)
        self.trade_days.add(date)
        return trade

    # -- 播放（定时器在界面，`docs/03` §4）-----------------------------
    def play(self) -> dict[str, Any]:
        """开始播放（到终点不启动：没有可推的下一根）。"""
        self._require_open()
        if not self._expired:
            self.playing = True
        return self.snapshot()

    def pause(self) -> dict[str, Any]:
        """暂停播放（幂等：本来没播也返回同一份快照）。"""
        self._require_open()
        self.playing = False
        return self.snapshot()

    def set_speed(self, speed: Any) -> dict[str, Any]:
        """调速：只认 1/2/4（`docs/03` §5），其它值抛 `BAD_CHOICE`。"""
        self._require_open()
        try:
            wanted = int(speed)
        except (TypeError, ValueError):
            wanted = 0
        if wanted not in SPEED_CHOICES:
            raise KernelError("BAD_CHOICE", f"速度只能是 1 / 2 / 4，收到 {speed!r}")
        self.speed = wanted
        return self.snapshot()

    def _require_open(self) -> None:
        if not self._opened:
            raise KernelError("BAD_PHASE", "还没开局：先开始训练")

    # -- 缩放（只改可见根数，`docs/02` §7.1）---------------------------
    def _zoom_total(self, total: Any = None) -> int:
        """可见窗口的「全部」是几根。

        日线 = 已揭示根数；切到别的周期时 `chart.bars` 是聚合后的根数（票 08），
        由调用方把 `len(chart.bars)` 递进来 —— 缩放/百分比一律按**图上那一段**算，
        否则 5 分钟 480 根会被日线根数夹住，「全部已揭示」永远回不去。
        """
        if total is None:
            return self.revealed_count()
        try:
            return max(0, int(total))
        except (TypeError, ValueError):
            return self.revealed_count()

    def zoom_view(self, total: Any = None) -> dict[str, Any]:
        """`chart.zoom` 分区要的三个值：可见根数 / 已揭示全量 / 整数百分比。"""
        total = self._zoom_total(total)
        if not total:
            return {"visible": 0, "total": 0, "pct": 100.0}
        visible = self._visible_now(total)
        pct = round(total / visible * 100) if visible else 100
        return {"visible": visible, "total": total, "pct": float(pct)}

    def set_visible(self, visible: Any, total: Any = None) -> dict[str, Any]:
        """把可见根数定到 `visible`（越界夹到 `zoom_bounds` 里），返回 `chart.zoom`。"""
        self._require_open()
        total = self._zoom_total(total)
        lo, hi = zoom_bounds(total)
        try:
            wanted = int(visible)
        except (TypeError, ValueError):
            wanted = lo
        clamped = max(lo, min(hi, wanted))
        # 顶到全量就回到「跟随已揭示」：推进后仍然是 100%，不会飘到 1xx%
        self._zoom = None if clamped >= total else clamped
        return self.zoom_view(total)

    def zoom(self, delta: Any, total: Any = None) -> dict[str, Any]:
        """按档位缩放：`delta<0` 放大（可见更少、百分比更大），`delta>0` 缩小。"""
        self._require_open()
        total = self._zoom_total(total)
        try:
            steps = int(delta)
        except (TypeError, ValueError):
            steps = 0
        if not steps:
            return self.zoom_view(total)
        target = self._visible_now(total)
        for _ in range(abs(steps)):
            target = (math.floor(target / ZOOM_STEP) if steps < 0
                      else math.ceil(target * ZOOM_STEP))
        return self.set_visible(target, total)

    def _visible_now(self, total: int) -> int:
        """当前可见根数：`_zoom` 为 None = 跟随全部已揭示，否则夹在合法区间里。"""
        lo, hi = zoom_bounds(total)
        if self._zoom is None:
            return hi
        return max(lo, min(hi, int(self._zoom)))

    # -- 推进 ---------------------------------------------------------
    def next_bar(self) -> dict[str, Any]:
        """推进一根（到终点就停住、锁存 `expired` 并**自动暂停**），返回新的会话快照。

        T+1 的 `today` 只在**真的换了一根且换了日期**时归零（`docs/04` §2.4）：
        日线上每根都换日，分钟线上只有跨日那根才清 —— 原地重绘/切周期不走这里。
        """
        self._require_open()
        if self._cursor < self._stop:
            previous = self._bars[self._cursor]
            self._cursor += 1
            self._view_index = 0          # 新的一天：视图游标回到当日起点（票 06）
            if self._bars[self._cursor].date != previous.date:
                self.long.today = 0
                self.short.today = 0
        if self._cursor >= self._stop:
            self._expired = True
            self.playing = False          # 到期即停：播放不许推过终点
        self._snapshot_equity()
        return self.snapshot()

    # -- 按级别推进（票 02：日/周/月的「下一根」，`adr/0012` 的交易游标不动）----
    def level_target(self, period: str) -> int:
        """本级别「下一根」要推进到的交易日（绝对下标，已夹在窗口内）。

        日 / 周 / 月都是**下一根聚合的结束交易日**：日线 = 下一个交易日、周线 = 下一周
        最后一个交易日、月线 = 下个月最后一个交易日。分组口径直接复用
        `periods.aggregate_daily`（与 `chart.bars` 同一份，不在这里另写一套周/月键），
        所以「图上多一根」与「游标走到哪」永远说的是同一件事。

        当前组已经是窗口里最后一组（没有下一根）时退回窗口终点 `_stop`：周 / 月也得能
        把游标推到跨度末端，否则在末段按「下一根」永远到期不了。
        """
        self._require_open()
        if periods.is_minute(period):
            raise KernelError("BAD_REQUEST", "分钟周期的「下一根」走视图游标（step_view）")
        tail = self._bars[self._cursor:self._stop + 1]
        groups = periods.aggregate_daily(tail, period)     # `1d` 原样、`1w`/`1M` 分组
        if len(groups) < 2:
            return self._stop                              # 没有下一根聚合
        end = int(groups[1].date)                          # 下一组的结束交易日
        for offset, bar in enumerate(tail):
            if int(bar.date) == end:
                return self._cursor + offset
        return self._stop                                  # pragma: no cover — 日期唯一

    def step_level(self, period: str) -> dict[str, Any]:
        """按当前级别推进一步（「下一根」在日 / 周 / 月上的入口）。

        推到 `level_target(period)` 那根为止，中间**逐日调 `next_bar()`**：跨过的每个
        交易日按自己的收盘各记一次权益，T+1 解锁与到期锁存都在真实的日期变化上判定 ——
        与「一天一天推」逐值等价（本方法不另写一套记账，只决定「推到哪一天」）。
        已在窗口终点时也走一次 `next_bar()`（锁存到期、停播），与旧行为一致。
        """
        self._require_open()
        target = self.level_target(period)
        self.next_bar()                    # 至少推一下：窗口终点也要锁存到期 / 停播
        while self._cursor < target:
            self.next_bar()
        return self.snapshot()

    # -- 视图游标（票 06：分钟周期一根一根推，`adr/0012`、`docs/08` §5）----
    def reset_view(self, index: Any = 0) -> None:
        """视图游标回到当日起点（开局 / 换周期 / `seek()` 都走这里）。

        日线周期下它恒为 0：那时 `chart.view.index` 由交易游标算，两条游标不会各走各的。
        """
        try:
            self._view_index = max(0, int(index or 0))
        except (TypeError, ValueError):
            self._view_index = 0

    def _day(self) -> int:
        """交易游标所在的那一天（`chart.view.day` 的来源）。"""
        if not self._opened or not self._bars:
            return 0
        return int(self._bars[self._cursor].date)

    def minute_frame(self, window: Sequence[Bar]) -> tuple[list[Bar], int]:
        """分钟窗口 → `(按视图游标裁好的 bars, 当日总根数)`。

        **视图游标的唯一裁剪点**（`docs/03` §10 的单点裁剪）：
        「哪几天已揭示」由 `Session.bars` 决定（调用方拿它的日期去取分钟），这里只管
        「当日已揭示到第几根」—— 当日只给到 `view_index` 那根，更早的日子给全量。
        窗口里 `date > 当日` 的根一律丢掉（防御：取数区间写错也不许漏未来）。
        """
        if not self._opened:
            return [], 0
        day = self._day()
        before: list[Bar] = []
        today: list[Bar] = []
        for bar in window:
            if bar.date < day:
                before.append(bar)
            elif bar.date == day:
                today.append(bar)
        return before + today[: self._view_index + 1], len(today)

    def view_payload(self, period: str, bars_in_day: Any = 0) -> dict[str, Any]:
        """`chart.view`（`docs/08` §5 的 5 个字段，一个不多一个不少）。

        * 日 / 周 / 月：一根就是一天，`index` = 交易游标（= `session.index`），`bars_in_day` = 1；
        * 分钟：`index` = 当日内第几根，`bars_in_day` = 当日这根周期的总根数（半天市照实算），
          `at_day_end` = 已到当日末根（再推一次就换日）；
        * 隐藏日期时 `day` 给 0 —— 与 `session.bar.time` / `chart.bars[].t` 同一口径
          （`docs/03` §10：同一根 K 线的日期字段不能一个有值一个没有）。
        """
        if not self._opened:
            return {"period": period, "index": 0, "day": 0,
                    "bars_in_day": 0, "at_day_end": False}
        day = self._day()
        hide = bool(getattr(self.settings, "hide_date", True)) and not self._finished
        if not periods.is_minute(period):
            return {"period": period, "index": max(0, self._cursor - self._start),
                    "day": 0 if hide else day, "bars_in_day": 1, "at_day_end": True}
        try:
            count = max(0, int(bars_in_day))
        except (TypeError, ValueError):
            count = 0
        index = min(self._view_index, count - 1) if count else 0
        return {"period": period, "index": index, "day": 0 if hide else day,
                "bars_in_day": count, "at_day_end": bool(count) and index >= count - 1}

    def step_view(self, bars_in_day: Any) -> bool:
        """分钟周期的「下一根」：视图游标 +1；当日走完就推一个交易日并归零。

        返回 True = 这一下**真的换了一天**（`next_bar()` 同一套：清 T+1、记权益、判到期）。
        已在窗口终点时交易游标推不动，视图停在当日末根（不回到当日第一根，否则像倒带）。
        `bars_in_day == 0`（这天没有分钟数据）时没有日内可推的根，直接按换日处理。
        """
        self._require_open()
        try:
            limit = max(1, int(bars_in_day))
        except (TypeError, ValueError):
            limit = 1
        if self._view_index + 1 < limit:
            self._view_index += 1
            return False
        if self._cursor < self._stop:
            self.next_bar()                   # 交易游标 +1；`next_bar` 里已把视图归零
            return True
        self._view_index = limit - 1          # 窗口终点：停在末根
        return False

    # -- 下单（票 06：撮合与持仓；下单框的渲染归票 07）------------------
    def submit_order(self, side: str, qty: Any, price: Any = None, *,
                     force: bool = False, reason: str = "",
                     bar_time: int | None = None) -> dict[str, Any]:
        """四向下单：校验 → 记账 → 写成交记录，返回这一笔（`docs/03` §7 的键）。

        `price` 缺省 = 当前根收盘。校验（整手/T+1/涨跌停/资金/做空/到期）全在
        `trading.validate_order`，记账全在 `trading.apply_fill` —— 本方法只做胶水。
        `force=True`（票 09 强平）绕过 T+1；到期状态只拦开仓（`buy`/`short`）。

        `bar_time`（票 03，只增）= 这一笔「记在哪一根分钟 K 上」的 `HHMM`。哪根由**调用方**
        决定（内核的 `chart.period` / 视图游标都在 provider 那一层，域层不认识周期），
        日 / 周 / 月档传 `None`。它只进快照与存档，不进 CSV。
        """
        self._require_open()
        name = str(side or "")
        if name not in trading.SIDES:
            raise KernelError("BAD_REQUEST", f"没有这个方向：{name or '（空）'}")
        shares = _as_shares(qty)
        unit = self.price() if price is None else _as_price(price)
        order = trading.validate_order(
            name, shares, unit,
            lot=self._lot(), rate=self._fee_rate(), cash=self.cash,
            long=self.long, short=self.short,
            allow_short=self._allow_short(), allow_t0=self._allow_t0(),
            expired=self.expired,
            price_limit=bool(getattr(self.settings, "price_limit", True)),
            prev_close=self._prev_close(), limit_pct=self._limit_pct(),
            force=force,
        )
        leg = self.short if name in ("short", "cover") else self.long
        basis_before = float(leg.cost)
        fill = trading.apply_fill(leg, self.cash, name, shares, unit,
                                  self._fee_rate(), self.code or "")
        self.cash = fill["cash_after"]
        if fill["pnl"] is not None:
            self.realized += float(fill["pnl"])
        # 成本价：开仓取成交后的腿成本（含费用摊薄），平仓取平仓前的腿成本（v1 同口径）
        basis = float(leg.cost) if name in trading.OPENING_SIDES else basis_before
        trade = self._record_trade(name, shares, unit, order, fill, reason, basis=basis,
                                   bar_time=bar_time)
        self._snapshot_equity()
        return trade

    def _plan_account(self) -> dict[str, Any]:
        """算量要的账户视图（`trading.position_plan` 的入参）。

        **不进快照**：`account()` 的键是定稿的（`docs/03` §7），这里只多给算量要的两样 ——
        `fee_rate`（否则算量用的是默认费率、下单用的是设置里的费率，两边会差一点）
        与空头腿的 `frozen`（平空同样扣 T+1，`validate_order` 走的是同一个 `sellable`）。
        """
        return {
            "cash": float(self.cash),
            "fee_rate": self._fee_rate(),
            "long": {"qty": int(self.long.qty),
                     "frozen": trading.frozen(self.long.qty, self.long.today,
                                              self._allow_t0())},
            "short": {"qty": int(self.short.qty),
                      "frozen": trading.frozen(self.short.qty, self.short.today,
                                               self._allow_t0())},
        }

    def _plan_block(self, side: str) -> str | None:
        """算量侧「这一单现在根本下不了」的两种情形（与 `order_intent` 同文案）。

        它们不是算术（算术在 `trading.position_plan`），是策略前置：做空没开、到期只拦开仓。
        放进算量里，界面才不会先显示一个股数、提交时再被拒。
        """
        if side in ("short", "cover") and not self._allow_short():
            return "开局未勾选「允许做空」"
        if side in trading.OPENING_SIDES and self.expired:
            return "训练跨度已走完，只能平仓；点「结束并结算」出结果"
        return None

    def position_plan(self, side: str, fraction: Any,
                      price: Any = None) -> dict[str, Any]:
        """给定档位算可下股数（票 09，`docs/08` §2）：**算量与下单同一份口径**。

        算术全在 `trading.position_plan`（本方法只递账户视图 + 做策略前置），所以
        界面从 `order.plan` 拿到的数就是 `order.submit {fraction}` 会成交的数。
        `price` 缺省 = 当前收盘；算不出来**不抛异常**：`qty=0` + `reason`（人话）。
        """
        self._require_open()
        name = str(side or "")
        if name not in trading.SIDES:
            raise KernelError("BAD_REQUEST", f"没有这个方向：{name or '（空）'}")
        unit = self.price() if price is None else _as_price(price)
        plan = trading.position_plan(self._plan_account(), unit, name, fraction,
                                     lot=self._lot())
        blocked = self._plan_block(name)
        if blocked:
            plan["qty"] = 0
            plan["reason"] = blocked
        return plan

    def order_intent(self, side: str, price: Any = None) -> dict[str, Any]:
        """下单框要的初值（`dialogs.order`，`docs/03` §7）：默认数量 = 最大可买/可卖。

        这里也做「这一单根本下不了」的拦截（做空关闭 / 到期 / 没有可平的仓），
        因为界面置灰只是提示，内核才是判据（`docs/03` §11 的 disabled + `KernelError`）。
        数量走 `position_plan(全)`：算量只有一个入口，别在这里写第二套。

        `price` 缺省 = 当前根收盘；分钟档由 provider 递「视图游标那根分钟 K 的收盘」
        （票 03：填进框里的价、算出来的量、提交时的成交价必须是同一份口径）。
        """
        self._require_open()
        name = str(side or "")
        if name not in trading.SIDES:
            raise KernelError("BAD_REQUEST", f"没有这个方向：{name or '（空）'}")
        if name in ("short", "cover") and not self._allow_short():
            raise KernelError("SHORT_DISABLED", "开局未勾选「允许做空」")
        if name in trading.OPENING_SIDES and self.expired:
            raise KernelError("EXPIRED",
                              "训练跨度已走完，只能平仓；点「结束并结算」出结果")
        price = self.price() if price is None else _as_price(price)
        most = int(self.position_plan(name, 1.0, price)["qty"])
        if name == "sell" and self.long.qty <= 0:
            raise KernelError("ORDER_REJECTED", "当前没有多头持仓")
        if name == "cover" and self.short.qty <= 0:
            raise KernelError("ORDER_REJECTED", "当前没有空头持仓")
        if name in trading.CLOSING_SIDES and most <= 0:
            raise KernelError(
                "ORDER_REJECTED",
                f"T+1限制：今日开仓 {self.long.today if name == 'sell' else self.short.today}"
                " 股不可平，可平 0 股")
        return {"side": name, "qty": int(most), "price": float(price),
                "max_qty": int(most), "reason": ""}

    def submit_dialog(self, side: str, qty: Any, price: Any = None, *,
                      bar_time: int | None = None) -> dict[str, Any]:
        """`order.submit` 的域层入口：与 `submit_order` 同义（缺省价 = 当前收盘）。

        `bar_time` 由 provider 按「当前周期 + 视图游标」算好递进来（票 03）。
        """
        return self.submit_order(side, qty, price, bar_time=bar_time)

    def hold(self) -> dict[str, Any]:
        """观望（H）：只记一次决策，不产生成交、不动资金（`docs/03` §5）。"""
        self._require_open()
        self.watch_count += 1
        return {"count": int(self.watch_count), "cash": float(self.cash),
                "qty": int(self.long.qty + self.short.qty)}

    def force_close(self, price: Any = None) -> list[dict[str, Any]]:
        """结束训练的强平（票 09 的「结束并结算」）：先平空、再平多，**绕过 T+1**。

        没有持仓时返回空列表（不是错误：空仓结算很正常）。
        """
        self._require_open()
        unit = self.price() if price is None else _as_price(price)
        out: list[dict[str, Any]] = []
        for side, leg in (("cover", self.short), ("sell", self.long)):
            if leg.qty > 0:
                out.append(self.submit_order(side, leg.qty, unit, force=True,
                                             reason="结束训练强平"))
        return out

    # -- 买卖点理由与删除成交（票 10，`adr/0005` 单源）------------------
    def find_trade(self, seq: Any) -> dict[str, Any]:
        """按成交序号找那一笔（`trades[].seq`，界面行上的 `data-seq`）。"""
        try:
            wanted = int(seq)
        except (TypeError, ValueError):
            raise KernelError("BAD_ARGS", "成交序号要是整数") from None
        for trade in self.trades:
            if int(trade.get("seq") or 0) == wanted:
                return trade
        raise KernelError("BAD_ARGS", f"没有这一笔成交：{wanted}")

    def set_reason(self, seq: Any, text: Any) -> dict[str, Any]:
        """写/改那一笔成交的理由（图上气泡、CSV、交易日志、结算右卡都读它）。

        空串 = 把理由清掉（气泡回到「添加理由」）。返回那一笔的副本。
        """
        self._require_open()
        trade = self.find_trade(seq)
        trade["reason"] = str(text or "").strip()
        return dict(trade)

    def delete_trade(self, seq: Any) -> dict[str, Any]:
        """删掉一笔成交（票 10 的 `trade.delete`）：理由跟着一起没有。

        删完把账本按**剩下的成交**重放一遍（`_replay_book`），所以现金/持仓/权益曲线/
        统计自动回退到「这一笔没发生过」的状态。**唯一算术仍在 `domain/trading.py`**：
        重放调的是同一个 `trading.apply_fill`。

        会先做一次**空跑校验**（`_check_replay`）：如果后面的平仓要靠被删的这一笔才有仓，
        就拒绝（`ORDER_REJECTED`）并说清先删哪一笔 —— 允许的话会造出「无仓平仓」的假账。
        """
        self._require_open()
        trade = self.find_trade(seq)
        remaining = [row for row in self.trades if row is not trade]
        self._check_replay(remaining)
        self.trades = remaining
        self._replay_book()
        return {"seq": int(trade.get("seq") or 0), "trades": len(self.trades),
                "cash": float(self.cash), "qty": int(self.long.qty + self.short.qty)}

    @staticmethod
    def _side_of(trade: dict[str, Any]) -> str:
        """成交方向：优先 `side`；老数据只有四字 `action` 时反查（`docs/04` §11）。"""
        side = str(trade.get("side") or "")
        if side in trading.SIDES:
            return side
        for name, action in trading.ACTIONS.items():
            if action == str(trade.get("action") or ""):
                return name
        return ""

    def _trade_order(self) -> list[dict[str, Any]]:
        """按发生顺序排（同一根里按序号；`index` 是绝对下标）。"""
        return sorted(self.trades,
                      key=lambda row: (int(row.get("index") or 0), int(row.get("seq") or 0)))

    def _check_replay(self, trades: Sequence[dict[str, Any]]) -> None:
        """空跑一遍账本：平仓不许变成假平仓，买入不许靠被删的那一笔垫钱。

        持仓那一半数「当时的持仓」；资金那一半从初始资金起、用 `trading.apply_fill` 的算术
        （与 `_replay_book` 同一套）逐笔累加 —— 删掉一笔**平仓**后，后面的满仓买入就没有
        那笔钱了（评审 §5.1 实测：重放出来 `cash = -300`）。买入的资金判据与
        `trading.validate_order` 的资金分支同一条：`amount + fee > cash + 1e-6` 即拒。
        """
        held = {"long": 0, "short": 0}
        cash = float(getattr(self.settings, "initial_cash", 100000.0))
        long_leg = trading.Leg()
        short_leg = trading.Leg()
        for row in sorted(trades,
                          key=lambda item: (int(item.get("index") or 0),
                                            int(item.get("seq") or 0))):
            side = self._side_of(row)
            qty = int(row.get("qty") or 0)
            price = float(row.get("price") or 0.0)
            fees = row.get("fees") if isinstance(row.get("fees"), dict) else {}
            rate = float(fees.get("rate") or self._fee_rate())
            if side == "buy":
                amount = qty * price
                need = amount + float(trading.calc_fees(amount, side, rate)["total"])
                if need > cash + 1e-6:
                    raise KernelError(
                        "ORDER_REJECTED",
                        f"删这笔会让后面的买入没有资金：第 {row.get('seq')} 笔买开仓要 "
                        f"{need:.2f}，重放到这里只剩 {cash:.2f}；"
                        "先删掉后面那笔买入，再删这一笔")
                held["long"] += qty
            elif side == "short":
                held["short"] += qty
            elif side == "sell":
                if qty > held["long"]:
                    raise KernelError(
                        "ORDER_REJECTED",
                        f"第 {row.get('seq')} 笔平仓要靠被删的那一笔才有仓；"
                        "先删掉它，再删这一笔")
                held["long"] -= qty
            elif side == "cover":
                if qty > held["short"]:
                    raise KernelError(
                        "ORDER_REJECTED",
                        f"第 {row.get('seq')} 笔平仓要靠被删的那一笔才有仓；"
                        "先删掉它，再删这一笔")
                held["short"] -= qty
            else:
                continue                      # 方向认不出的老数据：重放时也会跳过它
            leg = short_leg if side in ("short", "cover") else long_leg
            cash = float(trading.apply_fill(leg, cash, side, qty, price, rate,
                                            self.code or "")["cash_after"])

    def _replay_book(self) -> None:
        """按剩下的成交把这一局重放一遍（删成交之后用）。

        从 `_start` 走到「最后一笔成交所在那根」（游标可能被 `seek()` 挪到更早，
        所以终点取两者较大），逐根：先把这一根上的成交按序落到账本，再记一次权益。
        过程与正常推进**同一套调用**（`trading.apply_fill` + `_snapshot_equity`），
        所以重放出来的现金/持仓/权益曲线/统计与「本来就是这样打的」逐值一致。
        """
        if not self._opened:
            return
        initial = float(getattr(self.settings, "initial_cash", 100000.0))
        self.cash = initial
        self.long = trading.Leg()
        self.short = trading.Leg()
        self.realized = 0.0
        self.equity_curve = []
        self.day_hold = {}
        self.trade_days = set()
        saved = self._cursor
        last = max([saved, self._start]
                   + [int(row.get("index") or 0) for row in self.trades])
        last = min(last, len(self._bars) - 1)
        pending = self._trade_order()
        try:
            for position in range(self._start, last + 1):
                self._cursor = position
                # 与 `next_bar()` 同一套：真的换了日才把「当日开仓数量」归零（T+1 判据）
                if (position > self._start
                        and self._bars[position].date != self._bars[position - 1].date):
                    self.long.today = 0
                    self.short.today = 0
                while pending and int(pending[0].get("index") or 0) <= position:
                    self._replay_fill(pending.pop(0))
                self._snapshot_equity()
        finally:
            self._cursor = saved

    def _replay_fill(self, trade: dict[str, Any]) -> None:
        """把一笔老成交重新落到账本上（金额/费用/盈亏/成本价按重放结果刷新）。"""
        side = self._side_of(trade)
        if side not in trading.SIDES:
            return
        leg = self.short if side in ("short", "cover") else self.long
        basis_before = float(leg.cost)
        fees = trade.get("fees") if isinstance(trade.get("fees"), dict) else {}
        rate = float(fees.get("rate") or self._fee_rate())
        fill = trading.apply_fill(leg, self.cash, side, int(trade.get("qty") or 0),
                                  float(trade.get("price") or 0.0), rate, self.code or "")
        self.cash = fill["cash_after"]
        if fill["pnl"] is not None:
            self.realized += float(fill["pnl"])
        basis = float(leg.cost) if side in trading.OPENING_SIDES else basis_before
        trade.update({
            "amount": float(fill["amount"]),
            "fees": dict(fill["fees"]),
            "fee_total": float(fill["fee_total"]),
            "cash_after": float(fill["cash_after"]),
            "pnl": fill["pnl"],
            "pnl_pct": fill["pnl_pct"],
            "cost_basis": basis,
            "ref_cost": basis,
        })
        self.trade_days.add(int(trade.get("date") or 0))

    def seek(self, index: Any) -> dict[str, Any]:
        """复盘定位到第 `index` 根（相对窗口起点，即快照里的 `session.index`）。

        只给「结算屏点一行 → 回看那根 K 线」用（票 09）。它**不是** `next_bar()`：
        不动账本、不写权益曲线、不清 `today`、不碰 `expired` 锁存位，只夹在
        `[起点, 终点]` 之间把游标放到那根上。往回翻也允许 —— 结算后本来就是复盘态。
        """
        self._require_open()
        try:
            wanted = int(index)
        except (TypeError, ValueError):
            raise KernelError("BAD_REQUEST", "要定位到哪一根？给一个下标") from None
        self._cursor = max(self._start, min(self._stop, self._start + wanted))
        self.reset_view()          # 跳到别的日子：视图游标回到那天的起点（票 06）
        return self.snapshot()

    # -- 快照 ---------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        """当前会话的只读快照（`docs/03` §7 的 `session` 分区）。

        **结算后**（`finished`）双盲自动解除：`symbol` 给真代码、`hide_date` 转假
        （于是 `bar.time` 与 `chart.bars[].t` 跟着有值）—— 回看 K 线要有日期
        （`docs/04` §8：`hidden_name = hide_name and not finished`）。
        """
        settings = self.settings
        span = int(getattr(settings, "span_days", 0) or 0)
        finished = bool(self._finished)
        hide_date = bool(getattr(settings, "hide_date", True)) and not finished
        hide_name = bool(getattr(settings, "hide_name", True)) and not finished
        base: dict[str, Any] = {
            "symbol": None,
            "symbol_label": IDLE_LABEL,
            "span_days": span,
            "index": 0,
            "total": max(span, 0),
            "expired": False,
            "playing": bool(self.playing),
            "speed": int(self.speed),
            "bar": self._empty_bar(),
            # 以下三项是「只增不改」的补充：界面文案与置灰都读它们（票 02 已按此渲染）
            "hide_date": hide_date,
            "hide_name": hide_name,
            "allow_short": bool(getattr(settings, "allow_short", False)),
            # 票 09 只增：结算后界面就知道「现在是复盘态」（真名/真日期已放开）
            "finished": finished,
            # 票 09 只增：第几局（界面用它区分「新的一局」——到期原因一局只弹一次）
            "game_id": int(self.game_id),
        }
        if not self._opened:
            return base
        revealed = self._cursor - self._start + 1
        total = self._stop - self._start + 1
        base.update({
            "symbol": None if hide_name else self.code,
            "symbol_label": self.label,
            "index": max(0, revealed - 1),
            "total": max(1, total),
            "expired": self.expired,
            "playing": bool(self.playing),
            "speed": int(self.speed),
            "bar": self._bar_payload(hide_date),
        })
        return base

    def _empty_bar(self) -> dict[str, Any]:
        return {"time": "", "open": 0.0, "high": 0.0, "low": 0.0, "close": 0.0,
                "volume": 0.0, "prev_close": 0.0, "change": 0.0, "change_pct": 0.0,
                # 票 08（只增）：价格显示串的口袋；没开局时是空的（界面按「—」显示）
                "text": {}}

    def _bar_payload(self, hide_date: bool) -> dict[str, Any]:
        """状态条要的 9 个值；真实收盘/涨跌由上一根收盘算（`docs/04` §2.5）。

        票 08（只增）：`text` 里给四个**价格**的显示串 —— 口径只有 `core/format.py`
        一份（≥1 元两位、<1 元三位），界面照印、不再自己 `toFixed(2)`。涨跌/涨幅不在里面：
        它们是差值与百分比，仍按两位（v1 的 `.2f`）。
        """
        bar = self._bars[self._cursor]
        prev_close = self._prev_close()
        change = float(bar.close) - prev_close
        pct = (change / prev_close * 100.0) if prev_close else 0.0
        return {
            "time": "" if hide_date else _fmt_date(bar.date),
            "open": float(bar.open),
            "high": float(bar.high),
            "low": float(bar.low),
            "close": float(bar.close),
            "volume": float(bar.volume),
            "prev_close": prev_close,
            "change": change,
            "change_pct": pct,
            "text": {
                "open": fmt.price_text(bar.open),
                "high": fmt.price_text(bar.high),
                "low": fmt.price_text(bar.low),
                "close": fmt.price_text(bar.close),
            },
        }

    def _prev_close(self) -> float:
        cursor = self._cursor
        if cursor >= 1:
            return float(self._bars[cursor - 1].close)
        return float(self._bars[cursor].pre_close or self._bars[cursor].close)

    # -- 给 05/09 的窗口视图 ------------------------------------------
    def window(self, start: int | None = None,
               stop: int | None = None) -> Sequence[Bar]:
        """`[start, stop]`（绝对下标，含）的 bars；缺省 = 已揭示的那一段。"""
        if not self._opened:
            return []
        lo = self._start if start is None else max(0, int(start))
        hi = self._cursor if stop is None else min(int(stop), len(self._bars) - 1)
        return list(self._bars[lo: hi + 1])

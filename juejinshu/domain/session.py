"""训练会话（票 04 开局/推进/到期；票 05 播放状态与缩放窗口）。

## 口径（`docs/04` §3，v1 `engine.py:144-173` 的代码事实）

* `span_days` 的单位是**交易日**。窗口终点由 `blind.window_stop_index()` 逐根累加
  `max(1, trading_days)` 求得（唯一换算入口，别在这里写第二份）；`<=0` = 数据末根；
  库比跨度短就停在末根（不是错误）。
* 状态量 `expired` 是**锁存位**：走到终点置真，之后不回落（训练中不许往回翻，
  `forbid_back` 本期恒 True）。它**只拦新开仓**，平仓照常 —— 判定归票 06/09 用。
* `bar` 的 `prev_close` 取**上一根收盘**（日/周/月口径，`docs/04` §2.5），
  涨停/跌停与涨跌额都靠它；只有窗口首根没有上一根时才回落到数据自带的 `pre_close`。

## 播放与缩放（票 05，`docs/02` §7.1、`docs/03` §5）

* 播放状态只有两个域：`playing` 与 `speed`（1/2/4）。**定时器在界面**（`docs/03` §4：
  播放由界面定时发 `replay.next`），域层只管状态与到期自动停 —— 走到终点就 `playing=False`，
  因为「到终点后还能继续推」本身就是越界。
* 缩放只改**可见根数**（`_zoom`，`None` = 跟随全部已揭示），范围 30 根 ~ 全部已揭示，
  百分比 = 全部已揭示 / 可见根数（整数）；**不改游标、不改 `_bars`**（判据 3）。
  可见窗口由**渲染层**按 `chart.zoom.visible` 截取（`ui/chart.js`），内核照旧给全量已揭示
  —— 两边都裁会出现「图上一半」的双重截断。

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

from ..core.config import Settings
from ..core.errors import KernelError
from ..data.pack import Bar
from . import blind, periods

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
        self.playing = False
        self.speed = 1
        self._zoom = None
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
        return blind.symbol_name(self._resource(), picked.symbol)

    def close(self) -> None:
        """放弃这一局（票 09 的「结算」不走这里）。"""
        self.code = None
        self.label = IDLE_LABEL
        self._bars = []
        self._start = self._stop = self._cursor = 0
        self._opened = False
        self._expired = False
        self.playing = False
        self.speed = 1
        self._zoom = None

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
        """推进一根（到终点就停住、锁存 `expired` 并**自动暂停**），返回新的会话快照。"""
        self._require_open()
        if self._cursor < self._stop:
            self._cursor += 1
        if self._cursor >= self._stop:
            self._expired = True
            self.playing = False          # 到期即停：播放不许推过终点
        return self.snapshot()

    # -- 下单（归票 06/07）--------------------------------------------
    def submit_order(self, side: str, qty: int, price: float) -> dict[str, Any]:
        """四向下单：撮合、费用、T+1 分别在票 06/07 落地，本票只留签名。"""
        from . import not_implemented  # noqa: PLC0415 — 只在真被调到时才需要

        raise not_implemented("domain/session.Session.submit_order")

    # -- 快照 ---------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        """当前会话的只读快照（`docs/03` §7 的 `session` 分区）。"""
        settings = self.settings
        span = int(getattr(settings, "span_days", 0) or 0)
        hide_date = bool(getattr(settings, "hide_date", True))
        hide_name = bool(getattr(settings, "hide_name", True))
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
                "volume": 0.0, "prev_close": 0.0, "change": 0.0, "change_pct": 0.0}

    def _bar_payload(self, hide_date: bool) -> dict[str, Any]:
        """状态条要的 9 个值；真实收盘/涨跌由上一根收盘算（`docs/04` §2.5）。"""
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

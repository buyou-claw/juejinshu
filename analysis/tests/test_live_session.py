# -*- coding: utf-8 -*-
"""票 04 · 会话（开局 / 推进 / 到期 / 快照形状）。

判据（票面）：
* 开局 15 项参数全部生效；
* 隐藏日期时标题不出现真名或真日期（快照里就没有）；
* 跨度按交易日计算（默认 313，可 300–500 或不限）；
* 状态条数字与图上最后一根 K 线一致（现价=收盘，涨幅由前收算）。

真值来源一律是**独立造出来的 bars**（本文件自己按 `docs/04` §2/§3 的口径算期望值），
不是把实现重算一遍。
"""
from __future__ import annotations

import datetime
import random
import sys

import pytest

from juejinshu.core.config import Settings
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar, DataPack
from juejinshu.domain.session import Session


# ---------------------------------------------------------------- 假数据源

def _dates(n: int, first: int = 20240102) -> list[int]:
    """n 个连续「交易日」（只保证升序且是合法日期）。"""
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def make_bars(n: int, first_close: float = 10.0) -> list[Bar]:
    out = []
    prev = first_close
    for date in _dates(n):
        close = round(prev * 1.01, 2)                     # 每天 +1%
        out.append(Bar(date, 0, round(prev * 1.002, 2), close + 0.05, prev * 0.995,
                       close, 1000.0, prev, 1))
        prev = close
    return out


class FakeLib:
    """`blind.pick` 与 `Session` 都是这个入参面：`stocks()` + `daily_bars(code)`。"""

    def __init__(self, bars_by_code: dict[str, list[Bar]],
                 names: dict[str, str] | None = None) -> None:
        self._bars = bars_by_code
        self._names = names or {}

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": code, "name": self._names.get(code, code), "market": "sh"}
                for code in self._bars]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars.get(code, []))


class FakePack(DataPack):
    def __init__(self, lib: FakeLib) -> None:
        self.lib = lib
        self.calls: list[tuple[str, str]] = []

    def bars(self, symbol, period, start=None, end=None):
        self.calls.append((symbol, period))
        return self.lib.daily_bars(symbol)


@pytest.fixture()
def lib() -> FakeLib:
    return FakeLib({"sh600000": make_bars(800)}, {"sh600000": "浦发银行"})


@pytest.fixture()
def pack(lib) -> FakePack:
    return FakePack(lib)


def settings(**kw) -> Settings:
    base = {"initial_cash": 100000.0, "span_days": 313}
    base.update(kw)
    return Settings(**base).validated()


def fmt(date: int) -> str:
    text = str(date)
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def start_of(snapshot: dict, bars: list[Bar]) -> int:
    """当前根的绝对下标：按「收盘价唯一」从**公开数据**反查（快照里没有绝对下标）。

    造的数据每天 +1%，收盘严格递增，所以这个反查是唯一的。
    """
    close = snapshot["bar"]["close"]
    hits = [i for i, b in enumerate(bars) if b.close == close]
    assert len(hits) == 1, f"收盘价不唯一：{close}"
    return hits[0]


# ---------------------------------------------------------------- 开局

def test_open_puts_the_cursor_on_the_first_bar_of_the_window(pack, lib):
    got = Session().open(settings(span_days=5), pack, seed=1)
    bars = lib.daily_bars("sh600000")
    assert got["index"] == 0
    assert got["total"] == 5
    assert got["expired"] is False
    assert got["span_days"] == 5
    # 现价 = 窗口第一根的收盘；涨跌 = 收盘 - 上一根收盘（docs/04 §2.5）
    start = start_of(got, bars)
    assert got["bar"]["close"] == pytest.approx(bars[start].close)
    assert got["bar"]["prev_close"] == pytest.approx(bars[start - 1].close)
    assert got["bar"]["change"] == pytest.approx(bars[start].close - bars[start - 1].close)
    assert got["bar"]["change_pct"] == pytest.approx(
        (bars[start].close - bars[start - 1].close) / bars[start - 1].close * 100)


def test_open_uses_the_daily_period_and_the_directory_pack(pack):
    Session().open(settings(span_days=5), pack, seed=1)
    assert pack.calls and set(pack.calls) == {("sh600000", "1d")}


def test_open_hides_name_and_date_by_default(pack):
    got = Session().open(settings(span_days=5), pack, seed=1)
    assert got["symbol"] is None, "训练中 session.symbol 必须是 null（docs/03 §10）"
    assert got["symbol_label"].startswith("GP")
    assert len(got["symbol_label"]) == 10
    assert got["bar"]["time"] == "", "隐藏日期时快照里不许有真日期（docs/03 §10）"
    assert got["hide_date"] is True and got["hide_name"] is True


def test_open_shows_real_name_and_date_when_not_hidden(pack):
    got = Session().open(settings(span_days=5, hide_date=False, hide_name=False),
                         pack, seed=1)
    assert got["symbol"] == "sh600000"
    assert got["symbol_label"] == "浦发银行"
    assert got["bar"]["time"].count("-") == 2, "不隐藏时给 YYYY-MM-DD"


def test_span_is_counted_in_trading_days(pack):
    got = Session().open(settings(span_days=313), pack, seed=2)
    assert got["total"] == 313
    # 走完 313 天：终点下标 = 起点 + 312，且终点那根的下一根还没揭示
    session = Session()
    snap = session.open(settings(span_days=313), pack, seed=2)
    for _ in range(400):
        snap = session.next_bar()
    assert snap["index"] == 312
    assert snap["expired"] is True


def test_span_longer_than_the_library_stops_at_the_last_bar(pack):
    """库比跨度短 → 停在末根，不是错误（`docs/04` §3）。

    用一只 400 根的票要 313 天：起点下限 122 → 只剩 278 天（≥ 最短可训练长度
    156），于是这一局就练 278 天。
    """
    lib = FakeLib({"sh600000": make_bars(400)}, {"sh600000": "浦发银行"})
    short_pack = FakePack(lib)
    got = Session().open(settings(span_days=313), short_pack, seed=3)
    bars = lib.daily_bars("sh600000")
    start = start_of(got, bars)
    assert got["total"] == len(bars) - start
    assert got["total"] < 313
    session = Session()
    session.open(settings(span_days=313), short_pack, seed=3)
    for _ in range(400):
        snap = session.next_bar()
    assert snap["index"] == got["total"] - 1 and snap["expired"] is True


def test_span_zero_means_the_whole_history_after_the_warmup(pack, lib):
    got = Session().open(settings(span_days=0), pack, seed=4)
    bars = lib.daily_bars("sh600000")
    assert got["total"] == len(bars) - start_of(got, bars)
    assert got["span_days"] == 0


def test_same_seed_picks_the_same_start(pack, lib):
    bars = lib.daily_bars("sh600000")
    a = Session().open(settings(span_days=313), pack, seed=2024)
    b = Session().open(settings(span_days=313), pack, seed=2024)
    assert (start_of(a, bars), a["symbol_label"]) == (start_of(b, bars), b["symbol_label"])
    seen = set()
    for seed in (2025, 2026, 2027, 2028, 2029, 2030):
        c = Session().open(settings(span_days=313), pack, seed=seed)
        seen.add((start_of(c, bars), c["symbol_label"]))
    assert seen != {(start_of(a, bars), a["symbol_label"])}, "换种子还是同一局 = 种子没生效"


def test_open_says_data_not_ready_when_the_library_has_nothing():
    empty = FakePack(FakeLib({}))
    with pytest.raises(KernelError) as exc:
        Session().open(settings(), empty, seed=1)
    assert exc.value.code == "DATA_NOT_READY"


# ---------------------------------------------------------------- 推进

def test_next_bar_moves_one_bar_and_the_latest_bar_is_the_current_one(pack, lib):
    session = Session()
    snap = session.open(settings(span_days=5), pack, seed=1)
    bars = lib.daily_bars("sh600000")
    start = start_of(snap, bars)
    for step in range(1, 5):
        snap = session.next_bar()
        assert snap["index"] == step
        bar = bars[start + step]
        assert snap["bar"]["close"] == pytest.approx(bar.close)
        assert snap["bar"]["high"] == pytest.approx(bar.high)
        assert snap["bar"]["low"] == pytest.approx(bar.low)
        assert snap["bar"]["open"] == pytest.approx(bar.open)
        assert snap["bar"]["prev_close"] == pytest.approx(bars[start + step - 1].close)


def test_expired_latches_and_never_comes_back(pack):
    session = Session()
    session.open(settings(span_days=3), pack, seed=1)
    assert session.snapshot()["expired"] is False
    session.next_bar(); session.next_bar()
    snap = session.next_bar()
    assert snap["expired"] is True and snap["index"] == 2
    for _ in range(5):
        snap = session.next_bar()
        assert snap["expired"] is True
        assert snap["index"] == 2, "到终点后不再前进（不许越到未来）"


def test_next_bar_before_open_is_a_phase_error():
    with pytest.raises(KernelError) as exc:
        Session().next_bar()
    assert exc.value.code == "BAD_PHASE"


# ---------------------------------------------------------------- 未接的归属票

def test_submit_order_stays_not_implemented(pack):
    """四向下单归票 06/07：本票只留签名，别偷偷实现一半撮合。"""
    session = Session()
    session.open(settings(span_days=5), pack, seed=1)
    with pytest.raises(KernelError) as exc:
        session.submit_order("buy", 100, 10.0)
    assert exc.value.code == "NOT_IMPLEMENTED"


def test_close_resets_the_session(pack):
    session = Session()
    session.open(settings(span_days=5), pack, seed=1)
    session.close()
    assert session.snapshot()["symbol_label"] == "股票 A"
    with pytest.raises(KernelError):
        session.next_bar()


# ---------------------------------------------------------------- 快照形状

def test_snapshot_has_the_contract_keys(pack):
    got = Session().open(settings(span_days=5), pack, seed=1)
    for key in ("symbol", "symbol_label", "span_days", "index", "total", "expired",
                "playing", "speed", "bar"):
        assert key in got, key
    for key in ("time", "open", "high", "low", "close", "volume", "prev_close",
                "change", "change_pct"):
        assert key in got["bar"], key
    assert got["playing"] is False and got["speed"] == 1


def test_snapshot_is_a_copy_so_callers_cannot_mutate_the_session(pack):
    session = Session()
    got = session.open(settings(span_days=5), pack, seed=1)
    got["bar"]["close"] = -1.0
    got["expired"] = True
    again = session.snapshot()
    assert again["bar"]["close"] != -1.0
    assert again["expired"] is False


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

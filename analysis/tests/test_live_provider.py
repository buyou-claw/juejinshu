# -*- coding: utf-8 -*-
"""票 04 · 快照分区与命令（`train.start` / `nav.back` / `replay.next` / `train.finish`）。

判据（票面）：
1. 开局 15 项参数全部生效（资金/跨度/做空/隐藏日期/隐藏名称/随机或指定…）；
2. 隐藏日期时横轴不出现月份、标题不出现真名或真日期；
3. **不出现"进场才发现没数据"**（数据不够就报错并留在首页）；
4. 状态条数字与图上最后一根 K 线一致（现价=收盘，涨幅由前收算）；
5. 跨度按交易日计算。

以及 `docs/03` §10 的**硬隔离**：快照里不许有任何未来时间戳，训练中 `symbol` 为 null。
"""
from __future__ import annotations

import datetime
import json
import re
import sys
from pathlib import Path

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.domain import blind
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import live

DATE_RE = re.compile(r"2\d{3}-\d{2}-\d{2}")
CODE_RE = re.compile(r"\b(?:sh|sz)\d{6}\b")


# ---------------------------------------------------------------- 假资源库

def _dates(n: int, first: int = 20240102) -> list[int]:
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
        close = round(prev * 1.01, 2)
        out.append(Bar(date, 0, round(prev * 1.002, 2), close + 0.05, round(prev * 0.995, 2),
                       close, 1000.0, prev, 1))
        prev = close
    return out


class FakeLib:
    """`data` 分区的替身：探测判据（`ready`/`path`/`summary`）+ 取数口。

    `summary()` 只提供 `home.data` 分区要的那几个键（票 03 的字段，别在这里加业务）。
    """

    def __init__(self, bars_by_code: dict[str, list[Bar]],
                 names: dict[str, str] | None = None) -> None:
        self._bars = bars_by_code
        self._names = names or {}
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": code, "name": self._names.get(code, code), "market": "sh"}
                for code in self._bars]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars.get(code, []))

    def summary(self) -> dict:
        return {"symbols": len(self._bars), "daily_start": "2024-01-02",
                "daily_end": "2026-02-27", "minute_start": "2024-01-02",
                "minute_end": "2026-02-27", "resource_path": str(self.path),
                "bytes": 1}


@pytest.fixture()
def lib() -> FakeLib:
    return FakeLib({"sh600000": make_bars(900)}, {"sh600000": "浦发银行"})


@pytest.fixture()
def ctx(tmp_path, lib):
    context = api.KernelContext(root=tmp_path, resource_lib=lib)
    yield context
    bridge._HANDLERS.update(_SAVED)


_SAVED = dict(bridge._HANDLERS)


def snap(ctx) -> dict:
    return api.snapshot(ctx)


def open_session(ctx, **args) -> dict:
    payload = {"cash": 100000, "span_days": 313, "allow_short": False,
               "hide_date": True, "hide_name": True, "random_pick": True}
    payload.update(args)
    bridge.dispatch(ctx, "train.start", payload)
    return snap(ctx)


# ---------------------------------------------------------------- 未开局

def test_idle_sections_are_the_contract_defaults(ctx):
    got = snap(ctx)
    for key in ("session", "account", "chart", "trades", "dialogs"):
        assert key in got, key
    assert got["session"]["symbol_label"] == "股票 A"
    assert got["session"]["index"] == 0 and got["session"]["expired"] is False
    assert got["chart"]["bars"] == []
    assert got["trades"] == []
    assert got["dialogs"] == {"order": None, "note": None, "confirm": None}
    assert got["account"]["cash"] == pytest.approx(100000.0)


# ---------------------------------------------------------------- 开局

def test_train_start_switches_to_training_and_fills_the_sections(ctx):
    got = open_session(ctx)
    session = live.current_session(ctx)
    assert got["phase"] == "training"
    assert got["session"]["index"] == 0
    assert got["session"]["total"] == 313
    # 已揭示 = 左侧上下文（warmup）+ 窗口第 1 根；末根就是当前根
    assert len(got["chart"]["bars"]) == session.cursor + 1
    assert session.cursor > blind.WARMUP, "开局那一刻左侧已经有上下文"
    assert got["chart"]["bars"][-1]["t"] == "", "隐藏日期时 t 置空（docs/03 §10）"
    assert got["chart"]["bars"][-1]["c"] == pytest.approx(got["session"]["bar"]["close"])
    assert got["chart"]["zoom"]["total"] == len(got["chart"]["bars"])
    assert got["chart"]["zoom"]["pct"] == 100.0
    assert got["chart"]["period"] == "1d"


def test_status_numbers_come_from_the_last_chart_bar(ctx):
    """判据 4：现价=收盘、开盘/最高/最低同根，涨跌由**前收**算（不是今日开盘）。"""
    got = open_session(ctx)
    session = live.current_session(ctx)
    bars = session.all_bars
    index = session.cursor
    bar = bars[index]
    prev = bars[index - 1]
    assert got["session"]["bar"]["close"] == pytest.approx(bar.close)
    assert got["session"]["bar"]["open"] == pytest.approx(bar.open)
    assert got["session"]["bar"]["high"] == pytest.approx(bar.high)
    assert got["session"]["bar"]["low"] == pytest.approx(bar.low)
    assert got["session"]["bar"]["prev_close"] == pytest.approx(prev.close)
    assert got["session"]["bar"]["change"] == pytest.approx(bar.close - prev.close)
    assert got["session"]["bar"]["change_pct"] == pytest.approx(
        (bar.close - prev.close) / prev.close * 100)
    last = got["chart"]["bars"][-1]
    assert last["c"] == pytest.approx(got["session"]["bar"]["close"])


def test_all_surviving_settings_apply_to_this_session_only(ctx, lib):
    """判据 1：14 项从 `settings` + `args` 来；开局参数只改这一局，不写回设置。"""
    before = dict(ctx.settings.to_dict())
    args = {"cash": 500000, "span_days": 400, "allow_short": True,
            "hide_date": False, "hide_name": False, "random_pick": False,
            "symbol": "sh600000", "fee_rate": 0.0015, "lot": 200, "allow_t0": True,
            "forbid_back": True, "clear_watchlist": True,
            "set_stop_on_buy": True, "price_limit": False, "pool_filter": "all"}
    got = open_session(ctx, **args)
    session = live.current_session(ctx)
    settings = session.settings
    assert settings.initial_cash == pytest.approx(500000)
    assert settings.span_days == 400
    assert settings.allow_short is True
    assert settings.allow_t0 is True
    assert settings.hide_date is False
    assert settings.hide_name is False
    assert settings.random_stock is False
    assert settings.fee_rate == pytest.approx(0.0015)
    assert settings.lot == 200
    assert settings.forbid_back is True
    assert settings.price_limit is False
    assert settings.pool_filter == "all"
    assert session.code == "sh600000", "指定股票时必须用它"
    assert got["session"]["total"] == 400
    assert got["session"]["symbol"] == "sh600000"
    assert got["session"]["symbol_label"] == "浦发银行"
    assert got["session"]["bar"]["time"].count("-") == 2
    assert ctx.settings.to_dict() == before, "开局参数不许写回设置（docs/02 §6）"


def test_unknown_symbol_is_reported_before_entering(ctx):
    """判据 3：指定了一只没有数据的票 → 报错、留在首页，不换屏。"""
    with pytest.raises(KernelError) as exc:
        open_session(ctx, symbol="sz000001", random_pick=False)
    assert exc.value.code == "DATA_NOT_READY"
    assert ctx.state.phase == "idle"


def test_start_without_any_data_says_data_not_ready_and_stays_home(tmp_path):
    empty = api.KernelContext(root=tmp_path / "run2", resource_lib=FakeLib({}))
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(empty, "train.start", {"span_days": 313})
    assert exc.value.code == "DATA_NOT_READY"
    assert empty.state.phase == "idle"
    assert snap(empty)["session"]["symbol_label"] == "股票 A"


def test_start_twice_is_a_phase_error(ctx):
    open_session(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "train.start", {"span_days": 313})
    assert exc.value.code == "BAD_PHASE"


# ---------------------------------------------------------------- 双盲硬隔离

def _session_text(got: dict) -> str:
    """只用「描述这一局」的分区做泄漏扫描。

    `data` 分区包含**资源库自身**的起止日期（票 03 的「日线 2000-01-04 ~ 2026-02-27」
    首页数据条），它不指向这一局的窗口，不算泄漏；真正不许出现的是本局的时间戳。
    """
    slim = {key: got[key] for key in ("session", "chart", "account", "trades", "dialogs")}
    return json.dumps(slim, ensure_ascii=False)


def test_no_real_date_or_code_anywhere_in_the_session_partition(ctx):
    """`docs/03` §10：隐藏日期/名称时，快照里搜不到真日期与真代码。"""
    got = open_session(ctx)
    session = live.current_session(ctx)
    text = _session_text(got)
    assert not DATE_RE.search(text), "快照里出现了真日期：" + str(DATE_RE.findall(text)[:3])
    assert session.code not in text
    assert "浦发银行" not in text
    for bar in got["chart"]["bars"]:
        assert bar["t"] == ""
    assert got["session"]["bar"]["time"] == ""
    assert session.all_bars, "数据本身还在，只是不出口"
    assert session.code == "sh600000"


def test_hidden_date_keeps_the_chart_axis_free_of_months(ctx):
    open_session(ctx, span_days=40)
    for _ in range(5):
        bridge.dispatch(ctx, "replay.next", {})
    got = snap(ctx)
    assert all(bar["t"] == "" for bar in got["chart"]["bars"])
    assert not DATE_RE.search(_session_text(got))


def test_unhidden_dates_never_exceed_the_cursor(ctx):
    """不许有任何未来时间戳：不隐藏时，全部 t 都 <= 当前根日期，且末根 = 当前根。"""
    got = open_session(ctx, hide_date=False, hide_name=False)
    for _ in range(7):
        bridge.dispatch(ctx, "replay.next", {})
    got = snap(ctx)
    session = live.current_session(ctx)
    current = session.bar().date
    dates = [int(bar["t"].replace("-", "")) for bar in got["chart"]["bars"]]
    assert dates == sorted(dates)
    assert max(dates) == current
    assert len(dates) == session.cursor + 1


def test_chart_has_no_bar_beyond_the_stop_index(ctx):
    got = open_session(ctx, span_days=5)
    for _ in range(12):
        bridge.dispatch(ctx, "replay.next", {})
    got = snap(ctx)
    session = live.current_session(ctx)
    assert got["session"]["expired"] is True
    assert len(got["chart"]["bars"]) == session.cursor + 1
    assert got["session"]["index"] == got["session"]["total"] - 1


# ---------------------------------------------------------------- 推进

def test_replay_next_reveals_one_more_bar_and_bumps_progress(ctx):
    got = open_session(ctx, span_days=10)
    session = live.current_session(ctx)
    base = len(got["chart"]["bars"])
    assert got["session"]["index"] == 0
    for step in range(1, 4):
        bridge.dispatch(ctx, "replay.next", {})
        got = snap(ctx)
        assert got["session"]["index"] == step
        assert len(got["chart"]["bars"]) == base + step, "每推一根图上一根"
        assert got["chart"]["zoom"]["total"] == base + step
        assert len(got["chart"]["bars"]) == session.cursor + 1


def test_replay_next_before_open_is_a_phase_error(ctx):
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "replay.next", {})
    assert exc.value.code == "BAD_PHASE"


# ---------------------------------------------------------------- nav.back 与三选一

def test_nav_back_while_training_asks_for_confirmation(ctx):
    open_session(ctx)
    bridge.dispatch(ctx, "nav.back", {})
    got = snap(ctx)
    confirm = got["dialogs"]["confirm"]
    assert confirm is not None
    assert confirm["choices"] == ["settle", "abandon", "continue"]
    assert "结算" in confirm["text"]
    assert got["phase"] == "training", "只是问一句，不许偷偷结束这一局"


def test_nav_back_on_the_home_screen_just_goes_idle(ctx):
    bridge.dispatch(ctx, "nav.back", {})
    assert snap(ctx)["phase"] == "idle"
    assert snap(ctx)["dialogs"]["confirm"] is None


def test_nav_back_from_the_settle_screen_leaves_a_clean_home(ctx):
    """结算屏按「返回」回首页：内存里那一局要关掉，首页「开始训练」能直接开新局。

    回归（票 05）：留着没关的会话，`Session.open()` 会以 `BAD_PHASE`「已经在一局里了」
    拒绝 —— 续训删掉之后，「结算 → 返回首页 → 再来一局」是唯一的再开一局路径。
    """
    open_session(ctx)
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    assert snap(ctx)["phase"] == "reviewing"

    bridge.dispatch(ctx, "nav.back", {})
    got = snap(ctx)
    assert got["phase"] == "idle"
    assert got["session"]["symbol_label"] == "股票 A"
    assert got["chart"]["bars"] == []

    again = open_session(ctx, span_days=300)
    assert again["phase"] == "training"
    assert again["session"]["total"] == 300


def test_three_choices_all_reach_the_kernel(ctx):
    """三个选项都回得到内核：`continue` 留在训练，`abandon` 回空闲，`settle` 进复盘。

    `settle` 的具体副作用（强平/统计/存档）归票 09（`test_settle_command.py`）；
    这里只钉「这条命令接得住、阶段走到了对的格子上」。
    """
    open_session(ctx)
    bridge.dispatch(ctx, "nav.back", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "continue"})
    assert snap(ctx)["phase"] == "training"
    assert snap(ctx)["dialogs"]["confirm"] is None

    bridge.dispatch(ctx, "nav.back", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    assert snap(ctx)["phase"] == "reviewing", "结算进复盘态（票 09）"
    assert snap(ctx)["dialogs"]["confirm"] is None

    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    got = snap(ctx)
    assert got["phase"] == "idle"
    assert got["session"]["symbol_label"] == "股票 A"
    assert got["chart"]["bars"] == []


def test_bad_choice_is_rejected(ctx):
    open_session(ctx)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "train.finish", {"choice": "nope"})
    assert exc.value.code == "BAD_CHOICE"
    assert snap(ctx)["phase"] == "training"


def test_abandon_then_start_again_works(ctx):
    open_session(ctx)
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    got = open_session(ctx, span_days=300)
    assert got["phase"] == "training"
    assert got["session"]["total"] == 300


# ---------------------------------------------------------------- 命令确实注册了

def test_the_four_commands_are_registered_by_this_provider():
    for cmd in ("train.start", "nav.back", "replay.next", "train.finish"):
        assert cmd in bridge._HANDLERS, cmd
        assert callable(bridge._HANDLERS[cmd])


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

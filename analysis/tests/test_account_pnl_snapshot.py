# -*- coding: utf-8 -*-
"""票 08（1.0.0）· 快照「本局初始资金」与「账户盈亏」的分母。

票面判据：

1. 快照新增「本局初始资金」（`account.initial_cash`，只增不改）；**局中改设置数值不漂**
   （设置里的 `initial_cash` 是「下一局」的默认值）；
2. 复盘态也要有 —— 存档里读得到（读档恢复后这个字段仍是那一局开局时的值）；
3. 状态条那个数 == 结算页第 4 项「帐户盈亏」（`settlement.full.account_pnl`）：
   同一个式子 `equity − initial_cash`，两处同一个分母。

价格显示串（本票顺带）：`session.bar.text.*` 与 `settlement.markers[].price_text`
都走 `core/format.py` 的唯一一份定义 —— ≥1 元两位、<1 元三位；计算仍用全精度。

本文件是内核层（不起浏览器、不碰真库）：用 `archive_lab` 的假资源库与假一局。
"""
from __future__ import annotations

import sys

import pytest

from juejinshu.core import config
from juejinshu.core import format as fmt
from juejinshu.data.pack import Bar
from juejinshu.kernel import api, bridge

import archive_lab as lab

pytestmark = pytest.mark.kernel

INITIAL = 100000.0


def small_bars(count: int = 620, price: float = 0.7844) -> list[Bar]:
    """一条横盘的小价票（0.7844）：复权后才有的量级，用来看三位小数。"""
    return [Bar(date=date, time=0, open=price, high=price, low=price, close=price,
                volume=1000.0, pre_close=price, trading_days=1)
            for date in lab.trading_dates(count)]


# ---------------------------------------------------------------- 判据 1：开局抓一次


def test_idle_account_has_the_next_game_preview(tmp_path):
    """没开局：字段要在（只增不改），值是「下一局」的预览 —— 与 cash 同一个数。"""
    account = api.snapshot(lab.make_ctx(tmp_path))["account"]
    assert "initial_cash" in account, "account 缺 initial_cash（只增不改，缺键界面会崩）"
    assert account["initial_cash"] == INITIAL
    assert account["initial_cash"] == account["cash"]


def test_open_captures_the_initial_cash_once(tmp_path):
    """开局：本局初始资金 = 开局那一刻的钱；空仓时账户盈亏就是 0。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    snap = api.snapshot(ctx)
    assert snap["account"]["initial_cash"] == INITIAL
    assert snap["account"]["equity"] == INITIAL
    assert snap["account"]["equity"] - snap["account"]["initial_cash"] == 0.0


def test_settings_change_midgame_does_not_drift(tmp_path):
    """局中改设置（只对下一局生效）：本局初始资金与账户盈亏都不动，账本也不许被碰。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 3)
    bridge.dispatch(ctx, "order.submit", {"side": "buy", "qty": 100})
    lab.advance(ctx, 2)

    before = api.snapshot(ctx)["account"]
    pnl_before = before["equity"] - before["initial_cash"]
    assert pnl_before != 0, "走了两根还平着，这条用例分不出「漂没漂」"

    bridge.dispatch(ctx, "settings.update",
                    {"section": "training", "values": {"initial_cash": 50000}})
    assert ctx.settings.initial_cash == 50000.0, "设置本身应该已经改成下一局的 5 万"

    after = api.snapshot(ctx)["account"]
    assert after["initial_cash"] == INITIAL, "局中改设置把本局初始资金带漂了"
    assert after["cash"] == pytest.approx(before["cash"]), "settings.update 不该动当前局的账本"
    assert after["equity"] - after["initial_cash"] == pytest.approx(pnl_before), \
        "账户盈亏随设置漂了（分母被换成了「下一局」的值）"


# ---------------------------------------------------------------- 判据 2：读档 / 复盘


def test_initial_cash_survives_an_archive_roundtrip(tmp_path):
    """存档 → 关掉内核重起 → 读档：本局初始资金从存档里读得回来。

    而且存档写的是**开局时**那份设置：局中改成 5 万之后存的档，读回来仍是 10 万 ——
    否则「复盘态显示的终值」会跟着设置漂。
    """
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 3)
    before = api.snapshot(ctx)["account"]["initial_cash"]
    bridge.dispatch(ctx, "settings.update",
                    {"section": "training", "values": {"initial_cash": 50000}})
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})

    again = lab.make_ctx(tmp_path)
    bridge.dispatch(again, "archive.resume", {"id": "B1"})
    account = api.snapshot(again)["account"]
    assert account["initial_cash"] == before == INITIAL, \
        "读档后本局初始资金不是存档里那一局的值：%r" % (account["initial_cash"],)


def test_finished_game_has_the_same_pnl_as_the_settlement_sheet(tmp_path):
    """判据 3：结算后 `account.equity − account.initial_cash` == `settlement.full.account_pnl`。

    这是「状态条 vs 结算页同值」的内核那一半（界面那一半在 ui 用例里比 DOM）。
    """
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 4)
    bridge.dispatch(ctx, "order.submit", {"side": "buy", "qty": 100})
    lab.advance(ctx, 5)
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    snap = api.snapshot(ctx)
    account = snap["account"]
    full = snap["settlement"]["full"]
    assert snap["phase"] == "reviewing"
    assert account["initial_cash"] == INITIAL
    assert account["equity"] - account["initial_cash"] == pytest.approx(full["account_pnl"]), \
        "状态条那个数与结算页「帐户盈亏」不同值：%r vs %r" % (
            account["equity"] - account["initial_cash"], full["account_pnl"])
    assert full["account_pnl"] != 0, "平进平出的局分不出「同值」，先让这一局有盈亏"


# ---------------------------------------------------------------- 顺带：价格显示串


def test_bar_text_follows_format_py_for_small_prices(tmp_path):
    """<1 元的价格显示三位（`core/format.py`），数字本身仍是全精度。"""
    ctx = lab.make_ctx(tmp_path, lib=lab.FakeLib({"sh600000": small_bars()}))
    lab.start_session(ctx, hide_name=False)
    bar = api.snapshot(ctx)["session"]["bar"]
    assert bar["close"] == pytest.approx(0.7844)
    assert bar["text"] == {"open": "0.784", "high": "0.784",
                           "low": "0.784", "close": "0.784"}
    assert fmt.price_text(bar["close"]) == "0.784"
    assert bar["text"]["close"] == fmt.price_text(bar["close"]), \
        "快照里的显示串没走 core/format.py（第二套取位）"


def test_above_one_yuan_stays_two_decimals(tmp_path):
    """≥1 元仍是两位 —— 与 v1 的 `.2f` 逐字相同（老断言不用改）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    bar = api.snapshot(ctx)["session"]["bar"]
    assert bar["text"]["close"] == "%.2f" % bar["close"]
    assert bar["text"]["high"] == "%.2f" % bar["high"]


def test_settlement_marker_price_text_uses_the_same_rule(tmp_path):
    """结算行成交价的显示串也走 `core/format.py`（<1 元三位）。"""
    ctx = lab.make_ctx(tmp_path, lib=lab.FakeLib({"sh600000": small_bars()}))
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "order.submit", {"side": "buy", "qty": 100})
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    marker = api.snapshot(ctx)["settlement"]["markers"][0]
    assert marker["price"] == pytest.approx(0.7844)
    assert marker["price_text"] == fmt.price_text(marker["price"]) == "0.784"


def test_config_is_the_next_game_default_only(tmp_path):
    """把口径写死：`settings.update` 返回的是**新**对象，当前局的 `settings` 不被就地改。

    这就是 `Session.initial_cash` 敢按「对象身份」判读档的原因（`session.py` 的注释）：
    局中改设置一定换对象，当前局那份原样留着。
    """
    settings = config.Settings(initial_cash=INITIAL)
    new = config.update(settings, {"initial_cash": 50000})
    assert new is not settings
    assert new.initial_cash == 50000.0 and settings.initial_cash == INITIAL


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

# -*- coding: utf-8 -*-
"""票 06 · 复权后的交易与统计口径一致（`adr/0023` + `docs/04` §2/§6）。

判据（`.scratch/release-1.0/issues/06-adjusted-trading-and-stats.md` 的六条）：

1. **除权日的 `change_pct` 是真实涨跌**：图上与前收同为复权价 → 不再出现「假跌七成」
   （夹具上未复权 −48.75%、复权 +2.50%；真库上 `sz002466` −75.88% → −8.18%、
   `sh600000` −33.10% → +1.46%）；
2. **除权日开空不再被判跌停拒绝**，买入/卖出/平仓与之前一致（除权日四向各一笔都成交）；
3. **持仓跨除权日的 `equity` 与真实收益率一致**：本金 10 万、100 股，权益 **100022.00**
   （精确到分，不写 `approx`）；对冲仓（多空各 100 股）两腿同因子 → **99994.00**，一分不动；
4. **结算 14 项 / 权益曲线 / 最大回撤与 K 线同口径**；复盘态读的是**存档里的复权价**
   （`archive.restore_session` 搬的是落档的 `trades[].price` 与 `equity_curve`，不重算）；
5. 同一份夹具**去掉因子表**就退回「假跌」那一侧（−48.75% + 开空被判跌停）：证明夹具真的
   踩在那条线上，而不是两条路都绿；
6. 现有涨跌停/费用/T+1 用例的期望值一个都不改（本文件只加用例）。

数据一律**合成**（`analysis/exrights_lib.py`，与 `accept_v0` 的「除权日交易」那一步同一份
夹具、同一组期望值）；真库那两条带 `requires_lib`，没有库的机器跳过而不是假装绿。
"""
from __future__ import annotations

import json
import zlib
from pathlib import Path

import pytest

from analysis import exrights_lib as fx
from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.data import resource
from juejinshu.domain import archive, periods, settlement
from juejinshu.domain import session as session_mod
from juejinshu.domain import trading

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.domain

CODE = fx.CODE
RATE = fx.FEE_RATE


# ---------------------------------------------------------------- 夹具

def _lib(root: Path, *, adjusting: bool = True) -> resource.ResourceLibrary:
    """夹具库（`adjusting=False` = 把因子表拿走：同一段数据按**未复权**读）。"""
    path = fx.build(root)
    if not adjusting:
        (path / "adjust" / "factors.json").unlink()
    return resource.ResourceLibrary(path)


def _settings(**kwargs) -> config.Settings:
    base = dict(initial_cash=fx.INITIAL_CASH, span_days=313, fee_rate=RATE,
                lot=fx.LOT, allow_short=True, hide_date=False, hide_name=False)
    base.update(kwargs)
    return config.Settings(**base)


def _session(root: Path, *, adjusting: bool = True, **kwargs) -> session_mod.Session:
    """开一局（夹具里只有一只票，窗口由 `blind.pick` 的确定性分支定死 [122, 399]）。"""
    lib = _lib(root, adjusting=adjusting)
    settings = _settings(**kwargs)
    sess = session_mod.Session(settings)
    sess.open(settings, periods.directory_pack(lib), seed=7, symbol=CODE)
    return sess


def _raw_daily(root: Path) -> list:
    """库里的**原始**日线（绕过 `ResourceLibrary`，直接解载荷）—— 反证用。"""
    data = zlib.decompress((root / "daily" / f"{CODE}.bin.z").read_bytes())
    return resource.unpack_lib_bars(data)


def _to_event(sess: session_mod.Session) -> dict:
    """从窗口第 1 根推一根到除权日，返回那一根的状态条。"""
    sess.next_bar()
    return sess.snapshot()["bar"]


# ---------------------------------------------------------------- 1 窗口与除权日

def test_the_fixture_window_and_the_ex_date_are_where_the_constants_say(tmp_path):
    """窗口起点/终点/根数是定死的（跨度 313 + 400 根 → `pick_start_index` 返回 `low`）。"""
    sess = _session(tmp_path / "lib")
    snap = sess.snapshot()
    assert sess.start_index == fx.START_INDEX
    assert sess.stop_index == fx.N_BARS - 1
    assert snap["total"] == fx.WINDOW_TOTAL
    # 第 1 根 = 除权日前夜（复权价 10.00、前收同价 → 0.00%）
    assert snap["bar"]["close"] == fx.ADJ_BEFORE
    assert snap["bar"]["prev_close"] == fx.ADJ_BEFORE
    assert snap["bar"]["change_pct"] == 0.0
    # 下一根就是除权日
    bar = _to_event(sess)
    assert bar["time"].replace("-", "") == str(fx.EVENT_DATE)
    assert bar["close"] == fx.ADJ_ON_EVENT
    assert bar["prev_close"] == fx.ADJ_BEFORE


def test_ex_date_change_pct_is_the_true_move_not_the_raw_crash(tmp_path):
    """判据 1：除权日 `change_pct` = **复权后的真实涨跌** +2.50%，不是未复权的 −48.75%。"""
    root = tmp_path / "lib"
    sess = _session(root)
    bar = _to_event(sess)
    assert bar["change"] == fx.EVENT_CHANGE                     # +0.25
    assert bar["change_pct"] == fx.EVENT_CHANGE_PCT             # +2.50（精确，不是近似）
    # 同一根按**未复权**读：20.00 → 10.25 = −48.75%（票面那个「假跌」的形状）
    raw = {row.date: row for row in _raw_daily(root)}
    prev_raw = raw[fx.DAYS[fx.EVENT_INDEX - 1]].close
    assert prev_raw == fx.RAW_BEFORE
    assert raw[fx.EVENT_DATE].close == fx.RAW_ON_EVENT
    assert round((raw[fx.EVENT_DATE].close / prev_raw - 1.0) * 100.0, 2) == -48.75
    # 复权价 = 原始价 × 当日因子（这一根 1.0、前一根 0.5）—— 所以两根连起来是一条线
    assert bar["close"] == fx.RAW_ON_EVENT
    assert bar["prev_close"] == prev_raw * fx.FACE_BEFORE


# ---------------------------------------------------------------- 2 除权日四向

def test_short_on_the_ex_date_is_not_rejected_as_a_limit_down(tmp_path):
    """判据 2：涨跌停按**复权后的前收**算 → 除权日开空通过；用未复权的前收就会误杀。"""
    # 反证（先红）：未复权前收 20.00 → 跌停 18.00，而除权日收 10.25 ≤ 18.00 → 拒
    with pytest.raises(KernelError) as caught:
        trading.validate_order("short", fx.LOT, fx.ADJ_ON_EVENT, cash=fx.INITIAL_CASH,
                               allow_short=True, prev_close=fx.RAW_BEFORE,
                               limit_pct=fx.LIMIT_PCT, lot=fx.LOT, rate=RATE)
    assert getattr(caught.value, "code", "") == "ORDER_REJECTED"
    assert "跌停" in str(getattr(caught.value, "text", caught.value))

    # 正解：复权后前收 10.00 → 跌停 9.00，10.25 > 9.00 → 通过（`trading.limit_prices` 没改）
    got = trading.validate_order("short", fx.LOT, fx.ADJ_ON_EVENT, cash=fx.INITIAL_CASH,
                                 allow_short=True, prev_close=fx.ADJ_BEFORE,
                                 limit_pct=fx.LIMIT_PCT, lot=fx.LOT, rate=RATE)
    assert got["action"] == trading.ACTIONS["short"]
    assert (trading.limit_prices(fx.ADJ_BEFORE, fx.LIMIT_PCT)
            == (fx.LIMIT_UP, fx.LIMIT_DOWN))
    assert fx.ADJ_ON_EVENT > fx.LIMIT_DOWN

    # 产品里真的下得出去（会话在除权日提交开空 → 落账）
    sess = _session(tmp_path / "lib")
    _to_event(sess)
    trade = sess.submit_order("short", fx.LOT)
    assert trade["action"] == trading.ACTIONS["short"]
    assert trade["price"] == fx.ADJ_ON_EVENT
    assert sess.short.qty == fx.LOT


def test_four_directions_all_fill_on_the_ex_date(tmp_path):
    """判据 2：除权日**四种方向各下一笔**都成交（前一天先埋伏多空两条腿）。"""
    sess = _session(tmp_path / "lib")
    sess.submit_order("buy", fx.LOT)          # 除权日前夜：多
    sess.submit_order("short", fx.LOT)        # 除权日前夜：空
    assert (sess.long.qty, sess.short.qty) == (fx.LOT, fx.LOT)
    bar = _to_event(sess)
    assert bar["change_pct"] == fx.EVENT_CHANGE_PCT

    before = len(sess.trades)
    actions = []
    for side in ("sell", "cover", "buy", "short"):
        trade = sess.submit_order(side, fx.LOT)
        actions.append(trade["action"])
        assert trade["price"] == fx.ADJ_ON_EVENT, "%s 的成交价不是除权日的复权价" % side
    assert actions == [trading.ACTIONS[side] for side in ("sell", "cover", "buy", "short")]
    assert len(sess.trades) == before + 4
    assert [row["action"] for row in sess.trades[-4:]] == actions
    # 平掉昨天的多空、又各开一手：两本账回到「各 100 股」，方向没被除权日搅乱
    assert (sess.long.qty, sess.short.qty) == (fx.LOT, fx.LOT)
    assert sess.long.today == fx.LOT and sess.short.today == fx.LOT


# ---------------------------------------------------------------- 3 跨除权日权益

def test_equity_across_the_ex_date_is_exact_to_the_cent(tmp_path):
    """判据 3：本金 10 万、持仓 100 股 → 跨除权日权益 **100022.00**（写死，不用 approx）。"""
    sess = _session(tmp_path / "lib")
    sess.submit_order("buy", fx.LOT)
    assert sess.cash == fx.CASH_AFTER_BUY                     # 98997.00（费 3.00）
    assert sess.equity() == fx.EQUITY_AFTER_BUY               # 99997.00
    _to_event(sess)
    # 未复权那条路上「-48.75%」的假亏在账本里根本不存在：
    assert round(sess.long.cost, 4) == fx.LONG_COST           # 10.03（含费摊薄）
    assert sess.equity() == fx.EQUITY_ON_EVENT                # 100022.00
    assert round(sess.equity(), 2) == 100022.00
    # 真实收益率 = (100022 − 100000) / 100000 = +0.022%
    assert round((sess.equity() - fx.INITIAL_CASH) / fx.INITIAL_CASH * 100.0, 3) == 0.022
    # 浮盈（状态条那一行）= 100 × (10.25 − 10.03) = 22.00 元
    assert round(sess.long.qty * (sess.price() - sess.long.cost), 2) == 22.00


def test_a_hedged_book_does_not_move_at_all_across_the_ex_date(tmp_path):
    """判据 3（对冲）：多空各 100 股两腿同因子 → 权益 99994.00，一分不动。

    「一腿按复权、一腿按未复权」这种半吊子口径会在这里抖出 ±5000 元。
    """
    sess = _session(tmp_path / "lib")
    sess.submit_order("buy", fx.LOT)
    sess.submit_order("short", fx.LOT)
    assert sess.cash == fx.CASH_AFTER_HEDGE                   # 99994.00
    assert sess.equity() == fx.EQUITY_ON_EVENT_HEDGE
    _to_event(sess)
    assert round(sess.long.cost, 4) == fx.LONG_COST           # 10.03
    assert round(sess.short.cost, 4) == 9.97                  # 10.00 × (1 − 0.003)
    assert sess.equity() == fx.EQUITY_ON_EVENT_HEDGE          # 99994.00（没变）
    assert round(sess.equity() - fx.CASH_AFTER_HEDGE, 2) == 0.0


def test_without_the_factor_table_the_same_fixture_shows_the_fake_crash(tmp_path):
    """判据 5（反证）：把因子表拿走，同一份数据立刻退回「假跌 + 开空被拒」。

    这条红在**同一份夹具**上，所以它不是「两条路都绿」的空话：夹具确实踩在那条线上。
    """
    sess = _session(tmp_path / "lib-raw", adjusting=False)
    bar = _to_event(sess)
    assert round(bar["change_pct"], 2) == -48.75              # 未复权的假跌
    assert bar["close"] == fx.RAW_ON_EVENT
    assert bar["prev_close"] == fx.RAW_BEFORE
    with pytest.raises(KernelError) as caught:
        sess.submit_order("short", fx.LOT)                    # 未复权前收 → 判跌停
    assert "跌停" in str(getattr(caught.value, "text", caught.value))
    # 持仓的假亏：100 股、20.00 买、除权日 10.25 → 权益 99019.00（凭空少 975 元）
    sess2 = _session(tmp_path / "lib-raw2", adjusting=False)
    sess2.submit_order("buy", fx.LOT)
    before = sess2.equity()
    sess2.next_bar()
    assert before == fx.INITIAL_CASH - fx.LOT * fx.RAW_BEFORE * RATE      # 99994.00
    assert sess2.equity() == before - fx.LOT * (fx.RAW_BEFORE - fx.RAW_ON_EVENT)
    assert round(sess2.equity(), 2) == 99019.00


# ---------------------------------------------------------------- 4 结算与复盘

def test_settlement_on_the_ex_date_matches_the_chart(tmp_path):
    """判据 4：结算 14 项 / 权益曲线 / 最大回撤与 K 线同口径（都在复权价上算）。"""
    sess = _session(tmp_path / "lib")
    sess.submit_order("buy", fx.LOT)          # 第 1 根：权益 99997.00
    _to_event(sess)                           # 除权日：权益 100022.00
    sess.force_close()                        # 结算：先强平（绕 T+1）
    payload = settlement.build(sess)
    assert tuple(payload["full"]) == settlement.FULL_KEYS
    assert len(settlement.FULL_KEYS) == 14

    full = payload["full"]
    cash_after_close = fx.CASH_AFTER_BUY + fx.ADJ_ON_EVENT * fx.LOT * (1 - RATE)
    assert full["cash"] == cash_after_close                   # 100018.925
    assert full["market_value"] == 0.0        # 强平之后没有持仓市值（v1 同口径）
    assert full["equity"] == full["cash"]     # 权益 = 现金（与快照 equity 同一处算术）
    assert round(full["equity"], 2) == 100018.93
    assert round(full["account_pnl"], 2) == 18.93
    assert full["duration_days"] == 2         # 交易日数，不是墙钟
    assert full["trades"] == 2                # 买开 + 强平（卖平）

    # 权益曲线：逐根按**当日复权收盘**记（同一天只留末点，最后一根含强平后的现金）
    assert [value for _date, value in sess.equity_curve] == [fx.EQUITY_AFTER_BUY,
                                                            cash_after_close]
    # 最大回撤：这条曲线只有 99997.00 → 100018.93 一路上行，**单调不降 → 回撤 0**
    # （回撤是「相对当时峰值」的跌幅，不是「相对全程最高点」；这一段没有任何下跌）
    values = [value for _date, value in sess.equity_curve]
    assert values == sorted(values)
    assert full["max_drawdown"] == 0.0
    # 摘要里的同名列必须与 14 项逐值相等（不是各算一遍）
    for key, value in payload["summary"].items():
        if key in full:
            assert value == full[key], key


def test_max_drawdown_follows_the_adjusted_equity_curve(tmp_path):
    """判据 4（回撤那一条）：空头跨除权日真的亏了 25 元 → 回撤 = 28.075 ÷ 99997。

    曲线上那一段下跌**不是假跌**：它是「10.00 → 10.25」这段真涨跌对空头的反向作用
    （未复权口径会把这段算成 20.00 → 10.25 的 9.75 元/股「赚」，回撤根本算不出来）。
    """
    sess = _session(tmp_path / "lib")
    sess.submit_order("short", fx.LOT)        # 第 1 根：卖开 100 股 @ 10.00
    assert sess.equity() == fx.EQUITY_AFTER_BUY               # 99997.00
    _to_event(sess)                           # 除权日：10.25，空头浮亏 25 元
    assert sess.equity() == 99972.0
    sess.force_close()                        # 强平（买平 @ 10.25，费 3.075）
    payload = settlement.build(sess)
    full = payload["full"]
    assert full["cash"] == 99968.925
    assert [value for _date, value in sess.equity_curve] == [99997.0, 99968.925]
    # 手算：峰值 99997.00、谷底 99968.925 → (99997 − 99968.925) / 99997 = 0.0280758422…%
    assert full["max_drawdown"] == 0.028075842275265345
    assert payload["summary"]["max_drawdown"] == full["max_drawdown"]


def test_review_prices_come_from_the_archive_not_a_recompute(tmp_path):
    """判据 4：复盘读的是**存档里的复权价**（落档的 `price` / `equity_curve`）。

    存档只存「练到哪」，行情永远现取 —— 但**成交价与权益曲线是落档的**：复盘时
    `archive.restore_session` 搬的是盘上那两份，不拿 K 线重算一遍。所以结算屏的数字
    在 `seek()` 之后不会变形（长得像另一局的 `equity` 就是这条断了）。
    """
    root = tmp_path / "lib"
    sess = _session(root)
    sess.submit_order("buy", fx.LOT)
    _to_event(sess)
    sess.force_close()
    payload = settlement.build(sess)
    records = tmp_path / "records"
    record = archive.save_record(records, sess, name=fx.NAME, market=fx.MARKET,
                                 summary=payload["summary"])

    detail = json.loads((records / f"jyRec{record.number}.json").read_text(encoding="utf-8"))
    assert [row["price"] for row in detail["trades"]] == [
        fx.ADJ_BEFORE, fx.ADJ_ON_EVENT]                # 复权价：10.00 / 10.25，不是 20.00
    assert [value for _date, value in detail["equity_curve"]] == [
        fx.EQUITY_AFTER_BUY, payload["full"]["cash"]]

    resumed = session_mod.Session(sess.settings)
    resumed.pack = sess.pack
    lost = archive.resume_payload(records, record.number)
    archive.restore_session(resumed, lost["detail"], list(resumed.pack.bars(CODE, "1d")),
                            settings=sess.settings, name=fx.NAME)
    assert [tuple(pair) for pair in resumed.equity_curve] == [tuple(pair)
                                                              for pair in sess.equity_curve]
    assert [row["price"] for row in resumed.trades] == [fx.ADJ_BEFORE, fx.ADJ_ON_EVENT]
    # 复盘定位到别的根上：结算数字不许跟着变（price 变了，权益不变 —— 已强平）
    settled = settlement.build(resumed)["full"]["equity"]
    resumed.seek(0)
    assert resumed.price() == fx.ADJ_BEFORE
    assert settlement.build(resumed)["full"]["equity"] == settled
    resumed.seek(resumed.snapshot()["total"] - 1)
    assert settlement.build(resumed)["full"]["equity"] == settled


# ---------------------------------------------------------------- 真库上的两条典型用例

def _real_case(code: str, day: int) -> dict:
    """真库上取「除权日那一根」与它的前一根（复权价、原始价、交叉验证的权益到分）。"""
    lib = resource.ResourceLibrary(LIB_PATH)
    bars = lib.daily_bars(code)
    index = next(i for i, bar in enumerate(bars) if int(bar.date) == int(day))
    prev, event = bars[index - 1], bars[index]
    table = lib.factors()
    face_prev = table.factor(code, int(prev.date))
    face_event = table.factor(code, int(event.date))
    raw_prev = prev.close / face_prev
    raw_event = event.close / face_event
    fill = trading.apply_fill(trading.Leg(), fx.INITIAL_CASH, "buy", fx.LOT,
                              prev.close, RATE, code)
    return {
        "prev": prev, "event": event,
        "adjusted_pct": round((event.close / prev.close - 1.0) * 100.0, 2),
        "raw_pct": round((raw_event / raw_prev - 1.0) * 100.0, 2),
        "raw_prev": raw_prev,
        "cash_after": fill["cash_after"],
        "equity": fill["cash_after"] + fx.LOT * event.close,
        "factor_changed": face_prev != face_event,
    }


@requires_lib
@pytest.mark.parametrize("code,day,adjusted_pct,raw_pct,equity", [
    # sz002466 2016-05-27：10 转 30（因子 0.1796 → 0.6836），未复权 −75.88%
    ("sz002466", 20160527, -8.18, -75.88, 99723.57),
    # sh600000 2002-08-22：10 送 10（因子 0.0788 → 0.1195），未复权 −33.10%
    ("sh600000", 20020822, 1.46, -33.10, 100001.68),
])
def test_real_ex_rights_days_show_the_true_move(code, day, adjusted_pct, raw_pct, equity):
    """判据 1/2/3 在**真库**上的两条典型用例（值写死，不用 approx）。

    期望值是「复权后」的涨跌与「本金 10 万买 100 股跨过这一天」的权益（到分）；
    括号里的未复权涨跌是同一根按原始价读的样子 —— 它必须仍然算得出来（数据没被改），
    只是**产品口径不再用它**。
    """
    got = _real_case(code, day)
    assert got["factor_changed"], "%s %s：这一天因子没变，不是除权日" % (code, day)
    assert got["adjusted_pct"] == adjusted_pct, (
        "%s %s 的复权涨跌变了：%r（期望 %r；原始 %r%%）"
        % (code, day, got["adjusted_pct"], adjusted_pct, got["raw_pct"]))
    assert got["raw_pct"] == raw_pct, (
        "%s %s 的未复权涨跌变了：%r（数据被改过？）" % (code, day, got["raw_pct"]))
    assert round(got["equity"], 2) == equity, (
        "%s %s 跨除权日的权益：%r（期望 %r）" % (code, day, round(got["equity"], 2), equity))
    # 开空：复权前收下通过、未复权前收下被判跌停（涨跌停公式一个字没改，靠的是前收的口径）
    trading.validate_order("short", fx.LOT, got["event"].close, cash=fx.INITIAL_CASH,
                           allow_short=True, prev_close=got["prev"].close,
                           limit_pct=fx.LIMIT_PCT, lot=fx.LOT, rate=RATE)
    with pytest.raises(KernelError):
        trading.validate_order("short", fx.LOT, got["event"].close, cash=fx.INITIAL_CASH,
                               allow_short=True, prev_close=got["raw_prev"],
                               limit_pct=fx.LIMIT_PCT, lot=fx.LOT, rate=RATE)

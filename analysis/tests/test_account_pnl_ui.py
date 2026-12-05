# -*- coding: utf-8 -*-
"""票 08（1.0.0）· 状态条右上「账户盈亏」真窗口用例。

判据（票面）：

* DOM 文本是 `+1,234.56（+1.23%）`：金额两位带千分位、全角括号、百分比两位带符号
  （`^[+-]?[\\d,]+\\.\\d{2}（[+-]\\d+\\.\\d{2}%）$`）；
* 空仓、零成交是 `0.00（+0.00%）` —— 不是空白、不是横杠；
* 这个数 = `account.equity − account.initial_cash`，**局中改设置不漂**
  （设置里的初始资金是「下一局」的默认值）；
* 复盘态（结算后「回看 K 线」）显示这局终值，且与结算页第 4 项「帐户盈亏」同值；
* 720p（1280×720）状态条不换行、不挤压现有四格 —— 用真实几何断言，不截图；
* 顺带：状态条与结算屏的价格显示走 `core/format.py`（≥1 元两位、<1 元三位）。

本文件是 ui 层（真内核 + headless Edge + 真资源库）：没有库时整条跳过并写明原因。
"""
from __future__ import annotations

import re
import sys

import pytest

from analysis import uiapp

from juejinshu.core import format as fmt

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

#: 票面定稿格式：金额 `+1,234.56`、全角括号、百分比 `+1.23%`
FORMAT = re.compile(r"^[+-]?[\d,]+\.\d{2}（([+-]\d+\.\d{2})%）$")
CELL = "status.account_pnl"
VIEW_720 = (1280, 720)


# ---------------------------------------------------------------- 夹具 / 小工具


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-account-pnl")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   timeout=60) as instance:
        instance.wait_for("train.start", timeout=25)
        yield instance


def _cmd(app: uiapp.App, cmd: str, args: dict | None = None) -> dict:
    data = app.command(cmd, args or {})
    assert data.get("ok") is True, "%s 失败：%r" % (cmd, data)
    return data


def _reset(app: uiapp.App) -> None:
    """回到 idle（上一局是训练中 / 复盘中都行）。

    不在这里 `JJS.setScreen('home')`：那一次会 `pin` 住首页，下一局开局时
    `syncPinnedRoute` 就不再按 phase 换屏了（实测：第二局停在首页）。相位回到 idle
    之后路由自己会回首页。
    """
    if app.snapshot().get("phase") != "idle":
        _cmd(app, "train.finish", {"choice": "abandon"})
    assert app.wait_until(lambda: app.snapshot().get("phase") == "idle", timeout=20), \
        "没能回到 idle"


def _open(app: uiapp.App, **overrides) -> None:
    args = {"cash": 100000, "span_days": 313, "allow_short": True, "allow_t0": True,
            "price_limit": False, "hide_date": True, "hide_name": True,
            "random_pick": True}
    args.update(overrides)
    _cmd(app, "train.start", args)
    assert app.wait_until(
        lambda: app.snapshot().get("phase") == "training"
        and app.eval_js("document.body.dataset.screen") == "live", timeout=30), \
        "开局后没进实战屏"


def _cell(app: uiapp.App) -> str:
    return str(app.eval_js(
        "((document.querySelector('[data-test=\"%s\"]') || {}).textContent || '').trim()"
        % CELL))


def _shown(app: uiapp.App) -> dict:
    """一次 eval 拿全：DOM 文本 + 快照里那三个数（4 Hz 会重绘，分几次读会读到两帧）。"""
    return app.eval_js(
        "(function(){var el=document.querySelector('[data-test=\"%s\"]');"
        "var a=(JJS.state.snap||{}).account||{};"
        "return {text: el ? el.textContent.trim() : '', cls: el ? el.className : '',"
        " equity: a.equity, initial: a.initial_cash, cash: a.cash};})()" % CELL)


def _amount(text: str) -> float:
    """`+1,234.56（+1.23%）` → `1234.56`（只取括号前那一段）。"""
    head = text.split("（")[0].replace(",", "").strip()
    return float(head)


def _pct(text: str) -> float:
    body = text.split("（", 1)[1].rstrip("）").rstrip("%")
    return float(body)


def _dom_matches_kernel(app: uiapp.App) -> bool:
    """DOM 那一格与**内核当前的 `account`** 对得上吗（按口径当场复算）。

    只读 `JJS.state.snap` 会漏掉「命令已落地、界面还差一拍」的那一帧（T5）：先比内核
    真值，等 DOM 追上它，之后读到的才是稳定值。
    """
    acc = app.snapshot().get("account") or {}
    text = _cell(app)
    if not FORMAT.match(text):
        return False
    initial = float(acc.get("initial_cash") or 0.0)
    want = float(acc.get("equity") or 0.0) - initial
    pct = (want / initial * 100.0) if initial else 0.0
    return (abs(_amount(text) - want) <= 0.005
            and abs(_pct(text) - pct) <= 0.01)


# ---------------------------------------------------------------- 空仓 / 格式


def test_flat_and_zero_trades_show_zero_in_the_contract_format(app):
    """空仓、零成交：`0.00（+0.00%）`（不是空白、不是横杠），且整串符合票面正则。"""
    _reset(app)
    _open(app)
    assert app.wait_until(lambda: _cell(app) == "0.00（+0.00%）", timeout=15), \
        "空仓时状态条不是「0.00（+0.00%）」：%r" % _cell(app)
    text = _cell(app)
    match = FORMAT.match(text)
    assert match, "状态条文本不符合 `金额（百分比）` 格式：%r" % text
    assert match.group(1) == "+0.00", "零的百分比应为「+0.00%%」：%r" % text
    # 标签是「账户盈亏」——与「统计」小面板的「浮动盈亏」不是同一个词
    label = str(app.eval_js(
        "(function(){var el=document.querySelector('[data-test=\"%s\"]');"
        "return el && el.parentNode ? el.parentNode.querySelector('i').textContent : '';})()"
        % CELL))
    assert label.strip() == "账户盈亏", "状态条那一格的标签不对：%r" % label


def test_pnl_is_equity_minus_initial_cash_and_does_not_drift(app):
    """有持仓时：金额 = equity − initial_cash；局中改设置（下一局的默认值）不漂。"""
    _reset(app)
    _open(app, cash=1_000_000)
    _cmd(app, "order.submit", {"side": "buy", "qty": 100})
    _cmd(app, "replay.next", {})
    _cmd(app, "replay.next", {})
    _cmd(app, "replay.next", {})
    assert app.wait_until(
        lambda: int(app.snapshot()["account"]["long"]["qty"]) == 100, timeout=10)

    # 先等界面追上内核（最后一条 `replay.next` 的响应可能比上一帧晚一拍到 DOM）
    assert app.wait_until(lambda: _dom_matches_kernel(app), timeout=15), \
        "状态条那个数不是 equity − initial_cash：%r / %r" % (
            _cell(app), app.snapshot().get("account"))
    before = _shown(app)
    assert before["initial"] == 1_000_000

    # 设置里改「初始资金」= 下一局的默认值：本局的分母与账本都不许动
    _cmd(app, "settings.update",
         {"section": "training", "values": {"initial_cash": 50000}})
    assert app.wait_until(lambda: _dom_matches_kernel(app), timeout=10), \
        "改设置后状态条与内核对不上：%r" % (_cell(app),)
    assert app.wait_until(
        lambda: abs(float(_shown(app)["initial"]) - 1_000_000) < 1e-9, timeout=10), \
        "局中改设置把本局初始资金带漂了：%r" % (_shown(app),)
    after = _shown(app)
    assert after["text"] == before["text"], "局中改设置后账户盈亏变了：%r → %r" % (
        before["text"], after["text"])
    assert abs(float(after["cash"]) - float(before["cash"])) < 1e-9, \
        "settings.update 不该动当前局的账本"
    assert FORMAT.match(after["text"]), "改设置后格式坏了：%r" % after["text"]


# ---------------------------------------------------------------- 结算 / 复盘


def test_review_shows_the_final_value_equal_to_the_settlement_sheet(app):
    """结算后「回看 K 线」：状态条显示终值，且与 `settlement.full.account_pnl` 同值。"""
    _reset(app)
    _open(app, cash=1_000_000)
    _cmd(app, "order.submit", {"side": "buy", "qty": 200})
    _cmd(app, "replay.next", {})
    _cmd(app, "replay.next", {})
    _cmd(app, "replay.next", {})
    _cmd(app, "train.finish", {"choice": "settle"})
    assert app.wait_until(
        lambda: app.snapshot().get("phase") == "reviewing", timeout=30), "没进复盘态"
    # 相位先到、路由下一拍才换屏（4 Hz；T5）：等结算屏真的可见再点它的按钮
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "settle", timeout=20), \
        "结算屏没出来（phase=reviewing 但屏还在 %r）" % app.eval_js(
            "document.body.dataset.screen")

    full = app.snapshot()["settlement"]["full"]
    assert full["account_pnl"] != 0, "这一局没有盈亏，分不出「同值」"
    # 结算屏「回看 K 线」（真点一次）→ 实战屏，状态条显示终值
    app.click("settle.replay")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=20), \
        "回看 K 线没回实战屏"

    def _agrees() -> bool:
        got = _cell(app)
        if not FORMAT.match(got):
            return False
        return (abs(_amount(got) - float(full["account_pnl"])) <= 0.005
                and abs(_pct(got) - float(full["pnl_ratio"])) <= 0.01)

    assert app.wait_until(_agrees, timeout=15), \
        "复盘态状态条 %r 与结算页「帐户盈亏」%r 不同值" % (_cell(app),
                                                         full["account_pnl"])

    # 复盘里跳到更早的一根：账已强平，终值不随 K 线位置变
    markers = app.snapshot()["settlement"]["markers"]
    if markers:
        want_index = int(markers[0]["index"])
        _cmd(app, "settle.jump", {"seq": markers[0]["seq"]})
        assert app.wait_until(
            lambda: int(app.snapshot()["session"]["index"]) == want_index, timeout=10), \
            "settle.jump 没把游标挪到第 %d 根" % want_index
        assert app.wait_until(_agrees, timeout=10), \
            "跳到更早的一根之后终值变了：%r" % _cell(app)


# ---------------------------------------------------------------- 720p 几何


_GEOMETRY = r"""
(() => {
  const top = document.querySelector('.screen.live .live-top');
  const acct = document.querySelector('.screen.live .acct');
  const rect = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return {top: r.top, right: r.right, bottom: r.bottom, left: r.left,
            width: r.width, height: r.height};
  };
  const cells = ['account.cash', 'account.qty', 'account.cost', 'account.t1',
                 'status.account_pnl'].map((key) => {
    const el = document.querySelector('[data-test="' + key + '"]');
    return {key: key, rect: rect(el), parent: rect(el ? el.parentNode : null),
            scrollW: el ? el.scrollWidth : null, clientW: el ? el.clientWidth : null};
  });
  return {
    innerW: innerWidth, innerH: innerHeight,
    top: rect(top), acct: rect(acct),
    topScrollW: top ? top.scrollWidth : null, topClientW: top ? top.clientWidth : null,
    wrap: acct ? getComputedStyle(acct).flexWrap : null,
    cells: cells,
  };
})()
"""


def _pin(app: uiapp.App, size: tuple[int, int]) -> None:
    """把布局视口钉成 1280×720（`--window-size` 只是窗口，视口会小一圈）。"""
    width, height = int(size[0]), int(size[1])
    app.cdp._send("Emulation.setDeviceMetricsOverride",
                  {"width": width, "height": height,
                   "deviceScaleFactor": 1.0, "mobile": False})
    assert app.wait_until(lambda: app.eval_js("[innerWidth, innerHeight]") == [width, height],
                          timeout=10)


def test_720p_statusbar_is_one_row_and_does_not_squeeze_the_old_cells(app):
    """720p：状态条高度仍是 48（不换行），五格同一行、文字不被裁，条内不横向溢出。"""
    _reset(app)
    _open(app, cash=1_000_000)
    _pin(app, VIEW_720)
    app.eval_js("JJS.setScreen('live')")
    app.settle(0.3)
    g = dict(app.eval_js(_GEOMETRY) or {})

    assert g["innerW"] == 1280 and g["innerH"] == 720
    assert abs(float(g["top"]["height"]) - 48.0) <= 0.5, \
        "状态条换行了（高 %r，应为 48）" % g["top"]["height"]
    assert g["wrap"] == "nowrap", "五格被允许换行：flex-wrap=%r" % g["wrap"]
    assert int(g["topScrollW"]) <= int(g["topClientW"]) + 1, \
        "状态条横向溢出了：scrollWidth=%r clientWidth=%r" % (g["topScrollW"], g["topClientW"])

    tops = [round(float(cell["rect"]["top"]), 1) for cell in g["cells"]]
    assert len(set(tops)) == 1, "五格不在同一行：tops=%r" % tops
    for cell in g["cells"]:
        r = cell["rect"]
        assert r and r["width"] > 0 and r["height"] > 0, "%s 量不到尺寸" % cell["key"]
        assert int(cell["scrollW"]) <= int(cell["clientW"]) + 1, \
            "%s 的文字被裁了（scrollWidth=%r clientWidth=%r）" % (
                cell["key"], cell["scrollW"], cell["clientW"])
        assert float(r["right"]) <= float(g["top"]["right"]) + 0.5, \
            "%s 被挤出状态条（right=%r > %r）" % (cell["key"], r["right"], g["top"]["right"])

    # 「不挤压现有四格」：四格各自还有不小于文字宽度的盒子，且新格没把它们推离原来的队形
    old = [cell for cell in g["cells"] if cell["key"] != CELL]
    assert len(old) == 4
    for cell in old:
        assert float(cell["rect"]["width"]) >= 16.0, \
            "现有四格被挤窄了：%s 宽 %r" % (cell["key"], cell["rect"]["width"])
    assert float(g["acct"]["width"]) < float(g["top"]["width"]), "账户区比整条还宽"


# ---------------------------------------------------------------- 价格显示（顺带）


def test_price_cells_follow_format_py_for_small_prices(app):
    """<1 元的价格显示三位：状态条四格照内核给的 `bar.text.*` 印，不是 `toFixed(2)`。"""
    _reset(app)
    _open(app)
    got = app.eval_js(
        "(function(){"
        "var snap={session:{symbol_label:'测试',index:0,total:1,expired:false,"
        "hide_date:true,bar:{close:0.7844,change:0.001,change_pct:1.23,open:0.7844,"
        "high:0.7844,low:0.7844,text:{open:'0.784',high:'0.784',low:'0.784',close:'0.784'}}},"
        "account:{cash:0,equity:0,initial_cash:0,long:{qty:0},short:{qty:0}}};"
        "JJS.screens.live.renderStatus(snap);"
        "var get=function(k){var el=document.querySelector('[data-test=\"'+k+'\"]');"
        "return el?el.textContent:null;};"
        "return {price:get('status.price'),open:get('status.open'),high:get('status.high'),"
        "low:get('status.low')};})()")
    assert got == {"price": "0.784", "open": "0.784", "high": "0.784", "low": "0.784"}, \
        "状态条价格没有按 <1 元三位显示：%r" % (got,)
    assert fmt.price_text(0.7844) == "0.784", "format.py 的口径被改过？"


def test_settlement_row_price_uses_the_kernel_price_text(app):
    """结算行成交价照 `settlement.markers[].price_text` 印（同样走 `core/format.py`）。"""
    _reset(app)
    _open(app)
    got = app.eval_js(
        "(function(){"
        "var list=document.getElementById('trade-list');"
        "list.innerHTML='<button class=\"trade-row\" data-id=\"settle.marker.row\" "
        "data-seq=\"999\"><span></span><span></span><span class=\"num\" "
        "data-test=\"settle.marker.price\"></span><span></span><span></span></button>';"
        "JJS.screens.settle.markers({markers:[{seq:999,time:'x',action:'买开仓',"
        "price:0.7844,price_text:'0.784',reason:'',return_pct:0}]});"
        "var el=document.querySelector('[data-seq=\"999\"] [data-test=\"settle.marker.price\"]');"
        "return el?el.textContent:null;})()")
    assert got == "0.784", "结算行价格没走 price_text（<1 元三位）：%r" % (got,)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

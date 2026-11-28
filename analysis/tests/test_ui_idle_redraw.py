# -*- coding: utf-8 -*-
"""票 04 · 静止帧不重绘（真内核 + 真 headless Edge + CDP 计数器）。

判据（票面 6 条，逐条对应）：
1. 进训练屏、停手 1 s：`LayoutCount` / `RecalcStyleCount` 增量都 **≤2**；
2. 同一状态下点「下一根」：两个计数器**都出现增量**（短路没把该画的吞掉）；
3. 播放态（界面 4× = 每 125 ms 一根，轮询切到 10 Hz）：1 s 内 `LayoutCount` 增量 **≥6**；
4. 主题切换 / 窗口尺寸变化 / 命令响应三条路都不走短路，仍然立即重绘；
5. 短路只比较快照文本：`state.snap` 仍是最新那一份（不引第二份状态源）；
6. 静止后 `data-test` 抽查 3 项读数仍与内核一致（不出现「不重绘 = 显示旧值」的假象）。
   这一条分两档：**5 s（20 拍）在 `ui` 车道**，**30 s（120 拍）带 `slow`**，只在 `--lane soak` /
   `--lane full` 跑（评审 S7：原来 ui 车道里干等 30 s）。
7. （评审 B1）内核掉线 → 错误层 → 恢复后**同一份快照文本**下错误层自行消失：短路只跳过
   `render*`，状态层与路由一样要归位。

判据只能靠**浏览器计数器**（`docs/05` §5 的缝：`App.cdp_metrics()` 读 `Performance.getMetrics`）：
「看起来没变」证明不了没画。所以每条判据都是「前后各取一次累计值相减」，并且：
* 取最终读数前先等两帧（`_flush`）：DOM 改完到 layout 真的跑起来还差一帧，
  `LayoutCount` 是在那一帧才加的，读早了会漏掉刚发生的那次重排；
* 每次动作之后先用 `expect()` 等**可观测终态**再读 DOM（`docs/05` §6：读早了判红）。

计数器的量级（本机实测，改动前 → 改动后）见交付证据：静止 1 s 6 → 0。
"""
from __future__ import annotations

import re
import sys
import time

import pytest

from analysis import uiapp

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.ui]

#: 静止 1 s 的允许增量（票面判据 1：两个计数器都 ≤2）
IDLE_LIMIT = 2
#: 播放态 1 s 至少要看到的重排次数（票面判据 3）
PLAY_MIN = 6


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("jjs-idle")
    with uiapp.App(root=base / "run", resource_lib=LIB_PATH, seed=20260101,
                   window_size=(1440, 900)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


# ---------------------------------------------------------------- 量尺

def _counters(app: uiapp.App) -> dict[str, float]:
    """两个累计计数器的一次读数（`docs/05` §5 的缝：`App.cdp_metrics()`）。"""
    metrics = app.cdp_metrics()
    return {"layout": float(metrics.get("LayoutCount", 0.0)),
            "style": float(metrics.get("RecalcStyleCount", 0.0))}


def _delta(before: dict[str, float], after: dict[str, float]) -> dict[str, float]:
    return {key: after[key] - before[key] for key in before}


def _flush(app: uiapp.App) -> None:
    """等两帧再读计数器。

    DOM 写完只是把 layout 标脏，`LayoutCount` 要等下一个渲染帧真的排完才 +1。
    改完立刻 `getMetrics` 会读到「还没涨」的那一拍 —— 反向断言的假阴就是这么来的。
    """
    app.eval_js("new Promise(function (resolve) {"
                "  requestAnimationFrame(function () {"
                "    requestAnimationFrame(function () { resolve(1); });"
                "  });"
                "})")


def _window(app: uiapp.App, seconds: float) -> dict[str, float]:
    """量一段时间里的增量：这段时间里不读 DOM、不发命令（读数本身不重排）。"""
    before = _counters(app)
    time.sleep(seconds)
    _flush(app)
    return _delta(before, _counters(app))


def _drawn(app: uiapp.App) -> int:
    """SVG 里真正画出来的根数（`chart.js` 的 `data-count`）。"""
    return int(app.eval_js(
        "Number(document.querySelector('svg.chart-svg').getAttribute('data-count') || 0)"))


# ---------------------------------------------------------------- 会话

def _start(app: uiapp.App) -> dict:
    """从首页开一局（真资源库真数据），返回开局后的内核快照。"""
    app.reset_to_home()
    app.command("train.start", {"cash": 100000, "span_days": 313, "hide_date": True,
                                "hide_name": True, "random_pick": True})
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live"
        and app.text("status.price") not in ("—", ""), timeout=20), "实战屏没出数字"
    return app.snapshot()


def _ensure_live(app: uiapp.App) -> None:
    """每条用例的起点：训练中、实战屏、没在播放、界面缓存已追上内核、静止一拍。"""
    if app.snapshot()["phase"] != "training":
        _start(app)
    if app.snapshot()["session"]["playing"]:
        app.click("replay.play")
        assert app.wait_until(lambda: app.snapshot()["session"]["playing"] is False,
                              timeout=8), "停不下来"
    app.sync_page("session.index", "session.playing")
    app.settle()          # 等一拍（250 ms 轮询），让上一条用例的在飞命令落地


def _dom_bars(app: uiapp.App) -> int:
    return int(app.text("chart.bars").split()[0])


# ---------------------------------------------------------------- 判据 1：静止不重绘

def test_one_idle_second_does_not_repaint(app):
    """停手 1 s：两个计数器增量都 ≤2（4 Hz 轮询在这 1 s 里发了约 4 拍）。

    这条是整张票的判据本体：改动之前，每一拍都是一次整屏重绘（`setText` 换节点 → layout），
    实测 6 / 6 —— 短路没写对之前它必红。
    """
    _ensure_live(app)
    got = _window(app, 1.0)
    print("[idle] 静止 1 s 增量 layout=%d style=%d" % (got["layout"], got["style"]),
          file=sys.stderr)
    assert got["layout"] <= IDLE_LIMIT, "静止 1 s 里重排了 %d 次（上限 %d）" % (
        got["layout"], IDLE_LIMIT)
    assert got["style"] <= IDLE_LIMIT, "静止 1 s 里重算样式 %d 次（上限 %d）" % (
        got["style"], IDLE_LIMIT)


# ---------------------------------------------------------------- 判据 2：该画的时候照画

def test_next_bar_repaints_right_after_an_idle_second(app):
    """反向断言：短路不能把该画的也吞掉 —— 点一下「下一根」，两个计数器都涨。

    量的不只是计数器：图上的根数也要 +1。只盯计数器的话，「整屏重绘成同一份旧内容」
    也能让计数器涨，所以两条一起看。
    """
    _ensure_live(app)
    idle = _window(app, 1.0)               # 先确认这一秒确实是静止的（与判据 1 同一条量尺）
    assert idle["layout"] <= IDLE_LIMIT, idle
    before_bars = app.expect(lambda: _dom_bars(app), lambda v: v > 0, what="图上的根数")
    before = _counters(app)
    app.click("replay.next")
    after_bars = app.expect(lambda: _dom_bars(app), lambda v: v == before_bars + 1,
                            what="下一根之后图上的根数")
    _flush(app)
    got = _delta(before, _counters(app))
    print("[next] 增量 layout=%d style=%d 根数 %d→%d"
          % (got["layout"], got["style"], before_bars, after_bars), file=sys.stderr)
    assert got["layout"] >= 1, "点「下一根」没引起任何重排：短路把该画的吞了"
    assert got["style"] >= 1, "点「下一根」没引起任何样式重算：短路把该画的吞了"
    assert after_bars == before_bars + 1


# ---------------------------------------------------------------- 判据 3：播放态每帧照画

def test_playback_repaints_on_every_tick(app):
    """4× 播放 1 s：界面每 125 ms 发一条 `replay.next`，轮询切到 10 Hz，重排 ≥6 次。

    播放是「每帧都不一样」的那一端：短路一旦按「只比某一两个字段」写，
    这里立刻掉到 0–2。
    """
    _ensure_live(app)
    app.click("replay.speed.4")
    assert app.wait_until(lambda: app.snapshot()["session"]["speed"] == 4, timeout=8)
    app.click("replay.play")
    assert app.wait_until(lambda: app.snapshot()["session"]["playing"] is True, timeout=8)
    index0 = app.snapshot()["session"]["index"]
    got = _window(app, 1.0)
    index1 = app.snapshot()["session"]["index"]
    app.click("replay.play")
    assert app.wait_until(lambda: app.snapshot()["session"]["playing"] is False, timeout=8), \
        "停不下来（后面的用例要静止）"
    print("[play] 1 s 增量 layout=%d style=%d 根数 %d→%d"
          % (got["layout"], got["style"], index0, index1), file=sys.stderr)
    assert index1 > index0, "4× 播放 1 s 里一根都没推进（量不到播放态）"
    assert got["layout"] >= PLAY_MIN, "播放 1 s 只重排 %d 次（要 ≥%d）" % (
        got["layout"], PLAY_MIN)


# ---------------------------------------------------------------- 判据 4：三条路都不短路

def test_theme_switch_repaints_immediately(app):
    """切主题：屏上的主题立刻变 + 两个计数器都涨（这条不走「快照文本相同」的短路）。"""
    _ensure_live(app)
    was = app.eval_js("document.body.dataset.theme")
    before = _counters(app)
    app.click("theme.toggle")
    want = "night" if was == "day" else "day"
    app.expect(lambda: app.eval_js("document.body.dataset.theme"),
               lambda got: got == want, what="屏上的主题")
    # 快照里也得是新主题：内核回的那一帧被短路吞掉的话，`state.snap.theme` 会留着旧值
    app.expect(lambda: app.page_snap("theme.theme"), lambda got: got == want,
               what="快照里的主题")
    _flush(app)
    got = _delta(before, _counters(app))
    print("[theme] %s→%s 增量 layout=%d style=%d"
          % (was, want, got["layout"], got["style"]), file=sys.stderr)
    assert got["style"] >= 1, "切主题没重算样式"
    assert got["layout"] >= 1, "切主题没重排（响应那一帧被短路吞了）"


def test_window_resize_repaints_the_chart(app):
    """窗口尺寸变化：布局跟着变、图重画一帧且没被短路吞成白板。"""
    _ensure_live(app)
    width0 = int(app.eval_js("document.documentElement.clientWidth"))
    drawn0 = _drawn(app)
    assert drawn0 > 0, "静止时图上是空的，量不出「重绘后还在」"
    before = _counters(app)
    app.cdp._send("Emulation.setDeviceMetricsOverride",
                  {"width": 1200, "height": 800, "deviceScaleFactor": 1, "mobile": False})
    try:
        width1 = app.expect(lambda: app.eval_js("document.documentElement.clientWidth"),
                            lambda got: got != width0, what="视口宽度")
        _flush(app)
        got = _delta(before, _counters(app))
        drawn1 = _drawn(app)
    finally:
        app.cdp._send("Emulation.clearDeviceMetricsOverride")
        _flush(app)
    print("[resize] 宽 %d→%d 增量 layout=%d style=%d 图上 %d→%d 根"
          % (width0, width1, got["layout"], got["style"], drawn0, drawn1), file=sys.stderr)
    assert got["layout"] >= 1, "改窗口尺寸没重排"
    assert got["style"] >= 1, "改窗口尺寸没重算样式"
    assert drawn1 == drawn0, "改尺寸后图被重画成 %d 根（原 %d 根）" % (drawn1, drawn0)


def test_command_response_repaints_without_waiting_for_the_poll(app):
    """命令响应这一条路自己就会画。

    怎么把它和轮询分开：先把页面的重绘闸按住（`JJS.holdRender(true)`，门在派发真实输入时
    就是这么用的）—— 这一窗里轮询只存 `pendingSnap`、不画，能画的只剩**命令响应**。
    所以这里的增量只可能来自 `POST /api/command` 的返回快照那一帧。
    """
    _ensure_live(app)
    app.eval_js("JJS.holdRender(true)")
    try:
        app.settle()                                   # 让在飞的那一拍被按住
        before_bars = app.expect(lambda: _dom_bars(app), lambda v: v > 0, what="图上的根数")
        before = _counters(app)
        app.click("replay.next")
        after_bars = app.expect(lambda: _dom_bars(app), lambda v: v == before_bars + 1,
                                what="命令响应画出来的根数")
        _flush(app)
        got = _delta(before, _counters(app))
    finally:
        app.eval_js("JJS.holdRender(false)")
    print("[command] 按住轮询后 layout=%d style=%d 根数 %d→%d"
          % (got["layout"], got["style"], before_bars, after_bars), file=sys.stderr)
    assert got["layout"] >= 1, "命令响应那一帧没重排（被短路吞了）"
    assert got["style"] >= 1, "命令响应那一帧没重算样式（被短路吞了）"


def test_unpinning_syncs_the_screen_without_repainting(app):
    """第四条路：`pinned` 松开之后，**快照文本一个字没变**也要把屏摆回相位屏。

    `accept_v0.ensure_live()` 就是这么回实战屏的（`JJS.state.pinned = null` + 等下一拍轮询
    按 `phase` 选屏，`accept_v0.py:950`）。短路只许跳过 `render*`，**不许**把
    `if (!state.pinned) setScreen(screenForPhase(phase))` 那一句路由也一起吃掉 ——
    吃掉之后界面会永远停在设置页：2026-11-28 真门 22 步红（`解钉之后没回实战屏
    （screen='settings'）`，每步等满 30 s）就是这么来的。

    同一条还要求：这次切屏不许把整屏重绘带回来 —— 切完那一秒仍是零重绘。
    """
    _ensure_live(app)
    app.click("nav.settings")
    app.expect(lambda: app.eval_js("document.body.dataset.screen"),
               lambda got: got == "settings", what="设置屏")
    text_before = app.eval_js("JSON.stringify(JJS.state.snap)")
    before = _counters(app)
    app.eval_js("JJS.state.pinned = null")
    got = app.expect(lambda: app.eval_js("document.body.dataset.screen"),
                     lambda value: value == "live", what="解钉之后的相位屏")
    _flush(app)
    switch = _delta(before, _counters(app))
    text_after = app.eval_js("JSON.stringify(JJS.state.snap)")
    tail = _window(app, 1.0)                 # 切完这一秒：不许把整屏重绘带回来
    print("[unpin] 切屏 layout=%d style=%d；切完 1 s 增量 layout=%d style=%d"
          % (switch["layout"], switch["style"], tail["layout"], tail["style"]),
          file=sys.stderr)
    assert got == "live", "解钉之后屏没回到相位屏（screen=%r）" % got
    assert text_after == text_before, "这一拍的快照文本变了，那测的就不是短路这条路"
    assert switch["layout"] <= IDLE_LIMIT, \
        "切屏花了 %d 次重排（只该是那一次切屏，不该整屏重画）" % switch["layout"]
    assert tail["layout"] <= IDLE_LIMIT and tail["style"] <= IDLE_LIMIT, \
        "切屏之后的静止一秒又画起来了：%s" % (tail,)


# ---------------------------------------------------------------- 判据 5：只有一份状态

def test_the_short_circuit_keeps_state_snap_as_the_newest_frame(app):
    """短路比较的是「快照文本」，`state.snap` 仍是最新那一份 —— 不引第二份状态源。

    可观察的形状：静止一秒里至少轮询了 3 拍，界面一次都没画，但 `JJS.state.snap`
    已经是**另一个对象**（换成了最新那帧），并且它与内核此刻给的一致。
    若短路图省事写成「文本相同就直接 return」（不换 `state.snap`），这条马上红。
    """
    _ensure_live(app)
    app.eval_js("window.__idleProbeSnap = JJS.state.snap; 1")
    idle = _window(app, 1.0)
    assert idle["layout"] <= IDLE_LIMIT, idle          # 这一秒确实没画
    replaced = app.eval_js("JJS.state.snap !== window.__idleProbeSnap")
    fresh = app.expect(lambda: app.page_snap("session.index"),
                       lambda got: got == app.snapshot()["session"]["index"],
                       what="界面缓存里的游标")
    print("[state] 静止 1 s 增量 layout=%d；state.snap 换过=%s；游标=%s"
          % (idle["layout"], replaced, fresh), file=sys.stderr)
    assert replaced, "静止时轮询到了新帧，state.snap 却还是旧对象（数据源断了）"
    assert fresh == app.snapshot()["session"]["index"]


# ---------------------------------------------------------------- 判据 6：静止后读数仍对

def _progress_pair(text: str) -> tuple[int, int]:
    match = re.search(r"第\s*(\d+)\s*/\s*(\d+)", text)
    assert match, "进度读数不是「第 N / M 个交易日」：%r" % text
    return int(match.group(1)), int(match.group(2))


def _bars_count(text: str) -> int:
    match = re.search(r"(\d+)\s*根", text)
    assert match, "根数读数不是「N 根」：%r" % text
    return int(match.group(1))


#: 显示一位小数的容差（评审 S8）：界面是 `toFixed(2)`（半值进位），Python 的 `round` 是半值
#: 取偶 —— `.125` 这一档两边差 0.01，原来那个 `< 0.005` 会假红。0.011 = 一个显示位 + 浮点余量。
PRICE_TOLERANCE = 0.011


def _check_idle_readings(app: uiapp.App, seconds: float) -> None:
    """静止 `seconds` 秒之后抽查 3 项 `data-test`：读数与**内核快照**逐个数字比。

    判据防的是「不重绘 = 显示旧值」这个假象：比的是内核真值，不是与上一帧的 DOM 比。
    """
    _ensure_live(app)
    before_snap = app.snapshot()
    idle = _window(app, seconds)                 # 这段里既不读 DOM 也不发命令
    snap = app.snapshot()
    assert snap["session"]["index"] == before_snap["session"]["index"], \
        "静止 %.0f s 里游标自己动了，量不到「静止」" % seconds
    price = app.expect(lambda: app.text("status.price"),
                       lambda got: got not in ("", "—"), what="状态条现价")
    progress = app.text("status.progress")
    bars = app.text("chart.bars")
    day, total = _progress_pair(progress)
    kernel_total = int(snap["session"]["total"] or 0)
    kernel_index = int(snap["session"]["index"] or 0)
    close = float(snap["session"]["bar"]["close"])
    print("[%.0fs] 静止 %.0f s 增量 layout=%d style=%d；读数 现价=%s 进度=%s 根数=%s"
          % (seconds, seconds, idle["layout"], idle["style"], price, progress, bars),
          file=sys.stderr)
    assert abs(float(price) - close) <= PRICE_TOLERANCE, \
        "现价读数是旧的或舍入不一致：%s（内核 %r，容差 %r）" % (price, close, PRICE_TOLERANCE)
    assert (day, total) == (min(kernel_total, kernel_index + 1), kernel_total), \
        "进度读数是旧的：%r（内核 %d/%d）" % (progress, kernel_index, kernel_total)
    assert _bars_count(bars) == len(snap["chart"]["bars"]), \
        "根数读数是旧的：%r（内核 %d 根）" % (bars, len(snap["chart"]["bars"]))


def test_readings_are_still_right_after_five_seconds_of_idle(app):
    """静止 5 s（约 20 拍轮询）之后抽查 3 项 `data-test`，仍是内核的真值。

    20 拍足够证明「不重绘 ≠ 显示旧值」；30 s 那档见下面带 `slow` 的那条（评审 S7）。
    """
    _check_idle_readings(app, 5.0)


@pytest.mark.slow
def test_readings_are_still_right_after_thirty_seconds_of_idle(app):
    """静止 30 s（约 120 拍）的加长档：只在 `--lane soak` / `--lane full` 跑。

    `slow` 的语义见 `docs/05` §4：`--lane ui` 的表达式是 `ui and not slow`，这一条不进迭代门
    （评审 S7：原来它在 ui 车道里干等 30 s，一趟 soak 还要乘三）。
    """
    _check_idle_readings(app, 30.0)


# ---------------------------------------------------------------- 判据 7：错误层自行消失（评审 B1）

#: 只让 `/api/snapshot` 这一条连接失败 —— 在页面这侧与「内核没了」是**同一个** `.catch`
#: （`poll()` 的 `fetch(...).catch`），但不动内核进程：`restart_kernel()` 会换端口并
#: `navigate()` 重载页面，`lastSnapText` 与连接一起重置，短路分支根本不会被走到。
_FAIL_SNAPSHOT = r"""
(() => {
  if (!window.__origFetch) window.__origFetch = window.fetch;
  window.__snapDown = true;
  window.fetch = function (input, init) {
    var url = String(input && input.url ? input.url : input);
    if (window.__snapDown && url.indexOf('/api/snapshot') >= 0) {
      return Promise.reject(new Error('snapshot offline (test)'));
    }
    return window.__origFetch.call(this, input, init);
  };
  return true;
})()
"""

#: 恢复：把原生的 `fetch` 装回去（顺手清掉闸门，后面的用例不必知道这里动过手）。
_RESTORE_FETCH = r"""
(() => {
  window.__snapDown = false;
  if (window.__origFetch) window.fetch = window.__origFetch;
  return true;
})()
"""

#: 错误层（`#state-layer` + `#state-error`）此刻是否摆着、写的是什么 —— 一次 eval 拿全
_ERROR_LAYER = r"""
(() => {
  const layer = document.getElementById('state-layer');
  const err = document.querySelector('[data-id="state.error"]');
  return {
    shown: !!layer && !layer.hidden && !!err && !err.hidden,
    text: (layer && layer.textContent) || '',
  };
})()
"""


def test_the_error_layer_clears_itself_when_the_kernel_comes_back(app):
    """内核掉线 → 错误层 → 恢复后**同一份快照文本**下错误层必须自行消失（评审 B1）。

    修之前：轮询超时一次就把「连不上内核」摆上来，恢复后那一帧与上一帧文本相同 → 走短路 →
    状态层永不刷新，错误层常驻把图表压到 486 以下（正是票 01 要消灭的形态）。

    这条用例同时钉住「走的是短路」：恢复后的快照文本必须与掉线前**逐字节相同**，
    否则会落到完整重绘那条路，测不到 B1。
    """
    _ensure_live(app)
    before = app.eval_js("JSON.stringify(JJS.state.snap)")
    assert app.eval_js(_FAIL_SNAPSHOT) is True, "装不上断网闸门"
    try:
        got = app.expect(lambda: app.eval_js(_ERROR_LAYER),
                         lambda value: bool(value and value["shown"]
                                            and "连不上内核" in value["text"]),
                         timeout=10, what="轮询失败后的错误层")
    finally:
        app.eval_js(_RESTORE_FETCH)
    print("[b1] 错误层出现：%r" % (got["text"].strip(),), file=sys.stderr)
    cleared = app.wait_until(lambda: not app.eval_js(_ERROR_LAYER)["shown"], timeout=8)
    after = app.eval_js("JSON.stringify(JJS.state.snap)")
    print("[b1] 恢复后错误层 shown=%s；快照文本相同=%s"
          % (app.eval_js(_ERROR_LAYER)["shown"], after == before), file=sys.stderr)
    assert cleared, "内核回来之后错误层还在：这一帧文本没变，短路把状态层一起跳过了（B1）"
    assert after == before, "恢复后的快照文本变了（那就不是 B1 那条路，这条用例没测到短路）"
    assert app.eval_js("document.body.dataset.screen") == "live", \
        "错误层消失的过程中屏被换了（状态层与路由混在一起了）"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

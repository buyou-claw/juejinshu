/* screens.live.js · 实战屏（票 04：状态条 / 进度 / 日线 / 到期徽标 / 返回三选一；
   票 05：播放循环 / 速度 / 缩放 / 播放两态）
   ============================================================================
   契约：`docs/03` §6（`data-id` / `data-test`）、§7（快照）、§10（双盲）、§11（四态与文案）；
   `docs/02` §4（实战屏线框）、§7.1（缩放口径）、§7.4（键位）、§9（文案）。

   一切数字来自快照，界面不算口径（`docs/03` §1）：
     `session.bar`   → 状态条 6 个数字（现价=收盘，涨跌/涨幅由前收算）
     `session.index/total/expired` → 进度与到期徽标
     `session.playing/speed`       → 播放按钮两态 + 定时器节奏
     `chart.bars`    → K 线（内核已裁好：只有已揭示部分）
     `chart.zoom`    → 可见窗口（渲染层按 `visible` 截取，`chart.js` 负责画）

   播放由**界面**定时器发 `replay.next`（`docs/03` §4）：内核不起线程、不自己推进，
   所以「速度」只是这里 `PLAY_BASE_MS / speed` 的节奏；到期由内核把 `playing` 置回
   false，本屏看到就停（判据 1：到终点停住，且**不结算**）。

   注册点：`JJS.afterRender(fn)`（`app.js` 在每次应用快照后调一次）。本文件只写
   自己那几个 `data-test` 节点与自己的键/滚轮行为，不碰别的屏。
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});

  var SHOW_CONFIRM_ID = "confirm.dialog";
  var CHOICE_IDS = { settle: "confirm.settle", abandon: "confirm.abandon",
                     continue: "confirm.continue" };
  var EMPTY_TEXT = "暂无数据，返回重新开局";     // docs/03 §11 的实战空态
  /* 1× 每根 500 ms；2×/4× 减半再减半（docs/02 §7.4 的 `1 2 4 速度`） */
  var PLAY_BASE_MS = 500;
  /* 滚轮连发时合并成一条命令：12 档/秒以内只发两次（不刷内核） */
  var WHEEL_FLUSH_MS = 120;

  var loop = { running: false, timer: 0, nextAt: 0, inflight: null,
               want: false, wantAt: 0 };
  var wheel = { pending: 0, timer: 0 };

  function $(sel) { return document.querySelector(sel); }
  function byId(id) { return document.querySelector('[data-id="' + id + '"]'); }
  function setText(sel, text) {
    var el = $(sel);
    if (el) el.textContent = text;
  }
  function fixed(v, digits) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return n.toFixed(digits == null ? 2 : digits);
  }
  function signed(v, digits) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    var d = digits == null ? 2 : digits;
    return (n > 0 ? "+" : "") + n.toFixed(d);
  }
  function pct(v, digits) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    var d = digits == null ? 2 : digits;
    return (n > 0 ? "+" : "") + n.toFixed(d) + "%";
  }
  function tint(el, value) {
    if (!el) return;
    var n = Number(value);
    el.classList.toggle("up", isFinite(n) && n > 0);
    el.classList.toggle("down", isFinite(n) && n < 0);
  }

  /* ── 状态条（docs/02 §4 顶部 + §6 的 data-test）─────────────────────── */

  function renderStatus(snapshot) {
    var s = (snapshot && snapshot.session) || {};
    var bar = s.bar || {};
    var hasBar = !!bar && Number(bar.close) !== 0;

    setText('[data-test="session.symbol_label"]', s.symbol_label || "—");
    setText('[data-test="status.price"]', hasBar ? fixed(bar.close) : "—");
    setText('[data-test="status.change"]', hasBar ? signed(bar.change) : "—");
    setText('[data-test="status.change_pct"]', hasBar ? pct(bar.change_pct) : "—");
    setText('[data-test="status.open"]', hasBar ? fixed(bar.open) : "—");
    setText('[data-test="status.high"]', hasBar ? fixed(bar.high) : "—");
    setText('[data-test="status.low"]', hasBar ? fixed(bar.low) : "—");

    /* 涨跌用主题的 up/down 语义色（红涨绿跌，不在可调范围） */
    tint(byId("status.price"), hasBar ? bar.change : 0);
    tint(byId("status.change"), hasBar ? bar.change : 0);
    tint(byId("status.change_pct"), hasBar ? bar.change : 0);

    /* 进度：`index` 是「已揭示根数-1」，所以第 1 天显示 1 / total（docs/02 §4） */
    var total = Math.max(0, s.total | 0);
    var day = total ? Math.min(total, (s.index | 0) + 1) : 0;
    setText('[data-test="status.progress"]',
      total
        ? "第 " + day + " / " + total + " 个交易日" + (s.hide_date ? " · 隐藏日期" : "")
        : "—");
    var fill = document.getElementById("progress-fill");
    if (fill) fill.style.width = total ? Math.round((day / total) * 100) + "%" : "0";

    var expired = byId("status.expired");
    if (expired) expired.hidden = !s.expired;
  }

  /* ── 播放（定时器在这里，`docs/03` §4）────────────────────────────── */

  function sessionOf(snapshot) {
    return (snapshot && snapshot.session) || {};
  }

  function isPlaying() {
    return !!sessionOf(JJS.state && JJS.state.snap).playing;
  }

  function speedOf() {
    var speed = Number(sessionOf(JJS.state && JJS.state.snap).speed) | 0;
    return speed === 2 || speed === 4 ? speed : 1;
  }

  function onLiveScreen() {
    return document.body.dataset.screen === "live";
  }

  function renderPlayState(snapshot) {
    var session = sessionOf(snapshot);
    var playing = !!session.playing;
    var expired = !!session.expired;
    setText('[data-test="replay.play_label"]', playing ? "暂停" : "播放");
    var button = byId("replay.play");
    if (button) {
      /* 两态在 DOM 上可读：`data-state` 给门/自动化，`aria-pressed` 给读屏 */
      button.setAttribute("data-state", playing ? "playing" : "paused");
      button.setAttribute("aria-pressed", String(playing));
      button.classList.toggle("on", playing);
      /* 到期只拦「新开仓」：推进与播放都停住并写清原因（docs/02 §9、docs/04 §3） */
      button.disabled = expired;
      button.title = expired ? "已到期 · 只可平仓"
        : playing ? "暂停（A）" : "播放（A）· 每根按当前速度自动推进";
    }
    var next = byId("replay.next");
    if (next) {
      next.disabled = expired;
      if (expired) next.title = "已到期 · 只可平仓";
      else next.removeAttribute("title");
    }
  }

  /* 节奏 = 500 / speed 毫秒。按**绝对时刻**排下一拍（不是「响应回来再等一个周期」）：
     否则每次往返的几十毫秒都加到周期上，4× 会被拉成 3× —— 速度就不真了。
     落后了会补拍（节拍器语义）；只有落后超过两拍才重新对齐，避免主线程卡一下之后
     一次性补十几根。 */
  function beatPeriod() {
    return Math.round(PLAY_BASE_MS / speedOf());
  }

  function armBeat(first) {
    var period = beatPeriod();
    var now = Date.now();
    loop.nextAt = first ? now + period : loop.nextAt + period;
    if (now - loop.nextAt > period * 2) loop.nextAt = now + period;
    loop.timer = setTimeout(beat, Math.max(0, loop.nextAt - now));
  }

  function beat() {
    loop.timer = 0;
    if (!loop.running) return;
    if (!isPlaying()) { stopLoop(); return; }      // 到期/暂停：内核把 playing 置回 false
    if (!onLiveScreen()) { armBeat(false); return; }    // 不在实战屏：不推进，节奏照留
    armBeat(false);                                // 先排下一拍：节奏与往返时间无关
    /* 记住这一发：暂停要等它回来再发（两条命令走不同的连接，可能乱序落地 —— 乱序就会
       「暂停后又多一根」，判据 2 的「暂停后 0 增长」也就成了碰运气）。 */
    loop.inflight = send("replay.next", {}).then(function (res) {
      loop.inflight = null;
      if (loop.running && !isPlaying()) stopLoop();
      return res;
    }, function (err) {
      loop.inflight = null;
      throw err;
    });
  }

  function ensureLoop() {
    if (loop.running || !isPlaying()) return;
    loop.running = true;
    armBeat(true);
  }

  function stopLoop() {
    loop.running = false;
    loop.nextAt = 0;
    if (loop.timer) clearTimeout(loop.timer);
    loop.timer = 0;
  }

  /* 播放/暂停是用户意图（`want`），不是从快照反推的：点暂停那一刻可能还有一发在飞，
     要等它落地再发 `replay.pause`，否则两条命令的到达顺序不受控；反过来，快照也可能是
     「点播放之前就发出去的 GET」回来得晚，不能拿它把刚点下的播放反悔掉。 */
  function requestPlay() {
    loop.want = true;
    loop.wantAt = Date.now();
    send("replay.play", {});
  }

  function requestPause() {
    loop.want = false;
    stopLoop();
    var pending = loop.inflight || Promise.resolve();
    pending.catch(function () { /* 那一发失败也要把暂停发出去 */ })
      .then(function () { send("replay.pause", {}); });
  }

  function togglePlay() {
    if (loop.want || isPlaying()) requestPause();
    else requestPlay();
  }

  function syncPlayback(snapshot) {
    renderPlayState(snapshot);
    var session = sessionOf(snapshot);
    var playing = !!session.playing;
    if (playing) {
      if (loop.want) { ensureLoop(); return; }
      stopLoop();
      /* 用户已经不想播了（内核还没收到暂停）：补一发，幂等收敛 */
      if (!loop.inflight) send("replay.pause", {}, { quiet: true });
      return;
    }
    if (loop.want) {
      /* 内核说没在播，但用户刚点了播放：可能只是旧快照 / 命令还在路上。
         给它一秒；到期（播放起不来）就放弃意图，按钮回到「播放」。 */
      if (session.expired || Date.now() - loop.wantAt > 1000) {
        loop.want = false;
        stopLoop();
      }
      return;
    }
    stopLoop();
  }

  /* ── 缩放（可见窗口归内核，截取归 chart.js；本屏只发命令）────────── */

  /* 没有 K 线时三个缩放控件置灰并说明原因（docs/03 §11 的 disabled 态）：
     开局前点它只会换来一条内核错误，不如按规矩置灰。 */
  var ZOOM_TITLES = {
    "chart.zoom.in": "放大 · 可见更少（↑ 或滚轮向上）",
    "chart.zoom.out": "缩小 · 可见更多（↓ 或滚轮向下）",
    "chart.zoom.pct": "恢复 100%（全部已揭示）"
  };

  function renderZoomControls(snapshot) {
    var bars = ((snapshot && snapshot.chart) || {}).bars || [];
    var hasData = bars.length > 0;
    Object.keys(ZOOM_TITLES).forEach(function (id) {
      var el = byId(id);
      if (!el) return;
      el.disabled = !hasData;
      el.title = hasData ? ZOOM_TITLES[id] : "开局后才有 K 线可缩放";
    });
  }

  function canZoom() {
    var chart = (JJS.state && JJS.state.snap && JJS.state.snap.chart) || {};
    return !!(chart.bars && chart.bars.length);
  }

  function sendZoom(args) {
    if (!canZoom()) return Promise.resolve({ ok: false, quiet: true });
    return send("chart.zoom", args);
  }

  function flushWheel() {
    wheel.timer = 0;
    var delta = wheel.pending;
    wheel.pending = 0;
    if (delta) sendZoom({ delta: delta });
  }

  function onWheel(ev) {
    if (!onLiveScreen()) return;
    if (!canZoom()) return;
    ev.preventDefault();
    /* 上滚 = 放大（可见更少、百分比更大）；与 ↑ 同向（docs/02 §7.1） */
    wheel.pending += ev.deltaY < 0 ? -1 : 1;
    if (!wheel.timer) wheel.timer = setTimeout(flushWheel, WHEEL_FLUSH_MS);
  }

  function installWheel() {
    var wrap = byId("chart.canvas");
    if (!wrap || wrap.__jjsWheel) return;
    wrap.addEventListener("wheel", onWheel, { passive: false });
    wrap.__jjsWheel = true;
  }


  /* ── 图表（数据只有一份来源：快照的 chart.bars）────────────────────── */

  function renderChart(snapshot) {
    var chart = (snapshot && snapshot.chart) || {};
    var bars = chart.bars || [];
    var placeholder = document.getElementById("chart-placeholder");
    if (placeholder) {
      var empty = !bars.length;
      placeholder.hidden = !empty;
      var inner = placeholder.querySelector(".ph-inner");
      if (inner) {
        if (inner.getAttribute("data-original") === null) {
          inner.setAttribute("data-original", inner.textContent);
        }
        inner.textContent = empty && snapshot.phase === "training"
          ? EMPTY_TEXT
          : inner.getAttribute("data-original");
      }
    }
    if (!JJS.chart || !JJS.chart.render) return;
    if (!bars.length) {
      JJS.chart.reset();
      return;
    }
    JJS.chart.render(bars, {
      hideDate: (snapshot.session || {}).hide_date !== false,
      visible: chart.zoom && chart.zoom.visible,
      period: chart.period,
      lines: (chart.indicators && chart.indicators.lines) || []
    });
  }

  /* ── 返回主界面的三选一（`nav.back` → `train.finish`，docs/03 §5）──── */

  function hideConfirm() {
    var dialog = byId(SHOW_CONFIRM_ID);
    if (dialog) dialog.hidden = true;
  }

  function showConfirm(payload) {
    var dialog = byId(SHOW_CONFIRM_ID);
    if (!dialog) return;
    var title = document.getElementById("confirm-title");
    var text = document.getElementById("confirm-text");
    var generic = document.getElementById("confirm-generic");
    var three = document.getElementById("confirm-choices");
    if (title) title.textContent = payload.title || "确认";
    if (text) text.textContent = payload.text || "";
    if (generic) generic.hidden = true;         // 三选一不用「是/否」
    if (three) three.hidden = false;
    var choices = payload.choices && payload.choices.length
      ? payload.choices : ["settle", "abandon", "continue"];
    ["settle", "abandon", "continue"].forEach(function (name) {
      var btn = byId(CHOICE_IDS[name]);
      if (btn) btn.hidden = choices.indexOf(name) < 0;
    });
    dialog.hidden = false;
  }

  function renderDialogs(snapshot) {
    var confirm = snapshot && snapshot.dialogs && snapshot.dialogs.confirm;
    if (confirm) showConfirm(confirm);
    else hideConfirm();
  }

  /* ── 入口：每次应用快照后跑一遍（node 不在就是别的屏，直接跳过）───── */

  function afterRender(snapshot) {
    if (!snapshot) return;
    renderStatus(snapshot);
    renderChart(snapshot);
    renderDialogs(snapshot);
    renderZoomControls(snapshot);
    syncPlayback(snapshot);
  }

  function send(cmd, args, opts) {
    if (JJS.send) return JJS.send(cmd, args || {}, opts);
    return Promise.resolve({ ok: false });
  }

  function install() {
    if (JJS.afterRender) {
      var previous = JJS.afterRender;
      JJS.afterRender = function (snapshot) { previous(snapshot); afterRender(snapshot); };
    } else {
      JJS.afterRender = afterRender;
    }
    if (!JJS.on) return;

    /* 返回：训练中先问一句（内核给确认框），其余情况就是普通返回 */
    JJS.on("nav.back", function () { send("nav.back", {}); });

    /* 三选一：结算 / 放弃 / 继续（结算与存档的落地归票 09）
       弹框去留由快照里的 `dialogs.confirm` 决定 —— 界面不自己留一份真相。 */
    Object.keys(CHOICE_IDS).forEach(function (choice) {
      JJS.on(CHOICE_IDS[choice], function () {
        send("train.finish", { choice: choice });
      });
    });
    /* `replay.next` 的按钮→命令转发在 app.js 已经有一份（票 02），这里不再注册，
       否则一次点击会推两根。推进后的渲染由 afterRender 负责。
       `replay.play` 是两态开关：播放中点它 = 暂停（票 05，`docs/02` §7.4 的 `A 播放`）。 */
    JJS.on("replay.play", togglePlay);

    /* 缩放：工具条 − / + 与百分比按钮（`docs/03` §6 的三个 data-id） */
    JJS.on("chart.zoom.in", function () { sendZoom({ delta: -1 }); });
    JJS.on("chart.zoom.out", function () { sendZoom({ delta: 1 }); });
    JJS.on("chart.zoom.pct", function () {          // 恢复 100% = 全部已揭示
      var zoom = (JJS.state && JJS.state.snap && JJS.state.snap.chart
        && JJS.state.snap.chart.zoom) || {};
      sendZoom({ visible: Math.max(1, Number(zoom.total) || 0) });
    });
    installWheel();

    /* `JJS.menu.confirm(opts)` 是 menu.js 留给「04/09 的二次确认」的入口，这里接上 */
    if (JJS.menu) JJS.menu.confirm = showConfirm;
  }

  JJS.screens = JJS.screens || {};
  JJS.screens.live = {
    render: afterRender,
    renderStatus: renderStatus,
    renderChart: renderChart,
    mount: function (snapshot) { afterRender(snapshot); },
    keys: function () { /* 键位表在 app.js（12 键），本屏不额外加 */ }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();

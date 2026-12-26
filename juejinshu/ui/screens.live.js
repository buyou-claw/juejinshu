/* screens.live.js · 实战屏（票 04：状态条 / 进度 / 日线 / 到期徽标 / 返回三选一；
   票 05：播放循环 / 速度 / 缩放 / 播放两态；票 08：8 周期与 29 指标工具条）
   ============================================================================
   契约：`docs/03` §6（`data-id` / `data-test`）、§5（命令）、§7（快照）、§10（双盲）、
   §11（四态与文案）；`docs/02` §4（实战屏线框）、§7.1（缩放口径）、§7.4（键位）、§9（文案）。

   一切数字来自快照，界面不算口径（`docs/03` §1）：
     `session.bar`   → 状态条 6 个数字（现价=收盘，涨跌/涨幅由前收算）
     `session.index/total/expired` → 进度与到期徽标
     `session.playing/speed`       → 播放按钮两态 + 定时器节奏
     `chart.bars`    → K 线（内核已裁好：只有已揭示部分，且已按周期聚合）
     `chart.zoom`    → 可见窗口（渲染层按 `visible` 截取，`chart.js` 负责画）
     `chart.indicators` → 主图/副图指标序列 + 29 个键的目录 + 参数范围（本文件只负责摆）

    播放由**界面**定时器发 `replay.next`（`docs/03` §4）：内核不起线程、不自己推进，
    所以「速度」只是这里 `PLAY_BASE_MS / speed` 的节奏；到期由内核把 `playing` 置回
    false，本屏看到就停（判据 1：到终点停住，且**不结算**）。

    08 的工具条只做两件事：把点击变成 `chart.period` / `chart.indicator` 命令，
    再按快照把「哪根周期亮着、哪个指标亮着、参数是多少」画出来 —— 缩放/播放归 05。

    注册点：`JJS.afterRender(fn)`（`app.js` 在每次应用快照后调一次）。本文件只写
    自己那几个 `data-test` 节点、播放/缩放行为与指标菜单，不碰别的屏。
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});

  var SHOW_CONFIRM_ID = "confirm.dialog";
  var CHOICE_IDS = { settle: "confirm.settle", abandon: "confirm.abandon",
                     continue: "confirm.continue" };
  var EMPTY_TEXT = "暂无数据，返回重新开局";     // docs/03 §11 的实战空态
  /* 到期原因文案（`docs/02` §9 / `docs/03` §11 逐字）：**一局只弹一次** */
  var EXPIRED_TEXT = "训练跨度已走完，只能平仓；点「结束并结算」出结果";
  /* 1× 每根 500 ms；2×/4× 减半再减半（docs/02 §7.4 的 `1 2 4 速度`） */
  var PLAY_BASE_MS = 500;
  /* 滚轮连发时合并成一条命令：12 档/秒以内只发两次（不刷内核） */
  var WHEEL_FLUSH_MS = 120;

  /* 到期拦截的一次性提示（票 09）：`count` 就是「弹了几次」——
     `docs/02` §4「再点买/开空弹一次原因（不弹第二次）」；开新局时归零。 */
  var expiryNotice = { count: 0, text: "", lastPhase: "", lastGame: null };

  var loop = { running: false, timer: 0, nextAt: 0, inflight: null,
               want: false, wantAt: 0 };
  var wheel = { pending: 0, timer: 0 };
  /* 8 个周期的键（`docs/04` §4 的顺序；`data-id="chart.period.<key>"` 的后缀） */
  var PERIODS = ["5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M"];
  var SLOTS = ["main", "sub"];
  var SLOT_LABEL = { main: "主图", sub: "副图" };

  var menuOpen = false;
  var catalogKey = "";
  var itemHandlers = Object.create(null);      // 已注册的菜单项（重建 DOM 时不重复注册）
  var paramSig = "";

  function $(sel) { return document.querySelector(sel); }
  function byId(id) { return document.querySelector('[data-id="' + id + '"]'); }
  function setText(sel, text) {
    var el = $(sel);
    if (el) el.textContent = text;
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
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  /* ── 状态条（docs/02 §4 顶部 + §6 的 data-test）─────────────────────── */

  /* 价格的显示串（票 08 顺带 / 票 05 的 UI 侧遗留）：内核在 `session.bar.text` 里按
     `core/format.py` 算好了（≥1 元两位、<1 元三位），界面照印、不再 `toFixed(2)`。
     老快照没有 `text` 时退回两位 —— 只读显示，不动任何数。 */
  function priceText(bar, key) {
    var text = (bar && bar.text) || {};
    // 老快照没有 `text`：退回界面唯一那份价格格式器（`JJS.priceText`，口径同 `core/format.py`）
    return text[key] || JJS.priceText(bar ? bar[key] : null);
  }

  /* 账户盈亏（票 08 / release-1.0）：总资产 − **本局初始资金**（`account.initial_cash`，
     开局抓一次、局中改设置不漂）。式子与结算页第 4 项「帐户盈亏」同一条
     （`equity − initial_cash`）；界面只做减法与排版，数据全来自快照。
     格式：`+1,234.56（+1.23%）`；零是 `0.00（+0.00%）`（不是空白、不是横杠）。 */
  function accountPnl(account) {
    var initial = Number(account && account.initial_cash);
    var equity = Number(account && account.equity);
    if (!isFinite(initial) || !isFinite(equity)) return null;
    return { amount: equity - initial, pct: initial ? (equity - initial) / initial * 100 : 0 };
  }

  function signedAmount(v) {
    var text = Math.abs(v).toLocaleString("zh-CN", {
      minimumFractionDigits: 2, maximumFractionDigits: 2
    });
    return (v > 0 ? "+" : v < 0 ? "-" : "") + text;
  }

  function signedPctText(v) {
    return (v < 0 ? "-" : "+") + Math.abs(v).toFixed(2) + "%";
  }

  function renderAccountPnl(account) {
    var node = document.querySelector('[data-test="status.account_pnl"]');
    if (!node) return;
    var got = accountPnl(account);
    if (!got) return;
    /* 显示到分：|x| < 0.005 一律当 0（不显示 `-0.00`），符号与颜色也按 0 走 */
    var amount = Math.abs(got.amount) < 0.005 ? 0 : got.amount;
    var pct = Math.abs(got.pct) < 0.005 ? 0 : got.pct;
    var text = signedAmount(amount) + "（" + signedPctText(pct) + "）";
    if (node.textContent !== text) node.textContent = text;
    tint(node, amount);
  }

  function renderStatus(snapshot) {
    var s = (snapshot && snapshot.session) || {};
    var bar = s.bar || {};
    var hasBar = !!bar && Number(bar.close) !== 0;

    setText('[data-test="session.symbol_label"]', s.symbol_label || "—");
    setText('[data-test="status.price"]', hasBar ? priceText(bar, "close") : "—");
    setText('[data-test="status.change"]', hasBar ? signed(bar.change) : "—");
    setText('[data-test="status.change_pct"]', hasBar ? pct(bar.change_pct) : "—");
    setText('[data-test="status.open"]', hasBar ? priceText(bar, "open") : "—");
    setText('[data-test="status.high"]', hasBar ? priceText(bar, "high") : "—");
    setText('[data-test="status.low"]', hasBar ? priceText(bar, "low") : "—");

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

    /* 票 08：右上角「账户盈亏」—— 空仓 / 零成交也是 `0.00（+0.00%）`，不是空白 */
    renderAccountPnl(snapshot && snapshot.account);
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
    var finished = !!session.finished || String((snapshot && snapshot.phase) || "") === "reviewing";
    setText('[data-test="replay.play_label"]', playing ? "暂停" : "播放");
    var button = byId("replay.play");
    if (button) {
      /* 两态在 DOM 上可读：`data-state` 给门/自动化，`aria-pressed` 给读屏 */
      button.setAttribute("data-state", playing ? "playing" : "paused");
      button.setAttribute("aria-pressed", String(playing));
      button.classList.toggle("on", playing);
      /* 到期与已结算复盘都停推演并写清原因（docs/02 §9、docs/04 §3） */
      button.disabled = expired || finished;
      button.title = finished ? "复盘回看只读，不能推演"
        : expired ? "已到期 · 只可平仓"
        : playing ? "暂停（A）" : "播放（A）· 每根按当前速度自动推进";
    }
    var next = byId("replay.next");
    if (next) {
      next.disabled = expired || finished;
      if (finished) next.title = "复盘回看只读，不能推演";
      else if (expired) next.title = "已到期 · 只可平仓";
      else next.removeAttribute("title");
    }
    ["replay.speed.1", "replay.speed.2", "replay.speed.4"].forEach(function (id) {
      var b = byId(id);
      if (b) b.disabled = finished;
    });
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

  /* 票 07：分钟缺口提示（`chart.minute_note`）。**只在分钟周期上屏** —— 缺口说的是
     「这票的分钟数据不够这一局的窗口」，日/周/月不看分钟数据，切回去就该收起。
     文案原样印（内核给的句子，界面不改写、不加标点）；`null` = 没有缺口。 */
  var MINUTE_PERIODS = ["5m", "15m", "30m", "60m", "120m"];

  function renderMinuteNote(chart) {
    var el = document.querySelector('[data-test="chart.minute_note"]');
    if (!el) return;
    var note = (chart && chart.minute_note) || "";
    var minute = MINUTE_PERIODS.indexOf(String((chart && chart.period) || "")) >= 0;
    var show = minute && !!note;
    /* 4 Hz 每帧都走这里：值没变就不碰 DOM（首页/日线下它一直是空的） */
    var text = show ? note : "";
    if (el.textContent !== text) el.textContent = text;
    if (el.hidden !== !show) el.hidden = !show;
  }

  function renderChart(snapshot) {
    var chart = (snapshot && snapshot.chart) || {};
    var bars = chart.bars || [];
    renderMinuteNote(chart);
    var placeholder = document.getElementById("chart-placeholder");
    if (placeholder) {
      var empty = !bars.length;
      placeholder.hidden = !empty;
      var inner = placeholder.querySelector(".ph-inner");
      /* 占位文案只有一句（docs/03 §11「实战空态」）：HTML 初值同句，
         不再备份/还原「原文案」——那句里原本印着内部票号（评审 N4） */
      if (inner) inner.textContent = EMPTY_TEXT;
    }
    if (!JJS.chart || !JJS.chart.render) return;
    if (!bars.length) {
      JJS.chart.reset();
      return;
    }
    if (JJS.chart.renderSnapshot) {
      JJS.chart.renderSnapshot(snapshot);        // 周期/指标/隐藏日期一次递进去（唯一调用点）
      return;
    }
    JJS.chart.render(bars, {
      hideDate: (snapshot.session || {}).hide_date !== false,
      visible: chart.zoom && chart.zoom.visible,
      period: chart.period,
      lines: (chart.indicators && chart.indicators.lines) || [],
      /* 票 13：右键层的结果也从快照来（标注 / 尺子 / 止损 / 大盘对照 / 线宽） */
      annotations: chart.annotations || [],
      ruler: chart.ruler || null,
      stop: (snapshot.account || {}).stop_price,
      overlay: chart.overlay || null,
      lineWidth: (JJS.menu && JJS.menu.chartLineWidth) ? JJS.menu.chartLineWidth() : 1
    });
  }

  /* ── 周期与指标工具条（08）：点击 → 命令；渲染 → 按快照 ───────────────── */

  function indicatorsOf(snapshot) {
    return (snapshot && snapshot.chart && snapshot.chart.indicators) || {};
  }

  function renderToolbar(snapshot) {
    var ind = indicatorsOf(snapshot);
    var main = ind.main || "MA";
    var sub = ind.sub || "MACD";
    setText('[data-test="chart.indicator.main"]', main);
    setText('[data-test="chart.indicator.sub"]', sub);
    setText('[data-test="chart.indicator.main_label"]', main);
    setText('[data-test="chart.indicator.sub_label"]', sub);
    var toggle = byId("chart.indicator.menu");
    if (toggle) toggle.setAttribute("aria-expanded", String(menuOpen));
    SLOTS.forEach(function (slot) {
      var chip = byId("chart.indicator." + slot);
      if (chip) chip.classList.toggle("on", menuOpen);
    });
    var items = document.querySelectorAll(".im-item");
    Array.prototype.forEach.call(items, function (el) {
      var slot = el.getAttribute("data-slot");
      el.classList.toggle("on", el.getAttribute("data-key") === ind[slot]);
    });
    if (menuOpen) renderParams(snapshot);
  }

  /* 29 个键的目录：跟着快照走（界面不写第二份清单）；DOM 只在目录变了时重建 */
  function buildMenu(snapshot) {
    var cat = indicatorsOf(snapshot).catalog;
    if (!cat) return;
    var key = JSON.stringify(cat);
    if (key === catalogKey) return;
    catalogKey = key;
    SLOTS.forEach(function (slot) {
      var host = document.querySelector('.im-items[data-slot="' + slot + '"]');
      if (!host) return;
      host.innerHTML = "";
      (cat[slot] || []).forEach(function (name) {
        var id = "chart.indicator." + slot + "." + name;
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "im-item";
        btn.setAttribute("data-id", id);
        btn.setAttribute("data-slot", slot);
        btn.setAttribute("data-key", name);
        btn.textContent = name;
        host.appendChild(btn);
        if (itemHandlers[id]) return;
        itemHandlers[id] = true;
        /* 选完**不收起**菜单：参数框就在下面，改完即时生效（`docs/02` §7.3 的「指标参数」） */
        JJS.on(id, function () {
          send("chart.indicator", { slot: slot, key: name });
        });
      });
    });
  }

  /* 参数编辑框：默认值/上下界都由内核的 `catalog.params` 给（`docs/04` §5 + v1 的 min/max） */
  function renderParams(snapshot) {
    var host = byId("chart.indicator.params");
    if (!host) return;
    var ind = indicatorsOf(snapshot);
    var catalog = ind.catalog || {};
    var specs = catalog.params || {};
    var groups = SLOTS.map(function (slot) {
      var key = ind[slot];
      if (!key) return "";
      var spec = specs[key] || {};
      var values = (ind.params || {})[key] || {};
      var names = Object.keys(spec);
      var inputs = names.map(function (name) {
        var bounds = spec[name] || {};
        var value = values[name] != null ? values[name] : bounds.default;
        return '<label class="im-param">' + esc(name) +
          '<input type="number" inputmode="numeric" data-slot="' + slot +
          '" data-key="' + esc(key) + '" data-name="' + esc(name) +
          '" min="' + Number(bounds.min) + '" max="' + Number(bounds.max) +
          '" step="1" value="' + esc(String(value)) + '" title="' +
          esc(SLOT_LABEL[slot] + " " + key + " 的 " + name) + '"></label>';
      }).join("");
      return '<div class="im-group" data-slot="' + slot + '"><span>' + esc(key) +
        "</span>" + (inputs || '<span class="im-empty">无参数</span>') + "</div>";
    }).join("");
    if (groups === paramSig) return;
    paramSig = groups;
    host.innerHTML = groups;
  }

  function setMenu(open) {
    menuOpen = !!open;
    var panel = byId("chart.indicator.panel");
    if (panel) panel.hidden = !menuOpen;
    if (menuOpen) {
      var ov = byId("chart.overlay.panel");
      if (ov) ov.hidden = true;
      var ovBtn = byId("chart.overlay.menu");
      if (ovBtn) ovBtn.setAttribute("aria-expanded", "false");
    }
    var toggle = byId("chart.indicator.menu");
    if (toggle) toggle.setAttribute("aria-expanded", String(menuOpen));
    SLOTS.forEach(function (slot) {
      var chip = byId("chart.indicator." + slot);
      if (chip) chip.classList.toggle("on", menuOpen);
    });
    if (menuOpen && JJS.state && JJS.state.snap) {
      buildMenu(JJS.state.snap);
      renderParams(JJS.state.snap);
    }
  }

  /* ── 到期拦截（票 09，`docs/04` §3 / `docs/02` §4）────────────────────
     到期**只拦新开仓**：点「买 R」/「开空 X」时界面拦下来、说一次原因，平仓照常走。
     内核仍是判据（`trading.validate_order` 会抛 `EXPIRED`），所以这里还会**静默**发一条
     `order.open`（`quiet`）：一是让「这一下真的被内核拒过」留在 `state.sent` 里，
     二是票 07 的下单框接上后，原因会照它自己的方式写在框里（不重复弹提示）。 */

  function sessionNow() {
    return (JJS.state && JJS.state.snap && JJS.state.snap.session) || {};
  }

  function expiredNow() {
    return !!sessionNow().expired;
  }

  function openingSideOf(id) {
    if (id === "order.buy") return "buy";
    if (id === "order.short") return "short";
    return "";
  }

  function resetExpiryNotice() {
    expiryNotice.count = 0;
    expiryNotice.text = "";
  }

  /* 一局只说一次；返真表示「这一次是新弹的」 */
  function noteExpiredOnce() {
    if (expiryNotice.count) return false;
    expiryNotice.count = 1;
    expiryNotice.text = EXPIRED_TEXT;
    if (JJS.toast) JJS.toast(EXPIRED_TEXT);
    return true;
  }

  /* 拦一次开仓：返真 = 已经处理（调用方要 stopPropagation，别让 app.js 再发一条） */
  function guardOpeningWhileExpired(id) {
    var side = openingSideOf(id);
    if (!side || !expiredNow()) return false;
    noteExpiredOnce();
    send("order.open", { side: side }, { quiet: true });
    return true;
  }

  /* 新开一局 → 提示计数归零。判据用内核给的 `session.game_id`（每 `open()` +1）：
     不能只看 `phase`（`abandon` 与下一次开局之间可能短到界面没看到 idle），
     也不能看 `index`（开局的 8 条命令可能在一次轮询之内跑完，界面直接看到 index=3）。
     「继续训练」不换 `game_id` → 不重置（一局里只弹一次）。 */
  function syncExpiryNotice(snapshot) {
    var phase = (snapshot && snapshot.phase) || "idle";
    var session = (snapshot && snapshot.session) || {};
    var game = session.game_id == null ? null : String(session.game_id);
    var restarted = phase === "training" && (
      expiryNotice.lastPhase !== "training"
      || (game !== null && game !== expiryNotice.lastGame));
    if (restarted) resetExpiryNotice();
    expiryNotice.lastPhase = phase;
    if (game !== null) expiryNotice.lastGame = game;
  }

  function installExpiryGuard() {
    /* 捕获阶段先看一眼：app.js 的点击分发在冒泡阶段，这里 stopPropagation 就不会重复发 */
    document.addEventListener("click", function (ev) {
      var el = ev.target && ev.target.closest ? ev.target.closest("[data-id]") : null;
      if (!el || el.disabled) return;
      if (!guardOpeningWhileExpired(el.getAttribute("data-id"))) return;
      ev.preventDefault();
      ev.stopPropagation();
    }, true);
    /* 键位（B / X）走的是 app.js 的 keydown 分发，不是点击：同样在捕获阶段拦 */
    document.addEventListener("keydown", function (ev) {
      var key = String(ev.key || "").toLowerCase();
      var id = key === "b" ? "order.buy" : key === "x" ? "order.short" : "";
      if (!id) return;
      var el = byId(id);
      if (el && el.disabled) return;
      if (!guardOpeningWhileExpired(id)) return;
      ev.preventDefault();
      ev.stopPropagation();
    }, true);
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
    syncExpiryNotice(snapshot);
    renderStatus(snapshot);
    renderChart(snapshot);
    buildMenu(snapshot);
    renderToolbar(snapshot);
    renderDialogs(snapshot);
    renderZoomControls(snapshot);
    syncPlayback(snapshot);
  }

  function send(cmd, args, opts) {
    if (JJS.send) return JJS.send(cmd, args || {}, opts);
    return Promise.resolve({ ok: false });
  }

  /* 参数框：改完（回车/失焦）立刻发命令 —— 参数即时生效（票面判据 3） */
  function installParamEditor() {
    var host = byId("chart.indicator.params");
    if (!host) return;
    var commit = function (ev) {
      var el = ev.target;
      if (!el || !el.getAttribute || !el.getAttribute("data-name")) return;
      var value = Number(el.value);
      if (!isFinite(value)) { el.value = el.getAttribute("value"); return; }
      var params = {};
      params[el.getAttribute("data-name")] = Math.round(value);
      send("chart.indicator", {
        slot: el.getAttribute("data-slot"),
        key: el.getAttribute("data-key"),
        params: params
      });
    };
    host.addEventListener("change", commit);
    host.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") { ev.preventDefault(); commit(ev); }
    });
  }

  /* 点空白/点别处收起菜单；ESC 也收起（捕获阶段，先于 app.js 的 Esc→返回） */
  function installMenuDismiss() {
    document.addEventListener("click", function (ev) {
      if (!menuOpen) return;
      var el = ev.target;
      /* 点在这三处都不收：指标菜单自己、工具条上的指标 chip、以及**图表右键菜单**。
         第三条是「右键 → 指标参数」的必经之路：菜单项处理完会把参数面板打开，
         而那次点击还会冒泡到这里，若照收就变成「刚开就关」（2026-11-21 实测如此）。 */
      if (el && el.closest && (el.closest(".ind-menu")
        || el.closest('[data-id^="chart.indicator."]')
        || el.closest('[data-id="chart.menu"]'))) return;
      setMenu(false);
    });
    document.addEventListener("keydown", function (ev) {
      if (!menuOpen || ev.key !== "Escape") return;
      ev.preventDefault();
      ev.stopPropagation();
      setMenu(false);
    }, true);
  }

  function install() {
    if (JJS.afterRender) {
      var previous = JJS.afterRender;
      JJS.afterRender = function (snapshot) { previous(snapshot); afterRender(snapshot); };
    } else {
      JJS.afterRender = afterRender;
    }
    if (!JJS.on) return;

    /* `nav.back` 已在 app.js::goBack() 按发起屏分流（training 实战屏才发命令询问结束，避免设置页返回误触发） */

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

    /* 8 个周期（08）：点了就发命令，亮哪一个由快照的 `chart.period` 决定（app.js 画） */
    PERIODS.forEach(function (period) {
      JJS.on("chart.period." + period, function () {
        send("chart.period", { period: period });
      });
    });

    /* 指标（08）：`指标 ▾` 与两个 chip 都是开合同一个菜单；菜单项在 buildMenu 里逐个注册 */
    JJS.on("chart.indicator.menu", function () { setMenu(!menuOpen); });
    JJS.on("chart.indicator.main", function () { setMenu(!menuOpen); });
    JJS.on("chart.indicator.sub", function () { setMenu(!menuOpen); });

    /* `JJS.menu.confirm(opts)` 是 menu.js 留给「04/09 的二次确认」的入口，这里接上 */
    if (JJS.menu) JJS.menu.confirm = showConfirm;

    installParamEditor();
    installMenuDismiss();
    installExpiryGuard();
  }

  JJS.screens = JJS.screens || {};
  /* 右键「指标参数」的入口（`adr/0002` 的入口三层）：
     `menu.js` 按约定调 `JJS.chart.paramsPanel()`（`docs/03` §7.3 的 8 项之一），
     但面板在实战屏（`chart.indicator.panel` 与 `renderParams`），chart.js 只管画。
     两边的约定就接在这里：不新增 UI，只把已有的菜单打开。 */
  JJS.chart = JJS.chart || {};
  JJS.chart.paramsPanel = function () { setMenu(true); };
  JJS.screens.live = {
    render: afterRender,
    renderStatus: renderStatus,
    renderChart: renderChart,
    renderToolbar: renderToolbar,
    setMenu: setMenu,
    mount: function (snapshot) { afterRender(snapshot); },
    /* 门/别的票要读的两样（快照里没有的界面状态）：
       - `expiryNotice()`：到期原因弹了几次（`docs/02` §4 的「只弹一次」）；
       - `EXPIRED_TEXT`：那条文案的唯一一份（别在别处再抄一个串）。 */
    expiryNotice: function () {
      return { count: expiryNotice.count, text: expiryNotice.text };
    },
    expiredText: EXPIRED_TEXT,
    keys: function () { /* 键位表在 app.js（12 键），本屏不额外加；Esc 只用来收菜单 */ }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();

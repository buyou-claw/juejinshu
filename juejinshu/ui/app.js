/* ============================================================================
   掘金鼠双盲测试 · 界面壳（routes / poll / command / theme / states / keys）

   界面只有一份（adr/0006）：本文件负责四屏切换、快照轮询、命令发送、提示、
   主题与 token、四态、键位表。各屏的具体渲染归各票（chart.js / screens.*.js /
   menu.js），它们通过 JJS.on(data-id, fn) 注册行为，不改本文件。

   契约：docs/03 §4（HTTP）、§6（data-id / data-test）、§7（快照）、§11（四态与文案）。
   界面不读文件、不算口径：一切经 /api/snapshot 与 /api/command（docs/03 §1）。
   ========================================================================== */
(function () {
  "use strict";

  var JJS = (window.JJS = window.JJS || {});

  var API = { snapshot: "/api/snapshot", command: "/api/command" };

  /* 12 键（docs/02 §7.4 / §6「12 键表」）。按钮上印的键位来自这里。 */
  var KEYMAP = [
    { key: "b", id: "order.buy", label: "买" },
    { key: "m", id: "order.sell", label: "卖" },
    { key: "x", id: "order.short", label: "开空" },
    { key: "c", id: "order.cover", label: "平空" },
    { key: "h", id: "order.hold", label: "持有" },
    { key: "n", id: "replay.next", label: "下一根" },
    { key: "a", id: "replay.play", label: "播放" },
    { key: "1", id: "replay.speed.1", label: "1×" },
    { key: "2", id: "replay.speed.2", label: "2×" },
    { key: "4", id: "replay.speed.4", label: "4×" },
    { key: "Enter", id: "session.finish", label: "结束并结算" },
    { key: "Escape", id: "nav.back", label: "回主界面" }
  ];

  /* 文档 §7.4 还有 4 条，不在「12 键」表内（本票只登记，不实现）：空格下一根、
     ←/→ 平移、Ctrl+S 存档。 */
  var KEYMAP_EXTRA = [
    { key: " ", id: "replay.next", label: "下一根（空格）" },
    { key: "ArrowLeft", id: "chart.pan.left", label: "平移（←）" },
    { key: "ArrowRight", id: "chart.pan.right", label: "平移（→）" },
    { key: "s+ctrl", id: "archive.save", label: "存档（Ctrl+S）" }
  ];

  var LS = { theme: "jjs.theme", tokens: "jjs.tokens", showPnlPct: "jjs.show_pnl_pct" };
  var COLOR_KEYS = ["bg", "panel", "fg", "accent", "up", "down", "line", "muted"];
  var TOKEN_KEYS = COLOR_KEYS.concat(["radius", "fontScale"]);
  var POLL_MS = { idle: 250, playing: 100 }; // 静止 4 Hz / 播放 10 Hz（docs/03 §4）
  var SCREENS = ["home", "live", "settle", "settings"];
  var FONT_SCALES = [
    { v: 0.9, label: "小" },
    { v: 1.0, label: "中" },
    { v: 1.15, label: "大" }
  ];

  var state = {
    snap: null,
    screen: "home",
    phase: "idle",
    pinned: null,
    theme: "day",
    localTheme: null,
    /* token 两套各自一份（docs/02 §10：日间与夜间各存一套 radius/fontScale）。
       只有「与默认值不同」的键才写进 inline style，否则切主题会被 inline 值挡住。 */
    tokens: { day: {}, night: {} },
    tokensFromUser: false, // 用户调过色就不再让内核默认值覆盖
    kernelTokensKey: "",
    /* 设置「显示浮盈比例」（票 08）：界面偏好，只决定那一行要不要括号里的百分比。
       内核照算 `account.float_pnl_pct`（关掉不动计算，`docs/02` §6 的口径是「下一局」，
       这一项连下一局都不影响，纯显示）。默认开；持久化在 localStorage（与主题同一个落点）。 */
    showPnlPct: true,
    pushed: false,
    failures: 0,
    toastTimer: 0,
    /* 存档抽屉当前看的是哪一条（`nav.archive` 再点开时回到它） */
    archiveId: null,
    /* 内核提示条看过的序号：同一条只弹一次（`docs/03` §7 的 `ui.toast`） */
    toastSeq: 0,
    /* 成交反馈（04）：这一局已经认过账的成交序号、已经播过入场的那些、数量闪的定时器。
       `feedbackGame` 是「认账的是哪一局」——换局（含读档进来）第一帧只认账不播。 */
    feedbackGame: null,
    tradeSeqs: {},
    markerEntered: {},
    qtyFlashTimer: 0,
    /* 重绘闸：门/C 端在派发一次真实输入前后把它按住，别让 4 Hz 的整屏重绘
       在「读到坐标」和「按下」之间把目标挪走（评审 B2 实测过这个竞态：
       标记盒子被重画挪位，按下落在空处）。只影响渲染时机，不动数据。 */
    hold: 0,
    pendingSnap: null,
    start: {
      cash: 100000,
      spanMode: "313",
      custom: 400,
      short: false,
      hideDate: true,
      hideName: true,
      random: true
    },
    /* 最近发给内核的命令（只保留尾部）：界面排障与门断言「动作真的发出去了」用。 */
    sent: []
  };
  JJS.state = state;
  JJS.KEYMAP = KEYMAP;
  JJS.KEYMAP_EXTRA = KEYMAP_EXTRA;

  var navStack = [];
  var handlers = Object.create(null);
  var pollTimer = 0;

  /* ── 小工具 ──────────────────────────────────────────────────────────── */

  function $(sel, root) {
    return (root || document).querySelector(sel);
  }
  function $$(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }
  function byId(id) {
    return $('[data-id="' + id + '"]');
  }
  function setText(sel, text) {
    var el = typeof sel === "string" && sel.charAt(0) !== "[" && sel.charAt(0) !== "#"
      ? $(sel)
      : $(sel);
    if (el) el.textContent = text;
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function cssVar(name) {
    // token 落在 body 的主题块上（docs/02 §10 每套主题各存一份 radius/fontScale），
    // 所以读 body 才是用户真正看到的那一份。
    return getComputedStyle(document.body).getPropertyValue(name).trim();
  }
  function money(v) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return "¥" + n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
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

  /* 价格显示（票 20）：**界面侧对 `core/format.py` 的唯一镜像**（≥1 元两位、<1 元三位）。
     只在「值不来自内核」的地方用它（十字光标价、旧快照兜底、图表坐标轴/末价/止损标签）；
     内核给了 `text` / `price_text` 的一律照印（状态条、下单框、成交记录、结算行）——
     这样「价格显示只有一份口径」在 Python 侧与 UI 侧各只有一个出口，不再散落 `toFixed(2)`。
     金额（元）、涨跌、涨幅、比率不是「价格」，仍按两位 / 各自口径走 `money/signed/pct`。 */
  function priceText(v) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return n.toFixed(Math.abs(n) >= 1 ? 2 : 3);
  }
  JJS.priceText = priceText;

  /* ── 主题与 token（adr/0003：一份布局，两套颜色）────────────────────── */

  function applyThemeName(name, opts) {
    if (name !== "day" && name !== "night") return;
    state.theme = name;
    document.body.dataset.theme = name;
    var btn = byId("theme.toggle");
    if (btn) btn.textContent = name === "day" ? "夜间" : "日间";
    setText('[data-test="settings.theme"]', name === "day" ? "日间" : "夜间");
    if (!opts || opts.persist !== false) {
      state.localTheme = name; // 显式切过就记住，下一次轮询不再被内核默认值拽回去
      try { localStorage.setItem(LS.theme, name); } catch (e) { /* 隐私模式忽略 */ }
    }
    paintTokens(); // 换主题就换上那一套 token（各存一份）
  }

  function tokenVar(key) {
    if (key === "radius") return "--r-card";
    if (key === "fontScale") return "--fs";
    return "--" + key;
  }

  function tokenValue(key, v) {
    if (key === "radius") return Number(v) + "px";
    return String(v);
  }

  function tokenSet(themeName) {
    return state.tokens[themeName] || (state.tokens[themeName] = {});
  }

  /* 把当前主题这一套 token 刷到 body 上；没值的键撤掉，让 CSS 里的默认值接管。 */
  function paintTokens() {
    var root = document.body.style;
    var set = tokenSet(state.theme);
    TOKEN_KEYS.forEach(function (k) {
      var name = tokenVar(k);
      if (set[k] == null || set[k] === "") root.removeProperty(name);
      else root.setProperty(name, tokenValue(k, set[k]));
    });
    syncTweaks();
  }

  function applyTokenSet(themeName, tokens, opts) {
    if (!tokens || typeof tokens !== "object") return;
    var target = tokenSet(themeName);
    TOKEN_KEYS.forEach(function (k) {
      if (tokens[k] != null && tokens[k] !== "") target[k] = tokens[k];
    });
    if (themeName === state.theme) paintTokens();
    if (!opts || opts.persist !== false) {
      try { localStorage.setItem(LS.tokens, JSON.stringify(state.tokens)); } catch (e) {}
    }
  }

  /* 调色改动只作用于当前主题（另一套保持自己那份，切换时各用各的） */
  function applyTokens(tokens, opts) {
    state.tokensFromUser = true;
    var targetTheme = state.theme;
    applyTokenSet(targetTheme, tokens, opts);
    dirtyThemes[targetTheme] = true;
    schedulePushTheme();   // 先把颜色给用户，再异步写回内核（拖动取色器时不卡）
  }

  /* 统一串行主题写队列（ADR-0032）：
     `theme.set` / `theme.toggle` / `theme.reset` 全部走同一条 Promise 链按序落盘，
     避免 180ms 防抖窗口内切主题或重置时丢调色、复活旧色或把激活主题翻回旧主题。 */
  var pushTimer = 0;
  var dirtyThemes = {};           /* { day?: true, night?: true } 待落盘的调色集 */
  var themeGen = 0;               /* reset 时自增，丢弃尚未发送的旧代调色 */
  var themeOpsInFlight = 0;       /* 在途串行主题写计数：在途期间禁止 syncTheme 抢发 theme.set */
  var themeQueue = Promise.resolve();

  function enqueueThemeOp(fn) {
    themeOpsInFlight += 1;
    function run() {
      return Promise.resolve().then(fn).then(
        function (v) { themeOpsInFlight = Math.max(0, themeOpsInFlight - 1); return v; },
        function (e) { themeOpsInFlight = Math.max(0, themeOpsInFlight - 1); throw e; }
      );
    }
    themeQueue = themeQueue.then(run, run);
    return themeQueue;
  }

  function schedulePushTheme() {
    clearTimeout(pushTimer);
    pushTimer = setTimeout(function () { pushTheme(); }, 180);
  }

  function pushTheme(opts) {
    clearTimeout(pushTimer);
    pushTimer = 0;
    var preserveActive = !!(opts && opts.preserveActive);
    var gen = themeGen;
    var names = Object.keys(dirtyThemes).filter(function (k) { return dirtyThemes[k]; });
    if (!names.length) {
      var curTokens = tokenSet(state.theme);
      if (Object.keys(curTokens).length) names = [state.theme];
    }
    if (!names.length) return;
    names.forEach(function (tName) {
      delete dirtyThemes[tName];
      var snapshotTokens = Object.assign({}, tokenSet(tName));
      if (!Object.keys(snapshotTokens).length) return;
      var activate = !preserveActive && tName === state.theme;
      enqueueThemeOp(function () {
        if (gen !== themeGen) return null;
        return send("theme.set", { theme: tName, tokens: snapshotTokens, activate: activate }, { quiet: true });
      });
    });
  }
  JJS.pushTheme = pushTheme;

  function toggleTheme() {
    /* 先把切之前那套主题尚未落盘的防抖调色以 activate:false 刷进串行队列，再排 toggle */
    if (pushTimer || Object.keys(dirtyThemes).length) {
      pushTheme({ preserveActive: true });
    }
    var next = state.theme === "day" ? "night" : "day";
    state.localTheme = next;
    state.pushed = true; // 已由显式切换接管同步，禁止首帧兜底在途抢发 theme.set
    applyThemeName(next); // 界面层先记住（内核写失败也不丢）
    syncTweaks();
    enqueueThemeOp(function () {
      return send("theme.toggle", {}, { quiet: true });
    });
  }

  function cycleFontScale() {
    var current = parseFloat(cssVar("--fs")) || 1;
    var idx = 0;
    FONT_SCALES.forEach(function (s, i) {
      if (Math.abs(s.v - current) < 0.001) idx = i;
    });
    var next = FONT_SCALES[(idx + 1) % FONT_SCALES.length];
    applyTokens({ fontScale: next.v });
    setText('[data-test="settings.font_scale"]', next.label);
    pushTheme();
  }

  function resetTokens() {
    clearTimeout(pushTimer);
    pushTimer = 0;
    dirtyThemes = {};
    themeGen += 1;
    var activeTheme = state.theme;
    state.tokens = { day: {}, night: {} };
    state.tokensFromUser = false;
    state.kernelTokensKey = "";
    paintTokens();
    try { localStorage.removeItem(LS.tokens); } catch (e) {}
    setText('[data-test="settings.font_scale"]', "中");
    enqueueThemeOp(function () {
      return send("theme.reset", {}, { quiet: true }).then(function (res) {
        if (activeTheme !== "day") {
          return send("theme.set", { theme: activeTheme, activate: true }, { quiet: true });
        }
        return res;
      });
    });
    toast("已恢复默认颜色");
  }

  function openTweaks(open) {
    var panel = $("#tw-panel");
    if (!panel) return;
    panel.hidden = !open;
    if (open) syncTweaks();
  }

  function toHex(value) {
    if (!value) return "#000000";
    if (value.charAt(0) === "#") return value;
    var m = value.match(/rgba?\(([^)]+)\)/);
    if (!m) return "#000000";
    var parts = m[1].split(",").map(function (x) { return parseInt(x, 10); });
    return (
      "#" +
      parts
        .slice(0, 3)
        .map(function (v) { return v.toString(16).padStart(2, "0"); })
        .join("")
    );
  }

  function syncTweaks() {
    COLOR_KEYS.forEach(function (k) {
      var input = byId("theme.color." + k);
      if (input) input.value = toHex(cssVar("--" + k));
    });
    var radius = byId("theme.radius");
    if (radius) {
      radius.value = String(Math.round(parseFloat(cssVar("--r-card")) || 14));
      setText('[data-test="theme.radius"]', radius.value);
    }
    var fs = byId("theme.fontScale");
    if (fs) {
      var v = parseFloat(cssVar("--fs")) || 1;
      fs.value = String(v);
      setText('[data-test="theme.fontScale"]', v.toFixed(2));
    }
  }

  /* ── 屏幕路由（四屏 + phase）────────────────────────────────────────── */

  function screenForPhase(phase) {
    if (phase === "training") return "live";
    if (phase === "reviewing") return "settle";
    return "home";
  }

  function setScreen(name, opts) {
    if (SCREENS.indexOf(name) < 0) return;
    var pin = !opts || opts.pin !== false;
    var switched = state.screen !== name;
    if (switched && pin) navStack.push(state.screen);
    state.screen = name;
    document.body.dataset.screen = name;
    $$(".screen").forEach(function (el) {
      el.hidden = el.getAttribute("data-screen") !== name;
    });
    if (pin) state.pinned = name;
    /* 换屏从顶上开始（docs/02 §2.1）：实战屏能滚之后，上一屏的滚动位置会被带过来，
       看起来像「跳一下」，也会把图表顶端藏在状态条后面。只有换屏才复位 —— 同一屏
       上的重绘（4 Hz 轮询会走到这里）不许把用户滚到的位置弹回去。 */
    if (switched) {
      var node = $('.screen[data-screen="' + name + '"]');
      if (node) node.scrollTop = 0;
    }
    /* 票 06：切到实战屏时操作条的态要跟上。静止帧会短路 `renderLive`（快照文本没变），
       而从结算屏「回看 K 线」进来恰恰是「快照没变、屏幕变了」——这条单独刷一次。 */
    if (name === "live") {
      renderActionBar(state.snap);
      if (JJS.draw && JJS.draw.syncRail) JJS.draw.syncRail();
    }
    layoutState();
  }

  function goBack() {
    if (state.screen === "live" && state.phase === "training") {
      send("nav.back", {});
      return;
    }
    var prev = navStack.pop();
    var target = prev || screenForPhase(state.phase);
    if (target === state.screen) target = screenForPhase(state.phase);
    if (target === "live" && state.phase === "idle") target = "home";
    setScreen(target, { pin: false });
    state.pinned = target === screenForPhase(state.phase) ? null : target;
  }

  /* 路由与绘制的分界（评审 B1/S2）：`state.pinned` 是界面自己的开关，**快照文本相同不代表
     「没人动过界面」**。短路只许跳过 `render*`，这一句两条路（短路 / 完整重绘）都得走 ——
     2026-11-28 真门 22 步红就是只修了一半的那次：短路那条补了路由，状态层没补。
     守卫「只在真的不同步时才动」是票 04 的静止判据（`test_ui_idle_redraw`）要的形状：
     静止帧上这里只做一次读 + 一次比较，不写 DOM、不重排。 */
  function syncPinnedRoute() {
    if (state.pinned) return;
    var phaseScreen = screenForPhase(state.phase);
    if (document.body.dataset.screen !== phaseScreen) setScreen(phaseScreen, { pin: false });
  }

  /* 「上一拍轮询失败过，状态层要收回来」（评审 B1）。置 true 的时机只有一个：轮询从失败
     恢复的那一拍（`poll()` 里 `state.failures` 归零处）。为什么不用「每帧都 `layoutState()`」：
     它会写 `hidden`（哪怕值没变，Chrome 也记一次样式重算），实测静止 1 s 的
     `RecalcStyleCount` 从 0 变成 3 —— 正好顶红票 04 的静止判据。所以只在**恢复的那一拍**
     刷一次，静止帧上一个 DOM 都不碰。 */
  var stateLayerDirty = false;

  /* ── 四态（docs/03 §11 / docs/02 §8）────────────────────────────────── */

  function showState(kind, opts) {
    var o = opts || {};
    var layer = $("#state-layer");
    if (!layer) return;
    var slotName = o.slot || (state.screen === "home" ? "archive" : state.screen);
    var slot = $('.state-slot[data-slot="' + slotName + '"]') || $('.state-slot[data-slot="' + state.screen + '"]');
    if (!slot) {
      layer.hidden = true;
      return;
    }
    if (layer.parentNode !== slot) slot.appendChild(layer);
    layer.hidden = kind === "none";
    [["loading", "#state-loading-text", o.text], ["empty", "#state-empty", o.text]].forEach(function (pair) {
      var node = byId("state." + pair[0]);
      if (!node) return;
      node.hidden = kind !== pair[0];
      if (kind === pair[0] && pair[2]) setText(pair[1], pair[2]);
    });
    var err = byId("state.error");
    if (err) {
      err.hidden = kind !== "error";
      if (kind === "error") {
        setText("#state-error-title", o.title || "找不到行情资源库");
        setText("#state-error-hint", o.hint || "设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁");
      }
    }
  }

  function layoutState() {
    var snap = state.snap;
    if (!snap) {
      showState("loading", { slot: state.screen === "home" ? "home" : state.screen, text: "存档加载中…" });
      return;
    }
    /* 没有行情数据**不是错误态**（`tablet-p3b` 票 05、docs/02 §8）：首页照常渲染，
       原因只写在「开始训练」下面那一行（`renderStartGate`）。所以这里不再把
       `data.error` 摆成错误块 —— 那一层 + `state.error.retry` 留给「连不上内核」
       （轮询失败，见 `poll()` 的 catch）与将来别的真错误。 */
    if (state.screen === "home") {
      var archives = (snap.home && snap.home.archives) || [];
      if (!archives.length) {
        showState("empty", { slot: "archive", text: "还没有训练记录，开始第一局" });
        return;
      }
    }
    if (state.screen === "settle") {
      var rows = (snap.settlement && snap.settlement.markers) || [];
      if (!rows.length) {
        showState("empty", { slot: "settle", text: "无成交（0 笔）" });
        return;
      }
    }
    showState("none");
  }

  function toast(text) {
    var el = byId("app.toast");
    if (!el) return;
    setText('[data-test="toast.text"]', text);
    el.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { el.hidden = true; }, 6000);
  }

  /* ── 渲染：首页 ─────────────────────────────────────────────────────── */

  function renderHome(snap) {
    var stats = snap && snap.home && snap.home.stats;
    if (!stats) {
      setText('[data-test="home.stat.sessions"]', "—");
      setText('[data-test="home.stat.winrate"]', "—");
      setText('[data-test="home.stat.return"]', "—");
      setText('[data-test="home.stat.drawdown"]', "—");
    } else {
      setText('[data-test="home.stat.sessions"]', String(stats.sessions | 0) + " 局");
      setText('[data-test="home.stat.winrate"]', Number(stats.win_rate || 0).toFixed(1) + "%");
      setText('[data-test="home.stat.return"]', pct(stats.cum_return));
      var dd = Number(stats.max_drawdown || 0);
      setText('[data-test="home.stat.drawdown"]',
        dd === 0 ? "0.00%" : "-" + Math.abs(dd).toFixed(2) + "%");
    }
    renderDataSummary(snap);
    renderArchives(snap);
    renderStartGate(snap);
  }

  function renderDataSummary(snap) {
    // 首页数据条（03 号票）：真值来自快照 `data` 分区，探测中就是探测中，不编数。
    // 有数据时那句「资源库就绪 · …」是 `accept_v0` 第 1 步钉着的（别改），后面接 03 的真值。
    // **没数据时整条不摆**（`tablet-p3b` 票 05）：原来这里报「找不到行情资源库 + 设置
    // YF_RESOURCE_LIB」，平板上既看不懂、又和「开始训练」那一句重复 —— 同一件事只说一次。
    var data = (snap && snap.data) || {};
    var bar = $(".data-bar");
    var missing = data.ready === false;
    if (bar) bar.hidden = missing;
    if (missing) {
      setText('[data-test="data.summary"]', "—");
      return;
    }
    var text;
    if (!data.ready) {
      text = "资源库状态未知 · 正在重试";
    } else if (!data.symbols || !data.daily_start || !data.daily_end) {
      // 库在位、清单还没读完（后台探测线程 200~500 ms）→ 说「探测中」，别显示 0 只
      text = "资源库就绪 · 正在读取行情清单…";
    } else {
      text = "资源库就绪 · " + (data.symbols | 0) + " 只证券 · 日线 "
        + data.daily_start + " ~ " + data.daily_end;
    }
    setText('[data-test="data.summary"]', text);
    var dot = $(".data-bar .dot");
    if (dot) dot.classList.toggle("off", data.ready === false);
  }

  function renderStartGate(snap) {
    var btn = byId("train.start");
    if (!btn) return;
    var ready = !!(snap && snap.data && snap.data.ready);
    btn.disabled = !ready;
    /* 置灰原因写在页面上一行固定提示里（`tablet-p3b` 票 05）：那一行的文字就是唯一
       的文案源，`title` 也用它 —— 平板上手指看不到悬停提示，不能只有 title。 */
    var hint = $('[data-test="start.hint"]');
    if (!ready) {
      var text = hint ? String(hint.textContent || "").trim() : "";
      if (hint) hint.hidden = false;
      if (text) btn.title = text; else btn.removeAttribute("title");
    } else {
      if (hint) hint.hidden = true;
      btn.removeAttribute("title");
    }
  }

  function archiveRow(a) {
    var tpl = document.getElementById("tpl-archive-row");
    var row = tpl && tpl.content && tpl.content.firstElementChild
      ? tpl.content.firstElementChild.cloneNode(true)
      : document.createElement("button");
    row.className = "arch-row";
    row.setAttribute("data-id", "home.archive.row");
    row.setAttribute("data-archive-id", a.id);
    var ret = Number(a.return_pct);
    var cells = row.querySelectorAll("span");
    if (cells[0]) cells[0].textContent = whenText(a);
    if (cells[1]) {
      cells[1].textContent = pct(ret);
      cells[1].className = "ret num " + (ret >= 0 ? "up" : "down");
    }
    if (cells[2]) cells[2].textContent = Number(a.win_rate || 0).toFixed(1) + "%";
    return row;
  }

  function renderArchives(snap) {
    var list = $("#archive-list");
    if (!list) return;
    $$(".arch-row", list).forEach(function (el) { el.remove(); });
    var archives = (snap && snap.home && snap.home.archives) || [];
    archives.slice(0, 6).forEach(function (a) {
      list.appendChild(archiveRow(a));
    });
  }

  function whenText(a) {
    var span = a.span ? a.span + " 天" : "不限";
    return (a.time || "—") + " · " + span;
  }

  /* ── 存档详情抽屉（票 11：11 列 + 继续训练 / 删除 / 导出 / 导入）────── */

  function archiveList() {
    return (state.snap && state.snap.home && state.snap.home.archives) || [];
  }

  function pickedArchive(id) {
    var archives = archiveList();
    if (!archives.length) return null;
    var pick = archives.filter(function (a) { return a.id === id; })[0];
    return pick || archives[0];
  }

  function renderArchiveColumns(pick) {
    var head = $("#dd-columns-head");
    var body = $("#dd-columns-body");
    if (!head || !body) return;
    var columns = (pick && pick.columns) || [];
    if (!columns.length) {
      head.innerHTML = "";
      body.innerHTML = '<tr><td class="dim">—</td></tr>';
      return;
    }
    /* 列名是契约里定死的 11 个（docs/04 §7），值由内核逐格给好，界面只摆 */
    var names = ["存档编号", "训练日期", "起止K线", "天数", "初始资金", "结束资金",
                 "盈亏", "月收益率", "年收益率", "本次总收益", "当前状态"];
    head.innerHTML = "<tr>" + names.map(function (name) {
      return "<th>" + esc(name) + "</th>";
    }).join("") + "</tr>";
    body.innerHTML = "<tr>" + columns.map(function (value) {
      return "<td>" + esc(value == null ? "—" : value) + "</td>";
    }).join("") + "</tr>";
  }

  function setArchiveButtons(pick) {
    var resume = byId("archive.resume");
    var del = byId("archive.delete");
    var exp = byId("archive.export");
    var imp = byId("archive.import");
    var has = !!pick;
    if (del) {
      del.disabled = !has;
      if (has) del.removeAttribute("title");
    }
    if (exp) {
      exp.disabled = !has;
      if (has) exp.removeAttribute("title");
    }
    if (imp) imp.disabled = false;
    if (resume) {
      resume.disabled = !(has && pick.has_detail);
      if (has && !pick.has_detail) {
        resume.title = "这条存档没有明细（jyRec" + pick.number + ".json），只能看不能续";
      } else {
        resume.removeAttribute("title");
      }
    }
  }

  function renderArchiveHint(pick) {
    var hint = $("#dd-hint");
    if (!hint) return;
    if (!pick) {
      hint.textContent = "";
      return;
    }
    if (pick.masked) {
      hint.textContent = "训练中：日期已隐藏（回到主界面后显示真值）";
    } else if (!pick.has_detail) {
      hint.textContent = "只有索引没有明细：能看 11 列，不能继续训练";
    } else {
      hint.textContent = "";
    }
  }

  function openArchive(id) {
    var drawer = $("#archive-drawer");
    if (!drawer) return;
    renderArchives(state.snap);
    var pick = pickedArchive(id);
    var set = function (sel, v) { setText(sel, v == null ? "—" : String(v)); };
    if (pick) {
      state.archiveId = pick.id;
      set("#dd-time", pick.time);
      set("#dd-span", pick.span ? pick.span + " 个交易日" : "不限");
      set("#dd-return", pct(pick.return_pct));
      set("#dd-win", Number(pick.win_rate || 0).toFixed(1) + "%");
      set("#dd-symbol", pick.symbol || "双盲（未揭示）");
    } else {
      state.archiveId = null;
      set("#dd-time", "—");
      set("#dd-span", "—");
      set("#dd-return", "—");
      set("#dd-win", "—");
      set("#dd-symbol", "—");
    }
    renderArchiveColumns(pick);
    setArchiveButtons(pick);
    renderArchiveHint(pick);
    drawer.hidden = false;
  }

  /* 删除确认：内核把「问什么」放在 `dialogs.confirm`（kind=archive_delete / pack_delete）。
     `screens.live.js` 只认三选一，所以这里**在它之后**再把二元框摆正。 */
  var CONFIRM_KINDS = ["archive_delete", "pack_delete"];

  function renderArchiveConfirm(snap) {
    var confirm = snap && snap.dialogs && snap.dialogs.confirm;
    var dialog = byId("confirm.dialog");
    if (!dialog || !confirm || CONFIRM_KINDS.indexOf(confirm.kind) < 0) return;
    var title = document.getElementById("confirm-title");
    var text = document.getElementById("confirm-text");
    var generic = document.getElementById("confirm-generic");
    var three = document.getElementById("confirm-choices");
    if (title) title.textContent = confirm.title || "删除存档";
    if (text) text.textContent = confirm.text || "";
    if (generic) generic.hidden = false;
    if (three) three.hidden = true;
    dialog.hidden = false;
  }

  function archivePending() {
    var confirm = state.snap && state.snap.dialogs && state.snap.dialogs.confirm;
    return confirm && confirm.kind === "archive_delete" ? confirm : null;
  }

  function packPending() {
    var confirm = state.snap && state.snap.dialogs && state.snap.dialogs.confirm;
    return confirm && confirm.kind === "pack_delete" ? confirm : null;
  }

  function importArchiveFile(input) {
    var file = input && input.files && input.files[0];
    if (!file) return;
    var reader = new FileReader();
    reader.onload = function () {
      var raw = String(reader.result || "");
      send("archive.import", { b64: raw.split(",").pop(), name: file.name });
      input.value = "";
    };
    reader.onerror = function () { toast("读不了这个文件：" + file.name); };
    reader.readAsDataURL(file);
  }

  /* 内核推的提示（`ui.toast`：存档写完 / 导出到哪里 / 导入成功）——
     同一条按 `seq` 只弹一次，4 Hz 轮询不会刷屏。 */
  function renderKernelToast(snap) {
    var payload = snap && snap.ui && snap.ui.toast;
    if (!payload || !payload.text) return;
    var seq = Number(payload.seq || 0);
    if (seq && seq === state.toastSeq) return;
    state.toastSeq = seq;
    toast(payload.text);
  }

  /* ── 成交反馈（04）：标记 200 ms 入场 + 持仓数量闪一次 ─────────────────
     票面（`.scratch/tablet-ux-2026-12-03/issues/04-成交反馈.md`）：
     「标记 200 ms 入场（只做一次，不循环）；`prefers-reduced-motion` 下不动」
     「持仓数量闪一次（颜色变一下再回来），闪的是数量不是整块面板」。

     数据只有一份来源：快照的 `chart.markers[]`（一笔成交一条，`seq` = 成交序号）。
     「多了一笔」= 出现一个这一局没见过的 `seq` —— 于是入场只跟**新成交**有关，不跟重绘次数
     有关（`chart.markers` 每次重绘都会重建 DOM 节点，靠「节点是新的」判断会每帧播一次）。
     换局（含读档进来）的第一帧只**认账**不播：那是历史成交，不是刚刚成交的。 */
  var QTY_FLASH_MS = 600;      // 数量闪：颜色去、颜色回；别拖成「一直高亮」

  function reducedMotion() {
    /* 系统说「减少动态效果」就一个动作都不做（不挂类，CSS 那条 `*{animation:none}` 是兜底） */
    try {
      return !!(window.matchMedia
        && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    } catch (e) {
      return false;
    }
  }

  function markerSeqs(snap) {
    var rows = (snap && snap.chart && snap.chart.markers) || [];
    var out = {};
    rows.forEach(function (m) {
      if (m && m.seq != null) out[String(m.seq)] = true;
    });
    return out;
  }

  /* 这一笔的标记入场：只挂一次类（`state.markerEntered` 记着播过没有）。
     标记没画出来（`chart_index` 为 null：窗口外 / 还没揭示）就什么都不做 —— 气泡仍可开。 */
  function enterMarker(seq) {
    if (state.markerEntered[seq]) return;
    state.markerEntered[seq] = true;
    var node = $('[data-id="chart.marker"][data-seq="' + seq + '"]');
    if (!node || reducedMotion()) return;
    node.classList.add("marker-enter");
    node.setAttribute("data-enter", "1");
    /* 播完把类摘掉：节点现在**跨帧复用**（`paintMarkers` 按 `seq` 复用，不再删了重建），
       留着类虽然不会重播，但读数是「动画还在」——摘掉之后 DOM 回到静止态，
       `animation-name` 也就是 `none`。`once` 由 CSS 的 iteration-count 保证。 */
    node.addEventListener("animationend", function done(ev) {
      if (ev && ev.animationName && ev.animationName !== "marker-enter") return;
      node.classList.remove("marker-enter");
      node.removeAttribute("data-enter");
      node.removeEventListener("animationend", done);
    });
  }

  /* 持仓数量闪一下：颜色变一下再回来（不是把整块面板点亮）。 */
  function flashQty() {
    var el = $('[data-test="account.qty"]');
    if (!el) return;
    clearTimeout(state.qtyFlashTimer);
    el.classList.remove("qty-flash");
    void el.offsetWidth;      // 让「第二笔」的闪真的从头再来（同一类名不会自己重播）
    el.classList.add("qty-flash");
    state.qtyFlashTimer = setTimeout(function () {
      el.classList.remove("qty-flash");
    }, QTY_FLASH_MS);
  }

  function syncFillFeedback(snap) {
    var session = (snap && snap.session) || {};
    var game = String(session.game_id == null ? "" : session.game_id);
    var seqs = markerSeqs(snap);
    if (game !== state.feedbackGame) {          // 换局 / 读档进来：只认账，不播
      state.feedbackGame = game;
      state.tradeSeqs = seqs;
      state.markerEntered = {};
      return;
    }
    var fresh = [];
    Object.keys(seqs).forEach(function (seq) {
      if (!state.tradeSeqs[seq]) fresh.push(seq);
    });
    state.tradeSeqs = seqs;
    if (!fresh.length) return;
    fresh.forEach(enterMarker);
    flashQty();
  }

  /* ── 渲染：实战（本票只填空值，行为归 04/05/08）────────────────────── */

  /* 状态条右上角「统计」：当前盈亏 + 浮盈比例（票 08）。
     浮盈 = 多头 (现价−成本)×数量 + 空头 (成本−现价)×数量；`cost` 是**含费均价**
     （`trading.py` 的 `leg.cost` 口径），所以这里不再扣一次费。
     比例是**内核算的**（`account.float_pnl_pct` = 浮盈 ÷ 持仓总市值，百分数）：界面只加
     括号与 `%`，不自己再算一遍（`docs/03` §1：界面不算口径）。空仓（`null`）只显示「—」；
     设置里关掉「显示浮盈比例」就只剩金额（内核那一份照旧算，`JJS.setShowFloatPnlPct`）。 */
  function renderStats(acc, bar) {
    var price = bar ? Number(bar.close) || 0 : 0;
    var longLeg = (acc && acc.long) || { qty: 0, cost: 0 };
    var shortLeg = (acc && acc.short) || { qty: 0, cost: 0 };
    var longQty = longLeg.qty | 0;
    var shortQty = shortLeg.qty | 0;
    var hasPos = longQty + shortQty > 0;
    var pnl = longQty * (price - Number(longLeg.cost || 0))
            + shortQty * (Number(shortLeg.cost || 0) - price);
    setText('[data-test="stats.float_pnl"]',
      hasPos ? (pnl >= 0 ? "+" : "-") + money(Math.abs(pnl)) + pnlPctSuffix(acc) : "—");
    setText('[data-test="stats.qty"]', String(longQty - shortQty));
    var barText = (bar && bar.text) || {};
    setText('[data-test="stats.price"]',
      hasPos ? priceText(longQty ? longLeg.cost : shortLeg.cost)
        + " / " + (barText.close || priceText(price)) : "—");
    setText('[data-test="stats.cash"]', acc ? money(acc.cash) : "—");
  }

  /* 操作条三态（票 06）：
     ①做空没开 → 开空/平空**整条移除**（docs/02 §9：不存在的交易动作整条移除，不是置灰）；
     ②做空开了 → 正常实心、与买/卖之间一道分隔；
     ③复盘（`phase === "reviewing"`，含结算后「回看 K 线」的钉住态）→ 交易动作整条移除，
       主按钮变「返回」。 */
  /* 正处在「复盘 / 回看」吗。判据取**快照**，不取界面缓存的 `state.phase`：
     结算后从结算屏「回看 K 线」进来时，快照已经是 `reviewing`，而 `state.phase` 要等下一帧
     `render*` 才跟上；静止帧短路时它就跟不上（实测：`state.phase` 还停在 `training`）。 */
  function isReviewing(snap) {
    var s = snap || (state && state.snap) || {};
    if (s.phase === "reviewing") return true;
    return !!(s.session && s.session.finished);
  }

  function renderActionBar(snap) {
    var s = (snap && snap.session) || null;
    var reviewing = isReviewing(snap);
    var shorts = s ? !!s.allow_short
      : !!((snap && snap.start && snap.start.allow_short) || false);
    /* 一律「值变了才写」：切屏 / 静止帧也会走到这里（`setScreen` 那一发），
       无脑写 `hidden` / `textContent` 会多记一次 layout，顶红 `test_ui_idle_redraw`。 */
    function setHidden(el, want) {
      if (el && el.hidden !== !!want) el.hidden = !!want;
    }
    function setText(el, want) {
      if (el && el.textContent !== want) el.textContent = want;
    }
    function setAttr(el, name, want) {
      if (el && el.getAttribute(name) !== want) el.setAttribute(name, want);
    }
    var trade = document.querySelector('[data-test="action.trade"]');
    setHidden(trade, reviewing);
    ["order.short", "order.cover"].forEach(function (id) {
      var b = byId(id);
      if (!b) return;
      setHidden(b, !shorts || reviewing);   // 整条移除：`hidden` 由 CSS 的 `.act[hidden]` 兜住
      if (b.disabled) b.disabled = false;   // 能开空的局里它必须是可点的
      if (b.classList.contains("off")) b.classList.remove("off");
      if (!shorts && b.getAttribute("title")) b.removeAttribute("title");
    });
    var sep = document.querySelector('[data-test="action.sep"]');
    setHidden(sep, !shorts || reviewing);
    var end = byId("session.finish");
    if (end) {
      setText(end.querySelector('[data-test="action.end_label"]'),
              reviewing ? "返回" : "结束并结算");
      setAttr(end, "data-state", reviewing ? "back" : "finish");
      var title = reviewing ? "返回结算结果（复盘只读，不能下单）" : "结束这一局并结算";
      if (end.title !== title) end.title = title;
    }
  }

  /* 括号里那一段：` (+2.35%)`。数据只有一份来源 —— 内核的 `account.float_pnl_pct`
     （百分数，两位小数由 `pct()` 收口）。关掉设置、空仓、内核还没给值 → 空串。 */
  function pnlPctSuffix(acc) {
    if (state.showPnlPct === false || !acc) return "";
    var ratio = acc.float_pnl_pct;
    if (ratio == null || !isFinite(Number(ratio))) return "";
    return " (" + pct(Number(ratio)) + ")";
  }

  /* 设置「显示浮盈比例」的读写口（`screens.settings.js` 调它；默认开）。
     写的时候顺手把这一行按当前快照重画一遍：4 Hz 轮询只在「快照文本变了」时才重绘，
     光改开关不动快照的话，用户会以为点了没反应（T5 的短路只跳重绘，不跳路由）。 */
  function showFloatPnlPct() {
    return state.showPnlPct !== false;
  }

  function setShowFloatPnlPct(on) {
    state.showPnlPct = !!on;
    try { localStorage.setItem(LS.showPnlPct, on ? "1" : "0"); } catch (e) { /* 隐私模式忽略 */ }
    if (state.snap) renderStats(state.snap.account, state.snap.session && state.snap.session.bar);
  }
  JJS.showFloatPnlPct = showFloatPnlPct;
  JJS.setShowFloatPnlPct = setShowFloatPnlPct;

  function renderLive(snap) {
    var s = snap && snap.session;
    var bar = s && s.bar;
    var barText = (bar && bar.text) || {};
    setText('[data-test="session.symbol_label"]', (s && s.symbol_label) || "—");
    /* 四个价格照内核的显示串印（`session.bar.text`，口径只有 `core/format.py` 一份）；
       老快照没有 `text` 才退回**界面唯一那份**价格格式器（`priceText`）。
       `screens.live.js` 的 `renderStatus` 随后会再印一次同一份串 —— 两处同源，不是两套口径。 */
    var cells = [
      ["status.price", bar ? (barText.close || priceText(bar.close)) : "—"],
      ["status.change", bar ? signed(bar.change) : "—"],
      ["status.change_pct", bar ? pct(bar.change_pct) : "—"],
      ["status.open", bar ? (barText.open || priceText(bar.open)) : "—"],
      ["status.high", bar ? (barText.high || priceText(bar.high)) : "—"],
      ["status.low", bar ? (barText.low || priceText(bar.low)) : "—"]
    ];
    cells.forEach(function (pair) { setText('[data-test="' + pair[0] + '"]', pair[1]); });

    setText(
      '[data-test="status.progress"]',
      s ? "第 " + (s.index | 0) + " / " + (s.total | 0) + " 个交易日" + (s.hide_date ? " · 隐藏日期" : "") : "—"
    );
    var fill = $("#progress-fill");
    if (fill) fill.style.width = s && s.total ? Math.round(((s.index | 0) / s.total) * 100) + "%" : "0";
    var expired = byId("status.expired");
    if (expired) expired.hidden = !(s && s.expired);

    var acc = snap && snap.account;
    setText('[data-test="account.cash"]', acc ? money(acc.cash) : "—");
    setText('[data-test="account.qty"]', acc && acc.long ? String(acc.long.qty | 0) : "0");
    setText('[data-test="account.cost"]', acc && acc.long && acc.long.cost ? priceText(acc.long.cost) : "—");
    setText('[data-test="account.t1"]', acc && acc.long ? String(acc.long.frozen | 0) : "—");
    renderStats(acc, bar);

    var chart = snap && snap.chart;
    setText('[data-test="chart.period_label"]', chart ? periodLabel(chart.period) : "日");
    setText('[data-test="chart.zoom_label"]', chart && chart.zoom ? Number(chart.zoom.pct || 100).toFixed(0) + "%" : "100%");
    setText('[data-test="chart.bars"]', chart && chart.bars ? String(chart.bars.length) + " 根" : "—");
    var ph = $("#chart-placeholder");
    if (ph) ph.hidden = !!(chart && chart.bars && chart.bars.length);

    if (chart) {
      $$(".periods button").forEach(function (b) {
        b.classList.toggle("on", b.getAttribute("data-id") === "chart.period." + chart.period);
      });
    }
    var speed = s && s.speed ? s.speed : 1;
    $$(".speed button").forEach(function (b) {
      b.classList.toggle("on", b.getAttribute("data-id") === "replay.speed." + speed);
    });
    renderActionBar(snap);
  }

  function periodLabel(p) {
    return {
      "5m": "5分",
      "15m": "15分",
      "30m": "30分",
      "60m": "60分",
      "120m": "120分",
      "1d": "日",
      "1w": "周",
      "1M": "月"
    }[p] || "日";
  }

  /* ── 渲染：结算（结构 + 空值；数据归 09）────────────────────────────── */

  function renderSettle(snap) {
    var st = snap && snap.settlement;
    var summary = (st && st.summary) || null;
    var full = (st && st.full) || null;
    var ret = summary ? summary.return_pct : null;
    var headline = byId("settle.return");
    if (headline) {
      headline.textContent = ret == null ? "—" : pct(ret);
      headline.className =
        "big num " + (ret == null ? "is-empty" : ret >= 0 ? "up" : "down");
    }
    setText('[data-test="settle.summary"]', summary
      ? "跨度 " + (snap.session ? snap.session.total + " 天" : "—") + " · 训练历时 " +
        (summary.duration_days != null ? summary.duration_days + " 个交易日" : "—") +
        " · " + (summary.trades | 0) + " 笔"
      : "—");
    var map = {
      "settle-win": summary ? Number(summary.win_rate || 0).toFixed(1) + "%" : "—",
      "settle-pf": summary ? Number(summary.profit_factor || 0).toFixed(2) : "—",
      "settle-dd": summary ? "-" + Math.abs(Number(summary.max_drawdown || 0)).toFixed(2) + "%" : "—",
      "settle-trades": summary ? String(summary.trades | 0) : "—",
      "settle-dur": summary
        ? summary.duration_days != null ? String(summary.duration_days) + " 天" : "—"
        : "—",
      "settle-flat": summary ? String(summary.flat_days | 0) : "—"
    };
    Object.keys(map).forEach(function (id) { setText("#" + id, map[id]); });

    var fullRows = $$("#settle-full .fs-row b");
    var fullKeys = [
      "cash", "market_value", "equity", "account_pnl", "pnl_ratio", "return_pct",
      "monthly_return", "yearly_return", "max_drawdown", "trades", "win_rate",
      "profit_factor", "avg_pnl", "duration_days"
    ];
    fullRows.forEach(function (node, i) {
      var key = fullKeys[i];
      var v = full ? full[key] : null;
      node.textContent = v == null ? "—" : typeof v === "number" ? String(v) : String(v);
    });

    var list = $("#trade-list");
    if (list) {
      $$(".trade-row", list).forEach(function (el) { el.remove(); });
      var tpl = $("#tpl-settle-row");
      ((st && st.markers) || []).forEach(function (m) {
        var row = document.createElement("button");
        row.className = "trade-row";
        row.setAttribute("data-id", "settle.marker.row");
        row.setAttribute("data-seq", m.seq);
        row.innerHTML =
          '<span class="dim" data-test="settle.marker.time">' + esc(m.time || "—") + "</span>" +
          '<span class="tag ' + (/买/.test(m.action || "") ? "b" : "s") + '">' + esc(m.action || "—") + "</span>" +
          '<span class="num" data-test="settle.marker.price">' + esc(m.price_text != null ? m.price_text : priceText(m.price)) + "</span>" +
          '<span class="dim" data-test="settle.marker.reason">' + esc(m.reason || "添加理由") + "</span>" +
          '<span class="num" data-test="settle.marker.return">' + esc(pct(m.return_pct)) + "</span>";
        list.appendChild(row);
      });
      if (!(st && st.markers && st.markers.length) && tpl) {
        // 空态由 state.empty 承担；模板保留在 DOM 里供后续票用。
      }
    }
    var toggle = byId("settle.stats.toggle");
    if (toggle) toggle.setAttribute("aria-expanded", String(!$("#settle-full").hidden));
  }

  /* ── 渲染：设置（值来自 snapshot.settings；渲染细节在 screens.settings.js）── */

  function renderSettings(snap) {
    var mod = JJS.screens && JJS.screens.settings;
    if (mod && typeof mod.render === "function") {
      mod.render(snap);   // 票 12：四段字段 / 主题 / 数据包
      return;
    }
    // 兜底（screens.settings.js 没加载）：只把只读行填上，不留空白
    var s = (snap && snap.settings) || null;
    ["resource_path", "minute_pack", "records_dir", "version"].forEach(function (name) {
      var node = byId("settings.field." + name);
      if (node) node.textContent = s && s[name] != null ? String(s[name]) : "—";
    });
    setText('[data-test="settings.theme"]', state.theme === "day" ? "日间" : "夜间");
  }

  /* ── 开始卡（chips 就地展开，不跳页）────────────────────────────────── */

  function openChip(name) {
    var panel = $("#chip-panel");
    if (!panel) return;
    var target = $('.cp[data-panel="' + name + '"]');
    var wasOpen = panel.hidden === false && target && target.hidden === false;
    $$(".cp").forEach(function (el) { el.hidden = true; });
    $$(".chip").forEach(function (el) { el.setAttribute("aria-expanded", "false"); });
    if (wasOpen) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    if (target) target.hidden = false;
    var chip = byId("train.chip." + name);
    if (chip) chip.setAttribute("aria-expanded", "true");
  }

  function setSpanMode(mode) {
    state.start.spanMode = mode;
    $$("[data-span-mode]").forEach(function (b) {
      var on = b.getAttribute("data-span-mode") === mode;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", String(on));
    });
    var input = byId("train.span.input");
    if (input) {
      input.disabled = mode !== "custom";
      if (mode === "custom") input.focus();
    }
    renderStartChips();
  }

  function spanDays() {
    if (state.start.spanMode === "unlimited") return 0;
    if (state.start.spanMode === "custom") {
      var n = parseInt(state.start.custom, 10);
      if (!isFinite(n)) n = 300;
      return Math.max(300, Math.min(500, n));
    }
    return 313;
  }

  function renderStartChips() {
    var s = state.start;
    setText('[data-test="start.cash"]', money(s.cash).replace(".00", ""));
    var days = spanDays();
    setText('[data-test="start.span"]', days > 0 ? days + " 个交易日" : "不限");
    setText('[data-test="start.short"]', s.short ? "开启" : "关闭");
    var hide = [];
    if (s.hideDate) hide.push("日期");
    if (s.hideName) hide.push("名称");
    setText('[data-test="start.hide"]', hide.length ? hide.join(" · ") : "都不隐藏");
    setText('[data-test="start.random"]', s.random ? "开" : "关");
  }

  function setCash(value) {
    var n = Number(value);
    if (!isFinite(n) || n <= 0) return;
    state.start.cash = n;
    $$("[data-cash]").forEach(function (b) {
      b.classList.toggle("on", Number(b.getAttribute("data-cash")) === n);
      b.setAttribute("aria-pressed", String(Number(b.getAttribute("data-cash")) === n));
    });
    var input = byId("train.cash.input");
    if (input && Number(input.value) !== n) input.value = String(n);
    renderStartChips();
  }

  function startArgs() {
    return {
      cash: state.start.cash,
      span_days: spanDays(),
      allow_short: state.start.short,
      hide_date: state.start.hideDate,
      hide_name: state.start.hideName,
      random_pick: state.start.random
    };
  }

  function toggleAdvanced() {
    var panel = $("#advanced-panel");
    var btn = byId("train.advanced");
    if (!panel) return;
    panel.hidden = !panel.hidden;
    if (btn) btn.setAttribute("aria-expanded", String(!panel.hidden));
    renderAdvanced();
  }

  function renderAdvanced() {
    var host = $("#adv-rows");
    if (!host) return;
    var adv = state.snap && state.snap.start && state.snap.start.advanced;
    var keys = adv && typeof adv === "object" ? Object.keys(adv) : [];
    if (!keys.length) {
      host.innerHTML = '<span class="dim">—</span>';
      return;
    }
    host.innerHTML = keys
      .map(function (k) {
        return "<span>" + esc(k) + " <b>" + esc(String(adv[k])) + "</b></span>";
      })
      .join("");
  }

  /* ── 存档抽屉 / 工具窗 ─────────────────────────────────────────────── */

  /* ── HTTP：快照轮询 + 命令 ──────────────────────────────────────────── */

  function applyCapabilities(caps) {
    var touch = !!(caps && caps.touch);
    document.body.dataset.touch = String(touch);
  }

  function onSnapshotTheme(snap) {
    var t = snap.theme || {};
    if (t.tokens && !state.tokensFromUser) {
      // 内核给的是两套（docs/02 §10）；两套都收下按内容变化刷新，切主题时才各用各的
      var key = JSON.stringify(t.tokens);
      if (key !== state.kernelTokensKey) {
        state.kernelTokensKey = key;
        if (t.tokens.day || t.tokens.night) {
          applyTokenSet("day", t.tokens.day, { persist: false });
          applyTokenSet("night", t.tokens.night, { persist: false });
        } else if (t.tokens.bg) {
          applyTokenSet(state.theme, t.tokens, { persist: false });
        }
      }
    }
    var name = t.theme;
    if (!name) return;
    if (!state.localTheme) {
      if (name !== state.theme) applyThemeName(name, { persist: false });
      return;
    }
    if (name !== state.theme && !state.pushed && themeOpsInFlight === 0) {
      state.pushed = true;
      /* 用**幂等的 set** 把内核拉齐，不要 `theme.toggle`：`toggle` 是「翻转」，
         当两边本来就不同步（或上一发在路上/丢了）时，翻转会把内核翻到第三个状态，
         于是 `theme.json.theme` 和界面白天/夜间对不上（门在 `theme.persist` 上
         抓到过：界面 day、盘上 night）。set 说「内核应该是 day」，重复发也无害。 */
      send("theme.set", { theme: state.theme }, { quiet: true });
    }
  }

  /* 快照的「新旧」：每发一次请求领一个号，画上去的时候只认更大的号。
     为什么需要：`GET /api/snapshot` 的响应和 `POST /api/command` 的响应是两条独立的
     连接，先发的不一定先回。开局那一下最典型 —— `train.start` 的响应已经把界面带到
     实战屏了，紧跟着一条**开局之前**发出去的轮询结果返回 `phase=idle`，界面就被拽回
     首页（`applySnapshot` 按相位选屏）。用户看到的是「刚点开始就被弹回首页」。
     2026-11-23 的门在这里抓到过：`chart.canvas` 读到 0x0、`screen live:hidden`。 */
  var snapSeq = 0;
  var appliedSeq = 0;

  /* 「画上去的是哪一帧」的指纹（票 04，tablet-p1）：最近一次**真画完**的那份快照的
     序列化文本。它不参与任何读数 —— 数据只有 `state.snap` 一份，这里只回答
     「这一帧和上一帧是不是同一份」。文本完全相同就只换内部状态、一个 `render*` 都不调
     （静止的 4 Hz 轮询在 2.5 倍 DPR 的屏上是纯发热）；文本一变就走完整重绘。
     赋值点在 `applySnapshot` **最后一行**（评审 B1）：画到一半抛错的帧不算画过，
     下一拍同一份快照要能再画一次（T5「动作要能重试」）。
     不许拿它当「脏标记」用：判「画什么」仍然只读 `state.snap`（见 `applySnapshot`）。 */
  var lastSnapText = null;

  function nextSnapSeq() {
    snapSeq += 1;
    return snapSeq;
  }

  /* 快照的序列化文本。`JSON.stringify` 对同一份内容稳定（键序来自内核的 dict 拼装顺序），
     所以它可以当「同一帧」的判据；万一序列化不了（循环引用之类）就返回 null，
     那一帧照常重绘 —— 宁可多画一次，也别把该画的吞掉。 */
  function snapshotText(snap) {
    try {
      return JSON.stringify(snap);
    } catch (e) {
      return null;
    }
  }

  /* `opts.force`：这次是「用户刚动过手」的那一帧（命令响应），一律重绘，不参与短路。 */
  function applySnapshot(snap, seq, opts) {
    if (!snap || typeof snap !== "object") return;
    if (seq !== undefined && seq !== null) {
      if (seq < appliedSeq) return;      /* 比已经画上去的那份还旧：丢掉 */
      appliedSeq = seq;
    }
    var force = !!(opts && opts.force);
    var text = snapshotText(snap);
    if (!force && text !== null && lastSnapText !== null && text === lastSnapText) {
      /* 静止帧：只更新内部状态，不调任何 `render*`（票 04；轮询频率不变，只是没有新数据的
         那一帧不重画）。`state.snap` 照样换成最新这一份 —— 短路的是「画」，不是「收」：
         用户点下去时界面照的必须是新数据，否则就成了「点了没反应」的错觉。 */
      state.snap = snap;
      state.phase = snap.phase || "idle";
      /* 路由那一句**不许**跟着一起短路（2026-11-28 真门 22 步红的根因）。
         状态层同理（评审 B1）：轮询超一次 1500 ms 就会把「连不上内核」摆上来，恢复后那一帧
         文本与上一帧相同 → 走的就是这个分支；不刷新的话错误层会一直压着图表（把图表压到
         486 以下，正是票 01 要消灭的形态）。只在「刚从失败恢复」的那一拍刷（见
         `stateLayerDirty`）—— 每帧都刷会让静止 1 s 多出 3 次样式重算，顶红票 04 的判据。 */
      syncPinnedRoute();
      if (stateLayerDirty) {
        stateLayerDirty = false;
        layoutState();
      }
      return;
    }
    state.snap = snap;
    var phase = snap.phase || "idle";
    var changed = phase !== state.phase;
    state.phase = phase;
    applyCapabilities(snap.capabilities || {});
    onSnapshotTheme(snap);
    renderHome(snap);
    renderLive(snap);
    renderSettle(snap);
    renderSettings(snap);
    renderAdvanced();
    if (changed) {
      state.pinned = null;
      navStack.length = 0;
    }
    syncPinnedRoute();
    stateLayerDirty = false;      /* 完整重绘这一条本来就要刷状态层（下一句） */
    layoutState();
    // 各屏自己的渲染（04 起的票只往这里挂，不改上面那套壳）
    if (typeof JJS.afterRender === "function") {
      try { JJS.afterRender(snap); } catch (e) { toast("界面刷新异常，请重试或重启窗口"); }
    }
    // 票 11：`screens.live.js` 只认三选一，二元确认框要在它之后摆正
    renderArchiveConfirm(snap);
    renderKernelToast(snap);
    // 票 04：成交的那一帧才有活干（标记入场 + 数量闪），历史成交不动
    syncFillFeedback(snap);
    /* 「画上去的是哪一帧」只在这一帧**全部画完**之后才记（评审 B1）：任一 `render*` 抛错时
       这一帧不算画过，下一拍同一份快照会再画一次（T5「动作要能重试」）。 */
    lastSnapText = text;
  }
  /* 门 / 排障用：注入一份快照**并强制重绘**。与轮询那条路分开 —— 只有轮询（和按住重绘后
     补画的那一拍）才走「文本相同就短路」的比较；注入意味着「照这一份画一次」
     （`test_shell_ui` / `test_live_ui` / `test_replay_ui` 靠它把造出来的帧画上去）。 */
  JJS.applySnapshot = function (snap, seq) { applySnapshot(snap, seq, { force: true }); };
  JJS.applyThemeName = function (name) { applyThemeName(name); syncTweaks(); };
  JJS.applyCapabilities = function (caps) { applyCapabilities(caps || {}); };
  JJS.applyTokens = function (tokens) { applyTokens(tokens); };
  JJS.setScreen = function (name) { setScreen(name); };
  JJS.openTweaks = openTweaks;
  JJS.toast = toast;                 // 各屏（screens.*.js）用它报成功/失败
  JJS.byId = byId;
  JJS.selectTab = selectTab;
  /* 主题被内核整份换掉（导入 / 重置）之后调用：下一次快照把内核那套 token 重新收下。 */
  JJS.acceptKernelTheme = function () {
    state.tokensFromUser = false;
    state.kernelTokensKey = "";
    try { localStorage.removeItem(LS.tokens); } catch (e) { /* 隐私模式忽略 */ }
  };

  function send(cmd, args, opts) {
    var quiet = !!(opts && opts.quiet);
    var seq = nextSnapSeq();
    return fetch(API.command, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      cache: "no-store",
      body: JSON.stringify({ cmd: cmd, args: args || {} })
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        state.sent.push({ cmd: cmd, ok: !!(data && data.ok),
          code: (data && data.error && data.error.code) || "",
          text: (data && data.error && data.error.text) || "" });
        if (state.sent.length > 50) state.sent.shift();
        /* 命令响应是「用户刚动过手」的那一帧：一律重绘（票 04 的三条不短路路径之一）。
           它和轮询抢的是同一份快照文本 —— 用户点了「下一根 / 买 / 切主题 / 缩放」，
           画上去的必须是这一发的结果，不能等下一拍轮询，也不能被「与上一帧相同」挡掉。 */
        if (data && data.snapshot) applySnapshot(data.snapshot, seq, { force: true });
        if ((!data || data.ok !== true) && !quiet) {
          var err = (data && data.error) || {};
          toast(err.text || "命令没有生效：" + cmd);
        }
        return data;
      })
      .catch(function () {
        state.sent.push({ cmd: cmd, ok: false });
        if (!quiet) toast("内核连接中断，这次操作没有生效");
        return { ok: false };
      });
  }
  JJS.send = send;

  function stagePendingSnap(snap, seq) {
    if (!state.pendingSnap || seq >= state.pendingSnap.seq) {
      state.pendingSnap = { snap: snap, seq: seq };
    }
  }
  JJS.stagePendingSnap = stagePendingSnap;

  /* 按住 / 松开重绘（门在派发真实输入时用；`state.hold` 可嵌套，最后一个松手的人触发补画）。
     松手补画的是**轮询**的那一帧，所以仍走短路比较：按住期间内核没变过就不必白画一次。 */
  JJS.holdRender = function (on) {
    if (on) state.hold += 1;
    else state.hold = Math.max(0, state.hold - 1);
    if (state.hold === 0 && state.pendingSnap) {
      var pending = state.pendingSnap;
      state.pendingSnap = null;
      applySnapshot(pending.snap, pending.seq);
    }
    return state.hold;
  };

  function poll() {
    pollTimer = 0;
    var seq = nextSnapSeq();
    var ctrl = typeof AbortController === "function" ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, 1500) : 0;
    fetch(API.snapshot, { cache: "no-store", signal: ctrl ? ctrl.signal : undefined })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (snap) {
        /* 恢复的那一拍要收掉错误层（评审 B1）：`showState("error")` 摆上来的那一层只有
           状态层刷新才会消失，而恢复后的快照文本常常与上一帧相同 → 走短路分支。
           标记放在 `applySnapshot` 之前、`holdRender` 之前：被按住的那一帧也要带上它。 */
        if (state.failures > 0) stateLayerDirty = true;
        state.failures = 0;
        if (state.hold > 0) {          /* 有人按住了重绘：按单调 seq 暂存最新快照，松手再画 */
          stagePendingSnap(snap, seq);
          return;
        }
        /* 轮询这一条路走「文本与上一帧相同就短路」（票 04）：静止时只收数据、不重画。 */
        applySnapshot(snap, seq);
      })
      .catch(function () {
        state.failures += 1;
        if (state.failures === 1) {
          showState("error", {
            slot: state.screen === "home" ? "home" : state.screen,
            title: "连不上内核",
            hint: "关掉窗口重新打开程序；若一直如此，看 logs\\app.log"
          });
        }
      })
      .then(function () {
        if (timer) clearTimeout(timer);
        schedule();
      });
  }

  function schedule() {
    if (document.hidden) {
      pollTimer = setTimeout(schedule, 1000);
      return;
    }
    var playing = !!(state.snap && state.snap.session && state.snap.session.playing);
    pollTimer = setTimeout(poll, playing ? POLL_MS.playing : POLL_MS.idle);
  }

  /* ── 事件：一个入口，按 data-id 分发（后续票用 JJS.on 注册）────────── */

  function on(id, fn) {
    (handlers[id] || (handlers[id] = [])).push(fn);
  }
  JJS.on = on;

  function dispatch(id, el, ev) {
    var list = handlers[id];
    if (!list) return false;
    list.forEach(function (fn) {
      try { fn(el, ev); } catch (e) { toast("界面出错：" + (e && e.message ? e.message : e)); }
    });
    return true;
  }
  function isHiddenEl(el) {
    return !!(el.hidden || (el.closest && el.closest("[hidden]")));
  }
  JJS.trigger = function (id) {
    var el = byId(id);
    if (el && (el.disabled || isHiddenEl(el))) return false;
    return dispatch(id, el, null);
  };

  function installEvents() {
    document.addEventListener("click", function (ev) {
      var el = ev.target && ev.target.closest ? ev.target.closest("[data-id]") : null;
      if (!el) return;
      if (el.disabled) return;
      var id = el.getAttribute("data-id");
      if (id === "chart.marker" && JJS.gesture && JJS.gesture.fromLongPress && JJS.gesture.fromLongPress(ev)) return;
      if (id === "home.archive.row") {
        openArchive(el.getAttribute("data-archive-id"));
        return;
      }
      dispatch(id, el, ev);
    });

    document.addEventListener("input", function (ev) {
      var el = ev.target;
      if (!el || !el.getAttribute) return;
      var id = el.getAttribute("data-id") || "";
      if (id.indexOf("theme.color.") === 0) {
        var key = id.slice("theme.color.".length);
        var tokens = {};
        tokens[key] = el.value;
        applyTokens(tokens);
        return;
      }
      if (id === "theme.radius") {
        applyTokens({ radius: Number(el.value) });
        return;
      }
      if (id === "theme.fontScale") {
        applyTokens({ fontScale: Number(el.value) });
        setText('[data-test="settings.font_scale"]',
          Math.abs(Number(el.value) - 0.9) < 0.01 ? "小" : Math.abs(Number(el.value) - 1.15) < 0.01 ? "大" : "中");
        return;
      }
      if (id === "train.span.input") {
        state.start.custom = el.value;
        renderStartChips();
        return;
      }
      if (id === "train.cash.input") {
        setCash(el.value);
        return;
      }
    });

    /* 松手（change）→ 该提交的提交：调色立刻写回内核；输入框把新值发成命令。 */
    document.addEventListener("change", function (ev) {
      var el = ev.target;
      if (!el || !el.getAttribute) return;
      if (el.id === "archive-import-file") { importArchiveFile(el); return; }
      var id = el.getAttribute("data-id") || "";
      if (!id) return;
      if (id.indexOf("theme.") === 0) pushTheme();
      if (handlers[id]) dispatch(id, el, ev);
    });
  }

  function installKeys() {
    document.addEventListener("keydown", function (ev) {
      var tag = (ev.target && ev.target.tagName ? ev.target.tagName : "").toUpperCase();
      var typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
      if (typing) {
        if (ev.key === "Escape") ev.target.blur();
        return;
      }
      if ((ev.ctrlKey || ev.metaKey) && String(ev.key).toLowerCase() === "s") {
        ev.preventDefault();
        /* Ctrl+S 存档（`docs/02` §7.4）：训练中存是「续训中」，结算后存是「已完成」 */
        if (state.phase === "training" || state.phase === "reviewing") {
          send("archive.save", {});
        } else {
          toast("还没开局，没有可存档的内容");
        }
        return;
      }
      if (ev.key === "Enter") {
        ev.preventDefault();
        /* 置灰的按钮不许被键盘绕过（`tablet-p3b` 票 05）：没有行情数据时按 Enter 不发命令，
           否则弹出来的是一条给开发看的「找不到行情资源库：设置 YF_RESOURCE_LIB…」。 */
        if (state.screen === "home") {
          var start = byId("train.start");
          if (start && !start.disabled) dispatch("train.start", start, ev);
        } else if (state.screen === "live") {
          /* 复盘只读（票 06）：主按钮此时是「返回」，Enter 不许再发一次结算 */
          if (isReviewing(state.snap)) goBack();
          else dispatch("session.finish", byId("session.finish"), ev);
        }
        return;
      }
      if (ev.key === "Escape") {
        var open = $("#tools-window");
        if (open && !open.hidden) { open.hidden = true; return; }
        dispatch("nav.back", byId("nav.back"), ev);
        return;
      }
      var map = { " ": "replay.next", ArrowUp: "chart.zoom.in", ArrowDown: "chart.zoom.out",
                  ArrowLeft: "chart.pan.left", ArrowRight: "chart.pan.right" };
      var combo = map[ev.key];
      if (combo === "chart.pan.left" || combo === "chart.pan.right") {
        /* P2-01：平移是渲染偏移（不是命令）。`docs/02` §7.4 早就写了 `← → 平移`，
           但原来 `byId("chart.pan.left")` 拿到 null、按下去什么都不发 —— 这里给它落点。 */
        if (state.screen !== "live" || !JJS.chart || !JJS.chart.panBy) return;
        ev.preventDefault();
        JJS.chart.panBy(combo === "chart.pan.left" ? 1 : -1);
        return;
      }
      if (combo) {
        var target = byId(combo);
        /* 这几个键只在实战屏有意义：在首页按 ↑/空格 不该发命令（会弹一条错误提示）；
           控件自身置灰时也不发（例如还没有 K 线时的缩放键）。 */
        if (target && !target.disabled && state.screen === "live") {
          ev.preventDefault();
          dispatch(combo, target, ev);
        }
        return;
      }
      var key = String(ev.key).toLowerCase();
      var hit = KEYMAP.filter(function (b) { return b.key.toLowerCase() === key; })[0];
      if (!hit) return;
      var el = byId(hit.id);
      if (!el || el.disabled || isHiddenEl(el)) return;
      ev.preventDefault();
      dispatch(hit.id, el, ev);
    });
  }

  /* ── 注册本票负责的行为（其余屏交 screens.*.js）────────────────────── */

  function installHandlers() {
    on("theme.toggle", toggleTheme);
    on("settings.field.theme", toggleTheme);
    on("settings.field.font_scale", cycleFontScale);
    on("theme.tweaks", function () { openTweaks(true); });
    on("theme.tweaks.close", function () { openTweaks(false); });
    on("theme.reset", resetTokens);
    on("nav.home", function () { setScreen("home"); });
    on("nav.back", goBack);
    on("nav.settings", function () { setScreen("settings"); });
    on("nav.archive", function () { openArchive(state.archiveId || null); });
    on("nav.tools", function () {
      var win = $("#tools-window");
      if (win) win.hidden = !win.hidden;
    });
    on("tools.close", function () { $("#tools-window").hidden = true; });
    on("archive.close", function () { $("#archive-drawer").hidden = true; });

    /* 存档详情四件事（票 11）：继续训练 / 删除（二次确认）/ 导出 / 导入 */
    on("archive.resume", function () {
      if (!state.archiveId) return;
      send("archive.resume", { id: state.archiveId }).then(function (data) {
        if (data && data.ok) $("#archive-drawer").hidden = true;
      });
    });
    on("archive.delete", function () {
      if (state.archiveId) send("archive.delete", { id: state.archiveId });
    });
    on("archive.export", function () {
      if (state.archiveId) send("archive.export", { id: state.archiveId });
    });
    on("archive.import", function () {
      var input = document.getElementById("archive-import-file");
      if (input) input.click();
    });
    /* 二元确认框：「删除存档」与「删除数据包」走这条，别的一律不插手 */
    on("confirm.yes", function () {
      var pending = archivePending();
      if (pending) { send("archive.delete", { id: pending.id, confirm: true }); return; }
      if (packPending()) send("data.remove_pack", { confirm: true });
    });
    on("confirm.no", function () {
      var pending = archivePending();
      if (pending) { send("archive.delete", { id: pending.id, confirm: false }); return; }
      if (packPending()) send("data.remove_pack", { confirm: false });
    });
    on("app.toast", function () {
      byId("app.toast").hidden = true;
      send("ui.dismiss", {}, { quiet: true }); // 关提示失败就安静：不能再弹一条提示
    });
    on("train.start", function () {
      send("train.start", startArgs());
    });
    on("train.advanced", toggleAdvanced);
    ["cash", "span", "short", "hide", "random"].forEach(function (name) {
      on("train.chip." + name, function () { openChip(name); });
    });
    on("train.span.313", function () { setSpanMode("313"); });
    on("train.span.custom", function () { setSpanMode("custom"); });
    on("train.span.unlimited", function () { setSpanMode("unlimited"); });
    ["50000", "100000", "500000"].forEach(function (v) {
      on("train.cash." + v, function () { setCash(v); });
    });
    on("train.toggle.short", function (el) {
      state.start.short = !state.start.short;
      el.setAttribute("aria-pressed", String(state.start.short));
      el.classList.toggle("on", state.start.short);
      el.textContent = state.start.short ? "允许做空" : "不允许做空";
      renderStartChips();
    });
    on("train.toggle.hide_date", function (el) {
      state.start.hideDate = !state.start.hideDate;
      el.setAttribute("aria-pressed", String(state.start.hideDate));
      el.classList.toggle("on", state.start.hideDate);
      renderStartChips();
    });
    on("train.toggle.hide_name", function (el) {
      state.start.hideName = !state.start.hideName;
      el.setAttribute("aria-pressed", String(state.start.hideName));
      el.classList.toggle("on", state.start.hideName);
      renderStartChips();
    });
    on("train.toggle.random", function (el) {
      state.start.random = !state.start.random;
      el.setAttribute("aria-pressed", String(state.start.random));
      el.classList.toggle("on", state.start.random);
      el.textContent = state.start.random ? "随机选股" : "固定代码";
      renderStartChips();
    });
    on("state.error.retry", function () {
      state.failures = 0;
      showState("loading", { slot: state.screen === "home" ? "home" : state.screen, text: "重新取数…" });
      poll();
    });
    ["appearance", "training", "data", "about"].forEach(function (name) {
      on("settings.tab." + name, function () { selectTab(name); });
    });
    on("settle.stats.toggle", function (el) {
      var full = $("#settle-full");
      full.hidden = !full.hidden;
      el.setAttribute("aria-expanded", String(!full.hidden));
    });
    on("status.tools", function (el) {
      var panel = byId("stats.panel");
      if (!panel) return;
      panel.hidden = !panel.hidden;
      el.setAttribute("aria-expanded", String(!panel.hidden));
    });

    /* 命令转发：界面这一半就位，内核那一半归 04/05/06/07/09（docs/03 §5）。
       `replay.play` 是**两态开关**（播放中再按 = 暂停），寄存器在 screens.live.js；
       `chart.zoom.*` 同理（缩放口径归票 05）。
       `session.finish`（「结束并结算」/ Enter）发的是**不带 choice** 的那一发：
       内核回一组三选一（结算/放弃/继续）进 `dialogs.confirm`，界面照快照弹框
       （票 09；`screens.live.js` 渲染，`confirm.*` 三条回内核时才带 choice）。 */
    [["order.buy", "order.open", { side: "buy" }],
     ["order.sell", "order.open", { side: "sell" }],
     ["order.short", "order.open", { side: "short" }],
     ["order.cover", "order.open", { side: "cover" }],
     ["order.hold", "order.hold", {}],
     ["replay.next", "replay.next", {}],
     ["replay.speed.1", "replay.speed", { speed: 1 }],
     ["replay.speed.2", "replay.speed", { speed: 2 }],
     ["replay.speed.4", "replay.speed", { speed: 4 }],
     ["session.finish", "train.finish", {}]
    ].forEach(function (row) {
      on(row[0], function () {
        /* 复盘只读（票 06）：`session.finish` 在回看态是「返回」，不发 `train.finish` */
        if (row[0] === "session.finish" && isReviewing(state.snap)) { goBack(); return; }
        send(row[1], row[2]);
      });
    });
  }

  function selectTab(name) {
    $$(".settings-tabs button").forEach(function (b) {
      b.setAttribute("aria-selected", String(b.getAttribute("data-id") === "settings.tab." + name));
    });
    $$(".set-pane").forEach(function (p) { p.hidden = p.getAttribute("data-pane") !== name; });
  }

  function installTweaks() {
    $("#tw-panel").addEventListener("input", function (ev) {
      var el = ev.target;
      if (el && el.getAttribute && el.getAttribute("data-id") === "theme.radius") {
        setText('[data-test="theme.radius"]', el.value);
      }
      if (el && el.getAttribute && el.getAttribute("data-id") === "theme.fontScale") {
        setText('[data-test="theme.fontScale"]', Number(el.value).toFixed(2));
      }
    });
  }

  /* ── 启动 ──────────────────────────────────────────────────────────── */

  function boot() {
    try {
      state.localTheme = localStorage.getItem(LS.theme);
    } catch (e) {
      state.localTheme = null;
    }
    try {
      // 票 08：只有明确关过（"0"）才关；没存过 / 坏值一律按默认开
      state.showPnlPct = localStorage.getItem(LS.showPnlPct) !== "0";
    } catch (e) {
      state.showPnlPct = true;
    }
    if (state.localTheme === "day" || state.localTheme === "night") {
      applyThemeName(state.localTheme, { persist: false });
    } else {
      applyThemeName(document.body.dataset.theme || "day", { persist: false });
    }
    try {
      var saved = JSON.parse(localStorage.getItem(LS.tokens) || "null");
      if (saved && typeof saved === "object") {
        if (saved.day || saved.night) {
          state.tokens.day = saved.day || {};
          state.tokens.night = saved.night || {};
          state.tokensFromUser = true; // 上次调过的色优先，别被内核默认值盖掉
        }
        paintTokens();
      }
    } catch (e) { /* 坏数据忽略 */ }

    installEvents();
    installHandlers();
    installTweaks();
    installKeys();
    setScreen("home", { pin: false });
    renderStartChips();
    syncTweaks();
    layoutState();
    poll();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();

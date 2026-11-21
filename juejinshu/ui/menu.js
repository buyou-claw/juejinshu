/* menu.js · 右键层 / 工具窗 / 标注·尺子·止损·大盘对照 / 图表设置（票 13 落地）
   ============================================================================
   `docs/02` §7.3：右键 8 项 —— 文字标注 · 波段尺 · 量度尺 · 止损线 · 指标参数 ·
   大盘对照 · 图表设置 · 导出 CSV。**没有画线工具**（v1 已删，`docs/01` §2 注）。
   PC 用 `contextmenu`；平板改长按是同一份菜单定义（本期只写 PC 分支）。

   分工（一份真相在快照里，界面不自己记）：
   * 点图 → 算出「第几根 / 什么价」（`JJS.chart.indexAt/priceAt`），发命令；
   * 标注 / 尺子 / 止损 / 大盘对照的**结果**由 `chart.annotations/ruler`、
     `account.stop_price`、`chart.overlay` 回来，`chart.js` 照它画；
   * 工具窗的三份数据来自 `tools` 分区，`tools.open/close` 决定开哪个。

   留给别人的钩子：
     `JJS.menu.confirm(opts)`   04/09 的二次确认（`screens.live.js` 接上）
     `JJS.menu.openOrder/openNote`  07 的下单框、10 的理由气泡
     `JJS.chart.paramsPanel()`  08 的指标参数面板（没有就走提示）
     `JJS.menu.csvMessage(res)` 10 的导出结果 → 一句中文（导出未实现时给「导出功能未就绪」）
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});

  var MENU = '[data-id="chart.menu"]';
  var WRAP = '[data-id="chart.canvas"]';
  var TOOLS = '[data-id="tools.window"]';
  var EDITOR = '[data-id="mark.editor.panel"]';
  var HINT = '[data-id="mark.hint"]';
  var SETTINGS = '[data-id="chart.settings.panel"]';
  var STOP_HINT = '[data-id="order.stop_hint"]';
  var ORDER = '[data-id="order.dialog"]';

  var MENU_ITEMS = ["menu.annotation", "menu.ruler.wave", "menu.ruler.measure",
                    "menu.stop", "menu.indicator.params", "menu.overlay",
                    "menu.chart.settings", "menu.csv"];
  var TOOL_NAMES = ["trade_history", "journal", "orig_detail"];
  var OVERLAY_INDEX = "sh000001";          // `docs/03` §5 定稿：大盘对照用上证指数
  var OVERLAY_HINT = "这一段的指数行情不完整，画不了对照线";
  var CSV_NOT_READY = "导出功能未就绪";
  var LINE_WIDTHS = [1, 1.5, 2];
  var HINTS = {
    annotation: "点一根 K 线，写下这一根的标注",
    rulerWave: "先点起点，再点终点：量这一段的价格差 / 涨跌幅 / 根数",
    rulerMeasure: "先点起点，再点终点：量这一段的价差 / 幅度",
    rulerSecond: "再点一下终点（右键或 Esc 取消）",
    stop: "点图上的价位设为止损线"
  };

  /* 07 的下单框：标题与「最多可…」的短标签（`action` 的四字名在内核，不在这里） */
  var ORDER_SIDE = { buy: "买入", sell: "卖出", short: "开空", cover: "平空" };
  var ORDER_MAX = { buy: "最多可买", sell: "最多可卖", short: "最多可开空", cover: "最多可平空" };
  var ORDER_LOST = "内核连接中断，这次操作没有生效";
  /* 交易记录表的列（理由列的数据归票 10，这里只留位置） */
  var TRADE_COLUMNS = ["时间", "动作", "价格", "数量", "金额", "费用", "理由"];

  /* 交互态（都不落盘：重启后由快照重新给） */
  var mode = null;        // null | {kind:"annotation"} | {kind:"ruler",metric} | {kind:"stop"}
  var pending = null;     // 尺子的第一个点 {index, price}
  var editIndex = null;   // 标注正在编辑的那一根
  var lineWidth = 1;      // 图表设置里的线宽（只影响这张图）
  var stopPrompt = null;  // 买入时的止损提示 {price}
  var pane = null;        // 工具窗当前那一页（本地交互；快照只给数据）
  var orderSeq = null;    // 上一次填进输入框的那一单的 seq（轮询不回填用户输入）

  function $(sel) { return document.querySelector(sel); }
  function byId(id) { return document.querySelector('[data-id="' + id + '"]'); }
  function $$(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }
  function setText(sel, text) { var el = $(sel); if (el) el.textContent = text; }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fixed(v, digits) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return n.toFixed(digits == null ? 2 : digits);
  }
  function round2(v) { return Math.round(Number(v) * 100) / 100; }
  function send(cmd, args, opts) {
    if (JJS.send) return JJS.send(cmd, args || {}, opts);
    return Promise.resolve({ ok: false });
  }
  function toast(text) {
    var el = byId("app.toast");
    if (!el) return;
    setText('[data-test="toast.text"]', text);
    el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.hidden = true; }, 6000);
  }
  function snapshot() { return (JJS.state && JJS.state.snap) || null; }
  function chartOf() { return (snapshot() || {}).chart || {}; }
  function accountOf() { return (snapshot() || {}).account || {}; }
  function settingsOf() { return (snapshot() || {}).settings || {}; }

  /* ── 右键菜单 ─────────────────────────────────────────────────────── */

  function menuEl() { return $(MENU); }

  function closeMenu() {
    var el = menuEl();
    if (el) el.hidden = true;
  }

  function menuOpen() {
    var el = menuEl();
    return !!(el && !el.hidden);
  }

  /* 8 项全部可点（index.html 里本来写死 disabled，这里兜一次底） */
  function enableItems() {
    MENU_ITEMS.forEach(function (id) {
      var btn = byId(id);
      if (!btn) return;
      btn.disabled = false;
      if (btn.getAttribute("title")) btn.removeAttribute("title");
    });
  }

  /* 标签随状态变：止损线有值就是「清除止损线」；大盘对照开着就带一个勾 */
  function syncMenuLabels() {
    var stopBtn = byId("menu.stop");
    if (stopBtn) {
      var stop = Number(accountOf().stop_price);
      stopBtn.textContent = isFinite(stop) && stop > 0 ? "清除止损线" : "止损线";
    }
    var ovBtn = byId("menu.overlay");
    if (ovBtn) {
      var on = !!chartOf().overlay;
      ovBtn.setAttribute("data-on", on ? "1" : "0");
      if (!ovBtn.querySelector(".ov-state")) {
        var mark = document.createElement("b");
        mark.className = "ov-state";
        ovBtn.appendChild(mark);
      }
      ovBtn.querySelector(".ov-state").textContent = on ? "已叠加" : "";
    }
  }

  function openChart(x, y) {
    var el = menuEl();
    var wrap = $(WRAP);
    if (!el || !wrap) return;
    enableItems();
    el.hidden = false;
    el.style.left = "0px";
    el.style.top = "0px";
    el.style.right = "auto";
    /* 菜单的定位父级是 `.chart-wrap`，所以要把视口坐标换算成宿主内坐标 */
    var host = wrap.getBoundingClientRect();
    var box = el.getBoundingClientRect();
    var left = (Number(x) || 0) - host.left;
    var top = (Number(y) || 0) - host.top;
    left = Math.max(4, Math.min(left, host.width - box.width - 6));
    top = Math.max(4, Math.min(top, host.height - box.height - 6));
    el.style.left = left + "px";
    el.style.top = top + "px";
    syncMenuLabels();
  }

  /* ── 选点态（标注 / 尺子 / 止损共用）────────────────────────────────── */

  function arm(next, hintText) {
    mode = next;
    pending = null;
    closeEditor();
    var bar = $(HINT);
    setText('[data-test="mark.hint"]', hintText || "点图上的一根 K 线");
    if (bar) bar.hidden = false;
  }

  function disarm() {
    mode = null;
    pending = null;
    editIndex = null;
    var bar = $(HINT);
    if (bar) bar.hidden = true;
    closeEditor();
  }

  function modeOpen() { return !!mode; }

  function openEditor(clientX, clientY, index) {
    var panel = $(EDITOR);
    var wrap = $(WRAP);
    if (!panel || !wrap) return;
    editIndex = index;
    var box = wrap.getBoundingClientRect();
    panel.hidden = false;
    var left = Math.max(8, Math.min((Number(clientX) || 0) - box.left - 90, box.width - 260));
    var top = Math.max(8, Math.min((Number(clientY) || 0) - box.top + 12, box.height - 56));
    panel.style.left = left + "px";
    panel.style.top = top + "px";
    var input = byId("mark.editor");
    if (input) {
      input.value = "";
      input.focus();
    }
  }

  function closeEditor() {
    var panel = $(EDITOR);
    if (panel) panel.hidden = true;
    editIndex = null;
  }

  function saveEditor() {
    var input = byId("mark.editor");
    var index = editIndex;
    if (index == null) { closeEditor(); return; }
    var text = input ? String(input.value || "").trim() : "";
    closeEditor();
    disarm();
    if (!text) { toast("标注内容不能为空"); return; }
    send("mark.annotation", { index: index, text: text });
  }

  /* 图表上的点击：按当前模式取点 */
  function onChartClick(ev) {
    if (!mode || !JJS.chart) return;
    var index = JJS.chart.indexAt(ev.clientX);
    var price = JJS.chart.priceAt(ev.clientY);
    if (index == null || price == null) return;
    if (mode.kind === "annotation") {
      openEditor(ev.clientX, ev.clientY, index);
      return;
    }
    if (mode.kind === "stop") {
      send("mark.stop", { price: round2(price) });
      disarm();
      return;
    }
    if (mode.kind === "ruler") {
      if (!pending) {
        pending = { index: index, price: round2(price) };
        setText('[data-test="mark.hint"]', HINTS.rulerSecond);
        return;
      }
      var first = pending;
      var metric = mode.metric;
      pending = null;
      send("mark.ruler", { index1: first.index, price1: first.price,
                           index2: index, price2: round2(price), metric: metric });
      disarm();
    }
  }

  /* ── 8 项的动作 ───────────────────────────────────────────────────── */

  function actAnnotation() {
    closeMenu();
    arm({ kind: "annotation" }, HINTS.annotation);
  }

  function actRuler(metric) {
    closeMenu();
    arm({ kind: "ruler", metric: metric },
        metric === "wave" ? HINTS.rulerWave : HINTS.rulerMeasure);
  }

  function actStop() {
    closeMenu();
    var stop = Number(accountOf().stop_price);
    if (isFinite(stop) && stop > 0) {
      send("mark.stop", { price: null });
      toast("已清除止损线");
      return;
    }
    arm({ kind: "stop" }, HINTS.stop);
  }

  function actIndicatorParams() {
    closeMenu();
    if (JJS.chart && typeof JJS.chart.paramsPanel === "function") {
      JJS.chart.paramsPanel();
      return;
    }
    toast("指标参数由 08 号票接入");
  }

  function actOverlay() {
    closeMenu();
    if (chartOf().overlay) {
      send("chart.overlay", { index: null });
      return;
    }
    send("chart.overlay", { index: OVERLAY_INDEX }).then(function (res) {
      var got = res && res.snapshot && res.snapshot.chart && res.snapshot.chart.overlay;
      if (res && res.ok && got && got.covered === false) toast(OVERLAY_HINT);
      return res;
    });
  }

  function actChartSettings() {
    closeMenu();
    var panel = $(SETTINGS);
    if (!panel) return;
    panel.hidden = !panel.hidden;
    syncSettings();
  }

  /** 导出结果 → 一句中文（10 号票的 `csv.export` 落地后，这里不用改）。 */
  function csvMessage(res) {
    if (res && res.ok === true) {
      var path = res.snapshot && res.snapshot.settlement && res.snapshot.settlement.csv_path;
      return path ? "已导出：" + path : "已导出交易记录 CSV";
    }
    var code = (res && res.error && res.error.code) || "";
    if (code === "NOT_IMPLEMENTED" || code === "UNKNOWN_CMD" || !res) return CSV_NOT_READY;
    var text = (res.error && res.error.text) || "";
    return text ? "导出失败：" + text : CSV_NOT_READY;
  }

  function actCsv() {
    closeMenu();
    send("csv.export", {}, { quiet: true }).then(function (res) {
      toast(csvMessage(res));
      return res;
    });
  }

  /* ── 图表设置（线宽；面板比是版式固定的只读行）────────────────────── */

  function syncSettings() {
    var panel = $(SETTINGS);
    if (!panel || panel.hidden) return;
    LINE_WIDTHS.forEach(function (w) {
      var btn = byId("chart.settings.width." + w);
      if (!btn) return;
      btn.classList.toggle("on", Math.abs(w - lineWidth) < 0.001);
      btn.setAttribute("aria-pressed", String(Math.abs(w - lineWidth) < 0.001));
    });
  }

  function setLineWidth(width) {
    var got = Number(width);
    if (!isFinite(got) || got <= 0) return;
    lineWidth = got;
    syncSettings();
    if (JJS.screens && JJS.screens.live && JJS.screens.live.render) {
      JJS.screens.live.render(snapshot());        // 重画一次（数据不动，只换线宽）
    }
  }

  /* ── 工具窗（数据全从快照 `tools` 分区来）─────────────────────────── */

  function table(host, columns, rows) {
    if (!host) return false;
    if (!rows || !rows.length) { host.innerHTML = ""; return false; }
    var html = '<table class="tools-grid"><thead><tr>' +
      columns.map(function (c) { return "<th>" + esc(c) + "</th>"; }).join("") +
      "</tr></thead><tbody>";
    rows.forEach(function (row) {
      html += "<tr>" + row.map(function (cell) {
        return "<td>" + esc(cell == null ? "—" : cell) + "</td>";
      }).join("") + "</tr>";
    });
    host.innerHTML = html + "</tbody></table>";
    return true;
  }

  /** 成交明细：**按时间倒序**（新的一笔在最上面；同一天按 `seq` 倒序）。
   *
   *  数据来自快照 `tools.trade_history`（= `trades`，票 07 落地后就有真行）。
   *  列 = 时间/动作/价格/数量/金额/费用/理由 —— 理由列的数据归票 10，这里只留位置。
   */
  function tradeRows(rows) {
    return (rows || []).slice().sort(function (a, b) {
      return (Number(b && b.seq) || 0) - (Number(a && a.seq) || 0);
    });
  }

  function renderTradeHistory(rows) {
    var list = tradeRows(rows);
    var empty = $('[data-test="tools.trade_history"]');
    if (empty) empty.hidden = list.length > 0;
    table($('[data-role="trade_history"]'), TRADE_COLUMNS,
      list.map(function (row) {
        var fees = row.fees || {};
        var fee = row.fee_total == null ? fees.total : row.fee_total;
        return [row.time || "—", row.action || "—", fixed(row.price),
                row.qty == null ? "—" : String(row.qty),
                fixed(row.amount), fixed(fee), row.reason || ""];
      }));
  }

  function renderJournal(rows) {
    var list = rows || [];
    var empty = $('[data-test="tools.journal"]');
    if (empty) empty.hidden = list.length > 0;
    table($('[data-role="journal"]'), ["序号", "时间", "动作", "价格", "理由"],
      list.map(function (row) {
        return [row.seq == null ? "—" : String(row.seq), row.time || "—",
                row.action || "—", fixed(row.price), row.reason || ""];
      }));
  }

  function renderOrigDetail(detail) {
    var d = detail || {};
    var rows = d.rows || [];
    var has = rows.length > 0;
    var empty = $('[data-test="tools.orig_detail"]');
    if (empty) empty.hidden = has;
    setText('[data-test="tools.orig_detail.head"]',
      (d.exists ? "只读" : "只读 · 文件还没有") +
      " · " + (d.path || "records\\history.ini") +
      " · 共 " + rows.length + " 条" + (d.note ? " · " + d.note : ""));
    table($('[data-role="orig_detail"]'), d.columns || [], rows);
  }

  function renderTools(snap) {
    var tools = (snap && snap.tools) || {};
    /* 窗口的开合 / 选哪一页是**本地**交互（和 `nav.tools` 一样）：快照负责给数据、
       并把「哪个窗该开」记成 `tools.open`（门与别的入口读它）。这样 4 Hz 轮询里
       一条迟到的旧快照不会把用户刚关掉的窗又拉回来。 */
    activatePane(pane);
    renderTradeHistory(tools.trade_history);
    renderJournal(tools.journal);
    renderOrigDetail(tools.orig_detail);
  }

  function activatePane(name) {
    var win = $(TOOLS);
    if (win) win.hidden = !name;
    $$(".tools-tabs button").forEach(function (btn) {
      btn.setAttribute("aria-selected",
        String(!!name && btn.getAttribute("data-id") === "tools." + name));
    });
    $$(".tools-pane").forEach(function (paneEl) {
      paneEl.hidden = paneEl.getAttribute("data-pane") !== name;
    });
  }

  function selectPane(name) {
    pane = name;
    activatePane(name);
    send("tools.open", { name: name });
  }

  function closeTools() {
    pane = null;
    activatePane(null);
    send("tools.close", {});
  }

  /* ── 下单框（07）：点 B/M/X/C 或操作条 → `order.open` → 快照 `dialogs.order` ── */

  function orderEl() { return $(ORDER); }

  function orderVisible() {
    var el = orderEl();
    return !!(el && !el.hidden);
  }

  /** 当前那一单（快照里的 `dialogs.order`；界面不自己记一份真相）。 */
  function orderPayload() {
    var dialogs = (snapshot() || {}).dialogs || {};
    return dialogs.order || null;
  }

  function setOrderError(text) {
    setText('[data-test="order.error"]', text || "");
  }

  function maxHint(side, maxQty) {
    var n = Number(maxQty);
    if (!isFinite(n) || n <= 0) return "";
    return (ORDER_MAX[side] || "最多可") + " " + String(Math.round(n)) + " 股";
  }

  /** 按快照画这一单：开/关、默认数量与价格、框内错误、能不能提交。
   *  默认值只在**新开的一单**（`seq` 变了）时回填 —— 4 Hz 轮询不能擦掉用户输入。 */
  function renderOrder(snap) {
    var el = orderEl();
    if (!el) return;
    var payload = (snap && snap.dialogs && snap.dialogs.order) || null;
    if (!payload) {
      el.hidden = true;
      orderSeq = null;
      setOrderError("");
      return;
    }
    el.hidden = false;
    var side = String(payload.side || "");
    var blocked = !!payload.blocked;
    setText('[data-test="order.title"]',
      "下单 · " + (payload.label || ORDER_SIDE[side] || ""));
    setText('[data-test="order.max_qty"]', maxHint(side, payload.max_qty));
    if (payload.seq !== orderSeq) {
      orderSeq = payload.seq;
      var qty = byId("order.qty");
      var price = byId("order.price");
      if (qty) qty.value = payload.qty == null ? "" : String(payload.qty);
      if (price) {
        price.value = payload.price == null ? "" : fixed(payload.price);
      }
      if (qty && !blocked) { qty.focus(); qty.select(); }
    }
    /* 框里的原因：`order.open` 被拒（根本下不了）与 `order.submit` 被拒（填错了）同一处说 */
    setOrderError(payload.error ? String(payload.error.text || "") : "");
    var reason = payload.error ? String(payload.error.text || "") : "";
    var submit = byId("order.submit");
    if (submit) {
      submit.disabled = blocked;
      if (blocked && reason) submit.title = reason;
      else submit.removeAttribute("title");
    }
    ["order.qty", "order.price"].forEach(function (id) {
      var input = byId(id);
      if (!input) return;
      input.disabled = blocked;
      if (blocked && reason) input.title = reason;
      else input.removeAttribute("title");
    });
  }

  /** 提交：数量/价格按框里填的走（成交价就是这个价，`docs/04` §2.1）。 */
  function orderSubmit() {
    var payload = orderPayload();
    if (!payload || !orderVisible()) return Promise.resolve(null);
    var qty = byId("order.qty");
    var price = byId("order.price");
    var args = { side: payload.side };
    if (qty) args.qty = qty.value;
    if (price) {
      var typed = String(price.value == null ? "" : price.value).trim();
      /* 价格没动过 → 交回 `bar.close` 的原值（框里只显示 2 位小数，口径照 v1：
         缺省价 = 当前收盘，不因为我们显示成了 37.16 就少付那 0.0000001） */
      args.price = (typed === fixed(payload.price)) ? payload.price : typed;
    }
    return send("order.submit", args, { quiet: true }).then(function (res) {
      if (res && res.ok) return res;
      /* 命令没到内核（连不上）时快照不会变，这里补一句，框仍然开着 */
      var err = (res && res.error) || null;
      setOrderError((err && err.text) || ORDER_LOST);
      return res;
    });
  }

  /** 取消/关闭：只把框收掉，**不产生成交、不动账**（内核 `order.cancel`）。 */
  function orderCancel() {
    if (!orderPayload()) return Promise.resolve(null);
    setOrderError("");
    orderSeq = null;
    return send("order.cancel", {}, { quiet: true });
  }

  /** 开一单（`B/M/X/C` 与操作条按钮最后都到这里：app.js 对两者都发 `order.open`）。 */
  function openOrder(side) {
    var name = String(side || "");
    if (!ORDER_SIDE[name]) return Promise.resolve(null);
    return send("order.open", { side: name }, { quiet: true }).then(function (res) {
      if (res && res.ok) return res;
      /* 框没开成（做空关闭 / 到期 / 没有可平的仓）：原因由快照里的 `dialogs.order.error`
         或者这一条错误说；这里再兜一次，保证提示不丢。 */
      var err = (res && res.error) || null;
      if (err && err.text && !orderPayload()) toast(err.text);
      return res;
    });
  }

  /* ── 买入时的止损提示（设置项 `set_stop_on_buy` 决定提示不提示）────── */

  function renderStopHint() {
    var row = $(STOP_HINT);
    if (!row) return;
    if (!stopPrompt) { row.hidden = true; return; }
    setText('[data-test="stop.hint"]',
      "已按「买入时设止损」把止损设在 " + fixed(stopPrompt.price) +
      "；成交后图上会画出止损线");
    row.hidden = false;
  }

  function promptStopOnBuy() {
    var stop = Number(accountOf().stop_price);
    var wanted = !!settingsOf().set_stop_on_buy;
    if (!isFinite(stop) || stop <= 0 || !wanted) return;
    stopPrompt = { price: stop };
    renderStopHint();
  }

  /** 止损位没了 / 设置关了 → 那条提示也不该留着（提示跟着状态走）。 */
  function syncStopPrompt() {
    if (!stopPrompt) return;
    var stop = Number(accountOf().stop_price);
    if (!isFinite(stop) || stop <= 0 || !settingsOf().set_stop_on_buy) {
      stopPrompt = null;
      renderStopHint();
    }
  }

  /* ── 图例（尺子 / 止损 / 大盘对照的读数都在快照里）────────────────── */

  function overlayLegend(overlay) {
    if (!overlay) return "";
    if (!overlay.covered) return "大盘对照 · 无覆盖";
    var first = Number(overlay.first), last = Number(overlay.last);
    var pct = (last - 1) * 100;
    return "大盘对照 · " + (overlay.label || overlay.index) + " " +
      first.toFixed(4) + " → " + last.toFixed(4) +
      "（" + (pct > 0 ? "+" : "") + pct.toFixed(2) + "%）";
  }

  function renderLegend(snap) {
    var chart = (snap && snap.chart) || {};
    var account = (snap && snap.account) || {};
    setText('[data-test="chart.ruler"]', chart.ruler ? String(chart.ruler.label || "") : "");
    var stop = Number(account.stop_price);
    setText('[data-test="chart.stop"]', isFinite(stop) && stop > 0 ? "止损 " + fixed(stop) : "");
    setText('[data-test="chart.overlay"]', overlayLegend(chart.overlay));
  }

  /* ── 每次应用快照后跑一遍 ─────────────────────────────────────────── */

  function afterRender(snap) {
    if (!snap) return;
    renderTools(snap);
    renderLegend(snap);
    renderOrder(snap);
    syncStopPrompt();
    renderStopHint();
    syncMenuLabels();
  }

  /* ── 事件装配 ─────────────────────────────────────────────────────── */

  function on(id, fn) { if (JJS.on) JJS.on(id, fn); }

  function installEvents() {
    var wrap = $(WRAP);
    if (wrap) {
      wrap.addEventListener("contextmenu", function (ev) {
        ev.preventDefault();                        // 右键菜单是我们自己的
        disarm();
        openChart(ev.clientX, ev.clientY);
      });
      wrap.addEventListener("mousedown", function (ev) {
        if (ev.button === 2) ev.preventDefault();
      });
    }
    /* 取点只认画布本身：点在它的浮层（菜单/输入框/提示条/设置）上不算点 K 线 */
    var canvas = document.querySelector("svg.chart-svg");
    if (canvas) canvas.addEventListener("click", onChartClick);
    /* 点空白关菜单：**不** preventDefault/stopPropagation —— 后续点击照常生效 */
    document.addEventListener("click", function (ev) {
      var el = menuEl();
      if (!el || el.hidden) return;
      var inside = ev.target && ev.target.closest && ev.target.closest(MENU);
      if (!inside) closeMenu();
    });
    /* Esc：先收界面上的浮层（捕获阶段，抢在 app.js 的「回主界面」前面） */
    document.addEventListener("keydown", function (ev) {
      if (ev.key !== "Escape") return;
      /* 下单框在最上层：Esc 只关框（内核 order.cancel，不产生成交） */
      if (orderVisible()) {
        ev.preventDefault();
        ev.stopPropagation();
        orderCancel();
        return;
      }
      var win = $(TOOLS);
      var toolsOpen = !!(win && !win.hidden);
      var hot = menuOpen() || modeOpen() || editIndex != null
        || (($(SETTINGS) || {}).hidden === false) || toolsOpen;
      if (!hot) return;
      ev.preventDefault();
      ev.stopPropagation();
      if (toolsOpen && !menuOpen() && !modeOpen()) { closeTools(); return; }
      closeMenu();
      var panel = $(SETTINGS);
      if (panel && !panel.hidden) { panel.hidden = true; return; }
      disarm();
      if (toolsOpen) closeTools();
    }, true);

    /* 下单框开着时：Enter 提交、Esc（上面那条）取消，其余键不再传给 app.js ——
       否则框还开着就按 B 会在下面又开一单（一次点击变两次操作）。 */
    document.addEventListener("keydown", function (ev) {
      if (!orderVisible()) return;
      if (ev.key === "Enter") {
        ev.preventDefault();
        ev.stopPropagation();
        orderSubmit();
        return;
      }
      if (ev.key !== "Escape") ev.stopPropagation();
    }, true);
  }

  function installHandlers() {
    MENU_ITEMS.forEach(function (id) {
      var btn = byId(id);
      if (btn) { btn.disabled = false; btn.removeAttribute("title"); }
    });
    on("menu.annotation", actAnnotation);
    on("menu.ruler.wave", function () { actRuler("wave"); });
    on("menu.ruler.measure", function () { actRuler("measure"); });
    on("menu.stop", actStop);
    on("menu.indicator.params", actIndicatorParams);
    on("menu.overlay", actOverlay);
    on("menu.chart.settings", actChartSettings);
    on("menu.csv", actCsv);

    on("mark.save", saveEditor);
    on("mark.cancel", closeEditor);
    on("mark.hint.cancel", function () { closeMenu(); disarm(); });
    on("chart.settings.close", function () {
      var panel = $(SETTINGS);
      if (panel) panel.hidden = true;
    });
    LINE_WIDTHS.forEach(function (w) {
      on("chart.settings.width." + w, function () { setLineWidth(w); });
    });

    TOOL_NAMES.forEach(function (name) {
      on("tools." + name, function () { selectPane(name); });
    });
    on("tools.close", closeTools);
    /* 「工具」入口：app.js 先按本地开关把窗翻开/收起，这里补上「开哪一页」 */
    on("nav.tools", function () {
      var win = $(TOOLS);
      if (!win) return;
      if (win.hidden) closeTools();
      else selectPane(pane || TOOL_NAMES[0]);
    });
    on("order.stop_hint.close", function () { stopPrompt = null; renderStopHint(); });
    on("order.buy", promptStopOnBuy);

    /* 07 下单框：提交 / 取消 / 点遮罩=取消（关闭对话框不产生成交） */
    on("order.submit", orderSubmit);
    on("order.cancel", orderCancel);
    var shell = orderEl();
    if (shell) {
      shell.addEventListener("click", function (ev) {
        if (ev.target === shell) orderCancel();      // 点框外（遮罩）= 关闭
      });
    }

    var input = byId("mark.editor");
    if (input) {
      input.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") { ev.preventDefault(); saveEditor(); }
        if (ev.key === "Escape") { ev.preventDefault(); closeEditor(); disarm(); }
        ev.stopPropagation();
      });
    }
  }

  function install() {
    installEvents();
    installHandlers();
    if (JJS.afterRender) {
      var previous = JJS.afterRender;
      JJS.afterRender = function (snap) { previous(snap); afterRender(snap); };
    } else {
      JJS.afterRender = afterRender;
    }
  }

  JJS.menu = {
    openChart: openChart,
    closeAll: function () {
      closeMenu();
      disarm();
      var panel = $(SETTINGS);
      if (panel) panel.hidden = true;
    },
    closeChart: closeMenu,
    /* 07 的下单框（键位与操作条按钮最后都走 `openOrder` → `order.open`） */
    openOrder: openOrder,
    orderSubmit: orderSubmit,
    orderCancel: orderCancel,
    orderPayload: orderPayload,
    renderOrder: renderOrder,
    /* 10 的理由气泡留位 */
    openNote: function (/* seq */) { /* 10 */ },
    confirm: function (/* opts */) { /* 04/09：screens.live.js 会接上 */ },
    /* 票 13 的公开面（门与别的票按名字用） */
    arms: function () { return mode ? mode.kind : null; },
    pending: function () { return pending ? { index: pending.index, price: pending.price } : null; },
    stopPrompt: function () { return stopPrompt ? { price: stopPrompt.price } : null; },
    csvMessage: csvMessage,
    chartLineWidth: function () { return lineWidth; },
    setLineWidth: setLineWidth,
    overlayLegend: overlayLegend,
    renderTools: renderTools,
    promptStopOnBuy: promptStopOnBuy
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();

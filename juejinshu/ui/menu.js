/* menu.js · 右键层 / 工具窗 / 标注·尺子·止损·大盘对照 / 图表设置 / 画线八项
   ============================================================================
   `docs/02` §7.3：右键 18 项 —— 文字标注 · 波段尺 · 量度尺 · 止损线 · 指标参数 ·
   大盘对照 · 图表设置 · 导出 CSV；画线八项（水平线 / 垂直线 / 线段 / 射线 / 趋势线 /
   通道线 / 矩形 / 黄金分割）+ 删除 + 撤销（`adr/0014`，两列排版）。
   PC 用 `contextmenu`；平板改长按是同一份菜单定义（本期只写 PC 分支）。

   分工（一份真相在快照里，界面不自己记）：
   * 点图 → 算出「第几根 / 什么价」（`JJS.chart.indexAt/priceAt`），发命令；
   * 标注 / 尺子 / 止损 / 大盘对照的**结果**由 `chart.annotations/ruler`、
     `account.stop_price`、`chart.overlay` 回来，`chart.js` 照它画；
   * 画线的**结果**由 `chart.drawings` 回来（`draw.add/delete/undo` 只负责改内核状态），
     撤销栈深度也在快照里（`chart.undo_depth`）—— 界面不自己记一份；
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
  /* 票 10：理由气泡（`dialogs.note`）与图上标记 */
  var NOTE = '[data-id="note.bubble"]';
  var MARKER = '[data-id="chart.marker"]';
  var NOTE_EMPTY = "添加理由";
  var NOTE_GAP = 8;                        // 气泡锚在标记下方 8px（docs/02 §4）

  var MENU_ITEMS = ["menu.annotation", "menu.ruler.wave", "menu.ruler.measure",
                    "menu.stop", "menu.indicator.params", "menu.overlay",
                    "menu.chart.settings", "menu.csv"];
  /* 票 11：画线八项 + 删除 + 撤销（`adr/0014`）。八项的 kind 是**内核认的字面值**
     （`chart.drawings[].kind`），点数是那一项要用户点几下取够点。 */
  var DRAW_NEED = { horizontal: 1, vertical: 1, segment: 2, ray: 2, trend: 2,
                    channel: 3, rect: 2, golden: 2, polyline: 2 };
  var DRAW_ITEMS = ["horizontal", "vertical", "segment", "ray", "trend", "channel",
                    "rect", "golden", "polyline"];
  DRAW_ITEMS.forEach(function (kind) { MENU_ITEMS.push("menu.draw." + kind); });
  MENU_ITEMS.push("menu.draw.delete", "menu.draw.undo");
  var TOOL_NAMES = ["trade_history", "journal", "orig_detail"];
  /* 默认指数 = 深证成指（`adr/0025`）：离线包里 2000-01-04…2026-02-27 共 6,330 根，
     训练窗口（几乎都在 2019-11-29 之后）画得出对照线；上证只有 705 根、止于 2019-11-29。
     右键层仍是 8 项、不加选择器；命令层 `chart.overlay {index}` 仍可按代码开任意指数。 */
  var OVERLAY_INDEX = "sz399001";
  var OVERLAY_HINT = "这一段的指数行情不完整，画不了对照线";
  var OVERLAY_INDEXES = [
    { code: "sz399001", label: "深证成指" },
    { code: "sh000001", label: "上证指数" },
    { code: "sz399006", label: "创业板指" },
    { code: "sz399300", label: "沪深300" },
    { code: "sz399005", label: "中小板指" }
  ];
  var OVERLAY_PANEL = '[data-id="chart.overlay.panel"]';
  var CSV_NOT_READY = "导出功能未就绪";
  var CSV_PREFIX = "已导出：";             // 与内核提示条同一句（票 10）
  var LINE_WIDTHS = [1, 1.5, 2];
  var HINTS = {
    annotation: "点一根 K 线，写下这一根的标注",
    rulerWave: "先点起点，再点终点：量这一段的价格差 / 涨跌幅 / 根数",
    rulerMeasure: "先点起点，再点终点：量这一段的价差 / 幅度",
    rulerSecond: "再点一下终点（右键或 Esc 取消）",
    stop: "点图上的价位设为止损线",
    draw: "在图上点一下取点（右键或 Esc 取消）"
  };
  var DRAW_DONE = {
    horizontal: "已画一条水平线", vertical: "已画一条垂直线",
    segment: "已画一条线段", ray: "已画一条射线", trend: "已画一条趋势线",
    channel: "已画一条通道线", rect: "已画一个矩形",
    golden: "已画黄金分割（0.236 / 0.382 / 0.5 / 0.618 / 1）"
  };

  /* 07 的下单框：标题与「最多可…」的短标签（`action` 的四字名在内核，不在这里） */
  var ORDER_SIDE = { buy: "买入", sell: "卖出", short: "开空", cover: "平空" };
  var ORDER_MAX = { buy: "最多可买", sell: "最多可卖", short: "最多可开空", cover: "最多可平空" };
  var ORDER_LOST = "内核连接中断，这次操作没有生效";
  /* 票 10：下单框里的四档仓位。框内 `1/2/3/4` 就是这四档；框外 `1/2/4` 仍是播放速度，
     `3` 在框外保持空闲（不新占键，`docs/03` §6 的 12 组键位总数不动）。 */
  var GEARS = [
    { id: "order.frac.1", key: "1", fraction: 0.25, label: "1/4 仓" },
    { id: "order.frac.2", key: "2", fraction: 0.5, label: "1/2 仓" },
    { id: "order.frac.3", key: "3", fraction: 0.75, label: "3/4 仓" },
    { id: "order.frac.4", key: "4", fraction: 1, label: "全仓" }
  ];
  var GEAR_KEYS = { "1": 0.25, "2": 0.5, "3": 0.75, "4": 1 };
  /* 算得出来时那一行放这句（框里的操作提示），算不出来时换成原因 */
  var GEAR_HINT = "按 1/2/3/4 换档，数量按档位重算";
  /* 交易记录表的列（理由列的数据归票 10，这里只留位置） */
  var TRADE_COLUMNS = ["时间", "动作", "价格", "数量", "金额", "费用", "理由"];

  /* 交互态（都不落盘：重启后由快照重新给） */
  var mode = null;        // null | {kind:"annotation"} | {kind:"ruler",metric} | {kind:"stop"} | {kind:"draw",tool,need}
  var pending = null;     // 尺子的第一个点 {index, price}
  var drawPoints = [];    // 画线已经取到的点（多点工具用；`arm()` 会清空）
  var editIndex = null;   // 标注正在编辑的那一根
  var lineWidth = 1;      // 图表设置里的线宽（只影响这张图）
  var stopPrompt = null;  // 买入时的止损提示 {price}
  var pane = null;        // 工具窗当前那一页（本地交互；快照只给数据）
  var orderSeq = null;    // 上一次填进输入框的那一单的 seq（轮询不回填用户输入）
  var gear = 1;           // 这一单选的是哪一档（本地交互态；股数的真相在 `dialogs.plan`）
  var planTicket = 0;     // 预估请求的号：迟到的旧结果不许盖掉新档位
  var qtyTouched = false; // 用户手改过数量：在飞的预估不许把他敲的字擦掉
  var noteEditKey = null; // 上一次回填理由输入框的「seq:编辑态」（同 orderSeq，防轮询擦字）

  function $(sel) { return document.querySelector(sel); }
  function byId(id) { return document.querySelector('[data-id="' + id + '"]'); }
  function $$(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }
  function setText(sel, text) {
    var el = $(sel);
    if (el && el.textContent !== text) el.textContent = text;
  }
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

  /* 下单框里的默认价（票 20）：内核在 `dialogs.order.price_text` 里按 `core/format.py`
     算好了（≥1 元两位、<1 元三位）；界面照印，也照它判「用户有没有改价」。
     老快照没有 `price_text` 才退回两位（只影响显示，不动数）。 */
  function orderPriceText(payload) {
    if (payload && payload.price_text != null) return String(payload.price_text);
    return fixed(payload ? payload.price : null);
  }
  /** 焦点在输入框里：这时 `1/2/3/4` 是打字，不是选档（票 10）。 */
  function isTyping(ev) {
    var tag = (ev && ev.target && ev.target.tagName ? ev.target.tagName : "").toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
  }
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
    drawPoints = [];
    closeEditor();
    var bar = $(HINT);
    setText('[data-test="mark.hint"]', hintText || "点图上的一根 K 线");
    if (bar) bar.hidden = false;
  }

  function disarm() {
    mode = null;
    pending = null;
    drawPoints = [];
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
    if (!JJS.chart) return;
    var index = JJS.chart.indexAt(ev.clientX);
    var price = JJS.chart.priceAt(ev.clientY);
    if (index == null || price == null) return;
    /* P2：触摸的取点归 `draw.js` —— 手势层在 `pointerup` 里提交，浏览器随后还会补一个合成
       `click`；不挡住的话「一下点出两个顶点 / 一条线画两次」。装填态之外的模式（标注/尺子/止损）
       仍走这条 click 路，PC 一律不受影响。 */
    if (document.body.dataset.touch === "true"
        && JJS.draw && JJS.draw.isArmed && JJS.draw.isArmed()) return;
    /* P2：装填态归 `draw.js`（右键层与工具轨共用一台机器）。鼠标这条路上没有手势层，
       取点就从这里喂给它 —— 与触摸那一路是同一个 `feedPoint`，不写第二套。 */
    if (JJS.draw && JJS.draw.isArmed && JJS.draw.isArmed()) {
      JJS.draw.feedPoint(index, price);
      return;
    }
    if (!mode) return;
    if (mode.kind === "annotation") {
      openEditor(ev.clientX, ev.clientY, index);
      return;
    }
    if (mode.kind === "stop") {
      send("mark.stop", { price: round2(price) });
      disarm();
      return;
    }
    if (mode.kind === "draw") {
      /* 取点：够了就发 `draw.add`（种类 + 数控在内核，界面只负责收集点位） */
      var need = mode.need || 1;
      drawPoints.push({ index: index, price: round2(price) });
      if (drawPoints.length < need) {
        setText('[data-test="mark.hint"]',
          "再点第 " + (drawPoints.length + 1) + " 个点（共 " + need + " 个；右键或 Esc 取消）");
        return;
      }
      var points = drawPoints.slice();
      var tool = mode.tool;
      drawPoints = [];
      disarm();
      send("draw.add", { kind: tool, points: points }).then(function (res) {
        if (res && res.ok) toast(DRAW_DONE[tool] || "已画线");
        else toast(((res && res.error && res.error.text) || "画线没画上"));
        return res;
      });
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

  function actOverlay(code) {
    closeMenu();
    var target = typeof code === "string" && code ? code : null;
    if (!target) {
      if (chartOf().overlay) {
        send("chart.overlay", { index: null });
        return;
      }
      target = OVERLAY_INDEX;
    } else if (chartOf().overlay && chartOf().overlay.index === target) {
      send("chart.overlay", { index: null });
      return;
    }
    send("chart.overlay", { index: target }).then(function (res) {
      var got = res && res.snapshot && res.snapshot.chart && res.snapshot.chart.overlay;
      if (res && res.ok && got && got.covered === false) toast(OVERLAY_HINT);
      else if (res && !res.ok && res.error && res.error.text) toast(res.error.text);
      return res;
    });
  }

  function renderOverlayPanel(snap) {
    var ov = (snap && snap.chart && snap.chart.overlay) || null;
    var activeCode = ov && ov.index ? String(ov.index) : "";
    var activeLabel = ov && ov.label ? String(ov.label) : "对比";
    var menuBtn = byId("chart.overlay.menu");
    if (menuBtn) {
      var on = !!activeCode;
      if (menuBtn.classList.contains("on") !== on) menuBtn.classList.toggle("on", on);
      var lbl = menuBtn.querySelector('[data-test="chart.overlay_label"]');
      var wantLbl = on ? activeLabel : "对比";
      if (lbl && lbl.textContent !== wantLbl) lbl.textContent = wantLbl;
    }
    OVERLAY_INDEXES.forEach(function (item) {
      var btn = byId("chart.overlay.index." + item.code);
      if (!btn) return;
      var active = activeCode === item.code;
      var pressed = active ? "true" : "false";
      if (btn.getAttribute("aria-pressed") !== pressed) btn.setAttribute("aria-pressed", pressed);
      if (btn.classList.contains("on") !== active) btn.classList.toggle("on", active);
    });
    var anchorBtn = byId("chart.overlay.anchor");
    if (anchorBtn && JJS.chart && JJS.chart.overlayAnchor) {
      var am = JJS.chart.overlayAnchor();
      var wantAnchor = am === "start" ? "起点固定" : "视口对齐";
      if (anchorBtn.textContent !== wantAnchor) anchorBtn.textContent = wantAnchor;
    }
    var closeBtn = byId("chart.overlay.close");
    if (closeBtn && closeBtn.disabled !== !activeCode) {
      closeBtn.disabled = !activeCode;
      if (!activeCode) closeBtn.title = "当前未开启大盘对照";
      else closeBtn.removeAttribute("title");
    }
    var alphaEl = document.querySelector('[data-test="chart.overlay_alpha"]');
    if (alphaEl) {
      var st = JJS.chart && JJS.chart.overlayStats ? JJS.chart.overlayStats() : null;
      var wantAlpha = "未开启对照";
      var isUp = false, isDown = false;
      if (st) {
        var ap = Number(st.alphaPct);
        wantAlpha = "标的 " + (st.stockPct >= 0 ? "+" : "") + st.stockPct.toFixed(2) + "%"
          + " · 指数 " + (st.indexPct >= 0 ? "+" : "") + st.indexPct.toFixed(2) + "%"
          + " · 超额 α " + (ap >= 0 ? "+" : "") + ap.toFixed(2) + "%";
        isUp = ap > 0; isDown = ap < 0;
      } else if (ov && ov.covered === false) {
        wantAlpha = ov.note || OVERLAY_HINT;
      }
      if (alphaEl.textContent !== wantAlpha) alphaEl.textContent = wantAlpha;
      if (alphaEl.classList.contains("up") !== isUp) alphaEl.classList.toggle("up", isUp);
      if (alphaEl.classList.contains("down") !== isDown) alphaEl.classList.toggle("down", isDown);
    }
  }

  function actChartSettings() {
    closeMenu();
    var panel = $(SETTINGS);
    if (!panel) return;
    panel.hidden = !panel.hidden;
    syncSettings();
  }

  /** 导出结果 → 一句中文（`csv.export` 的落盘路径：复盘态在 `settlement.csv_path`，
   *  训练中只有内核提示条里的「已导出：<路径>」—— 两处读同一个值，说法也就一致）。 */
  function csvMessage(res) {
    if (res && res.ok === true) {
      var snap = res.snapshot || {};
      var path = (snap.settlement && snap.settlement.csv_path) || "";
      if (!path) {
        var pushed = (snap.ui && snap.ui.toast && snap.ui.toast.text) || "";
        if (String(pushed).indexOf(CSV_PREFIX) === 0) path = String(pushed).slice(CSV_PREFIX.length);
      }
      return path ? CSV_PREFIX + path : "已导出交易记录 CSV";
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

  /* ── 票 11：画线八项 + 删除 + 撤销 ───────────────────────────────────
     八项各自只做一件事：`arm()` 进取点态，`onChartClick` 收够点后发 `draw.add`。
     结果全在快照里（`chart.drawings` / `chart.undo_depth`），`chart.js` 照它画。 */

  function actDraw(tool) {
    var kind = String(tool || "");
    closeMenu();
    /* P2：装填状态只有一份，在 `draw.js`（工具轨与右键层共用一台机器，`adr/0018` 决定 1）。
       它没装（脚本没加载）时才退回本文件这套取点态 —— 别把 PC 的画线一起赔进去。 */
    if (JJS.draw && JJS.draw.arm) { JJS.draw.arm(kind); return; }
    if (!DRAW_NEED[kind]) return;
    arm({ kind: "draw", tool: kind, need: DRAW_NEED[kind] }, HINTS.draw);
  }

  /** 删除最近一条（`draw.delete` 不带 id 就是最近一条；`adr/0014` 不做二次确认）。 */
  function actDrawDelete() {
    closeMenu();
    send("draw.delete", {}, { quiet: true }).then(function (res) {
      if (res && res.ok) {
        var left = ((res.snapshot || snapshot() || {}).chart || {}).drawings || [];
        toast(left.length ? "已删掉最近一条画线" : "画线删完了");
      } else {
        toast(((res && res.error && res.error.text) || "没有可删的画线"));
      }
      return res;
    });
  }

  /** 撤销上一步（加一条或删一条；栈 20 步在内核里）。 */
  function actDrawUndo() {
    closeMenu();
    send("draw.undo", {}, { quiet: true }).then(function (res) {
      toast(res && res.ok ? "已撤销一步"
                          : ((res && res.error && res.error.text) || "没有可撤销的画线操作"));
      return res;
    });
  }

  /* ── 票 10：买卖点理由气泡（`docs/02` §7.2 的四态）─────────────────────
     折叠（三角 + 有理由时的圆点）→ 点标记展开 → 再点/点空白收起 → 双击进编辑。
     状态全在快照的 `dialogs.note = {seq, text, editing}` 里（界面不自己记真相）：
       * 单击标记：`note.open {seq}`（已开着就 `note.close` = 收起）
       * 双击标记：`note.open {seq, editing:true}`（气泡里变输入框）
       * 保存：`note.save {seq, text}`；取消：再发一次 `note.open {seq}` 回到看的那一态
       * 点空白 / Esc：`note.close`
     理由只有一份（`adr/0005`）：写进那笔成交的 `reason`，图上圆点、交易日志、
     CSV、结算右卡读的都是它。 */

  function notePayload() {
    return ((snapshot() || {}).dialogs || {}).note || null;
  }

  function markerFor(seq) {
    var nodes = $$(MARKER);
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].getAttribute("data-seq") === String(seq)) return nodes[i];
    }
    return null;
  }

  /** 把气泡摆在标记**下方** 8px（放不下就翻到上方）；标记不在窗口里就贴着图左上。
      票 10：原来在上方 18px —— 标记现在吊在 K 线下沿外面，气泡跟着往下走，
      点开时不遮住刚看的那根 K 线。 */
  function placeBubble(payload) {
    var bubble = $(NOTE);
    var wrap = $(WRAP);
    if (!bubble || !wrap) return;
    bubble.hidden = false;
    var host = wrap.getBoundingClientRect();
    var box = bubble.getBoundingClientRect();
    var marker = markerFor(payload && payload.seq);
    var mbox = marker ? marker.getBoundingClientRect() : null;
    var anchorX = mbox ? (mbox.left + mbox.width / 2) : (host.left + 90);
    var anchorY = mbox ? mbox.bottom : (host.top + host.height * 0.45);
    var left = Math.max(8, Math.min(anchorX - box.width / 2,
                                     Math.max(8, window.innerWidth - box.width - 8)));
    var top = anchorY + NOTE_GAP;
    if (top + box.height > window.innerHeight - 8) {
      /* 下方放不下就翻到标记上面 —— 要留出整个命中区再过 8px，
         否则气泡会盖住标记，用户「再点一次收起」的那一下会点在气泡上。 */
      top = Math.max(8, anchorY - box.height - NOTE_GAP
                        - (mbox ? mbox.height : 0));
    }
    bubble.style.left = left + "px";
    bubble.style.top = top + "px";
  }

  /** 按快照画气泡：没有 `dialogs.note` 就整条藏起来。 */
  function renderNote(snap) {
    var bubble = $(NOTE);
    if (!bubble) return;
    var payload = (snap && snap.dialogs && snap.dialogs.note) || null;
    if (!payload) {
      bubble.hidden = true;
      bubble.setAttribute("data-editing", "0");
      noteEditKey = null;
      return;
    }
    var editing = !!payload.editing;
    var text = String(payload.text == null ? "" : payload.text);
    bubble.setAttribute("data-editing", editing ? "1" : "0");
    var view = bubble.querySelector('[data-test="note.reason"]');
    if (view) {
      view.textContent = text || NOTE_EMPTY;      // 空理由点开显示「添加理由」
      view.hidden = editing;
      view.classList.toggle("dim", !text);
    }
    var input = byId("note.editor");
    if (input) {
      input.hidden = !editing;
      input.disabled = !editing;
      var key = String(payload.seq) + ":" + (editing ? "1" : "0");
      if (editing && key !== noteEditKey) {
        noteEditKey = key;                        // 4 Hz 轮询不许擦掉用户正在敲的字
        input.value = text;
        input.focus();
        input.select();
      }
      if (!editing) noteEditKey = null;
    }
    var actions = bubble.querySelector(".modal-actions");
    if (actions) actions.hidden = !editing;
    placeBubble(payload);
  }

  function openNote(seq, editing) {
    var args = { seq: Number(seq) };
    if (editing) args.editing = true;
    return send("note.open", args, { quiet: true });
  }

  function closeNote() {
    if (!notePayload()) return Promise.resolve(null);
    return send("note.close", {}, { quiet: true });
  }

  function saveNote() {
    var payload = notePayload();
    if (!payload) return Promise.resolve(null);
    var input = byId("note.editor");
    var text = input ? String(input.value == null ? "" : input.value) : "";
    return send("note.save", { seq: payload.seq, text: text }, { quiet: true });
  }

  /** 取消编辑 = 回到「看」的那一态（气泡留着，理由一个字都没改）。 */
  function cancelNote() {
    var payload = notePayload();
    if (!payload) return Promise.resolve(null);
    return openNote(payload.seq, false);
  }

  /** 点标记：开着同一条就收起，否则展开（双击的编辑态由 dblclick 那条接手）。 */
  function toggleNote(seq) {
    var payload = notePayload();
    if (payload && String(payload.seq) === String(seq)) return closeNote();
    return openNote(seq, false);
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
   *  列 = 时间/动作/价格/数量/金额/费用/理由 + 操作（票 10：每行一个「删」按钮，
   *  `data-id="trade.delete"` + `data-seq`；理由跟着那一笔一起消失，`adr/0005`）。
   */
  function tradeRows(rows) {
    return (rows || []).slice().sort(function (a, b) {
      return (Number(b && b.seq) || 0) - (Number(a && a.seq) || 0);
    });
  }

  /** 一行的「删」按钮（克隆模板；模板里那份是 DOM 里唯一的一个 `trade.delete`）。 */
  function deleteButton(seq) {
    var tpl = document.getElementById("tpl-trade-delete");
    var node = (tpl && tpl.content && tpl.content.firstElementChild)
      ? tpl.content.firstElementChild.cloneNode(true) : null;
    if (!node) {
      node = document.createElement("button");
      node.className = "btn-quiet small";
      node.setAttribute("data-id", "trade.delete");
      node.setAttribute("title", "删掉这一笔（理由一起删掉）");
      node.textContent = "删";
    }
    node.setAttribute("data-seq", String(seq == null ? "" : seq));
    return node;
  }

  function renderTradeHistory(rows) {
    var list = tradeRows(rows);
    var empty = $('[data-test="tools.trade_history"]');
    if (empty) empty.hidden = list.length > 0;
    var host = $('[data-role="trade_history"]');
    if (!host) return;
    host.innerHTML = "";
    if (!list.length) return;
    var table = document.createElement("table");
    table.className = "tools-grid";
    var head = document.createElement("thead");
    var headRow = document.createElement("tr");
    TRADE_COLUMNS.concat(["操作"]).forEach(function (name) {
      var th = document.createElement("th");
      th.textContent = name;
      headRow.appendChild(th);
    });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = document.createElement("tbody");
    list.forEach(function (row) {
      var fees = row.fees || {};
      var fee = row.fee_total == null ? fees.total : row.fee_total;
      var cells = [row.time || "—", row.action || "—", JJS.priceText(row.price),
                   row.qty == null ? "—" : String(row.qty),
                   fixed(row.amount), fixed(fee), row.reason || ""];
      var tr = document.createElement("tr");
      cells.forEach(function (text) {
        var td = document.createElement("td");
        td.textContent = String(text);
        tr.appendChild(td);
      });
      var action = document.createElement("td");
      action.appendChild(deleteButton(row.seq));
      tr.appendChild(action);
      body.appendChild(tr);
    });
    table.appendChild(body);
    host.appendChild(table);
  }

  function renderJournal(rows) {
    var list = rows || [];
    var empty = $('[data-test="tools.journal"]');
    if (empty) empty.hidden = list.length > 0;
    table($('[data-role="journal"]'), ["序号", "时间", "动作", "价格", "理由"],
      list.map(function (row) {
        return [row.seq == null ? "—" : String(row.seq), row.time || "—",
                row.action || "—", JJS.priceText(row.price), row.reason || ""];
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

  /* ── 票 10：四档仓位（股数只问票 09 的 `order.plan`，界面不自己算）────────── */

  /** 票 09 算出来的那一份预估（快照 `dialogs.plan`；没算过就是 `null`）。 */
  function planPayload() {
    return ((snapshot() || {}).dialogs || {}).plan || null;
  }

  function gearLabel(fraction) {
    var n = Number(fraction);
    for (var i = 0; i < GEARS.length; i += 1) {
      if (Math.abs(GEARS[i].fraction - n) < 1e-9) return GEARS[i].label;
    }
    return GEARS[GEARS.length - 1].label;
  }

  /** 框里那个价 —— 与 `orderSubmit` 同一口径：没改过就交回 `bar.close` 的原值
   *  （框里只显示 2 位小数；按 3.45 算出 28900 股、却按 3.454 提交成「资金不足」是
   *  实测过的坑），改过就按用户敲的算。空的/乱的就交给内核用当前 close。 */
  function boxPrice() {
    var payload = orderPayload() || {};
    var input = byId("order.price");
    var typed = input ? String(input.value == null ? "" : input.value).trim() : "";
    if (typed && typed === orderPriceText(payload)) return Number(payload.price);
    var unit = Number(typed);
    return isFinite(unit) && unit > 0 ? unit : null;
  }

  /** 要一次预估：`order.plan {side, fraction, price?}` —— 只算不改，结果进 `dialogs.plan`。
   *  回来直接用**这次响应的快照**渲染，不等下一帧轮询（票面的要求）。 */
  function requestPlan(side, fraction, price) {
    var ticket = planTicket + 1;
    planTicket = ticket;
    var args = { side: String(side || ""), fraction: Number(fraction) };
    var unit = (price == null || price === "") ? boxPrice() : Number(price);
    if (isFinite(unit) && unit > 0) args.price = unit;
    return send("order.plan", args, { quiet: true }).then(function (res) {
      if (ticket !== planTicket) return res;        // 迟到的旧结果不许盖新档位
      var plan = res && res.snapshot && res.snapshot.dialogs
        ? res.snapshot.dialogs.plan : null;
      applyPlan(plan);
      return res;
    });
  }

  /** 预估回来：数量按它重填；算不出来（`qty=0`）就只把原因说出来，数量不动。
   *  用户自己敲过数量就不许回填（`order.qty` 的 `input` 会把 `qtyTouched` 立起来）——
   *  4 Hz 的预估迟到一拍就把「1000」擦成「2800」是票 07 那边实测过的坑。 */
  function applyPlan(plan) {
    var payload = orderPayload();
    if (!payload) return;
    if (plan && Number(plan.qty) > 0 && !qtyTouched) {
      var input = byId("order.qty");
      if (input) input.value = String(Math.round(Number(plan.qty)));
    }
    renderGears(payload, plan);
  }

  /** 选一档：按键与点按钮都到这里，只把 `side`/`fraction` 递给内核。 */
  function chooseGear(fraction) {
    var payload = orderPayload();
    if (!payload || !orderVisible()) return Promise.resolve(null);
    var plan = planPayload();
    /* 已经知道算不出股数（可卖 0 / 钱不够一手）：四档置灰，按键也不吃 */
    if (plan && !(Number(plan.qty) > 0)) return Promise.resolve(null);
    gear = Number(fraction);
    qtyTouched = false;                // 选档位 = 请内核重算，覆盖是用户要的
    renderGears(payload, plan);
    return requestPlan(payload.side, gear);
  }

  /** 四档按钮的置灰 / 高亮 + 预估那一行 + 「为什么算不出来」那一行。 */
  function renderGears(payload, plan) {
    var qty = plan ? Number(plan.qty) : 0;
    var usable = !!plan && isFinite(qty) && qty > 0 && !payload.blocked;
    var why = plan && plan.reason ? String(plan.reason) : "";
    GEARS.forEach(function (item) {
      var btn = byId(item.id);
      if (!btn) return;
      btn.disabled = !usable;
      var on = usable && Math.abs(item.fraction - gear) < 1e-9;
      btn.classList.toggle("on", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
      btn.setAttribute("title", usable
        ? "按 " + item.key + "：" + item.label
        : (why || "算不出可下股数"));
    });
    var planText;
    if (!plan) {
      /* 还没算出来（开框到第一份预估之间）：先说清这一方向的上限，别空着 */
      planText = maxHint(String((payload && payload.side) || ""), payload && payload.max_qty);
    } else if (usable) {
      planText = gearLabel(gear) + " · 预估 " + String(Math.round(qty)) + " 股";
    } else {
      planText = "算不出可下股数";
    }
    setText('[data-test="order.max_qty"]', planText);
    /* 原因那一行常年占两行位置：算得出来就放操作提示，算不出来才是那句人话 */
    setText('[data-test="order.plan_reason"]', why || GEAR_HINT);
    var reasonEl = document.querySelector('[data-test="order.plan_reason"]');
    if (reasonEl) reasonEl.classList.toggle("why", !!why);
  }

  function resetGears() {
    GEARS.forEach(function (item) {
      var btn = byId(item.id);
      if (!btn) return;
      btn.disabled = true;
      btn.classList.remove("on");
      btn.setAttribute("aria-pressed", "false");
    });
    setText('[data-test="order.max_qty"]', "");
    setText('[data-test="order.plan_reason"]', "");
    var reasonEl = document.querySelector('[data-test="order.plan_reason"]');
    if (reasonEl) reasonEl.classList.remove("why");
  }

  /** 按快照画这一单：开/关、默认数量与价格、框内错误、能不能提交。
   *  默认值只在**新开的一单**（`seq` 变了）时回填 —— 4 Hz 轮询不能擦掉用户输入。 */
  function renderOrder(snap) {
    var el = orderEl();
    if (!el) return;
    var payload = (snap && snap.dialogs && snap.dialogs.order) || null;
    if (!payload) {
      el.hidden = true;
      if (orderSeq !== null) {         // 刚关掉这一单：在飞的预估作废、四档复位
        planTicket += 1;
        gear = 1;
        setOrderError("");
        resetGears();
      }
      orderSeq = null;
      return;
    }
    el.hidden = false;
    var side = String(payload.side || "");
    var blocked = !!payload.blocked;
    var plan = (snap && snap.dialogs && snap.dialogs.plan) || null;
    setText('[data-test="order.title"]',
      "下单 · " + (payload.label || ORDER_SIDE[side] || ""));
    if (payload.seq !== orderSeq) {
      orderSeq = payload.seq;
      gear = 1;                        // 新开一单：从「全」起算（与开框时的默认量同一档）
      qtyTouched = false;
      var qty = byId("order.qty");
      var price = byId("order.price");
      if (qty) qty.value = payload.qty == null ? "" : String(payload.qty);
      if (price) {
        price.value = payload.price == null ? "" : orderPriceText(payload);
      }
      /* 开框就按「全」算一次预估：框上的股数从此由 `dialogs.plan` 说话。
         不自动聚焦数量框 —— 焦点留在输入框里，`1/2/3/4` 就成了打字而不是选档。 */
      requestPlan(side, gear, payload.price);
    }
    renderGears(payload, plan || null);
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
      /* 价格没动过 → 交回 `bar.close` 的原值（框里印的是 `price_text`：≥1 元两位、
         <1 元三位；缺省价仍是当前收盘，不因为我们显示成了 37.16 就少付那 0.0000001） */
      args.price = (typed === orderPriceText(payload)) ? payload.price : typed;
    }
    return send("order.submit", args, { quiet: true }).then(function (res) {
      if (res && res.ok) return res;
      /* 命令没到内核（连不上）时快照不会变，这里补一句，框仍然开着 */
      var err = (res && res.error) || null;
      setOrderError((err && err.text) || ORDER_LOST);
      return res;
    });
  }

  /** 取消/关闭：只把框收掉，**不产生成交、不动账**（内核 `order.cancel`）。
   *
   *  **不按页面缓存提前返回**：框可能已经在**内核**里开着、而页面这一拍还没轮询到 ——
   *  `test_expiry_ui` 实测过这一下被吞掉（点完买马上点取消，框关不掉，等 4 s 超时）。
   *  内核的 `order.cancel` 是幂等的，多发一条没有副作用。 */
  function orderCancel() {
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
      "已按「买入时设止损」把止损设在 " + JJS.priceText(stopPrompt.price) +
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
    setText('[data-test="chart.stop"]', isFinite(stop) && stop > 0
      ? "止损 " + JJS.priceText(stop) : "");
    setText('[data-test="chart.overlay"]', overlayLegend(chart.overlay));
    renderOverlayPanel(snap);
    /* 票 11：几条线 + 撤销栈深度（都从快照读；没有线就整条空着，图例不占地方） */
    var drawings = chart.drawings || [];
    var undo = Number(chart.undo_depth);
    setText('[data-test="chart.drawings"]',
      drawings.length ? "画线 " + drawings.length + " 条（撤销 " + (isFinite(undo) ? undo : 0) + "）" : "");
  }

  /* ── 每次应用快照后跑一遍 ─────────────────────────────────────────── */

  function afterRender(snap) {
    if (!snap) return;
    renderTools(snap);
    renderLegend(snap);
    renderOrder(snap);
    renderNote(snap);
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
    /* 取点只认画布本身：点在它的浮层（菜单/输入框/提示条/设置/浮动条）上不算点 K 线。
       监听挂在**宿主**上而不是 `svg.chart-svg` 上：触摸手势会 `setPointerCapture`，
       鼠标那一路的 `click` 于是派给捕获目标（宿主），挂在内层 svg 上就收不到
       （`full_cycle` 的标注步实测：模式进去了、点下去编辑框永远不出现）。 */
    if (wrap) {
      wrap.addEventListener("click", function (ev) {
        if (ev.target && ev.target.closest
            && ev.target.closest('button, .chart-hint, .ctx-menu, .draw-selbar, .mark-editor, .ind-menu, .overlay-menu')) return;
        if (!mode && !(JJS.draw && JJS.draw.isArmed && JJS.draw.isArmed())
            && document.body.dataset.touch !== "true" && JJS.draw && JJS.draw.tapAt) {
          if (JJS.draw.tapAt(ev.clientX, ev.clientY)) return;
        }
        onChartClick(ev);
      });
      wrap.addEventListener("mousemove", function (ev) {
        if (document.body.dataset.touch === "true") return;
        if (JJS.draw && JJS.draw.isArmed && JJS.draw.isArmed() && JJS.draw.hoverAt) {
          JJS.draw.hoverAt(ev.clientX, ev.clientY);
        }
      });
    }
    /* 票 10：双击标记 = 进编辑（PC 的规矩；平板是长按 600ms，走 `gesture.js`）。
       P2：装填中双击图表 = 结束连续线段 / 退出装填（`adr/0018` 决定 4）。 */
    if (wrap) {
      wrap.addEventListener("dblclick", function (ev) {
        if (JJS.draw && JJS.draw.isArmed && JJS.draw.isArmed()) {
          ev.preventDefault();
          JJS.draw.finish();
          return;
        }
        var marker = ev.target && ev.target.closest
          ? ev.target.closest(MARKER) : null;
        if (!marker) return;
        ev.preventDefault();
        openNote(marker.getAttribute("data-seq"), true);
      });
    }
    /* 点空白关菜单：**不** preventDefault/stopPropagation —— 后续点击照常生效 */
    document.addEventListener("click", function (ev) {
      var el = menuEl();
      var note = notePayload();
      var target = ev.target;
      var insideMenu = target && target.closest && target.closest(MENU);
      var insideMore = target && target.closest && target.closest('[data-id="draw.rail.more"]');
      if (!insideMenu && JJS.gesture && JJS.gesture.fromLongPress && JJS.gesture.fromLongPress(ev)) return;
      if (note) {
        /* 气泡 / 标记上的点击不收起气泡（标记自己那条 toggle 负责开合） */
        var insideNote = target && target.closest
          && (target.closest(NOTE) || target.closest(MARKER));
        if (!insideNote) closeNote();
      }
      if (!el || el.hidden) return;
      if (!insideMenu && !insideMore) closeMenu();
      var ovPanel = $(OVERLAY_PANEL);
      if (ovPanel && !ovPanel.hidden) {
        var insideOv = target && target.closest && (target.closest(OVERLAY_PANEL) || target.closest('[data-id="chart.overlay.menu"]'));
        if (!insideOv) ovPanel.hidden = true;
      }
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
      /* 票 10：理由气泡在最上层（编辑中也一样）：Esc 只收起气泡 */
      if (notePayload()) {
        ev.preventDefault();
        ev.stopPropagation();
        closeNote();
        return;
      }
      var drawArmed = !!(JJS.draw && JJS.draw.isArmed && JJS.draw.isArmed());
      var hot = menuOpen() || modeOpen() || editIndex != null || drawArmed
        || (($(SETTINGS) || {}).hidden === false) || toolsOpen;
      if (!hot) return;
      ev.preventDefault();
      ev.stopPropagation();
      if (toolsOpen && !menuOpen() && !modeOpen()) { closeTools(); return; }
      closeMenu();
      var panel = $(SETTINGS);
      if (panel && !panel.hidden) { panel.hidden = true; return; }
      if (drawArmed) { JJS.draw.disarm(); return; }   // P2：装填态归 `draw.js`
      disarm();
      if (toolsOpen) closeTools();
    }, true);

    /* 下单框开着时：Enter 提交、`1/2/3/4` 选四档（焦点在输入框里时不算）、Esc（上面那条）
       取消，其余键不再传给 app.js —— 否则框还开着就按 B 会在下面又开一单（一次点击变两次
       操作）。**框关着这条整段失效**：那时 `1/2/4` 仍是 1×/2×/4× 播放速度（票 10）。 */
    document.addEventListener("keydown", function (ev) {
      if (!orderVisible()) return;
      if (ev.key === "Enter") {
        ev.preventDefault();
        ev.stopPropagation();
        orderSubmit();
        return;
      }
      if (ev.key === "Escape") return;             // 上面那条 Esc 只收框
      var fraction = GEAR_KEYS[ev.key];
      if (fraction != null && !isTyping(ev)) {
        ev.preventDefault();
        ev.stopPropagation();
        chooseGear(fraction);
        return;
      }
      ev.stopPropagation();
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
    on("menu.overlay", function () { actOverlay(); });
    on("chart.overlay.menu", function () {
      var panel = $(OVERLAY_PANEL);
      var btn = byId("chart.overlay.menu");
      if (!panel) return;
      panel.hidden = !panel.hidden;
      if (btn) btn.setAttribute("aria-expanded", panel.hidden ? "false" : "true");
      if (!panel.hidden) {
        var ind = byId("chart.indicator.panel");
        if (ind) ind.hidden = true;
        renderOverlayPanel(snapshot());
      }
    });
    OVERLAY_INDEXES.forEach(function (item) {
      on("chart.overlay.index." + item.code, function () { actOverlay(item.code); });
    });
    on("chart.overlay.anchor", function () {
      if (JJS.chart && JJS.chart.setOverlayAnchor && JJS.chart.overlayAnchor) {
        JJS.chart.setOverlayAnchor(JJS.chart.overlayAnchor() === "start" ? "viewport" : "start");
        renderOverlayPanel(snapshot());
      }
    });
    on("chart.overlay.close", function () {
      send("chart.overlay", { index: null });
    });
    on("menu.chart.settings", actChartSettings);
    on("menu.csv", actCsv);
    /* 票 11：八项画线各自一个入口；删除删最近一条，撤销回上一步 */
    DRAW_ITEMS.forEach(function (kind) {
      on("menu.draw." + kind, function () { actDraw(kind); });
    });
    on("menu.draw.delete", actDrawDelete);
    on("menu.draw.undo", actDrawUndo);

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

    /* 票 10：理由气泡（单击开合 / 双击进编辑 / 保存 / 取消） */
    on("chart.marker", function (el) {
      if (!el || !el.getAttribute) return;
      toggleNote(el.getAttribute("data-seq"));
    });
    on("note.save", saveNote);
    on("note.cancel", cancelNote);
    /* 票 10：交易记录里每行的「删」→ `trade.delete {seq}`（理由跟着消失） */
    on("trade.delete", function (el) {
      var seq = el && el.getAttribute ? el.getAttribute("data-seq") : "";
      if (seq === "" || seq == null) return;
      send("trade.delete", { seq: Number(seq) });
    });

    /* 07 下单框：提交 / 取消 / 点遮罩=取消（关闭对话框不产生成交） */
    on("order.submit", orderSubmit);
    on("order.cancel", orderCancel);
    /* 票 10：四档仓位的按钮面（`1/4` `1/2` `3/4` `全`）—— 与框内按键走同一条 `chooseGear` */
    GEARS.forEach(function (item) {
      on(item.id, function () { chooseGear(item.fraction); });
    });
    /* 手改数量 = 用户自己说了算：在飞的预估回来也不再覆盖（见 `applyPlan`） */
    var qtyBox = byId("order.qty");
    if (qtyBox) qtyBox.addEventListener("input", function () { qtyTouched = true; });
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
    /* 票 10：理由输入框 —— Enter 保存、Esc 取消（都不再往 app.js 的全局键位漏） */
    var noteInput = byId("note.editor");
    if (noteInput) {
      noteInput.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); saveNote(); }
        else if (ev.key === "Escape") { ev.preventDefault(); cancelNote(); }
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
    /* 10 的四档仓位（门/别的票按名字用得上，读的都是快照） */
    orderPlan: planPayload,
    chooseGear: chooseGear,
    orderGear: function () { return gear; },
    /* 10 的理由气泡（`dialogs.note`；门按 `note.bubble/editor/save/cancel` 点） */
    openNote: openNote,
    closeNote: closeNote,
    saveNote: saveNote,
    cancelNote: cancelNote,
    toggleNote: toggleNote,
    notePayload: notePayload,
    renderNote: renderNote,
    confirm: function (/* opts */) { /* 04/09：screens.live.js 会接上 */ },
    /* 票 13 的公开面（门与别的票按名字用）。P2：装填态搬到 `draw.js` 之后，
       这几个读数仍在这里答 —— 门问的是「现在是不是在取点」，不是「状态存在谁那儿」。 */
    arms: function () {
      if (JJS.draw && JJS.draw.isArmed && JJS.draw.isArmed()) return "draw";
      return mode ? mode.kind : null;
    },
    pending: function () { return pending ? { index: pending.index, price: pending.price } : null; },
    /* 票 11 的公开面：已取到几个画线点（门用它验「多点工具在等第二下」） */
    drawPoints: function () {
      if (JJS.draw && JJS.draw.pendingPoints) return JJS.draw.pendingPoints();
      return drawPoints.slice();
    },
    drawTool: function () {
      if (JJS.draw && JJS.draw.isArmed && JJS.draw.isArmed()) return JJS.draw.armedTool();
      return mode && mode.kind === "draw" ? mode.tool : null;
    },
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

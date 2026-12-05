/* screens.settle.js · 结算屏（票 09）
   ============================================================================
   契约：`docs/02` §5（左卡 40px 主数 + 一行摘要 + 6 项指标 + 「完整统计（14 项）▾」展开；
   右卡买卖点列表；底部三按钮）、`docs/03` §6（`settle.*` 的 data-id 与 `data-test`）、
   §8（`settlement` 形状）、§11（文案与四态）；口径见 `docs/04` §6。

   数据只有一份来源：快照的 `settlement`（`summary` 7 键 / `full` 14 键 / `markers`）。
   界面**不算口径**，只做三件事：把值摆上去、按单位加 `¥`/`%`、把点击变成命令
   （`settle.jump` / `csv.export` / `train.finish`）。

   为什么在 `JJS.afterRender` 里再写一遍（app.js 也填过一遍）：`app.js` 的默认填充
   只写裸数字（`101934` / `1.934`），而 `docs/02` §9 要求金额 2 位、百分比带 `%`；
   它的列表还把空理由写成「添加理由」。这里在它之后**覆盖**成定稿样式 —— 不改
   `app.js`（那是对面票的文件），只在后面收口。

   跳转（票面判据 5）：点一行 → `settle.jump {seq}` → 内核把游标定位到那根 →
   界面切到实战屏（`pin`）。**内核是定位的判据**（`Session.seek`），界面只负责换屏。
   ========================================================================== */
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});
  JJS.screens = JJS.screens || {};

  /* 14 项完整统计：键 / 中文名 / 单位（顺序即 `docs/02` §5 的界面顺序 = `docs/03` §8 的键序） */
  var FULL_ROWS = [
    ["cash", "资金余额", "money"],
    ["market_value", "持仓市值", "money"],
    ["equity", "总资产", "money"],
    ["account_pnl", "帐户盈亏", "money"],
    ["pnl_ratio", "盈亏比率", "pct"],
    ["return_pct", "收益率", "pct"],
    ["monthly_return", "月均收益率", "pct"],
    ["yearly_return", "年均收益率", "pct"],
    ["max_drawdown", "最大回撤", "pct"],
    ["trades", "交易次数", "count"],
    ["win_rate", "胜率", "pct"],
    ["profit_factor", "盈亏比", "ratio"],
    ["avg_pnl", "平均盈亏", "money"],
    ["duration_days", "训练历时", "days"]
  ];
  /* 开仓侧（收益率列留空：v1 的开仓行「盈亏情况/盈亏比率」就是空串，`docs/04` §9.1） */
  var OPENING_ACTIONS = { "买开仓": true, "卖开仓": true };
  var CSV_NOT_READY = "导出功能未就绪";

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }
  function byId(id) { return $('[data-id="' + id + '"]'); }
  function setText(sel, text) {
    var el = $(sel);
    if (el) el.textContent = text;
  }
  function fixed(v, digits) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return n.toFixed(digits == null ? 2 : digits);
  }
  function money(v) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    var sign = n < 0 ? "-" : "";
    return sign + "¥" + Math.abs(n).toLocaleString("zh-CN", {
      minimumFractionDigits: 2, maximumFractionDigits: 2
    });
  }
  function signedPct(v) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return (n > 0 ? "+" : "") + n.toFixed(2) + "%";
  }
  function plainPct(v) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return n.toFixed(2) + "%";
  }
  function format(kind, value) {
    if (value == null) return "—";
    if (kind === "money") return money(value);
    if (kind === "pct") return plainPct(value);
    if (kind === "count") return String(Number(value) | 0);
    if (kind === "days") return String(Number(value) | 0) + " 天";
    if (kind === "ratio") return fixed(value, 3);
    return String(value);
  }

  function settlementOf() {
    return (JJS.state && JJS.state.snap && JJS.state.snap.settlement) || null;
  }

  function send(cmd, args, opts) {
    if (JJS.send) return JJS.send(cmd, args || {}, opts);
    return Promise.resolve({ ok: false });
  }
  function toast(text) {
    if (JJS.toast) JJS.toast(text);
  }

  /* ── 左卡：主数 / 一行摘要 / 6 项指标 ──────────────────────────────── */

  function renderHeadline(settlement) {
    var summary = settlement.summary || {};
    var ret = Number(summary.return_pct);
    var node = byId("settle.return");
    if (node) {
      node.textContent = isFinite(ret) ? signedPct(ret) : "—";
      node.className = "big num " + (!isFinite(ret) ? "is-empty" : ret >= 0 ? "up" : "down");
    }
    /* 一行摘要：跨度 · 持仓天数 · 笔数（`docs/02` §5；持仓天数 = 历时 − 空仓天数） */
    var total = Number((JJS.state.snap.session || {}).total) || 0;
    var held = Math.max(0, (Number(summary.duration_days) | 0) - (Number(summary.flat_days) | 0));
    setText('[data-test="settle.summary"]',
      "跨度 " + total + " 天 · 持仓 " + held + " 天 · " + (Number(summary.trades) | 0) + " 笔");
    var cells = {
      "settle-win": plainPct(summary.win_rate),
      "settle-pf": fixed(summary.profit_factor, 3),
      "settle-dd": "-" + Math.abs(Number(summary.max_drawdown) || 0).toFixed(2) + "%",
      "settle-trades": String(Number(summary.trades) | 0),
      "settle-dur": String(Number(summary.duration_days) | 0) + " 天",
      "settle-flat": String(Number(summary.flat_days) | 0)
    };
    Object.keys(cells).forEach(function (id) { setText("#" + id, cells[id]); });
  }

  function renderFull(settlement) {
    var full = settlement.full || {};
    var rows = $$("#settle-full .fs-row");
    /* DOM 顺序就是 `docs/02` §5 的 14 项顺序；行数与常量不一致时按较短的那边写，
       不去猜（猜错就是把「资金余额」的数字写到「持仓市值」上）。 */
    var count = Math.min(rows.length, FULL_ROWS.length);
    for (var i = 0; i < count; i++) {
      var spec = FULL_ROWS[i];
      var cell = rows[i].querySelector("b");
      if (cell) cell.textContent = format(spec[2], full[spec[0]]);
    }
    if (rows.length !== FULL_ROWS.length) {
      /* 这一条只在 DOM 被人改坏时出现：写清楚缺了哪几项，不静默 */
      var note = $("#settle-full .fs-note");
      if (!note) {
        note = document.createElement("div");
        note.className = "fs-row fs-note dim";
        $("#settle-full").appendChild(note);
      }
      note.textContent = "完整统计少了 " + (FULL_ROWS.length - count) + " 行（界面模板与契约不一致）";
    }
  }

  /* ── 右卡：买卖点与理由 ────────────────────────────────────────────── */

  function markerRows() {
    var list = $("#trade-list");
    return list ? $$(".trade-row", list) : [];
  }

  function renderMarkers(settlement) {
    var markers = settlement.markers || [];
    var bySeq = {};
    markers.forEach(function (m) { bySeq[String(m.seq)] = m; });
    /* 行是 app.js 建的（它也负责空态）；这里按 `data-seq` 把「人话」写进去：
       时间 / 动作 / 价格 / 理由（空就是空串）/ 收益率（开仓侧留空）。 */
    markerRows().forEach(function (row) {
      var marker = bySeq[row.getAttribute("data-seq")];
      if (!marker) return;
      if (marker.index != null) row.setAttribute("data-index", String(marker.index));
      var cells = row.querySelectorAll("span");
      if (cells[0]) cells[0].textContent = marker.time || "—";
      if (cells[1]) {
        cells[1].textContent = marker.action || "—";
        cells[1].className = "tag " + (/买/.test(marker.action || "") ? "b" : "s");
      }
      /* 成交价的显示串由内核按 `core/format.py` 给（票 08 顺带：≥1 元两位、<1 元三位）；
         老快照没有 `price_text` 时退回界面唯一那份价格格式器（`JJS.priceText`）。 */
      if (cells[2]) {
        cells[2].textContent = marker.price_text != null
          ? String(marker.price_text) : JJS.priceText(marker.price);
      }
      if (cells[3]) cells[3].textContent = String(marker.reason || "");
      if (cells[4]) {
        cells[4].textContent = OPENING_ACTIONS[marker.action]
          ? "" : signedPct(marker.return_pct);
      }
    });
  }

  /* ── 底部三按钮（`settle.replay` / `settle.again` / `settle.csv`）──── */

  var BUTTONS = {
    "settle.replay": "回看 K 线（主）：把游标放回结算那一根",
    "settle.again": "再来一局：回首页用当前开局面板参数重开",
    "settle.csv": "导出 CSV：成交明细 15 列（含交易理由）"
  };

  function enableButtons() {
    Object.keys(BUTTONS).forEach(function (id) {
      var btn = byId(id);
      if (!btn) return;
      btn.disabled = false;
      btn.title = BUTTONS[id];
    });
  }

  function render(settlement) {
    if (!settlement) return;
    renderHeadline(settlement);
    renderFull(settlement);
    renderMarkers(settlement);
    enableButtons();
    /* 票 10：导出的落盘路径（`settlement.csv_path`）—— 门按 `data-test` 读它 */
    setText('[data-test="settle.csv_path"]', String(settlement.csv_path || ""));
  }

  /* ── 命令 ─────────────────────────────────────────────────────────── */

  function jump(seq) {
    var args = seq == null ? {} : { seq: seq };
    return send("settle.jump", args, { quiet: true }).then(function (res) {
      if (res && res.ok) {
        /* 换到实战屏并把这一屏钉住（快照轮询不会再按 phase 拽回结算屏）；
           定位本身是内核做的（`Session.seek`），界面不自己算下标。 */
        if (JJS.setScreen) JJS.setScreen("live");
        return true;
      }
      var err = (res && res.error) || {};
      toast(err.text || "跳不到那根 K 线");
      return false;
    });
  }

  function exportCsv() {
    send("csv.export", {}, { quiet: true }).then(function (res) {
      /* 票 10 接上了：与右键的「导出 CSV」共用同一句话（`JJS.menu.csvMessage`） */
      if (JJS.menu && typeof JJS.menu.csvMessage === "function") {
        toast(JJS.menu.csvMessage(res));
        return;
      }
      if (res && res.ok) {
        var path = (res.snapshot && res.snapshot.settlement
          && res.snapshot.settlement.csv_path) || "";
        toast(path ? "已导出到 " + path : "已导出成交明细");
        return;
      }
      toast(CSV_NOT_READY);
    });
  }

  function installHandlers() {
    JJS.on("settle.marker.row", function (el) {
      var seq = el && el.getAttribute ? el.getAttribute("data-seq") : "";
      jump(seq === "" ? null : seq);
    });
    JJS.on("settle.replay", function () { jump(null); });
    JJS.on("settle.again", function () {
      /* 「再来一局」= 放弃这一局回首页；开局面板的参数在 `JJS.state.start` 里没收，
         真的开新局由用户点「开始训练」（那一发会带上当前面板参数）。 */
      send("train.finish", { choice: "abandon" });
    });
    JJS.on("settle.csv", exportCsv);
  }

  function afterRender(snapshot) {
    var settlement = (snapshot && snapshot.settlement) || null;
    if (settlement) render(settlement);
  }

  function install() {
    if (JJS.afterRender) {
      var previous = JJS.afterRender;
      JJS.afterRender = function (snapshot) { previous(snapshot); afterRender(snapshot); };
    } else {
      JJS.afterRender = afterRender;
    }
    if (!JJS.on) return;
    installHandlers();
  }

  JJS.screens.settle = {
    render: render,
    markers: renderMarkers,
    fullRows: FULL_ROWS,
    mount: function (snapshot) { afterRender(snapshot); },
    settlement: settlementOf,
    jump: jump,
    csvMessage: CSV_NOT_READY
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();

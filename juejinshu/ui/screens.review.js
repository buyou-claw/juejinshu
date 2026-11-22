/* screens.review.js · 复盘外壳（票 03）
   ============================================================================
   契约：`docs/02` §7.5（复盘画面：保留什么、移除什么、底部三键）、`docs/03` §6/§7、
   `adr/0011`（只读可批注）；命令只有 `review.open` / `review.exit` 两条（`docs/03` §5），
   底部三个按钮里 `review.stats` / `review.csv` 是**控件编号**（§6），不是命令。

   复盘与训练共用一块「实战屏」，换的是**外壳**：

   | | 训练 | 复盘 |
   |---|---|---|
   | 顶部 | 假名（双盲） | 徽标 `复盘 · B3` + 真日期 + 真名（双盲已解除） |
   | 底部 | 买/卖/开空/平空/持有/下一根/播放/速度/结束并结算 | 看统计 / 导出 CSV / 退出复盘 |

   判据写死了「训练控件**在 DOM 里不存在**（不是置灰、不是隐藏）」，所以这里不是加
   `hidden`，而是把训练那一组节点**摘下来**（`remove()`，引用留在内存），回训练态再挂回去。
   事件是文档级委托（`app.js` 的 `document.addEventListener('click')` 按 `data-id` 分发），
   所以重建/搬动按钮不会丢事件。

   切不切外壳看 `snap.phase === "reviewing"`：从存档进来的复盘与结算页「回看 K 线」
   落在同一个画面上（`review.active` 只决定选屏与徽标写不写档号，见 `app.js`
   `screenForPhase`）。
   ========================================================================== */
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});
  JJS.screens = JJS.screens || {};

  var BAR = "action-bar";
  var BADGE = "review.badge";
  var HINT = '[data-test="review.hint"]';
  /* 底部三键（`docs/03` §6 已登记的四个编号之一组；顺序即 `docs/02` §7.5） */
  var BUTTONS = [
    { id: "review.stats", label: "看统计", title: "这一局的 6 项 + 14 项（复用结算面板）" },
    { id: "review.csv", label: "导出 CSV", title: "成交明细 15 列（含交易理由）" },
    { id: "review.exit", label: "退出复盘", title: "回首页（存档一个字节都不动）", end: true }
  ];
  var CSV_FALLBACK = "已导出成交明细";
  var CSV_NOT_READY = JJS.CSV_NOT_READY;      // 一处定义在 app.js

  /* 训练外壳 / 复盘外壳的节点（HTML 里两组成对出现，运行时只留一组） */
  var ROLE = 'data-role';
  var trainNodes = null;
  var reviewNodes = null;
  var mode = null;

  function $(sel) { return document.querySelector(sel); }
  function byId(id) { return document.querySelector('[data-id="' + id + '"]'); }
  function barEl() { return document.getElementById(BAR); }

  function send(cmd, args, opts) {
    if (JJS.send) return JJS.send(cmd, args || {}, opts);
    return Promise.resolve({ ok: false });
  }
  function toast(text) {
    if (JJS.toast) JJS.toast(text);
  }

  /* ── 外壳：训练那一组摘下来 / 挂回去 ─────────────────────────────────── */

  function collect(role) {
    var bar = barEl();
    if (!bar) return [];
    return Array.prototype.slice.call(bar.children).filter(function (node) {
      return node.getAttribute(ROLE) === role;
    });
  }

  function toReviewShell() {
    var bar = barEl();
    if (!bar) return;
    if (!trainNodes) trainNodes = collect("train");
    if (!reviewNodes) reviewNodes = collect("review");
    /* 判据：交易动作**不在 DOM 里**（不是置灰、不是 hidden）→ 真的摘下来 */
    trainNodes.forEach(function (node) { node.remove(); });
    reviewNodes.forEach(function (node) {
      node.hidden = false;
      if (!node.isConnected) bar.appendChild(node);
    });
  }

  function toTrainShell() {
    var bar = barEl();
    if (!bar) return;
    if (!trainNodes) trainNodes = collect("train");
    if (!reviewNodes) reviewNodes = collect("review");
    reviewNodes.forEach(function (node) { node.remove(); });
    /* 摘下来的节点原样挂回（同一个 DOM 对象，属性与监听都还在；渲染归各屏） */
    trainNodes.forEach(function (node) {
      if (!node.isConnected) bar.appendChild(node);
    });
  }

  function syncShell(reviewing) {
    var want = reviewing ? "review" : "train";
    if (want === mode) return;
    mode = want;
    if (want === "review") toReviewShell();
    else toTrainShell();
  }

  /* ── 徽标 / 提示条 / 真日期 ─────────────────────────────────────────── */

  function renderBadge(reviewing, info) {
    var badge = byId(BADGE);
    if (!badge) return;
    if (!reviewing) {
      badge.textContent = "";
      badge.hidden = true;
      return;
    }
    /* 从存档进来带档号（`复盘 · B3`）；从结算页「回看 K 线」进来没有档号 → 退化成「复盘」 */
    badge.textContent = info && info.label ? "复盘 · " + info.label : "复盘";
    badge.hidden = false;
  }

  function renderHint(reviewing, info) {
    var node = $(HINT);
    if (!node) return;
    var err = reviewing && info ? info.error : null;
    if (!err) {
      node.textContent = "";
      node.hidden = true;
      return;
    }
    /* 降级复盘（`RESOURCE_MISSING`）：中文说清「找不到谁 + 只给统计」，页面不白 */
    node.textContent = [err.title, err.hint].filter(Boolean).join(" · ");
    node.hidden = false;
  }

  /* 状态条补真日期（复盘解除双盲；训练中这一行只有「第 N / M 个交易日」） */
  function renderRealDate(reviewing, snapshot) {
    if (!reviewing) return;
    var node = $('[data-test="status.progress"]');
    var session = (snapshot && snapshot.session) || {};
    var time = (session.bar || {}).time || "";
    if (!node || !time) return;
    if (String(node.textContent).indexOf(time) >= 0) return;
    node.textContent = String(node.textContent) + " · " + time;
  }

  /* ── 每次应用快照后跑一遍（本模块最后挂，排在其它屏之后） ─────────────── */

  function afterRender(snapshot) {
    if (!snapshot) return;
    var reviewing = (snapshot.phase || "") === "reviewing";
    var info = snapshot.review || {};
    syncShell(reviewing);
    renderBadge(reviewing, info);
    renderHint(reviewing, info);
    renderRealDate(reviewing, snapshot);
  }

  /* ── 命令 ─────────────────────────────────────────────────────────── */

  function exportCsv() {
    send("csv.export", {}, { quiet: true }).then(function (res) {
      if (JJS.menu && typeof JJS.menu.csvMessage === "function") {
        toast(JJS.menu.csvMessage(res));                 // 与右键「导出 CSV」同一句话
        return;
      }
      if (res && res.ok) { toast(CSV_FALLBACK); return; }
      toast(CSV_NOT_READY);
    });
  }

  function installHandlers() {
    if (!JJS.on) return;
    /* 看统计：这一局的 `settlement` 已由 `review.open` 发布到快照里，直接开结算面板
       （6 项 + 14 项 + 买卖点，一份口径，不在这儿再算一遍） */
    JJS.on("review.stats", function () {
      if (JJS.setScreen) JJS.setScreen("settle");
    });
    JJS.on("review.csv", exportCsv);
    JJS.on("review.exit", function () { send("review.exit", {}); });
  }

  function install() {
    toTrainShell();                    // 开机先只留训练那一组（复盘按钮不挂在训练态）
    if (JJS.afterRender) {
      var previous = JJS.afterRender;
      JJS.afterRender = function (snapshot) { previous(snapshot); afterRender(snapshot); };
    } else {
      JJS.afterRender = afterRender;
    }
    installHandlers();
  }

  JJS.screens.review = {
    render: afterRender,
    mode: function () { return mode; },
    buttons: function () { return BUTTONS.map(function (item) { return item.id; }); },
    exportCsv: exportCsv
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();

/* screens.live.js · 实战屏（票 04：状态条 / 进度 / 日线 / 到期徽标 / 返回三选一）
   ============================================================================
   契约：`docs/03` §6（`data-id` / `data-test`）、§7（快照）、§10（双盲）、§11（四态与文案）；
   `docs/02` §4（实战屏线框）、§9（文案）。

   一切数字来自快照，界面不算口径（`docs/03` §1）：
     `session.bar`   → 状态条 6 个数字（现价=收盘，涨跌/涨幅由前收算）
     `session.index/total/expired` → 进度与到期徽标
     `chart.bars`    → K 线（内核已裁好：只有已揭示部分）

   注册点：`JJS.afterRender(fn)`（`app.js` 在每次应用快照后调一次）。本文件只写
   自己那几个 `data-test` 节点，不碰别的屏。
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});

  var SHOW_CONFIRM_ID = "confirm.dialog";
  var CHOICE_IDS = { settle: "confirm.settle", abandon: "confirm.abandon",
                     continue: "confirm.continue" };
  var EMPTY_TEXT = "暂无数据，返回重新开局";     // docs/03 §11 的实战空态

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
      lines: (chart.indicators && chart.indicators.lines) || [],
      /* 票 13：右键层的结果也从快照来（标注 / 尺子 / 止损 / 大盘对照 / 线宽） */
      annotations: chart.annotations || [],
      ruler: chart.ruler || null,
      stop: (snapshot.account || {}).stop_price,
      overlay: chart.overlay || null,
      lineWidth: (JJS.menu && JJS.menu.chartLineWidth) ? JJS.menu.chartLineWidth() : 1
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
  }

  function send(cmd, args) {
    if (JJS.send) return JJS.send(cmd, args || {});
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
       否则一次点击会推两根。推进后的渲染由 afterRender 负责。 */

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

/* screens.home.js · 首页参数卡（票 01，`docs/02` §3）
   ----------------------------------------------------------------------------
   一张卡、两段（常用 6 / 规则 5）、11 项；每项「标签 + 一句解释 + 控件」，
   点一次就改，**没有 chip、没有高级设置、没有二次展开**（adr/0010 取代 adr/0002）。

   界面这一半只做三件事（与 `screens.settings.js` 同一套路子）：
   1. 把快照 `settings` 里的值画到控件上（`start` 分区只是同一份数据的投影，
      设置页画的也是 `settings` —— 两边永远一致）；
   2. 每次改动发 `settings.update {section:"training", values:{...}}`；
   3. 失败时内核的中文原因由 `app.js` 的 `send()` 弹成提示条，这里把控件**画回快照值**
      （不静默、也不假装改成功了）。

   `keep_lines`（保留画线）不存在：参数卡里没有它，`Settings` 里也没有（v0.1 删字段）。
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});
  JJS.screens = JJS.screens || {};

  /* 7 个开关（docs/02 §3）：aria-pressed 表达值，文字给「开 / 关」 */
  var TOGGLES = ["allow_short", "hide_date", "hide_name", "random_stock",
                 "allow_t0", "price_limit", "set_stop_on_buy"];
  /* 数字框：初始资金那格另有 `train.cash.input` 的编号（docs/03 §6 已发布） */
  var CASH_PRESETS = [50000, 100000, 500000];
  var POOL_CHOICES = [
    { value: "stock", label: "个股" },
    { value: "all", label: "全部" }
  ];
  /* 自定义跨度的范围是**界面规则**：内核 `span_days` 仍是 v1 的 -100000..5000（docs/04 §1），
     「不限」发 0。超范围在界面这一层挡掉，并说清为什么（不是静默不生效）。 */
  var SPAN_MIN = 300;
  var SPAN_MAX = 500;
  var SPAN_DEFAULT = 313;
  var SPAN_UNLIMITED = 0;

  function byId(id) { return JJS.byId ? JJS.byId(id) : null; }
  function toast(text) { if (JJS.toast) JJS.toast(text); }
  function send(cmd, args, opts) {
    return JJS.send ? JJS.send(cmd, args || {}, opts) : Promise.resolve({ ok: false });
  }
  function settingsOf(snap) { return (snap && snap.settings) || {}; }
  function current() {
    var snap = JJS.state && JJS.state.snap;
    return settingsOf(snap);
  }

  /* ── 画 ─────────────────────────────────────────────────────────────── */

  function num(value) {
    // 注意 `Number("") === 0`：空串要画成空框（「不限」时跨度框里不该冒出一个 0）
    if (value === null || value === undefined || value === "") return "";
    var n = Number(value);
    if (!isFinite(n)) return "";
    return String(n);
  }

  function paintNumber(el, value) {
    if (!el) return;
    // 正在输入的那一格不抢（4 Hz 轮询会把光标顶走）
    if (document.activeElement === el) return;
    var next = num(value);
    if (el.value !== next) el.value = next;
  }

  function paintBool(el, value) {
    if (!el) return;
    var on = !!value;
    el.textContent = on ? "开" : "关";
    el.setAttribute("aria-pressed", String(on));
    el.classList.toggle("on", on);
  }

  function paintPressed(el, on) {
    if (!el) return;
    el.setAttribute("aria-pressed", String(!!on));
    el.classList.toggle("on", !!on);
  }

  function paintPool(el, value) {
    if (!el) return;
    var hit = POOL_CHOICES.filter(function (c) { return c.value === value; })[0];
    el.setAttribute("data-value", hit ? hit.value : "stock");
    el.setAttribute("aria-pressed", String((hit ? hit.value : "stock") === "all"));
  }

  /* 跨度的三档：0 = 不限；313 = 默认；其余 = 自定义（输入框里的那个数） */
  function spanMode(days) {
    var n = Number(days);
    if (!isFinite(n)) return "custom";
    if (n === SPAN_UNLIMITED) return "unlimited";
    if (n === SPAN_DEFAULT) return "313";
    return "custom";
  }

  function render(snap) {
    var s = settingsOf(snap);
    var mode = spanMode(s.span_days);

    paintNumber(byId("train.cash.input"), s.initial_cash);
    CASH_PRESETS.forEach(function (v) {
      paintPressed(byId("train.cash." + v), Number(s.initial_cash) === v);
    });

    paintNumber(byId("train.span.input"), mode === "unlimited" ? "" : s.span_days);
    paintPressed(byId("train.field.span_days"), mode === "313");
    paintPressed(byId("train.span.custom"), mode === "custom");
    paintPressed(byId("train.span.unlimited"), mode === "unlimited");

    paintNumber(byId("train.field.fee_rate"), s.fee_rate);

    TOGGLES.forEach(function (name) {
      paintBool(byId("train.field." + name), s[name]);
    });
    paintPool(byId("train.field.pool_filter"), s.pool_filter);
  }

  /* 失败就把控件画回快照值（快照没到就按空画，至少不会停在「假成功」上） */
  function repaint() {
    render(JJS.state && JJS.state.snap);
  }

  /* ── 改 ─────────────────────────────────────────────────────────────── */

  function update(values) {
    return send("settings.update", { section: "training", values: values })
      .then(function (data) {
        if (!data || data.ok === false) repaint();   // 原因已经由 app.js 弹成提示条
        return data;
      });
  }

  function onToggle(name) {
    return function (el) {
      var next = el.getAttribute("aria-pressed") !== "true";
      paintBool(el, next);                            // 先给反馈，失败再画回来
      var values = {};
      values[name] = next;
      return update(values);
    };
  }

  function onPool(el) {
    var currentValue = el.getAttribute("data-value") || "stock";
    var idx = 0;
    POOL_CHOICES.forEach(function (c, i) { if (c.value === currentValue) idx = i; });
    var next = POOL_CHOICES[(idx + 1) % POOL_CHOICES.length];
    paintPool(el, next.value);
    return update({ pool_filter: next.value });
  }

  /* 数字框统一在 `change`（离开这一格 / 按 Enter）提交：每敲一个字符就发命令，
     会拿「1000」这种半截值去撞内核的区间校验。 */
  function onNumberChange(name, read) {
    return function (el, ev) {
      if (ev && ev.type && ev.type !== "change") return undefined;   // 点击不该提交
      var raw = String(el.value == null ? "" : el.value).trim();
      if (raw === "") { repaint(); return undefined; }
      var value = read ? read(raw) : Number(raw);
      if (value === null) { repaint(); return undefined; }
      var values = {};
      values[name] = value;
      return update(values).then(function (data) {
        if (data && data.ok !== false) repaint();     // 以快照为准（100000.0 → 100000）
        return data;
      });
    };
  }

  function readSpan(raw) {
    var n = Number(raw);
    if (!isFinite(n)) {
      toast("跨度要填数字");
      return null;
    }
    n = Math.round(n);
    if (n < SPAN_MIN || n > SPAN_MAX) {
      toast("自定义跨度要在 " + SPAN_MIN + " ~ " + SPAN_MAX + " 个交易日之间；"
            + "想走完整段历史就点「不限」");
      return null;
    }
    return n;
  }

  /* ── 装配（只装一次）──────────────────────────────────────────────────── */

  var installed = false;

  function mount() {
    if (installed || !JJS.on) return;
    installed = true;

    TOGGLES.forEach(function (name) {
      JJS.on("train.field." + name, onToggle(name));
    });
    JJS.on("train.field.pool_filter", onPool);

    JJS.on("train.field.fee_rate", onNumberChange("fee_rate"));
    JJS.on("train.cash.input", onNumberChange("initial_cash"));
    JJS.on("train.span.input", onNumberChange("span_days", readSpan));

    CASH_PRESETS.forEach(function (v) {
      JJS.on("train.cash." + v, function () { return update({ initial_cash: v }); });
    });

    JJS.on("train.field.span_days", function () { return update({ span_days: SPAN_DEFAULT }); });
    JJS.on("train.span.unlimited", function () { return update({ span_days: SPAN_UNLIMITED }); });
    JJS.on("train.span.custom", function () {
      // 「自定义」不是一个值，是「去那个框里填」：把焦点交过去，值等用户输
      var input = byId("train.span.input");
      if (input) {
        input.focus();
        input.select();
      }
      return undefined;
    });

    // 点初始资金那一格的空白处 = 去改它（数字框在格子里）
    JJS.on("train.field.initial_cash", function () {
      var input = byId("train.cash.input");
      if (input) input.focus();
    });
  }

  JJS.screens.home = {
    mount: mount,
    render: render,
    /* 门与排障用的口子（不是产品入口） */
    TOGGLES: TOGGLES,
    SPAN_MIN: SPAN_MIN,
    SPAN_MAX: SPAN_MAX
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount);
  } else {
    mount();
  }
})();

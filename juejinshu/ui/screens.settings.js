/* screens.settings.js · 设置四段（外观 / 训练 / 数据 / 关于）+ 调色（票 12 / 票 13）
   ----------------------------------------------------------------------------
   界面这一半只做三件事：把快照里的值画到控件上、把用户的改动发成命令、
   把内核的失败原因原样弹给用户。口径与持久化在内核（`providers/settings.py`）：

     settings.update {section, values}   → cache/config.json / cache/theme.json
     theme.toggle / set / reset / export / import  → cache/theme.json（schema 1）
     data.import_pack {path, adopt}      → 验整包 → 落位 → 写导入记录（票 13）

   票 13 把「只送 12 字节头」那条路换掉了：头只能判 magic 与版本，索引与整文件摘要
   一条都验不了。现在点「装数据」/「导入数据包」→ 壳（APK）走系统文件选择器
   （`ACTION_OPEN_DOCUMENT`）→ 空间预检 → 拷一份进本机暂存区 → 回调
   `JJS.onPackCopied({path, name, bytes})` → 这里**送 path** 给内核做真校验。
   PC 上没有系统选择器（`JJS_PACK` 是 PC 侧唯一的缝，`adr/0017` §6），按钮说明这一点。

   字段名逐字照 `docs/03` §6 的 15 个定稿名；错了就是违约（`test_settings_fields.py` 盯着）。
   四段的 tab 切换与主题/调色的即时生效仍在 `app.js`（那是壳的职责）。
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});
  JJS.screens = JJS.screens || {};

  var BOOL_FIELDS = ["allow_short", "allow_t0", "price_limit", "keep_lines", "set_stop_on_buy"];
  var NUM_FIELDS = ["initial_cash", "span_days", "fee_rate"];
  /* 票 08 的「显示浮盈比例」：**界面偏好**，不是内核的 15 项训练参数
     （`config.json` 的键集由票 12 的 `Settings` 定稿，别塞私货）。它只决定「浮动盈亏」
     那一行要不要括号里的百分比 —— 内核照算 `account.float_pnl_pct`。
     默认开；持久化在 localStorage（`jjs.show_pnl_pct`，与主题同一个落点）。
     控件是这里建进「交易规则」那张卡的：`index.html` 归壳那张票，本票不动它。 */
  var DISPLAY_FIELDS = ["show_float_pnl_pct"];
  var DISPLAY_TOGGLE = "settings.field.show_float_pnl_pct";
  var POOL_CHOICES = [
    { value: "stock", label: "个股" },
    { value: "all", label: "全部" }
  ];
  /* 设置·数据段那一行说明里不属于门槛的尾巴（门槛那句由内核给，见 `gateText()`）。 */
  var PACK_TAIL = "不认识的格式会直接说明支持哪一种，不会静默失败；8 个周期共用 5 分钟与日线两份原始数据。";
  /* PC 上没有系统文件选择器：包路径只能走 `JJS_PACK`（`adr/0017` §6 的唯一那道缝）。 */
  var PC_PACK_HINT = "PC 上没有系统文件选择器：把 .jjspack 的路径给 JJS_PACK（或用 -e pack 起内核），"
    + "重开程序生效；设置·数据里能看到它验过没有";

  function byId(id) { return JJS.byId ? JJS.byId(id) : null; }
  function toast(text) { if (JJS.toast) JJS.toast(text); }
  function send(cmd, args, opts) {
    return JJS.send ? JJS.send(cmd, args || {}, opts) : Promise.resolve({ ok: false });
  }
  function settingsOf(snap) { return (snap && snap.settings) || {}; }

  /* ── 渲染 ─────────────────────────────────────────────────────────── */

  function num(value) {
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

  function paintPool(el, value) {
    if (!el) return;
    var hit = POOL_CHOICES.filter(function (c) { return c.value === value; })[0];
    el.textContent = hit ? hit.label : "个股";
    el.setAttribute("data-value", value || "stock");
  }

  function paintPath(el, path, size) {
    if (!el) return;
    if (!path) { el.textContent = "未找到行情资源库"; el.title = ""; return; }
    el.textContent = size ? path + " · " + size : path;
    el.title = path;
  }

  function render(snap) {
    var s = settingsOf(snap);

    NUM_FIELDS.forEach(function (name) {
      paintNumber(byId("settings.field." + name), s[name]);
    });
    BOOL_FIELDS.forEach(function (name) {
      paintBool(byId("settings.field." + name), s[name]);
    });
    paintPool(byId("settings.field.pool_filter"), s.pool_filter);
    // 票 08：这一项的真值在界面（app.js 的 `JJS.showFloatPnlPct`），不在快照里
    paintBool(byId(DISPLAY_TOGGLE), JJS.showFloatPnlPct ? JJS.showFloatPnlPct() : true);

    // 外观 2：主题与字号（真值在 theme.json，但 settings 分区已经把它们算好）
    if (JJS.state) {
      var name = JJS.state.theme === "night" ? "夜间" : "日间";
      var themeBtn = byId("settings.field.theme");
      if (themeBtn) {
        themeBtn.textContent = name;
        themeBtn.setAttribute("aria-pressed", String(JJS.state.theme === "night"));
        themeBtn.classList.toggle("on", JJS.state.theme === "night");
      }
    }
    var fsBtn = byId("settings.field.font_scale");
    if (fsBtn) fsBtn.textContent = s.font_scale_label || "中";

    // 数据 3
    paintPath(byId("settings.field.resource_path"), s.resource_path, s.resource_size);
    var pack = byId("settings.field.minute_pack");
    if (pack) pack.textContent = s.minute_pack || "未导入";
    var records = byId("settings.field.records_dir");
    if (records) { records.textContent = s.records_dir || "—"; records.title = s.records_dir || ""; }

    // 关于 1
    // 兜底用首帧（内核发的 index.html 已把 {{version}} 换成真值），**不写版本字面量**：
    // 这里再抄一个数字就是第二份真值（docs/03 §4.1）。
    var version = byId("settings.field.version");
    if (version && (s.version || (snap && snap.version))) {
      version.textContent = s.version || snap.version;
    }

    paintPackExport(s.pack_export);
    // 票 13：门槛那句与「装数据」入口的说明都跟着快照走（`settings.pack_import.gate`）
    syncPackEntry();
  }

  function paintPackExport(cap) {
    var btn = byId("settings.data.pack_export");
    if (!btn) return;
    var available = !!(cap && cap.available);
    btn.disabled = !available;
    // 置灰必须写明原因（docs/03 §11）
    btn.title = available ? "把当前存档导出成 .zip" : ((cap && cap.reason) || "存档包导出还没接上");
  }

  /* ── 训练段：把一次改动发成 settings.update ────────────────────────── */

  function updateTraining(name, value) {
    var values = {};
    values[name] = value;
    return send("settings.update", { section: "training", values: values });
  }

  function onBool(name) {
    return function (el) {
      var current = el.getAttribute("aria-pressed") === "true";
      var next = !current;
      paintBool(el, next);                       // 先给反馈，失败时 snapshot 会把它画回去
      updateTraining(name, next);
    };
  }

  function onPool(el) {
    var current = el.getAttribute("data-value") || "stock";
    var idx = 0;
    POOL_CHOICES.forEach(function (c, i) { if (c.value === current) idx = i; });
    var next = POOL_CHOICES[(idx + 1) % POOL_CHOICES.length];
    paintPool(el, next.value);
    updateTraining("pool_filter", next.value);
  }

  /* 票 08：显示浮盈比例。先给反馈（4 Hz 轮询下一拍会把真值画回来），再交给 app.js
     落 localStorage 并立刻重画「浮动盈亏」那一行 —— 不等下一次快照变化。 */
  function onDisplayToggle(el) {
    var next = !(JJS.showFloatPnlPct ? JJS.showFloatPnlPct() : true);
    paintBool(el, next);
    if (JJS.setShowFloatPnlPct) JJS.setShowFloatPnlPct(next);
  }

  function onNumber(name) {
    return function (el) {
      var raw = String(el.value == null ? "" : el.value).trim();
      if (raw === "") return;
      var n = Number(raw);
      if (!isFinite(n)) { toast("请输入数字"); return; }
      updateTraining(name, n).then(function (data) {
        if (data && data.ok === false) return;   // 失败原因已经由 app.js 弹出来
        var snap = JJS.state && JJS.state.snap;
        var s = settingsOf(snap);
        if (s[name] != null) paintNumber(el, s[name]);
      });
    };
  }

  /* ── 主题文件：导出 / 导入 ─────────────────────────────────────────── */

  function exportTheme() {
    send("theme.export", {}).then(function (data) {
      if (!data || data.ok === false) return;
      var s = settingsOf(data.snapshot);
      toast("主题已导出到 " + (s.theme_export_default || "cache/theme.json"));
    });
  }

  function importThemeFromText(text, name) {
    send("theme.import", { text: text }).then(function (data) {
      if (!data || data.ok === false) {
        var err = (data && data.error) || {};
        toast(err.text || "主题文件没通过校验：" + (name || ""));
        return;
      }
      if (JJS.acceptKernelTheme) JJS.acceptKernelTheme();
      toast("已导入主题" + (name ? "：" + name : ""));
    });
  }

  function pickThemeFile() {
    var input = document.getElementById("theme-file");
    if (input) input.click();
  }

  function readTextFile(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result || "")); };
      reader.onerror = function () { reject(new Error("读不了这个文件")); };
      reader.readAsText(file, "utf-8");
    });
  }

  /* ── 数据包：系统文件选择器（SAF）→ 内核按 path 真校验（票 13）────────── */

  /* 门槛那一句只有一个来源：内核的 `settings.pack_import.gate`（`adr/0022` 决定 1/2/5）。
     首页空态、关于页、设置·数据段、SAF 前的拒绝框都印它 —— 界面里不写第二个 7.4 GB / 15 GB。 */
  function gateText(short) {
    var cap = packImport();
    var gate = cap.gate || {};
    var text = short ? gate.short : gate.text;
    return typeof text === "string" ? text : "";
  }

  function packImport() {
    return settingsOf(JJS.state && JJS.state.snap).pack_import || {};
  }

  /* 壳（APK）才有的系统文件选择器；PC 上没有 `JJSBridge`（`adr/0017` §6：PC 只认 JJS_PACK）。 */
  function hasNativePicker() {
    return !!(window.JJSBridge && typeof JJSBridge.pickPack === "function");
  }

  function pickPack() {
    if (hasNativePicker()) { JJSBridge.pickPack(); return; }
    toast(PC_PACK_HINT);
  }

  /* 本机装的是哪一份（没装返回 ""）。判据与设置·数据段印的那一格同源：`settings.minute_pack`。 */
  function installedPackName() {
    var s = settingsOf(JJS.state && JJS.state.snap);
    var name = s.minute_pack;
    return typeof name === "string" && name && name !== "未导入" ? name : "";
  }

  /* 删除数据包（票 24）：只发命令，**一个字节都不删** —— 内核先挂 `dialogs.confirm`
     （kind=pack_delete），`confirm.yes` 才带 `confirm:true` 回来真删（`app.js` 的二元框）。 */
  function removePack() {
    if (!installedPackName()) { toast("这台机器还没有数据包"); return; }
    send("data.remove_pack", {}, { quiet: true }).then(function () {
      // 内核把确认框挂上之后这一条就 resolve 了；真正的结果看下一帧快照。
    });
  }

  /* 壳拷完副本之后回调这里（`MainActivity` 的 `evaluateJavascript`）：
     这一步才是**导入** —— 送 `path` 给内核，头 → 索引 → 整文件摘要验完才写标记。
     `adopt: true` = 副本在 `<data_root>/pack/*.part`，验过就原子落位成 `<名字>.jjspack`。 */
  function installCopiedPack(info) {
    var path = info && info.path;
    if (typeof path !== "string" || !path) { toast("壳没有给回包路径"); return; }
    toast("正在验包（要读一遍整文件摘要）…");
    send("data.import_pack", { path: path, adopt: true }, { quiet: true }).then(function (data) {
      if (!data || data.ok === false) {
        var err = (data && data.error) || {};
        toast(err.text || "这个包没通过校验");
        if (window.JJSBridge && typeof JJSBridge.removeStaged === "function") {
          try { JJSBridge.removeStaged(path); } catch (e) { /* 删不掉也不挡住提示 */ }
        }
        return;
      }
      var s = settingsOf(data.snapshot);
      toast("已装好：" + (s.minute_pack || (info.name || "数据包")) + "，重启内核后开始训练");
      if (window.JJSBridge && typeof JJSBridge.restartKernel === "function") {
        JJSBridge.restartKernel();          // `adr/0017` §6 第 4 条：换包 = 重启内核
      }
    });
  }
  JJS.onPackCopied = installCopiedPack;

  /* 首页空态那一行（`docs/02` §9）：「还没有行情数据」+ 装数据入口 + 门槛一句。
     显隐跟着 `start.hint` 走（app.js 那一边的 `renderStartGate` 是唯一判据），
     这里只在它变化时把入口与门槛同步过去 —— 不引第二套布局（硬规矩 5）。 */
  function syncPackEntry() {
    var hint = document.querySelector('[data-test="start.hint"]');
    var btn = byId("start.install");
    var note = document.querySelector('[data-test="start.pack_gate"]');
    var missing = !!(hint && !hint.hidden);
    if (btn) {
      btn.hidden = !missing;
      btn.title = gateText(false) || "选一个 .jjspack 装到本机";
    }
    if (note) {
      var text = gateText(false);
      note.textContent = text;
      note.hidden = !missing || !text;
    }
    var importBtn = byId("settings.data.pack_import");
    if (importBtn) {
      importBtn.title = (gateText(false) ? gateText(false) + "；" : "")
        + "选一个 .jjspack：拷进本机 → 验整包 → 写导入记录（不认识的格式会说明支持哪一种）";
    }
    /* 删除入口（票 24）：没有包时禁用 —— 「点了没反应」比「按钮是灰的」更难解释。 */
    var removeBtn = byId("settings.data.pack_remove");
    if (removeBtn) {
      var installed = installedPackName();
      removeBtn.disabled = !installed;
      removeBtn.title = installed
        ? "删掉本机装的数据包（" + installed + "）：先弹确认，删了要重新导入才能开始训练"
        : "这台机器还没有数据包，没有可删的";
    }
    var setNote = document.querySelector('[data-test="settings.pack_gate"]');
    if (setNote) {
      var gate = gateText(false);
      setNote.textContent = gate ? gate + "。" + PACK_TAIL : PACK_TAIL;
    }
    var about = document.querySelector('[data-test="about.pack_gate"]');
    var aboutText = (packImport().gate || {}).about;
    if (about && typeof aboutText === "string" && aboutText) about.textContent = aboutText;
  }

  function mountPackEntry() {
    var hint = document.querySelector('[data-test="start.hint"]');
    if (hint && typeof MutationObserver === "function") {
      new MutationObserver(syncPackEntry).observe(
        hint, { attributes: true, attributeFilter: ["hidden"] });
    }
    syncPackEntry();
  }

  function exportArchivePack() {
    var snap = JJS.state && JJS.state.snap;
    var cap = settingsOf(snap).pack_export;
    if (!cap || !cap.available) {
      toast((cap && cap.reason) || "存档包导出还没接上");
      return;
    }
    send("archive.export", {}).then(function (data) {
      if (data && data.ok !== false) toast("存档包已导出");
    });
  }

  /* ── 装配（只装一次）────────────────────────────────────────────────── */

  var installed = false;

  /* 票 08：把「显示浮盈比例」那一行建进「交易规则」卡（`index.html` 归壳那张票，本票不动它）。
     幂等：已经有一模一样的控件就直接返回（重复 mount 不会建出两行）。 */
  function mountDisplayRow() {
    if (byId(DISPLAY_TOGGLE)) return;
    var anchor = byId("settings.field.set_stop_on_buy");
    var card = anchor && anchor.closest ? anchor.closest(".set-card") : null;
    if (!card) return;
    var row = document.createElement("div");
    row.className = "set-row";
    var label = document.createElement("span");
    label.textContent = "显示浮盈比例";
    var btn = document.createElement("button");
    btn.className = "seg-btn dark";
    btn.setAttribute("data-id", DISPLAY_TOGGLE);
    btn.setAttribute("data-test", DISPLAY_TOGGLE);
    btn.setAttribute("aria-pressed", "true");
    btn.setAttribute("title", "关掉只显示金额；比例仍由内核计算");
    btn.textContent = "开";
    row.appendChild(label);
    row.appendChild(btn);
    var note = card.querySelector(".set-note");
    card.insertBefore(row, note || null);
    JJS.on(DISPLAY_TOGGLE, onDisplayToggle);
  }

  function mount() {
    if (installed || !JJS.on) return;
    installed = true;

    BOOL_FIELDS.forEach(function (name) {
      JJS.on("settings.field." + name, onBool(name));
    });
    NUM_FIELDS.forEach(function (name) {
      JJS.on("settings.field." + name, function (el) {
        // 值在 change/Enter 时提交（change 事件由 app.js 统一转到这里）
        var apply = onNumber(name);
        apply(el);
      });
    });
    JJS.on("settings.field.pool_filter", onPool);
    mountDisplayRow();

    JJS.on("theme.export", exportTheme);
    JJS.on("theme.import", pickThemeFile);
    JJS.on("settings.data.pack_import", pickPack);
    JJS.on("settings.data.pack_remove", removePack);   // 票 24：删除入口（先确认，再真删）
    JJS.on("start.install", pickPack);          // 首页空态那一行的入口（票 13）
    JJS.on("settings.data.pack_export", exportArchivePack);
    mountPackEntry();

    var themeFile = document.getElementById("theme-file");
    if (themeFile) {
      themeFile.addEventListener("change", function () {
        var file = themeFile.files && themeFile.files[0];
        themeFile.value = "";
        if (!file) return;
        readTextFile(file).then(function (text) {
          importThemeFromText(text, file.name);
        }).catch(function (err) { toast(err.message); });
      });
    }
  }

  JJS.screens.settings = {
    mount: mount,
    render: render,
    /* 门与排障用的口子（不是产品入口） */
    _readTextFile: readTextFile,
    BOOL_FIELDS: BOOL_FIELDS,
    NUM_FIELDS: NUM_FIELDS,
    DISPLAY_FIELDS: DISPLAY_FIELDS
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount);
  } else {
    mount();
  }
})();

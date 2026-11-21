/* chart.js · K 线渲染（票 04 落地；05 缩放 / 08 指标 / 13 标注在这上面扩展）
   ============================================================================
   `JJS.chart.render(bars, opts)` —— 唯一入口。数据**只能**来自快照的 `chart.bars`
   （内核已按已揭示根数裁好，`docs/03` §10），本文件不算任何指标、不造任何数据。

   opts（全部可选，为后面几票留的钩子）：
     hideDate   隐藏日期时横轴只给 `T-N`（`docs/04` §8 的 ORIGIN_TICK）
     visible    只看尾部 N 根（05 的缩放；缺省 = 全部已揭示）。**裁剪只在这里**：
                内核给的 `chart.bars` 永远是全量已揭示，别在两边都裁。
     lines      [{color, data:[v|null,…]}]；08 算好的均线这样递进来。长度可以给整段
                已揭示（尾部按可见窗口对齐），也可以只给可见段 —— 两种都认。
     period     周期键（`1d` …），只在图例上用
     decimals   价格小数位（默认 2）

   可见窗口边界：`JJS.chart.windowInfo()` → `{from, visible, total}`（08/13 按 index
   摆线/摆标记时用它换算横坐标，`index < from` 的内容不在窗口里）。

   宿主：`[data-id="chart.canvas"]`（`.chart-wrap`）。颜色一律取 token
   （`--up/--down/--line/--muted/--chart-bg/--accent/--fg`），本文件不写死颜色，
   也不改布局 —— 尺寸取自宿主的 clientWidth/clientHeight。
*/
(function () {
  "use strict";

  var JJS = (window.JJS = window.JJS || {});
  var NS = "http://www.w3.org/2000/svg";
  var HOST = '[data-id="chart.canvas"]';
  var svgByWrap = new WeakMap();
  /* 最近一次画的东西：窗口尺寸变了要按同一份数据重画（不重新取数） */
  var lastBars = [];
  var lastOpts = null;
  var lastKey = "";
  /* 最近一次画的可见窗口：`{from, visible, total}`（08/13 按 index 摆放时读它） */
  var lastWindow = { from: 0, visible: 0, total: 0 };
  var painted = { w: 0, h: 0 };

  /* 重画判据：数据尾/根数/可见根数/隐藏日期/主题/画布尺寸，任一变了才重画。
     界面 4 Hz 取快照，461 根 K 线每秒重画 4 次纯属浪费；而训练中的 bars 是
     「只追加、末根可被替换」，所以这几项足够覆盖真实变化。 */
  function paintKey(all, opts, w, h) {
    var first = all[0] || {};
    var last = all[all.length - 1] || {};
    return [w, h, document.body.dataset.theme || "", opts.hideDate ? 1 : 0,
            opts.visible || 0, all.length, first.t, first.c, last.t, last.c,
            (opts.lines || []).length].join("|");
  }

  function host() {
    return document.querySelector(HOST);
  }

  function cssv(name, fallback) {
    var v = getComputedStyle(document.body).getPropertyValue(name).trim();
    return v || fallback;
  }

  /* 宿主里那张 svg：没有就建一张（样式用 inline，styles.css 由票 02 拥有） */
  function svgFor(wrap) {
    var svg = svgByWrap.get(wrap);
    if (svg && svg.parentNode === wrap) return svg;
    svg = wrap.querySelector("svg.chart-svg");
    if (!svg) {
      svg = document.createElementNS(NS, "svg");
      svg.setAttribute("class", "chart-svg");
      svg.setAttribute("data-role", "kline");
      svg.style.position = "absolute";
      svg.style.inset = "0";
      svg.style.width = "100%";
      svg.style.height = "100%";
      svg.style.display = "block";
      wrap.insertBefore(svg, wrap.firstChild);
    }
    svgByWrap.set(wrap, svg);
    return svg;
  }

  function num(v, digits) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return n.toFixed(digits == null ? 2 : digits);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  /* 横轴刻度：隐藏日期只给 `T-N`（绝不出现月份），否则给 MM-DD。
     `index` 是**已揭示序列里的绝对下标**、`total` 是已揭示全量 —— 缩放后可见窗口
     是尾巴上的一段（`from`），所以刻度必须按绝对下标算，`T-1` 永远是当前根（票 05）。 */
  function tickLabel(bar, index, total, hideDate) {
    if (hideDate || !bar || !bar.t) return "T-" + (total - index);
    var text = String(bar.t);
    return text.length >= 10 ? text.slice(5) : text;
  }

  function render(bars, opts) {
    var wrap = host();
    if (!wrap) return 0;
    var o = opts || {};
    var svg = svgFor(wrap);
    var all = Array.isArray(bars) ? bars : [];
    lastBars = all;
    lastOpts = o;
    var w = Math.max(240, wrap.clientWidth | 0);
    var h = Math.max(120, wrap.clientHeight | 0);
    painted = { w: wrap.clientWidth | 0, h: wrap.clientHeight | 0 };
    if (JJS.chart && JJS.chart.observe) JJS.chart.observe();
    var key = paintKey(all, o, w, h);
    if (!all.length) {
      lastKey = key;
      svg.innerHTML = "";
      svg.setAttribute("data-count", "0");
      return 0;
    }
    if (key === lastKey) return all.length;      // 同一份数据、同一画布：不重画
    lastKey = key;
    svg.setAttribute("viewBox", "0 0 " + w + " " + h);
    svg.setAttribute("width", w);
    svg.setAttribute("height", h);
    svg.setAttribute("preserveAspectRatio", "none");

    var visible = o.visible > 0 ? Math.min(o.visible | 0, all.length) : all.length;
    var from = all.length - visible;
    var data = all.slice(from);
    /* 可见窗口的边界：08/13 要按 index 摆放线条/标记时读这一份（别自己再算一遍） */
    lastWindow = { from: from, visible: visible, total: all.length };
    /* 08 递进来的线：整段已揭示就给整段，这里取尾部与可见窗口对齐（票 05 的缩放） */
    var lineSeries = (o.lines || []).map(function (line) {
      return { line: line, data: (line && line.data ? line.data : []).slice(-data.length) };
    });
    var colors = {
      up: cssv("--up", "#ea3b3b"),
      down: cssv("--down", "#18a05a"),
      line: cssv("--line", "#e3e8f0"),
      muted: cssv("--muted", "#69747f"),
      bg: cssv("--chart-bg", "#ffffff"),
      accent: cssv("--accent", "#e8467c"),
      fg: cssv("--fg", "#0e1726")
    };
    var digits = o.decimals == null ? 2 : o.decimals;
    var padL = 10, padR = 62, padT = 14, padB = 24;
    var innerW = Math.max(40, w - padL - padR);
    var innerH = Math.max(40, h - padT - padB);
    var step = innerW / data.length;
    var bodyW = Math.max(1.6, Math.min(18, step * 0.58));

    var hi = -Infinity, lo = Infinity;
    data.forEach(function (d) {
      if (d.h > hi) hi = d.h;
      if (d.l < lo) lo = d.l;
    });
    lineSeries.forEach(function (item) {
      item.data.forEach(function (v) {
        var n = Number(v);
        if (!isFinite(n) || n === 0) return;
        if (n > hi) hi = n;
        if (n < lo) lo = n;
      });
    });
    if (!isFinite(hi) || !isFinite(lo) || hi === lo) {
      hi = (isFinite(hi) ? hi : 0) + 1;
      lo = isFinite(lo) ? lo : 0;
      lo = hi - 2 > lo ? lo : hi - 2;
    }
    var pad = (hi - lo) * 0.08;
    var maxP = hi + pad, minP = lo - pad;
    var yP = function (v) { return padT + innerH * (1 - (v - minP) / (maxP - minP)); };
    var xC = function (i) { return padL + step * i + step / 2; };

    var out = [];
    out.push('<rect x="0" y="0" width="' + w + '" height="' + h + '" fill="' + colors.bg + '"/>');

    // 网格 + 右侧价格轴
    var g, v, y;
    for (g = 0; g <= 4; g++) {
      v = minP + (maxP - minP) * g / 4;
      y = yP(v);
      out.push('<line x1="' + padL + '" y1="' + y + '" x2="' + (w - padR) + '" y2="' + y +
        '" stroke="' + colors.line + '" stroke-width="1" stroke-dasharray="3 5" opacity=".75"/>');
      out.push('<text x="' + (w - padR + 7) + '" y="' + (y + 3.5) + '" fill="' + colors.muted +
        '" font-size="10.5" font-family="Bahnschrift,sans-serif">' + num(v, digits) + "</text>");
    }
    var cols = Math.min(6, data.length);
    for (g = 1; g <= cols; g++) {
      var gx = padL + innerW * g / (cols + 1);
      out.push('<line x1="' + gx + '" y1="' + padT + '" x2="' + gx + '" y2="' + (padT + innerH) +
        '" stroke="' + colors.line + '" stroke-width="1" stroke-dasharray="3 5" opacity=".45"/>');
    }

    // 蜡烛：影线 + 实体（红涨绿跌，docs/02 §1 的语义不在可调范围）
    data.forEach(function (d, i) {
      var x = xC(i);
      var col = d.c >= d.o ? colors.up : colors.down;
      var yHigh = yP(d.h), yLow = yP(d.l);
      var yTop = yP(Math.max(d.o, d.c)), yBot = yP(Math.min(d.o, d.c));
      out.push('<line x1="' + x + '" y1="' + yHigh + '" x2="' + x + '" y2="' + yLow +
        '" stroke="' + col + '" stroke-width="1"/>');
      out.push('<rect x="' + (x - bodyW / 2) + '" y="' + yTop + '" width="' + bodyW +
        '" height="' + Math.max(1, yBot - yTop) + '" fill="' + col + '" rx="0.8"/>');
    });

    // 08 递进来的线（均线之类）：按可见窗口对齐，null 断开
    lineSeries.forEach(function (item) {
      var line = item.line;
      if (!line) return;
      var path = "", started = false;
      item.data.forEach(function (val, i) {
        var n = Number(val);
        if (val == null || !isFinite(n)) { started = false; return; }
        path += (started ? "L" : "M") + xC(i).toFixed(1) + " " + yP(n).toFixed(1) + " ";
        started = true;
      });
      if (path) {
        out.push('<path d="' + path.trim() + '" fill="none" stroke="' + (line.color || colors.muted) +
          '" stroke-width="' + (line.width || 1.2) + '" stroke-linejoin="round" opacity=".9"/>');
      }
    });

    // 最新价：虚线 + 右侧标签
    var last = data[data.length - 1];
    var lastY = yP(last.c);
    out.push('<line x1="' + padL + '" y1="' + lastY + '" x2="' + (w - padR) + '" y2="' + lastY +
      '" stroke="' + colors.accent + '" stroke-width="1" stroke-dasharray="4 4" opacity=".85"/>');
    out.push('<rect x="' + (w - padR + 2) + '" y="' + (lastY - 9) + '" width="54" height="18" rx="4" fill="' +
      colors.accent + '"/>');
    out.push('<text x="' + (w - padR + 29) + '" y="' + (lastY + 3.5) + '" fill="#fff" font-size="10.5" ' +
      'text-anchor="middle" font-family="Bahnschrift,sans-serif">' + num(last.c, digits) + "</text>");

    // 横轴：T-N（隐藏日期）或 MM-DD；只在能放下的密度上标。
    // 索引按**已揭示序列的绝对下标**给（`from + i`），缩放后 T-1 仍是当前根（票 05）
    var everyN = Math.max(1, Math.ceil(data.length / 8));
    for (var i = 0; i < data.length; i += everyN) {
      out.push('<text x="' + xC(i) + '" y="' + (h - 7) + '" fill="' + colors.muted +
        '" font-size="10" text-anchor="middle" font-family="Bahnschrift,sans-serif">' +
        esc(tickLabel(data[i], from + i, all.length, !!o.hideDate)) + "</text>");
    }
    if ((data.length - 1) % everyN !== 0) {
      out.push('<text x="' + xC(data.length - 1) + '" y="' + (h - 7) + '" fill="' + colors.muted +
        '" font-size="10" text-anchor="end" font-family="Bahnschrift,sans-serif">' +
        esc(tickLabel(last, all.length - 1, all.length, !!o.hideDate)) + "</text>");
    }

    svg.innerHTML = out.join("");
    svg.setAttribute("data-count", String(data.length));
    svg.setAttribute("data-visible", String(visible));
    svg.setAttribute("data-last", num(last.c, digits));
    return data.length;
  }

  function reset() {
    var wrap = host();
    if (!wrap) return;
    var svg = svgFor(wrap);
    svg.innerHTML = "";
    svg.setAttribute("data-count", "0");
    svg.removeAttribute("data-last");
    lastKey = "";                                 // 清空后同一份数据也要能重画
    lastWindow = { from: 0, visible: 0, total: 0 };
    wrap.querySelectorAll(".marker").forEach(function (n) { n.remove(); });
  }

  JJS.chart = {
    host: host,
    render: render,
    reset: reset,
    /* 可见窗口边界（票 05）：`from` = 窗口首根在已揭示序列里的下标，`visible` = 根数，
       `total` = 已揭示全量。08 画指标线、13 摆标记都按 `index - from` 定横坐标，
       `index < from` 的标记不在窗口里（跳过，别画到图外）。 */
    windowInfo: function () {
      return { from: lastWindow.from, visible: lastWindow.visible, total: lastWindow.total };
    },
    markers: function (/* snapshot */) { /* 10/13：买卖点与备注 */ },
    crosshair: function (/* on */) { /* 05：十字光标 */ },
    ruler: function (/* on, mode */) { /* 13：尺子 */ },
    /* 从整份快照直接画（界面只有这一个调用点，别的票别自己拼 opts） */
    renderSnapshot: function (snapshot) {
      var chart = (snapshot && snapshot.chart) || {};
      var session = (snapshot && snapshot.session) || {};
      return render(chart.bars || [], {
        hideDate: session.hide_date !== false,
        visible: chart.zoom && chart.zoom.visible,
        period: chart.period,
        lines: (chart.indicators && chart.indicators.lines) || []
      });
    }
  };

  /* 窗口尺寸变了就重画（最大/还原；数据不变，不重新取数） */
  if (typeof ResizeObserver === "function") {
    var observer = new ResizeObserver(function () {
      if (!lastOpts || !lastBars.length) return;
      var wrap = host();
      if (!wrap) return;
      var w = wrap.clientWidth | 0;
      var h = wrap.clientHeight | 0;
      if (w === painted.w && h === painted.h) return;
      render(lastBars, lastOpts);
    });
    var observeOnce = function () {
      var wrap = host();
      if (wrap && observer.__wrap !== wrap) {
        observer.observe(wrap);
        observer.__wrap = wrap;
      }
    };
    JJS.chart.observe = observeOnce;
    JJS.chart.paint = function () {                 // 进实战屏时调一次
      observeOnce();
      var wrap = host();
      if (wrap) painted = { w: wrap.clientWidth | 0, h: wrap.clientHeight | 0 };
      if (lastOpts) render(lastBars, lastOpts);
    };
  }
})();

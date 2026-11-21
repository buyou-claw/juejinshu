/* chart.js · K 线渲染（票 04 落地；05 缩放 / 08 指标 / 13 标注·尺子·止损·大盘叠加）
   ============================================================================
   `JJS.chart.render(bars, opts)` —— 唯一入口。数据**只能**来自快照的 `chart.bars`
   （内核已按已揭示根数裁好，`docs/03` §10），本文件不算任何指标、不造任何数据。

   opts（全部可选，为后面几票留的钩子）：
     hideDate   隐藏日期时横轴只给 `T-N`（`docs/04` §8 的 ORIGIN_TICK）
     visible    只看尾部 N 根（05 的缩放；缺省 = 全部已揭示）
     lines      [{color, data:[v|null,…]}]，与可见段等长；08 算好的均线这样递进来
     period     周期键（`1d` …），只在图例上用
     decimals   价格小数位（默认 2）
     annotations  [{index,text}]      票 13：`chart.annotations`（文字标注贴在那根上）
     ruler        {bar1,bar2,price1,price2,label}  票 13：`chart.ruler`（两点量度）
     stop         number|null         票 13：`account.stop_price`（止损线）
     overlay      {covered,ratios,pct,label}       票 13：`chart.overlay`（归一化比值）
     lineWidth    线宽系数（图表设置，缺省 1）

   命中：`indexAt(clientX)` / `priceAt(clientY)` / `barX(index)` / `yOf(price)` ——
   右键层先用它们把「点到第几根、什么价」算出来，再发 `mark.*` 命令（本文件不算口径）。

   宿主：`[data-id="chart.canvas"]`（`.chart-wrap`）。颜色一律取 token
   （`--up/--down/--line/--muted/--chart-bg/--accent/--fg/--overlay`），本文件不写死颜色，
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
  var painted = { w: 0, h: 0 };
  /* 最近一次画的几何（命中要把屏幕坐标换算成「第几根 / 什么价」） */
  var geom = null;

  /* 重画判据：数据尾/根数/可见根数/隐藏日期/主题/画布尺寸/叠加·标注·尺子·止损，
     任一变了才重画。界面 4 Hz 取快照，461 根 K 线每秒重画 4 次纯属浪费；而训练中的
     bars 是「只追加、末根可被替换」，这几项足够覆盖真实变化。 */
  function paintKey(all, opts, w, h) {
    var first = all[0] || {};
    var last = all[all.length - 1] || {};
    var overlay = opts.overlay || {};
    var ruler = opts.ruler || {};
    return [w, h, document.body.dataset.theme || "", opts.hideDate ? 1 : 0,
            opts.visible || 0, all.length, first.t, first.c, last.t, last.c,
            (opts.lines || []).length,
            JSON.stringify(opts.annotations || []),
            ruler.label || "",
            opts.stop == null ? "" : opts.stop,
            overlay.covered ? "on" : "off", overlay.last == null ? "" : overlay.last,
            opts.lineWidth || 1].join("|");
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

  /* 横轴刻度：隐藏日期只给 `T-N`（绝不出现月份），否则给 MM-DD */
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
    var colors = {
      up: cssv("--up", "#ea3b3b"),
      down: cssv("--down", "#18a05a"),
      line: cssv("--line", "#e3e8f0"),
      muted: cssv("--muted", "#69747f"),
      bg: cssv("--chart-bg", "#ffffff"),
      accent: cssv("--accent", "#e8467c"),
      fg: cssv("--fg", "#0e1726"),
      overlay: cssv("--overlay", "#c08a00")
    };
    var digits = o.decimals == null ? 2 : o.decimals;
    var lw = Math.max(0.6, Number(o.lineWidth) || 1);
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
    (o.lines || []).forEach(function (line) {
      (line && line.data ? line.data : []).forEach(function (v) {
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
    /* 命中用的几何：`indexAt/priceAt/yOf/barX` 都读这一份（不重新算一遍布局） */
    geom = { w: w, h: h, padL: padL, padR: padR, padT: padT, padB: padB,
             innerW: innerW, innerH: innerH, step: step, n: data.length, from: from,
             minP: minP, maxP: maxP };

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
        '" stroke="' + col + '" stroke-width="' + lw + '"/>');
      out.push('<rect x="' + (x - bodyW / 2) + '" y="' + yTop + '" width="' + bodyW +
        '" height="' + Math.max(1, yBot - yTop) + '" fill="' + col + '" rx="0.8"/>');
    });

    // 08 递进来的线（均线之类）：与可见段等长，null 断开
    (o.lines || []).forEach(function (line) {
      if (!line || !line.data) return;
      var path = "", started = false;
      line.data.slice(0, data.length).forEach(function (val, i) {
        var n = Number(val);
        if (val == null || !isFinite(n)) { started = false; return; }
        path += (started ? "L" : "M") + xC(i).toFixed(1) + " " + yP(n).toFixed(1) + " ";
        started = true;
      });
      if (path) {
        out.push('<path d="' + path.trim() + '" fill="none" stroke="' + (line.color || colors.muted) +
          '" stroke-width="' + ((line.width || 1.2) * lw) + '" stroke-linejoin="round" opacity=".9"/>');
      }
    });

    // 票 13：大盘对照（归一化比值 × 窗口首根收盘 → 与蜡烛同一套价格标度）
    var overlay = o.overlay;
    if (overlay && overlay.covered && (overlay.ratios || []).length >= all.length && data.length) {
      var basePrice = Number(data[0].c) || 0;
      var oPath = "", oStarted = false;
      for (var oi = 0; oi < data.length; oi++) {
        var ratio = Number((overlay.ratios || [])[from + oi]);
        if (!isFinite(ratio) || ratio <= 0) { oStarted = false; continue; }
        oPath += (oStarted ? "L" : "M") + xC(oi).toFixed(1) + " " +
          yP(basePrice * ratio).toFixed(1) + " ";
        oStarted = true;
      }
      if (oPath) {
        out.push('<g data-role="overlay" data-index="' + esc(overlay.index || "") + '">' +
          '<path d="' + oPath.trim() + '" fill="none" stroke="' + colors.overlay +
          '" stroke-width="' + (1.2 * lw) + '" stroke-linejoin="round" opacity=".95"/></g>');
      }
    }

    // 票 13：两点量度（尺子）—— 两根竖线 + 价格差/幅度/根数
    var ruler = o.ruler;
    if (ruler && isFinite(Number(ruler.bar1)) && isFinite(Number(ruler.bar2))) {
      var r1 = Number(ruler.bar1) - from, r2 = Number(ruler.bar2) - from;
      var p1 = Number(ruler.price1), p2 = Number(ruler.price2);
      if (r1 >= 0 && r2 >= 0 && r1 < data.length && r2 < data.length &&
          isFinite(p1) && isFinite(p2)) {
        var rx1 = xC(r1), rx2 = xC(r2);
        var ry1 = yP(p1), ry2 = yP(p2);
        out.push('<g data-role="ruler">' +
          '<line x1="' + rx1 + '" y1="' + padT + '" x2="' + rx1 + '" y2="' + (padT + innerH) +
          '" stroke="' + colors.muted + '" stroke-width="1" stroke-dasharray="2 3" opacity=".8"/>' +
          '<line x1="' + rx2 + '" y1="' + padT + '" x2="' + rx2 + '" y2="' + (padT + innerH) +
          '" stroke="' + colors.muted + '" stroke-width="1" stroke-dasharray="2 3" opacity=".8"/>' +
          '<line x1="' + rx1 + '" y1="' + ry1 + '" x2="' + rx2 + '" y2="' + ry2 +
          '" stroke="' + colors.accent + '" stroke-width="' + (1.2 * lw) + '"/>' +
          '<circle cx="' + rx1 + '" cy="' + ry1 + '" r="2.6" fill="' + colors.accent + '"/>' +
          '<circle cx="' + rx2 + '" cy="' + ry2 + '" r="2.6" fill="' + colors.accent + '"/>' +
          '<text x="' + ((rx1 + rx2) / 2) + '" y="' + (Math.min(ry1, ry2) - 7) +
          '" fill="' + colors.accent + '" font-size="10.5" text-anchor="middle" ' +
          'font-family="Bahnschrift,sans-serif">' + esc(ruler.label || "") + "</text></g>");
      }
    }

    // 票 13：止损线（`account.stop_price`）—— 一条横线 + 左侧标签
    var stop = o.stop == null ? null : Number(o.stop);
    if (stop != null && isFinite(stop) && stop > 0) {
      var sy = yP(stop);
      if (sy >= padT - 1 && sy <= padT + innerH + 1) {
        out.push('<g data-role="stop" data-price="' + num(stop, digits) + '">' +
          '<line x1="' + padL + '" y1="' + sy + '" x2="' + (w - padR) + '" y2="' + sy +
          '" stroke="' + colors.down + '" stroke-width="' + (1.2 * lw) +
          '" stroke-dasharray="6 4" opacity=".95"/>' +
          '<text x="' + (padL + 4) + '" y="' + (sy - 4) + '" fill="' + colors.down +
          '" font-size="10.5" font-family="Bahnschrift,sans-serif">止损 ' +
          num(stop, digits) + "</text></g>");
      }
    }

    // 票 13：文字标注（贴在那根 K 线的收盘价上方）
    (o.annotations || []).forEach(function (note) {
      var idx = Number(note && note.index) - from;
      var text = note && note.text ? String(note.text) : "";
      if (!text || !(idx >= 0) || idx >= data.length) return;
      var ax = xC(idx);
      var ay = Math.max(padT + 9, yP(Number(data[idx].c) || minP) - 9);
      out.push('<g data-role="annotations" data-index="' + esc(note.index) + '">' +
        '<line x1="' + ax + '" y1="' + ay + '" x2="' + ax + '" y2="' + (ay + 7) +
        '" stroke="' + colors.accent + '" stroke-width="1" opacity=".8"/>' +
        '<text x="' + ax + '" y="' + ay + '" fill="' + colors.accent +
        '" font-size="10.5" text-anchor="middle" font-family="Microsoft YaHei UI,sans-serif">' +
        esc(text) + "</text></g>");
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

    // 横轴：T-N（隐藏日期）或 MM-DD；只在能放下的密度上标
    var everyN = Math.max(1, Math.ceil(data.length / 8));
    for (var i = 0; i < data.length; i += everyN) {
      out.push('<text x="' + xC(i) + '" y="' + (h - 7) + '" fill="' + colors.muted +
        '" font-size="10" text-anchor="middle" font-family="Bahnschrift,sans-serif">' +
        esc(tickLabel(data[i], i, data.length, !!o.hideDate)) + "</text>");
    }
    if ((data.length - 1) % everyN !== 0) {
      out.push('<text x="' + xC(data.length - 1) + '" y="' + (h - 7) + '" fill="' + colors.muted +
        '" font-size="10" text-anchor="end" font-family="Bahnschrift,sans-serif">' +
        esc(tickLabel(last, data.length - 1, data.length, !!o.hideDate)) + "</text>");
    }

    svg.innerHTML = out.join("");
    svg.setAttribute("data-count", String(data.length));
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
    geom = null;
    wrap.querySelectorAll(".marker").forEach(function (n) { n.remove(); });
  }

  /* ── 命中：屏幕坐标 → 「第几根 / 什么价」（票 13 的右键层用）─────────────
     坐标一律是**视口坐标**（`ev.clientX/clientY`），与 CDP 的鼠标事件同一套。 */

  function wrapBox() {
    var wrap = host();
    return wrap ? wrap.getBoundingClientRect() : null;
  }

  /** 最近的 K 线下标（= `chart.bars` 的下标）；找不到返回 null。 */
  function indexAt(clientX) {
    var box = wrapBox();
    if (!box || !geom || !geom.n) return null;
    var x = Number(clientX) - box.left;
    var i = Math.round((x - geom.padL - geom.step / 2) / geom.step);
    if (!isFinite(i) || i < 0 || i >= geom.n) return null;
    return geom.from + i;
  }

  /** 该 y 对应的价格（价格轴线性反算）；在图外返回 null。 */
  function priceAt(clientY) {
    var box = wrapBox();
    if (!box || !geom) return null;
    var y = Number(clientY) - box.top;
    if (y < geom.padT || y > geom.padT + geom.innerH) return null;
    var span = geom.maxP - geom.minP;
    if (!(span > 0)) return null;
    return geom.minP + span * (1 - (y - geom.padT) / geom.innerH);
  }

  /** 价格 → 视口 y（放不进去也照算，调用方自己判断）。 */
  function yOf(price) {
    var box = wrapBox();
    if (!box || !geom) return null;
    var span = geom.maxP - geom.minP;
    if (!(span > 0)) return null;
    return box.top + geom.padT + geom.innerH * (1 - (Number(price) - geom.minP) / span);
  }

  /** 第 index 根的中心 x（视口坐标）；越界返回 null。 */
  function barX(index) {
    var box = wrapBox();
    if (!box || !geom) return null;
    var i = Number(index) - geom.from;
    if (!isFinite(i) || i < 0 || i >= geom.n) return null;
    return box.left + geom.padL + geom.step * i + geom.step / 2;
  }

  JJS.chart = {
    host: host,
    render: render,
    reset: reset,
    markers: function (/* snapshot */) { /* 10/13：买卖点与备注 */ },
    crosshair: function (/* on */) { /* 05：十字光标 */ },
    ruler: function (/* on, mode */) { /* 13：尺子 */ },
    indexAt: indexAt,
    priceAt: priceAt,
    yOf: yOf,
    barX: barX,
    geometry: function () { return geom ? Object.assign({}, geom) : null; },
    /* 从整份快照直接画（界面只有这一个调用点，别的票别自己拼 opts） */
    renderSnapshot: function (snapshot) {
      var chart = (snapshot && snapshot.chart) || {};
      var session = (snapshot && snapshot.session) || {};
      var account = (snapshot && snapshot.account) || {};
      return render(chart.bars || [], {
        hideDate: session.hide_date !== false,
        visible: chart.zoom && chart.zoom.visible,
        period: chart.period,
        lines: (chart.indicators && chart.indicators.lines) || [],
        annotations: chart.annotations || [],
        ruler: chart.ruler || null,
        stop: account.stop_price,
        overlay: chart.overlay || null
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

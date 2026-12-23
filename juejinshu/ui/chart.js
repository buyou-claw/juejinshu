/* chart.js · K 线渲染（票 04 落地；05 缩放 / 08 周期与指标 / 13 标注在这上面扩展）   ============================================================================
   `JJS.chart.render(bars, opts)` —— 唯一入口。数据**只能**来自快照的 `chart.bars`
   （内核已按已揭示根数裁好，`docs/03` §10），本文件不算任何指标、不造任何数据：
   指标的序列是内核算好递进来的（`chart.indicators.main_lines / sub_lines`）。

   **内核已经做过窗口化（票 19）**：`chart.bars` 是「这一帧要画的那一段」——
   左侧上下文最多 `CONTEXT_BARS` 根，可见根数超过一屏列数时按屏幕列合并，
   换算表在 `chart.frame = {from, every, bars, total}`（`docs/03` §7）。
   所以这里**不再对数据做第二刀裁剪**：`opts.visible` 只用来截「可往左翻的余量」
   （内核多带 `PAN_MARGIN` 根），`mergeColumns` 只在窗口密到一根不到 1px 时才跑。

   opts（全部可选，为后面几票留的钩子）：
     hideDate   隐藏日期时横轴只给 `T-N`（`docs/04` §8 的 ORIGIN_TICK）
     visible    只看尾部 N 根（05 的缩放；缺省 = 全部）。**取尾部的那一刀在这里**，
                但它只吃内核多带的余量（`chart.frame` 的 `total` 是已揭示真根数，
                `bars` 是图元数）—— 100% 时 `visible` ≥ 图元数，`from` 恒为 0。
                 票 01（`adr/0020` 决定 4）：8 个级别都是「开局第一根 → 当前游标」的整段，
                 于是 100% 在 5 分钟档上是上万根；票 19 起内核按屏宽合并成 ≤1200 个图元，
                 当一根不到 1px 时再按屏幕列合并（`mergeColumns`，一列一根 1px 蜡烛）。
      lines      [{key,color,kind,data:[v|null,…]}]，主图叠加（MA/BOLL/KTN…）；08 递进来。
                 长度 = 图元数（与 `chart.bars` 等长）；已放大到 `every == 1` 时就是真 bar

   可见窗口边界：`JJS.chart.windowInfo()` → `{from, visible, total}`（08/13 按 index
   摆线/摆标记时用它换算横坐标，`index < from` 的内容不在窗口里）。
     subLines   同形状，副图（2 面 3 区的第 3 区）；08 递进来
     mainKey    主图指标键（图例用）
     subKey     副图指标键（图例用）
     params     {指标键: {参数名: 值}}（图例上印「MACD 12 26 9」）
     period     周期键（`1d` …），只在图例上用
     decimals   价格小数位（默认 2）
     annotations  [{index,text}]      票 13：`chart.annotations`（文字标注贴在那根上）
     ruler        {bar1,bar2,price1,price2,label}  票 13：`chart.ruler`（两点量度）
     stop         number|null         票 13：`account.stop_price`（止损线）
     overlay      {covered,ratios,pct,label}       票 13：`chart.overlay`（归一化比值）
     drawings     [{id,kind,period,points:{index,price,date?},levels?,visible}] 票 11/10：
                  `chart.drawings`（画线八项）。`index` 是内核按**当前级别**反查出来的下标
                  （存的是日期，`adr/0021` 决定 4）；`visible=false` = 日期不在图上，整条不画
     lineWidth    线宽系数（图表设置，缺省 1）

   命中：`indexAt(clientX)` / `priceAt(clientY)` / `barX(index)` / `yOf(price)` ——
   右键层先用它们把「点到第几根、什么价」算出来，再发 `mark.*` 命令（本文件不算口径）。

   版面（`docs/02` §4）：主图 60% / 量窗 13% / 副图 27%（`RATIO`），间隙固定；
   三块共用同一条横轴，所以缩放（05）只改 `opts.visible`，不用重排。

   宿主：`[data-id="chart.canvas"]`（`.chart-wrap`）。颜色一律取 token
   （`--up/--down/--line/--muted/--chart-bg/--accent/--fg/--overlay`），本文件不写死颜色
   （`adr/0003`：双主题只换 token），也不改布局 —— 尺寸取自宿主的 clientWidth/clientHeight。*/
(function () {
  "use strict";

  var JJS = (window.JJS = window.JJS || {});
  var NS = "http://www.w3.org/2000/svg";
  var HOST = '[data-id="chart.canvas"]';
  /* docs/02 §4：K 线（主图 60% / VOL 13% / MACD 27%）。数组顺序即自上而下的堆叠顺序。 */
  var RATIO = { price: 0.60, vol: 0.13, sub: 0.27 };
  var GAPS = { priceVol: 10, volSub: 18 };
  var svgByWrap = new WeakMap();
  /* 最近一次画的东西：窗口尺寸变了要按同一份数据重画（不重新取数） */
  var lastBars = [];
  var lastOpts = null;
  var lastKey = "";
  /* 最近一次画的可见窗口：`{from, visible, total}`（08/13 按 index 摆放时读它） */
  var lastWindow = { from: 0, visible: 0, total: 0 };
  /* 票 P2-01：**平移偏移**（本地渲染态，单位「根」）。默认 0 = 最新一根贴右；正数 = 往更早看。
     它不是快照字段、不是内核状态：`chart.zoom.visible` / `chart.view` / `session.index`
     一个都不动（`adr/0012` 的两条游标仍分开）。钳位区间只有 `0 … total − visible`，
     所以「可见 == 全部已揭示」时平移是空操作。 */
  var panOffset = 0;
  /* 平移的锚（周期 + 第一根）：换了它就把偏移归 0（见 `renderSnapshot`） */
  var panAnchor = "";
  var painted = { w: 0, h: 0 };
  /* 最近一次画的几何（命中要把屏幕坐标换算成「第几根 / 什么价」） */
  var geom = null;
  /* 最近一次渲染用的颜色/线宽/小数位（票 09：拖拽预览要与落笔同一套配色与精度） */
  var lastPalette = null;
  /* 票 11：正在编辑（选中 / 绘制中）的那条线 —— 端点圆点只给它画；`editingHide` 时
     主图层这一条整个让开（整条拖动中形状由覆盖层跟手画）。**不进 `paintKey`**：
     它不是数据，是「谁在被编辑」，换人时由 `setEditing` 自己清 key 重画一次。 */
  var editingId = "";
  var editingHide = false;
  var overlayAnchorMode = "viewport";
  var lastOverlayStats = null;

  /* ── 票 05 · 设备像素比 ────────────────────────────────────────────────
     规则：**表面 = CSS 尺寸 × min(devicePixelRatio, 2)**，绘制坐标永远是 CSS 像素；
     **上限只有这一处**（换到 3 倍屏只改这个数字）。

     这个渲染器是 SVG（`svg.chart-svg`，`chart.canvas` 是宿主 `div.chart-wrap` 的
     `data-id`），它没有 canvas 那种「backing store 与布局盒子分开」的两层：
     `width/height` 属性**就是**布局尺寸（实测把它设成 2 倍，盒子当场变成 2 倍、
     溢出宿主），而光栅化由浏览器按**真实**设备比例做，本来就是设备像素分辨率 ——
     所以 2.5 倍屏上不会出现「放大后的低分辨率位图」这个失败模式，也不需要
     `setTransform` 那一步：绘制坐标写 CSS 像素、`viewBox` 就是 CSS 尺寸，比例没有第二处。

     于是这条规则在这个渲染器上的可观察产物是：
       1. `data-render-scale` = `min(dpr, 上限)`（宿主上的读数，测试与后续的票读它）；
       2. 比例进重画判据 —— 换屏（只改 DPR、CSS 尺寸一点不动）也按同一条规则重设一次，
          而 2.5 → 3 被上限按住（比例没变）时**一次都不重画**，这就是「成本封顶」的可见后果。
     上限常量留在这里，是因为 P2 的触摸层/工具轨要画 canvas 覆盖层，那时它才是表面尺寸；
     现在它只有一个真值来源，换屏只改一个数字。 */
  var MAX_DPR = 2;
  /* 有效比例：浏览器 DPR 与上限取小；读不到 DPR（老浏览器 / 桩页面）按 1 倍算。 */
  function renderScale() {
    var d = Number(window.devicePixelRatio);
    if (!isFinite(d) || d <= 0) d = 1;
    return Math.min(d, MAX_DPR);
  }
  /* 表面比例：唯一把 `devicePixelRatio` 收到上限之下的地方。
     设备像素的 w/h **没有消费者**（这个渲染器没有 backing store，见上面那段），所以这里只给
     `scale`（评审 N1）；`paintKey` 里也只留它一份，不再把同一维度记两次。 */
  function surfaceScale() {
    return renderScale();
  }

  /* 重画判据：数据尾/根数/可见根数/隐藏日期/主题/表面比例/画布尺寸/周期/指标与参数，
     外加 13 的叠加层（标注/尺子/止损/大盘对照/线宽），任一变了才重画。
     界面 4 Hz 取快照，461 根 K 线每秒重画 4 次纯属浪费；而训练中的
      bars 是「只追加、末根可被替换」，这几项足够覆盖真实变化（改指标参数会改 series）。
     票 05：**表面比例进 key** —— 换屏只改 DPR 时 CSS 尺寸一个像素都不动，
      尺寸项全是旧值，比例项才是唯一会变的那个。 */
  function paintKey(all, opts, w, h, scale) {
    var first = all[0] || {};
    var last = all[all.length - 1] || {};
    var sig = (opts.lines || []).map(function (line) {
      var data = (line && line.data) || [];
      return (line.key || "") + "=" + (data.length ? String(data[data.length - 1]) : "");
    }).join(",");
    var subSig = (opts.subLines || []).map(function (line) {
      var data = (line && line.data) || [];
      return (line.key || "") + "=" + (data.length ? String(data[data.length - 1]) : "");
    }).join(",");
    var overlay = opts.overlay || {};
    var ruler = opts.ruler || {};
    return [w, h, scale,
            document.body.dataset.theme || "", opts.hideDate ? 1 : 0,
            opts.visible || 0, all.length, first.t, first.c, last.t, last.c,
            opts.period || "", opts.mainKey || "", opts.subKey || "",
            JSON.stringify(opts.params || {}), sig, subSig,
            JSON.stringify(opts.annotations || []),
            ruler.label || "",
            opts.stop == null ? "" : opts.stop,
            overlay.covered ? "on" : "off", overlay.index || "", overlayAnchorMode, overlay.last == null ? "" : overlay.last,
            opts.lineWidth || 1,
            /* 票 P2-01：平移偏移也进判据（数据与设置都没变，只是窗口往左挪了几根） */
            "pan=" + panOffset,
            /* 票 10：买卖点标记也进重画判据（理由改了、展开态变了、下标变了都要重摆） */
            markerKey(opts.markers),
            /* 票 11：画线（八项 + 删除 + 撤销都改这一项） */
            JSON.stringify(opts.drawings || [])].join("|");  }

  /* 标记的重画签名：序号/落点/方向/理由/折叠态（气泡展开就是最后一项变了） */
  function markerKey(list) {
    return (list || []).map(function (m) {
      return [m && m.seq, m && m.chart_index, m && m.side,
              m && m.reason, m && m.collapsed ? 1 : 0].join(":");
    }).join(",");
  }

  function host() {
    return document.querySelector(HOST);
  }

  function cssv(name, fallback) {
    var v = getComputedStyle(document.body).getPropertyValue(name).trim();
    return v || fallback;
  }

  /* CSS 长度 token → 数值（`280px` → 280）。读不到就是 0（= 没有下限）：
     这些下限的真值只在 `styles.css` 一处，这里**不再写第二份数字**（评审 S1）。 */
  function cssPx(name) {
    var value = parseFloat(cssv(name, ""));
    return isFinite(value) ? value : 0;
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

  /* 价格标签（票 20）：价格轴 / 末价 / 止损 / 黄金分割上的数都是**价格**，
     照 `core/format.py` 的量级口径（≥1 元两位、<1 元三位）印；界面侧只有
     `JJS.priceText` 一个出口（app.js），本文件不另写 `toFixed(2)`。 */
  function priceLabel(v) {
    if (window.JJS && JJS.priceText) return JJS.priceText(v);
    return num(v, 2);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  /* 横轴刻度：隐藏日期只给 `T-N`（绝不出现月份），否则给 MM-DD（分钟周期给 HH:MM）。
     `index` 是**已揭示序列里的绝对下标**、`total` 是已揭示全量 —— 缩放后可见窗口
     是尾巴上的一段（`from`），所以刻度必须按绝对下标算，`T-1` 永远是当前根（票 05）。 */
  function tickLabel(bar, index, total, hideDate) {
    if (hideDate || !bar || !bar.t) return "T-" + (total - index);
    var text = String(bar.t);
    if (text.length >= 16) return text.slice(11);          // 分钟：只要 HH:MM
    return text.length >= 10 ? text.slice(5) : text;
  }

  /* 主题给的线条色（`adr/0003`：颜色只从 token 来）；指标自己钉死的色（MA5/10/20）优先。
     不含 `--fg`：主图第 4~6 条线压在 K 线上，正黑不描边就看不清（v1 那边是绿/灰/红）。 */
  function palette(colors) {
    return [colors.accent, colors.up, colors.down, colors.muted];
  }

  function lineColor(line, colors, index) {
    if (line && line.color) return line.color;
    var list = palette(colors);
    return list[index % list.length];
  }

  /* 把一串 `[值|null]` 画成折线；`null` 断开（前导预热与停牌都不连线） */
  function pathOf(values, xAt, yAt, count) {
    var path = "";
    var started = false;
    for (var i = 0; i < count; i++) {
      var val = values ? values[i] : null;
      var n = Number(val);
      if (val == null || !isFinite(n)) { started = false; continue; }
      path += (started ? "L" : "M") + xAt(i) + " " + yAt(n) + " ";
      started = true;
    }
    return path;
  }

  /* 一组线（主图或副图）的取值区间；`kind=bar` 的线要把 0 包进来 */
  function extent(lines, count, includeZero) {
    var hi = -Infinity, lo = Infinity;
    (lines || []).forEach(function (line) {
      var data = (line && line.data) || [];
      for (var i = 0; i < count; i++) {
        var v = Number(data[i]);
        if (data[i] == null || !isFinite(v)) continue;
        if (v > hi) hi = v;
        if (v < lo) lo = v;
      }
      if (line && line.kind === "bar") includeZero = true;
    });
    if (includeZero) {
      if (isFinite(hi) && hi < 0) hi = 0;
      if (isFinite(lo) && lo > 0) lo = 0;
    }
    return { hi: hi, lo: lo };
  }

  /* 一条线的可见段：内核已按帧裁好（票 19），长度 ≤ 窗口就原样用；只有内核多带的
     `PAN_MARGIN` 根余量需要在这里取尾部。界面别自己再裁一遍数据。 */
  function visibleSlice(values, from, count) {
    var list = Array.isArray(values) ? values : [];
    if (list.length <= count) return list;
    return list.slice(from, from + count);
  }

  /* 同上，按线裁：拷一份标量字段，只换 `data`（不改调用方给的对象） */
  function sliceLines(list, from, count) {
    return (list || []).map(function (line) {
      if (!line) return line;
      var copy = {};
      for (var k in line) {
        if (Object.prototype.hasOwnProperty.call(line, k)) copy[k] = line[k];
      }
      copy.data = visibleSlice(line.data, from, count);
      return copy;
    });
  }

  /* 把一段「一根不到 1px」的 bars 按**屏幕列**合并（票 01 / `adr/0020` 决定 4；
     票 19 起内核已按 `FRAME_COLUMNS` 粗合并过一层，这里只在窗口仍密到 sub-pixel
     时补最后一刀）。

     `xOf(i)` 是第 i 根的中心 x；`Math.round(x)` 相同的根算同一列。合并结果一列一个：

       x    该列的像素中心（`col + 0.5`，1px 竖线才不糊）
       hi   该列里最高的 high（影线上端）
       lo   该列里最低的 low（影线下端）
       o/c  该列**第一根的开盘**与**最后一根的收盘**（蜡烛的方向与实体）
       v    该列的成交量之和（量窗同一列一根柱）

     于是 5,000 根 5 分钟只画 ~1,300 个屏幕列，而不是 5,000 × 2 个节点；放大回步长 ≥1px
     时根本不走这里，逐根一个字节都不变。 */
  function mergeColumns(data, xOf) {
    var out = [];
    var cur = null;
    for (var i = 0; i < data.length; i++) {
      var d = data[i];
      var col = Math.round(xOf(i));
      if (!cur || col !== cur.col) {
        cur = { col: col, x: col + 0.5, hi: d.h, lo: d.l, o: d.o, c: d.c, v: Number(d.v) || 0 };
        out.push(cur);
        continue;
      }
      if (d.h > cur.hi) cur.hi = d.h;
      if (d.l < cur.lo) cur.lo = d.l;
      cur.c = d.c;
      cur.v += Number(d.v) || 0;
    }
    return out;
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
    var scale = surfaceScale();
    painted = { w: wrap.clientWidth | 0, h: wrap.clientHeight | 0, scale: scale };
    if (JJS.chart && JJS.chart.observe) JJS.chart.observe();
    if (wrap.getAttribute("data-render-scale") !== String(scale)) {
      wrap.setAttribute("data-render-scale", String(scale));
    }
    var key = paintKey(all, o, w, h, scale);
    if (!all.length) {
      lastKey = key;
      svg.setAttribute("viewBox", "0 0 " + w + " " + h);
      svg.setAttribute("width", w);
      svg.setAttribute("height", h);
      svg.setAttribute("preserveAspectRatio", "none");
      svg.innerHTML = "";
      svg.setAttribute("data-count", "0");
      paintMarkers([]);
      return 0;
    }
    if (key === lastKey) return all.length;      // 同一份数据、同一画布：不重画
    lastKey = key;
    /* 绘制坐标系 = CSS 像素：`viewBox` 与 `width/height` 都是 CSS 尺寸（两者相等，
       所以 `preserveAspectRatio="none"` 也不缩放）。**这里不写设备像素** ——
       这个 SVG 的属性就是布局尺寸（把它设成 2 倍，盒子当场变成 2 倍、溢出宿主），
       光栅化由浏览器按真实设备比例做。比例只在 `surfaceScale()` 与 `data-render-scale`
       里出现，绘制代码从头到尾只写 CSS 像素。 */
    svg.setAttribute("viewBox", "0 0 " + w + " " + h);
    svg.setAttribute("width", w);
    svg.setAttribute("height", h);
    svg.setAttribute("preserveAspectRatio", "none");

    var visible = o.visible > 0 ? Math.min(o.visible | 0, all.length) : all.length;
    /* 平移偏移在这里钳一次（数据变短/缩放变大都会把偏移顶出区间）：偏移不许把窗口推出左边界 */
    var panMax = Math.max(0, all.length - visible);
    if (panOffset > panMax) panOffset = panMax;
    if (panOffset < 0) panOffset = 0;
    var from = Math.max(0, all.length - visible - panOffset);
    var data = all.slice(from, from + visible);
    /* 可见窗口的边界：08/13 要按 index 摆放线条/标记时读这一份（别自己再算一遍） */
    lastWindow = { from: from, visible: visible, total: all.length };
    /* 08 递进来的线：长度 = 图元数（与 `chart.bars` 等长，票 19）。这里按 `from` 取尾部
       只是吃掉内核多带的「可往左翻」余量，不是对数据做第二刀裁剪；已经只给可见段也认
       （`visibleSlice` 里 `length <= count` 那条分支，票 05 的缩放是唯一的裁剪语义） */
    var lines = sliceLines(o.lines, from, data.length);
    var subLines = sliceLines(o.subLines, from, data.length);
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
    /* 三段式的三级下限（`docs/02` §2.1）：主图 280 / 副图 96 / 量窗 44。数值**只在
       `styles.css` 一处**（`--chart-main-min` / `--chart-sub-min` / `--chart-vol-min`），
       这里只读（评审 S1：三个数曾在这里和 CSS 各写一份，改一处另一处就对不上）。
       放不下时**先压主图**（60% 让到 280），再让副图退到 96，量窗最后退到 44；
       三级都放不下时图表区由 `styles.css` 的 `--chart-min-h` 保证不再缩
       （改让 `.screen.live` 纵向滚动），所以下面的分支只是兜底。 */
    var PRICE_MIN = cssPx("--chart-main-min"),
        SUB_MIN = cssPx("--chart-sub-min"),
        VOL_MIN = cssPx("--chart-vol-min");
    var padL = 10, padR = 62, padT = 14, padB = 24;
    var innerW = Math.max(40, w - padL - padR);
    var innerH = Math.max(60, h - padT - padB);
    var step = innerW / data.length;
    var bodyW = Math.max(1.6, Math.min(18, step * 0.58));
    /* 票 01（`adr/0020` 决定 4）：一根不到 1px 时**按屏幕列合并**，不逐根建节点。
       8 个级别从这一票起都是「开局第一根 → 当前游标」的整段（5000 根 5 分钟压进 1300 列），
       照旧一根两个节点的话首帧就要建上万个 SVG 元素 —— 缩到 100% 那一下会卡死。
       合并之后：一个屏幕列 = 一根 1px 的蜡烛（影线取该列高/低，实体取该列首开 → 末收），
       节点数从「根数 × 2」降到「列数 × 2」；放大回去（步长 ≥ 1px）逐根画，一根不多一根不少。 */
    var compact = step < 1;
    var columns = null;              /* 见下面 `xC` 定义之后的 `mergeColumns()` */

    /* ── 版面：主图 60% / 量窗 13% / 副图 27%（docs/02 §4） ─────────────── */
    var gap1 = GAPS.priceVol;
    var gap2 = GAPS.volSub;
    var priceH = innerH * RATIO.price;
    var volH = Math.max(VOL_MIN, innerH * RATIO.vol);
    var subH = innerH - priceH - volH - gap1 - gap2;    /* 副图拿余量（27% 减两道间隙） */
    if (subH < SUB_MIN) {                               /* 副图到底了：主图先让位 */
      subH = SUB_MIN;
      priceH = innerH - volH - subH - gap1 - gap2;
    }
    if (priceH < PRICE_MIN) {                           /* 主图也到底了：量窗退到下限 */
      priceH = PRICE_MIN;
      volH = Math.max(VOL_MIN, innerH - priceH - subH - gap1 - gap2);
    }
    var volY = padT + priceH + gap1;
    var subY = volY + volH + gap2;

    var mainExtent = extent(lines, data.length, false);
    var hi = -Infinity, lo = Infinity;
    data.forEach(function (d) {
      if (d.h > hi) hi = d.h;
      if (d.l < lo) lo = d.l;
    });
    if (isFinite(mainExtent.hi)) hi = Math.max(hi, mainExtent.hi);
    if (isFinite(mainExtent.lo)) lo = Math.min(lo, mainExtent.lo);

    /* 大盘对照预处理（`adr/0028`）：按当前可视窗口首根有效 bar 对齐（或固定开局起点），
       并把对照极值并入主图 `[lo, hi]`，缩放或背离时永不裁出画布 */
    var overlay = o.overlay;
    var ovSeries = null;
    lastOverlayStats = null;
    if (overlay && overlay.covered && (overlay.ratios || []).length >= from + data.length && data.length) {
      var oi0 = -1;
      for (var oj = 0; oj < data.length; oj++) {
        var r0 = Number(overlay.ratios[from + oj]);
        if (isFinite(r0) && r0 > 0 && Number(data[oj].c) > 0) { oi0 = oj; break; }
      }
      if (oi0 >= 0) {
        var rStart = Number(overlay.ratios[0]);
        var useStart = overlayAnchorMode === "start" && isFinite(rStart) && rStart > 0 && all[0] && Number(all[0].c) > 0;
        var baseRatio = useStart ? rStart : Number(overlay.ratios[from + oi0]);
        var anchorPrice = useStart ? Number(all[0].c) : Number(data[oi0].c);
        var ovVals = [], ovHi = -Infinity, ovLo = Infinity, lastIdxR = baseRatio, lastStkC = anchorPrice;
        for (var oi = 0; oi < data.length; oi++) {
          var ratio = Number(overlay.ratios[from + oi]);
          if (!isFinite(ratio) || ratio <= 0) { ovVals.push(null); continue; }
          var mapped = anchorPrice * (ratio / baseRatio);
          ovVals.push(mapped);
          if (mapped > ovHi) ovHi = mapped;
          if (mapped < ovLo) ovLo = mapped;
          lastIdxR = ratio;
          if (Number(data[oi].c) > 0) lastStkC = Number(data[oi].c);
        }
        if (isFinite(ovHi)) hi = Math.max(hi, ovHi);
        if (isFinite(ovLo)) lo = Math.min(lo, ovLo);
        var stockPct = (lastStkC / anchorPrice - 1) * 100;
        var indexPct = (lastIdxR / baseRatio - 1) * 100;
        lastOverlayStats = {
          index: overlay.index || "",
          label: overlay.label || overlay.index || "",
          anchorMode: overlayAnchorMode,
          anchorPrice: anchorPrice,
          baseRatio: baseRatio,
          stockPct: stockPct,
          indexPct: indexPct,
          alphaPct: stockPct - indexPct
        };
        ovSeries = { vals: ovVals, anchorPrice: anchorPrice, stats: lastOverlayStats };
      }
    }

    if (!isFinite(hi) || !isFinite(lo) || hi === lo) {
      hi = (isFinite(hi) ? hi : 0) + 1;
      lo = isFinite(lo) ? lo : 0;
      lo = hi - 2 > lo ? lo : hi - 2;
    }
    var pad = (hi - lo) * 0.08;
    var maxP = hi + pad, minP = lo - pad;
    var yP = function (v) {
      return padT + priceH * (1 - (v - minP) / (maxP - minP));
    };
    var xC = function (i) { return padL + step * i + step / 2; };
    var yAt = function (v) { return yP(v).toFixed(1); };
    var xAt = function (i) { return xC(i).toFixed(1); };
    if (compact) columns = mergeColumns(data, xC);
    geom = { w: w, h: h, padL: padL, padR: padR, padT: padT, padB: padB,
             innerW: innerW, innerH: innerH, priceH: priceH, step: step, n: data.length,
             from: from, minP: minP, maxP: maxP };
    lastPalette = { colors: colors, lw: lw, digits: digits };
    var out = [];
    out.push('<rect x="0" y="0" width="' + w + '" height="' + h + '" fill="' + colors.bg + '"/>');
    out.push('<g data-role="panes">' +
      '<rect data-pane="main" x="' + padL + '" y="' + padT + '" width="' + innerW +
      '" height="' + priceH + '" fill="none"/>' +
      '<rect data-pane="vol" x="' + padL + '" y="' + volY + '" width="' + innerW +
      '" height="' + volH + '" fill="none"/>' +
      '<rect data-pane="sub" x="' + padL + '" y="' + subY + '" width="' + innerW +
      '" height="' + subH + '" fill="none"/></g>');

    /* ── 主图：网格 + 右侧价格轴（避让当前价浮标）──────────────────────── */
    var lastBar = data[data.length - 1];
    var lastY = yP(lastBar.c);
    var g, v, y;
    for (g = 0; g <= 4; g++) {
      v = minP + (maxP - minP) * g / 4;
      y = yP(v);
      out.push('<line x1="' + padL + '" y1="' + y + '" x2="' + (w - padR) + '" y2="' + y +
        '" stroke="' + colors.line + '" stroke-width="1" stroke-dasharray="3 5" opacity=".75"/>');
      if (Math.abs(y - lastY) >= 15) {
        out.push('<text x="' + (w - padR + 7) + '" y="' + (y + 3.5) + '" fill="' + colors.muted +
          '" font-size="10.5" font-family="Bahnschrift,sans-serif">' + priceLabel(v) + "</text>");
      }
    }
    var cols = Math.min(6, data.length);
    for (g = 1; g <= cols; g++) {
      var gx = padL + innerW * g / (cols + 1);
      out.push('<line x1="' + gx + '" y1="' + padT + '" x2="' + gx + '" y2="' + (padT + priceH) +
        '" stroke="' + colors.line + '" stroke-width="1" stroke-dasharray="3 5" opacity=".45"/>');
    }

    /* ── 蜡烛：影线 + 实体（红涨绿跌，docs/02 §1 的语义不在可调范围）─────────
       票 01：`compact` 时按屏幕列画（一列 = 一根 1px 蜡烛），逐根那一路一个字没动 */
    if (compact) {
      columns.forEach(function (col) {
        var color = col.c >= col.o ? colors.up : colors.down;
        var yTop = yP(Math.max(col.o, col.c));
        var yBot = yP(Math.min(col.o, col.c));
        out.push('<line x1="' + col.x + '" y1="' + yP(col.hi) + '" x2="' + col.x +
          '" y2="' + yP(col.lo) + '" stroke="' + color + '" stroke-width="' + lw + '"/>');
        out.push('<rect x="' + (col.x - 0.5) + '" y="' + yTop + '" width="1" height="' +
          Math.max(1, yBot - yTop) + '" fill="' + color + '" rx="0.8"/>');
      });
    } else {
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
    }

    /* ── 主图指标线（MA/BOLL/BBI/KTN/EXPMA/SAR）：叠加在价格上 ──────────── */
    lines.forEach(function (line, index) {
      if (!line || !line.data) return;
      var values = line.data;
      if (line.kind === "bar") return;                       // 主图没有柱状指标
      var path = pathOf(values, xAt, yAt, data.length);
      if (path) {
        out.push('<path d="' + path.trim() + '" fill="none" stroke="' +
          lineColor(line, colors, index) + '" stroke-width="' + ((line.width || 1.2) * lw) +
          '" stroke-linejoin="round" opacity=".9"/>');
      }
    });

    /* ── 最新价：虚线 + 右侧标签 ────────────────────────────────────────── */

    // 票 13 / adr/0028：大盘对照（可视窗口锚定或开局锚定 + 同值域缩放 + 基准线与末端标签）
    if (ovSeries) {
      var oPath = "", oStarted = false, lastOX = 0, lastOY = 0;
      for (var ok = 0; ok < data.length; ok++) {
        var mv = ovSeries.vals[ok];
        if (mv == null || !isFinite(mv)) { oStarted = false; continue; }
        lastOX = xC(ok); lastOY = yP(mv);
        oPath += (oStarted ? "L" : "M") + lastOX.toFixed(1) + " " + lastOY.toFixed(1) + " ";
        oStarted = true;
      }
      if (oPath) {
        var baseY = yP(ovSeries.anchorPrice);
        var ovPct = ovSeries.stats.indexPct;
        var ovTag = (ovPct >= 0 ? "+" : "") + ovPct.toFixed(1) + "%";
        var tagY = Math.abs(lastOY - lastY) < 18
          ? (lastOY <= lastY ? Math.max(padT + 9, lastY - 19) : Math.min(padT + priceH - 9, lastY + 19))
          : Math.max(padT + 9, Math.min(padT + priceH - 9, lastOY));
        out.push('<g data-role="overlay" data-index="' + esc(ovSeries.stats.index) + '">' +
          '<line x1="' + padL + '" y1="' + baseY.toFixed(1) + '" x2="' + (w - padR) + '" y2="' + baseY.toFixed(1) +
          '" stroke="' + colors.overlay + '" stroke-width="1" stroke-dasharray="3 4" opacity=".45"/>' +
          '<path d="' + oPath.trim() + '" fill="none" stroke="' + colors.overlay +
          '" stroke-width="' + (1.6 * lw) + '" stroke-linecap="round" stroke-linejoin="round" opacity=".95"/>' +
          '<circle cx="' + lastOX.toFixed(1) + '" cy="' + lastOY.toFixed(1) + '" r="3" fill="' + colors.overlay + '"/>' +
          '<rect x="' + (w - padR + 2) + '" y="' + (tagY - 8) + '" width="54" height="16" rx="4" fill="' +
          colors.overlay + '" opacity=".92"/>' +
          '<text x="' + (w - padR + 29) + '" y="' + (tagY + 3.5) + '" fill="#fff" font-size="9.5" font-weight="700" ' +
          'text-anchor="middle" font-family="Bahnschrift,sans-serif">' + esc(ovTag) + '</text></g>');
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
        out.push('<g data-role="stop" data-price="' + priceLabel(stop) + '">' +
          '<line x1="' + padL + '" y1="' + sy + '" x2="' + (w - padR) + '" y2="' + sy +
          '" stroke="' + colors.down + '" stroke-width="' + (1.2 * lw) +
          '" stroke-dasharray="6 4" opacity=".95"/>' +
          '<text x="' + (padL + 4) + '" y="' + (sy - 4) + '" fill="' + colors.down +
          '" font-size="10.5" font-family="Bahnschrift,sans-serif">止损 ' +
          priceLabel(stop) + "</text></g>");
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

    /* ── 票 11：画线（`chart.drawings`）── 压在最上层，读图时不被 K 线盖住 ────── */
    var drawGeo = { from: from, n: data.length, xC: xC, yP: yP, padL: padL,
                    padR: padR, padT: padT, innerH: innerH, w: w, colors: colors,
                    lw: lw, digits: digits,
                    box: { left: padL, right: w - padR, top: padT, bottom: padT + innerH } };
    var drawCount = 0;
    var drawOut = "";
    (o.drawings || []).forEach(function (line) {
      if (!line) return;
      /* 切了周期就不换算下标：只画同一周期的那些（`adr/0021` 决定 5） */
      if (line.period && o.period && String(line.period) !== String(o.period)) return;
      /* 日期不在当前图上（内核 `chart.drawings_missing` 数过）：这一条不画（决定 4）。
         画半条比不画更容易让人读错，所以整条跳过。 */
      if (line.visible === false) return;
      /* 整条拖动中：这一条由覆盖层跟手画，主图先让开（两遍都画 = 看着像两根线） */
      if (editingHide && editingId && String(line.id) === editingId) return;
      var markup = drawingMarkup(line, drawGeo,
                                 { dots: !!editingId && String(line.id) === editingId });
      if (!markup) return;
      drawOut += markup;
      drawCount += 1;
    });
    if (drawCount) out.push('<g data-role="drawings">' + drawOut + "</g>");

    // 最新价：虚线 + 右侧标签
    var last = data[data.length - 1];
    var lastY = yP(last.c);
    out.push('<line x1="' + padL + '" y1="' + lastY + '" x2="' + (w - padR) + '" y2="' + lastY +
      '" stroke="' + colors.accent + '" stroke-width="1" stroke-dasharray="4 4" opacity=".85"/>');
    out.push('<rect x="' + (w - padR + 2) + '" y="' + (lastY - 9) + '" width="54" height="18" rx="4" fill="' +
      colors.accent + '"/>');
    out.push('<text x="' + (w - padR + 29) + '" y="' + (lastY + 3.5) + '" fill="#fff" font-size="10.5" ' +
      'text-anchor="middle" font-family="Bahnschrift,sans-serif">' + priceLabel(last.c) + "</text>");

    /* ── 量窗（13%）：成交量柱 + 均量线 ───────────────────────────────────── */
    /* 票 01：`compact` 时柱子跟着蜡烛按列并（一列一根柱、体积取该列之和），
       否则 5000 根 5 分钟会写出 5000 个子路径 —— 一样是逐根建几何 */
    var volRows = compact ? columns : data;
    var maxV = 0;
    volRows.forEach(function (d) { if (d.v > maxV) maxV = d.v; });
    var yV = function (value) {
      return volY + volH - (maxV > 0 ? (value / maxV) * volH * 0.92 : 0);
    };
    out.push('<line x1="' + padL + '" y1="' + (volY + volH) + '" x2="' + (w - padR) +
      '" y2="' + (volY + volH) + '" stroke="' + colors.line + '" stroke-width="1"/>');
    /* 一根柱一条 `<rect>` 在 400 根以上会把每帧的布局/绘制拖到 100 ms 量级（4× 播不动），
       所以按颜色并成两条 `<path>`（每根柱自己的子路径）：像素一样，节点数从 N 降到 2 */
    var volPath = { up: "", down: "" };
    volRows.forEach(function (d, i) {
      var bh = Math.max(0.6, (volY + volH) - yV(d.v));
      var bw = compact ? 1 : bodyW;
      var bx = compact ? d.x - 0.5 : xC(i) - bodyW / 2;
      volPath[d.c >= d.o ? "up" : "down"] += "M" + bx.toFixed(1) + " " + yV(d.v).toFixed(1) +
        "h" + bw.toFixed(1) + "v" + bh.toFixed(1) + "h-" + bw.toFixed(1) + "z";
    });
    out.push('<path d="' + volPath.up + '" fill="' + colors.up + '" opacity=".55"/>');
    out.push('<path d="' + volPath.down + '" fill="' + colors.down + '" opacity=".55"/>');
    out.push('<text x="' + padL + '" y="' + (volY - 3) + '" fill="' + colors.muted +
      '" font-size="10" font-family="Bahnschrift,sans-serif">VOL</text>');

    /* ── 副图（27%）：独立零轴 + 线条/柱状（MACD 的柱、VOL 的柱都在这里）───── */
    if (subLines.length) {
      var subExtent = extent(subLines, data.length, true);
      var sHi = isFinite(subExtent.hi) ? subExtent.hi : 1;
      var sLo = isFinite(subExtent.lo) ? subExtent.lo : -1;
      if (sHi === sLo) { sHi += 1; sLo -= 1; }
      var sPad = (sHi - sLo) * 0.1;
      sHi += sPad;
      sLo -= sPad;
      var yS = function (value) {
        return subY + subH * (1 - (value - sLo) / (sHi - sLo));
      };
      var zeroY = yS(0);
      out.push('<line x1="' + padL + '" y1="' + zeroY + '" x2="' + (w - padR) + '" y2="' + zeroY +
        '" stroke="' + colors.line + '" stroke-width="1" stroke-dasharray="2 4" opacity=".8"/>');
      subLines.forEach(function (line, index) {
        if (!line || !line.data) return;
        var values = line.data;
        var color = lineColor(line, colors, index);
        if (line.kind === "bar") {
          /* 同上：柱状指标按系列并成一条 `<path>`（同色），不逐根建 `<rect>`。
             票 01：`compact` 时再按屏幕列并 —— 一列取绝对值最大的那根（尖峰不会被抹平），
             一列一个子路径；否则 5000 根 5 分钟仍然写出 5000 段几何 */
          var rows = [];
          if (compact) {
            var acc = null;
            for (var ci = 0; ci < data.length; ci++) {
              var cv = Number(values[ci]);
              if (values[ci] == null || !isFinite(cv)) continue;
              var col = Math.round(xC(ci));
              if (!acc || col !== acc.col) {
                if (acc) rows.push(acc);
                acc = { col: col, x: col + 0.5, w: 1, v: cv };
              } else if (Math.abs(cv) > Math.abs(acc.v)) {
                acc.v = cv;
              }
            }
            if (acc) rows.push(acc);
          } else {
            for (var si = 0; si < data.length; si++) {
              var sv = Number(values[si]);
              if (values[si] == null || !isFinite(sv)) continue;
              rows.push({ x: xC(si), w: bodyW, v: sv });
            }
          }
          var bars = "";
          rows.forEach(function (row) {
            var top = Math.min(zeroY, yS(row.v));
            var height = Math.max(0.6, Math.abs(yS(row.v) - zeroY));
            var bx = row.x - row.w / 2;
            bars += "M" + bx.toFixed(1) + " " + top.toFixed(1) + "h" + row.w.toFixed(1) +
              "v" + height.toFixed(1) + "h-" + row.w.toFixed(1) + "z";
          });
          if (bars) {
            out.push('<path d="' + bars + '" fill="' + color + '" opacity=".75"/>');
          }
          return;
        }
        var path = pathOf(values, xAt, function (value) { return yS(value).toFixed(1); },
          data.length);
        if (path) {
          out.push('<path d="' + path.trim() + '" fill="none" stroke="' + color +
            '" stroke-width="1.2" stroke-linejoin="round" opacity=".95"/>');
        }
      });
      var subTitle = (o.subKey || "副图") + subCaption(o.params, o.subKey);
      out.push('<text x="' + padL + '" y="' + (subY + 10) + '" fill="' + colors.muted +
        '" font-size="10" font-family="Bahnschrift,sans-serif">' + esc(subTitle) + "</text>");
    }

    /* ── 横轴：T-N（隐藏日期）或 MM-DD；只在能放下的密度上标 ─────────────── */
    // 索引按**已揭示序列的绝对下标**给（`from + i`），缩放后 T-1 仍是当前根（票 05）
    // 钳位（`docs/02` §2.1）：标签行永远留在画布内，不许被画到宿主外面去
    /* 横轴刻度行的两个外扩量（评审 N2，原来是一个裸 `+14` 与 `h - 6`）：
       `AXIS_LABEL_H` = 基线在副图底边往下多少（给 10px 字高留行距），
       `AXIS_BOTTOM_PAD` = 整行离画布底边至少留多少，保证标签不被裁。 */
    var AXIS_LABEL_H = 14, AXIS_BOTTOM_PAD = 6;
    var axisY = Math.min(padT + priceH + volH + gap2 + subH + AXIS_LABEL_H,
                         h - AXIS_BOTTOM_PAD);
    var everyN = Math.max(1, Math.ceil(data.length / 8));
    for (var i = 0; i < data.length; i += everyN) {
      var tx = xC(i);
      var anchor = tx < padL + 22 ? "start" : (tx > w - padR - 22 ? "end" : "middle");
      out.push('<text data-role="axis" x="' + (anchor === "start" ? padL : tx) + '" y="' + axisY + '" fill="' + colors.muted +
        '" font-size="10" text-anchor="' + anchor + '" font-family="Bahnschrift,sans-serif">' +
        esc(tickLabel(data[i], from + i, all.length, !!o.hideDate)) + "</text>");
    }
    if ((data.length - 1) % everyN !== 0) {
      out.push('<text data-role="axis" x="' + xC(data.length - 1) + '" y="' + axisY +
        '" fill="' + colors.muted +
        '" font-size="10" text-anchor="end" font-family="Bahnschrift,sans-serif">' +
        esc(tickLabel(last, all.length - 1, all.length, !!o.hideDate)) + "</text>");
    }

    svg.innerHTML = out.join("");
    svg.setAttribute("data-count", String(data.length));
    /* 票 01：真画出来的几何个数（`compact` 时 = 屏幕列数，不是根数）—— 判「别逐根建节点」的读数 */
    svg.setAttribute("data-columns", String(compact ? columns.length : data.length));
    svg.setAttribute("data-visible", String(visible));
    svg.setAttribute("data-last", priceLabel(last.c));
    svg.setAttribute("data-period", String(o.period || "1d"));
    svg.setAttribute("data-main", String(o.mainKey || ""));
    svg.setAttribute("data-sub", String(o.subKey || ""));
    svg.setAttribute("data-drawings", String(drawCount));
    /* 票 10：买卖点标记（DOM 按钮叠在 SVG 上 —— 命中区 ≥28px 靠 CSS，不靠 SVG 描边） */
    paintMarkers(o.markers);
    return data.length;
  }

  /* ── 票 10：图上的买卖点（18px 三角 + 有理由时 6px 圆点 + 1px 引线）──────
     `opts.markers` = 快照的 `chart.markers[]`：
       seq         成交序号（界面 `data-seq`，气泡按它对上）
       chart_index 这一根在 `chart.bars` 里的下标（**唯一**用来落笔的坐标）
       side        buy/sell/short/cover（买开/卖平实心，卖开/买平空心虚线边；
                   买开/买平向上、卖平/卖开向下；颜色仍红涨绿跌走 token）
       price       成交价（引线回到这里，不再是标记中心）
       reason/has_reason/collapsed  圆点与展开态
     落笔：`x = padL + step*(chart_index - windowInfo().from) + step/2`；
     `chart_index` 为 null（还没揭示/滚出窗口）就不画 —— 气泡仍可开。

     纵向（票 10 重做；票 03 已把 `innerH` 换成的 `priceH` 保持不动）：
     * 锚点 = 该根 K 线的 `low`（**不是成交价**）：盒子底边落在 low 下方 `MARK_GAP`，
       验收区间 6–20px；盒子上半截是透明命中垫，三角 18px 贴盒底 —— 视觉上吊在下沿外面；
     * 1px 引线从成交价拉到三角上沿（成交价就在 low 上时不画）；
     * 同一根多笔按 `MARK_STEP` 依次往下错开（票面 +6px），每笔一个按钮、各带 `data-seq`；
     * 成交价落在可见价格区间（`minP … maxP`）外时**贴边**（`data-clip`）：below 贴主图下沿、
       above 贴上沿，盒子仍整个待在主图区内，再用小箭头示意「这一笔在窗口外」。
       —— 这是既有行为（票 03 的用例钉着），不要改。 */
  var MARK_GAP = 12;          // 盒底离 low 的距离（docs/02 §4：6–20px 区间，取中值）
  var MARK_STEP = 6;          // 同根多笔的阶梯（票面 +6px）
  var MARK_TRI = 18;          // 三角本体（styles.css 的 .marker-shape 同尺寸）
  /* 命中区：桌面 28×28、触摸 48×48（`styles.css` 末尾那条 `body[data-touch]` 规则）。
     盒子和偏移同一处算：盒底 = 锚点，所以 top = 盒底 − 盒高。 */
  function markerBox() {
    return document.body.dataset.touch === "true" ? 48 : 28;
  }
  function paintMarkers(list) {
    var wrap = host();
    if (!wrap) return 0;
    var g = geom;
    var rows = Array.isArray(list) ? list : [];
    var tpl = document.getElementById("tpl-marker");
    var drawn = 0;
    var box = markerBox();
    var half = box / 2;
    var triTop = box - MARK_TRI;      // 三角上沿在盒内的位置（三角贴盒底）
    /* 按 `seq` 复用已有节点，不再每帧删掉重建：4 Hz 重绘会在手指按下与抬起之间把按钮
       换成新节点，`click` 于是不触发 —— 真机上就是「第一下点标记没反应，第二下才开」
       （2026-12-04 平板实测：首点 `dialogs.note` 仍为 null，次点才开）。 */
    var have = {};
    Array.prototype.slice.call(wrap.querySelectorAll(".marker"))
      .forEach(function (node) { have[String(node.getAttribute("data-seq") || "")] = node; });
    if (g && g.n) {
      /* 主图上下沿：`priceH` 是价格轴真正用的高度，`innerH` 是三段之和（票 03/09） */
      var mainTop = g.padT;
      var mainBottom = g.padT + (g.priceH || g.innerH);
      var span = g.maxP - g.minP;
      var stack = {};                    // chart_index → 这根上已经画了几笔（阶梯序号）
      rows.forEach(function (m) {
        if (!m || m.chart_index == null) return;
        var i = Number(m.chart_index) - g.from;
        var price = Number(m.price);
        if (!isFinite(i) || i < 0 || i >= g.n || !isFinite(price)) return;
        var key = String(m.seq == null ? "" : m.seq);
        var node = have[key];
        if (node) {
          delete have[key];
        } else if (tpl && tpl.content && tpl.content.firstElementChild) {
          node = tpl.content.firstElementChild.cloneNode(true);
          wrap.appendChild(node);
        } else {
          node = document.createElement("button");
          node.className = "marker";
          node.setAttribute("data-id", "chart.marker");
          node.innerHTML = '<span class="marker-lead" aria-hidden="true"></span>'
            + '<svg class="marker-shape" width="18" height="18" viewBox="0 0 18 18"'
            + ' aria-hidden="true"><polygon points="9,1.6 16.4,16 1.6,16"></polygon></svg>'
            + '<span class="marker-dot"></span>';
          wrap.appendChild(node);
        }
        var side = String(m.side || "");
        /* 四向：买开/买平向上、卖平/卖开向下；买开/卖平实心、卖开/买平空心（形状不靠颜色猜） */
        var up = (side === "buy" || side === "cover");
        var hollow = (side === "short" || side === "cover");
        /* 这一根的 low：快照的 bars 就是 `render(bars, …)` 收到的那一份，下标与 chart_index 同套 */
        var bar = lastBars[Number(m.chart_index)];
        var low = (bar && isFinite(Number(bar.l))) ? Number(bar.l) : null;
        var yLow = (low != null && span > 0)
          ? mainTop + (mainBottom - mainTop) * (1 - (low - g.minP) / span)
          : null;
        var idx = String(m.chart_index);
        var dup = stack[idx] || 0;
        stack[idx] = dup + 1;
        var clip = "";
        if (price > g.maxP) clip = "above";
        else if (price < g.minP) clip = "below";
        var yBottom;                       // 盒底（视口坐标）
        if (yLow == null) {
          /* 理论兜底：这根没有 low（不该发生）—— 退回成交价处、不贴边 */
          yBottom = (mainTop + mainBottom) / 2 + half;
          clip = "";
        } else {
          yBottom = yLow + MARK_GAP + dup * MARK_STEP;
          /* 出窗的按「贴边 + 同根阶梯」排：below 从下沿往上叠、above 从上沿往下叠 */
          if (clip === "below") yBottom = mainBottom - dup * MARK_STEP;
          if (clip === "above") yBottom = mainTop + box + dup * MARK_STEP;
        }
        /* 盒子整个留在主图区内（贴边那两条已经在上沿/下沿上，这一钳只兜极端档位） */
        yBottom = Math.min(yBottom, mainBottom);
        yBottom = Math.max(yBottom, mainTop + box);
        var x = g.padL + g.step * i + g.step / 2;
        node.setAttribute("data-side", side);
        node.setAttribute("data-fill", hollow ? "hollow" : "solid");
        node.setAttribute("data-point", up ? "up" : "down");
        node.setAttribute("data-seq", String(m.seq == null ? "" : m.seq));
        node.setAttribute("data-index", String(m.index == null ? "" : m.index));
        node.setAttribute("data-has-reason", m.has_reason ? "1" : "0");
        node.setAttribute("data-collapsed", m.collapsed ? "1" : "0");
        /* `""` = 价格在可见区间里；`above`/`below` = 贴到上/下沿（小箭头指着窗口外） */
        node.setAttribute("data-clip", clip);
        node.classList.toggle("clipped", !!clip);
        node.classList.toggle("has-reason", !!m.has_reason);
        node.classList.toggle("expanded", !m.collapsed);
        node.title = m.has_reason ? String(m.reason || "") : "添加理由";
        /* 1px 引线：从成交价拉到三角上沿（盒内坐标；超出盒顶就靠 overflow:visible 画到外面）。
           成交价在窗口外时靠小箭头，不拉线（线会横穿整张图）。 */
        var lead = node.querySelector(".marker-lead");
        if (!lead) {
          lead = document.createElement("span");
          lead.className = "marker-lead";
          lead.setAttribute("aria-hidden", "true");
          node.insertBefore(lead, node.firstChild);
        }
        var leadTop = 0, leadH = 0;
        if (!clip && yLow != null && span > 0) {
          var yPrice = mainTop + (mainBottom - mainTop) * (1 - (price - g.minP) / span);
          leadTop = yPrice - (yBottom - box);
          leadH = Math.max(0, triTop - leadTop);
        }
        if (leadH > 0.5) {
          lead.style.display = "block";
          lead.style.top = leadTop.toFixed(1) + "px";
          lead.style.height = leadH.toFixed(1) + "px";
        } else {
          lead.style.display = "none";
        }
        /* 出窗的小箭头画在标记盒子的外沿（箭头在盒子外，不压三角）。
           `data-test="marker.clip"` 是留给门与用例的读数。 */
        var tip = node.querySelector('[data-test="marker.clip"]');
        if (clip) {
          if (!tip) {
            tip = document.createElement("span");
            tip.className = "marker-clip";
            tip.setAttribute("data-test", "marker.clip");
            node.appendChild(tip);
          }
          tip.textContent = clip === "above" ? "\u25b2" : "\u25bc";
          tip.setAttribute("style",
            "position:absolute;left:50%;margin-left:-4px;width:8px;font-size:8px;"
            + "line-height:1;text-align:center;color:currentColor;pointer-events:none;"
            + (clip === "above" ? "top:-9px;" : "bottom:-9px;"));
        } else if (tip) {
          tip.remove();
        }
        node.style.left = (x - half) + "px";
        node.style.top = (yBottom - box) + "px";
        drawn += 1;
      });
    }
    Object.keys(have).forEach(function (key) { have[key].remove(); });
    wrap.setAttribute("data-markers", String(drawn));
    return drawn;
  }

  /* 图例上的「参数串」：`MACD 12 26 9`（docs/04 §5 的默认值顺序，界面不自己排） */
  function subCaption(params, key) {
    var mine = params && key ? params[key] : null;
    if (!mine || typeof mine !== "object") return "";
    var values = Object.keys(mine).map(function (name) { return mine[name]; });
    return values.length ? " " + values.join(" ") : "";
  }

  /* ── 票 11：画线（`chart.drawings`）──────────────────────────────────────
     `adr/0014` 的八项 + 删除 + 撤销。快照只给「第几根 / 什么价」，这里只管落笔：

       horizontal  一条横线（整幅宽）
       vertical    一条竖线（整幅高）
       segment     两点之间的线段
       ray         从起点穿过第二点，往后延长到绘图区边界
       trend       两点确定的直线，两头都延长
       channel     前两点定主线，过第三点画平行线（三点定两条平行线）
       rect        两点围出的矩形
       golden      五档价位（`levels`：0.236 / 0.382 / 0.5 / 0.618 / 1）横线 + 比例标签

     下标按**当前周期**的 `chart.bars`；每条线记着它画在哪个周期（`period`），
     切周期不换算下标，只画同周期的那些。一条线里有点落在可见窗口外就整条不画 ——
     画半条比不画更容易让人读错。 */
  function clipLine(x1, y1, dx, dy, box, fromStart) {
    /* 直线 `p1 + t·d` 与绘图区矩形求交（Liang-Barsky 的区间写法）；
       `fromStart` = 射线（只往后延长，t ≥ 0），否则两头都延长。 */
    var lo = fromStart ? 0 : -Infinity, hi = Infinity;
    function cut(p, d, min, max) {
      if (Math.abs(d) < 1e-9) {
        if (p < min || p > max) { lo = 1; hi = 0; }        // 平行且在带外：无交
        return;
      }
      var t1 = (min - p) / d, t2 = (max - p) / d;
      lo = Math.max(lo, Math.min(t1, t2));
      hi = Math.min(hi, Math.max(t1, t2));
    }
    cut(x1, dx, box.left, box.right);
    cut(y1, dy, box.top, box.bottom);
    if (!(hi > lo) || !isFinite(lo) || !isFinite(hi)) return null;
    return { x1: x1 + dx * lo, y1: y1 + dy * lo, x2: x1 + dx * hi, y2: y1 + dy * hi };
  }

  function segmentTag(seg, color, lw) {
    return '<line x1="' + seg[0].toFixed(1) + '" y1="' + seg[1].toFixed(1) +
      '" x2="' + seg[2].toFixed(1) + '" y2="' + seg[3].toFixed(1) +
      '" stroke="' + color + '" stroke-width="' + lw + '" opacity=".9"/>';
  }

  /** 一条画线 → SVG 片段（不在窗口里 / 切了周期 → 空串）。
      `opts.dots`：端点圆点要不要画。**只有选中 / 绘制中**才点头（`adr/0021` 决定 9）——
      之前每条线的每个顶点都画一个 `r=2.4` 的圆，画得越多图上越乱。落笔那一遍由
      `editingId` 给（`setEditing`），预览那一遍恒为真（预览就是「绘制中」）。
      顶点的下标是内核按**当前级别**反查出来的（票 10、`adr/0021` 决定 4）：`null`
      表示那天不在图上 —— 那一条整条不画（`visible=false` 在调用处已经挡过一次）。 */
  function drawingMarkup(line, geo, opts) {
    var pts = [];
    var raw = (line && line.points) || [];
    for (var i = 0; i < raw.length; i++) {
      var rawIndex = raw[i] ? raw[i].index : null;
      var price = Number(raw[i] && raw[i].price);
      if (rawIndex == null || !isFinite(Number(rawIndex)) || !isFinite(price)) return "";
      var index = Number(rawIndex) - geo.from;
      if (index < 0 || index >= geo.n) return "";
      pts.push({ x: geo.xC(index), y: geo.yP(price) });
    }
    if (!pts.length) return "";
    var kind = String((line && line.kind) || "");
    var ink = geo.colors.fg;
    var width = 1.2 * geo.lw;
    var segs = [];
    var extra = "";
    if (kind === "horizontal") {
      segs.push([geo.padL, pts[0].y, geo.w - geo.padR, pts[0].y]);
    } else if (kind === "vertical") {
      segs.push([pts[0].x, geo.padT, pts[0].x, geo.padT + geo.innerH]);
    } else if (kind === "segment" && pts.length >= 2) {
      segs.push([pts[0].x, pts[0].y, pts[1].x, pts[1].y]);
    } else if (kind === "polyline" && pts.length >= 2) {
      /* P2-04：连续线段 —— 相邻顶点逐段连起来，开口不闭合。顶点 ≥2 才成形（内核已校验） */
      for (var pi = 1; pi < pts.length; pi++) {
        segs.push([pts[pi - 1].x, pts[pi - 1].y, pts[pi].x, pts[pi].y]);
      }
    } else if ((kind === "ray" || kind === "trend") && pts.length >= 2) {
      var hit = clipLine(pts[0].x, pts[0].y, pts[1].x - pts[0].x, pts[1].y - pts[0].y,
                         geo.box, kind === "ray");
      if (hit) segs.push([hit.x1, hit.y1, hit.x2, hit.y2]);
    } else if (kind === "channel" && pts.length >= 3) {
      var main = clipLine(pts[0].x, pts[0].y, pts[1].x - pts[0].x, pts[1].y - pts[0].y,
                          geo.box, false);
      var par = clipLine(pts[2].x, pts[2].y, pts[1].x - pts[0].x, pts[1].y - pts[0].y,
                         geo.box, false);
      if (main) segs.push([main.x1, main.y1, main.x2, main.y2]);
      if (par) segs.push([par.x1, par.y1, par.x2, par.y2]);
    } else if (kind === "rect" && pts.length >= 2) {
      var rx = Math.min(pts[0].x, pts[1].x), ry = Math.min(pts[0].y, pts[1].y);
      extra = '<rect x="' + rx.toFixed(1) + '" y="' + ry.toFixed(1) +
        '" width="' + Math.abs(pts[1].x - pts[0].x).toFixed(1) +
        '" height="' + Math.abs(pts[1].y - pts[0].y).toFixed(1) +
        '" fill="none" stroke="' + ink + '" stroke-width="' + width.toFixed(2) + '"/>';
    } else if (kind === "golden") {
      var left = Math.min(pts[0].x, pts[1].x), right = Math.max(pts[0].x, pts[1].x);
      if (right - left < 24) right = left + 24;
      extra += '<line x1="' + pts[0].x.toFixed(1) + '" y1="' + pts[0].y.toFixed(1) +
        '" x2="' + pts[1].x.toFixed(1) + '" y2="' + pts[1].y.toFixed(1) +
        '" stroke="' + geo.colors.accent + '" stroke-width="1" stroke-dasharray="4 4" opacity=".55"/>';
      extra += '<line x1="' + left.toFixed(1) + '" y1="' + pts[0].y.toFixed(1) +
        '" x2="' + right.toFixed(1) + '" y2="' + pts[0].y.toFixed(1) +
        '" stroke="' + geo.colors.muted + '" stroke-width="1" stroke-dasharray="3 3" opacity=".65"/>';
      var ys = [pts[0].y];
      var labels = [{ y: pts[0].y, pct: "0.0%", text: "0.0% · " + priceLabel(raw[0].price), key: false }];
      (line.levels || []).forEach(function (level) {
        var y = geo.yP(Number(level.price));
        if (!isFinite(y)) return;
        ys.push(y);
        var pNum = Number(level.ratio) * 100;
        var keyLv = Math.abs(level.ratio - 0.382) < 0.002 || Math.abs(level.ratio - 0.618) < 0.002;
        extra += '<line x1="' + left.toFixed(1) + '" y1="' + y.toFixed(1) +
          '" x2="' + right.toFixed(1) + '" y2="' + y.toFixed(1) +
          '" stroke="' + (keyLv ? geo.colors.accent : ink) +
          '" stroke-width="' + (keyLv ? (width * 1.15).toFixed(2) : width.toFixed(2)) +
          '" opacity="' + (keyLv ? ".95" : ".72") + '"/>';
        labels.push({ y: y, key: keyLv, text: pNum.toFixed(1) + "% · " + priceLabel(level.price) });
      });
      ys.sort(function (a, b) { return a - b; });
      for (var zi = 1; zi < ys.length; zi++) {
        var zh = ys[zi] - ys[zi - 1];
        if (zh > 1) {
          extra = '<rect x="' + left.toFixed(1) + '" y="' + ys[zi - 1].toFixed(1) +
            '" width="' + (right - left).toFixed(1) + '" height="' + zh.toFixed(1) +
            '" fill="' + geo.colors.accent + '" fill-opacity="' + (zi % 2 ? "0.065" : "0.03") + '"/>' + extra;
        }
      }
      labels.sort(function (a, b) { return a.y - b.y; });
      for (var li = 1; li < labels.length; li++) {
        if (labels[li].y - labels[li - 1].y < 14) labels[li].y = labels[li - 1].y + 14;
      }
      var spillTop = labels.length ? (geo.box.top + 10) - labels[0].y : 0;
      if (spillTop > 0) labels.forEach(function (row) { row.y += spillTop; });
      var spillBot = labels.length ? labels[labels.length - 1].y - (geo.box.bottom - 3) : 0;
      if (spillBot > 0) labels.forEach(function (row) { row.y -= spillBot; });
      var labelX = Math.min(right + 5, geo.box.right - 74);
      labels.forEach(function (row) {
        var tw = Math.min(72, Math.max(48, row.text.length * 5.6 + 10));
        extra += '<rect x="' + labelX.toFixed(1) + '" y="' + (row.y - 10).toFixed(1) +
          '" width="' + tw.toFixed(1) + '" height="13" rx="4" fill="' + geo.colors.bg +
          '" fill-opacity=".86" stroke="' + (row.key ? geo.colors.accent : geo.colors.line) + '" stroke-width="0.7"/>';
        extra += '<text x="' + (labelX + 4).toFixed(1) + '" y="' + row.y.toFixed(1) +
          '" fill="' + (row.key ? geo.colors.accent : geo.colors.fg) + '" font-size="9.5" ' +
          'font-family="Bahnschrift,sans-serif">' + esc(row.text) + "</text>";
      });
    }
    if (!segs.length && !extra) return "";
    var out = '<g data-drawing-id="' + esc(line.id == null ? "" : line.id) +
      '" data-kind="' + esc(kind) + '">';
    segs.forEach(function (seg) { out += segmentTag(seg, ink, width.toFixed(2)); });
    /* 端点圆点：只在选中 / 绘制中（`adr/0021` 决定 9；未选中的线只有线本身） */
    if (opts && opts.dots) {
      pts.forEach(function (pt) {
        out += '<circle cx="' + pt.x.toFixed(1) + '" cy="' + pt.y.toFixed(1) +
          '" r="2.4" fill="' + ink + '"/>';
      });
    }
    return out + extra + "</g>";
  }

  /* ── 票 09：拖拽预览 ───────────────────────────────────────────────────
     预览与落笔必须是**同一套坐标变换**：同一个 `drawingMarkup`、同一份 `geom`
     （`xC/yP/padL...`）。此前预览画在 `draw.js` 的覆盖层里，自己用
     `barX/yOf` 又算了一遍，`yOf` 还用了 `innerH` —— 拖的时候先飘、松手再跳。
     所以这里只把「几何 → `drawingMarkup` 的入参」这一层摊开，预览没有第二份算法。 */

  function drawGeoNow() {
    if (!geom) return null;
    var span = geom.maxP - geom.minP;
    var h = pricePaneH();
    if (!(span > 0) || !(h > 0)) return null;
    var pal = lastPalette || {
      colors: { fg: cssv("--fg", "#0e1726"), accent: cssv("--accent", "#e8467c"),
                muted: cssv("--muted", "#69747f"), line: cssv("--line", "#e3e8f0"),
                up: cssv("--up", "#ea3b3b"), down: cssv("--down", "#18a05a"),
                bg: cssv("--chart-bg", "#ffffff"), overlay: cssv("--overlay", "#c08a00") },
      lw: 1, digits: 2
    };
    return {
      from: geom.from, n: geom.n,
      xC: function (i) { return geom.padL + geom.step * i + geom.step / 2; },
      yP: function (v) { return geom.padT + h * (1 - (Number(v) - geom.minP) / span); },
      padL: geom.padL, padR: geom.padR, padT: geom.padT, innerH: geom.innerH, w: geom.w,
      colors: pal.colors, lw: pal.lw, digits: pal.digits,
      box: { left: geom.padL, right: geom.w - geom.padR, top: geom.padT,
             bottom: geom.padT + geom.innerH }
    };
  }

  /** 一条**还没落笔**的画线 → 与落笔完全一样的 SVG 片段（不在窗口里 / 点数不够 → 空串）。
      预览就是「绘制中」，端点圆点照画（`adr/0021` 决定 9）。 */
  function previewSvg(line) {
    var geo = drawGeoNow();
    if (!geo || !line) return "";
    return drawingMarkup(line, geo, { dots: true });
  }

  /** 票 11：谁在被编辑（选中 / 绘制中的那条线）。
      `id` 只影响端点圆点，`hide` 让主图层这一条整个不画（整条拖动时由覆盖层跟手画）。
      换人必须自己重画一次：`paintKey` 里没有它（它是编辑态，不是数据）。 */
  function setEditing(id, hide) {
    var next = (id == null || id === "") ? "" : String(id);
    var nextHide = !!hide && !!next;
    if (next === editingId && nextHide === editingHide) return;
    editingId = next;
    editingHide = nextHide;
    lastKey = "";
    if (lastBars.length && lastOpts) render(lastBars, lastOpts);
  }

  function reset() {
    var wrap = host();
    if (!wrap) return;
    var svg = svgFor(wrap);
    svg.innerHTML = "";
    svg.setAttribute("data-count", "0");
    svg.removeAttribute("data-last");
    svg.removeAttribute("data-drawings");
    lastKey = "";                                 // 清空后同一份数据也要能重画
    editingId = "";                               // 票 11：换局/换票之后没有「正在编辑的那条线」
    editingHide = false;
    lastWindow = { from: 0, visible: 0, total: 0 };
    geom = null;    wrap.querySelectorAll(".marker").forEach(function (n) { n.remove(); });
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

  /** 价格轴那一格的高度（主图）。老几何没记过 `priceH` 时退回 `innerH`——
      只给「渲染之前就有人来问」的场合兜底，正常路径永远走 `priceH`。 */
  function pricePaneH() {
    if (!geom) return 0;
    return geom.priceH > 0 ? geom.priceH : geom.innerH;
  }

  /** 该 y 对应的价格（**主图价格轴**线性反算）；不在主图里返回 null。
      口径只有这一处：`yP(price)` 的反函数就是它。用 `innerH` 会把价压扁
      （主图只占 innerH 的 60%），落点、预览、落笔就各说一套（票 09）。 */
  function priceAt(clientY) {
    var box = wrapBox();
    if (!box || !geom) return null;
    var y = Number(clientY) - box.top;
    var h = pricePaneH();
    if (!(h > 0)) return null;
    if (y < geom.padT || y > geom.padT + h) return null;
    var span = geom.maxP - geom.minP;
    if (!(span > 0)) return null;
    return geom.minP + span * (1 - (y - geom.padT) / h);
  }

  /** 价格 → 视口 y（放不进去也照算，调用方自己判断）。同样只走主图那一格。 */
  function yOf(price) {
    var box = wrapBox();
    if (!box || !geom) return null;
    var span = geom.maxP - geom.minP;
    if (!(span > 0)) return null;
    return box.top + geom.padT + pricePaneH() * (1 - (Number(price) - geom.minP) / span);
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
    /* 票 05：表面规则的两项读数 —— 比例 = `min(devicePixelRatio, MAX_DPR)`。
       测试与后续的票读这两项，别自己再算一份；几何/绘制代码一律不碰比例。 */
    renderScale: renderScale,
    MAX_DPR: MAX_DPR,
    /* 可见窗口边界（票 05）：`from` = 窗口首根在已揭示序列里的下标，`visible` = 根数，
       `total` = 已揭示全量。08 画指标线、13 摆标记都按 `index - from` 定横坐标，
       `index < from` 的标记不在窗口里（跳过，别画到图外）。 */
    windowInfo: function () {
      return { from: lastWindow.from, visible: lastWindow.visible,
               total: lastWindow.total, pan: panOffset };
    },
    RATIO: RATIO,                          // docs/02 §4 的 60/13/27（测试与 05 都读它）
    markers: paintMarkers,                 // 票 10：买卖点标记（`chart.markers[]`）
    crosshair: function (/* on */) { /* 05：十字光标（P2 由 `draw.js` 接管，读数在 DOM 上） */ },
    ruler: function (/* on, mode */) { /* 13：尺子 */ },
    /* ── 票 P2-01：平移（渲染偏移，不是契约）─────────────────────────
       `pan()` 读当前偏移（根）；`panBy(delta)` 正数往更早看；`panLimit()` 是上限
       （= 全部已揭示 − 可见根数，为 0 时平移是空操作）。换周期/换票/结算时偏移在内部归 0。 */
    pan: function () { return panOffset; },
    panLimit: function () {
      var total = lastWindow.total;
      var visible = (lastOpts && lastOpts.visible > 0)
        ? Math.min(lastOpts.visible | 0, total) : total;
      return Math.max(0, total - visible);
    },
    panBy: function (delta) {
      var next = Math.min(Math.max(0, panOffset + Math.round(Number(delta) || 0)),
                          JJS.chart.panLimit());
      if (next === panOffset) return panOffset;
      panOffset = next;
      if (lastOpts && lastBars.length) render(lastBars, lastOpts);
      return panOffset;
    },
    /* 覆盖层（P2：准星/橡皮筋/选中手柄画在这一层）。它是**独立**的 `<svg>`，
       `render()` 不碰它 —— 4 Hz 重绘换的是 `svg.chart-svg` 的 innerHTML，覆盖层与
       pointer 拖拽都不受影响（`cdp.click_at` 记的 40/40 丢事件就是换节点导致的）。 */
    overlay: function () {
      var wrap = host();
      return wrap ? wrap.querySelector("svg.chart-overlay") : null;
    },
    indexAt: indexAt,
    priceAt: priceAt,
    yOf: yOf,
    barX: barX,
    /* 票 09：预览一条画线的 SVG 片段（与落笔共用 `drawingMarkup` + 同一份 geom） */
    previewSvg: previewSvg,
    /* 票 11：正在编辑的那条线（端点圆点 + 拖动时主图层让开） */
    setEditing: setEditing,
    overlayStats: function () { return lastOverlayStats; },
    overlayAnchor: function () { return overlayAnchorMode; },
    setOverlayAnchor: function (mode) {
      var next = mode === "start" ? "start" : "viewport";
      if (next === overlayAnchorMode) return next;
      overlayAnchorMode = next;
      if (lastOpts && lastBars.length) render(lastBars, lastOpts);
      return next;
    },
    geometry: function () { return geom ? Object.assign({}, geom) : null; },
    /* 从整份快照直接画（界面只有这一个调用点，别的票别自己拼 opts） */
    renderSnapshot: function (snapshot) {
      var chart = (snapshot && snapshot.chart) || {};
      var session = (snapshot && snapshot.session) || {};
      var indicators = chart.indicators || {};
      var account = (snapshot && snapshot.account) || {};
      /* 票 P2-01：换周期 / 换票就把平移偏移归 0 —— 偏移是「这一段数据」上的位置，换了一段数据
         它没有意义。推进新根（末根变）**不**归 0：用户在看过去就别把他拽回右边。
         换票的判据不能只看第一根的时间：两只票的年代完全可能相同（同一段历史区间），
         所以锚里带上这次训练的票名（`session.name`，双盲下是假名，但一局一换）。 */
      var bars0 = chart.bars || [];
      var firstT = bars0.length ? String(bars0[0] && bars0[0].t) : "";
      var stockKey = String(session.name || "");
      var periodKey = String(chart.period || "") + "|" + firstT + "|" + stockKey;
      if (periodKey !== panAnchor) {
        panAnchor = periodKey;
        panOffset = 0;
      }
      /* 线宽是「图表设置」的本地状态（票 13 的 `JJS.menu.chartLineWidth()`），不在快照里；
         这里是唯一调用点，所以在这一处取，别让 screens.live 再拼一份 opts。 */
      var lineWidth = (JJS.menu && JJS.menu.chartLineWidth) ? JJS.menu.chartLineWidth() : 1;
      return render(chart.bars || [], {
        hideDate: session.hide_date !== false,
        visible: chart.zoom && chart.zoom.visible,
        period: chart.period,
        mainKey: indicators.main,
        subKey: indicators.sub,
        params: indicators.params,
        lines: indicators.main_lines || indicators.lines || [],
        subLines: indicators.sub_lines || [],
        annotations: chart.annotations || [],
        ruler: chart.ruler || null,
        stop: account.stop_price,
        overlay: chart.overlay || null,
        drawings: chart.drawings || [],       // 票 11：画线八项（`adr/0014`）
        lineWidth: lineWidth,
        markers: chart.markers || []       // 票 10：买卖点（画在 SVG 上的 DOM 按钮）
      });
    }
  };

  /* 窗口尺寸变了就重画（最大/还原/旋转/地址栏收起；数据不变，不重新取数）。
     票 05：比例也进这条判据 —— 尺寸没变但比例变了（拖到另一块屏）也算「要重设表面」。 */
  if (typeof ResizeObserver === "function") {
    var observer = new ResizeObserver(function () {
      if (!lastOpts || !lastBars.length) return;
      var wrap = host();
      if (!wrap) return;
      var w = wrap.clientWidth | 0;
      var h = wrap.clientHeight | 0;
      var scale = renderScale();
      if (w === painted.w && h === painted.h && scale === painted.scale) return;
      render(lastBars, lastOpts);
    });
    var observeOnce = function () {
      var wrap = host();
      if (wrap && observer.__wrap !== wrap) {
        observer.observe(wrap);
        observer.__wrap = wrap;
      }
    };
    /* 换屏（拖到另一块显示器、系统缩放改了）**只改 `devicePixelRatio`**：CSS 尺寸可以
       一个像素都不动。2026-11-28 实测（合并 04 之后）：页面**静止**时
       `matchMedia('(resolution: …)')` 的 `change`、`ResizeObserver` 的
       `device-pixel-content-box`、`window.resize` **一个都不响** —— Chromium 只在
       重算样式/布局时顺带通知，而静止帧（票 04）本来就不重算。
       所以主信号是一条 **1 Hz 看门狗**：一次数值比较，跨档才重画（且只画一次）；
       能听见的 `matchMedia` 当快路径。两条最终都落回 `render()`，key 含比例 → 真变了才画。 */
    var ratioTimer = 0;
    var watchRatio = function () {
      if (ratioTimer) return;
      ratioTimer = window.setInterval(function () {
        if (document.hidden) return;                    // 后台不干活
        if (!lastOpts || !lastBars.length) return;
        if (renderScale() === painted.scale) return;     // 没跨档：只花掉一次比较
        render(lastBars, lastOpts);
      }, 1000);
    };
    var mediaWatch = null;
    var watchResolution = function () {
      if (typeof window.matchMedia !== "function") return;
      var dpr = Number(window.devicePixelRatio) || 1;
      if (mediaWatch && mediaWatch.dpr === dpr) return;
      if (mediaWatch && mediaWatch.query.removeEventListener) {
        mediaWatch.query.removeEventListener("change", mediaWatch.onChange);
      }
      var query = window.matchMedia("(resolution: " + dpr + "dppx)");
      var onChange = function () {
        mediaWatch = null;
        watchResolution();                        // 先挂到新比例上，别漏掉下一次
        if (!lastOpts || !lastBars.length) return;
        render(lastBars, lastOpts);               // key 含比例：真变了才画
      };
      if (query.addEventListener) query.addEventListener("change", onChange);
      else if (query.addListener) query.addListener(onChange);
      mediaWatch = { query: query, onChange: onChange, dpr: dpr };
    };
    JJS.chart.observe = function () {
      observeOnce();
      watchResolution();
      watchRatio();
    };
    JJS.chart.paint = function () {                 // 进实战屏时调一次
      observeOnce();
      watchResolution();
      watchRatio();
      var wrap = host();
      if (wrap) {
        painted = { w: wrap.clientWidth | 0, h: wrap.clientHeight | 0,
                    scale: renderScale() };
      }
      if (lastOpts) render(lastBars, lastOpts);
    };
  }
})();

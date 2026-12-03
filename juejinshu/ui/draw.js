/* P2 画线的触屏层（`adr/0018`；落点与预览按 `adr/0021` 决定 1–3 改过）：
 * 工具轨、装填、准星与磁吸、连续线段、选中即编辑、误画兜底。
 *
 * 谁归谁（`docs/02` §7.6、`docs/03` §6.1）：
 *   - 本文件是**装填状态的唯一持有者**：`armed` 只有一份，右键层（`menu.js`）与工具轨都调
 *     `JJS.draw.arm(kind)`，落点由 `JJS.draw.feedPoint()` 收口 —— 两条驱动（手指 / 鼠标）
 *     喂同一台机器，不写第二套取点逻辑。
 *   - **落点 = 手指按下的那一点**（`adr/0021` 决定 1）：准星只把读数显示在落点上，不再把
 *     落点搬到指尖上方。拖拽类工具「按下即起点 → 拖动预览 → 松手固定」，一次手势成形。
 *   - 落笔的结果全在快照里（`chart.drawings` / `chart.undo_depth`），`chart.js` 只管画。
 *   - 覆盖层（准星十字/预览/选中手柄）画在 `svg.chart-overlay` 上：它不在 `chart.js` 的
 *     重绘路径里，所以 4 Hz 重绘不会把拖拽中的节点换掉（`cdp.click_at` 记的 40/40 丢事件）。
 *     **预览的图形由 `JJS.chart.previewSvg()` 生成** —— 与落笔同一个 `drawingMarkup`、
 *     同一份 geom，不是第二套坐标换算（`adr/0021` 决定 2）。
 *
 * 单位：平板 1dp = 1 CSS px（`adr/0016` 实测 DPR 2.5 / density 400），所以常量直接写 CSS px。
 */
(function () {
  var JJS = (window.JJS = window.JJS || {});
  var NS = "http://www.w3.org/2000/svg";
  var WRAP = '[data-id="chart.canvas"]';

  var SNAP_RADIUS = 18;       // 磁吸半径（adr/0021 决定 3：12 → 18dp）
  var MIN_PAIR = 6;           // 两点近于 6dp = 误触：只提示，不落零尺寸图形（adr/0021 决定 3）
  var SWING_SPAN = 10;        // 「附近摆动高低点」的搜索半径（根）
  var SWING_WING = 2;         // 摆动点的判定窗口：左右各 N 根里是极值
  var HANDLE_R = 12;          // 手柄命中半径（24dp 直径）
  var LINE_HIT = 12;          // 点线选中的容差（到线段的距离）
  var SNACK_MS = 4000;        // 误画兜底停留时长
  var MISFIRE_MS = 600;       // 「两点太近」之后多久内不把紧跟的双击当成「退出装填」
  /* 黄金分割的五档（与内核 `GOLDEN_RATIOS` 同一份口径）：预览要先把五档画出来，
     落笔后的 `levels` 由内核给 —— 界面只在**预览**这一处自己算，不改落笔数据。 */
  var GOLDEN = [0.236, 0.382, 0.5, 0.618, 1];

  /* 每种工具要几个点（与内核 `DRAW_POINT_COUNT` 同口径；polyline 是「至少 2」） */
  var NEED = { horizontal: 1, vertical: 1, segment: 2, ray: 2, trend: 2,
               channel: 3, rect: 2, golden: 2, polyline: 2 };
  var HINT = {
    horizontal: "点一下画一条水平线", vertical: "点一下画一条垂直线",
    segment: "拖两个点画线段", ray: "拖两个点画射线", trend: "拖两个点画趋势线",
    channel: "点三个点画通道线", rect: "拖两个点画矩形",
    golden: "拖两个点画黄金分割", polyline: "点一下加一个顶点，双击结束"
  };
  var DONE = {
    horizontal: "已画水平线", vertical: "已画垂直线", segment: "已画线段",
    ray: "已画射线", trend: "已画趋势线", channel: "已画通道线",
    rect: "已画矩形", golden: "已画黄金分割", polyline: "已画连续线段"
  };

  var armed = null;        // null | 工具名（string）
  var points = [];         // 已落的点（[{index, price}]）
  var press = null;        // 本次按下的落点（**按下即起点**，adr/0021 决定 2）
  var live = null;         // 手指当前所在的落点（吸住之后；预览跟着它走）
  var queued = [];         // 命令在飞时按下的点：**排队**而不是丢掉（手指快的时候一下都不能少）
  var pendingFinish = false;  // 双击收尾时队列还没清空：等最后一个顶点落地再收
  var draftId = null;      // 连续线段成形后的 id（成形前是 null）
  var selected = null;     // 选中的画线 {id, kind, points, period}
  var drag = null;         // 手柄拖动 {at, point}
  var busy = false;        // 一条命令在飞：期间不接受新落点
  var misfireAt = 0;       // 刚判过「两点太近」的时刻：紧跟的那一下「双击」是同一个误触，不算退出
  var snackTimer = 0;
  var hintEl = null;
  var railOn = false;

  function $(sel) { return document.querySelector(sel); }
  function byId(id) { return document.querySelector('[data-id="' + id + '"]'); }
  function wrap() { return $(WRAP); }
  function overlay() { return JJS.chart && JJS.chart.overlay ? JJS.chart.overlay() : null; }
  function snap() { return (JJS.state && JJS.state.snap) || null; }
  function chartOf() { return (snap() || {}).chart || {}; }
  function touchOn() { return document.body.dataset.touch === "true"; }
  function phase() { return (snap() || {}).phase || "idle"; }
  function screenName() { return (JJS.state && JJS.state.screen) || ""; }
  function round2(v) { return Math.round(Number(v) * 100) / 100; }
  function send(cmd, args, opts) { return JJS.send(cmd, args, opts || { quiet: true }); }

  function wrapBox() {
    var host = wrap();
    return host ? host.getBoundingClientRect() : null;
  }

  /* ── 工具轨 ─────────────────────────────────────────────────────────
     只在 training + 触摸出现；`body[data-rail="on"]` 同时把图表左边让出 48（不遮 K 线）。 */

  function railShouldShow() {
    return touchOn() && phase() === "training" && screenName() === "live";
  }

  function syncRail() {
    var rail = byId("draw.rail");
    /* 两个条件分开：`onLive` 是「在实战屏」（决定要不要收装填），`want` 还要再加上触摸能力
       （PC 上工具轨不渲染，但**装填照样能用**——右键层与工具轨共用同一台状态机）。 */
    var onLive = phase() === "training" && screenName() === "live";
    var want = onLive && touchOn();
    if (rail) rail.hidden = !want;
    if (want !== railOn) {
      railOn = want;
      document.body.dataset.rail = want ? "on" : "off";
    }
    if (rail) {
      Array.prototype.forEach.call(rail.querySelectorAll("button[data-id]"), function (btn) {
        var id = btn.getAttribute("data-id");
        var on = !!armed && id === "draw.rail." + railKey(armed);
        btn.setAttribute("aria-pressed", on ? "true" : "false");
        btn.classList.toggle("on", on);
      });
    }
    if (!onLive && armed) disarm();     // 离开实战屏才收装填（PC 上收掉就是 bug）
  }

  function railKey(kind) {
    if (kind === "polyline") return "polyline";
    if (kind === "horizontal") return "h";
    if (kind === "golden") return "golden";
    if (kind === "rect") return "rect";
    return "";
  }

  /* ── 装填 ─────────────────────────────────────────────────────────── */

  function arm(kind) {
    var tool = String(kind || "");
    if (!NEED[tool]) return;
    if (armed === tool) { disarm(); return; }
    if (JJS.menu && JJS.menu.closeAll) JJS.menu.closeAll();
    armed = tool;
    points = [];
    press = null;
    live = null;
    draftId = null;
    selected = null;
    paintOverlay();
    placeSelBar();
    showHint(HINT[tool] || "在图上点一下取点");
    syncRail();
  }

  function disarm() {
    armed = null;
    points = [];
    press = null;
    live = null;
    queued = [];
    draftId = null;
    hideHint();
    hideCrosshair();
    paintOverlay();
    syncRail();
  }

  function isArmed() { return !!armed; }
  function armedTool() { return armed; }

  function showHint(text) {
    hintEl = hintEl || byId("mark.hint");
    if (!hintEl) return;
    var span = hintEl.querySelector('[data-test="mark.hint"]');
    if (span) span.textContent = text;
    hintEl.hidden = false;
  }

  function hideHint() {
    hintEl = hintEl || byId("mark.hint");
    if (hintEl) hintEl.hidden = true;
  }

  /** 落一个点（两条驱动唯一的入口）。返回 true = 这一下被画线吃掉了。 */
  function feedPoint(index, price) {
    if (!armed) return false;
    if (index == null || price == null) return false;
    /* 手指快的时候，下一点会比上一条命令的回执来得早：**排队**，不丢。
       （`drawings_touch` 旅程实测：两个 tap 相隔 15 ms，第三点被 `busy` 吃掉，
       线只有 2 个顶点 —— 真人连点时同样会中。） */
    queued.push({ index: Number(index), price: round2(price) });
    flush();
    return true;
  }

  /** 把排队的点按顺序喂给内核：上一条命令回执之后再来下一个。 */
  function flush() {
    while (!busy && armed && queued.length) applyPoint(queued.shift());
    /* 双击收尾时最后一个顶点可能还在队列里（手指比回执快）：等它落地再收，别把顶点丢掉 */
    if (!busy && !queued.length && pendingFinish) { pendingFinish = false; doFinish(); }
  }

  function applyPoint(point) {
    /* 两点太近（< 6dp）＝误触：只提示、**不落零尺寸图形**（`adr/0021` 决定 3）。
       已经落的那个点留着 —— 用户往外再来一格就成形了，不用从头画。
       连续线段不吃这条（点一下一个顶点，`drawings_touch` 与 11 号票的口径）。 */
    if (armed !== "polyline" && points.length) {
      if (distDp(points[points.length - 1], point) < MIN_PAIR) {
        misfireAt = Date.now();
        showHint("两点太近，再拉一格");
        paintOverlay();
        return true;
      }
    }
    points.push(point);
    if (armed === "polyline") {
      if (points.length === 1) {
        paintOverlay();
        showHint("再点一下加下一个顶点，双击结束");
        return true;
      }
      if (!draftId) {
        busy = true;
        send("draw.add", { kind: "polyline", points: points.slice(0, 2) }).then(function (res) {
          busy = false;
          if (res && res.ok) {
            draftId = lastDrawingId(res.snapshot || snap());
            points = points.slice(0, 2);
            showHint("再点一下加下一个顶点，双击结束");
          } else {
            points = [];
            toastErr(res, "连续线段没画上");
          }
          paintOverlay();
          flush();
          return res;
        });
        return true;
      }
      busy = true;
      send("draw.vertex", { id: draftId, op: "add", point: point }).then(function (res) {
        busy = false;
        if (!(res && res.ok)) { points.pop(); toastErr(res, "这个顶点没加上"); }
        paintOverlay();
        flush();
        return res;
      });
      return true;
    }
    /* 定点工具：够数就落笔，落完自动退出（adr/0018 决定 2） */
    var need = NEED[armed] || 1;
    if (points.length < need) {
      /* 文案与门对齐（`accept_v0` 的 `menu.draw` 步按「第 2 个点」等）：等点的时候必须说清
         「还差几个 / 这是第几个」，别只说「还差 1 个点」。 */
      showHint("再点第 " + (points.length + 1) + " 个点（共 " + need + " 个）");
      paintOverlay();
      return true;
    }
    var tool = armed;
    var list = points.slice();
    points = [];
    queued = [];
    disarm();
    busy = true;
    send("draw.add", { kind: tool, points: list }).then(function (res) {
      busy = false;
      if (res && res.ok) snack(DONE[tool] || "已画线", true);
      else toastErr(res, "画线没画上");
      return res;
    });
    return true;
  }

  function lastDrawingId(snapshot) {
    var list = ((snapshot || {}).chart || {}).drawings || [];
    var last = list.length ? list[list.length - 1] : null;
    return last ? last.id : null;
  }

  /** 连续线段收尾（双击 / 浮动条「完成」/ 换工具）：顶点已在内核里，这里只收状态。 */
  function finish() {
    if (!armed) return false;
    /* 误触的余波：同一点的第二下会在 `menu.js` 的 `dblclick` 里再叫一次 `finish()`。
       刚提示过「两点太近」就退出装填的话，用户既没画出线、也看不到提示 —— 这一下吞掉，
       让提示留够时间、已落的那个点也还在（再往外拉一格就成形）。 */
    if (misfireAt && Date.now() - misfireAt < MISFIRE_MS) { misfireAt = 0; return true; }
    if (busy || queued.length) { pendingFinish = true; flush(); return true; }
    doFinish();
    return true;
  }

  function doFinish() {
    var was = armed;
    disarm();
    if (was === "polyline" && draftId) snack(DONE.polyline, true);
  }

  /* ── 准星 + 磁吸（`adr/0021` 决定 1 / 3，取代 `adr/0018` 决定 3）──────
     **落点 = 手指按下的那一点**；准星保留，但它只把读数显示在落点上，不再把落点搬到
     指尖上方 56dp（那样手在哪、图形就不在哪）。吸附半径 18dp，吸住时准星画在吸附点上。 */

  function barsOf() { return chartOf().bars || []; }

  function pricePaneH(geo) {
    if (!geo) return 0;
    return geo.priceH > 0 ? geo.priceH : geo.innerH;
  }

  /** 屏幕坐标 → 落点（手指那一点，钳在绘图区里；价位磁吸 18dp）。
      准星和落点是同一个点：`x/y` 就是「这条线会画在哪」。 */
  function snapPoint(clientX, clientY) {
    var c = JJS.chart;
    if (!c || !c.indexAt) return null;
    var box = wrapBox();
    var geo = c.geometry ? c.geometry() : null;
    var y = Number(clientY);
    /* 钳位在**客户端坐标**里做：`geo.padT` 是宿主内的局部坐标，`priceAt` 收的是客户端 y ——
       两套坐标一混，贴顶时准星会飞到视口顶部（`priceAt` 返回 null，整下点击被丢掉）。
       价格轴只覆盖**主图**那一格（`priceH`）：压到量窗 / 副图里的手指贴到主图下沿。 */
    var clamped = false;
    if (box && geo) {
      var topC = box.top + geo.padT + 1;
      var botC = box.top + geo.padT + pricePaneH(geo) - 1;
      if (y < topC) { y = topC; clamped = true; }
      if (y > botC) { y = botC; clamped = true; }
    }
    var index = c.indexAt(Number(clientX));
    var price = c.priceAt(y);
    if (index == null || price == null) return null;
    var best = nearestSnap(c, index, y);
    var at = best == null ? price : best;
    var bx = c.barX ? c.barX(index) : null;
    var by = c.yOf ? c.yOf(at) : null;
    return {
      index: index,
      price: round2(at),
      snapped: best != null,
      edge: clamped,
      x: bx == null ? Number(clientX) : bx,
      y: by == null ? y : by
    };
  }

  /** 最近的吸附价（同根 开/高/低/收 + 附近摆动高低点）；**只改价、不改列** ——
      判据要求「落点横坐标 = 手指所在的根」，吸到隔壁摆动点的价位也不许把点挪过去。 */
  function nearestSnap(c, index, clientY) {
    var best = null;
    var bestD = SNAP_RADIUS + 0.001;
    snapCandidates(index).forEach(function (v) {
      var y = c.yOf(v);
      if (y == null) return;
      var d = Math.abs(y - clientY);
      if (d < bestD) { bestD = d; best = v; }
    });
    return best;
  }

  function snapCandidates(index) {
    var bars = barsOf();
    var out = [];
    var bar = bars[index] || {};
    ["o", "h", "l", "c"].forEach(function (k) {
      if (isFinite(Number(bar[k]))) out.push(Number(bar[k]));
    });
    var from = Math.max(0, index - SWING_SPAN);
    var to = Math.min(bars.length - 1, index + SWING_SPAN);
    for (var j = from; j <= to; j++) {
      if (isSwing(bars, j, "h")) out.push(Number(bars[j].h));
      if (isSwing(bars, j, "l")) out.push(Number(bars[j].l));
    }
    return out;
  }

  /** 第 `j` 根的高（或低）在左右各 `SWING_WING` 根里是不是极值 —— 摆动高低点。 */
  function isSwing(bars, j, key) {
    var v = Number(bars[j] && bars[j][key]);
    if (!isFinite(v)) return false;
    var a = Math.max(0, j - SWING_WING), b = Math.min(bars.length - 1, j + SWING_WING);
    for (var k = a; k <= b; k++) {
      if (k === j) continue;
      var other = Number(bars[k] && bars[k][key]);
      if (!isFinite(other)) continue;
      if (key === "h" ? other > v : other < v) return false;
    }
    return true;
  }

  function crosshairAt(clientX, clientY) {
    var el = byId("chart.crosshair");
    var hit = snapPoint(clientX, clientY);
    /* 手指滑到图外（`indexAt` 给 null）：只收起准星，**不丢起点** —— 手指还会滑回来 */
    if (!el || !hit) { hideCrosshairEl(); return null; }
    /* 按下那一刻记下起点：抬手时它就是要落的那个点（按下即起点，拖动只改第二个点） */
    if (!press) press = hit;
    live = hit;
    var box = wrapBox();
    var geo = JJS.chart.geometry ? JJS.chart.geometry() : null;
    if (!box || !geo) return null;
    var lx = hit.x - box.left;
    var ly = hit.y - box.top;
    /* 钳在绘图区里：贴边时准星不动，读数翻到另一侧 */
    lx = Math.min(Math.max(geo.padL, lx), geo.w - geo.padR);
    var top = geo.padT;
    var bottom = geo.padT + pricePaneH(geo);
    ly = Math.min(Math.max(top, ly), bottom);
    el.hidden = false;
    el.dataset.snap = hit.snapped ? "1" : "0";
    var h = el.querySelector(".ch-h"), v = el.querySelector(".ch-v");
    var priceTag = el.querySelector(".ch-price"), idxTag = el.querySelector(".ch-idx");
    if (h) { h.style.top = ly + "px"; h.style.left = geo.padL + "px"; h.style.width = (geo.w - geo.padL - geo.padR) + "px"; }
    if (v) { v.style.left = lx + "px"; v.style.top = top + "px"; v.style.height = (bottom - top) + "px"; }
    if (priceTag) {
      priceTag.textContent = hit.price.toFixed(2);
      priceTag.style.right = "4px";
      /* 贴顶（准星被钳在绘图区上沿）时读数换到准星另一侧 */
      var flipTop = ly <= top + 2;
      priceTag.dataset.flip = flipTop ? "1" : "0";
      priceTag.style.top = (flipTop ? ly + 3 : ly - 9) + "px";
    }
    if (idxTag) {
      var total = (JJS.chart.windowInfo ? JJS.chart.windowInfo().total : 0) || 0;
      idxTag.textContent = "T-" + Math.max(0, total - hit.index);
      idxTag.style.left = (lx - 18) + "px";
      idxTag.style.bottom = "2px";
    }
    paintOverlay(hit);
    return hit;
  }

  /** 只收起准星那几条 DOM：**不动**这一笔的起点（手指滑出绘图区还会滑回来）。 */
  function hideCrosshairEl() {
    var el = byId("chart.crosshair");
    if (el) el.hidden = true;
    paintOverlay();
  }

  /** 收起准星并**丢掉这一笔的起点**：抬手提交之后、双指接管 / 手势被取消时走这条。 */
  function hideCrosshair() {
    press = null;
    live = null;
    hideCrosshairEl();
  }

  /** 抬手提交（只有这一下会产生命令；回拖修正不产生任何命令）。
      拖拽类工具一次落下「按下 → 松手」两个点；轻点仍然只落一个点。 */
  function commitAt(clientX, clientY) {
    var hit = snapPoint(clientX, clientY);
    var start = press;
    hideCrosshair();              // 收起准星，同时把这一笔的起点清掉
    if (!hit) return false;
    return feedPointsFor(start || hit, hit);
  }

  /** 这次抬手落几个点：拖拽类工具够两格、且真的拖开了 → 起点与终点一起落（`adr/0021` 决定 2）；
      否则只落**松手**那一点（轻点 / 只差最后一点的两点工具 / 连续线段）。
      `MIN_PAIR` 是同一个门槛：不到 6dp 不算「拖」，也就不会有零尺寸图形。 */
  function feedPointsFor(start, end) {
    if (!armed) return false;
    var need = NEED[armed] || 1;
    var free = need - points.length;
    if (armed !== "polyline" && free >= 2 && distDp(start, end) >= MIN_PAIR) {
      feedPoint(start.index, start.price);
      return feedPoint(end.index, end.price);
    }
    return feedPoint(end.index, end.price);
  }

  /** 两个落点隔几 dp（按当前布局换算；出了可见窗口就退化成「同根同价 = 0」）。 */
  function distDp(a, b) {
    var c = JJS.chart;
    if (!c || !c.barX || !c.yOf) return Infinity;
    var ax = c.barX(a.index), ay = c.yOf(a.price);
    var bx = c.barX(b.index), by = c.yOf(b.price);
    if (ax == null || ay == null || bx == null || by == null) {
      return (Number(a.index) === Number(b.index)
              && Math.abs(Number(a.price) - Number(b.price)) < 1e-9) ? 0 : Infinity;
    }
    return Math.sqrt((ax - bx) * (ax - bx) + (ay - by) * (ay - by));
  }

  /* ── 覆盖层：橡皮筋 / 选中加粗 / 手柄 ───────────────────────────────── */

  function svgEl(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    return node;
  }

  function toLocal(index, price) {
    var c = JJS.chart;
    if (!c) return null;
    var x = c.barX ? c.barX(index) : null;
    var y = c.yOf ? c.yOf(price) : null;
    var box = wrapBox();
    if (x == null || y == null || !box) return null;
    return { x: x - box.left, y: y - box.top };
  }

  function paintOverlay(hit) {
    var svg = overlay();
    var box = wrapBox();
    if (!svg || !box) return;
    var w = Math.round(box.width), h = Math.round(box.height);
    if (svg.getAttribute("viewBox") !== "0 0 " + w + " " + h) {
      svg.setAttribute("viewBox", "0 0 " + w + " " + h);
      svg.setAttribute("width", w);
      svg.setAttribute("height", h);
    }
    while (svg.firstChild) svg.removeChild(svg.firstChild);

    /* 选中：加粗重画一遍（不改主图：主图的重画判据里没有「选中」这一项） */
    if (selected) {
      var pts = (selected.points || []).map(function (p) { return toLocal(p.index, p.price); });
      if (pts.length >= 2 && pts.every(Boolean)) {
        var d = pts.map(function (p, i) { return (i ? "L" : "M") + p.x.toFixed(1) + " " + p.y.toFixed(1); }).join(" ");
        if (selected.kind === "polyline" || selected.kind === "segment") {
          svg.appendChild(svgEl("path", { d: d, fill: "none", "stroke-width": "2.4",
                                          stroke: "var(--accent)", "stroke-linejoin": "round" }));
        } else if (selected.kind === "rect" && pts.length >= 2) {
          var x0 = Math.min(pts[0].x, pts[1].x), y0 = Math.min(pts[0].y, pts[1].y);
          svg.appendChild(svgEl("rect", { x: x0, y: y0,
                                          width: Math.abs(pts[1].x - pts[0].x),
                                          height: Math.abs(pts[1].y - pts[0].y),
                                          fill: "none", "stroke-width": "2.4", stroke: "var(--accent)" }));
        } else if (selected.kind === "horizontal" && pts.length >= 1) {
          svg.appendChild(svgEl("line", { x1: 10, x2: w - 62, y1: pts[0].y, y2: pts[0].y,
                                          "stroke-width": "2.4", stroke: "var(--accent)" }));
        } else if (selected.kind === "vertical" && pts.length >= 1) {
          svg.appendChild(svgEl("line", { y1: 14, y2: h - 24, x1: pts[0].x, x2: pts[0].x,
                                          "stroke-width": "2.4", stroke: "var(--accent)" }));
        }
      }
      /* 手柄：视觉 12dp 圆点 + 24dp 透明命中圈（命中按数值算，不靠 DOM） */
      (selected.points || []).forEach(function (p, at) {
        var loc = toLocal(p.index, p.price);
        if (!loc) return;
        var mine = drag && drag.at === at ? drag.point : p;
        var cur = toLocal(mine.index, mine.price) || loc;
        svg.appendChild(svgEl("circle", { cx: cur.x, cy: cur.y, r: 6,
                                          fill: "var(--accent)", "fill-opacity": ".9",
                                          "data-role": "handle", "data-at": at }));
      });
    }

    /* 预览：这一笔**还没落笔**的线用「落笔同一个」`drawingMarkup` 画（票 09）——
       两边同一套 `from/step/xC/yP`，拖的时候不再先飘一下。 */
    if (armed && armed !== "polyline") {
      var draft = previewOf();
      var markup = (draft && JJS.chart.previewSvg) ? JJS.chart.previewSvg(draft) : "";
      if (markup) {
        var slot = svgEl("g", { "data-role": "draw-preview" });
        slot.innerHTML = markup;
        svg.appendChild(slot);
      }
    }

    /* 橡皮筋：连续线段还是「已落的点 → 指尖」（点一下一个顶点，11 号票） */
    if (armed === "polyline" && points.length && hit) {
      var lastPt = points[points.length - 1];
      var fromPt = toLocal(lastPt.index, lastPt.price);
      if (fromPt) {
        svg.appendChild(svgEl("line", {
          x1: fromPt.x, y1: fromPt.y, x2: hit.x - (wrapBox() || {}).left,
          y2: hit.y - (wrapBox() || {}).top,
          stroke: "var(--accent)", "stroke-width": "1.2", "stroke-dasharray": "4 4"
        }));
        points.forEach(function (p) {
          var loc = toLocal(p.index, p.price);
          if (loc) svg.appendChild(svgEl("circle", { cx: loc.x, cy: loc.y, r: 3.5, fill: "var(--accent)" }));
        });
      }
    }
  }

  /** 当前这一笔「还没落笔的线」长什么样（与快照里一条画线同形：`kind` + `points` / `levels`）。
      点还不够成形 → null（那时预览只是一两个端点圆点，由上面的覆盖层给反馈）。 */
  function previewOf() {
    if (!armed) return null;
    var need = NEED[armed] || 1;
    var one = live || press;
    if (need === 1) return one ? { kind: armed, points: [pt(one)] } : null;
    var seq = points.map(pt).slice(0, need);
    if (seq.length < need) {
      /* 还差两格以上才把「按下点」算作一个顶点；只差最后一格时它就是指尖那个点 */
      if (press && need - seq.length >= 2) seq.push(pt(press));
      if (seq.length < need && live) seq.push(pt(live));
    } else if (live) {
      seq[need - 1] = pt(live);
    }
    if (seq.length < 2) return null;
    var line = { kind: armed, points: seq };
    if (armed === "golden") {
      line.levels = GOLDEN.map(function (ratio) {
        return { ratio: ratio,
                 price: round2(seq[0].price + (seq[1].price - seq[0].price) * ratio) };
      });
    }
    return line;
  }

  function pt(p) { return { index: Number(p.index), price: Number(p.price) }; }

  /* ── 选中即编辑（adr/0018 决定 5）────────────────────────────────── */

  function drawingsOf() {
    var list = chartOf().drawings || [];
    var period = chartOf().period;
    return list.filter(function (row) { return !row.period || !period || String(row.period) === String(period); });
  }

  function selectedRow() {
    if (!selected) return null;
    var list = drawingsOf();
    for (var i = 0; i < list.length; i++) if (list[i].id === selected.id) return list[i];
    return null;
  }

  /** 点到某条线上了吗（点到线段的距离 ≤ LINE_HIT）。 */
  function hitDrawing(clientX, clientY) {
    var box = wrapBox();
    if (!box) return null;
    var x = clientX - box.left, y = clientY - box.top;
    var best = null, bestD = LINE_HIT;
    drawingsOf().forEach(function (row) {
      var pts = (row.points || []).map(function (p) { return toLocal(p.index, p.price); });
      if (!pts.length || pts.some(function (p) { return !p; })) return;
      var segs = [];
      if (row.kind === "horizontal" && pts.length) segs.push([{ x: 10, y: pts[0].y }, { x: box.width - 62, y: pts[0].y }]);
      else if (row.kind === "vertical" && pts.length) segs.push([{ x: pts[0].x, y: 14 }, { x: pts[0].x, y: box.height - 24 }]);
      else if (row.kind === "rect" && pts.length >= 2) {
        var x0 = Math.min(pts[0].x, pts[1].x), x1 = Math.max(pts[0].x, pts[1].x);
        var y0 = Math.min(pts[0].y, pts[1].y), y1 = Math.max(pts[0].y, pts[1].y);
        segs.push([{ x: x0, y: y0 }, { x: x1, y: y0 }], [{ x: x1, y: y0 }, { x: x1, y: y1 }],
                  [{ x: x1, y: y1 }, { x: x0, y: y1 }], [{ x: x0, y: y1 }, { x: x0, y: y0 }]);
      } else {
        for (var i = 1; i < pts.length; i++) segs.push([pts[i - 1], pts[i]]);
        if (row.kind === "golden") {
          var lv = (row.levels || []).map(function (l) { return toLocal(row.points[0].index, l.price); });
          if (pts.length >= 2) lv.forEach(function (p) {
            if (p) segs.push([{ x: Math.min(pts[0].x, pts[1].x), y: p.y }, { x: Math.max(pts[0].x, pts[1].x), y: p.y }]);
          });
        }
      }
      segs.forEach(function (seg) {
        var d = distToSeg(x, y, seg[0], seg[1]);
        if (d < bestD) { bestD = d; best = row; }
      });
    });
    return best;
  }

  function distToSeg(px, py, a, b) {
    var dx = b.x - a.x, dy = b.y - a.y;
    var len = dx * dx + dy * dy;
    var t = len ? ((px - a.x) * dx + (py - a.y) * dy) / len : 0;
    t = Math.max(0, Math.min(1, t));
    var qx = a.x + t * dx, qy = a.y + t * dy;
    return Math.sqrt((px - qx) * (px - qx) + (py - qy) * (py - qy));
  }

  /** 命中的手柄下标（只对选中的那条线）；没有返回 -1。 */
  function hitHandle(clientX, clientY) {
    var row = selectedRow();
    if (!row) return -1;
    var box = wrapBox();
    if (!box) return -1;
    var best = -1, bestD = HANDLE_R;
    (row.points || []).forEach(function (p, at) {
      var loc = toLocal(p.index, p.price);
      if (!loc) return;
      var d = Math.sqrt(Math.pow(clientX - box.left - loc.x, 2) + Math.pow(clientY - box.top - loc.y, 2));
      if (d < bestD) { bestD = d; best = at; }
    });
    return best;
  }

  function select(row) {
    selected = row ? { id: row.id, kind: row.kind, points: (row.points || []).map(function (p) { return { index: p.index, price: p.price }; }) } : null;
    paintOverlay();
    placeSelBar();
  }

  function clearSelection() {
    selected = null;
    drag = null;
    paintOverlay();
    placeSelBar();
  }

  /* 浮动条要**让开顶点**，而「离顶点 16px」是一条配方：它只在「上方放得下」时成立。
     780 高的视口下最上面那个顶点离图表顶只有 63.7px，`max(4, my-74)` 直接把它钉到 4，
     条底（+58）反而压在手柄上 —— 触摸半径 8 的圆盘一碰就命中「删除」（`drawings_touch`
     在 1363×780 下第 26 步红就是这条）。所以改成**不变式**：
     条的矩形不许与任何手柄的触摸盒相交（手柄命中半径 12 + 触摸半径 8 = 20）。
     候选按「离用户最近」排序，逐个验；都不干净才退到角上。 */
  var BAR_GAP = 24;        // 条与顶点之间至少留这么多（> 20 的触摸盒半径）
  var BAR_EDGE = 4;        // 离图表边缘的留白
  var BAR_TOUCH = HANDLE_R + 8;

  function barSlotHits(rect, pts) {
    return pts.some(function (p) {
      return rect.x < p.x + BAR_TOUCH && rect.x + rect.w > p.x - BAR_TOUCH
          && rect.y < p.y + BAR_TOUCH && rect.y + rect.h > p.y - BAR_TOUCH;
    });
  }

  function bestBarSlot(pts, size, W, H) {
    var xs = pts.map(function (p) { return p.x; });
    var ys = pts.map(function (p) { return p.y; });
    var mx = xs.reduce(function (s, v) { return s + v; }, 0) / xs.length;
    var top = Math.min.apply(null, ys), bottom = Math.max.apply(null, ys);
    var clampX = function (x) { return Math.max(BAR_EDGE, Math.min(x, W - size.w - BAR_EDGE)); };
    var near = clampX(mx - size.w / 2);
    var slots = [
      { dock: "above", x: near, y: top - BAR_GAP - size.h },
      { dock: "below", x: near, y: bottom + BAR_GAP },
      { dock: "above-left", x: BAR_EDGE, y: top - BAR_GAP - size.h },
      { dock: "above-right", x: W - size.w - BAR_EDGE, y: top - BAR_GAP - size.h },
      { dock: "below-left", x: BAR_EDGE, y: bottom + BAR_GAP },
      { dock: "below-right", x: W - size.w - BAR_EDGE, y: bottom + BAR_GAP },
      { dock: "corner-tr", x: W - size.w - BAR_EDGE, y: BAR_EDGE },
      { dock: "corner-bl", x: BAR_EDGE, y: H - size.h - BAR_EDGE }
    ];
    for (var i = 0; i < slots.length; i++) {
      var s = slots[i];
      s.y = Math.round(s.y);
      if (s.y < BAR_EDGE || s.y + size.h > H - BAR_EDGE) continue;
      if (barSlotHits({ x: s.x, y: s.y, w: size.w, h: size.h }, pts)) continue;
      return s;
    }
    return { dock: "corner-tr", x: W - size.w - BAR_EDGE, y: BAR_EDGE };
  }

  function placeSelBar() {
    var bar = byId("draw.sel.bar");
    var box = wrapBox();
    if (!bar) return;
    if (!selected || !box) { bar.hidden = true; return; }
    var pts = (selected.points || []).map(function (p) { return toLocal(p.index, p.price); }).filter(Boolean);
    if (!pts.length) { bar.hidden = true; return; }
    bar.hidden = false;
    /* 尺寸按**量出来的**走：三个键最小 96 宽、padding 4、border 1 —— 写死 310/58 会和样式脱钩 */
    var size = { w: bar.offsetWidth || 310, h: bar.offsetHeight || 58 };
    var slot = bestBarSlot(pts, size, box.width, box.height);
    bar.style.left = Math.round(slot.x) + "px";
    bar.style.top = slot.y + "px";
    bar.dataset.dock = slot.dock;
  }

  /** 单指轻点（非装填）：选中线 / 取消选中 / 交给别的层（标记气泡）。 */
  function tapAt(clientX, clientY) {
    if (armed) return false;
    var row = hitDrawing(clientX, clientY);
    if (row) { select(row); return true; }
    if (selected) { clearSelection(); return true; }
    return false;
  }

  function beginHandle(at, clientX, clientY) {
    var row = selectedRow();
    if (!row || at < 0) return false;
    drag = { at: at, point: { index: row.points[at].index, price: row.points[at].price } };
    moveHandle(clientX, clientY);
    return true;
  }

  function moveHandle(clientX, clientY) {
    if (!drag) return;
    var hit = snapPoint(clientX, clientY);
    if (!hit) return;
    drag.point = { index: hit.index, price: hit.price };
    paintOverlay(hit);
  }

  function endHandle() {
    if (!drag || !selected) { drag = null; return; }
    var row = selectedRow();
    var at = drag.at, point = drag.point;
    drag = null;
    if (!row) { paintOverlay(); return; }
    var same = Number(row.points[at].index) === point.index && Number(row.points[at].price) === point.price;
    if (same) { paintOverlay(); return; }
    if (selected.points[at]) selected.points[at] = { index: point.index, price: point.price };
    busy = true;
    send("draw.vertex", { id: selected.id, op: "move", at: at, point: point }).then(function (res) {
      busy = false;
      if (!(res && res.ok)) toastErr(res, "顶点没改上");
      paintOverlay();
      /* 顶点动了，条跟着重挑位置：否则条会留在旧位置上压住挪过来的手柄 */
      placeSelBar();
      return res;
    });
  }

  function deleteSelected() {
    if (!selected) return;
    var id = selected.id;
    clearSelection();
    send("draw.delete", { id: id }).then(function (res) {
      if (res && res.ok) snack("已删画线", true);
      else toastErr(res, "没删掉");
      return res;
    });
  }

  /* ── 误画兜底（adr/0018 决定 6）──────────────────────────────────── */

  function snack(text, withUndo) {
    var box = byId("draw.snackbar");
    if (!box) return;
    var span = box.querySelector('[data-test="draw.snackbar.text"]');
    if (span) span.textContent = text || "已画线";
    var btn = byId("draw.snackbar.undo");
    if (btn) btn.hidden = !withUndo;
    box.hidden = false;
    if (snackTimer) clearTimeout(snackTimer);
    snackTimer = setTimeout(function () { snackTimer = 0; hideSnack(); }, SNACK_MS);
  }

  function hideSnack() {
    var box = byId("draw.snackbar");
    if (box) box.hidden = true;
  }

  function toastErr(res, fallback) {
    var text = (res && res.error && res.error.text) || fallback;
    if (JJS.toast) JJS.toast(text);
  }

  /* ── 事件装配与每帧同步 ───────────────────────────────────────────── */

  function on(id, fn) {
    var el = byId(id);
    if (el) el.addEventListener("click", function (ev) {
      ev.preventDefault();
      /* 被手势吃掉的那一下的合成 click 可能正压在这个按钮上（见 `gesture.js` 的 `swallow`）：
         只忽略「同一个点、350ms 内」的那一下，别的手指动作照常生效。 */
      if (JJS.gesture && JJS.gesture.swallow && JJS.gesture.swallow(ev)) return;
      fn();
    });
  }

  function install() {
    on("draw.rail.polyline", function () { arm("polyline"); });
    on("draw.rail.h", function () { arm("horizontal"); });
    on("draw.rail.golden", function () { arm("golden"); });
    on("draw.rail.rect", function () { arm("rect"); });
    on("draw.rail.more", function () {
      var box = wrapBox();
      if (JJS.menu && JJS.menu.openChart && box) JJS.menu.openChart(box.left + 72, box.top + 48);
    });
    on("draw.rail.undo", function () {
      send("draw.undo", {}).then(function (res) {
        if (!(res && res.ok)) toastErr(res, "没有可撤销的画线操作");
        return res;
      });
    });
    on("draw.snackbar.undo", function () {
      hideSnack();
      send("draw.undo", {}).then(function (res) {
        if (!(res && res.ok)) toastErr(res, "没有可撤销的画线操作");
        return res;
      });
    });
    on("draw.sel.delete", deleteSelected);
    on("draw.sel.undo", function () {
      send("draw.undo", {}).then(function (res) {
        if (!(res && res.ok)) toastErr(res, "没有可撤销的画线操作");
        return res;
      });
    });
    on("draw.sel.done", function () { finish(); clearSelection(); });
    /* 提示条上的「取消」：退出装填（`mark.hint.cancel` 与右键层共用） */
    on("mark.hint.cancel", function () { if (armed) { disarm(); } });
    if (JJS.afterRender) {
      var previous = JJS.afterRender;
      JJS.afterRender = function (snapArg) { previous(snapArg); afterRender(snapArg); };
    } else {
      JJS.afterRender = afterRender;
    }
    syncRail();
  }

  function afterRender() {
    syncRail();
    /* 选中的那条线被删/被撤/换周期之后就不再存在：收起浮动条，别留一个指向空气的选中 */
    if (selected && !selectedRow()) { selected = null; drag = null; placeSelBar(); }
    paintOverlay();
    placeSelBar();
  }

  JJS.draw = {
    install: install,
    arm: arm,
    disarm: disarm,
    finish: finish,
    isArmed: isArmed,
    armedTool: armedTool,
    /* 门/别的票读「已取到几个点」（与 `menu.drawPoints()` 同一口径：装填态归这里） */
    pendingPoints: function () { return points.map(function (p) { return { index: p.index, price: p.price }; }); },
    feedPoint: feedPoint,
    crosshairAt: crosshairAt,
    hideCrosshair: hideCrosshair,
    commitAt: commitAt,
    tapAt: tapAt,
    hitHandle: hitHandle,
    beginHandle: beginHandle,
    moveHandle: moveHandle,
    endHandle: endHandle,
    clearSelection: clearSelection,
    selection: function () { return selected ? { id: selected.id, kind: selected.kind } : null; },
    snack: snack,
    hideSnack: hideSnack,
    syncRail: syncRail
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();


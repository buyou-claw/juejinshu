/* P2 画线的触屏层（`adr/0018`；落点与预览按 `adr/0021` 决定 1–3 改过）：
 * 工具轨、装填、准星与磁吸、连续线段、选中即编辑、误画兜底。
 *
 * 票 11（`spec` 决定 21–22、`adr/0021` 决定 9）补三件事：
 *   - **长按 350ms 命中任意一条线 → 整条拖动**（横线上下、竖线左右、两点线与多段线整体平移），
 *     松手落位；手柄仍只改单个顶点（`adr/0018` 决定 5 的「选中即编辑」不变）。
 *   - **连续线收尾 / 取消**：点一下一个顶点、≥2 立刻成线；双击或浮动条「完成」收尾；
 *     浮动条「撤销上一点」退最后一个顶点；**双指点一下整条丢弃**（草稿也不留）。
 *     长按留给拖动，不抢作取消。
 *   - **端点圆点只在选中 / 绘制中**（`chart.setEditing`：主图层只给那一条点头）。
 *
 * 谁归谁（`docs/02` §7.6、`docs/03` §6.1）：
 *   - 本文件是**装填状态的唯一持有者**：`armed` 只有一份，右键层（`menu.js`）与工具轨都调
 *     `JJS.draw.arm(kind)`，落点由 `JJS.draw.feedPoint()` 收口 —— 两条驱动（手指 / 鼠标）
 *     喂同一台机器，不写第二套取点逻辑。
 *   - **落点 = 手指按下的那一点**（`adr/0021` 决定 1）：准星只把读数显示在落点上，不再把
 *     落点搬到指尖上方。拖拽类工具「按下即起点 → 拖动预览 → 松手固定」，一次手势成形。
 *   - 落笔的结果全在快照里（`chart.drawings` / `chart.undo_depth`），`chart.js` 只管画。
 *     票 10 起快照里的点是内核按**当前级别反查过下标**的（存的是日期，`adr/0021` 决定 4），
 *     所以这里照旧只用 `index`；`visible=false` 的那几条不画、也点不中。
 *   - **复盘只读**（票 10、`adr/0021` 决定 7）：`phase=reviewing` 时装填、拖动、选中、
 *     浮动条、右键层里那一整列画线入口全部不出现 —— 复盘就是复盘，不是偷偷改作业。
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
  var LINE_HIT = 14;          // 点线选中的容差（到线段的距离）
  var SNACK_MS = 4000;        // 误画兜底停留时长
  var MISFIRE_MS = 600;       // 「两点太近」之后多久内不把紧跟的双击当成「退出装填」
  /* 票 11：长按多久算「要整条拖动」（`spec` 决定 22）。必须**短于** `gesture.js` 的
     600ms 长按（那一拍弹右键层）：350ms 先到，拖动先接管，600ms 那一拍被吞掉。 */
  var LONG_LINE_MS = 350;
  var TAP_SLOP = 8;           // 按下后挪这么多就不算长按（与 `gesture.js` 的 TAP_MOVE 同口径）
  var PINCH_TAP_MS = 600;     // 双指按下到抬起在这以内、且两指都没挪 = 「双指点一下」
  /* 黄金分割的五档（与内核 `GOLDEN_RATIOS` 同一份口径）：预览要先把五档画出来，
     落笔后的 `levels` 由内核给 —— 界面只在**预览**这一处自己算，不改落笔数据。 */
  var GOLDEN = [0.236, 0.382, 0.5, 0.618, 1];

  /* 每种工具要几个点（与内核 `DRAW_POINT_COUNT` 同口径；polyline 是「至少 2」） */
  var NEED = { horizontal: 1, vertical: 1, segment: 2, ray: 2, trend: 2,
               channel: 3, rect: 2, golden: 2, polyline: 2 };
  var HINT = {
    horizontal: "按下拖动看放大镜，松手落水平线", vertical: "点一下或拖动落垂直线",
    segment: "拖动或依次点两个点画线段", ray: "拖动或点两个点画射线", trend: "拖动或点两个点画趋势线",
    channel: "点三个点画通道线", rect: "拖动或点两个对角画矩形",
    golden: "拖动或点高低两点画黄金分割", polyline: "点一下加一个顶点，双击结束"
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
  /* 票 11：手势。`down` 记着按在图表里的每根手指（双指要数得清）；
     `pressLine` 是「可能变成整条拖动」的按下；`lineDrag` 是已经接管的那一次拖动；
     `pinchWatch` 用来分「双指点一下（取消）」与「双指捏合（缩放）」。 */
  var down = {};           // pointerId → {x, y}
  var pressLine = null;    // {x, y, pointerId, row, timer}
  var lineDrag = null;     // {id, kind, points0, from, delta}
  var pinchWatch = null;   // {t0, ids, from:[{x,y}], moved, draft}
  var discardId = null;    // 双指取消时命令还在飞：等 `draw.add` 回执再删
  var lastUp = null;       // 图表里最近一次抬起 {x, y, t}：合成 click 打到浮动条时用它挡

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

  /* 复盘画线与局内同构（`adr/0028`）：training 与 reviewing 且处在实战屏时都开放画线；
     只有 idle / 已退出或尚未开局才收起工具轨。 */
  function readOnly() {
    var s = phase();
    return s !== "training" && s !== "reviewing";
  }

  function wrapBox() {
    var host = wrap();
    return host ? host.getBoundingClientRect() : null;
  }

  /* ── 工具轨 ─────────────────────────────────────────────────────────
     在实战屏的 training / reviewing + 触摸时出现；`body[data-rail="on"]` 把图表左边让出，不遮 K 线。 */

  function railShouldShow() {
    return touchOn() && !readOnly() && screenName() === "live";
  }

  function syncRail() {
    var rail = byId("draw.rail");
    var onLive = !readOnly() && screenName() === "live";
    var want = onLive && touchOn();
    if (rail && rail.hidden !== !want) rail.hidden = !want;
    if (want !== railOn) {
      railOn = want;
      document.body.dataset.rail = want ? "on" : "off";
    }
    syncDrawMenu();
    if (rail) {
      Array.prototype.forEach.call(rail.querySelectorAll("button[data-id]"), function (btn) {
        var id = btn.getAttribute("data-id");
        var on = !!armed && id === "draw.rail." + railKey(armed);
        var pressed = on ? "true" : "false";
        if (btn.getAttribute("aria-pressed") !== pressed) btn.setAttribute("aria-pressed", pressed);
        if (btn.classList.contains("on") !== on) btn.classList.toggle("on", on);
      });
    }
    if (!onLive && armed) disarm();
  }

  function railKey(kind) {
    if (kind === "polyline") return "polyline";
    if (kind === "segment") return "segment";
    if (kind === "horizontal") return "h";
    if (kind === "golden") return "golden";
    if (kind === "rect") return "rect";
    return "";
  }

  /* ── 装填 ─────────────────────────────────────────────────────────── */

  function arm(kind) {
    var tool = String(kind || "");
    if (!NEED[tool]) return;
    if (readOnly()) { disarm(); return; }
    if (armed === tool) { disarm(); return; }
    if (JJS.menu && JJS.menu.closeAll) JJS.menu.closeAll();
    armed = tool;
    points = [];
    press = null;
    live = null;
    draftId = null;
    selected = null;
    editing(null);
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
    discardId = null;
    editing(null);
    hideHint();
    hideCrosshair();
    paintOverlay();
    placeSelBar();          // 绘制中的那条浮动条跟着收起来（收尾 / 取消 / 换工具都要收）
    syncRail();
  }

  /** 告诉 `chart.js` 谁在被编辑（端点圆点只给它画，整条拖动时主图层让开）。 */
  function editing(id, hide) {
    if (JJS.chart && JJS.chart.setEditing) JJS.chart.setEditing(id, hide);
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
        placeSelBar();
        return true;
      }
      if (!draftId) {
        busy = true;
        send("draw.add", { kind: "polyline", points: points.slice(0, 2) }).then(function (res) {
          busy = false;
          if (res && res.ok) {
            draftId = lastDrawingId(res.snapshot || snap());
            /* 取消赶在回执前面（双指比这一发还快）：这条线不要了 —— 删掉、别把它晾在图上 */
            if (discardId) { discardId = null; discard(draftId); draftId = null; }
            else {
              points = points.slice(0, 2);
              editing(draftId);
              showHint("再点一下加下一个顶点，双击结束");
            }
          } else {
            points = [];
            toastErr(res, "连续线段没画上");
          }
          paintOverlay();
          placeSelBar();
          flush();
          return res;
        });
        return true;
      }
      busy = true;
      send("draw.vertex", { id: draftId, op: "add", point: point }).then(function (res) {
        busy = false;
        if (!armed) { paintOverlay(); return res; }        // 期间被取消了：这条线已经不在了
        if (!(res && res.ok)) { points.pop(); toastErr(res, "这个顶点没加上"); }
        paintOverlay();
        placeSelBar();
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

  /* ── 连续线段的收尾 / 退一点 / 取消（11 号票；`spec` 决定 21）────────────
     「装填中、已落点、未收尾」= `drafting()`。三个出口：
       完成（双击 / 浮动条）→ `finish()`，线留着；
       撤销上一点（浮动条）→ `undoVertex()`，退最后一个顶点；
       双指点一下 → `cancelDraft()`，**整条丢弃**（草稿也不留，`chart.drawings` 回到画之前）。 */

  /** 正在画一条还没收尾的线（≥1 个点，或内核里已经有那条草稿）。 */
  function drafting() {
    return !!armed && (points.length > 0 || draftId != null);
  }

  /** 删掉内核里的那条草稿（取消的落手处）。 */
  function discard(id) {
    if (id == null) return;
    send("draw.delete", { id: id }).then(function (res) {
      if (!(res && res.ok)) toastErr(res, "草稿没删掉");
      return res;
    });
  }

  /** 双指点一下：整条丢弃（`spec` 决定 21）。界面状态与内核那条草稿一起收掉。 */
  function cancelDraft() {
    if (!drafting()) return false;
    var id = draftId;
    var flying = busy && id == null;      // `draw.add` 还在飞：等回执再删（见 `applyPoint`）
    disarm();
    discardId = flying ? "pending" : null;
    if (id != null) discard(id);
    /* 走同一条兜底通道（「已画连续线段」那个条）：条上有「撤销」，取消错了还能一步撤回。
       **不留只有字的那种条** —— 触控命中 <48 的可见控件会撞平板契约（`tablet_contract`）。 */
    snack("已取消这一条", true);
    return true;
  }

  /** 浮动条「撤销上一点」：退掉最后一个顶点（`adr/0018` 决定 4 的顶点级撤销）。
      顶点在内核里（≥2 个点时线已经落笔），所以先撤内核那一笔再撤界面读数；
      退到只剩 1 个点 = 内核那条 `add` 也被撤掉，`draftId` 归空 —— 下一个点重新成一条线。 */
  function undoVertex() {
    if (!armed || !points.length) return false;
    if (points.length === 1) {
      points.pop();
      paintOverlay();
      placeSelBar();
      return true;
    }
    busy = true;
    send("draw.undo", {}).then(function (res) {
      busy = false;
      if (!armed) return res;
      if (!(res && res.ok)) { toastErr(res, "没退掉这个顶点"); return res; }
      points.pop();
      if (points.length < 2) { draftId = null; editing(null); }
      showHint(points.length ? "再点一下加下一个顶点，双击结束" : (HINT[armed] || ""));
      paintOverlay();
      placeSelBar();
      flush();
      return res;
    });
    return true;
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
    var at = best == null ? price : best.price;
    var bx = c.barX ? c.barX(index) : null;
    var by = c.yOf ? c.yOf(at) : null;
    return {
      index: index,
      price: round2(at),
      snapped: best != null,
      tag: best ? best.tag : "",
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
    snapCandidates(index).forEach(function (cand) {
      var y = c.yOf(cand.price);
      if (y == null) return;
      var d = Math.abs(y - clientY);
      if (d < bestD) { bestD = d; best = cand; }
    });
    return best;
  }

  function snapCandidates(index) {
    var bars = barsOf();
    var out = [];
    var bar = bars[index] || {};
    [{ k: "o", tag: "开" }, { k: "h", tag: "高" }, { k: "l", tag: "低" }, { k: "c", tag: "收" }]
      .forEach(function (item) {
        var v = Number(bar[item.k]);
        if (isFinite(v)) out.push({ price: v, tag: item.tag });
      });
    var from = Math.max(0, index - SWING_SPAN);
    var to = Math.min(bars.length - 1, index + SWING_SPAN);
    for (var j = from; j <= to; j++) {
      if (isSwing(bars, j, "h")) out.push({ price: Number(bars[j].h), tag: "摆高" });
      if (isSwing(bars, j, "l")) out.push({ price: Number(bars[j].l), tag: "摆低" });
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

  function showCrosshairHit(hit) {
    var el = byId("chart.crosshair");
    if (!el || !hit) { hideCrosshairEl(); return null; }
    var box = wrapBox();
    var geo = JJS.chart.geometry ? JJS.chart.geometry() : null;
    if (!box || !geo) return null;
    var lx = hit.x - box.left;
    var ly = hit.y - box.top;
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
      priceTag.textContent = JJS.priceText(hit.price);
      priceTag.style.right = "4px";
      var flipTop = ly <= top + 2;
      priceTag.dataset.flip = flipTop ? "1" : "0";
      priceTag.style.top = (flipTop ? ly + 3 : ly - 9) + "px";
    }
    if (idxTag) {
      var total = (JJS.chart.windowInfo ? JJS.chart.windowInfo().total : 0) || 0;
      idxTag.textContent = "T-" + Math.max(0, total - hit.index);
      idxTag.style.left = Math.max(geo.padL, Math.min(lx - 18, geo.w - geo.padR - 46)) + "px";
      idxTag.style.bottom = "2px";
    }
    paintOverlay(hit);
    return hit;
  }

  function crosshairAt(clientX, clientY) {
    var hit = snapPoint(clientX, clientY);
    if (!hit) { hideCrosshairEl(); return null; }
    if (!press) press = hit;
    live = hit;
    return showCrosshairHit(hit);
  }

  /** PC 鼠标悬停实时预览（只更新 `live` 与准星，不锁 `press`）。 */
  function hoverAt(clientX, clientY) {
    if (!armed || touchOn()) return null;
    var hit = snapPoint(clientX, clientY);
    if (!hit) { hideCrosshairEl(); return null; }
    live = hit;
    return showCrosshairHit(hit);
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

    /* 选中即编辑 + 实时拖动手柄预览（支持全部九种画线） */
    if (selected && !lineDrag) {
      var editRow = null;
      if (drag && selected.points && selected.points[drag.at]) {
        editRow = withGoldenLevels({
          id: selected.id,
          kind: selected.kind,
          points: selected.points.map(function (p, i) { return i === drag.at ? pt(drag.point) : pt(p); })
        });
        var em = JJS.chart.previewSvg ? JJS.chart.previewSvg(editRow) : "";
        if (em) {
          var eslot = svgEl("g", { "data-role": "draw-edit-preview" });
          eslot.innerHTML = em;
          svg.appendChild(eslot);
        }
      } else {
        var pts = (selected.points || []).map(function (p) { return toLocal(p.index, p.price); });
        if (pts.length >= 2 && pts.every(Boolean)) {
          var d = pts.map(function (p, i) { return (i ? "L" : "M") + p.x.toFixed(1) + " " + p.y.toFixed(1); }).join(" ");
          if (selected.kind === "polyline" || selected.kind === "segment") {
            svg.appendChild(svgEl("path", { d: d, fill: "none", "stroke-width": "2.6",
                                            stroke: "var(--accent)", "stroke-linecap": "round", "stroke-linejoin": "round" }));
          } else if (selected.kind === "rect" && pts.length >= 2) {
            var x0 = Math.min(pts[0].x, pts[1].x), y0 = Math.min(pts[0].y, pts[1].y);
            svg.appendChild(svgEl("rect", { x: x0, y: y0,
                                            width: Math.abs(pts[1].x - pts[0].x),
                                            height: Math.abs(pts[1].y - pts[0].y),
                                            fill: "none", "stroke-width": "2.4", stroke: "var(--accent)" }));
          } else {
            var selG = withGoldenLevels({ id: selected.id, kind: selected.kind, points: selected.points.map(pt) });
            var sMarkup = JJS.chart.previewSvg ? JJS.chart.previewSvg(selG) : "";
            if (sMarkup) {
              var sg = svgEl("g", { "data-role": "draw-sel-glow", opacity: ".85" });
              sg.innerHTML = sMarkup;
              svg.appendChild(sg);
            }
          }
        } else if (pts.length >= 1 && pts[0]) {
          var hGeo = JJS.chart && JJS.chart.geometry ? JJS.chart.geometry() : null;
          var xL = hGeo ? hGeo.padL : 10, xR = hGeo ? (hGeo.w - hGeo.padR) : (w - 62);
          if (selected.kind === "horizontal") {
            svg.appendChild(svgEl("line", { x1: xL, x2: xR, y1: pts[0].y, y2: pts[0].y,
                                            "stroke-width": "2.6", stroke: "var(--accent)" }));
          } else if (selected.kind === "vertical") {
            svg.appendChild(svgEl("line", { y1: hGeo ? hGeo.padT : 14, y2: hGeo ? (hGeo.padT + pricePaneH(hGeo)) : (h - 24),
                                            x1: pts[0].x, x2: pts[0].x,
                                            "stroke-width": "2.6", stroke: "var(--accent)" }));
          }
        }
      }
      /* 手柄：外光环（不挂 data-role=handle 免得改变手柄计数）+ Crisp 白心紫红边圆点 */
      (selected.points || []).forEach(function (p, at) {
        var loc = toLocal(p.index, p.price);
        if (!loc) return;
        var mine = drag && drag.at === at ? drag.point : p;
        var cur = toLocal(mine.index, mine.price) || loc;
        var active = drag && drag.at === at;
        svg.appendChild(svgEl("circle", { cx: cur.x, cy: cur.y, r: active ? 15 : 12,
                                          fill: "var(--accent)", "fill-opacity": active ? ".24" : ".12",
                                          "data-role": "handle-halo" }));
        svg.appendChild(svgEl("circle", { cx: cur.x, cy: cur.y, r: active ? 7.5 : 6.5,
                                          fill: "var(--panel)", stroke: "var(--accent)",
                                          "stroke-width": active ? "3" : "2.4",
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

    /* 整条拖动：那条线按「原坐标 + 位移」重画一遍（与落笔同一个 `drawingMarkup`），
       主图层那一条此时被 `chart.setEditing(id, true)` 让开 —— 手在哪、线就在哪。 */
    if (lineDrag) {
      var moving = draggedRow();
      var ghost = (moving && JJS.chart.previewSvg) ? JJS.chart.previewSvg(moving) : "";
      if (ghost) {
        var gslot = svgEl("g", { "data-role": "draw-drag" });
        gslot.innerHTML = ghost;
        svg.appendChild(gslot);
      }
    }

    /* 连续线段：已落的顶点画成圆点（「绘制中看得见端点」，`adr/0021` 决定 9）；
       指尖还在图上时再连一条「上一顶点 → 指尖」的橡皮筋（点一下一个顶点）。 */
    if (armed === "polyline" && points.length) {
      points.forEach(function (p) {
        var loc = toLocal(p.index, p.price);
        if (loc) svg.appendChild(svgEl("circle", { cx: loc.x, cy: loc.y, r: 3.5, fill: "var(--accent)" }));
      });
      if (hit) {
        var lastPt = points[points.length - 1];
        var fromPt = toLocal(lastPt.index, lastPt.price);
        var host = wrapBox();
        if (fromPt && host) {
          svg.appendChild(svgEl("line", {
            x1: fromPt.x, y1: fromPt.y, x2: hit.x - host.left, y2: hit.y - host.top,
            stroke: "var(--accent)", "stroke-width": "1.2", "stroke-dasharray": "4 4"
          }));
        }
      }
    }
    /* 指尖微距放大镜（触摸拖点 / 手柄微调 / 横竖线整条精调期间，在顶角放大显示局部 K 线） */
    if (hit && touchOn() && (press || drag || (lineDrag && (lineDrag.kind === "horizontal" || lineDrag.kind === "vertical")))) renderLoupe(svg, hit, box);
  }

  function renderLoupe(svg, hit, box) {
    var geo = JJS.chart && JJS.chart.geometry ? JJS.chart.geometry() : null;
    var bars = barsOf();
    if (!geo || !bars.length || geo.innerW < 240) return;
    var lw = 118, lh = 82, margin = 8, plotH = 58;
    var lx = hit.x - box.left;
    var x0 = (lx < box.width * 0.54)
      ? Math.max(geo.padL + margin, geo.w - geo.padR - lw - margin)
      : (geo.padL + margin);
    var y0 = geo.padT + margin;
    var a = Math.max(0, hit.index - 4), b = Math.min(bars.length - 1, hit.index + 4);
    var lHi = hit.price, lLo = hit.price;
    for (var i = a; i <= b; i++) {
      if (isFinite(Number(bars[i].h))) lHi = Math.max(lHi, Number(bars[i].h));
      if (isFinite(Number(bars[i].l))) lLo = Math.min(lLo, Number(bars[i].l));
    }
    if (!(lHi > lLo)) { lHi += 0.2; lLo -= 0.2; }
    var lPad = (lHi - lLo) * 0.14;
    lHi += lPad; lLo -= lPad;
    var count = b - a + 1;
    var stepX = (lw - 12) / Math.max(1, count);
    var yL = function (v) { return y0 + 3 + (plotH - 6) * (1 - (v - lLo) / (lHi - lLo)); };
    var xL = function (idx) { return x0 + 6 + stepX * (idx - a) + stepX / 2; };

    var grp = svgEl("g", { "data-role": "loupe" });
    grp.appendChild(svgEl("rect", {
      x: x0, y: y0, width: lw, height: lh, rx: 10,
      fill: "var(--panel)", stroke: hit.snapped ? "var(--accent)" : "var(--line)",
      "stroke-width": hit.snapped ? "1.6" : "1.2"
    }));
    grp.appendChild(svgEl("rect", {
      x: xL(hit.index) - stepX / 2, y: y0 + 3, width: stepX, height: plotH - 6,
      fill: "var(--accent)", "fill-opacity": ".08"
    }));
    for (var k = a; k <= b; k++) {
      var bar = bars[k];
      var bx = xL(k);
      var col = Number(bar.c) >= Number(bar.o) ? "var(--up)" : "var(--down)";
      var yt = yL(Math.max(Number(bar.o), Number(bar.c)));
      var yb = yL(Math.min(Number(bar.o), Number(bar.c)));
      grp.appendChild(svgEl("line", { x1: bx.toFixed(1), x2: bx.toFixed(1),
                                      y1: yL(Number(bar.h)).toFixed(1), y2: yL(Number(bar.l)).toFixed(1),
                                      stroke: col, "stroke-width": "1.2" }));
      grp.appendChild(svgEl("rect", { x: (bx - Math.max(2, stepX * 0.34)).toFixed(1),
                                      y: yt.toFixed(1),
                                      width: Math.max(4, stepX * 0.68).toFixed(1),
                                      height: Math.max(1.5, yb - yt).toFixed(1),
                                      fill: col, rx: "0.8" }));
    }
    var tx = xL(hit.index), ty = yL(hit.price);
    grp.appendChild(svgEl("line", { x1: x0 + 3, x2: x0 + lw - 3, y1: ty.toFixed(1), y2: ty.toFixed(1),
                                    stroke: "var(--accent)", "stroke-width": "0.9", "stroke-dasharray": "3 3" }));
    grp.appendChild(svgEl("line", { x1: tx.toFixed(1), x2: tx.toFixed(1), y1: y0 + 3, y2: y0 + plotH - 2,
                                    stroke: "var(--accent)", "stroke-width": "0.9", "stroke-dasharray": "3 3" }));
    grp.appendChild(svgEl("circle", { cx: tx.toFixed(1), cy: ty.toFixed(1), r: hit.snapped ? "3.8" : "3.2",
                                      fill: hit.snapped ? "var(--accent)" : "var(--panel)",
                                      stroke: "var(--accent)", "stroke-width": "1.8" }));
    grp.appendChild(svgEl("rect", { x: x0 + 2, y: y0 + plotH, width: lw - 4, height: lh - plotH - 2, rx: 7,
                                    fill: "var(--accent)", "fill-opacity": hit.snapped ? ".14" : ".06" }));
    var lbl = svgEl("text", { x: x0 + lw / 2, y: y0 + lh - 6, "text-anchor": "middle",
                              "font-size": "10.5", "font-weight": "700",
                              "font-family": "Bahnschrift,Microsoft YaHei UI,sans-serif",
                              fill: hit.snapped ? "var(--accent)" : "var(--fg)" });
    lbl.textContent = (hit.snapped && hit.tag ? hit.tag + " · " : "") + JJS.priceText(hit.price);
    grp.appendChild(lbl);
    svg.appendChild(grp);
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
    return withGoldenLevels({ kind: armed, points: seq });
  }

  function withGoldenLevels(row) {
    if (row && row.kind === "golden" && row.points && row.points.length >= 2) {
      var p0 = Number(row.points[0].price), p1 = Number(row.points[1].price);
      row.levels = GOLDEN.map(function (ratio) {
        return { ratio: ratio, price: round2(p0 + (p1 - p0) * ratio) };
      });
    }
    return row;
  }

  function pt(p) { return { index: Number(p.index), price: Number(p.price) }; }

  /* ── 选中即编辑（adr/0018 决定 5）────────────────────────────────── */

  function drawingsOf() {
    var list = chartOf().drawings || [];
    var period = chartOf().period;
    return list.filter(function (row) {
      /* 日期不在当前图上（内核 `visible=false`）：不画、也点不中（`adr/0021` 决定 4） */
      if (row.visible === false) return false;
      return !row.period || !period || String(row.period) === String(period);
    });
  }

  function selectedRow() {
    if (!selected) return null;
    var list = drawingsOf();
    for (var i = 0; i < list.length; i++) if (list[i].id === selected.id) return list[i];
    return null;
  }

  /** 点到某条线上了吗（点到线段的距离 ≤ 容差：`tol` 可按点选/长按区分）。 */
  function hitDrawing(clientX, clientY, tol) {
    var box = wrapBox();
    if (!box) return null;
    var x = clientX - box.left, y = clientY - box.top;
    var best = null, bestD = tol == null ? LINE_HIT : tol;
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
          var gLeft = Math.min(pts[0].x, pts[1].x);
          var gRight = Math.max(gLeft + 24, Math.max(pts[0].x, pts[1].x));
          segs.push([{ x: gLeft, y: pts[0].y }, { x: gRight, y: pts[0].y }]);
          var lv = (row.levels || []).map(function (l) { return toLocal(row.points[0].index, l.price); });
          if (pts.length >= 2) lv.forEach(function (p) {
            if (p) segs.push([{ x: gLeft, y: p.y }, { x: gRight, y: p.y }]);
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
    /* 端点圆点只给选中的那条线画（`adr/0021` 决定 9）；整条拖动时主图层让开（见 `lineDrag`） */
    editing(selected ? selected.id : null, !!lineDrag);
    paintOverlay();
    placeSelBar();
  }

  function clearSelection() {
    selected = null;
    drag = null;
    editing(armed === "polyline" ? draftId : null);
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

  /** 浮动条跟着谁走：选中的那条线；没有选中时跟着**正在画的那条连续线**的顶点
      （`spec` 决定 21：装填中要有「撤销上一点 / 完成 / 删除」）。整条拖动中不出现 ——
      它会挡住手指往下拖的那条线。 */
  function barPoints() {
    if (lineDrag) return [];
    if (selected) return selected.points || [];
    if (armed === "polyline") return points;
    return [];
  }

  /** 绘制中的浮动条：**钉在离「最后一个顶点」最远的那个角**。
      为什么不是「离线最近」（选中态那条配方）：画连续线时手指还在图上，条离顶点 24px
      就必然被下一次点击 / 下一个落点踩到 —— 实测第一下之后条出现在第 1 个顶点上方
      （y-24-58），第二下落在它上方 27px，那一下直接打在「完成」上，线没画成还把工具收了。
      四角离笔画至少半个屏；画着的时候它本来就是个工具条，贴着线没有好处。 */
  function draftBarSlot(last, size, W, H) {
    var x = last ? last.x : W / 2, y = last ? last.y : H / 2;
    var corners = [
      { dock: "corner-tl", x: BAR_EDGE, y: BAR_EDGE },
      { dock: "corner-tr", x: W - size.w - BAR_EDGE, y: BAR_EDGE },
      { dock: "corner-bl", x: BAR_EDGE, y: H - size.h - BAR_EDGE },
      { dock: "corner-br", x: W - size.w - BAR_EDGE, y: H - size.h - BAR_EDGE }
    ];
    var best = corners[0], bestD = -1;
    corners.forEach(function (s) {
      var cx = s.x + size.w / 2, cy = s.y + size.h / 2;
      var d = (cx - x) * (cx - x) + (cy - y) * (cy - y);
      if (d > bestD) { bestD = d; best = s; }
    });
    return { dock: best.dock, x: Math.round(best.x), y: Math.round(best.y) };
  }

  function placeSelBar() {
    var bar = byId("draw.sel.bar");
    var box = wrapBox();
    if (!bar) return;
    if (readOnly()) { bar.hidden = true; return; }
    var anchor = barPoints();
    if (!anchor.length || !box) { bar.hidden = true; return; }
    var pts = anchor.map(function (p) { return toLocal(p.index, p.price); }).filter(Boolean);
    if (!pts.length) { bar.hidden = true; return; }
    bar.hidden = false;
    /* 同一个键在两种态下意思不同：选中一条线时是「撤销上一步」，画着的时候是「撤销上一点」 */
    var undo = byId("draw.sel.undo");
    if (undo) undo.textContent = selected ? "撤销" : "撤销上一点";
    /* 尺寸按**量出来的**走：三个键最小 96 宽、padding 4、border 1 —— 写死 310/58 会和样式脱钩
       （文案换成「撤销上一点」之后更宽，所以量尺寸必须在换字之后） */
    var size = { w: bar.offsetWidth || 310, h: bar.offsetHeight || 58 };
    var slot = selected
      ? bestBarSlot(pts, size, box.width, box.height)
      : draftBarSlot(pts[pts.length - 1], size, box.width, box.height);
    bar.style.left = Math.round(slot.x) + "px";
    bar.style.top = slot.y + "px";
    bar.dataset.dock = slot.dock;
  }

  /** 单指轻点（非装填）：选中线 / 取消选中 / 交给别的层（标记气泡）。 */
  function tapAt(clientX, clientY) {
    if (armed || readOnly()) return false;
    var row = hitDrawing(clientX, clientY, touchOn() ? 20 : LINE_HIT);
    if (row) { select(row); return true; }
    if (selected) { clearSelection(); return true; }
    return false;
  }

  function beginHandle(at, clientX, clientY) {
    var row = selectedRow();
    if (!row || at < 0) return false;
    drag = { at: at, point: { index: row.points[at].index, price: row.points[at].price } };
    editing(row.id, true);
    moveHandle(clientX, clientY);
    return true;
  }

  function moveHandle(clientX, clientY) {
    if (!drag) return;
    var hit = snapPoint(clientX, clientY);
    if (!hit) return;
    drag.point = { index: hit.index, price: hit.price };
    showCrosshairHit(hit);
  }

  function endHandle() {
    hideCrosshairEl();
    if (!drag || !selected) { drag = null; editing(selected ? selected.id : null, false); return; }
    var row = selectedRow();
    var at = drag.at, point = drag.point;
    drag = null;
    if (!row) { editing(null); paintOverlay(); return; }
    var same = Number(row.points[at].index) === point.index && Number(row.points[at].price) === point.price;
    if (same) { editing(row.id, false); paintOverlay(); placeSelBar(); return; }
    if (selected.points[at]) selected.points[at] = { index: point.index, price: point.price };
    if (row.kind === "polyline") {
      editing(row.id, false);
      busy = true;
      send("draw.vertex", { id: selected.id, op: "move", at: at, point: point }).then(function (res) {
        busy = false;
        if (!(res && res.ok)) toastErr(res, "顶点没改上");
        paintOverlay();
        placeSelBar();
        return res;
      });
      return;
    }
    /* 非 polyline（线段/黄金分割/矩形/趋势线/射线/通道/水平/垂直）：
       内核 `draw.vertex` 只认折线，所以这里走 delete + add，同时保持当前条选中不跳闪！ */
    var nextPoints = row.points.map(function (p, i) { return i === at ? point : pt(p); });
    busy = true;
    send("draw.delete", { id: row.id }).then(function (res) {
      if (!(res && res.ok)) {
        busy = false;
        editing(row.id, false);
        toastErr(res, "端点没改上");
        paintOverlay();
        placeSelBar();
        return res;
      }
      editing(null);
      return send("draw.add", { kind: row.kind, points: nextPoints }).then(function (res2) {
        busy = false;
        if (res2 && res2.ok) {
          var newId = lastDrawingId(res2.snapshot || snap());
          select({ id: newId, kind: row.kind, points: nextPoints });
        } else {
          toastErr(res2, "端点没改上");
          send("draw.add", { kind: row.kind, points: row.points.map(pt) });
        }
        paintOverlay();
        placeSelBar();
        return res2;
      });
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

  /* ── 长按整条拖动（11 号票；`spec` 决定 22）─────────────────────────────
     长按 350ms 命中任意一条线 → 选中并进入整条拖动：横线只能上下、竖线只能左右、
     两点线与多段线整体平移（**每个顶点同一个位移**，不吸附到某根 K 线的价位 ——
     吸附会让各顶点的差值不一致，线就被拉变形了）。松手写进内核。

     两次「抢同一串手势」的处理（这是这段代码唯一的难点）：
       1. **move 要拦**：`gesture.js` 在 `pending` 里看位移就转 `pan`，不拦的话拖线的同时
          图表也在平移。拦在 **document 捕获**上（宿主上的监听是同节点的冒泡，拦不住）。
       2. **up/cancel 不拦**：`gesture.js` 的 `onUp` 会收掉它 600ms 的长按计时器 ——
          拦了它，右键层会在松手之后自己弹出来（实测：`drawings_touch` 拖动结束弹菜单）。
       3. **600ms 那一拍不弹菜单**：拖动一般超过 600ms，`gesture.js` 的长按到点会叫
          `menu.openChart` —— 拖动期间把它吞掉（`muteMenuDuringDrag`）。
     内核没有「整条平移」命令（本票不动内核），所以落位是 `draw.delete` + `draw.add`：
     代价是撤销走两步，收益是八种线共用一条路径、id 与周期都由内核重新给。 */

  function insideChart(ev) {
    var box = wrapBox();
    if (!box) return false;
    var x = Number(ev.clientX), y = Number(ev.clientY);
    return x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;
  }

  function round4(v) { return Math.round(Number(v) * 10000) / 10000; }

  /** 把客户端 y 钳进主图价格轴（与 `snapPoint` 同一套钳位；越界时取不到价）。 */
  function clampPaneY(clientY) {
    var box = wrapBox();
    var geo = JJS.chart && JJS.chart.geometry ? JJS.chart.geometry() : null;
    if (!box || !geo) return null;
    var top = box.top + geo.padT + 1;
    var bot = box.top + geo.padT + pricePaneH(geo) - 1;
    return Math.min(Math.max(Number(clientY), top), bot);
  }

  /** 手指从按下点挪到现在 = 整条线该挪多少（下标取整到根，价位用同一份价格轴反算）。 */
  function lineDelta(dragState, x, y) {
    var c = JJS.chart;
    var geo = c && c.geometry ? c.geometry() : null;
    if (!geo || !(geo.step > 0)) return dragState.delta;
    var idx = dragState.points0.map(function (p) { return Number(p.index); });
    var pr = dragState.points0.map(function (p) { return Number(p.price); });
    var dIndex = Math.round((Number(x) - dragState.from.x) / geo.step);
    var y0 = clampPaneY(dragState.from.y), y1 = clampPaneY(y);
    var p0 = y0 == null ? null : c.priceAt(y0);
    var p1 = y1 == null ? null : c.priceAt(y1);
    if (p0 == null || p1 == null) return dragState.delta;
    var dPrice = p1 - p0;
    /* 整条线不许被拖出可见窗口：任何一个顶点出了窗口，`chart.js` 就整条不画（画半条更糟），
       看上去像「拖没了」。钳的是**位移**而不是单个顶点 —— 钳顶点会让差值不一致。 */
    var lo = geo.from, hi = geo.from + Math.max(0, geo.n - 1);
    var minDI = lo - Math.min.apply(null, idx), maxDI = hi - Math.max.apply(null, idx);
    if (minDI <= maxDI) {
      dIndex = Math.max(minDI, Math.min(maxDI, dIndex));
    } else {
      var totalBars = (c.windowInfo ? c.windowInfo().total : 0) || (hi + 1);
      dIndex = Math.max(-Math.min.apply(null, idx),
                        Math.min(Math.max(0, totalBars - 1) - Math.max.apply(null, idx), dIndex));
    }
    var minDP = geo.minP - Math.min.apply(null, pr), maxDP = geo.maxP - Math.max.apply(null, pr);
    if (minDP <= maxDP) dPrice = Math.max(minDP, Math.min(maxDP, dPrice));
    return { index: dIndex, price: dPrice };
  }

  /** 这条线实际会挪多少：**横线只认价位（上下）、竖线只认下标（左右）**，
      其余六种两轴都动（`spec` 决定 22 的「横线上下、竖线左右、两点线与多段线整体平移」）。
      横线的下标、竖线的价位在渲染里根本用不上：一起挪只会让「拖回来」不回到原值。 */
  function lineShift(dragState) {
    var d = dragState.delta || { index: 0, price: 0 };
    return { index: dragState.kind === "horizontal" ? 0 : d.index,
             price: dragState.kind === "vertical" ? 0 : d.price };
  }

  /** 拖动中的那条线（原坐标 + 位移）—— 覆盖层与落笔都用它。 */
  function draggedRow(state) {
    var dragState = state || lineDrag;
    if (!dragState) return null;
    var d = lineShift(dragState);
    return withGoldenLevels({
      id: dragState.id, kind: dragState.kind,
      period: chartOf().period,
      points: dragState.points0.map(function (p) {
        return { index: Math.round(Number(p.index) + d.index),
                 price: round4(Number(p.price) + d.price) };
      })
    });
  }

  function lineDragHit(x, y, moved) {
    if (!moved || (moved.kind !== "horizontal" && moved.kind !== "vertical")) return null;
    var c = JJS.chart;
    var p = moved.points && moved.points[0];
    if (!c || !p) return null;
    var idx = moved.kind === "vertical" ? Number(p.index) : (c.indexAt ? c.indexAt(x) : Number(p.index));
    if (idx == null || !isFinite(idx)) return null;
    var bx = c.barX ? c.barX(idx) : null;
    var by = c.yOf ? c.yOf(p.price) : null;
    return { index: idx, price: round2(p.price), snapped: false, tag: "", edge: false,
             x: bx == null ? Number(x) : bx, y: by == null ? Number(y) : by };
  }

  function beginLineDrag(row, x, y) {
    var pts = (row.points || []).map(pt);
    if (!pts.length) return;
    lineDrag = { id: row.id, kind: row.kind, points0: pts,
                 from: { x: Number(x), y: Number(y) }, delta: { index: 0, price: 0 } };
    select(row);                 // 长按也等于选中：加粗、手柄、浮动条一起到位
    editing(row.id, true);       // 主图层这一条让开（覆盖层画「跟手的那一份」）
    paintOverlay();
    placeSelBar();
  }

  function moveLineDrag(x, y) {
    if (!lineDrag) return;
    if (Math.abs(Number(x) - lineDrag.from.x) > TAP_SLOP || Math.abs(Number(y) - lineDrag.from.y) > TAP_SLOP) {
      lineDrag.moved = true;
    }
    lineDrag.delta = lineDelta(lineDrag, x, y);
    var hit = lineDragHit(x, y, draggedRow());
    if (hit) showCrosshairHit(hit);
    else paintOverlay();
  }

  /** 松手落位：差值全 0 就只当「选中」，不发命令。 */
  function endLineDrag() {
    hideCrosshairEl();
    if (!lineDrag) return;
    var dragState = lineDrag;
    lineDrag = null;
    var moved = draggedRow(dragState);
    var d = lineShift(dragState);
    if (!d.index && Math.abs(d.price) < 1e-9) { afterLineDrag(); return; }
    /* 界面先跟到新位置（覆盖层的加粗那一份），主图层由 `setEditing` 让开：
       两次命令之间不会闪回原位 */
    selected = { id: dragState.id, kind: dragState.kind, points: moved.points.map(pt) };
    paintOverlay();
    busy = true;
    send("draw.delete", { id: dragState.id }).then(function (res) {
      if (!(res && res.ok)) {
        busy = false;
        toastErr(res, "这条线没拖动");
        afterLineDrag();
        return res;
      }
      editing(null);
      return send("draw.add", { kind: dragState.kind, points: moved.points }).then(function (res2) {
        busy = false;
        if (res2 && res2.ok) {
          var id = lastDrawingId(res2.snapshot || snap());
          select({ id: id, kind: dragState.kind, points: moved.points });
        } else {
          toastErr(res2, "这条线没拖动");
          /* 删掉了却没加回来：把原样的那条补回去（宁可回到原位，也不能把用户的线弄丢） */
          send("draw.add", { kind: dragState.kind, points: dragState.points0 })
            .then(function () { afterLineDrag(); });
          return res2;
        }
        afterLineDrag();
        return res2;
      });
    });
  }

  /** 拖动收尾后的统一收口：主图层恢复、选中态与快照对齐、条重新挑位置。 */
  function afterLineDrag() {
    editing(null);
    var row = selectedRow();
    if (row) select(row);
    else if (selected) { selected = null; }        // 那条线已经不在了（删掉 / 换周期）
    paintOverlay();
    placeSelBar();
  }

  /** 拖动被系统取消（`pointercancel`）：不写内核，线回到原位。 */
  function abortLineDrag() {
    hideCrosshairEl();
    if (!lineDrag) return;
    lineDrag = null;
    afterLineDrag();
  }

  /* ── 手势接管（document 捕获；只认触摸，PC 走右键层那一条）────────────── */

  function markPinchMoved() {
    if (!pinchWatch) return;
    for (var i = 0; i < pinchWatch.ids.length; i++) {
      var seen = down[pinchWatch.ids[i]];
      var start = pinchWatch.from[i];
      if (!seen || !start) continue;
      if (Math.abs(seen.x - start.x) > TAP_SLOP || Math.abs(seen.y - start.y) > TAP_SLOP) {
        pinchWatch.moved = true;
        return;
      }
    }
  }

  function onSecondFinger() {
    /* 第二根手指落下：一次「长按拖动」到这儿就结束了（别再等它松手） */
    if (pressLine) { clearTimeout(pressLine.timer); pressLine = null; }
    if (lineDrag) endLineDrag();
    var ids = Object.keys(down).slice(0, 2);
    pinchWatch = {
      t0: Date.now(), ids: ids, moved: false,
      from: ids.map(function (id) { return { x: down[id].x, y: down[id].y }; }),
      draft: drafting()
    };
  }

  function resolvePinchWatch() {
    var watch = pinchWatch;
    pinchWatch = null;
    if (!watch || watch.moved) return;                     // 挪过 = 捏合 / 双指平移，照常缩放
    if (Date.now() - watch.t0 > PINCH_TAP_MS) return;      // 按太久：不是「点一下」
    if (!watch.draft) return;                              // 还没落点：装填期双指仍是平移 / 缩放
    cancelDraft();
  }

  function onPressDown(ev) {
    if (!touchOn() || !insideChart(ev)) return;
    /* 落在按钮上的按下不归手势层（浮动条 / 工具轨要原生 click） */
    if (ev.target && ev.target.closest && ev.target.closest("button")) return;
    if (readOnly()) {
      down[ev.pointerId] = { x: Number(ev.clientX), y: Number(ev.clientY) };
      return;
    }
    down[ev.pointerId] = { x: Number(ev.clientX), y: Number(ev.clientY) };
    if (Object.keys(down).length >= 2) { onSecondFinger(); return; }
    if (String(ev.pointerType || "") === "mouse") return;  // 鼠标那条路：点线选中 + 右键层
    if (armed || lineDrag) return;                         // 装填 / 正在拖：不归这里
    if (hitHandle(ev.clientX, ev.clientY) >= 0) return;     // 手柄拖动归 `gesture.js`（改单个顶点）
    var wideRow = selected ? hitDrawing(ev.clientX, ev.clientY, touchOn() ? 20 : LINE_HIT) : null;
    var row = (wideRow && String(wideRow.id) === String(selected.id))
      ? wideRow
      : hitDrawing(ev.clientX, ev.clientY, touchOn() ? 10 : LINE_HIT);
    if (!row) return;                                      // 空白处：平移 / 长按出菜单 / 轻点
    var x = Number(ev.clientX), y = Number(ev.clientY);
    var at = { x: x, y: y, pointerId: ev.pointerId, row: row,
               immediate: !!(selected && String(row.id) === String(selected.id)), timer: 0 };
    at.timer = setTimeout(function () {
      if (!pressLine || pressLine.pointerId !== at.pointerId) return;
      pressLine = null;
      beginLineDrag(at.row, at.x, at.y);
    }, LONG_LINE_MS);
    pressLine = at;
  }

  function onPointerMoveCapture(ev) {
    if (!touchOn()) return;
    var seen = down[ev.pointerId];
    if (seen) { seen.x = Number(ev.clientX); seen.y = Number(ev.clientY); }
    if (pinchWatch) markPinchMoved();
    if (lineDrag) {
      if (ev.stopPropagation) ev.stopPropagation();        // 图表别跟着一起平移
      moveLineDrag(Number(ev.clientX), Number(ev.clientY));
      return;
    }
    if (pressLine) {
      if (Math.abs(Number(ev.clientX) - pressLine.x) > TAP_SLOP
          || Math.abs(Number(ev.clientY) - pressLine.y) > TAP_SLOP) {
        clearTimeout(pressLine.timer);
        if (pressLine.immediate) {
          var dragItem = pressLine;
          pressLine = null;
          if (JJS.gesture && JJS.gesture.claimLineDrag) JJS.gesture.claimLineDrag();
          if (ev.stopPropagation) ev.stopPropagation();
          beginLineDrag(dragItem.row, dragItem.x, dragItem.y);
          moveLineDrag(Number(ev.clientX), Number(ev.clientY));
          return;
        }
        pressLine = null;                                  // 拖开未选中的线 = 平移图表
      }
    }
  }

  function onPointerUpCapture(ev) {
    if (!touchOn()) return;
    var mine = false;
    if (down[ev.pointerId]) delete down[ev.pointerId];
    if (pressLine && pressLine.pointerId === ev.pointerId) {
      clearTimeout(pressLine.timer);
      pressLine = null;                                    // 轻点：交给 `gesture.js` 的 `tapAt`
      mine = true;                                         // 这一下是「点/长按线」，合成 click 由我们挡
    }
    if (lineDrag) { endLineDrag(); mine = true; }
    if (pinchWatch) {
      markPinchMoved();
      if (Object.keys(down).length < 2) {
        if (!pinchWatch.moved) mine = true;                // 双指点一下：取消那一下不许再变成 click
        resolvePinchWatch();
      }
    }
    /* 只有「我们自己吃掉的按下」才记位置：按钮上的抬起也记的话，浮动条自己的 click
       会被下一条 `swallowedByMe` 挡掉（点「删除」没反应）。 */
    if (mine) lastUp = { x: Number(ev.clientX), y: Number(ev.clientY), t: Date.now() };
  }

  function onPointerCancelCapture(ev) {
    if (down[ev.pointerId]) delete down[ev.pointerId];
    if (pressLine) { clearTimeout(pressLine.timer); pressLine = null; }
    if (lineDrag) abortLineDrag();
    if (pinchWatch && Object.keys(down).length < 2) { pinchWatch = null; }
  }

  /** 长按落在线上并真拖起来了：吞掉右键层 / 标记理由；一直按着没挪满 600ms 仍正常出菜单。 */
  function muteMenuDuringDrag() {
    var menu = JJS.menu;
    if (!menu || menu.__jjsDrawMute) return;
    ["openChart", "openNote"].forEach(function (name) {
      var orig = menu[name];
      if (typeof orig !== "function") return;
      menu[name] = function () {
        if (lineDrag) {
          var shift = lineShift(lineDrag);
          if (shift.index || Math.abs(shift.price) >= 1e-9 || lineDrag.moved) return null;
          abortLineDrag();
        }
        return orig.apply(menu, arguments);
      };
    });
    menu.__jjsDrawMute = true;
  }

  /** 自己吃掉的那一下触摸也会补一个合成 click：落在同一个点上、350ms 内的先忽略
      （浮动条就在手指旁边弹出来，不挡这一下就会打到「删除」上 —— `gesture.js` 的
      `swallow` 是同一件事，两套驱动各记各的）。 */
  function swallowedByMe(ev) {
    if (!lastUp) return false;
    var within = Date.now() - lastUp.t < 350;
    var dx = Math.abs(Number(ev.clientX) - lastUp.x);
    var dy = Math.abs(Number(ev.clientY) - lastUp.y);
    return within && dx <= 8 && dy <= 8;
  }

  function installPointerEdits() {
    var host = wrap();
    if (!host || host.__jjsDrawPointer) return;
    host.__jjsDrawPointer = true;
    /* 捕获阶段挂在 document 上：宿主自己的监听是冒泡，同节点的冒泡拦不住
       （见本节开头的三条）。只认图表范围内的按下。 */
    document.addEventListener("pointerdown", onPressDown, true);
    document.addEventListener("pointermove", onPointerMoveCapture, true);
    document.addEventListener("pointerup", onPointerUpCapture, true);
    document.addEventListener("pointercancel", onPointerCancelCapture, true);
    muteMenuDuringDrag();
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
      if (swallowedByMe(ev)) return;      // 票 11：整条拖动 / 双指取消吃掉的那一下
      fn();
    });
  }

  function install() {
    on("draw.rail.polyline", function () { arm("polyline"); });
    on("draw.rail.segment", function () { arm("segment"); });
    on("draw.rail.h", function () { arm("horizontal"); });
    on("draw.rail.golden", function () { arm("golden"); });
    on("draw.rail.rect", function () { arm("rect"); });
    on("draw.rail.more", function () {
      var menuEl = byId("chart.menu");
      if (menuEl && !menuEl.hidden && JJS.menu && JJS.menu.closeChart) {
        JJS.menu.closeChart();
        return;
      }
      disarm();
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
    /* 浮动条三个键在两种态下各有用处（`spec` 决定 21）：选中一条线时是「撤销 / 完成 / 删除」，
       正在画连续线时是「撤销上一点 / 完成 / 删除这一条」。 */
    on("draw.sel.delete", function () {
      if (selected) { deleteSelected(); return; }
      if (drafting()) cancelDraft();
    });
    on("draw.sel.undo", function () {
      if (selected) {
        send("draw.undo", {}).then(function (res) {
          if (!(res && res.ok)) toastErr(res, "没有可撤销的画线操作");
          return res;
        });
        return;
      }
      undoVertex();
    });
    on("draw.sel.done", function () {
      if (selected) { finish(); clearSelection(); return; }
      finish();
    });
    /* 提示条上的「取消」：退出装填（`mark.hint.cancel` 与右键层共用） */
    on("mark.hint.cancel", function () { if (armed) { disarm(); } });
    installPointerEdits();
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
    syncDrawMenu();
    markLegend();            // 日期不在图上的那几条，在图例计数后面说一句（决定 4）
    /* 选中的那条线被删/被撤/换周期之后就不再存在：收起浮动条，别留一个指向空气的选中 */
    if (selected && !selectedRow()) { selected = null; drag = null; editing(draftId); placeSelBar(); }
    paintOverlay();
    placeSelBar();
  }

  /** 按当前阶段显示/隐藏画线菜单列（`adr/0028`：training 与 reviewing 均开放画线）。 */
  function syncDrawMenu() {
    var first = byId("menu.draw.horizontal");
    var col = first && first.closest ? first.closest(".ctx-col") : null;
    if (!col) return;
    var hide = readOnly();
    if (col.hidden !== hide) col.hidden = hide;
    var want = hide ? "none" : "";
    if (col.style.display !== want) col.style.display = want;
  }

  /* 图例计数里标出「日期不在图上」的条数（`adr/0021` 决定 4）。
     图例的那一句由 `menu.js` 的 `renderLegend` 写（它算 `chart.drawings.length`）；
     本文件在它之后跑（`afterRender` 的链尾），所以在它那句后面补一段。补之前先把自己
     上一帧补的那段剥掉 —— 两帧文字一样时快照短路，别让后缀越叠越长。 */
  var LEGEND_SPLIT = "｜";

  function markLegend() {
    var el = document.querySelector('[data-test="chart.drawings"]');
    if (!el) return;
    var base = String(el.textContent || "");
    var at = base.indexOf(LEGEND_SPLIT);
    if (at >= 0) base = base.slice(0, at);
    var missing = Number(chartOf().drawings_missing || 0);
    var want = !base ? base : (missing ? base + LEGEND_SPLIT + missing + " 条日期不在图上" : base);
    if (el.textContent !== want) el.textContent = want;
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
    hoverAt: hoverAt,
    hideCrosshair: hideCrosshair,
    commitAt: commitAt,
    tapAt: tapAt,
    hitHandle: hitHandle,
    beginHandle: beginHandle,
    moveHandle: moveHandle,
    endHandle: endHandle,
    clearSelection: clearSelection,
    selection: function () { return selected ? { id: selected.id, kind: selected.kind } : null; },
    /* 票 11：装填中那条草稿的读数（门与旅程读「取消之后草稿也不留」） */
    draft: function () {
      return { armed: armed, drafting: drafting(), id: draftId,
               points: points.length, dragging: !!lineDrag };
    },
    snack: snack,
    hideSnack: hideSnack,
    syncRail: syncRail,
    /* 票 10：复盘只读的当前值（门与旅程读「复盘态装填 / 拖动都进不去」） */
    readOnly: readOnly
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();


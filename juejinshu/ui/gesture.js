/* P2 手势层（`adr/0018` 决定 2 与 `docs/02` §7.1）：单指拖 = 平移、双指捏合 = 缩放、
 * 长按 600 ms = 出图表菜单（与 PC 右键同一份）、双击 = 结束连续线段/退出装填。
 *
 * 三条口径（改之前先读）：
 *   1. **开关只认能力**：`body[data-touch="true"]`（= 快照 `capabilities.touch`），不看
 *      `ev.pointerType` —— 模拟环派发的是合成触摸（`JJS_CAPABILITIES=touch=1` + CDP
 *      `Input.dispatchTouchEvent`），真机是手指，判定必须同一个。
 *   2. **监听点与捕获挂在宿主 `.chart-wrap` 上**，不是里面那个 `svg.chart-svg`：
 *      `chart.js` 每次重画是 `svg.innerHTML = …`，按下与抬起之间换掉节点会**丢掉 pointerup**
 *      （`cdp.click_at` 的注释记着鼠标那次的 40/40 丢）。宿主不被替换，4 Hz 重绘不影响一次拖拽。
 *   3. **阈值只在这里一处**：位移 8dp / 轻点 260ms / 长按 600ms / 双击 300ms·24dp。
 *      平板 1dp = 1 CSS px（`adr/0016` 实测 DPR 2.5 / density 400）。
 */
(function () {
  var JJS = (window.JJS = window.JJS || {});
  var WRAP = '[data-id="chart.canvas"]';

  var TAP_MOVE = 8;        // 超过它就是「拖」，不再是「点」
  var TAP_MS = 260;        // 点：按下到抬起的上限
  var LONG_MS = 600;       // 长按
  var DBL_MS = 280;        // 双击的间隔上限（规格 §7.6 写的是 280 ms）
  var DBL_DIST = 24;       // 双击的落点距离上限
  var ZOOM_MS = 100;       // 捏合时发 `chart.zoom` 的节流

  var PT = {};             // pointerId → {x, y}
  var g = null;            // 单指手势态
  var pinch = null;        // 双指手势态
  var longTimer = 0;
  var longUp = null;
  var lastTap = null;
  var zoomAt = 0;
  var zoomLast = 0;
  /* 被手势吃掉的那一下触摸，浏览器还会补一个合成 `click`。它落点可能正好压在
     「刚刚弹出来的」浮动条按钮上（选中一条线 → 浮动条出现在手指附近 → click 打到「删除」）。
     所以凡是「取点 / 选中」被吃掉的 tap，都记下**位置与时间**；浮动条与工具轨的 click
     处理器先问 `swallow(ev)`：只有「350ms 内、且落在同一个点上」的那一下才忽略。
     按位置判是必须的 —— 只按时间判会连「手指刚点完图表、马上去点工具轨」也一起吃掉
     （`drawings_touch` 旅程实测：第 12 步点工具轨被吞掉，装填没进）。 */
  var consumedAt = 0;
  var consumedPoint = null;
  function consume(x, y) { consumedAt = Date.now(); consumedPoint = { x: x, y: y }; }
  function swallow(ev) {
    if (!consumedAt) return false;
    var within = Date.now() - consumedAt < 350;
    consumedAt = 0;
    if (!within) return false;
    if (!ev || !consumedPoint) return true;
    var dx = Number(ev.clientX) - consumedPoint.x;
    var dy = Number(ev.clientY) - consumedPoint.y;
    return Math.abs(dx) <= 8 && Math.abs(dy) <= 8;
  }
  function fromLongPress(ev) {
    if (!longUp) return false;
    if (Date.now() - longUp.t >= 400) return false;
    if (!ev) return true;
    var dx = Math.abs(Number(ev.clientX) - longUp.x);
    var dy = Math.abs(Number(ev.clientY) - longUp.y);
    return dx <= 12 && dy <= 12;
  }

  function touchOn() { return document.body.dataset.touch === "true"; }
  function wrap() { return document.querySelector(WRAP); }
  function draw() { return JJS.draw || {}; }
  function menu() { return JJS.menu || {}; }
  function chartSnap() { return (((JJS.state || {}).snap || {}).chart) || {}; }
  function total() {
    return (JJS.chart && JJS.chart.windowInfo) ? (JJS.chart.windowInfo().total || 0) : 0;
  }
  function visibleNow() {
    var z = chartSnap().zoom || {};
    return Number(z.visible) || total();
  }
  function dist(a, b) { return Math.sqrt((a.x - b.x) * (a.x - b.x) + (a.y - b.y) * (a.y - b.y)); }

  function claimLineDrag() {
    cancelLong();
    if (g) g.mode = "line";
    lastTap = null;
  }

  function cancelLong() {
    if (longTimer) { clearTimeout(longTimer); longTimer = 0; }
  }

  function startLong(clientX, clientY, onMarker, markerSeq) {
    cancelLong();
    longTimer = setTimeout(function () {
      longTimer = 0;
      if (!g || g.moved) return;
      g.mode = "long";
      if (onMarker && menu().openNote) {
        /* 平板上「长按买卖点 = 写理由」（`docs/02` §7.2）；锁住按下时的 seq，避免 4 Hz 重绘漂移 */
        var seq = markerSeq;
        if (!seq) {
          var btn = document.elementFromPoint(clientX, clientY);
          var marker = btn && btn.closest ? btn.closest('[data-id="chart.marker"]') : null;
          seq = marker ? marker.getAttribute("data-seq") : null;
        }
        if (seq) {
          menu().openNote(seq, true);
          return;
        }
      }
      if (menu().openChart) menu().openChart(clientX, clientY);
    }, LONG_MS);
  }

  function install() {
    var host = wrap();
    if (!host) { setTimeout(install, 200); return; }
    if (host.__jjsGesture) return;
    host.__jjsGesture = true;
    host.addEventListener("pointerdown", onDown);
    host.addEventListener("pointermove", onMove);
    host.addEventListener("pointerup", onUp);
    host.addEventListener("pointercancel", onCancel);
    /* 滑动图面时阻止 Chromium 合成惯性滚动/fling，否则松手后半秒内的按钮点击会被吞掉去停滚动 */
    host.addEventListener("touchmove", function (ev) {
      if (touchOn() && (!ev.target || !ev.target.closest || !ev.target.closest("button"))) {
        ev.preventDefault();
      }
    }, { passive: false });
    /* 触摸下的长按会同时触发浏览器的 contextmenu：菜单我们自己开，别让它再走一遍默认动作 */
    host.addEventListener("contextmenu", function (ev) {
      if (touchOn()) ev.preventDefault();
    });
    /* Safari/Edge 的私有双指手势同样会抢走 pinch：一律挡掉，捏合只走 `pointermove` 这一条 */
    ["gesturestart", "gesturechange", "gestureend"].forEach(function (name) {
      host.addEventListener(name, function (ev) { if (touchOn()) ev.preventDefault(); });
    });
  }

  function onDown(ev) {
    if (!touchOn()) return;
    longUp = null;
    var host = wrap();
    if (!host) return;
    /* 落在**按钮**上的按下不进手势层：画布里的买卖点、选中浮动条、提示条「取消」、右键层
       都是按钮，它们要的是原生 click。不加这一条，手势会把点按钮当成一次「点画布」并
       把随后的 click 吞掉 —— `drawings_touch` 旅程实测：浮动条的「删除」永远点不动。 */
    if (ev.target && ev.target.closest && ev.target.closest("button") && !ev.target.closest('[data-id="chart.marker"]')) return;
    var markerEl = ev.target && ev.target.closest ? ev.target.closest('[data-id="chart.marker"]') : null;
    var onMarker = !!markerEl;
    PT[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
    if (Object.keys(PT).length >= 2) { startPinch(); return; }
    /* 只有真手指才捕获，且买卖点按钮本身不捕获以免原生 tap/click 被重定到宿主（`app.js` 按 `data-id` 收点击）。 */
    if (ev.pointerType === "touch" && !onMarker) {
      try { host.setPointerCapture(ev.pointerId); } catch (e) { /* 老浏览器没有也不影响 */ }
    }

    if (draw().isArmed && draw().isArmed()) {
      g = { mode: "draw", x0: ev.clientX, y0: ev.clientY, t0: Date.now(), moved: false };
      if (draw().crosshairAt) draw().crosshairAt(ev.clientX, ev.clientY);
      return;
    }
    var at = (draw().hitHandle ? draw().hitHandle(ev.clientX, ev.clientY) : -1);
    if (at >= 0 && draw().beginHandle) {
      g = { mode: "handle", at: at, x0: ev.clientX, y0: ev.clientY, t0: Date.now(), moved: true };
      draw().beginHandle(at, ev.clientX, ev.clientY);
      return;
    }
    g = { mode: "pending", x0: ev.clientX, y0: ev.clientY, t0: Date.now(), moved: false,
          panStart: (JJS.chart && JJS.chart.pan) ? JJS.chart.pan() : 0, onMarker: onMarker };
    startLong(ev.clientX, ev.clientY, onMarker, markerEl ? markerEl.getAttribute("data-seq") : null);
  }

  function onMove(ev) {
    if (!touchOn()) return;
    if (PT[ev.pointerId]) { PT[ev.pointerId].x = ev.clientX; PT[ev.pointerId].y = ev.clientY; }
    if (pinch) { pinchMove(); return; }
    if (!g) return;
    var dx = ev.clientX - g.x0, dy = ev.clientY - g.y0;
    if (Math.abs(dx) > TAP_MOVE || Math.abs(dy) > TAP_MOVE) { g.moved = true; cancelLong(); }
    if (g.mode === "draw") { if (draw().crosshairAt) draw().crosshairAt(ev.clientX, ev.clientY); return; }
    if (g.mode === "handle") { if (draw().moveHandle) draw().moveHandle(ev.clientX, ev.clientY); return; }
    if (g.mode === "pending" && g.moved) g.mode = "pan";
    if (g.mode === "pan") panTo(ev.clientX);
  }

  /** 单指拖 = 平移，**跟手**：手指往右划，画面里的 K 线也往右走（`spec` 决定 12）。
   *
   *  `pan` 是「往更早看」的偏移（`chart.js`：`from = total - visible - pan`），所以手指往右
   *  （`clientX > x0`）= 偏移变大。2026-12-03 平板实机反馈之前这里取的是反号：手往右、图往左。
   *  像素 → 「根」的换算与两端钳位都在 `chart.js` 的 `panBy`（这里不另钳一次）。 */
  function panTo(clientX) {
    var geo = (JJS.chart && JJS.chart.geometry) ? JJS.chart.geometry() : null;
    if (!geo || !geo.step) return;
    var want = (g.panStart || 0) + Math.round((clientX - g.x0) / geo.step);
    var now = (JJS.chart && JJS.chart.pan) ? JJS.chart.pan() : 0;
    if (want !== now && JJS.chart && JJS.chart.panBy) JJS.chart.panBy(want - now);
  }

  function startPinch() {
    cancelLong();
    if (g && g.mode === "draw" && draw().hideCrosshair) draw().hideCrosshair();
    if (g && g.mode === "handle" && draw().endHandle) draw().endHandle();
    g = null;
    var ids = Object.keys(PT);
    if (ids.length < 2) return;
    var a = PT[ids[0]], b = PT[ids[1]];
    var v0 = visibleNow();
    pinch = { d0: Math.max(1, dist(a, b)), mid0: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
              v0: v0, target: v0, panStart: (JJS.chart && JJS.chart.pan) ? JJS.chart.pan() : 0,
              panAt: (JJS.chart && JJS.chart.pan) ? JJS.chart.pan() : 0 };
    zoomLast = v0;
  }

  function pinchMove() {
    var ids = Object.keys(PT);
    if (ids.length < 2 || !pinch) return;
    var a = PT[ids[0]], b = PT[ids[1]];
    var d = Math.max(1, dist(a, b));
    var mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
    /* 钳位归内核（30 … 全部已揭示）：界面只把「手指张开的比例」换算成想要的可见根数，
       越界由 `chart.zoom` 自己拒绝 —— 两边各钳一次，读数就会与内核不一致（规格 §7.1）。 */
    var want = Math.round(pinch.v0 * (pinch.d0 / d));       // 张开手指 = 可见更少 = 放大
    pinch.target = want;
    /* 双指中点位移也平移（规格：双指拖动也平移） */
    var geo = (JJS.chart && JJS.chart.geometry) ? JJS.chart.geometry() : null;
    if (geo && geo.step) {
      var bars = Math.round((pinch.mid0.x - mid.x) / geo.step);
      var at = (JJS.chart.pan ? JJS.chart.pan() : 0);
      var wantPan = pinch.panStart + bars;
      if (wantPan !== at && JJS.chart.panBy) JJS.chart.panBy(wantPan - at);
    }
    var now = Date.now();
    if (want !== zoomLast && now - zoomAt >= ZOOM_MS) {
      zoomAt = now;
      zoomLast = want;
      sendZoom(want);
    }
  }

  function sendZoom(visible) {
    if (!JJS.send) return;
    JJS.send("chart.zoom", { visible: visible }, { quiet: true });
  }

  function endPinch() {
    if (!pinch) return;
    if (pinch.target !== zoomLast) sendZoom(pinch.target);
    pinch = null;
  }

  function onUp(ev) {
    if (!touchOn()) return;
    delete PT[ev.pointerId];
    if (pinch) {
      if (Object.keys(PT).length < 2) { endPinch(); }
      if (Object.keys(PT).length === 0) { g = null; }
      return;
    }
    cancelLong();
    var cur = g;
    g = null;
    if (!cur) return;
    var x = ev.clientX, y = ev.clientY;
    var now = Date.now();

    if (cur.mode === "draw") {
      var dblDraw = !cur.moved && lastTap && (now - lastTap.t) <= DBL_MS && dist({ x: x, y: y }, lastTap) <= DBL_DIST;
      lastTap = cur.moved ? null : { x: x, y: y, t: now };
      var armedTool = draw().armedTool ? draw().armedTool() : null;
      /* 双击 = 结束装填（规格 §7.6）。两种情形：
         - 连续线段：第二下收尾（第一下已经落下最后一个顶点）；
         - 定点工具**还没落过点**：直接退出装填（免得连点两下产生一条零长度线）；
           已经落过 1 个点的那种（线段/矩形/黄金分割…）第二下照常提交，否则两点工具永远画不成。 */
      var collected = draw().pendingPoints ? (draw().pendingPoints() || []).length : 0;
      if (dblDraw && (armedTool === "polyline" || collected === 0)) {
        lastTap = null;
        consume(x, y);
        if (armedTool === "polyline" && draw().finish) draw().finish();
        else if (draw().disarm) draw().disarm();
        return;
      }
      if (draw().commitAt) { consume(x, y); draw().commitAt(x, y); }
      return;
    }
    if (cur.mode === "handle") { if (draw().endHandle) draw().endHandle(); return; }
    if (cur.mode === "long") { longUp = { x: x, y: y, t: Date.now() }; return; }
    if (cur.mode === "line") return;
    if (cur.mode === "pan") { lastTap = null; return; }
    if (cur.onMarker) { lastTap = null; return; }

    /* 轻点：双击 = 结束连续线段 / 退出装填；单击 = 选中线 / 取消选中 */
    var dbl = lastTap && (now - lastTap.t) <= DBL_MS && dist({ x: x, y: y }, lastTap) <= DBL_DIST;
    lastTap = { x: x, y: y, t: now };
    if (dbl) {
      lastTap = null;
      var finished = (draw().finish && draw().finish()) || false;
      if (finished) return;
    }
    if (now - cur.t0 > TAP_MS) return;          // 按太久又不是长按（被移动判定漏掉的那种）：不算点
    if (draw().tapAt && draw().tapAt(x, y)) consume(x, y);
  }

  function onCancel(ev) {
    delete PT[ev.pointerId];
    longUp = null;
    cancelLong();
    if (pinch && Object.keys(PT).length < 2) pinch = null;
    if (g && g.mode === "draw" && draw().hideCrosshair) draw().hideCrosshair();
    if (g && g.mode === "handle") {
      if (draw().hideCrosshair) draw().hideCrosshair();
      g = null;
    }
    g = null;
    lastTap = null;
  }

  JJS.gesture = {
    install: install,
    TAP_MOVE: TAP_MOVE, TAP_MS: TAP_MS, LONG_MS: LONG_MS,
    DBL_MS: DBL_MS, DBL_DIST: DBL_DIST,
    /* 被手势吃掉的那一下的合成 click 要不要忽略（浮动条/工具轨的处理器先问它） */
    swallow: swallow,
    fromLongPress: fromLongPress,
    /* 己选画线立刻拖动时通知手势层让开平移与轻点判定 */
    claimLineDrag: claimLineDrag,
    /* 门槛用：当前是否处在「触摸手势」生效状态（= 能力位） */
    active: touchOn
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();


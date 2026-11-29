/* 平板几何与触控的唯一量尺（`tablet-p1` 复盘后补的检验机制）。
 *
 * 两个环共用这一份：
 *   sim    —— `analysis/tests/test_tablet_contract.py`，PC 上 headless Edge + CDP 钉视口；
 *   device —— `analysis/tablet_lab.py`，真平板 Edge，经 `adb forward` 拿同一条 CDP。
 * 两个环量同一批数，才有「PC 上绿 ⇒ 平板上有戏」这句话的底气。
 *
 * 规矩（沿用 `test_shell_tablet_layout.py` 的文件头）：**只量几何** ——
 * `getBoundingClientRect` / `scrollHeight` / `clientHeight` / `elementFromPoint` /
 * computed style。不截图判、不看 class 名、不查函数调用；阈值不在这里写死，
 * `--chart-*` 那几个下限从 CSS 变量读回给 Python，判在 Python 里。
 *
 * 用法：
 *   Runtime.evaluate(`__jjsProbe({hitMin: 48})`).value
 */
window.__jjsProbe = function (opts) {
  opts = opts || {};
  var HIT = Number(opts.hitMin) || 48;

  var doc = document.documentElement;
  /* 滚动的那个元素：`scrollingElement` 是标准说法，老 WebView 上退回 documentElement。
     容器复核（票 02）用它读「页面到底滚了没」——`doc.scrollTop` 在怪异模式下可能是 0 而 body 在滚。 */
  var se = document.scrollingElement || document.documentElement;
  var vv = window.visualViewport || null;
  var host = document.querySelector('[data-id="chart.canvas"]');
  var svg = host ? host.querySelector('svg.chart-svg') : null;
  var live = document.querySelector('.live-main');

  function box(el) {
    if (!el) return null;
    var r = el.getBoundingClientRect();
    return {top: +r.top.toFixed(2), bottom: +r.bottom.toFixed(2),
            left: +r.left.toFixed(2), right: +r.right.toFixed(2),
            width: +r.width.toFixed(2), height: +r.height.toFixed(2)};
  }
  function cssPx(name) {
    var raw = getComputedStyle(doc).getPropertyValue(name).trim();
    var n = parseFloat(raw);
    return isFinite(n) ? n : null;
  }
  function visible(el) {
    if (!el || el.hidden) return false;
    if (!el.getClientRects().length) return false;
    var r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  /* 当前屏：**可见面积最大**的那个 `.screen`。
     `:not([hidden])` 不够 —— 气泡/提示也是一块 `.screen`，它没有操作条，
     按「第一个没 hidden 的」取会量到气泡上（真机 2026-11-28 就这么红过一次：
     面板都在、操作条「不存在」）。面积最大 = 真正占着屏幕的那块。 */
  var screens = [];
  Array.prototype.forEach.call(document.querySelectorAll('.screen'), function (el) {
    if (!visible(el)) return;
    var b = box(el);
    screens.push({el: el, name: el.getAttribute('data-screen'),
                  area: b.width * b.height, box: b});
  });
  screens.sort(function (a, b) { return b.area - a.area; });
  var screenTop = screens.length ? screens[0] : null;
  var screenEl = screenTop ? screenTop.el : null;

  /* 操作条：先在那块屏里找，找不到再退回「文档里最后一个可见的 `.action-bar`」。 */
  var barEl = screenEl ? screenEl.querySelector('.action-bar') : null;
  if (!visible(barEl)) {
    var bars = Array.prototype.filter.call(document.querySelectorAll('.action-bar'), visible);
    barEl = bars.length ? bars[bars.length - 1] : null;
  }

  var panes = {};
  ['main', 'vol', 'sub'].forEach(function (k) {
    var el = svg ? svg.querySelector('[data-pane="' + k + '"]') : null;
    var b = el ? box(el) : null;
    panes[k] = b ? b.height : null;
  });

  var axis = null;
  if (svg) {
    Array.prototype.forEach.call(svg.querySelectorAll('[data-role="axis"]'), function (el) {
      var b = box(el);
      if (!axis) axis = {top: b.top, bottom: b.bottom};
      axis.top = Math.min(axis.top, b.top);
      axis.bottom = Math.max(axis.bottom, b.bottom);
    });
  }

  /* 每个 data-id：盒子 + 在不在视口 + 中心点到底命中谁。
     命中用 elementFromPoint 而不是 `el.click()` —— 要证明的是「手指落下去能点到」，
     不是「JS 能调到」。藏起来的、零盒子的不算（藏着的控件不占触摸面积）。 */
  var targets = [];
  Array.prototype.forEach.call(document.querySelectorAll('[data-id]'), function (el) {
    if (!visible(el)) return;
    var b = box(el);
    var cx = b.left + b.width / 2, cy = b.top + b.height / 2;
    var inView = b.top >= -0.5 && b.left >= -0.5 &&
                 b.bottom <= window.innerHeight + 0.5 && b.right <= window.innerWidth + 0.5;
    var hit = 'offview';
    var hitBox = null;
    if (inView) {
      var got = document.elementFromPoint(cx, cy);
      if (got && (got === el || el.contains(got))) hit = 'ok';
      else if (got && got.contains(el)) hit = 'ancestor:' + (got.getAttribute('data-id') || got.tagName);
      else {
        hit = 'covered:' + (got ? (got.getAttribute('data-id') || got.tagName) : 'blank');
        hitBox = got ? box(got) : null;
      }
    }
    targets.push({id: el.getAttribute('data-id'),
                  w: Math.round(b.width), h: Math.round(b.height),
                  box: b, inView: inView, hit: hit, hitBox: hitBox,
                  inBar: !!(el.closest && el.closest('.action-bar')),
                  small: b.width < HIT - 0.5 || b.height < HIT - 0.5,
                  tag: el.tagName.toLowerCase()});
  });

  function fontOf(sel) {
    var el = typeof sel === 'string' ? document.querySelector(sel) : sel;
    if (!el) return null;
    return parseFloat(getComputedStyle(el).fontSize);
  }

  /* 浮层：下单框 / 结算前的确认 / 气泡 / 提示条。它们开着的时候操作条被挡住是**正常**的，
     判据要据此停掉「操作按钮点不准」（`tablet_contract.failures` 的 `overlay` 分支）。 */
  var overlays = [];
  Array.prototype.forEach.call(document.querySelectorAll('[data-id]'), function (el) {
    var id = el.getAttribute('data-id') || '';
    if (!/(dialog|modal|sheet|toast|bubble)$/.test(id)) return;
    if (!visible(el)) return;
    var b = box(el);
    overlays.push({id: id, box: b, area: Math.round(b.width * b.height)});
  });

  return {
    /* `scale` / `offX` / `offY` 是**缩放与可视视口位移**（容器复核票 02）：双击放大、双指捏合、
       软键盘顶走布局，三件事都只在这三个数上看得见。只加不改（`adr/0016` 决定 7）。 */
    vp: {w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio,
         scale: vv ? +vv.scale.toFixed(4) : null,
         offX: vv ? +vv.offsetLeft.toFixed(2) : null,
         offY: vv ? +vv.offsetTop.toFixed(2) : null,
         vvw: vv ? +vv.width.toFixed(2) : null, vvh: vv ? +vv.height.toFixed(2) : null},
    doc: {sw: doc.scrollWidth, cw: doc.clientWidth,
          sh: doc.scrollHeight, ch: doc.clientHeight,
          seSW: se ? se.scrollWidth : null, seSH: se ? se.scrollHeight : null,
          seTop: se ? +se.scrollTop.toFixed(2) : null},
    screen: screenEl ? {name: screenEl.getAttribute('data-screen'),
                        scrollH: screenEl.scrollHeight, clientH: screenEl.clientHeight,
                        scrollTop: +screenEl.scrollTop.toFixed(2),
                        bottom: box(screenEl).bottom} : null,
    screenCandidates: screens.map(function (s) {
      return s.name + ':' + Math.round(s.box.width) + 'x' + Math.round(s.box.height);
    }),
    panes: panes,
    axis: axis,
    chart: box(host),
    chartRegion: box(live),
    chartMinH: live ? parseFloat(getComputedStyle(live).minHeight) : null,
    css: {mainMin: cssPx('--chart-main-min'), subMin: cssPx('--chart-sub-min'),
          volMin: cssPx('--chart-vol-min'), minH: cssPx('--chart-min-h'),
          btnMinW: cssPx('--btn-min-w'), btnH: cssPx('--btn-h')},
    topbar: box(document.querySelector('.topbar')),
    actionBar: box(barEl),
    actionBarScroll: barEl ? {sw: barEl.scrollWidth, cw: barEl.clientWidth,
                              scrollLeft: +barEl.scrollLeft.toFixed(2),
                              scrollable: barEl.scrollWidth > barEl.clientWidth + 1} : null,
    touch: document.body ? document.body.dataset.touch : null,
    renderScale: host ? host.getAttribute('data-render-scale') : null,
    bars: svg ? svg.getAttribute('data-count') : null,
    fonts: {body: fontOf('body'), act: fontOf('.action-bar .act span'),
            start: fontOf('[data-id="train.start"]')},
    targets: targets,
    overlays: overlays,
    hitMin: HIT
  };
};

window.__jjsProbeJson = function (opts) {
  return JSON.stringify(window.__jjsProbe(opts));
};

# -*- coding: utf-8 -*-
"""体验探针（12 维定量版，ADR-0032）：量「顺不顺手」，不量「功能对不对」。

判据分界（`docs/05` §1 只管功能）：

* `accept_v0` 的 40 键问「这个入口在不在、点了值对不对」；
* 这里问「用户看得见吗、点得中吗、看得清吗、颜色语意对不对、点了有反应吗、坏了说人话吗」。

探针只读**界面事实**（DOM 几何、计算样式、WCAG 对比度、SVG 文本框、`window` 错误缓冲），
读不到就报 `skipped` 并计数 —— 一条都没量到是探针瞎了，不是体验好。

兼容性约定：
* `Probes.screen()` 保持既有 5 类基础扫（供 `journey.py` 沿用原有语义与性能）；
* `Probes.audit_all()` 一次性运行全部 12 维定量探针（供 `analysis/ux/audit.py` 与金丝雀使用）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: PC 上「点得中」的下限（CSS px）。平板 64dp 是 `docs/02` 的事。
MIN_HIT_PX = 24
#: 同屏按钮相交面积超过最小按钮面积 30% 判重叠
OVERLAP_RATIO = 0.30
#: 非父子文字矩形重叠超过 40% 判文字互相压盖
TEXT_OVERLAP_RATIO = 0.40
#: SVG 图表文字矩形重叠超过 50% 判图表标注压字
SVG_TEXT_OVERLAP_RATIO = 0.50
#: SVG 图表文字允许贴边容差（坐标轴刻度紧贴视口边）
SVG_OUTSIDE_TOLERANCE_PX = 6.0
#: 正文最小可读字号下限（CSS px）
MIN_FONT_PX = 10.5
#: WCAG AA 对比度阈值（正文 4.5:1 / 大字号 ≥18px 或粗体 ≥14px 为 3.0:1）
MIN_CONTRAST_NORMAL = 4.5
MIN_CONTRAST_LARGE = 3.0
#: 一屏里同类非高危问题最多报几条，避免刷屏掩盖根因
MAX_CLIP_FINDINGS = 5
MAX_CONTRAST_FINDINGS = 8
MAX_FONT_FINDINGS = 6
#: 文字裁切判定留的余量：1px 的 `scrollWidth` 抖动不算
CLIP_TOLERANCE_PX = 1

HIGH, MEDIUM, LOW = "high", "medium", "low"
_RANK = {HIGH: 3, MEDIUM: 2, LOW: 1}

#: 全部 15 类定量与语义体验探针标识（含错误/布局/命中/重叠/遮挡/裁切/文字压盖/字号/对比度/语义色/无标签/SVG/死控件/语义完整性/减动效）
ALL_PROBE_IDS = (
    "js.error",
    "layout.overflow",
    "hit.small",
    "hit.overlap",
    "ui.occluded",
    "text.clip",
    "text.overlap",
    "font.too_small",
    "color.contrast",
    "color.semantic",
    "ui.unlabeled_control",
    "svg.text",
    "dead.control",
    "semantic.integrity",
    "motion.reduced",
)

#: 装一次就够的错误收集器：`error` / `unhandledrejection` / `console.error`。
INSTALL_JS = """(() => {
  if (window.__jjsProbe) { return; }
  const box = {errors: [], consoles: []};
  window.__jjsProbe = box;
  window.addEventListener('error', (e) => {
    box.errors.push(String((e && (e.message || e.error)) || 'error'));
  });
  window.addEventListener('unhandledrejection', (e) => {
    box.errors.push('unhandled: ' + String((e && e.reason) || ''));
  });
  const original = console.error.bind(console);
  console.error = (...args) => {
    box.consoles.push(args.map((a) => String(a)).join(' '));
    original(...args);
  };
})()"""

DRAIN_JS = """(() => {
  const box = window.__jjsProbe || {errors: [], consoles: []};
  const out = {errors: box.errors.slice(), consoles: box.consoles.slice()};
  box.errors.length = 0;
  box.consoles.length = 0;
  return out;
})()"""

OVERFLOW_JS = """(() => ({
  scrollWidth: document.documentElement.scrollWidth,
  innerWidth: window.innerWidth,
  scrollHeight: document.documentElement.scrollHeight,
  innerHeight: window.innerHeight,
  screen: (document.body && document.body.dataset && document.body.dataset.screen) || ''
}))()"""

HIT_TARGETS_JS = """(() => {
  const rows = [];
  let scanned = 0;
  const nodes = document.querySelectorAll(
    'button[data-id], [role="button"][data-id], [data-id][data-clickable="1"]');
  for (const el of nodes) {
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) { continue; }
    const style = window.getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none' || style.opacity === '0') {
      continue;
    }
    scanned += 1;
    rows.push({id: el.getAttribute('data-id'), w: Math.round(rect.width * 10) / 10,
               h: Math.round(rect.height * 10) / 10, disabled: !!el.disabled});
  }
  return {scanned: scanned, rows: rows};
})()"""

TEXT_CLIP_JS = """(() => {
  const rows = [];
  let scanned = 0;
  for (const el of document.querySelectorAll('[data-test]')) {
    const text = (el.textContent || '').trim();
    if (!text) { continue; }
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) { continue; }
    const style = window.getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none') { continue; }
    scanned += 1;
    if (el.scrollWidth > el.clientWidth + %d) {
      rows.push({test: el.getAttribute('data-test'), shown: text.slice(0, 40),
                 scrollWidth: el.scrollWidth, clientWidth: el.clientWidth});
    }
  }
  return {scanned: scanned, rows: rows};
})()""" % CLIP_TOLERANCE_PX

DEAD_CONTROL_JS = """(() => {
  const rows = [];
  let scanned = 0;
  for (const el of document.querySelectorAll('button[data-id]')) {
    if (!el.disabled) { continue; }
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) { continue; }
    scanned += 1;
    rows.push({id: el.getAttribute('data-id'),
               title: el.getAttribute('title') || '',
               text: (el.textContent || '').trim().slice(0, 20)});
  }
  return {scanned: scanned, rows: rows};
})()"""

HIT_OVERLAP_JS = """(() => {
  const els = [];
  const nodes = document.querySelectorAll(
    'button[data-id], [role="button"][data-id], [data-id][data-clickable="1"]');
  for (const el of nodes) {
    if (el.disabled || el.classList.contains('marker')) { continue; }
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) { continue; }
    const st = window.getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || Number(st.opacity) === 0) {
      continue;
    }
    els.push({el, id: el.getAttribute('data-id'), x: rect.left, y: rect.top,
              w: rect.width, h: rect.height});
  }
  const hits = [];
  for (let i = 0; i < els.length; i++) {
    for (let j = i + 1; j < els.length; j++) {
      const a = els[i], b = els[j];
      if (a.el.contains(b.el) || b.el.contains(a.el)) { continue; }
      const ix = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
      const iy = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
      if (ix <= 0 || iy <= 0) { continue; }
      const base = Math.min(a.w * a.h, b.w * b.h);
      if (base <= 0) { continue; }
      const ratio = (ix * iy) / base;
      if (ratio > %s) {
        hits.push({a: a.id, b: b.id, ratio: Math.round(ratio * 1000) / 1000,
                   ix: Math.round(ix), iy: Math.round(iy)});
      }
    }
  }
  return {scanned: els.length, rows: hits};
})()""" % OVERLAP_RATIO

OCCLUDED_JS = """(() => {
  const overlaySel = '.dialog:not([hidden]), .drawer:not([hidden]), .tw-panel:not([hidden]), ' +
                     '.ctx-menu:not([hidden]), .ind-menu:not([hidden]), .overlay-menu:not([hidden]), ' +
                     '.stat-pop:not([hidden]), [role="dialog"]:not([hidden])';
  const openOverlays = Array.from(document.querySelectorAll(overlaySel)).filter((ov) => {
    const r = ov.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  });
  const nodes = document.querySelectorAll(
    'button[data-id], [role="button"][data-id], [data-id][data-clickable="1"]');
  let scanned = 0;
  const rows = [];
  const vw = window.innerWidth, vh = window.innerHeight;
  for (const el of nodes) {
    if (el.disabled || el.classList.contains('marker')) { continue; }
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) { continue; }
    const st = window.getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || Number(st.opacity) === 0 ||
        st.pointerEvents === 'none') {
      continue;
    }
    if (openOverlays.length && !openOverlays.some((ov) => ov.contains(el))) {
      continue;
    }
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    scanned += 1;
    if (cx < 0 || cx >= vw || cy < 0 || cy >= vh) {
      // 仅在屏幕容器本身不滚或横向越界时记为视口外（纵向可滚动屏在下方是正常的）
      if (cx < 0 || cx >= vw) {
        rows.push({id: el.getAttribute('data-id'), reason: 'offscreen_x',
                   cx: Math.round(cx), cy: Math.round(cy), vw, vh});
      }
      continue;
    }
    const hit = document.elementFromPoint(cx, cy);
    if (!hit) {
      rows.push({id: el.getAttribute('data-id'), reason: 'no_hit',
                 cx: Math.round(cx), cy: Math.round(cy)});
      continue;
    }
    if (hit === el || el.contains(hit) || hit.contains(el)) {
      continue;
    }
    const blockerId = hit.getAttribute('data-id') || hit.id || hit.className || hit.tagName;
    rows.push({id: el.getAttribute('data-id'), reason: 'covered',
               blocker: String(blockerId).slice(0, 48),
               cx: Math.round(cx), cy: Math.round(cy)});
  }
  return {scanned, rows};
})()"""

TEXT_OVERLAP_JS = """(() => {
  function hasDirectText(el) {
    for (const n of el.childNodes) {
      if (n.nodeType === 3 && (n.nodeValue || '').trim().length >= 2) return true;
    }
    return false;
  }
  const candidates = [];
  const sel = '[data-test], h1, h2, h3, h4, p, span, button[data-id], .k, .v, .d, .sym, .toolbar-label';
  for (const el of document.querySelectorAll(sel)) {
    if (el.closest('svg') || el.classList.contains('marker')) { continue; }
    if (el.closest('[role="status"], .toast')) { continue; }
    if (!hasDirectText(el)) { continue; }
    const text = (el.textContent || '').trim();
    if (text.length < 2) { continue; }
    const rect = el.getBoundingClientRect();
    if (rect.width < 8 || rect.height < 8) { continue; }
    const st = window.getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || Number(st.opacity) === 0) {
      continue;
    }
    candidates.push({
      el,
      label: el.getAttribute('data-test') || el.getAttribute('data-id') ||
             el.className || el.tagName,
      text: text.slice(0, 20),
      x: rect.left, y: rect.top, w: rect.width, h: rect.height
    });
  }
  const rows = [];
  for (let i = 0; i < candidates.length; i++) {
    for (let j = i + 1; j < candidates.length; j++) {
      const a = candidates[i], b = candidates[j];
      if (a.el === b.el || a.el.contains(b.el) || b.el.contains(a.el)) { continue; }
      const ix = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
      const iy = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
      if (ix <= 0 || iy <= 0) { continue; }
      const base = Math.min(a.w * a.h, b.w * b.h);
      if (base <= 0) { continue; }
      const ratio = (ix * iy) / base;
      if (ratio > %s) {
        rows.push({a: String(a.label).slice(0, 36), b: String(b.label).slice(0, 36),
                   aText: a.text, bText: b.text,
                   ratio: Math.round(ratio * 1000) / 1000});
      }
    }
  }
  return {scanned: candidates.length, rows: rows.slice(0, 8)};
})()""" % TEXT_OVERLAP_RATIO

FONT_AND_CONTRAST_JS = """(() => {
  function parseColor(str) {
    if (!str) return null;
    const m = str.match(/rgba?\\(\\s*([\\d.]+)[,\\s]+([\\d.]+)[,\\s]+([\\d.]+)(?:[,/\\s]+([\\d.]+))?\\s*\\)/i);
    if (m) return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
    const s = str.match(/color\\(srgb\\s+([\\d.]+)\\s+([\\d.]+)\\s+([\\d.]+)(?:\\s*\\/\\s*([\\d.]+))?\\s*\\)/i);
    if (s) return [Number(s[1]) * 255, Number(s[2]) * 255, Number(s[3]) * 255, s[4] === undefined ? 1 : Number(s[4])];
    return null;
  }
  function blend(top, bottom) {
    const a = top[3];
    if (a >= 0.999) return [top[0], top[1], top[2], 1];
    return [
      top[0] * a + bottom[0] * (1 - a),
      top[1] * a + bottom[1] * (1 - a),
      top[2] * a + bottom[2] * (1 - a),
      1
    ];
  }
  function effectiveBg(el) {
    const layers = [];
    let cur = el;
    let guard = 0;
    while (cur && cur.nodeType === 1 && guard < 24) {
      const st = window.getComputedStyle(cur);
      const bg = parseColor(st.backgroundColor);
      if (bg && bg[3] > 0.01) {
        layers.push(bg);
        if (bg[3] >= 0.999) break;
      }
      cur = cur.parentElement;
      guard++;
    }
    let acc = [255, 255, 255, 1];
    const bodyBg = parseColor(window.getComputedStyle(document.body).backgroundColor);
    if (bodyBg && bodyBg[3] >= 0.999) acc = bodyBg;
    for (let i = layers.length - 1; i >= 0; i--) {
      acc = blend(layers[i], acc);
    }
    return acc;
  }
  function luminance(c) {
    const ch = [c[0], c[1], c[2]].map((v) => {
      const s = v / 255;
      return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
  }
  function contrast(a, b) {
    const la = luminance(a), lb = luminance(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }
  function hasDirectText(el) {
    for (const n of el.childNodes) {
      if (n.nodeType === 3 && (n.nodeValue || '').trim()) return true;
    }
    return false;
  }
  let fontScanned = 0, contrastScanned = 0;
  const smallFonts = [], lowContrasts = [];
  const minFont = %s, minNorm = %s, minLarge = %s;
  const nodes = document.querySelectorAll(
    'button, a, label, p, span, div, h1, h2, h3, h4, b, i, em, th, td, [data-test]');
  for (const el of nodes) {
    if (el.closest('svg') || el.tagName === 'KBD') continue;
    if (!hasDirectText(el)) continue;
    const text = (el.textContent || '').trim();
    if (!text) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const st = window.getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || Number(st.opacity) < 0.85) continue;
    if (el.disabled || (el.closest && el.closest('button:disabled'))) continue;
    const fs = parseFloat(st.fontSize) || 0;
    const fw = parseInt(st.fontWeight, 10) || 400;
    const label = el.getAttribute('data-test') || el.getAttribute('data-id') ||
                  el.id || el.className || el.tagName;
    if (fs > 0) {
      fontScanned += 1;
      if (fs < minFont) {
        smallFonts.push({where: String(label).slice(0, 40), fontSize: Math.round(fs * 10) / 10,
                         text: text.slice(0, 20)});
      }
    }
    const fgRaw = parseColor(st.color);
    if (!fgRaw) continue;
    // 跳过带渐变背景的容器内元素时，若父链有 linear-gradient 则不误判为透明底
    let hasGradient = false;
    let p = el;
    for (let d = 0; d < 6 && p && p.nodeType === 1; d++, p = p.parentElement) {
      const bi = window.getComputedStyle(p).backgroundImage || '';
      if (bi.indexOf('gradient') >= 0) { hasGradient = true; break; }
    }
    if (hasGradient) continue;
    const bg = effectiveBg(el);
    const fg = blend(fgRaw, bg);
    const ratio = Math.round(contrast(fg, bg) * 100) / 100;
    contrastScanned += 1;
    const isLarge = fs >= 18 || (fs >= 14 && fw >= 700);
    const floor = isLarge ? minLarge : minNorm;
    if (ratio < floor) {
      lowContrasts.push({where: String(label).slice(0, 40), ratio, floor,
                         text: text.slice(0, 20), fg: st.color,
                         bg: 'rgb(' + Math.round(bg[0]) + ',' + Math.round(bg[1]) + ',' + Math.round(bg[2]) + ')'});
    }
  }
  return {fontScanned, contrastScanned, smallFonts, lowContrasts};
})()""" % (MIN_FONT_PX, MIN_CONTRAST_NORMAL, MIN_CONTRAST_LARGE)

SEMANTIC_COLOR_JS = """(() => {
  function parseRgb(str) {
    const m = (str || '').match(/rgba?\\(\\s*([\\d.]+)[,\\s]+([\\d.]+)[,\\s]+([\\d.]+)/i);
    return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
  }
  const signedRe = /^([+\\-])\\s*(\\d+(?:\\.\\d+)?)\\s*%?$/;
  let scanned = 0;
  const rows = [];
  for (const el of document.querySelectorAll('[data-test], .num, .ret')) {
    if (el.closest('svg')) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const st = window.getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || Number(st.opacity) === 0) continue;
    const text = (el.textContent || '').trim();
    const m = text.match(signedRe);
    if (!m) continue;
    if (Number(m[2]) === 0) continue;   // 0.00% 中性不判语义反色
    const rgb = parseRgb(st.color);
    if (!rgb) continue;
    scanned += 1;
    const isRed = rgb[0] > rgb[1] + 35 && rgb[0] > rgb[2] + 35;
    const isGreen = rgb[1] > rgb[0] + 35;
    const sign = m[1];
    if ((sign === '+' && isGreen) || (sign === '-' && isRed)) {
      rows.push({
        where: el.getAttribute('data-test') || el.getAttribute('data-id') || el.className || el.tagName,
        text, color: st.color, expected: sign === '+' ? 'red(up)' : 'green(down)'
      });
    }
  }
  return {scanned, rows};
})()"""

UNLABELED_CONTROL_JS = """(() => {
  let scanned = 0;
  const rows = [];
  for (const el of document.querySelectorAll('button, [role="button"]')) {
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const st = window.getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || Number(st.opacity) === 0) continue;
    scanned += 1;
    const txt = (el.textContent || '').trim();
    const aria = (el.getAttribute('aria-label') || '').trim();
    const title = (el.getAttribute('title') || '').trim();
    if (!txt && !aria && !title) {
      rows.push({
        where: el.getAttribute('data-id') || el.id || el.className || 'button',
        w: Math.round(rect.width), h: Math.round(rect.height)
      });
    }
  }
  return {scanned, rows};
})()"""

SVG_TEXT_JS = """(() => {
  const svgs = document.querySelectorAll('svg.chart-svg');
  let scanned = 0;
  const outside = [], overlap = [];
  const tol = %s, lim = %s;
  for (const svg of svgs) {
    const sr = svg.getBoundingClientRect();
    if (sr.width <= 0 || sr.height <= 0) continue;
    const texts = [];
    for (const t of svg.querySelectorAll('text')) {
      const s = (t.textContent || '').trim();
      if (s.length < 2) continue;
      const r = t.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) continue;
      scanned += 1;
      texts.push({s: s.slice(0, 20), x1: r.left, y1: r.top, x2: r.right, y2: r.bottom,
                  w: r.width, h: r.height});
    }
    let worstOut = null;
    for (const t of texts) {
      const over = Math.max(sr.left - t.x1, sr.top - t.y1, t.x2 - sr.right, t.y2 - sr.bottom);
      if (over > tol && (!worstOut || over > worstOut.over)) {
        worstOut = {text: t.s, over: Math.round(over * 10) / 10};
      }
    }
    if (worstOut) outside.push(worstOut);
    let worstOv = null;
    for (let i = 0; i < texts.length; i++) {
      for (let j = i + 1; j < texts.length; j++) {
        const a = texts[i], b = texts[j];
        const ix = Math.max(0, Math.min(a.x2, b.x2) - Math.max(a.x1, b.x1));
        const iy = Math.max(0, Math.min(a.y2, b.y2) - Math.max(a.y1, b.y1));
        if (ix <= 0 || iy <= 0) continue;
        const base = Math.min(a.w * a.h, b.w * b.h);
        if (base <= 0) continue;
        const ratio = (ix * iy) / base;
        if (ratio > lim && (!worstOv || ratio > worstOv.ratio)) {
          worstOv = {a: a.s, b: b.s, ratio: Math.round(ratio * 1000) / 1000};
        }
      }
    }
    if (worstOv) overlap.push(worstOv);
  }
  return {scanned, outside, overlap};
})()""" % (SVG_OUTSIDE_TOLERANCE_PX, SVG_TEXT_OVERLAP_RATIO)

REDUCED_MOTION_JS = """(() => {
  const prefers = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const animated = [];
  let scanned = 0;
  for (const el of document.querySelectorAll('*')) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    const st = window.getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden') continue;
    scanned += 1;
    const name = st.animationName || 'none';
    const dur = parseFloat(st.animationDuration) || 0;
    if (name !== 'none' && dur > 0.01) {
      animated.push({where: el.getAttribute('data-id') || el.className || el.tagName,
                     name, duration: st.animationDuration});
    }
  }
  return {prefers, scanned, animated: animated.slice(0, 6)};
})()"""

# 业务语义不变量 + 占位符崩坏 + 错误面防泄露探针（防几何满分/内容失明）
SEMANTIC_INTEGRITY_JS = """(() => {
  const placeholders = [];
  const domain = [];
  const errorLeaks = [];
  let scanned = 0;

  const PLACEHOLDER_RE = /\\b(?:undefined|NaN|Infinity)\\b|\\[object Object\\]/;
  const ERROR_LEAK_RE = /Traceback \\(most recent call last\\)|\\b(?:RuntimeError|TypeError|ReferenceError|SyntaxError|JSONDecodeError|KeyError|ValueError|AttributeError|WinError)\\b|File "[^"]+"|\\b[A-Z0-9_]+_API_KEY\\b|Expecting (?:value|property name)|OpenCode Go|DeepSeek|[A-Za-z]:\\\\(?:Users|ai_project|Windows|Program Files)\\\\/i;

  function isVis(el) {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const st = window.getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity) > 0.01;
  }

  function whereOf(el) {
    return el.getAttribute('data-test') || el.getAttribute('data-id') || el.id || el.className || el.tagName;
  }

  // 1) 全页可见叶节点与 SVG text 扫描占位符崩坏（NaN / undefined / Infinity / [object Object]）
  const nodes = document.querySelectorAll('span, b, strong, p, h1, h2, h3, h4, div, td, th, button, a, label, svg text');
  for (const el of nodes) {
    if (!isVis(el)) continue;
    let direct = '';
    for (const n of el.childNodes) {
      if (n.nodeType === 3) direct += n.nodeValue || '';
    }
    const text = direct.trim();
    if (!text) continue;
    scanned += 1;
    const m = text.match(PLACEHOLDER_RE);
    if (m) {
      placeholders.push({where: String(whereOf(el)), token: m[0], text: text.slice(0, 80)});
    }
  }

  // 2) 用户可见错误面（Toast / 错误层 / alert）防内部堆栈、本机路径与第三方通道名泄露
  const errEls = document.querySelectorAll('[data-id="app.toast"], #state-error-title, #state-error-hint, [role="alert"]');
  for (const el of errEls) {
    if (!isVis(el)) continue;
    const text = (el.innerText || el.textContent || '').trim();
    if (!text) continue;
    scanned += 1;
    const m = text.match(ERROR_LEAK_RE);
    if (m) {
      errorLeaks.push({where: String(whereOf(el)), leak: m[0], text: text.slice(0, 100)});
    }
  }

  // 3) 分屏业务语义不变量：站在真实用户角度验证画面不是空壳或错退化
  const screen = document.body.dataset.screen || '';
  if (screen === 'live') {
    scanned += 4;
    const svg = document.querySelector('svg.chart-svg');
    const sr = svg ? svg.getBoundingClientRect() : null;
    const shapes = svg ? svg.querySelectorAll('rect, line, path').length : 0;
    if (!svg || !sr || sr.width < 200 || sr.height < 120 || shapes < 10) {
      domain.push({where: 'chart.svg', detail: `实战屏 K 线图未正常渲染（shapes=${shapes}, size=${sr ? Math.round(sr.width)+'x'+Math.round(sr.height) : 'none'}）`});
    }
    const symEl = document.querySelector('[data-test="session.symbol_label"]');
    const symTxt = (symEl ? symEl.textContent : '').trim();
    if (!symTxt || symTxt === '—') {
      domain.push({where: 'session.symbol_label', detail: `实战屏标的名称为空或占位符（${symTxt || 'empty'}）`});
    }
    const priceEl = document.querySelector('[data-test="status.price"]');
    const priceTxt = (priceEl ? priceEl.textContent : '').trim();
    if (!/\\d/.test(priceTxt)) {
      domain.push({where: 'status.price', detail: `实战屏现价未显示有效数字（${priceTxt || 'empty'}）`});
    }
    const progEl = document.querySelector('[data-test="status.progress"]');
    const progTxt = (progEl ? progEl.textContent : '').trim();
    if (!/\\d/.test(progTxt)) {
      domain.push({where: 'status.progress', detail: `实战屏进度条未显示有效数字（${progTxt || 'empty'}）`});
    }
  } else if (screen === 'settle') {
    scanned += 3;
    const retEl = document.querySelector('[data-test="settle.return"]');
    const retTxt = (retEl ? retEl.textContent : '').trim();
    if (!/\\d/.test(retTxt)) {
      domain.push({where: 'settle.return', detail: `结算屏主收益率未渲染数字（${retTxt || 'empty'}）`});
    }
    const sumEl = document.querySelector('[data-test="settle.summary"]');
    const sumTxt = (sumEl ? sumEl.textContent : '').trim();
    if (!sumTxt || sumTxt === '—') {
      domain.push({where: 'settle.summary', detail: `结算屏摘要为空（${sumTxt || 'empty'}）`});
    }
    const statVals = Array.from(document.querySelectorAll('[data-test="settle.stats"] .v'))
      .map(el => (el.textContent || '').trim())
      .filter(t => /\\d/.test(t));
    if (statVals.length < 4) {
      domain.push({where: 'settle.stats', detail: `结算屏核心统计项有效数字不足（仅 ${statVals.length}/6 项）`});
    }
  }

  return {
    scanned,
    placeholders: placeholders.slice(0, 8),
    errorLeaks: errorLeaks.slice(0, 6),
    domain: domain.slice(0, 8),
  };
})()"""

DEV_TITLE = ("票", "接入", "TODO", "待")


@dataclass
class Finding:
    """一条体验事实。`probe` 是探针名，`where` 是屏/控件，`detail` 必须能指到「哪个控件、什么数」。"""

    probe: str
    severity: str
    where: str
    detail: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"probe": self.probe, "severity": self.severity,
                "where": self.where, "detail": self.detail, "data": self.data}


def worst(findings: list[Finding]) -> str:
    return max((f.severity for f in findings), key=lambda s: _RANK[s], default=LOW)


def highest(findings: list[Finding]) -> list[Finding]:
    """只留下最高那一档：报告里先说「这个问题」，其余当背景。"""
    if not findings:
        return []
    top = worst(findings)
    return [f for f in findings if f.severity == top]


class Probes:
    """一次旅程/审计的探针上下文：装收集器、按需量、累计计数。"""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.measured = 0
        self.skipped = 0
        self.by_probe: dict[str, int] = {}
        self.findings: list[Finding] = []
        try:
            app.eval_js(INSTALL_JS)
            self.ready = True
        except Exception:                     # noqa: BLE001 — 页面还没加载时不算探针失败
            self.ready = False

    def _bump(self, name: str, count: int) -> None:
        n = int(count or 0)
        self.measured += n
        self.by_probe[name] = self.by_probe.get(name, 0) + n

    # -- 基础 5 类（保持 journey.py 100% 兼容） --------------------
    def drain(self) -> None:
        """把 `window` 上攒的错误倒出来。每步跑一次，就能归到「哪一步出的问题」。"""
        if not self.ready:
            self.skipped += 1
            return
        try:
            got = self.app.eval_js(DRAIN_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("js.error", 1)
        for text in got.get("errors") or []:
            self.findings.append(Finding(
                "js.error", HIGH, "page", str(text)[:180], {"kind": "exception"}))
        for text in got.get("consoles") or []:
            self.findings.append(Finding(
                "console.error", HIGH, "page", str(text)[:180], {"kind": "console"}))

    def overflow(self) -> None:
        try:
            got = self.app.eval_js(OVERFLOW_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("layout.overflow", 1)
        scroll, view = int(got.get("scrollWidth") or 0), int(got.get("innerWidth") or 0)
        if view and scroll > view + 1:
            self.findings.append(Finding(
                "layout.overflow", MEDIUM, str(got.get("screen") or "?"),
                f"横向溢出 {scroll - view}px（scrollWidth={scroll} innerWidth={view}）",
                {"scrollWidth": scroll, "innerWidth": view}))
        vscroll, vview = int(got.get("scrollHeight") or 0), int(got.get("innerHeight") or 0)
        if vview and vscroll > vview + 1:
            self.findings.append(Finding(
                "layout.voverflow", LOW, str(got.get("screen") or "?"),
                f"纵向溢出 {vscroll - vview}px（scrollHeight={vscroll} innerHeight={vview}）",
                {"scrollHeight": vscroll, "innerHeight": vview}))

    def hit_sizes(self) -> None:
        try:
            got = self.app.eval_js(HIT_TARGETS_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        rows = got.get("rows") or []
        self._bump("hit.small", int(got.get("scanned") or 0))
        for row in rows:
            if not isinstance(row, dict) or row.get("disabled"):
                continue
            small = min(float(row.get("w") or 0), float(row.get("h") or 0))
            if 0 < small < MIN_HIT_PX:
                self.findings.append(Finding(
                    "hit.small", MEDIUM, str(row.get("id")),
                    f"可点面积 {row.get('w')}x{row.get('h')}，最小边 {small:g}px < {MIN_HIT_PX}px",
                    {"w": row.get("w"), "h": row.get("h")}))

    def text_clip(self) -> None:
        try:
            got = self.app.eval_js(TEXT_CLIP_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        rows = got.get("rows") or []
        self._bump("text.clip", int(got.get("scanned") or 0))
        for row in list(rows)[:MAX_CLIP_FINDINGS]:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "text.clip", MEDIUM, str(row.get("test")),
                f"文字被裁：%r（scrollWidth={row.get('scrollWidth')} > "
                f"clientWidth={row.get('clientWidth')}）" % row.get("shown"),
                dict(row)))

    def dead_controls(self) -> None:
        try:
            got = self.app.eval_js(DEAD_CONTROL_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        rows = got.get("rows") or []
        self._bump("dead.control", int(got.get("scanned") or 0))
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or "")
            if title and any(mark in title for mark in DEV_TITLE):
                self.findings.append(Finding(
                    "dead.control", MEDIUM, str(row.get("id")),
                    "置灰按钮的提示语是开发语气：%r（按钮文案 %r）" % (title, row.get("text")),
                    dict(row)))

    # -- 新增 7 维定量探针（ADR-0032） -----------------------------
    def hit_overlap(self) -> None:
        try:
            got = self.app.eval_js(HIT_OVERLAP_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("hit.overlap", int(got.get("scanned") or 0))
        for row in got.get("rows") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "hit.overlap", HIGH, str(row.get("a")),
                f"按钮与 {row.get('b')} 重叠 {float(row.get('ratio') or 0):.0%}"
                f"（{row.get('ix')}x{row.get('iy')}px）",
                dict(row)))

    def occluded(self) -> None:
        try:
            got = self.app.eval_js(OCCLUDED_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("ui.occluded", int(got.get("scanned") or 0))
        for row in got.get("rows") or []:
            if not isinstance(row, dict):
                continue
            reason = str(row.get("reason") or "")
            if reason == "covered":
                self.findings.append(Finding(
                    "ui.occluded", HIGH, str(row.get("id")),
                    f"可点按钮中心被 {row.get('blocker')} 遮挡（{row.get('cx')},{row.get('cy')}）",
                    dict(row)))
            elif reason == "offscreen_x":
                self.findings.append(Finding(
                    "ui.occluded", MEDIUM, str(row.get("id")),
                    f"可点按钮中心横向落在视口外（cx={row.get('cx')} vw={row.get('vw')}）",
                    dict(row)))
            else:
                self.findings.append(Finding(
                    "ui.occluded", MEDIUM, str(row.get("id")),
                    f"可点按钮中心无命中节点（{row.get('cx')},{row.get('cy')}）",
                    dict(row)))

    def text_overlap(self) -> None:
        try:
            got = self.app.eval_js(TEXT_OVERLAP_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("text.overlap", int(got.get("scanned") or 0))
        for row in got.get("rows") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "text.overlap", HIGH, str(row.get("a")),
                f"文字 {row.get('aText')!r} 与 {row.get('bText')!r} 重叠 "
                f"{float(row.get('ratio') or 0):.0%}",
                dict(row)))

    def font_and_contrast(self) -> None:
        try:
            got = self.app.eval_js(FONT_AND_CONTRAST_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("font.too_small", int(got.get("fontScanned") or 0))
        self._bump("color.contrast", int(got.get("contrastScanned") or 0))
        for row in list(got.get("smallFonts") or [])[:MAX_FONT_FINDINGS]:
            if not isinstance(row, dict):
                continue
            fs = float(row.get("fontSize") or 0)
            self.findings.append(Finding(
                "font.too_small", HIGH if fs < 9.5 else MEDIUM, str(row.get("where")),
                f"字号过小：{fs:g}px < {MIN_FONT_PX}px（{row.get('text')!r}）",
                dict(row)))
        for row in list(got.get("lowContrasts") or [])[:MAX_CONTRAST_FINDINGS]:
            if not isinstance(row, dict):
                continue
            ratio = float(row.get("ratio") or 0)
            floor = float(row.get("floor") or MIN_CONTRAST_NORMAL)
            self.findings.append(Finding(
                "color.contrast", HIGH if ratio < 3.0 else MEDIUM, str(row.get("where")),
                f"对比度不足 {ratio:.2f}:1 < {floor:.1f}:1（{row.get('text')!r}，"
                f"{row.get('fg')} on {row.get('bg')}）",
                dict(row)))

    def semantic_color(self) -> None:
        try:
            got = self.app.eval_js(SEMANTIC_COLOR_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("color.semantic", int(got.get("scanned") or 0))
        for row in got.get("rows") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "color.semantic", HIGH, str(row.get("where")),
                f"涨跌语义色反用：{row.get('text')!r} 用了 {row.get('color')}，"
                f"A 股口径应为 {row.get('expected')}",
                dict(row)))

    def unlabeled_controls(self) -> None:
        try:
            got = self.app.eval_js(UNLABELED_CONTROL_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("ui.unlabeled_control", int(got.get("scanned") or 0))
        for row in got.get("rows") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "ui.unlabeled_control", MEDIUM, str(row.get("where")),
                f"图标/无字按钮缺少 aria-label 或 title（{row.get('w')}x{row.get('h')}）",
                dict(row)))

    def svg_text(self) -> None:
        try:
            got = self.app.eval_js(SVG_TEXT_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("svg.text", int(got.get("scanned") or 0))
        for row in got.get("outside") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "svg.text_outside", MEDIUM, "chart.svg",
                f"K 线 SVG 文字 {row.get('text')!r} 超出画布 {row.get('over')}px",
                dict(row)))
        for row in got.get("overlap") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "svg.text_overlap", HIGH, "chart.svg",
                f"K 线 SVG 文字 {row.get('a')!r} 与 {row.get('b')!r} 重叠 "
                f"{float(row.get('ratio') or 0):.0%}",
                dict(row)))

    def reduced_motion(self) -> None:
        try:
            got = self.app.eval_js(REDUCED_MOTION_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("motion.reduced", int(got.get("scanned") or 0))
        if not got.get("prefers"):
            return
        for row in got.get("animated") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "motion.reduced", HIGH, str(row.get("where")),
                f"prefers-reduced-motion:reduce 下仍存在活跃动画 "
                f"{row.get('name')} ({row.get('duration')})",
                dict(row)))

    def semantic_integrity(self) -> None:
        """业务语义不变量、占位符崩坏与错误面防泄露探针（防几何满分/语义失明）。"""
        try:
            got = self.app.eval_js(SEMANTIC_INTEGRITY_JS) or {}
        except Exception:                     # noqa: BLE001
            self.skipped += 1
            return
        self._bump("semantic.integrity", int(got.get("scanned") or 0))
        for row in got.get("placeholders") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "semantic.placeholder_text", HIGH, str(row.get("where")),
                f"界面可见文本出现崩坏占位符 {row.get('token')!r}（{row.get('text')!r}）",
                dict(row)))
        for row in got.get("errorLeaks") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "semantic.error_hygiene", HIGH, str(row.get("where")),
                f"用户错误提示泄露内部技术细节 {row.get('leak')!r}（{row.get('text')!r}）",
                dict(row)))
        for row in got.get("domain") or []:
            if not isinstance(row, dict):
                continue
            self.findings.append(Finding(
                "semantic.domain_integrity", HIGH, str(row.get("where")),
                str(row.get("detail") or "业务语义退化"),
                dict(row)))

    def screen(self) -> None:
        """一屏落地后量基础 5 类（供 `journey.py` 沿用，零性能退化）。"""
        self.drain()
        self.overflow()
        self.hit_sizes()
        self.text_clip()
        self.dead_controls()

    def audit_all(self, *, include_reduced_motion: bool = False) -> None:
        """运行全部 15 维定量 + 语义体验探针（供 `analysis/ux/audit.py` 与金丝雀）。"""
        self.drain()
        self.overflow()
        self.hit_sizes()
        self.hit_overlap()
        self.occluded()
        self.text_clip()
        self.text_overlap()
        self.font_and_contrast()
        self.semantic_color()
        self.unlabeled_controls()
        self.svg_text()
        self.dead_controls()
        self.semantic_integrity()
        if include_reduced_motion:
            self.reduced_motion()

    def summary(self) -> dict[str, Any]:
        return {"measured": self.measured, "skipped": self.skipped,
                "by_probe": dict(self.by_probe),
                "findings": [f.to_dict() for f in self.findings]}

# -*- coding: utf-8 -*-
"""体验探针：量「顺不顺手」，不量「功能对不对」。

判据分界（`docs/05` §1 只管功能）：

* `accept_v0` 的 39 键问「这个入口在不在、点了值对不对」；
* 这里问「用户看得见吗、点得中吗、点了有反应吗、坏了说人话吗」。

所以探针只读**界面事实**（DOM 几何、计算样式、`window` 上的错误缓冲），
读不到就报 `skipped` 并计数 —— 一条都没量到是探针瞎了，不是体验好
（v1 `ux-journey` 的「量到几个」同一条规矩）。

探针只报事实与严重度，不判红；判红在 `journey.py`：`high` 才翻红。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: PC 上「点得中」的下限（CSS px）。平板 64dp 是 `docs/02` 的事，本期 PC 先行。
MIN_HIT_PX = 24
#: 一屏里最多报几条文字裁切（同一类问题不该刷屏）
MAX_CLIP_FINDINGS = 5
#: 文字裁切判定留的余量：1px 的 `scrollWidth` 抖动不算
CLIP_TOLERANCE_PX = 1

HIGH, MEDIUM, LOW = "high", "medium", "low"
_RANK = {HIGH: 3, MEDIUM: 2, LOW: 1}

#: 装一次就够的错误收集器：`error` / `unhandledrejection` / `console.error`。
#: 页面加载阶段的错误收不到（装的时候已经过了），所以报告里叫 `after_load`，不冒充全量。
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

#: 量可点面积只看**当前屏上可见**的按钮：整页 `[data-id]` 里混着画布与面板容器。
#: 返回 `{scanned, rows}` —— `measured` 要报「量了几个控件」，不是「调了几次探针」。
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

#: 置灰按钮 + 带「票 / 接入 / TODO」字样的 title：开发语言漏到了用户界面。
#: 只报**看得见**的（有面积），隐藏区的置灰按钮不算用户会遇到的东西。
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
    """一次旅程的探针上下文：装收集器、按需量、累计计数。"""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.measured = 0
        self.skipped = 0
        self.findings: list[Finding] = []
        try:
            app.eval_js(INSTALL_JS)
            self.ready = True
        except Exception:                     # noqa: BLE001 — 页面还没加载时不算探针失败
            self.ready = False

    # -- 收集 -----------------------------------------------------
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
        self.measured += 1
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
        self.measured += 1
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
        self.measured += int(got.get("scanned") or 0)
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
        self.measured += int(got.get("scanned") or 0)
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
        self.measured += int(got.get("scanned") or 0)
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or "")
            if title and any(mark in title for mark in DEV_TITLE):
                self.findings.append(Finding(
                    "dead.control", MEDIUM, str(row.get("id")),
                    "置灰按钮的提示语是开发语气：%r（按钮文案 %r）" % (title, row.get("text")),
                    dict(row)))

    def screen(self) -> None:
        """一屏落地后量全套（贵一点，只在 `shot` 步骤与旅程末尾跑）。"""
        self.drain()
        self.overflow()
        self.hit_sizes()
        self.text_clip()
        self.dead_controls()

    def summary(self) -> dict[str, Any]:
        return {"measured": self.measured, "skipped": self.skipped,
                "findings": [f.to_dict() for f in self.findings]}

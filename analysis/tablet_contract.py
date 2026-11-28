# -*- coding: utf-8 -*-
"""平板契约：把「放到平板上是不是 OK」写成一组纯函数判据。

两个环共用这里的判据（`analysis/tests/test_tablet_contract.py` 的 sim 环、`analysis/tablet_lab.py`
的 device 环），所以「PC 上绿」与「真机上绿」判的是同一件事，不是两套标准。

输入是 `analysis/tablet_probe.js` 的返回值（一个 dict），输出是 `(failures, notes)`：
`failures` 是红，`notes` 是警告（例如「这条欠账已经还清，可以从 allowlist 删掉」）。

阈值来源分两类，别混：

* **有 CSS 变量的**（主图/量窗/副图三级下限 `--chart-main-min/-vol-min/-sub-min`）从探针读回的
  computed 值比，**不在本文件里抄数字** —— 抄一份就多一个真值（`docs/02` §2.1 与评审 S1）。
* **没有变量的**（操作按钮 104×68、触控命中 48）是 `docs/02` §2 表里的产品口径，只能写成常量，
  并在常量旁注明出处。改口径就改这两行 + 文档。
"""
from __future__ import annotations

from typing import Any, Iterable

#: `docs/02` §2「操作按钮：高 68px，宽 ≥104px」（平板）。PC 那列是 56 / 86，别混。
ACT_MIN_W = 104.0
ACT_MIN_H = 68.0
#: `docs/02` §2「触控命中 ≥48px」。
HIT_MIN = 48.0
#: `chart.js` 的 `MAX_DPR`：2.5 倍屏只按 2 倍光栅化（票 05 的成本封顶）。
DPR_CAP = 2.0
#: 浮点容差：`getBoundingClientRect` 在 DPR 2.5 下会出现 .2/.4 的尾巴，1px 以内不算问题。
EPS = 0.6

FLOORS = (("main", "mainMin", "主图"), ("vol", "volMin", "量窗"), ("sub", "subMin", "副图"))


def _f(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def floors(probe: dict[str, Any]) -> dict[str, float | None]:
    """三个下限的当前值（CSS 变量 → 数字）。外部想打印就用它，别再解析一遍。"""
    css = probe.get("css") or {}
    return {key: _f(css.get(csskey)) for key, csskey, _ in FLOORS}


def failures(probe: dict[str, Any], *,
             allow_small: Iterable[str] = (),
             require_fit: bool = True,
             require_chart: bool = True,
             require_scale: bool = True,
             require_bar_in_view: bool = True) -> list[str]:
    """一层视口下「不合格」的清单。空列表 = 这一层通过。

    `require_fit=True` 要求整屏不滚（平板基线的口径）；放不下的层（`docs/02` §2.1 最后一行）
    传 `False`，此时只要求滚得到日期轴。`require_chart` 在首页关掉（首页没有图表，三个面板读回
    null 是正常的，不是红）；`require_scale` 同样只在训练屏有意义。
    """
    out: list[str] = []
    vp = probe.get("vp") or {}
    doc = probe.get("doc") or {}
    panes = probe.get("panes") or {}
    css = floors(probe)
    allow = {str(x) for x in allow_small}
    tag = "%sx%s" % (vp.get("w"), vp.get("h"))

    if require_chart:
        for key, _csskey, label in FLOORS:
            got, floor = _f(panes.get(key)), css.get(key)
            if got is None:
                out.append("%s：%s没画出来（panes.%s=null）" % (tag, label, key))
            elif floor is None:
                out.append("%s：读不到 %s 的 CSS 下限（样式表没加载？）" % (tag, label))
            elif got < floor - EPS:
                out.append("%s：%s只剩 %.1f（下限 %.0f，差 %.1f）"
                           % (tag, label, got, floor, floor - got))

        axis = probe.get("axis")
        if not axis:
            out.append("%s：没有日期轴（K 线没画出来）" % tag)
        elif _f(axis.get("bottom")) is not None and _f(axis.get("bottom")) > vp.get("h", 0) + EPS:
            out.append("%s：日期轴底边 %.1f 在视口 %s 之外" % (tag, axis["bottom"], vp.get("h")))

    if require_fit:
        if _f(doc.get("sh")) > _f(doc.get("ch")) + 1.0:
            out.append("%s：整页溢出 %s px（高 %s > 视口 %s）"
                       % (tag, doc["sh"] - doc["ch"], doc["sh"], doc["ch"]))
        screen = probe.get("screen") or {}
        if screen.get("scrollH") and screen["scrollH"] > screen["clientH"] + 1.0:
            out.append("%s：%s 屏自己滚了 %s px（基线要求不滚）"
                       % (tag, screen.get("name"), screen["scrollH"] - screen["clientH"]))

    if _f(doc.get("sw")) is not None and _f(doc.get("sw")) > _f(doc.get("cw")) + EPS:
        out.append("%s：横向溢出 %s px" % (tag, doc["sw"] - doc["cw"]))

    bar = probe.get("actionBar")
    if require_chart:  # 首页本来就没有操作条；只有训练屏才要求「操作条整条在视口里」
        if not bar:
            out.append("%s：训练屏没有操作条" % tag)
        elif bar["bottom"] > vp.get("h", 0) + EPS or bar["top"] < -EPS:
            out.append("%s：操作条 %.1f..%.1f 不在视口 0..%s"
                       % (tag, bar["top"], bar["bottom"], vp.get("h")))

    # 下单框 / 确认框 / 气泡开着的时候，操作条被挡住是**用户正在用那个浮层**，不是缺陷。
    # 这时只保留尺寸判据（104×68），停掉「点得准」那一条。
    modal = bool(probe.get("overlays"))
    if modal:
        require_bar_in_view = False

    for t in probe.get("targets") or []:
        tid = str(t.get("id"))
        if t.get("inBar"):
            if t.get("w", 0) < ACT_MIN_W - EPS or t.get("h", 0) < ACT_MIN_H - EPS:
                out.append("%s：操作按钮 %s 只有 %sx%s（口径 %dx%d）"
                           % (tag, tid, t.get("w"), t.get("h"), ACT_MIN_W, ACT_MIN_H))
            if require_bar_in_view:
                if not t.get("inView"):
                    out.append("%s：操作按钮 %s 不在视口里（点不到）" % (tag, tid))
                elif t.get("hit") != "ok":
                    out.append("%s：操作按钮 %s 点不准（%s）" % (tag, tid, t.get("hit")))
        if t.get("small") and tid not in allow:
            out.append("%s：%s 只有 %sx%s，触控命中 < %.0f（未登记）"
                       % (tag, tid, t.get("w"), t.get("h"), HIT_MIN))

    if require_scale:
        got, dpr = _f(probe.get("renderScale")), _f(vp.get("dpr"))
        if got is None:
            out.append("%s：读不到 data-render-scale（图表没画？）" % tag)
        elif dpr is not None and abs(got - min(dpr, DPR_CAP)) > 1e-6:
            out.append("%s：光栅比例 %s ≠ min(dpr %s, 上限 %s)"
                       % (tag, got, dpr, DPR_CAP))
    return out


def notes(probe: dict[str, Any], *, allow_small: Iterable[str] = ()) -> list[str]:
    """不红但要说一声的：欠账仍在、欠账已还清、字体口径、可滚动层的滚动量。"""
    out: list[str] = []
    allow = {str(x) for x in allow_small}
    small_ids = {str(t.get("id")) for t in (probe.get("targets") or []) if t.get("small")}
    still = sorted(small_ids & allow)
    gone = sorted(allow - {str(t.get("id")) for t in (probe.get("targets") or [])})
    if still:
        out.append("触控欠账仍在 %d 项：%s" % (len(still), "、".join(still[:8])))
    if gone:
        out.append("allowlist 里这些这一屏见不到（换屏或已修，可从表里删）：%s"
                   % "、".join(gone[:8]))
    fonts = probe.get("fonts") or {}
    act = _f(fonts.get("act"))
    if act is not None and act < 16.0 - 0.5:
        out.append("操作按钮文字 %.1fpx（`docs/02` §2 口径 16px）" % act)
    screen = probe.get("screen") or {}
    if screen.get("scrollH") and screen["scrollH"] > screen["clientH"] + 1.0:
        out.append("%s 屏要滚 %d px（放不下三级下限时的合法退路）"
                   % (screen.get("name"), screen["scrollH"] - screen["clientH"]))
    return out


def bar_reachable(states: Iterable[dict[str, Any]],
                  deferred: Iterable[str] = ()) -> tuple[list[str], list[str]]:
    """操作条横向溢出时的合法退路：**每个按钮至少在某一档滚动位置下点得到**。

    触屏下操作条放不下就横向滚（`styles.css`：`body[data-touch="true"] .action-bar{overflow-x:auto}`），
    所以「这一屏量到的 1x 在视口外」不等于点不到 —— 用户划一下就出来了。竖屏（非基线）走这条，
    台阶是「划得出来」，不是「必须一眼全在」。传进来的是同一条条不同 `scrollLeft` 的几份读数。

    返回 `(够不着的, 其中已登记欠账的)`；两者之差就是真红。登记见 `analysis/tablet_allowlist.json`
    的 `deferred` 段。
    """
    states = [s for s in states if s]
    if not states:
        return [], []
    missing: set[str] = set()
    first = states[0]
    for target in first.get("targets") or []:
        if not target.get("inBar"):
            continue
        tid = str(target.get("id"))
        if any(t.get("inView") and t.get("hit") == "ok"
               for state in states
               for t in (state.get("targets") or [])
               if str(t.get("id")) == tid):
            continue
        missing.add(tid)
    known = {str(x) for x in deferred}
    return sorted(missing - known), sorted(missing & known)


def summary(probe: dict[str, Any]) -> dict[str, Any]:
    """报告里存的那一小段（别把整个 probe 塞进报告：它会随屏幕长大）。"""
    vp = probe.get("vp") or {}
    panes = probe.get("panes") or {}
    return {"viewport": {"w": vp.get("w"), "h": vp.get("h"), "dpr": vp.get("dpr")},
            "screen": (probe.get("screen") or {}).get("name"),
            "panes": panes, "floors": floors(probe),
            "axis_bottom": (probe.get("axis") or {}).get("bottom"),
            "doc": {"h": (probe.get("doc") or {}).get("sh"),
                    "viewport_h": (probe.get("doc") or {}).get("ch")},
            "render_scale": probe.get("renderScale"),
            "touch": probe.get("touch"),
            "targets": {"total": len(probe.get("targets") or []),
                        "small": sorted(t["id"] for t in (probe.get("targets") or [])
                                        if t.get("small")),
                        "in_bar": [{"id": t.get("id"), "w": t.get("w"), "h": t.get("h"),
                                    "inView": t.get("inView"), "hit": t.get("hit")}
                                   for t in (probe.get("targets") or []) if t.get("inBar")]}}

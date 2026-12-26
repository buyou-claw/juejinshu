# -*- coding: utf-8 -*-
"""体验旅程门：**一个人**从打开程序到练完退出，中途不许跳步、不许拿命令代替点击。

```powershell
python analysis\\journey.py                 # 三条旅程全跑（约 90 s），报告 analysis/reports/journey.json
python analysis\\journey.py --only first_run  # 只跑一条
python analysis\\journey.py --teeth         # 证明这座门有牙齿：故意写错一条期望，必须变红
python analysis\\journey.py --list --headed  # 看有哪些旅程；--headed 时能看见窗口
```

它和 `accept_v0` 的分工（`docs/07` 有全表）：

| | `accept_v0`（39 键） | 本文件（体验旅程） |
|---|---|---|
| 问题 | 这个入口在不在、点了值对不对 | 用户看得见吗、点得中吗、点了有反应吗、坏了说人话吗 |
| 断言 | `data-test` 的**值** + 快照状态 | `data-test` 的**可见/可点/文案** + 探针读数 |
| 规模 | 39 键、8 周期、29 指标、四向下单 | 3 条真人路径，每步只做一件人也会做的事 |
| 判红 | 任一键没实测 | 步骤失败或探针给出 `high` |

**不抄第二份口径**：宿主还是 `analysis/uiapp.py`（真内核 + headless Edge + CDP），
旅程是数据（`analysis/ux/journeys/*.json`），加一条旅程 = 加一个 json。

判红只认 `high`（死路、异常、控制台红字）；`medium/low`（可点面积小、文字被裁、溢出）
照常打印并计数 —— 体验债要记账，但不该把「能用」判成「不能用」。
"""
from __future__ import annotations

import argparse
import json
import math
import random
import shutil
import sys
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8")

from analysis import uiapp                     # noqa: E402
from analysis.ux import probe as probe_mod     # noqa: E402

JOURNEY_DIR = ROOT / "analysis" / "ux" / "journeys"
REPORT_DEFAULT = ROOT / "analysis" / "reports" / "journey.json"
SHOT_DIR = ROOT / "analysis" / "reports" / "journey"
VERSION = "1.0"

#: 步骤类型清单：`run_step` 只认这些；`analysis/tests/test_journey_specs.py` 拿它验旅程数据。
#: 加一种步骤 = 在这里加一个名字 + 在 `run_step` 里加一条分支，别在 json 里写没实现的 op。
KNOWN_OPS = ("wait_screen", "wait_phase", "expect_text", "expect_eval", "expect_visible",
             "expect_disabled", "expect_snapshot", "click", "double_click", "click_chart",
             "repeat_click", "right_click_menu", "fill", "press", "commit_value", "shot", "probe",
             # P2：触摸手势（`adr/0018`）。鼠标模式下它们是「手指才做得到」的动作，
             # 真机/模拟平板上就是一次真触摸；PC 上跑 `journey.py` 的旅程不会用到它们。
             "long_press", "touch_drag", "touch_tap", "touch_press", "touch_move",
             "touch_release", "pinch")

#: **只读**的断言通道：读内核快照里的一个值（`accept_v0` 也是这么读的）。
#: 它不驱动任何东西 —— 用户路径上的每个动作仍然必须是点击。
READ_ONLY_OPS = ("expect_snapshot",)

#: 只给收尾/清场用的**非界面**入口。旅程里出现它就是在绕过用户路径
#: （`test_journey_specs.py` 会红）—— 用户的点击必须是唯一驱动力。
OFF_UI_OPS = ("command",)


class StepFail(AssertionError):
    """一步失败：`detail` 要写清「哪一步、期望什么、实际什么」。"""


class LibMissing(RuntimeError):
    """`--lib` 指了一个没有 `coverage.db` 的目录：这是环境错误，不是产品红。"""


class EnvFail(RuntimeError):
    """跑着跑着内核/浏览器没了：环境红（退出 2），不是产品红。

    为什么要单独一类：`repeat_click` 推 299 下时内核若被杀，页面还在、鼠标还点得动，
    但进度永远不走 —— 没有这条判断就要干等到 240 s 超时才失败（实测过一次）。
    """


# --------------------------------------------------------------------- 读数

def screen(app: uiapp.App) -> str:
    return str(app.eval_js("document.body.dataset.screen") or "")


def theme_name(app: uiapp.App) -> str:
    return str(app.eval_js("document.body.dataset.theme") or "")


def txt(app: uiapp.App, key: str) -> str:
    """一次 eval 读一个 `data-test` 的文本（不要求可见：toast 这类默认 hidden）。"""
    got = app.eval_js(
        "(() => { const el = document.querySelector('[data-test=\"%s\"]');"
        " return el ? (el.textContent || '').trim() : ''; })()" % key)
    return str(got or "")


def expect(cond: Any, detail: str) -> None:
    if not cond:
        raise StepFail(detail)


def eval_text(app: uiapp.App, js: str) -> str:
    """一条 eval 的读数 → 可比对的字符串。

    JS 的 true/false 落到 Python 是 True/False：先归一，免得写 `"equals": "true"` 的人踩空。
    注意别用 `raw or ""`：JS 的 0 会被当成空值（实测踩过）。
    """
    raw = app.eval_js(js)
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if raw is None:
        return ""
    return str(raw).strip()


def _dedupe(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一个控件同一句话只报一条：探针在多屏重复量，账不能越量越多。"""
    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, Any]] = []
    for finding in findings:
        key = (finding["probe"], finding["where"], finding["detail"])
        if key in seen:
            continue
        seen.add(key)
        out.append(finding)
    return out


def _match(got: str, step: dict[str, Any]) -> bool:
    if "equals" in step:
        return got.strip() == str(step["equals"]).strip()
    return str(step["contains"]) in got


# --------------------------------------------------------------------- 谓词

def predicate(app: uiapp.App, until: dict[str, Any]) -> Callable[[], bool]:
    """`until` 只支持单键，够用且不会写出「两个条件哪个先到」的歧义。"""
    if "screen" in until:
        want = str(until["screen"])
        return lambda: screen(app) == want
    if "phase" in until:
        want = str(until["phase"])
        return lambda: str(app.snapshot().get("phase")) == want
    if "visible" in until:
        ident = str(until["visible"])
        return lambda: app.visible(ident)
    if "eval" in until:
        js = str(until["eval"])
        return lambda: bool(app.eval_js(js))
    if "text" in until:
        key = str(until["text"])
        return lambda: _match(txt(app, key), until)
    raise StepFail("until 里没有任何可用谓词：%r" % (until,))


def wait_predicate(app: uiapp.App, until: dict[str, Any], timeout: float,
                   what: str) -> float:
    """等谓词成真，返回耗时（秒）；超时抛 `StepFail`（带期望与实际屏/文案）。

    长的等待里每 ~1 s 探一次活体：内核被杀时**立刻**判环境红，别干等满超时。
    """
    started = time.perf_counter()
    check = predicate(app, until)
    deadline = started + timeout
    next_probe = started + 1.0
    while time.perf_counter() < deadline:
        if check():
            return time.perf_counter() - started
        if time.perf_counter() >= next_probe:
            next_probe += 1.0
            dead = _dead_reason(app)
            if dead:
                raise EnvFail("等「%s」时 %s" % (what, dead))
        time.sleep(0.02)
    raise StepFail("%s：%.1fs 内没等到 %r（现在 screen=%r theme=%r）"
                   % (what, timeout, until, screen(app), theme_name(app)))


# --------------------------------------------------------------------- 步骤

def _dead_reason(app: uiapp.App) -> str | None:
    """浏览器/内核是不是**不可用**了（掉线或卡死）。

    与 `accept_v0.browser_broken` 同一口径：机器忙时 headless Edge 会被饿到几十秒不响应，
    点什么都「没反应」。把它算成产品红，等于用机器的忙闲给产品判死刑 —— 那是环境红（退出 2）。
    """
    browser = getattr(app, "cdp", None)
    broken = getattr(browser, "broken", None)
    if broken:
        return str(broken)
    # 先看内核：页面是内核给的静态文件，内核死了页面还在，`1+1` 照样算得动。
    # 只查浏览器会漏掉「内核没了但鼠标还点得动」这种最坑的状态（实测挂过 240 s 超时）。
    alive = getattr(app, "alive", None)
    if callable(alive) and not alive():
        return "内核进程已经退出"
    started = time.perf_counter()
    try:
        app.eval_js("1 + 1")
    except Exception as exc:                              # noqa: BLE001
        return "页面无响应：%s: %s" % (type(exc).__name__, exc)
    if time.perf_counter() - started > 5.0:
        return "页面卡了 %.1f s（1+1 都要这么久）" % (time.perf_counter() - started)
    return None


def _note_retries(app: uiapp.App, probes: probe_mod.Probes, ident: str,
                  before: int) -> None:
    """这一步里宿主替用户收过浮层：记到**具体哪个控件**上，别只报一句「有 1 次」。

    实测（2026-11-24）：点 `settle.csv` 出的 toast 会盖住 `settle.again`，
    真人下一次点会落在 toast 上。不点名就说不出该改哪里。
    """
    now = int(getattr(app, "retries", 0) or 0)
    if now <= before:
        return
    probes.findings.append(probe_mod.Finding(
        "click.obstructed", probe_mod.MEDIUM, ident,
        "点 %s 时被浮层挡住，宿主收起浮层后才点中（%d 次）" % (ident, now - before),
        {"retries": now - before}))


#: 「等了多少毫秒」超过这条线就记一条 `medium`：等终态本身合规，但**等很久**说明界面
#: 追不上（或那一步本来就在等一张慢网络），是信号不是结论（`docs/05` §8）。
SLOW_WAIT_MS = 400


def _note_slow_wait(probes: probe_mod.Probes, op: str, target: str, waited: int) -> None:
    """等终态等了很久 → 记一条 `medium`（不翻红）。"""
    if waited <= SLOW_WAIT_MS:
        return
    probes.findings.append(probe_mod.Finding(
        "expect.slow", probe_mod.MEDIUM, target,
        "%s 等了 %d ms 才等到终态（阈值 %d ms）" % (op, waited, SLOW_WAIT_MS),
        {"waited_ms": waited, "op": op}))


def _capture_failure(app: uiapp.App, ctx: dict[str, Any], spec: dict[str, Any],
                     stamp: str, index: int) -> None:
    """失败现场（`docs/07` §4）：一张按**步号**命名的截图 + 一份内核快照现场。

    为什么要有：报告里只有一行字（第几步、断言原文、实际值），人要能回头看见**那一刻**的屏。
    截图走 `ctx["shots"]`，于是和 `shot` 步骤同一套落盘规则（`<报告目录>/<时间戳>/`）；
    快照走 `App.diagnostics`（`docs/05` §6 的五件），落在同一时间戳下的子目录里。

    **证据不是判据**：哪一件拍不下来都只丢那一件，绝不改 `status`。
    """
    try:
        ctx["shots"].append(Path(app.shot("fail-step-%02d" % index)))
    except Exception:                                        # noqa: BLE001
        pass
    try:
        app.diagnostics(SHOT_DIR / stamp / spec["name"], shot="fail-step-%02d" % index)
    except Exception:                                        # noqa: BLE001
        pass


def wait_read(read: Any, ok: Any, ms: float, what: str) -> tuple[Any, int]:
    """反复 `read()` 直到 `ok(值)` 成真或到 `ms` 截止；返回 `(最后读到的值, 实测等了几毫秒)`。

    这是「**等状态到达**」，不是「断言重试」（`docs/05` §8 的分界）：断言仍然只有一次
    判定 —— 循环只负责把「界面追上内核」的那一拍等出来，超时了就带着最后读到的值判红，
    一次都不吞。`expect_text` / `expect_eval` / `expect_snapshot` 三处共用这一份，
    别各自再写一个 deadline 循环（评审 B10 / A5）。
    """
    started = time.perf_counter()
    deadline = started + max(0.0, float(ms))
    while True:
        got = read()
        if ok(got) or time.perf_counter() >= deadline:
            return got, int((time.perf_counter() - started) * 1000)
        time.sleep(0.05)


def _target_of(step: dict[str, Any]) -> str:
    target = str(step.get("id") or step.get("selector") or "").strip()
    expect(target, "步骤缺少 id 或 selector：%r" % (step,))
    return target


def _chart_xy(app: uiapp.App, step: dict[str, Any], suffix: str = "") -> tuple[float, float]:
    """画布上的一对屏幕坐标：`rx/ry`（比例，相对 `svg.chart-svg`）+ `dx/dy`（像素补正）。

    比例口径与 `accept_v0._chart_xy` 同一套（取 `svg.chart-svg` 的盒子，不取整块 wrap ——
    后者会把点落到坐标轴上）。`dx/dy` 是 P2 加的：画线的落点在**准星**上（指尖上方 56px），
    旅程要选/拖那条线时得按像素补回去，否则点在线上方 56px 的空处。
    """
    box = app.eval_js(
        "(() => {const svg = document.querySelector('svg.chart-svg');"
        " if (!svg) return null; const r = svg.getBoundingClientRect();"
        " return {x: r.left, y: r.top, w: r.width, h: r.height}; })()")
    expect(box, "找不到 svg.chart-svg（拿不到绘图区）")
    x = box["x"] + box["w"] * float(step.get("rx" + suffix, step.get("rx", 0.5)))
    y = box["y"] + box["h"] * float(step.get("ry" + suffix, step.get("ry", 0.3)))
    return x + float(step.get("dx" + suffix, 0) or 0), y + float(step.get("dy" + suffix, 0) or 0)


def _point_xy(app: uiapp.App, step: dict[str, Any], suffix: str = "") -> tuple[float, float]:
    js_key = "to_js" if suffix == "1" else "from_js"
    dx = float(step.get("dx" + suffix, 0) or 0)
    dy = float(step.get("dy" + suffix, 0) or 0)
    if step.get(js_key):
        got = app.eval_js(str(step[js_key]))
        expect(
            isinstance(got, (list, tuple))
            and len(got) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(float(v)) for v in got),
            "%s 没算出两个有效坐标：%r" % (js_key, got),
        )
        return float(got[0]) + dx, float(got[1]) + dy
    target = step.get("id" + suffix) or step.get("selector" + suffix)
    if target and step.get("rx" + suffix) is None:
        box = app.bounding_box(str(target))
        expect(box and box.get("width", 0) > 0 and box.get("height", 0) > 0,
               "找不到可视目标：%s" % target)
        return (
            float(box["x"]) + float(box["width"]) / 2.0 + dx,
            float(box["y"]) + float(box["height"]) / 2.0 + dy,
        )
    return _chart_xy(app, step, suffix)


def _dest_xy(app: uiapp.App, step: dict[str, Any],
             x0: float, y0: float) -> tuple[float, float]:
    """统一解析触摸手势的终点坐标（`touch_drag` / `touch_move` 共用）。"""
    if any(step.get(k) is not None for k in ("to_js", "rx1", "ry1", "id1", "selector1")):
        return _point_xy(app, step, "1")
    if step.get("dx1") is not None or step.get("dy1") is not None:
        return x0 + float(step.get("dx1", 0) or 0), y0 + float(step.get("dy1", 0) or 0)
    if any(step.get(k) is not None for k in ("from_js", "id", "selector", "rx", "ry")):
        return _point_xy(app, step)
    return x0 + float(step.get("dx", 0) or 0), y0 + float(step.get("dy", 0) or 0)


def _until_before(app: Any, step: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """动作前先验一次 `until`：避免「动作前条件已成立」的空转通过。"""
    until = dict(step.get("until") or {})
    if not until:
        return {}, False
    check = predicate(app, until)
    return until, bool(check())


def _finish_until(app: Any, probes: Any, until: dict[str, Any], already: bool,
                  ms: float, ctx_label: str, target: str,
                  plain: str, done_msg: str) -> str:
    if not until:
        return plain
    waited = wait_predicate(app, until, ms, ctx_label)
    if already:
        probes.findings.append(probe_mod.Finding(
            "click.noop", probe_mod.MEDIUM, target,
            "动作之前条件就已成立：这一下没有任何可观察的变化", {"until": until}))
        return plain + "（动作前条件已成立，无可见变化）"
    return done_msg % (waited * 1000)


def _release_held_touch(app: Any, ctx: dict[str, Any]) -> None:
    """Release any held touch so `JJS.holdRender` cannot stay frozen across failure capture."""
    if not ctx.get("touch_held"):
        return
    ctx["touch_held"] = False
    ctx.pop("touch_pos", None)
    try:
        app.touch_release()
    except Exception:                                      # noqa: BLE001
        try:
            app.eval_js("window.JJS && JJS.holdRender && JJS.holdRender(false)")
        except Exception:                                  # noqa: BLE001
            pass


def run_step(app: uiapp.App, probes: probe_mod.Probes, step: dict[str, Any],
             ctx: dict[str, Any]) -> str:
    """执行一步，返回一句人话；失败抛 `StepFail`。"""
    op = str(step.get("op") or "")
    ms = float(step.get("ms") or 8000) / 1000.0
    if op not in KNOWN_OPS:
        raise StepFail("旅程里写了没实现的 op=%r（可用：%s）" % (op, "、".join(KNOWN_OPS)))

    if op == "wait_screen":
        waited = wait_predicate(app, {"screen": step.get("screen")}, ms, "等屏幕")
        return "屏幕 %s（%.0f ms）" % (step.get("screen"), waited * 1000)

    if op == "wait_phase":
        waited = wait_predicate(app, {"phase": step.get("phase")}, ms, "等阶段")
        return "阶段 %s（%.0f ms）" % (step.get("phase"), waited * 1000)

    if op == "expect_text":
        key = str(step["test"])
        got, waited = wait_read(lambda: txt(app, key), lambda text: bool(text) and _match(text, step),
                                ms, key)
        ctx["waited_ms"] = waited
        want = step.get("equals", step.get("contains"))
        expect(got and _match(got, step),
               "%s：%.1fs 内没等到 %r，实际 %r" % (key, ms, want, got))
        _note_slow_wait(probes, "expect_text", key, waited)
        return "%s = %r（等 %d ms）" % (key, got[:40], waited)

    if op == "expect_eval":
        # **等到截止时间**，不是只读一次：界面每 250 ms 才换一帧快照，命令之后立刻读
        # 常常还是上一帧（票 11 实测：画完线 30 ms 后读 `chart.drawings` 仍是空表）。
        # 语义是「等状态到达」，不是「断言重试」—— 分界与边界写在 `docs/05` §8。
        js = str(step["js"])

        def matched(got: str) -> bool:
            if "equals" in step:
                return got == str(step.get("equals")).strip()
            return str(step.get("contains", "")) in got

        got, waited = wait_read(lambda: eval_text(app, js), matched, ms, js)
        ctx["waited_ms"] = waited
        want = step.get("equals", step.get("contains", ""))
        expect(matched(got), "%s：%.1fs 内没等到 %r，实际 %r" % (js, ms, want, got))
        _note_slow_wait(probes, "expect_eval", js[:40], waited)
        return "%s = %r（等 %d ms）" % (js[:32], got[:40], waited)

    if op == "expect_visible":
        ident = _target_of(step)
        expect(app.visible(ident), "%s：期望可见，实际看不见" % ident)
        return "%s 可见" % ident

    if op == "expect_disabled":
        ident = _target_of(step)
        got = app.eval_js(
            "(() => { const el = document.querySelector(%s);"
            " return el ? !!el.disabled : null; })()" % json.dumps(uiapp._pick(ident)))
        expect(got is True, "%s：期望置灰（disabled），实际 %r" % (ident, got))
        return "%s 置灰" % ident

    if op == "expect_snapshot":
        # 只读断言：路径按点分（`chart.ruler` / `session.total`），支持 truthy / len_gt / equals
        path = str(step["path"])

        def read_node() -> Any:
            node: Any = app.snapshot()
            for part in path.split("."):
                node = node.get(part) if isinstance(node, dict) else None
                if node is None:
                    break
            return node

        def accept(got: Any) -> bool:
            ok = True
            if step.get("truthy"):
                ok = bool(got)
            if "len_gt" in step:
                ok = ok and isinstance(got, (list, dict, str)) and len(got) > int(step["len_gt"])
            if "equals" in step:
                ok = ok and got == step["equals"]
            if "contains" in step:
                ok = ok and str(step["contains"]) in json.dumps(got, ensure_ascii=False)
            return ok

        got, waited = wait_read(read_node, accept, ms, path)
        ctx["waited_ms"] = waited
        expect(accept(got), "快照 %s：期望 %r，实际 %r"
               % (path, step.get("equals", step.get("contains", step.get("len_gt"))), got))
        _note_slow_wait(probes, "expect_snapshot", path, waited)
        return "快照 %s = %r（等 %d ms）" % (
            path, got if not isinstance(got, (list, dict)) else "...", waited)

    if op in ("click", "double_click"):
        ident = _target_of(step)
        expect(app.exists(ident), "%s：点之前就不存在" % ident)
        until = dict(step.get("until") or {})
        check = predicate(app, until) if until else None
        # 「点之前条件就已成立」= 这一下点击什么都没证明（empty_state 的「重试」就是这种）：
        # 不判红，但要记账，别让一次空点击冒充「有反应」。
        already = bool(check()) if check is not None else False
        before = int(getattr(app, "retries", 0) or 0)
        is_dbl = op == "double_click"
        (app.double_click if is_dbl else app.click)(ident)
        ctx["clicks"] += 2 if is_dbl else 1
        _note_retries(app, probes, ident, before)
        verb = "双击" if is_dbl else "点"
        if check is not None:
            waited = wait_predicate(app, until, ms, "%s %s 之后" % (verb, ident))
            if already:
                probes.findings.append(probe_mod.Finding(
                    "click.noop", probe_mod.MEDIUM, ident,
                    "点之前条件就已成立：这一下没有任何可观察的变化", {"until": until}))
                return "%s %s（点前条件已成立，无可见变化）" % (verb, ident)
            if waited > 1.2:
                probes.findings.append(probe_mod.Finding(
                    "feedback.slow", probe_mod.MEDIUM, ident,
                    "点了 %.1fs 界面才有变化（阈值 1.2s）" % waited,
                    {"ms": round(waited * 1000)}))
            return "%s %s → %.0f ms 生效" % (verb, ident, waited * 1000)
        return "%s %s" % (verb, ident)

    if op == "repeat_click":
        # 推 300 根这类重复动作：仍然是**一次一次真点**，只是写成一个步骤，
        # 报告里照样算进点击次数（预算按真实点击数判）。
        ident = _target_of(step)
        times = int(step["times"])
        every = float(step.get("every_ms") or 12) / 1000.0
        until = dict(step.get("until") or {})
        check = predicate(app, until) if until else None
        for index in range(times):
            expect(app.exists(ident), "%s：循环里不存在了" % ident)
            before = int(getattr(app, "retries", 0) or 0)
            app.click(ident)
            ctx["clicks"] += 1
            _note_retries(app, probes, ident, before)
            if index and index % 25 == 0:
                dead = _dead_reason(app)
                if dead:
                    raise EnvFail("推第 %d 下时 %s" % (index, dead))
            if every:
                time.sleep(every)
        if check is not None:
            # 连点 N 下之后的等待预算按点击数给：慢机上一次点击 1.2 s 的话，299 下本身就要 6 分钟，
            # 用固定的 240 s 会把「慢」判成「没到位」（2026-11-28 的 full_cycle 就这么红过）。
            wait_ms = max(ms, times * 1.5)
            waited = wait_predicate(app, until, wait_ms, "点 %s ×%d 之后" % (ident, times))
            return "点 %s ×%d → %.1fs 到位" % (ident, times, waited)
        return "点 %s ×%d" % (ident, times)

    if op == "click_chart":
        x, y = _point_xy(app, step)
        app.click_xy(round(x, 2), round(y, 2))
        ctx["clicks"] += 1
        if step.get("until"):
            waited = wait_predicate(app, dict(step["until"]), ms, "点画布之后")
            return "点画布 (%.0f, %.0f) → %.0f ms 生效" % (x, y, waited * 1000)
        return "点画布 (%.0f, %.0f)" % (x, y)

    if op == "long_press":
        # 平板的「右键」：按住 600ms 出同一份菜单（`adr/0018` 决定 2）。
        until, already = _until_before(app, step)
        x, y = _point_xy(app, step)
        hold = int(step.get("hold_ms") or 700)
        app.touch_long_press(x, y, ms=hold)
        ctx["clicks"] += 1
        plain = "长按 %d ms（%.0f, %.0f）" % (hold, x, y)
        return _finish_until(app, probes, until, already, ms, "长按之后",
                             str(step.get("id") or "chart.canvas"),
                             plain, "长按 %d ms → %%.0f ms 生效" % hold)

    if op == "touch_drag":
        until, already = _until_before(app, step)
        x0, y0 = _point_xy(app, step)
        x1, y1 = _dest_xy(app, step, x0, y0)
        app.touch_drag(x0, y0, x1, y1)
        ctx["clicks"] += 1
        plain = "拖 (%.0f,%.0f)→(%.0f,%.0f)" % (x0, y0, x1, y1)
        return _finish_until(app, probes, until, already, ms, "拖动之后",
                             "touch_drag", plain, plain + " → %.0f ms 生效")

    if op == "touch_tap":
        until, already = _until_before(app, step)
        x, y = _point_xy(app, step)
        app.touch_tap_at(round(x, 2), round(y, 2))
        ctx["clicks"] += 1
        plain = "轻点 (%.0f, %.0f)" % (x, y)
        return _finish_until(app, probes, until, already, ms, "轻点之后",
                             str(step.get("id") or "touch_tap"),
                             plain, plain + " → %.0f ms 生效")

    if op == "touch_press":
        expect(not ctx.get("touch_held"), "上一个 touch_press 还没释放")
        until, already = _until_before(app, step)
        x, y = _point_xy(app, step)
        app.touch_press(round(x, 2), round(y, 2))
        ctx["touch_held"] = True
        ctx["touch_pos"] = (x, y)
        ctx["clicks"] += 1
        plain = "按住 (%.0f, %.0f)" % (x, y)
        return _finish_until(app, probes, until, already, ms, "按住之后",
                             "touch_press", plain, plain + " → %.0f ms 生效")

    if op == "touch_move":
        expect(ctx.get("touch_held") and ctx.get("touch_pos") is not None,
               "touch_move 之前没有活跃的 touch_press")
        until, already = _until_before(app, step)
        x0, y0 = ctx["touch_pos"]
        x1, y1 = _dest_xy(app, step, x0, y0)
        steps = int(step.get("steps") or 4)
        if steps <= 1:
            app.touch_move(round(x1, 2), round(y1, 2))
        else:
            for idx in range(1, steps + 1):
                ratio = idx / float(steps)
                app.touch_move(round(x0 + (x1 - x0) * ratio, 2),
                               round(y0 + (y1 - y0) * ratio, 2))
        ctx["touch_pos"] = (x1, y1)
        plain = "移到 (%.0f, %.0f)" % (x1, y1)
        return _finish_until(app, probes, until, already, ms, "移动之后",
                             "touch_move", plain, plain + " → %.0f ms 生效")

    if op == "touch_release":
        expect(ctx.get("touch_held"), "touch_release 之前没有活跃的 touch_press")
        until, already = _until_before(app, step)
        try:
            app.touch_release()
        finally:
            ctx["touch_held"] = False
            ctx.pop("touch_pos", None)
        return _finish_until(app, probes, until, already, ms, "松手之后",
                             "touch_release", "松手", "松手 → %.0f ms 生效")

    if op == "pinch":
        until, already = _until_before(app, step)
        x, y = _chart_xy(app, step)
        d0 = float(step.get("d0") or 120)
        d1 = float(step.get("d1") or 260)
        app.touch_pinch(x, y, d0, d1)
        ctx["clicks"] += 1
        return _finish_until(app, probes, until, already, ms, "捏合之后",
                             "pinch", "捏合 %.0f→%.0f（%.0f, %.0f）" % (d0, d1, x, y),
                             "捏合 %.0f→%.0f → %%.0f ms 生效" % (d0, d1))

    if op == "right_click_menu":
        # 用户动作：右键画布 → 菜单 → 点某一项 → 菜单收起。
        # **触摸**下没有右键：同一步默认改成「长按画布 → 同一份菜单 → 点同一项」
        # （`adr/0018` 的承诺）；若显式传 `mouse=True` 则走真实 `contextmenu`。
        if (step.get("touch") or getattr(app, "touch_mode", False)) and not step.get("mouse"):
            cx, cy = _chart_xy(app, {"rx": 0.5, "ry": 0.3})
            app.touch_long_press(cx, cy, ms=700)
        else:
            app.right_click("chart.canvas")
        waited = wait_predicate(app, {"visible": "chart.menu"}, 10.0, "右键/长按画布")
        item = str(step["item"])
        before = int(getattr(app, "retries", 0) or 0)
        app.click(item)
        ctx["clicks"] += 1
        _note_retries(app, probes, item, before)
        hidden = app.wait_until(lambda: not app.visible("chart.menu"), timeout=ms)
        expect(hidden, "%s：点完菜单没收起" % item)
        until = dict(step.get("until") or {})
        if until:
            wait_predicate(app, until, ms, "%s 之后" % item)
        return "右键 → 菜单（%.0f ms）→ %s" % (waited * 1000, item)

    if op == "fill":
        ident = _target_of(step)
        expect(app.exists(ident), "%s：输入之前不存在" % ident)
        until, already = _until_before(app, step)
        app.fill(ident, str(step["value"]))
        ctx["clicks"] += 1
        plain = "%s ← %r" % (ident, step["value"])
        return _finish_until(app, probes, until, already, ms,
                             "输入 %s 之后" % ident, ident,
                             plain, plain + " → %.0f ms 生效")

    if op == "commit_value":
        ident = _target_of(step)
        expect(app.exists(ident), "%s：设值之前不存在" % ident)
        kind = str(app.eval_js(
            "((document.querySelector(%s)||{}).type||'').toLowerCase()"
            % json.dumps(uiapp._pick(ident))) or "")
        expect(kind in ("range", "color"),
               "commit_value 仅限 range/color 控件，%s 实为 %r（请改用 fill）" % (ident, kind))
        until, already = _until_before(app, step)
        val = str(step["value"])
        app.commit_value(ident, val)
        ctx["clicks"] += 1
        plain = "%s ⇐ %r" % (ident, val)
        return _finish_until(app, probes, until, already, ms,
                             "设值 %s 之后" % ident, ident,
                             plain, plain + " → %.0f ms 生效")

    if op == "press":
        key = str(step["key"])
        app.press(key, int(step.get("times", 1)))
        ctx["clicks"] += 1
        if step.get("until"):
            waited = wait_predicate(app, dict(step["until"]), ms, "按 %s 之后" % key)
            return "按 %s → %.0f ms 生效" % (key, waited * 1000)
        return "按 %s" % key

    if op == "shot":
        # 截图**只留证、不当判据**（docs/05 §6）。WebView 上截一张 3408×2190 的图可能超时，
        # 那不该把整条旅程判成环境失败 —— 记一句，接着走（2026-11-29 真机壳实测）。
        try:
            path = app.shot(str(step["name"]))
        except Exception as exc:                               # noqa: BLE001
            return "截图失败（只留证，不判红）：%s: %s" % (type(exc).__name__, exc)
        ctx["shots"].append(Path(path))
        probes.screen()
        return "截图 %s" % Path(path).name

    if op == "probe":
        probes.screen()
        return "探针：量 %d 次 / 跳 %d 次 / 发现 %d 条" % (
            probes.measured, probes.skipped, len(probes.findings))

    raise StepFail("不认识的步骤 op=%r" % op)


# --------------------------------------------------------------------- 旅程

def load_specs(only: str | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted(JOURNEY_DIR.glob("*.json")):
        # `utf-8-sig`：Windows 侧的编辑器/PowerShell 存 JSON 会带 BOM，`json.loads` 会为此
        # 报「Unexpected UTF-8 BOM」—— 那是文件头不是内容，读的人负责剥掉它。
        spec = json.loads(path.read_text(encoding="utf-8-sig"))
        spec["file"] = str(path.relative_to(ROOT))
        out.append(spec)
    if only:
        out = [spec for spec in out if spec.get("name") == only]
        if not out:
            raise SystemExit("没有这条旅程：%s（--list 看全部）" % only)
    return out


def resolve_lib(explicit: str | None) -> Path | None:
    """`--lib` 是**权威**的：给了就只看它，不往后跳。

    `accept_v0.resolve_resource_lib` 在显式路径不成立时会继续往 v1 主 clone 找 ——
    那是「四跳探测」的语义，不是「我只想用这个库」的语义。实测过一次：`--lib` 指到一个
    不存在的目录，静默回落到 v1 库，整条旅程照样绿，等于把「指错了」这件事藏起来（2026-11-24）。
    """
    if explicit:
        path = Path(explicit).expanduser()
        if (path / "coverage.db").is_file():
            return path
        raise LibMissing("--lib 指到 %s，但那底下没有 coverage.db" % path)
    from analysis.accept_v0 import resolve_resource_lib      # 单一真源（含 v1 主 clone 那一跳）
    return resolve_resource_lib(None)


def no_lib_env(data_root: Any) -> dict[str, str]:
    """「这条旅程不许看见行情库」时要传的环境（**四条探测跳全部掐断**）。

    资源库有四跳（`data/resource.py` 抬头）：`YF_RESOURCE_LIB` → `JJS_RESOURCE_LIB` →
    `<JJS_DATA_ROOT>\\resource_lib` → `<仓库>\\resource_lib`。原来只清第二条，
    于是在**设了 `YF_RESOURCE_LIB` 的机器上**（`tests/conftest.py` 会自动把它桥接进来，
    开发机也常这么设）空态旅程照样看得见库：提示行不出现 → 旅程红。
    2026-11-30 收口时 `--lane full` 就是这么红的（`empty_state` 第 2 步等 'shown' 超时）。

    第三跳用 `JJS_DATA_ROOT` 指到一个调用方给的临时目录（不留 `<tmp>\\resource_lib`
    就等于那一跳也空）。第四跳 `<仓库>\\resource_lib` 本来就空（资源库在仓库外，陷阱 T2）。
    """
    return {
        "YF_RESOURCE_LIB": "",
        "JJS_RESOURCE_LIB": "",
        "JJS_DATA_ROOT": str(data_root),
    }


def run_journey(spec: dict[str, Any], args: argparse.Namespace, stamp: str) -> dict[str, Any]:
    started = time.perf_counter()
    wants_lib = spec.get("lib") != "none"
    lib = resolve_lib(args.lib) if wants_lib else None
    # 旅程可以钉自己的 seed（`full_cycle` 钉 15，为的是让大盘对照真有覆盖）；
    # 命令行给了 --seed 就是人想换一只票看，以命令行为准。
    seed = args.seed if args.seed is not None else int(spec.get("seed") or 42)
    # 空态旅程的临时数据根：`uiapp.App` 自己的 root 由它建，这里只要一个「不存在库」的父目录。
    env = {} if wants_lib else no_lib_env(Path(tempfile.gettempdir()) / "jjs-journey-no-lib")
    result: dict[str, Any] = {
        "name": spec["name"], "title": spec.get("title", ""), "ok": False,
        "budget": spec.get("budget") or {}, "clicks": 0, "seconds": 0.0,
        "steps": [], "findings": [], "measured": 0, "skipped": 0, "shots": [],
        "lib": str(lib) if lib else None, "seed": seed,
    }
    ctx: dict[str, Any] = {"clicks": 0, "shots": []}
    steps = list(spec.get("steps") or [])
    if args.limit:
        steps = steps[:args.limit]        # 调旅程时先跑前 N 步，别每次都等 300 下点击
        result["limited_to"] = args.limit
    print("[journey] %-12s %s（资源库=%s）" % (spec["name"], spec.get("title", ""),
                                              lib or "不给（缺库场景）"))
    try:
        with uiapp.App(resource_lib=lib, seed=seed, window_size=(1440, 900),
                       timeout=90.0, keep=bool(args.keep), headless=not args.headed,
                       env=env) as app:
            probes = probe_mod.Probes(app)
            try:
                for index, step in enumerate(steps, 1):
                    op = str(step.get("op"))
                    touched = time.perf_counter()
                    try:
                        detail = run_step(app, probes, step, ctx)
                        status, message = "pass", detail
                    except EnvFail as exc:
                        status, message = "env", "环境失败：%s" % exc
                        result["env_reason"] = str(exc)
                    except StepFail as exc:
                        status, message = "fail", str(exc)
                    except Exception as exc:                  # noqa: BLE001 — 产品/宿主异常都落报告
                        dead = _dead_reason(app)
                        if dead:
                            status = "env"
                            message = "环境失败（%s）：%s: %s" % (dead, type(exc).__name__, exc)
                            result["env_reason"] = dead
                        else:
                            status, message = "fail", "%s: %s" % (type(exc).__name__, exc)
                    spent = int((time.perf_counter() - touched) * 1000)
                    waited = ctx.pop("waited_ms", None)
                    probes.drain()
                    result["steps"].append({"n": index, "op": op, "status": status,
                                            "detail": message, "ms": spent,
                                            # 等终态实测等了多久（只有 expect_* 有这项；
                                            # 「等」与「这一步花了多久」分开记，才看得出是哪一头慢）
                                            "waited_ms": waited,
                                            "target": step.get("id") or step.get("selector")
                                            or step.get("test") or step.get("path")
                                            or step.get("name") or step.get("screen") or "",
                                            # 失败时把这条步骤的判据原样带上（path / equals / until / js…）：
                                            # 报告里只剩一句 `TimeoutError` 时，定位只能回去数 JSON 步序。
                                            "spec": ({key: step[key] for key in
                                                      ("id", "selector", "test", "path", "equals",
                                                       "contains", "until", "js", "len_gt", "screen")
                                                      if key in step}
                                                     if status != "pass" else {})})
                    print("  %s %2d %-12s %5d ms  %s" % (
                        "✓" if status == "pass" else "✗", index, op, spent, message[:100]))
                    if status != "pass":
                        _release_held_touch(app, ctx)
                        _capture_failure(app, ctx, spec, stamp, index)
                        if probes.findings:
                            probes.screen()
                        break
                else:
                    probes.screen()
            finally:
                _release_held_touch(app, ctx)

            for shot in ctx["shots"]:
                target_dir = SHOT_DIR / stamp
                target_dir.mkdir(parents=True, exist_ok=True)
                target = target_dir / ("%s-%s" % (spec["name"], Path(shot).name))
                try:
                    shutil.copyfile(shot, target)
                    result["shots"].append(str(target.relative_to(ROOT)))
                except OSError:
                    pass

            result["findings"] = _dedupe([f.to_dict() for f in probes.findings])
            result["measured"] = probes.measured
            result["skipped"] = probes.skipped
            # 宿主自动收浮层再点的那几次（`uiapp._overlay_retry`）：人手动操作会遇到的遮挡，
            # 报告里要说出来，不能因为宿主帮忙就当成「一次点中」。
            result["retries"] = int(getattr(app, "retries", 0) or 0)
    except Exception as exc:                              # noqa: BLE001
        result["fatal"] = "%s: %s" % (type(exc).__name__, exc)
        if not args.quiet:
            traceback.print_exc()

    result["clicks"] = int(ctx["clicks"])
    result["seconds"] = round(time.perf_counter() - started, 2)
    high = [f for f in result["findings"] if f["severity"] == probe_mod.HIGH]
    steps_ok = all(step["status"] == "pass" for step in result["steps"])
    result["ok"] = bool(steps_ok and not high and not result.get("fatal"))

    budget = result.get("budget") or {}
    over: list[str] = []
    if budget.get("clicks") and result["clicks"] > int(budget["clicks"]):
        over.append("点击 %d > 预算 %d" % (result["clicks"], int(budget["clicks"])))
    if budget.get("seconds") and result["seconds"] > float(budget["seconds"]):
        over.append("耗时 %.1fs > 预算 %ss" % (result["seconds"], budget["seconds"]))
    result["over_budget"] = over
    mark = ("部分" if args.limit else
            "绿" if result["ok"] else ("环境红" if result.get("env_reason") else "红"))
    print("[journey] %s %s｜%d 步｜点 %d｜%.1fs｜量 %d 跳 %d｜high %d / medium %d / low %d%s"
          % (spec["name"], mark, len(result["steps"]),
             result["clicks"], result["seconds"], result["measured"], result["skipped"],
             len(high),
             len([f for f in result["findings"] if f["severity"] == probe_mod.MEDIUM]),
             len([f for f in result["findings"] if f["severity"] == probe_mod.LOW]),
             ("｜超预算：" + "；".join(over)) if over else ""))
    return result


# --------------------------------------------------------------------- 牙齿

def teeth(args: argparse.Namespace) -> int:
    """把一条期望故意写错，整座门必须变红；红不了就是没有牙齿。

    spec 故意写 `lib: none`：牙齿与数据无关，没资源库的机器上也该红。
    结论写 `analysis/reports/journey-teeth.json`（`--json` 可改），免得只剩一句口头结论。
    """
    spec = {
        "name": "teeth", "title": "故意写错一条期望（门必须红）", "budget": {},
        "lib": "none",
        "steps": [
            {"op": "wait_screen", "screen": "home", "ms": 30000},
            {"op": "expect_text", "test": "data.summary",
             "contains": "这句话不可能出现在界面上", "ms": 3000},
        ],
    }
    result = run_journey(spec, args, "teeth")
    failed = [step for step in result["steps"] if step["status"] == "fail"]
    ok = bool(failed and failed[0]["n"] == 2 and "这句话不可能出现在界面上" in failed[0]["detail"])
    payload = {"ok": ok, "verdict": "green" if ok else "red", "journeys": [result]}
    target = Path(args.json) if args.json else (ROOT / "analysis" / "reports"
                                                / "journey-teeth.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    if ok:
        print("[teeth] ✓ 有牙齿：写错的期望让门变红（第 2 步）；结论 %s" % target)
        return 0
    print("[teeth] ✗ 没牙齿：写错了期望门还是绿的（或红在别处）—— 先修门；结论 %s" % target)
    return 1


# --------------------------------------------------------------------- 主流程

def run_all(args: argparse.Namespace) -> int:
    specs = load_specs(args.only)
    # 「只有手指做得到」的旅程（工具轨/准星/连续线段）不在 PC 键鼠这一环跑：
    # 它的工具轨在 PC 上根本不渲染（`capabilities.touch=false`）。跑它的是
    # `analysis/tablet_journey.py`（sim + 真机），那边确认过能力位与触摸派发。
    skipped = [spec["name"] for spec in specs if spec.get("requires_touch")]
    if skipped:
        specs = [spec for spec in specs if not spec.get("requires_touch")]
        print("[journey] 跳过需要触摸的旅程：%s（走 `python analysis\\tablet_journey.py`）"
              % "、".join(skipped), flush=True)
        if not specs:
            return 0
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    started = time.perf_counter()
    report: dict[str, Any] = {
        "version": VERSION, "ok": False, "started_at": stamp,
        "git": _git_info(), "seed": args.seed, "journeys": [],
    }
    for spec in specs:
        try:
            report["journeys"].append(run_journey(spec, args, stamp))
        except LibMissing as exc:
            print("[journey] %s" % exc, flush=True)
            print("[journey] 用法：--lib <含 coverage.db 的目录>；不给就按四跳探测。", flush=True)
            return 2
    report["duration_ms"] = int((time.perf_counter() - started) * 1000)
    # 与 `accept_v0` 同一条规矩（docs/05 §1）：报告要回答「这次绿是哪份代码的绿」。
    head_after = _git_info().get("head")
    report["git"]["head_after"] = head_after
    if head_after and report["git"].get("head") and head_after != report["git"]["head"]:
        report["stale"] = True
        print("[journey] 警告：跑的过程中 HEAD 变了（%s → %s）—— 这份报告不能当结论"
              % (report["git"]["head"], head_after), flush=True)
    passed = [row for row in report["journeys"] if row["ok"]]
    # `--limit` 只是调旅程用的：跑了一半绝不许写成绿（人看报告会误当成整条通过）。
    report["partial"] = bool(args.limit)
    report["ok"] = (bool(report["journeys"]) and len(passed) == len(report["journeys"])
                    and not report["partial"])
    env_hit = any(row.get("env_reason") for row in report["journeys"])
    report["verdict"] = ("partial" if report["partial"] else
                         "green" if report["ok"] else
                         "env" if (not report["journeys"] or env_hit
                                   or any(row.get("fatal") for row in report["journeys"]))
                         else "red")
    report["probe_scope"] = "after_load"      # 收集器是加载后装的，加载期错误收不到
    report["summary"] = {
        "journeys": len(report["journeys"]), "passed": len(passed),
        "high": sum(len([f for f in row["findings"] if f["severity"] == "high"])
                    for row in report["journeys"]),
        "medium": sum(len([f for f in row["findings"] if f["severity"] == "medium"])
                      for row in report["journeys"]),
        "low": sum(len([f for f in row["findings"] if f["severity"] == "low"])
                   for row in report["journeys"]),
        "steps": sum(len(row["steps"]) for row in report["journeys"]),
        "clicks": sum(row["clicks"] for row in report["journeys"]),
    }
    target = Path(args.json) if args.json else REPORT_DEFAULT
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    summary = report["summary"]
    head = ("全绿" if report["ok"] else
            ("部分（前 %d 步，不算结论）" % args.limit if report["partial"] else
             "环境红：" + "、".join(row["name"] for row in report["journeys"] if not row["ok"])
             if report["verdict"] == "env" else
             "红：" + "、".join(row["name"] for row in report["journeys"] if not row["ok"])))
    # 红的时候把「首红那一步」直接印在尾行：报告里翻 step 编号才能定位到 JSON 第几步，
    # 是每次红都要付一遍的成本（2026-12-04 的 `full_cycle` 就为这一句读了两遍报告）。
    first_bad = ""
    for row in report["journeys"]:
        if row["ok"]:
            continue
        bad = next((item for item in row["steps"] if item["status"] != "pass"), None)
        if bad:
            first_bad = "｜首红 %s#%d %s %s — %s" % (
                row["name"], bad["n"], bad["op"], bad.get("target") or "",
                str(bad.get("detail") or "")[:80])
            break
    print("[journey] %s｜%d/%d 条｜%d 步｜点 %d 次｜%.1fs｜high %d medium %d low %d｜报告 %s%s"
          % (head,
             summary["passed"], summary["journeys"], summary["steps"], summary["clicks"],
             report["duration_ms"] / 1000.0, summary["high"], summary["medium"],
             summary["low"], target, first_bad))
    if args.keep:
        print("[journey] 截图留在 %s" % (SHOT_DIR / stamp))
    if report["verdict"] == "env":
        return 2
    if report["verdict"] == "partial":
        return 0        # 调旅程用，不算结论；报告里已经标了 partial
    return 0 if report["ok"] else 1


def _git_info() -> dict[str, str]:
    import subprocess

    def run(*argv: str) -> str:
        try:
            done = subprocess.run(["git"] + list(argv), cwd=str(ROOT),
                                  capture_output=True, text=True, timeout=15)
            return done.stdout.strip()
        except Exception:                                  # noqa: BLE001
            return ""

    return {"branch": run("rev-parse", "--abbrev-ref", "HEAD"),
            "head": run("rev-parse", "--short", "HEAD"),
            "dirty": "1" if run("status", "--porcelain") else "0"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="journey", description="体验旅程门：真人路径 + 体验探针（判红只看 high）")
    parser.add_argument("--only", default=None, help="只跑一条旅程（名字见 --list）")
    parser.add_argument("--list", action="store_true", help="列出旅程与预算")
    parser.add_argument("--teeth", action="store_true", help="证明门有牙齿（写错一条期望必须红）")
    parser.add_argument("--seed", type=int, default=None, help="选股种子（默认 42，可复现）")
    parser.add_argument("--lib", default=None, help="资源库路径（默认按 accept_v0 的四跳）")
    parser.add_argument("--json", default=None, help="报告落点")
    parser.add_argument("--keep", action="store_true", help="保留临时根与截图")
    parser.add_argument("--limit", type=int, default=0,
                        help="只跑前 N 步（调旅程用；报告里会标 limited_to）")
    parser.add_argument("--headed", action="store_true", help="显示 Edge 窗口（调旅程时看）")
    parser.add_argument("--quiet", action="store_true", help="少打印")
    args = parser.parse_args(argv)

    if args.list:
        for spec in load_specs():
            budget = spec.get("budget") or {}
            print("%-12s %s（点击 ≤%s，%ss）" % (
                spec["name"], spec.get("title", ""), budget.get("clicks", "?"),
                budget.get("seconds", "?")))
        return 0
    if args.teeth:
        return teeth(args)
    return run_all(args)


if __name__ == "__main__":
    raise SystemExit(main())

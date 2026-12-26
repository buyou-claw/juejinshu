# -*- coding: utf-8 -*-
"""`accept_v0` —— v0 的端到端门：**退出码即「v0 做完了没有」的结论**。

```powershell
python analysis\\accept_v0.py                 # 跑一遍，报告落 analysis/reports/accept_v0.json
python analysis\\accept_v0.py --seed 42 --keep  # 指定 seed（探索用）、保留临时 JJS_ROOT 与截图
python analysis\\accept_v0.py --random-seed    # 人工探索：显式掷一个随机 seed（默认不再掷骰子）
python analysis\\accept_v0.py --json out.json  # 报告换个落点
python analysis\\accept_v0.py --selfcheck      # 证明门有牙齿：故意改坏一条断言，必须变红
```

**这一局开在哪只票上是钉住的（票 03）**：`--seed` > `$JJS_SEED` > :data:`DEFAULT_SEED`
（常量）。所以「同一条命令跑两次」是同一局，红了也复现得出来；`gate.py --lane e2e`
与合并钩子都走这条链（`analysis/pre_merge.py` 会显式带 `--seed`）。

判据（`docs/00` §6 七条 + 票 14 五条）：

1. 随机开局，跨度 ≥300 交易日；
2. 走完一局：8 周期 / 29 个指标 / 缩放（滚轮 + ↑↓）/ 四向交易 / 写理由 / 到期拦截 / 结算；
3. 结算页 6 项 + 14 项展开 + 点一行跳转；
4. 存档保存 → 退出（关内核重起）→ 续训；导出 CSV；
5. 存档包导出 → 导入 → 统计一致；
6. 日夜切换、调色改一项后重启仍生效、平板尺寸下 12 个按钮 ≥64dp；
7. **除权日交易**（票 06）：复权价下涨跌是真涨跌、除权日开空不被判跌停、持仓跨除权日权益到分不变形
   （自带夹具库 + 自己的宿主：随机开局的窗口里不会正好有除权日）；
8. **覆盖判据**：`docs/03` §14 的 32 个行键 + 7 个流程键（+ `docs/01` §4「画线」的正向判据
   `menu.draw` = 40）每一条都要有实测结果，缺键即红。

规矩：全程**真实输入**驱动真窗口（`app.click` / CDP 键盘 / 真滚轮 / 真右键 / 真文件选择），
断言走 `data-test` 文本 + 快照状态 + DOM 几何，**不靠坐标猜元素**。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import juejinshu
from analysis import build_marker  # noqa: E402  资源库「施工中」标记（票 01）
from analysis import cdp, uiapp  # noqa: E402
from analysis import exrights_lib  # noqa: E402
from juejinshu.core import format as fmt  # noqa: E402
from juejinshu.core import paths as paths_mod  # noqa: E402
from juejinshu.domain import archive as archive_mod  # noqa: E402

REPORT_DEFAULT = ROOT / "analysis" / "reports" / "accept_v0.json"
#: 报告落点的环境变量（票 05）：**没给 `--json` 时**才生效。为什么要有这一层：
#: 40 步门会从两条路被起 —— `gate.py --lane e2e` 要写默认那份（报告入库、`docs/05` §12.8
#: 都指着它），而 `analysis/tests/test_accept_run.py` 从用例里再起一遍门时不该踩同一个文件
#: （谁后跑谁盖掉，还得每次 `git checkout -- analysis/reports` 清脏）。`e2e` 步会把这个变量
#: 从子进程环境里摘掉，所以它只影响「显式设了它的那一次」。
ENV_REPORT_JSON = "JJS_ACCEPT_JSON"

#: **门自己钉的那个 seed**（票 03：「护栏加固」批次的日子）。
#:
#: 2026-12-05 之前这里缺省走 `random.SystemRandom()`：同一份代码、同一条命令，每一跑都是
#: 另一局 —— 1.0.0 期间合并钩子被随机撞红两次（其中一次把合并堵死，要人裁决），收口时
#: 界面门跑了 5 次才绿。随机抓到的两个真缺陷（ST 档位套错年、取 3 位传输副本）不是问题，
#: 问题是那两局**复现不出来**：红的那一跑只留一句「某一局红了」。
#:
#: 所以默认值改成这个常量，随机降级成显式选项（`--random-seed`，人工探索用）。
#: 真值只有这一处：`gate.effective_seed()` 与 `analysis/pre_merge.py` 都读它，
#: `analysis/tests/test_seed_pin.py` 钉着「不许第二份」。
DEFAULT_SEED = 20261205
#: `JJS_SEED` 的环境变量名 —— 与内核（`paths.ENV_SEED`）**同一个字面量**，不另写一份。
ENV_SEED = paths_mod.ENV_SEED
SEED_RANDOM_MAX = 2 ** 31 - 1

TABLET_WINDOW = (1200, 800)          # `docs/02` §2 平板最小窗口
DATE_RE = re.compile(r"20\d\d-\d\d-\d\d")
CODE_RE = re.compile(r"(?:sh|sz)\d{6}")
PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")
PERIOD_LABELS = {"5m": "5分", "15m": "15分", "30m": "30分", "60m": "60分",
                 "120m": "120分", "1d": "日", "1w": "周", "1M": "月"}
FLOW_KEYS = ("flow.random_start", "settle.full_stats", "settle.jump",
             "archive.pack", "theme.daynight", "theme.persist", "ui.tablet_buttons")

#: `docs/03` §14 的 32 个行键（逐字，顺序即文档顺序）
COVERAGE_KEYS = (
    "start.entry", "start.params", "start.span", "start.blind",
    "chart.daily", "chart.periods", "chart.indicators",
    "trade.four_way", "live.position", "replay.play", "chart.zoom",
    "session.expiry", "session.finish", "nav.back", "note.reason",
    "trade.exrights", "menu.annotation", "menu.rulers", "menu.stop",
    "menu.indicator_params",
    "menu.overlay", "menu.chart_settings", "csv.export",
    "tools.trade_history", "settle.summary", "tools.journal", "archive.list",
    "tools.orig_detail", "archive.resume", "archive.delete", "settings.four",
    "shell.route",
)
#: `docs/01` §4「画线工具」没有对应行号，但它是本表的旁支判据；
#: 票 11 把它从「不许有入口」换成正向的 `menu.draw`（菜单里有画线组且能画出线）
EXTRA_KEYS = ("menu.draw",)
ALL_KEYS = COVERAGE_KEYS + FLOW_KEYS + EXTRA_KEYS


class StepFail(AssertionError):
    """一步失败：`detail` 里必须写清「控件编号 + 期望 + 实际」。"""


# --------------------------------------------------------------------------- 读数

def read(app: uiapp.App, tests: tuple[str, ...] = (), ids: tuple[str, ...] = ()) -> dict[str, Any]:
    """**一次** eval 拿多个值（4 Hz 轮询会盖掉分两次读到的中间态）。"""
    parts = ["(() => { const out = {};"]
    for key in tests:
        parts.append(
            " out[%s] = ((document.querySelector('[data-test=\"%s\"]') || {}).textContent"
            " || '').trim();" % (json.dumps("t:" + key), key))
    for ident in ids:
        parts.append(
            " out[%s] = (document.querySelector('[data-id=\"%s\"]') || {}).disabled;"
            % (json.dumps("d:" + ident), ident))
    parts.append(" return out; })()")
    return dict(app.eval_js("".join(parts)) or {})


def T(got: dict[str, Any], key: str) -> str:
    return str(got.get("t:" + key, ""))


def txt(app: uiapp.App, key: str) -> str:
    """读一个 `data-test` 的文本 —— 走一次 eval，**不要求元素可见**。

    `app.text()` 会先要元素盒子（`_rect`），对 `toast.text` 这种默认 `hidden`
    的节点、或零尺寸的内联节点会直接抛错；门判的是文本，不是可见性。
    """
    return T(read(app, tests=(key,)), key)


def wait_text(app: uiapp.App, key: str, want: Callable[[str], bool],
              timeout: float = 30.0) -> bool:
    """等某个 `data-test` 的文本满足条件。

    界面是「先落状态、下一个快照（≤250 ms）再刷字」：命令一回就立刻读文本会读到
    上一帧（`menu.stop` 的图例就这么闪红过一次）。凡是读二手文本都走这条。
    """
    return app.wait_until(lambda: want(txt(app, key)), timeout=timeout)


def screen(app: uiapp.App) -> str:
    return str(app.eval_js("document.body.dataset.screen") or "")


def wait_screen(app: uiapp.App, name: str, timeout: float = 30.0) -> bool:
    return app.wait_until(lambda: screen(app) == name, timeout=timeout)


def wait_phase(app: uiapp.App, phase: str, timeout: float = 30.0) -> bool:
    return app.wait_until(lambda: app.snapshot().get("phase") == phase, timeout=timeout)


def body_text(app: uiapp.App) -> str:
    return str(app.eval_js("document.body.innerText") or "")


def expect(cond: Any, detail: str) -> None:
    if not cond:
        raise StepFail(detail)


# --------------------------------------------------------------------------- 门

class Gate:
    """一次运行：真内核 + 真 Edge + 报告累加。"""

    def __init__(self, app: uiapp.App, seed: int, resource_lib: str) -> None:
        self.app = app
        self.seed = seed
        self.resource_lib = resource_lib
        self.steps: list[dict[str, Any]] = []
        self.failed: dict[str, str] = {}
        self.ctx: dict[str, Any] = {"seed": seed}
        self.artifacts: list[dict[str, Any]] = []
        self.artifacts_failed = 0          # 截图失败次数（评审 N6：不判红，但要记）
        self.env_failed: dict[str, str] = {}   # 环境失败（浏览器掉线）：不是产品红
        self.root = Path(app._root)  # noqa: SLF001 — 门自己起的临时根，读数用

    # -- 记录 ---------------------------------------------------
    def browser_broken(self) -> str | None:
        """浏览器**不可用**了没：掉线，或者页面卡死（真的算不动 1+1）。

        这两种都是**环境**失败，不是产品判据（评审 B2 的「绿要可复现」）：
        机器被占满时 headless Edge 会被饿到几十秒不响应，点什么都「没反应」——
        把它算成产品红，等于用机器的忙闲给产品判死刑。
        """
        browser = getattr(self.app, "cdp", None)
        dead = getattr(browser, "broken", None)
        if dead:
            return dead
        started = time.perf_counter()
        try:
            self.app.eval_js("1 + 1")
        except Exception as exc:  # noqa: BLE001
            return f"页面无响应：{type(exc).__name__}: {exc}"
        spent = time.perf_counter() - started
        if spent > 5.0:
            return "页面卡了 %.1f s（1+1 都要这么久）" % spent
        return None

    def run(self, key: str, fn: Callable[["Gate"], str],
            needs: tuple[str, ...] = ()) -> None:
        blocked = [dep for dep in needs if dep in self.failed]
        if blocked:
            self.steps.append({"key": key, "status": "fail", "ms": 0,
                               "detail": "前置步骤失败，未实测：" + "、".join(blocked)})
            self.failed[key] = "blocked by " + ", ".join(blocked)
            return
        started = time.perf_counter()
        try:
            detail = fn(self)
            ms = int((time.perf_counter() - started) * 1000)
            self.steps.append({"key": key, "status": "pass", "detail": detail, "ms": ms})
        except StepFail as exc:
            ms = int((time.perf_counter() - started) * 1000)
            self.steps.append({"key": key, "status": "fail", "detail": str(exc), "ms": ms})
            self.failed[key] = str(exc)
        except Exception as exc:  # noqa: BLE001 — 门自身/产品抛错都要落报告，不许崩
            ms = int((time.perf_counter() - started) * 1000)
            detail = "%s: %s" % (type(exc).__name__, exc)
            broken = self.browser_broken()
            status = "env" if broken else "fail"
            if broken:
                detail = "浏览器掉线（%s）；这一步不计产品红 —— 重跑一次" % broken
            self.steps.append({"key": key, "status": status, "detail": detail, "ms": ms})
            self.failed[key] = detail
            if broken:
                self.env_failed[key] = detail

    def shot(self, name: str) -> str | None:
        """抓一张图当副证据。失败**不判红**，但要记一笔 —— 静默丢证据本身就是问题
        （评审 N6）。计数进报告的 `artifacts_failed`，控制台也打一行。"""
        try:
            path = self.app.shot(name)
        except Exception as exc:  # noqa: BLE001 — 截图失败不该拖垮门
            self.artifacts_failed += 1
            print("[accept_v0] 截图失败（%s）：%s: %s" % (name, type(exc).__name__, exc),
                  flush=True)
            return None
        self.artifacts.append({"kind": "screenshot", "path": str(path)})
        return str(path)

    def coverage(self) -> dict[str, list[str]]:
        by_key = {step["key"]: step["status"] for step in self.steps}
        return {
            "covered": [key for key in ALL_KEYS if by_key.get(key) == "pass"],
            "missing": [key for key in ALL_KEYS if by_key.get(key) != "pass"],
        }


# --------------------------------------------------------------------------- 步骤

def step_start_entry(g: Gate) -> str:
    """`docs/01` §1 开局入口：首页一个主按钮，点它进训练。"""
    app = g.app
    expect(wait_screen(app, "home", 30), "首页没出来（screen=%r）" % screen(app))
    # 数据条在探测中时主按钮是灰的：等「资源库就绪」再判可点（不拿 loading 态当失败）
    ok = app.wait_until(
        lambda: app.eval_js(
            "(() => { const b = document.querySelector('[data-id=\"train.start\"]');"
            " const d = document.querySelector('[data-test=\"data.summary\"]');"
            " if (!b || !d) return false;"
            " return b.disabled === false"
            " && (d.textContent || '').indexOf('资源库就绪') >= 0; })()"), timeout=60)
    expect(ok, "train.start：60s 内没变成可点（data.summary=%r）"
           % (txt(app, "data.summary") if app.exists("data.summary") else ""))
    expect(app.count('[data-id="train.start"]') == 1,
           "train.start：期望正好 1 个入口，实际 %d 个" % app.count('[data-id="train.start"]'))
    hit = read(app, tests=("data.summary",), ids=("train.start",))
    expect("资源库就绪" in T(hit, "data.summary"),
           "data.summary：期望「资源库就绪…」，实际 %r" % T(hit, "data.summary"))
    return "首页就绪，唯一入口 train.start 可点（%s）" % T(hit, "data.summary")[:28]


def step_start_params(g: Gate) -> str:
    """§1 开局参数：5 项 chip + 高级设置；改一个资金档看它落进摘要。"""
    app = g.app
    app.click("train.chip.cash")
    expect(app.wait_for("train.cash.500000", 30), "点 train.chip.cash 后资金面板没展开")
    app.click("train.cash.500000")
    ok = app.wait_until(lambda: "500,000" in txt(app, "start.cash"), timeout=30)
    expect(ok, "start.cash：期望含「500,000」，实际 %r" % txt(app, "start.cash"))
    app.click("train.chip.cash")
    app.click("train.advanced")
    adv = app.wait_until(
        lambda: app.eval_js("document.querySelector('[data-id=\"train.advanced\"]')"
                            ".getAttribute('aria-expanded')") == "true", timeout=30)
    expect(adv, "train.advanced：期望展开（aria-expanded=true）")
    app.click("train.advanced")
    return "资金 500000 生效；高级设置可展开（5 项 chip 就位）"


def step_start_span(g: Gate) -> str:
    """§1 选择区间：自定义 300–500，落到摘要里的「N 个交易日」。"""
    app = g.app
    span = random.Random(g.seed).randint(300, 500)
    g.ctx["span"] = span
    app.click("train.chip.span")
    expect(app.wait_for("train.span.custom", 30), "点 train.chip.span 后跨度面板没展开")
    app.click("train.span.custom")
    app.fill("train.span.input", str(span))
    ok = app.wait_until(lambda: "%d 个交易日" % span in txt(app, "start.span"), timeout=30)
    expect(ok, "start.span：期望「%d 个交易日」，实际 %r" % (span, txt(app, "start.span")))
    app.click("train.chip.span")
    return "跨度 %d 个交易日（300–500 自定义，≥300 判据成立）" % span


def step_start_blind(g: Gate) -> str:
    """§1 双盲开关：两个独立开关，可分别关掉再打开。"""
    app = g.app
    app.click("train.chip.hide")
    expect(app.wait_for("train.toggle.hide_date", 30), "点 train.chip.hide 后双盲面板没展开")
    before = txt(app, "start.hide")
    app.click("train.toggle.hide_date")
    off = app.wait_until(lambda: txt(app, "start.hide") != before, timeout=30)
    expect(off, "start.hide：关掉「隐藏日期」后摘要没变（仍 %r）" % before)
    after = txt(app, "start.hide")
    app.click("train.toggle.hide_date")
    back = app.wait_until(lambda: txt(app, "start.hide") == before, timeout=30)
    expect(back, "start.hide：重新打开后摘要没回来（%r → 期望 %r）" % (txt(app, "start.hide"), before))
    app.click("train.chip.hide")
    # 做空：开着，四向交易要用（docs/00 §6 第 2 条）
    app.click("train.chip.short")
    expect(app.wait_for("train.toggle.short", 30), "点 train.chip.short 后做空面板没展开")
    app.settle()          # 面板刚展开，开关状态要一拍才写进 DOM（docs/05 §6）
    state = app.attr("train.toggle.short", "aria-pressed")
    if state != "true":
        app.click("train.toggle.short")
        expect(app.wait_until(
            lambda: app.attr("train.toggle.short", "aria-pressed") == "true", timeout=30),
            "train.toggle.short：期望 aria-pressed=true（四向交易需要它）")
    app.click("train.chip.short")
    return "双盲两开关独立可关可开（%r → %r → 回来）；做空已开启" % (before, after)


def step_shell_route(g: Gate) -> str:
    """§3 主窗口外壳：四屏路由 + 顶部状态条。

    `nav.home` / `nav.back` 在首页是**收起**的（已经在主界面，没有「回」这回事），
    所以路由这么走：首页 → 设置 → （nav.home）首页 → 存档抽屉 → 工具窗 → 首页。
    存档抽屉与工具窗都是覆盖层：开了不收，后面所有点顶部按钮都会被它吃掉。
    """
    app = g.app
    expect(wait_screen(app, "home", 30), "起始不在首页（screen=%r）" % screen(app))
    expect(not app.visible("nav.home"), "首页上 nav.home 期望收起（没有可回的地方）")
    seen = []
    app.click("nav.settings")
    expect(wait_screen(app, "settings", 30), "nav.settings 后期望 settings，实际 %r" % screen(app))
    expect(app.visible("nav.home"), "设置屏上 nav.home 期望可点")
    app.click("nav.home")
    expect(wait_screen(app, "home", 30), "nav.home 后期望 home，实际 %r" % screen(app))
    seen.append("home→settings→home")
    app.click("nav.archive")
    expect(app.wait_until(lambda: app.visible("archive.detail"), timeout=30),
           "nav.archive：期望 archive.detail 抽屉出现")
    expect(screen(app) == "home", "存档抽屉不该换屏（实际 %r）" % screen(app))
    app.click("archive.close")
    expect(app.wait_until(lambda: not app.visible("archive.detail"), timeout=30),
           "archive.close：抽屉没收起")
    seen.append("archive")
    app.click("nav.tools")
    expect(app.wait_until(lambda: app.visible("tools.window"), timeout=30),
           "nav.tools 后 tools.window 没出现")
    app.click("tools.close")
    expect(app.wait_until(lambda: not app.visible("tools.window"), timeout=30),
           "tools.close：工具窗没收起")
    seen.append("tools")
    expect(wait_screen(app, "home", 30), "收工不在首页（screen=%r）" % screen(app))
    return "四屏路由：" + " / ".join(seen) + "（首页收起 nav.home，设置屏出现）"


def step_flow_random_start(g: Gate) -> str:
    """流程 1：随机开局（跨度 ≥300 交易日）+ 双盲正文扫描 #1。"""
    app = g.app
    span = int(g.ctx.get("span") or 0)
    started = time.perf_counter()
    app.click("train.start")
    expect(wait_phase(app, "training", 60), "train.start 后 60s 没进 training（phase=%r）"
           % app.snapshot().get("phase"))
    expect(wait_screen(app, "live", 30), "开局后没到实战屏（screen=%r）" % screen(app))
    elapsed = int((time.perf_counter() - started) * 1000)
    snap = app.snapshot()
    total = int(snap["session"]["total"])
    expect(total >= 300, "session.total：期望 ≥300，实际 %d" % total)
    expect(total == span, "session.total：期望 %d（面板选的跨度），实际 %d" % (span, total))
    expect(snap["session"]["symbol"] is None,
           "session.symbol：训练中期望 null，实际 %r" % snap["session"]["symbol"])
    expect(str(snap["session"]["symbol_label"]).startswith("GP"),
           "session.symbol_label：期望 GP 开头的假名，实际 %r" % snap["session"]["symbol_label"])
    text = body_text(app)
    expect(not DATE_RE.search(text), "双盲：页面正文出现日期 %r" % DATE_RE.findall(text)[:3])
    expect(not CODE_RE.search(text), "双盲：页面正文出现代码 %r" % CODE_RE.findall(text)[:3])
    g.ctx["total"] = total
    g.shot("01-live-start")
    return "随机开局 %d ms：跨度 %d 交易日、假名 %s、正文无日期/代码" % (
        elapsed, total, snap["session"]["symbol_label"])


def step_chart_daily(g: Gate) -> str:
    """§1 看盘：主图 + VOL + MACD 真在画。"""
    app = g.app
    got = read(app, tests=("chart.period_label", "chart.indicator.main",
                           "chart.indicator.sub", "chart.bars"))
    expect(T(got, "chart.period_label") == "日",
           "chart.period_label：期望「日」，实际 %r" % T(got, "chart.period_label"))
    expect(T(got, "chart.indicator.main") == "MA",
           "chart.indicator.main：期望 MA，实际 %r" % T(got, "chart.indicator.main"))
    expect(T(got, "chart.indicator.sub") == "MACD",
           "chart.indicator.sub：期望 MACD，实际 %r" % T(got, "chart.indicator.sub"))
    candles = int(app.eval_js("document.querySelectorAll('svg.chart-svg rect').length") or 0)
    lines = int(app.eval_js("document.querySelectorAll('svg.chart-svg line').length") or 0)
    expect(candles > 20 and lines > 20,
           "svg.chart-svg：期望蜡烛/影线各 >20，实际 rect=%d line=%d" % (candles, lines))
    snap = app.snapshot()
    bar = snap["session"]["bar"]
    close = float(bar["close"])
    chart_close = float(snap["chart"]["bars"][-1]["c"])
    # 价格显示口径只有 `core/format.py` 一份（票 05；票 08 起状态条也照它印，<1 元三位）。
    # 参考值取**全精度**的 `session.bar.close` —— `chart.bars[]` 是传输精度（`api.CHART_DECIMALS`
    # = 3）的图元：6.984752 在线上是 6.985，拿它取位会把 6.98 判成 6.99（票 20 的
    # `chart.daily` 随机 seed 红）。图上那根与状态条那根仍钉在一起（下面第二条断言）。
    want_price = fmt.price_text(close)
    shown = read(app, tests=("status.price",))
    expect(T(shown, "status.price") == want_price,
           "status.price：期望 %s（末根收盘 %r，按 format.py 取位），实际 %r"
           % (want_price, close, T(shown, "status.price")))
    expect(str((bar.get("text") or {}).get("close")) == want_price,
           "session.bar.text.close：期望 %s（format.py 按全精度 %r 取位），实际 %r"
           % (want_price, close, (bar.get("text") or {}).get("close")))
    expect(abs(chart_close - close) <= 0.0005 + 1e-9,
           "chart.bars[-1].c：期望是末根收盘 %r 的 3 位小数副本（差 ≤0.0005），实际 %r"
           % (close, chart_close))
    return "%s｜MA+MACD｜%s｜蜡烛 %d 根" % (T(got, "chart.period_label"), T(got, "chart.bars"), candles)


def step_chart_periods(g: Gate) -> str:
    """§1 周期：8 个页签各切一次，标签与快照一致。"""
    app = g.app
    seen = []
    for period in PERIODS:
        app.click("chart.period." + period)
        ok = app.wait_until(
            lambda: app.snapshot()["chart"]["period"] == period
            and txt(app, "chart.period_label") == PERIOD_LABELS[period], timeout=30)
        expect(ok, "chart.period.%s：期望标签 %r，实际 %r（快照 %r）" % (
            period, PERIOD_LABELS[period], txt(app, "chart.period_label"),
            app.snapshot()["chart"]["period"]))
        seen.append(PERIOD_LABELS[period])
    app.click("chart.period.1d")
    app.wait_until(lambda: app.snapshot()["chart"]["period"] == "1d", timeout=30)
    return "8 个周期都切过：" + "/".join(seen)


def step_chart_indicators(g: Gate) -> str:
    """§1 指标：29 个指标逐个点开（目录由快照给，界面不写第二份）。"""
    app = g.app
    catalog = app.snapshot()["chart"]["indicators"]["catalog"]
    main, sub = list(catalog["main"]), list(catalog["sub"])
    total = len(main) + len(sub)
    expect(total == 29, "chart.catalog：期望 29 个指标，实际 %d" % total)
    if not app.visible("chart.indicator.panel"):
        app.click("chart.indicator.menu")
        expect(app.wait_until(lambda: app.visible("chart.indicator.panel"), timeout=30),
               "点 chart.indicator.menu 后 chart.indicator.panel 没出现")
    done = 0
    for slot, names in (("main", main), ("sub", sub)):
        for name in names:
            app.click("chart.indicator.%s.%s" % (slot, name))
            ok = app.wait_until(
                lambda: app.snapshot()["chart"]["indicators"][slot] == name, timeout=30)
            expect(ok, "chart.indicator.%s.%s：期望快照 %s=%r，实际 %r" % (
                slot, name, slot, name, app.snapshot()["chart"]["indicators"][slot]))
            done += 1
    app.click("chart.indicator.menu")
    return "%d/%d 个指标各点开一次（主图 %d + 副图 %d）" % (done, total, len(main), len(sub))


def step_chart_zoom(g: Gate) -> str:
    """§1 缩放：滚轮一次 + ↑↓ 各一次 + 恢复「全部已揭示」。

    口径（`session.zoom_view`）：`visible` 是**画出来的根数**、`total` 是已揭示根数，
    `pct = round(total / visible * 100)` —— 所以 100% 的意思是 `visible == total`，
    不是「pct 回到某个数」。判据就用 `visible` 比，别拿 pct 猜。
    """
    app = g.app
    app.click("chart.zoom.pct")
    app.wait_until(
        lambda: app.snapshot()["chart"]["zoom"]["visible"]
        == app.snapshot()["chart"]["zoom"]["total"], timeout=30)
    base = app.snapshot()["chart"]["zoom"]
    base_visible, base_total = int(base["visible"]), int(base["total"])
    expect(base_visible == base_total,
           "开局缩放口径：期望 visible==total（100%%），实际 %d/%d" % (base_visible, base_total))

    app.wheel("chart.canvas", -240)
    expect(app.wait_until(
        lambda: int(app.snapshot()["chart"]["zoom"]["visible"]) != base_visible, timeout=30),
        "滚轮向上：期望可见根数变化，实际仍是 %d" % base_visible)
    after_wheel = int(app.snapshot()["chart"]["zoom"]["visible"])

    app.press("ArrowUp")
    expect(app.wait_until(
        lambda: int(app.snapshot()["chart"]["zoom"]["visible"]) != after_wheel, timeout=30),
        "↑：期望可见根数再变，实际仍是 %d" % after_wheel)
    after_up = int(app.snapshot()["chart"]["zoom"]["visible"])

    app.press("ArrowDown")
    expect(app.wait_until(
        lambda: int(app.snapshot()["chart"]["zoom"]["visible"]) != after_up, timeout=30),
        "↓：期望可见根数变回来，实际仍是 %d" % after_up)
    after_down = int(app.snapshot()["chart"]["zoom"]["visible"])

    app.click("chart.zoom.pct")
    expect(app.wait_until(
        lambda: int(app.snapshot()["chart"]["zoom"]["visible"]) == base_visible, timeout=30),
        "chart.zoom.pct：期望回 %d 根（100%%），实际 %d" % (
            base_visible, int(app.snapshot()["chart"]["zoom"]["visible"])))
    return "缩放：%d→滚轮 %d→↑ %d→↓ %d→恢复 %d（pct=total/visible）" % (
        base_visible, after_wheel, after_up, after_down, base_visible)


def _open_order(g: Gate, side_id: str, qty: int) -> None:
    """点操作条 → 等下单框 → 填数量 → 提交（全走真实点击/键盘）。"""
    app = g.app
    app.click(side_id)
    expect(app.wait_until(lambda: app.visible("order.dialog"), timeout=30),
           "%s：期望 order.dialog 弹出" % side_id)
    app.fill("order.qty", str(qty))
    app.click("order.submit")
    expect(app.wait_until(lambda: not app.visible("order.dialog"), timeout=30),
           "%s：提交后 order.dialog 没关（多半被内核拒了：%r）"
           % (side_id, txt(app, "order.error") if app.exists("order.error") else ""))


def step_trade_four_way(g: Gate) -> str:
    """§1 四向交易：买开 → 卖平 → 卖开 → 买平，每笔都过下单框。"""
    app = g.app
    expect(app.snapshot()["session"]["allow_short"] is True,
           "session.allow_short：期望 true（开局勾了做空），实际 %r"
           % app.snapshot()["session"]["allow_short"])
    qty = 200
    for side, expect_action in (("order.buy", "买开仓"), ("order.sell", "卖平仓"),
                                ("order.short", "卖开仓"), ("order.cover", "买平仓")):
        before = len(app.snapshot()["trades"])
        _open_order(g, side, qty)
        ok = app.wait_until(lambda: len(app.snapshot()["trades"]) == before + 1, timeout=30)
        expect(ok, "%s：期望成交笔数 %d，实际 %d（order.error=%r）" % (
            side, before + 1, len(app.snapshot()["trades"]),
            txt(app, "order.error") if app.exists("order.error") else ""))
        last = app.snapshot()["trades"][-1]
        expect(last["action"] == expect_action,
               "%s：期望动作 %r，实际 %r" % (side, expect_action, last["action"]))
        if side == "order.buy":
            g.ctx["position_after_buy"] = app.snapshot()["account"]
        if side in ("order.buy", "order.short"):
            app.click("replay.next")
            expect(app.wait_until(
                lambda: app.snapshot()["session"]["index"] >= 2, timeout=30),
                "卖平/买平之前「下一根」没推进（T+1 挡着）")
    actions = [trade["action"] for trade in app.snapshot()["trades"]]
    expect(actions == ["买开仓", "卖平仓", "卖开仓", "买平仓"],
           "trades[].action：期望四向齐全，实际 %r" % actions)
    return "四向齐全：%s（各 %d 股，含费用）" % (" → ".join(actions), qty)


def step_live_position(g: Gate) -> str:
    """§1 持仓：顶部状态条的持仓/成本/T+1 冻结跟账本一致。"""
    app = g.app
    pos = g.ctx.get("position_after_buy") or {}
    expect(pos, "没抓到买开后的 account（前置步骤 trade.four_way 没跑到）")
    long_qty = int((pos.get("long") or {}).get("qty") or 0)
    expect(long_qty == 200, "account.long.qty：期望 200，实际 %d" % long_qty)
    frozen = int((pos.get("long") or {}).get("frozen") or 0)
    expect(frozen == 200, "account.long.frozen（T+1 冻结）：期望 200，实际 %d" % frozen)
    cost = float((pos.get("long") or {}).get("cost") or 0)
    expect(cost > 0, "account.long.cost：期望 >0，实际 %r" % cost)
    got = read(app, tests=("account.qty", "account.cost", "account.t1"))
    expect(T(got, "account.qty") == "0",
           "account.qty：四向走完之后期望 0（都已平），实际 %r" % T(got, "account.qty"))
    expect(T(got, "account.t1") == "0",
           "account.t1：平完之后期望 0，实际 %r" % T(got, "account.t1"))
    return "持仓面板随账本：买开后 200 股（成本 %.2f、冻结 200）→ 平完 0 股" % cost


def step_replay_play(g: Gate) -> str:
    """§1 推进与播放：N 逐根 + A 自动播放 + 1×2×4 速度。"""
    app = g.app
    idx = int(app.snapshot()["session"]["index"])
    app.click("replay.next")
    expect(app.wait_until(lambda: app.snapshot()["session"]["index"] == idx + 1, timeout=30),
           "replay.next：期望第 %d 根，实际 %d" % (
               idx + 1, app.snapshot()["session"]["index"]))
    app.click("replay.speed.4")
    expect(app.wait_until(lambda: app.snapshot()["session"]["speed"] == 4, timeout=30),
           "replay.speed.4：期望 speed=4，实际 %r" % app.snapshot()["session"]["speed"])
    start = int(app.snapshot()["session"]["index"])
    app.click("replay.play")
    expect(app.wait_until(
        lambda: int(app.snapshot()["session"]["index"]) >= start + 3, timeout=30),
        "replay.play：3s 内没推进（index 仍 %d）" % start)
    expect(wait_text(app, "replay.play_label", lambda text: text != "播放", timeout=10),
           "replay.play_label：播放中期望不是「播放」，实际 %r" % txt(app, "replay.play_label"))
    app.click("replay.play")
    paused = int(app.snapshot()["session"]["index"])
    expect(app.wait_until(
        lambda: app.snapshot()["session"]["playing"] is False, timeout=30),
        "replay.pause：点了之后 playing 仍为 true")
    time.sleep(0.6)
    expect(int(app.snapshot()["session"]["index"]) == paused,
           "暂停后还在推进：%d → %d" % (paused, app.snapshot()["session"]["index"]))
    return "N 逐根 + A 播放（4×，推到第 %d 根）+ 暂停后 0 增长" % paused


def step_nav_back(g: Gate) -> str:
    """§1 回主界面：训练中点返回要二次确认，选「继续训练」留在局里。"""
    app = g.app
    before = int(app.snapshot()["session"]["index"])
    app.click("nav.back")
    expect(app.wait_until(lambda: app.visible("confirm.dialog"), timeout=30),
           "训练中点 nav.back：期望弹 confirm.dialog")
    for ident in ("confirm.settle", "confirm.abandon", "confirm.continue"):
        expect(app.visible(ident), "确认框里缺 %s（期望三选一）" % ident)
    app.click("confirm.continue")
    expect(app.wait_until(lambda: not app.visible("confirm.dialog"), timeout=30),
           "confirm.continue 后确认框没关")
    expect(app.snapshot()["phase"] == "training",
           "「继续训练」后 phase：期望 training，实际 %r" % app.snapshot()["phase"])
    expect(int(app.snapshot()["session"]["index"]) == before,
           "「继续训练」不该动游标（%d → %d）" % (before, app.snapshot()["session"]["index"]))
    ensure_live(g)
    return "二次确认三选一就位；「继续训练」留在第 %d 根" % before


def step_note_reason(g: Gate) -> str:
    """§1 买卖点理由：折叠 → 点开看 → 再点收起 → 双击编辑写一句 → 存 → 图上出圆点。

    判据逐字照 `docs/02` §7.2 的四个状态（折叠 / 展开 / 收起 / 编辑）+ `adr/0005`
    （理由写进**该笔成交**的 `reason`，与 CSV「交易理由」同源）。
    """
    app = g.app
    ensure_live(g)
    ensure_clean(g)
    markers = app.snapshot()["chart"]["markers"]
    expect(markers, "chart.markers 是空的（四向那四笔应该各有一个标记）")
    expect(app.count('[data-id="chart.marker"]') >= 1,
           "chart.marker：期望图上有标记按钮，实际 0 个")
    expect(app.attr("chart.marker", "data-index") not in (None, ""),
           "chart.marker[data-index]：期望有窗口相对下标，实际 %r"
           % app.attr("chart.marker", "data-index"))

    # ① 折叠（默认）：气泡不显示，标记没有理由（三角，无圆点）
    expect(not app.visible("note.bubble"), "默认态：期望气泡收起，实际已展开")
    expect(app.attr("chart.marker", "data-has-reason") == "0",
           "默认态 data-has-reason：期望 0，实际 %r" % app.attr("chart.marker", "data-has-reason"))

    # ② 展开：点标记 → 气泡显示理由（空理由时逐字是「添加理由」）
    app.click("chart.marker")
    expect(app.wait_until(lambda: app.visible("note.bubble"), timeout=30),
           "点 chart.marker：期望 note.bubble 展开")
    expect(wait_text(app, "note.reason", lambda text: text != ""),
           "note.reason：展开后应有文案")
    hint = txt(app, "note.reason")
    expect(hint == "添加理由", "空理由展开时 note.reason：期望「添加理由」，实际 %r" % hint)
    # 气泡开的是**哪一笔**由内核说（`dialogs.note.seq`）：四个标记挨得近，命中区会互相压住
    seq = str(((app.snapshot().get("dialogs") or {}).get("note") or {}).get("seq") or "")
    expect(seq, "note.open 之后 dialogs.note 里没有 seq（实际 %r）"
           % (app.snapshot().get("dialogs") or {}).get("note"))

    # ③ 收起：再点一次标记，气泡回折叠
    app.click("chart.marker")
    expect(app.wait_until(lambda: not app.visible("note.bubble"), timeout=30),
           "再点 chart.marker：期望气泡收起")

    # ④ 编辑：双击 → 气泡里变输入框 + 保存/取消（PC 的规矩，平板才是长按）
    # 双击进编辑：编辑态要**三件一起**到位（输入框 + 保存 + 取消）。慢机上双击第一次可能
    # 只落到「展开气泡」那一态，所以这里按「没到位就再双击一次」重试，最多三次。
    def in_edit() -> bool:
        return (app.visible("note.editor") and app.visible("note.save")
                and app.visible("note.cancel"))

    for attempt in range(3):
        app.double_click("chart.marker")
        if app.wait_until(in_edit, timeout=12):
            break
    # 消息里的 `data-editing` **只在已经判红时才读**：写成 `expect(..., "…% app.attr(...)")`
    # 时那个读是**先算的**，双点进去得快（实测 47 ms）就正好撞上 `docs/05` §6 的 50 ms 线，
    # 于是「读早了」的账记在本用例头上、`--lane full` 里间歇红一次（2026-11-30 收口两跑都红）。
    # 判据一个字没松：真到位就不读，没到位才读来拼诊断。
    reached = in_edit()
    detail = "" if reached else "（data-editing=%r）" % app.attr("note.bubble", "data-editing")
    expect(reached, "双击 chart.marker：期望 note.editor/note.save/note.cancel 都出现" + detail)
    reason = "跌破均线减仓"
    app.fill("note.editor", reason)
    # 先等它落到框里，再拼消息：原来的写法把 `app.value(...)` 放在 expect 的实参里，
    # 那次读发生在「开始等」之前，正好撞上刚 fill 完的 50 ms（docs/05 §6）。
    got_note = app.expect(lambda: app.value("note.editor"),
                          lambda value: value == reason, what="note.editor")
    expect(got_note == reason,
           "note.editor 里的内容：期望 %r，实际 %r" % (reason, got_note))
    app.click("note.save")

    # ⑤ 落到该笔成交（`adr/0005` 同源）
    def saved() -> dict:
        for item in app.snapshot()["chart"]["markers"]:
            if str(item.get("seq")) == seq:
                return item
        return {}

    ok = app.wait_until(lambda: saved().get("reason") == reason, timeout=30)
    expect(ok, "note.save：期望 seq=%s 那一笔的 reason == %r，实际 %r（全部 %r）" % (
        seq, reason, saved().get("reason"),
        [item.get("reason") for item in app.snapshot()["chart"]["markers"]]))
    expect(saved().get("has_reason") is True,
           "markers[].has_reason：期望 true，实际 %r" % saved().get("has_reason"))
    # 图上那一颗标记也要跟着长圆点：按 **seq** 找元素（四个标记挨得近，DOM 顺序≠seq 顺序）
    marker_sel = '[data-id="chart.marker"][data-seq="%s"]' % seq
    marker_ok = app.wait_until(
        lambda: app.attr(marker_sel, "data-has-reason") == "1", timeout=30)
    if not marker_ok:
        # **只在红的时候再读一次**：`expect(cond, detail)` 的 detail 是立刻求值的，写成
        # `expect(app.wait_until(...), "…%r" % (app.attr(...),))` 会在等到终态之后立刻又读一次 DOM，
        # 落进 docs/05 §6 的 50 ms 窗口（2026-12-01 的 `--lane full` 就这么记了一次 early_read 而判红：
        # `attr([data-id="chart.marker"][data-seq="4"])` 47.0 ms）。
        raise StepFail("chart.marker[data-seq=%s][data-has-reason]：期望 1（有理由才有小圆点），实际 %r"
                       % (seq, app.attr(marker_sel, "data-has-reason")))
    expect(app.wait_until(lambda: not app.visible("note.bubble"), timeout=30),
           "note.save 之后：期望气泡收起")

    # ⑥ 存完再点一次：气泡还能展开（能再看这条理由）
    app.click(marker_sel)
    expect(app.wait_until(lambda: app.visible("note.bubble"), timeout=30),
           "存完再点标记：期望气泡能再展开")
    app.press("Escape")
    g.shot("05-note")
    return "折叠→展开（「%s」）→收起→双击编辑→ seq=%s 存 %r → 图上圆点出现" % (
        hint, seq, reason)


def _right_click_menu(g: Gate, item: str) -> None:
    app = g.app
    ensure_live(g)
    app.right_click("chart.canvas")
    expect(app.wait_until(lambda: app.visible("chart.menu"), timeout=30),
           "右键图表：期望 chart.menu 出现")
    app.click(item)
    expect(app.wait_until(lambda: not app.visible("chart.menu"), timeout=30),
           "%s：点完菜单没收起" % item)


def _chart_xy(g: Gate, ratio_x: float, ratio_y: float = 0.3) -> tuple[float, float]:
    """画布里一个可点的位置：用 **SVG 绘图区**的盒子（不是整个 `.chart-wrap`）。

    `ratio_y` 默认 0.30 —— 主图占 60%，取上半段保证 `priceAt` 有值。
    """
    box = g.app.eval_js(
        "(() => {const svg = document.querySelector('svg.chart-svg');"
        " if (!svg) return null; const r = svg.getBoundingClientRect();"
        " return {x: r.left, y: r.top, w: r.width, h: r.height}; })()")
    expect(box, "找不到 svg.chart-svg（拿不到绘图区）")
    x = box["x"] + box["w"] * ratio_x
    y = box["y"] + box["h"] * ratio_y
    return round(x, 2), round(y, 2)


def _draw_points(app: Any) -> int:
    """界面已经收下的取点数（`menu.js` 暴露的读数：`JJS.menu.drawPoints()`）。"""
    return int(app.eval_js("(JJS.menu && JJS.menu.drawPoints()) ? "
                           "JJS.menu.drawPoints().length : 0") or 0)


def _armed(app: Any) -> Any:
    """界面挂在哪个取点态（`draw` / `ruler` / `annotation` / `stop` / None）。"""
    return app.eval_js("(JJS.menu && JJS.menu.arms) ? JJS.menu.arms() : null")


def _take_chart_point(g: Gate, index: int, ratio_x: float, ratio_y: float,
                      *, hint: str | None = None) -> None:
    """在画布上取一个点，等**可观测终态**再走下一步（评审 A4：不许 `sleep` 等状态）。

    等的是什么（两个工具报的不一样，所以由调用点点名）：

    * 尺子（波段尺 / 量度尺）收到第 1 个点会把 `mark.hint` 改成
      「再点一下**终点**（右键或 Esc 取消）」→ 传 `hint="终点"`；
    * 画线工具收到第 1 个点会改成「**再点第 2 个点**（共 2 个…）」，同时把点记进
      `JJS.menu.drawPoints()` → 传 `hint="第 2 个点"`（这个读数也一起等）；
    * 取够点数之后取点态退出（`JJS.menu.arms()` 变 None）→ 两种工具同一条。

    以前这里是 `time.sleep(0.15)` —— 等的是「第 1 个点已经进内核」，不是动画；慢机上
    第二下会落在还没进选点态的画布上（`docs/05` §10 记过一整排这种 flake）。
    """
    x, y = _chart_xy(g, ratio_x, ratio_y)
    g.app.click_xy(x, y)
    if index == 1:
        ok = wait_text(g.app, "mark.hint", lambda text: bool(hint) and hint in text, timeout=10) \
            if hint else g.app.wait_until(lambda: _draw_points(g.app) >= 1, timeout=10)
        expect(ok, "第 1 个点没进「等%s」态（mark.hint 原文 %r，drawPoints=%d）"
               % (hint or "下一个点", txt(g.app, "mark.hint"), _draw_points(g.app)))
    else:
        expect(g.app.wait_until(lambda: _armed(g.app) is None, timeout=10),
               "取够点数之后没退出取点态（arms=%r，drawPoints=%d）"
               % (_armed(g.app), _draw_points(g.app)))


def step_menu_annotation(g: Gate) -> str:
    """§2 文字标注：右键 → 文字标注 → 点一根 K 线 → 写 → 存。"""
    app = g.app
    before = len(app.snapshot()["chart"]["annotations"])
    _right_click_menu(g, "menu.annotation")
    expect(app.wait_until(lambda: app.visible("mark.hint"), timeout=30),
           "menu.annotation：期望 mark.hint 提示条出现（进入选点态）")
    x, y = _chart_xy(g, 0.55)
    app.click_xy(x, y)
    expect(app.wait_until(lambda: app.visible("mark.editor.panel"), timeout=30),
           "点画布后期望 mark.editor.panel 出现")
    app.fill("mark.editor", "标注：这里是缩量回踩")
    app.click("mark.save")
    ok = app.wait_until(
        lambda: len(app.snapshot()["chart"]["annotations"]) == before + 1, timeout=30)
    expect(ok, "mark.annotation：期望 chart.annotations %d 条，实际 %d"
           % (before + 1, len(app.snapshot()["chart"]["annotations"])))
    return "文字标注落盘（chart.annotations %d 条）" % (before + 1)


def step_menu_rulers(g: Gate) -> str:
    """§2 波段尺 / 量度尺：右键各一次，两点量度出标签。"""
    app = g.app
    result = []
    for item, metric in (("menu.ruler.wave", "时间"), ("menu.ruler.measure", "幅度")):
        _right_click_menu(g, item)
        expect(app.wait_until(lambda: app.visible("mark.hint"), timeout=30),
               "%s：期望进入选点态" % item)
        for index, (ratio_x, ratio_y) in enumerate(((0.45, 0.30), (0.70, 0.50)), start=1):
            _take_chart_point(g, index, ratio_x, ratio_y, hint="终点")
        ok = app.wait_until(
            lambda: app.snapshot()["chart"].get("ruler") is not None, timeout=30)
        expect(ok, "%s：期望 chart.ruler 有值，实际 %r" % (item, app.snapshot()["chart"].get("ruler")))
        wait_text(app, "chart.ruler", lambda text: text != "")
        label = str(txt(app, "chart.ruler") or "")
        ruler = app.snapshot()["chart"]["ruler"] or {}
        expect(metric in json.dumps(ruler, ensure_ascii=False),
               "%s：量度结果里没有 %r（实际 %r）" % (item, metric, ruler))
        result.append("%s=%s" % (metric, (label or ruler.get("metric_label") or "")[:34]))
    return "两种尺都量过：" + "；".join(result)


def step_menu_stop(g: Gate) -> str:
    """§2 止损线：右键 → 止损线 → 点一根 K 线，止损价进账本；再点一次清除。"""
    app = g.app
    _right_click_menu(g, "menu.stop")
    expect(app.wait_until(lambda: app.visible("mark.hint"), timeout=30),
           "menu.stop：期望进入选点态")
    x, y = _chart_xy(g, 0.5)
    app.click_xy(x, y)
    ok = app.wait_until(
        lambda: app.snapshot()["account"].get("stop_price") is not None, timeout=30)
    expect(ok, "mark.stop：期望 account.stop_price 有值，实际 %r"
           % app.snapshot()["account"].get("stop_price"))
    price = float(app.snapshot()["account"]["stop_price"])
    ok = wait_text(app, "chart.stop", lambda text: text.startswith("止损"))
    expect(ok, "chart.stop：设置了止损线（%.2f）但图例没画出「止损 …」（text=%r）"
           % (price, txt(app, "chart.stop")))
    # 再点一次 = 清除（`menu.js` 的 actStop 两态）
    _right_click_menu(g, "menu.stop")
    expect(app.wait_until(
        lambda: app.snapshot()["account"].get("stop_price") is None, timeout=30),
        "再点 menu.stop：期望清除止损（stop_price 变 null），实际 %r"
        % app.snapshot()["account"].get("stop_price"))
    return "止损线 set %.2f → clear（chart.stop 跟着画/擦）" % price


def step_menu_indicator_params(g: Gate) -> str:
    """§2 指标参数：右键「指标参数」→ 参数面板打开 → 改一个参数即时生效。

    `docs/02` §7.3 把这个入口定在右键层；面板就是 `chart.indicator.panel`
    （`JJS.chart.paramsPanel()` → `setMenu(true)`），里面按**当前主/副图指标**给输入框。
    所以判据不能写死 MA：前面 29 个指标轮过一遍之后，主图是谁就是谁。
    """
    app = g.app
    _right_click_menu(g, "menu.indicator.params")
    opened = app.wait_until(lambda: app.visible("chart.indicator.panel"), timeout=30)
    if not opened:
        raise StepFail(
            "menu.indicator.params：点完 chart.indicator.panel 没打开（toast=%r）"
            % txt(app, "toast.text"))
    main = str(app.snapshot()["chart"]["indicators"]["main"])
    first = app.eval_js(
        "(() => {const el = document.querySelector('[data-id=\"chart.indicator.params\"]'"
        " + ' [data-key=\"' + %s + '\"]');"
        " if (!el) return null;"
        " return [el.getAttribute('data-key'), el.getAttribute('data-name'), el.value];})()"
        % json.dumps(main))
    expect(first, "参数面板里没有主图指标 %r 的输入框（面板里有：%r）"
           % (main, app.eval_js(
               "Array.from(document.querySelectorAll"
               "('[data-id=\"chart.indicator.params\"] [data-name]'))"
               ".map(function (el) { return el.getAttribute('data-key'); })")))
    key, name, before = str(first[0]), str(first[1]), str(first[2])
    selector = '[data-key="%s"][data-name="%s"]' % (key, name)
    target = 7 if before != "7" else 9
    app.commit_value(selector, str(target))
    ok = app.wait_until(
        lambda: app.snapshot()["chart"]["indicators"]["params"].get(key, {}).get(name)
        == int(target), timeout=30)
    expect(ok, "chart.indicator.params.%s.%s：期望 %s，实际 %r（改前 %r）" % (
        key, name, target,
        app.snapshot()["chart"]["indicators"]["params"].get(key, {}).get(name), before))
    app.click("chart.indicator.menu")
    app.wait_until(lambda: not app.visible("chart.indicator.panel"), timeout=10)
    return "右键「指标参数」直达面板；%s.%s：%s → %s" % (key, name, before, target)


def step_menu_overlay(g: Gate) -> str:
    """§2 大盘对照：右键开关，图例跟着出/收。"""
    app = g.app
    _right_click_menu(g, "menu.overlay")
    ok = app.wait_until(lambda: bool(app.snapshot()["chart"].get("overlay")), timeout=30)
    expect(ok, "menu.overlay：期望 chart.overlay 有值，实际 %r"
           % app.snapshot()["chart"].get("overlay"))
    overlay = str(app.snapshot()["chart"]["overlay"])
    expect(wait_text(app, "chart.overlay", lambda text: text != ""),
           "chart.overlay：开了对照但图例一直是空的")
    legend = txt(app, "chart.overlay")
    _right_click_menu(g, "menu.overlay")
    expect(app.wait_until(lambda: not app.snapshot()["chart"].get("overlay"), timeout=30),
           "再点 menu.overlay：期望关掉（overlay 变 null）")
    return "大盘对照 %s：图例「%s」→ 关掉" % (overlay, legend)


def step_menu_chart_settings(g: Gate) -> str:
    """§2 图表设置：右键 → 面板比例/线宽，改了即时生效。"""
    app = g.app
    _right_click_menu(g, "menu.chart.settings")
    expect(app.wait_until(lambda: app.visible("chart.settings.panel"), timeout=30),
           "menu.chart.settings：期望 chart.settings.panel 打开")
    ratio = txt(app, "chart.settings.ratio")
    expect("主图" in ratio, "chart.settings.ratio：期望显示面板比例，实际 %r" % ratio)
    app.click("chart.settings.width.1.5")
    expect(app.wait_until(
        lambda: app.attr("chart.settings.width.1.5", "class") is not None, timeout=30), "")
    app.click("chart.settings.close")
    expect(app.wait_until(lambda: not app.visible("chart.settings.panel"), timeout=30),
           "chart.settings.close：面板没关")
    return "图表设置可开可改可关（%s；线宽 1.5）" % ratio


def step_menu_draw(g: Gate) -> str:
    """`docs/01` §4 / `adr/0014`：右键菜单里有画线组，真点两下能画出线、能撤销。

    `menu.no_linetool` 退役后换的就是这条**正向**键：不只看菜单里有没有「画线」两个字，
    要真右键取工具、点画布取点、读回 `chart.drawings`，再撤一步回到原样。
    """
    app = g.app
    before = len(app.snapshot()["chart"]["drawings"])
    app.right_click("chart.canvas")
    expect(app.wait_until(lambda: app.visible("chart.menu"), timeout=30),
           "右键图表：期望 chart.menu 出现（要在菜单开着时查）")
    items = app.eval_js(
        "Array.from(document.querySelectorAll('[data-id=\"chart.menu\"] button[data-id]'))"
        ".map(function (el) { return el.getAttribute('data-id'); })")
    draws = [item for item in items if str(item).startswith("menu.draw.")]
    expect(len(draws) == 11,
           "chart.menu 的画线项：期望 11（九项工具 + 删除 + 撤销；`adr/0018` 加连续线段），实际 %d：%r"
           % (len(draws), items))
    expect(len(items) == 19, "chart.menu 项数：期望 19（原 8 项 + 画线 11，`docs/02` §7.3），实际 %d：%r"
           % (len(items), items))
    app.press("Escape")
    expect(app.wait_until(lambda: not app.visible("chart.menu"), timeout=10),
           "Esc：菜单没收起")

    _right_click_menu(g, "menu.draw.trend")
    expect(app.wait_until(lambda: app.visible("mark.hint"), timeout=30),
           "menu.draw.trend：期望进入选点态（mark.hint 出现）")
    _take_chart_point(g, 1, 0.35, 0.28, hint="第 2 个点")
    _take_chart_point(g, 2, 0.70, 0.46)
    ok = app.wait_until(
        lambda: len(app.snapshot()["chart"]["drawings"]) == before + 1, timeout=30)
    expect(ok, "draw.add：期望 chart.drawings %d 条，实际 %d 条"
           % (before + 1, len(app.snapshot()["chart"]["drawings"])))
    row = app.snapshot()["chart"]["drawings"][-1]
    expect(row.get("kind") == "trend",
           "chart.drawings[-1].kind：期望 trend，实际 %r" % row.get("kind"))
    expect(len(row.get("points") or []) == 2,
           "chart.drawings[-1].points：期望 2 个点，实际 %r" % row.get("points"))
    expect(wait_text(app, "chart.drawings", lambda text: text != ""),
           "chart.drawings：画了线但图例没读出条数")

    _right_click_menu(g, "menu.draw.undo")
    expect(app.wait_until(
        lambda: len(app.snapshot()["chart"]["drawings"]) == before, timeout=30),
        "draw.undo：期望撤销回 %d 条，实际 %d 条"
        % (before, len(app.snapshot()["chart"]["drawings"])))
    return "菜单 %d 项（画线 %d）；menu.draw.trend 画出 1 条（2 点）→ 撤销回 %d 条" % (
        len(items), len(draws), before)


def ensure_live(g: Gate) -> None:
    """回到实战屏：解掉「钉屏」，让 4 Hz 快照按 phase 自己把屏摆回 live。

    （`JJS.state.pinned = null` 是产品自己的路由开关，仓库里的 UI 用例也这么用；
    这里只用来**复原现场**，任何一条判据都不靠它。）
    """
    app = g.app
    if screen(app) == "live":
        return
    expect(app.snapshot()["phase"] == "training",
           "想回实战屏，但 phase=%r（期望 training）" % app.snapshot()["phase"])
    app.eval_js("JJS.state.pinned = null")
    expect(wait_screen(app, "live", 30), "解钉之后没回实战屏（screen=%r）" % screen(app))


def _tool_rows(app: uiapp.App, role: str) -> int:
    return int(app.eval_js(
        "document.querySelectorAll('[data-role=\"%s\"] tbody tr').length" % role) or 0)


def step_tools_trade_history(g: Gate) -> str:
    """§3 交易记录：工具窗里的「交易记录」有真成交行（列：时间/动作/价格/数量/金额/费用/理由）。"""
    app = g.app
    ensure_live(g)
    app.click("nav.tools")
    expect(app.wait_until(lambda: app.visible("tools.window"), timeout=30),
           "nav.tools：期望 tools.window 出现")
    app.click("tools.trade_history")
    expect(app.wait_until(lambda: app.attr("tools.trade_history", "aria-selected") == "true",
                          timeout=30), "tools.trade_history：期望 aria-selected=true")
    ok = app.wait_until(lambda: _tool_rows(app, "trade_history") >= 4, timeout=30)
    rows = _tool_rows(app, "trade_history")
    expect(ok, "交易记录：期望 ≥4 行（四向那四笔），实际 %d 行" % rows)
    heads = app.eval_js(
        "Array.from(document.querySelectorAll('[data-role=\"trade_history\"] thead th'))"
        ".map(function (th) { return th.textContent.trim(); })")
    # 票 10 在 7 列之后补了「操作」（删一笔理由/成交），所以判据是「前 7 列逐字 + 允许追加列」
    base = ("时间", "动作", "价格", "数量", "金额", "费用", "理由")
    expect(tuple(heads[:len(base)]) == base,
           "交易记录列名：期望前 %d 列为 %r，实际 %r" % (len(base), list(base), heads))
    expect(len(heads) >= len(base),
           "交易记录列数：期望 ≥%d 列，实际 %d（%r）" % (len(base), len(heads), heads))
    extra = heads[len(base):]
    return "交易记录 %d 行 × %d 列：%s%s" % (
        rows, len(heads), "/".join(heads),
        "（票 10 追加：%s）" % "/".join(extra) if extra else "")


def step_tools_journal(g: Gate) -> str:
    """§3 交易日志：日志页列「有理由的成交」（`adr/0005`：理由与 CSV 同源）。"""
    app = g.app
    app.click("tools.journal")
    expect(app.wait_until(lambda: app.attr("tools.journal", "aria-selected") == "true",
                          timeout=30), "tools.journal：期望 aria-selected=true")
    rows = _tool_rows(app, "journal")
    reasons = [str(trade.get("reason") or "") for trade in app.snapshot()["trades"]]
    want = len([reason for reason in reasons if reason.strip()])
    expect(rows == want,
           "交易日志：期望 %d 行（有理由的成交），实际 %d 行（快照里理由全空 → 票 10 未合入时"
           "这里必然是空页）" % (want, rows))
    if not want:
        raise StepFail("交易日志没有可列的行：四笔成交的 reason 都是空串 —— 写理由那条路"
                       "（`note.reason`）还没落地，日志页按 `adr/0005` 只能是空页")
    return "交易日志 %d 行（与 trades[].reason 同源）" % rows


def step_tools_orig_detail(g: Gate) -> str:
    """§3 原版明细（只读）：读出 `records\\history.ini` 的 11 列，并标明只读。"""
    app = g.app
    if not app.visible("tools.window"):
        app.click("nav.tools")
        expect(app.wait_until(lambda: app.visible("tools.window"), timeout=30),
               "nav.tools：期望 tools.window 出现")
    app.click("tools.orig_detail")
    expect(app.wait_until(lambda: app.attr("tools.orig_detail", "aria-selected") == "true",
                          timeout=30), "tools.orig_detail：期望 aria-selected=true")
    head = txt(app, "tools.orig_detail.head")
    expect(head != "", "tools.orig_detail.head：期望有表头，实际空串")
    expect("只读" in head, "tools.orig_detail.head：期望标明「只读」，实际 %r" % head[:40])
    ok = app.wait_until(lambda: _tool_rows(app, "orig_detail") >= 1, timeout=30)
    rows = _tool_rows(app, "orig_detail")
    heads = app.eval_js(
        "Array.from(document.querySelectorAll('[data-role=\"orig_detail\"] thead th'))"
        ".map(function (th) { return th.textContent.trim(); })")
    expect(ok, "原版明细：期望 ≥1 行（结算后 history.ini 已有），实际 %d 行" % rows)
    expect(len(heads) == 11, "原版明细列数：期望 11 列（v1 口径），实际 %d（%r）"
           % (len(heads), heads))
    app.click("tools.close")
    return "原版明细 %d 行 × %d 列（%s）" % (rows, len(heads), head[:24])


def _csv_rows(path: Path) -> list[list[str]]:
    """读导出的 CSV（`docs/04` §9：utf-8-sig、逗号、CRLF）。"""
    import csv as csv_mod

    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv_mod.reader(handle) if row]


def step_csv_export(g: Gate) -> str:
    """§2 导出 CSV（右键那一发）：落盘 + 15 列（v1 的 14 列 + 交易理由，`docs/04` §9）。"""
    app = g.app
    ensure_live(g)
    ensure_clean(g)
    _right_click_menu(g, "menu.csv")
    # 票 10 的口径：训练中导出 → `ui.toast.text` = 「已导出：<绝对路径>」
    ok = wait_text(app, "toast.text", lambda text: text.startswith("已导出"), timeout=30)
    toast = txt(app, "toast.text")
    expect(ok, "menu.csv：期望提示「已导出：<路径>」，实际 %r" % toast)
    raw = toast.split("：", 1)[-1].strip().strip("「」\"'")
    path = Path(raw)
    expect(path.is_file(), "导出的 CSV 不存在：%r（toast=%r）" % (str(path), toast))
    rows = _csv_rows(path)
    expect(len(rows) >= 2, "CSV：期望表头 + ≥1 行成交，实际 %d 行" % len(rows))
    head = rows[0]
    expect(len(head) == 15, "CSV 列数：期望 15（序号 + 13 个 TRADE_COLUMNS + 交易理由），实际 %d"
           % len(head))
    expect(head[-1] == "交易理由", "CSV 末列：期望「交易理由」，实际 %r" % head[-1])
    expect(head[0] == "序号", "CSV 首列：期望「序号」，实际 %r" % head[0])
    reasons = app.snapshot()["trades"]
    with_reason = [trade for trade in reasons if str(trade.get("reason") or "").strip()]
    if with_reason:
        expect(any(reason for reason in (row[-1] for row in rows[1:]) if reason.strip()),
               "CSV 的「交易理由」列是空的，但账本里有 %d 笔理由（`adr/0005` 同源）"
               % len(with_reason))
    g.ctx["csv_path"] = str(path)
    return "%s：%d 行 × %d 列（%s…%s）" % (
        path.name, len(rows), len(head), head[0], head[-1])


def step_session_expiry(g: Gate) -> str:
    """§1 到期提示：走到末端 → 徽标出来 → 开仓被拦、平仓不拦。"""
    app = g.app
    total = int(g.ctx.get("total") or 0)
    expect(total >= 300, "跨度记丢了（total=%d）" % total)
    if not app.snapshot()["session"]["expired"]:
        app.click("replay.speed.4")
        app.click("replay.play")
    ok = app.wait_until(lambda: app.snapshot()["session"]["expired"] is True, timeout=180)
    expect(ok, "推进到到期：180s 还没 expired（index=%d / total=%d）"
           % (int(app.snapshot()["session"]["index"]), total))
    app.wait_until(lambda: app.snapshot()["session"]["playing"] is False, timeout=30)
    badge = app.eval_js(
        "(() => { const el = document.querySelector('[data-id=\"status.expired\"]');"
        " return [!!el.hidden, (el.textContent||'').trim()]; })()")
    expect(badge and badge[0] is False, "status.expired：到期后期望可见，实际 hidden=%r" % badge)
    expect("已到期 · 只可平仓" in str(badge[1]),
           "status.expired 文案：期望「已到期 · 只可平仓」，实际 %r" % badge[1])
    idx = int(app.snapshot()["session"]["index"])
    # 游标 0 基（`status.progress` 显示「第 index+1 根」），终点锁存于 index == total-1
    expect(idx == total - 1, "session.index：到期后期望 %d（total-1，0 基），实际 %d"
           % (total - 1, idx))
    # 到期只拦新开仓：点买 → 不下单框（界面先拦），内核也会拒
    trades_before = len(app.snapshot()["trades"])
    app.click("order.buy")
    time.sleep(0.4)
    opened = app.visible("order.dialog")
    if opened:
        app.click("order.cancel")
        app.wait_until(lambda: not app.visible("order.dialog"), timeout=30)
    expect(len(app.snapshot()["trades"]) == trades_before,
           "到期后点买：期望 0 成交，实际多了 %d 笔"
           % (len(app.snapshot()["trades"]) - trades_before))
    hint = txt(app, "toast.text") if app.exists("toast.text") else ""
    g.shot("02-expired")
    return "第 %d/%d 根到期：徽标「%s」、买被拦（0 成交%s）" % (
        idx + 1, total, badge[1], "，提示 %r" % hint if hint else "")


def step_session_finish(g: Gate) -> str:
    """§1 结束训练：Enter/按钮 → 三选一 → 结算；结算前再做一次双盲扫描。"""
    app = g.app
    text = body_text(app)
    expect(not DATE_RE.search(text), "结算前双盲扫描：正文出现日期 %r" % DATE_RE.findall(text)[:3])
    expect(not CODE_RE.search(text), "结算前双盲扫描：正文出现代码 %r" % CODE_RE.findall(text)[:3])
    app.click("session.finish")
    expect(app.wait_until(lambda: app.visible("confirm.dialog"), timeout=30),
           "session.finish：期望弹三选一确认框")
    for ident in ("confirm.settle", "confirm.abandon", "confirm.continue"):
        expect(app.visible(ident), "确认框里缺 %s" % ident)
    app.click("confirm.settle")
    expect(wait_phase(app, "reviewing", 60), "confirm.settle 后 60s 没进 reviewing（phase=%r）"
           % app.snapshot().get("phase"))
    expect(wait_screen(app, "settle", 30), "结算后没到结算屏（screen=%r）" % screen(app))
    g.ctx["settled_index"] = int(app.snapshot()["session"]["index"])
    g.shot("03-settle")
    return "三选一 → 结算，phase=reviewing（游标锁在 %d）" % g.ctx["settled_index"]


def step_settle_summary(g: Gate) -> str:
    """§3 交易总结：结算页 6 项指标 + 一行摘要都是真数。"""
    app = g.app
    got = read(app, tests=("settle.return", "settle.summary", "settle.trades",
                           "settle.stats"))
    six = app.eval_js(
        "['settle-win','settle-pf','settle-dd','settle-trades','settle-dur','settle-flat']"
        ".map(function (id) { const el = document.getElementById(id);"
        " return el ? el.textContent.trim() : null; })")
    expect(all(value not in (None, "", "—") for value in six),
           "结算 6 项：期望都有值，实际 %r" % six)
    expect(T(got, "settle.return") not in ("", "—"),
           "settle.return：期望百分比，实际 %r" % T(got, "settle.return"))
    expect("跨度" in T(got, "settle.summary") and "笔" in T(got, "settle.summary"),
           "settle.summary：期望「跨度 … 训练历时 … 笔」，实际 %r" % T(got, "settle.summary"))
    expect(T(got, "settle.trades") not in ("", "—"),
           "settle.trades：期望成交明细，实际 %r" % T(got, "settle.trades"))
    markers = app.snapshot()["settlement"]["markers"]
    expect(len(markers) == 4, "settlement.markers：期望 4 条（四向），实际 %d" % len(markers))
    # 结算页也有「导出 CSV」这一发（`docs/01` §2 的第二个落位）：点完要有路径
    csv_btn = app.visible("settle.csv")
    expect(csv_btn, "settle.csv：结算页的「导出 CSV」不可点")
    app.click("settle.csv")
    ok = app.wait_until(
        lambda: bool((app.snapshot().get("settlement") or {}).get("csv_path")), timeout=30)
    expect(ok, "settle.csv：期望 settlement.csv_path 有值，实际 %r"
           % ((app.snapshot().get("settlement") or {}).get("csv_path"),))
    settled_csv = Path(str(app.snapshot()["settlement"]["csv_path"]))
    expect(settled_csv.is_file(), "settlement.csv_path 指向的文件不存在：%r" % str(settled_csv))
    expect(wait_text(app, "settle.csv_path", lambda text: text.strip() != ""),
           "settle.csv_path：期望界面显示导出路径，实际 %r" % txt(app, "settle.csv_path"))
    return "%s｜%s｜6 项 %r｜结算页导出 %s" % (
        T(got, "settle.return"), T(got, "settle.summary")[:30], six, settled_csv.name)


def step_settle_full_stats(g: Gate) -> str:
    """流程 3：完整统计 14 项展开可见。"""
    app = g.app
    app.click("settle.stats.toggle")
    expect(app.wait_until(
        lambda: app.eval_js("document.getElementById('settle-full').hidden") is False,
        timeout=30), "settle.stats.toggle：期望展开 14 项")
    values = app.eval_js(
        "Array.from(document.querySelectorAll('#settle-full .fs-row b'))"
        ".map(function (el) { return el.textContent.trim(); })")
    expect(len(values) == 14, "完整统计：期望 14 行，实际 %d 行" % len(values))
    empty = [i for i, value in enumerate(values) if value in ("", "—")]
    expect(not empty, "完整统计第 %r 项是空的（期望都有值）" % empty)
    full = app.snapshot()["settlement"]["full"]
    expect(len(full) == 14, "settlement.full：期望 14 个键，实际 %d" % len(full))
    return "14 项展开：%s" % " / ".join(values[:6])


def step_settle_jump(g: Gate) -> str:
    """流程 3：买卖点列表点一行 → 跳到那根 K 线（窗口坐标口径）。"""
    app = g.app
    markers = app.snapshot()["settlement"]["markers"]
    expect(markers, "settlement.markers 是空的，跳不了")
    target = markers[1] if len(markers) > 1 else markers[0]
    seq = str(target["seq"])
    want = int(target["index"])
    app.click('[data-id="settle.marker.row"][data-seq="%s"]' % seq)
    expect(wait_screen(app, "live", 30), "点结算行后没回实战屏（screen=%r）" % screen(app))
    ok = app.wait_until(lambda: int(app.snapshot()["session"]["index"]) == want, timeout=30)
    expect(ok, "settle.jump：期望 session.index=%d（markers[].index，窗口相对），实际 %d"
           % (want, int(app.snapshot()["session"]["index"])))
    # 价格显示串照 `core/format.py`（票 08）：<1 元是三位，别拿 `%.2f` 去找
    price = str(target.get("price_text") or fmt.price_text(float(target["price"])))
    expect(price in body_text(app),
           "跳过去之后正文里找不到这一笔的价格 %s（跳错根了？）" % price)
    return "点第 %s 行 → 第 %d 根（session.index 与 markers[].index 同套）" % (seq, want)


ARCHIVE_COLUMNS = ("存档编号", "训练日期", "起止K线", "天数", "初始资金", "结束资金",
                   "盈亏", "月收益率", "年收益率", "本次总收益", "当前状态")


def ensure_clean(g: Gate) -> None:
    """收掉会影响点顶部按钮的浮层（存档抽屉 / 工具窗 / 调色面板 / 图菜单 / 指标面板）。"""
    app = g.app
    for ident, opener in (("chart.settings.panel", "chart.settings.close"),
                          ("mark.editor.panel", "mark.cancel"),
                          ("tools.window", "tools.close"),
                          ("archive.detail", "archive.close")):
        if app.visible(ident):
            app.click(opener)
            app.wait_until(lambda: not app.visible(ident), timeout=10)
    # 指标面板与图菜单没有「×」：用各自的开关/ESC 收（面板悬在图上会吃掉后面的点击）
    if app.visible("chart.indicator.panel"):
        app.click("chart.indicator.menu")
        app.wait_until(lambda: not app.visible("chart.indicator.panel"), timeout=10)
    if app.visible("chart.menu"):
        app.press("Escape")
        app.wait_until(lambda: not app.visible("chart.menu"), timeout=10)
    if app.visible("theme.tweaks"):
        app.click("theme.tweaks.close")
        app.wait_until(lambda: not app.visible("theme.tweaks"), timeout=10)


def _goto_home(g: Gate, timeout: float = 20.0) -> None:
    """回首页，**等到按钮真能点**再点。

    直接 `click("nav.home")` 会在「上一屏还在切」的瞬间失败（`nav.home` 那一刻 0 尺寸 /
    不在当前屏）—— 慢机上偶发，重试即可。所以这里先等可见，点完还不算数，得等屏真的换过去。

    两个竞态（2026-11-28 在 `accept_v0` 真红过一次，评审 2 追补）：
    ① 「看见 `confirm.dialog`」到「点 `confirm.abandon`」之间，框可能**自己收了**
       （上一拍的命令刚生效、屏正在换），那一刻 `settle()` 读到 0×0 会抛 `CDPError`。
       这一步要的是「框没了」，所以**抛了就等于达成**，接着走；
    ② `app.click` 抛的是 `cdp.CDPError`，它和 `uiapp.AppError` 是两棵树的兄弟类型 ——
       原来只 `except uiapp.AppError`，等于这条兜底从来没生效过。
    """
    app = g.app
    flaky = (uiapp.AppError, cdp.CDPError)
    for attempt in range(3):
        if screen(app) == "home":
            return
        # 三选一确认框开着时，点 `nav.home` 会落在框上（门会点名「点在别的东西上」）。
        # 这一步要的是「回首页」，所以照「放弃这一局」答 —— 与 `_end_training` 同一条路。
        if app.visible("confirm.dialog"):
            try:
                app.click("confirm.abandon")
            except flaky:
                pass                      # 框在这两拍之间自己收了 = 目的已达成
            app.wait_until(lambda: not app.visible("confirm.dialog"), timeout=timeout)
        if not app.wait_until(lambda: app.visible("nav.home"), timeout=timeout):
            continue
        try:
            app.click("nav.home")
        except flaky:
            continue
        if wait_screen(app, "home", timeout=timeout):
            return
    raise StepFail("回首页失败（screen=%r）" % screen(app))


def _archive_rows(app: uiapp.App) -> int:
    """首页真实存档行数（模板行 `data-archive-id=""` 不算）。"""
    return int(app.eval_js(
        "document.querySelectorAll('[data-id=\"home.archive.row\"]')"
        ".length && Array.from(document.querySelectorAll('[data-id=\"home.archive.row\"]'))"
        ".filter(function (el) { return (el.getAttribute('data-archive-id') || '') !== ''; })"
        ".length" ) or 0)


def _click_archive_row(g: Gate) -> None:
    """点首页第一行**真存档**（模板行是隐藏的，点它会 0 尺寸）。"""
    app = g.app
    ok = app.wait_until(
        lambda: app.visible('[data-id="home.archive.row"][data-archive-id]:not([data-archive-id=""])'),
        timeout=30)
    expect(ok, "home.archive.row：30s 内没有可见的存档行（home.archives=%r）"
           % [item.get("id") for item in app.snapshot()["home"]["archives"]])
    app.click('[data-id="home.archive.row"][data-archive-id]:not([data-archive-id=""])')


def _open_archive(g: Gate, widget: str, timeout: float = 30.0) -> None:
    """打开存档抽屉并把某条记录选上，直到 `widget` 这个按钮**真能点**（不是只在 DOM 里）。

    `wait_for` 只问「元素在不在」，抽屉关着时里面的按钮也在 DOM 里（0 尺寸）——
    拿它判「能点」会假通过，随后的 click 才炸。这里一律用 `visible`，并且重开一次兜底。
    """
    app = g.app

    def enabled() -> bool:
        """既要**在**、又要**能点**：抽屉里没选记录时按钮是 `disabled` 的（票 11 的规矩），
        只判「可见」会拿到一个灰按钮，点下去什么也不发生 —— 续训就卡在 idle。"""
        return bool(app.eval_js(
            "(function () { const b = document.querySelector('[data-id=\"%s\"]');"
            " return !!b && b.offsetParent !== null && !b.disabled; })()" % widget))

    if not app.visible("archive.detail"):
        app.click("nav.archive")
        app.wait_until(lambda: app.visible("archive.detail"), timeout=15)
    if app.wait_until(enabled, timeout=8):
        return
    if _archive_rows(app):
        _click_archive_row(g)
    if app.wait_until(enabled, timeout=timeout):
        return
    raise StepFail("%s 不可点（抽屉=%r，能点=%r，rows=%d，archiveId=%r，home.archives=%r）" % (
        widget, app.visible("archive.detail"), enabled(), _archive_rows(app),
        app.eval_js("JJS.state.archiveId"),
        [item.get("id") for item in app.snapshot()["home"]["archives"]]))


def _click_retry(g: Gate, widget: str, pred, tries: int = 3, per: float = 8.0,
                 reopen: str | None = None) -> bool:
    """点一次 `widget`，`per` 秒内 `pred()` 没成真就重来（最多 `tries` 次）。

    为什么需要：`click` 的坐标判定是「按下去落在谁身上」，抽屉/图表的浮层如果在这一瞬间
    盖住了按钮（或抽屉刚关到一半），点击会被别人吃掉 —— 界面看起来「点了没反应」。
    这类失败在慢机上偶发（评审 B2 那类时序问题），而它**不是**产品必错：
    重开抽屉再点一次就成。`reopen` 给了就每次重试前先把它调回来（例如重新开抽屉）。
    """
    app = g.app
    for attempt in range(tries):
        if attempt and reopen is not None:
            if reopen == "archive":
                _open_archive(g, widget)
        try:
            app.click(widget)
        except uiapp.AppError:
            continue
        if app.wait_until(pred, timeout=per):
            return True
    return False


def step_archive_list(g: Gate) -> str:
    """§3 存档列表：首页「最近存档」一行 → 详情 11 列（逐字照 `docs/04` §7）。"""
    app = g.app
    ensure_clean(g)
    _goto_home(g)
    expect(_archive_rows(app) >= 1,
           "home.archive.row：期望至少 1 行真存档，实际 %d 行" % _archive_rows(app))
    row = txt(app, "home.archive.row")
    _open_archive(g, "archive.delete")      # 只要选中了记录，这个按钮就可点（续训还要求有明细）
    heads = app.eval_js(
        "Array.from(document.querySelectorAll('#dd-columns-head th'))"
        ".map(function (th) { return th.textContent.trim(); })")
    expect(len(heads) == 11, "存档详情列数：期望 11 列，实际 %d（%r）" % (len(heads), heads))
    expect(tuple(heads) == ARCHIVE_COLUMNS,
           "存档详情列名：期望 %r，实际 %r" % (list(ARCHIVE_COLUMNS), heads))
    save = app.snapshot()["home"]["archives"]
    expect(len(save) >= 1, "home.archives：期望 ≥1 条，实际 %d" % len(save))
    g.ctx["archive_id"] = save[0]["id"]
    g.ctx["archive_rows"] = len(save)
    return "首页 %d 行存档（%r）→ 详情 11 列 %s" % (
        len(save), row[:22], "/".join(heads[:4]) + "…")


def step_archive_resume(g: Gate) -> str:
    """流程 4：存档 → 退出（关内核重起）→ 续训，游标接上。"""
    app = g.app
    ensure_clean(g)
    saved_index = int(g.ctx.get("settled_index", -1))
    expect(saved_index >= 0, "没记下结算时的游标（session.expiry 没跑到）")
    if app.visible("archive.detail"):
        app.click("archive.close")
    app.wait_until(lambda: not app.visible("archive.detail"), timeout=30)
    restart_started = time.perf_counter()
    app.restart_kernel()
    expect(app.wait_for("train.start", timeout=60), "重起后首页没回来")
    restarted_ms = int((time.perf_counter() - restart_started) * 1000)
    snap = app.snapshot()
    expect(snap["phase"] == "idle", "重起后 phase：期望 idle，实际 %r" % snap["phase"])
    archives = snap["home"]["archives"]
    expect(len(archives) == g.ctx.get("archive_rows"),
           "重起后存档条数：期望 %r，实际 %d" % (g.ctx.get("archive_rows"), len(archives)))
    _open_archive(g, "archive.resume")
    if not _click_retry(g, "archive.resume",
                        lambda: app.snapshot().get("phase") == "training",
                        tries=3, per=20, reopen="archive"):
        # 失败诊断要能直接看出「内核拒绝了什么」：错误码在提示条里，抽屉的按钮状态在 DOM 里
        diag = app.eval_js(
            "(() => ({toast: ((JJS.state.snap && JJS.state.snap.ui && JJS.state.snap.ui.toast)"
            " || {}).text || '', phase: document.body.dataset.screen,"
            " pick: (function () { const rows = ((JJS.state.snap || {}).home || {}).archives || [];"
            "   const id = JJS.state.archiveId;"
            "   const hit = rows.filter(function (r) { return r.id === id; })[0] || null;"
            "   return hit ? {id: hit.id, has_detail: hit.has_detail, masked: hit.masked,"
            "                 status: hit.status} : {id: id, missing: true, ids: rows.map("
            "                 function (r) { return r.id; })}; })(),"
            " sent: (JJS.state.sent || []).slice(-4).map(function (s) { return s.cmd; }),"
            " resumeBtn: (function () {"
            "   const b = document.querySelector('[data-id=\"archive.resume\"]');"
            "   return b ? {disabled: b.disabled, visible: b.offsetParent !== null,"
            "               title: b.title} : null; })()}))()")
        records = Path(str(g.root)) / "records"
        files = sorted(p.name for p in records.iterdir()) if records.is_dir() else []
        raise StepFail("archive.resume 后没进 training（phase=%r）；现场 %s；records=%r"
                       % (app.snapshot().get("phase"), json.dumps(diag, ensure_ascii=False),
                          files))
    snap_resumed = app.snapshot()
    index = int(snap_resumed["session"]["index"])
    expect(index == saved_index, "续训游标：期望第 %d 根（存档时），实际 %d" % (saved_index, index))
    # 续训这一局不继续练：回看态点「返回」直回 idle，未结算态走确认框放弃，好做后面的存档包
    if snap_resumed["session"].get("finished"):
        expect(txt(app, "action.end_label") == "返回",
               "已结算存档回看：主按钮期望「返回」，实际 %r" % txt(app, "action.end_label"))
        app.click("session.finish")
        expect(wait_phase(app, "idle", 30), "回看点返回后没回 idle（phase=%r）"
               % app.snapshot().get("phase"))
        expect(not app.visible("confirm.dialog"), "已结算回看点返回不应再弹确认框")
        return "重起 %d ms → 已结算回看接上第 %d 根 → 返回回 idle" % (restarted_ms, index)
    app.click("session.finish")
    expect(app.wait_until(lambda: app.visible("confirm.dialog"), timeout=30),
           "续训后 session.finish 没弹确认框")
    app.click("confirm.abandon")
    expect(wait_phase(app, "idle", 30), "放弃续训后没回 idle（phase=%r）"
           % app.snapshot().get("phase"))
    return "重起 %d ms → 续训接上第 %d 根 → 放弃回 idle" % (restarted_ms, index)


def step_archive_pack(g: Gate) -> str:
    """流程 5：导出存档包 → 删掉 → 导入 → 统计一致。"""
    app = g.app
    ensure_clean(g)
    _goto_home(g)
    _open_archive(g, "archive.export")
    records = g.root / "records"
    before = {path.name for path in records.glob("*.zip")}
    app.click("archive.export")
    ok = app.wait_until(
        lambda: len({path.name for path in records.glob("*.zip")} - before) == 1, timeout=30)
    expect(ok, "archive.export：期望 records\\ 下多一个 .zip，实际 %r"
           % sorted(path.name for path in records.glob("*.zip")))
    pack = sorted(records.glob("*.zip"), key=lambda item: item.stat().st_mtime)[-1]
    expect(zipfile.is_zipfile(pack), "导出的 %s 不是合法 zip" % pack.name)
    with zipfile.ZipFile(pack) as archive:
        names = archive.namelist()
        payload = json.loads(archive.read(names[0]).decode("utf-8"))
    # 存档包 manifest 里的 `version` 是**存档包格式版本**（`domain/archive.py` 的
    # `PACK_VERSION`，主版本 2），不是产品版本 1.0.0 —— 两者不同源，别对照错对象
    expect(payload.get("version") == archive_mod.PACK_VERSION,
           "存档包格式版本：期望 %s（archive.PACK_VERSION），实际 %r"
           % (archive_mod.PACK_VERSION, payload.get("version")))
    got_return = app.snapshot()["home"]["archives"][0]["return_pct"]

    # 删掉这一条（也顺带把 archive.delete 的二次确认走通）
    app.click("archive.delete")
    expect(app.wait_until(lambda: app.visible("confirm.dialog"), timeout=30),
           "archive.delete：期望弹二次确认")
    app.click("confirm.yes")
    expect(app.wait_until(
        lambda: len(app.snapshot()["home"]["archives"]) == 0, timeout=30),
        "删完之后期望 0 条存档，实际 %d" % len(app.snapshot()["home"]["archives"]))
    # 内核的条数已经是 0，但 `confirm.dialog` 的 `hidden` 要等界面下一拍才写（4 Hz）：
    # 不等它收起就点 `archive.close`，那一发会落在框上（2026-12-05 seed 1685919905 实测）。
    expect(app.wait_until(lambda: not app.visible("confirm.dialog"), timeout=30),
           "删档确认后 confirm.dialog 没收起（下一帧没画完就点 archive.close）")
    app.click("archive.close")

    # 导入：点按钮 → 给文件选择框塞真文件 → 界面 FileReader → archive.import
    _open_archive(g, "archive.import")
    app.intercept_file_chooser()      # 系统文件框不开（否则它的「取消」会清掉 files）
    app.click("archive.import")
    time.sleep(0.3)
    app.set_files("#archive-import-file", pack)
    ok = app.wait_until(
        lambda: len(app.snapshot()["home"]["archives"]) == 1, timeout=60)
    if not ok:
        records = sorted(path.name for path in records.glob("*"))
        raise StepFail(
            "archive.import：期望导回来 1 条，实际 %d 条｜toast=%r｜records\\ 里 %s"
            % (len(app.snapshot()["home"]["archives"]), txt(app, "toast.text"), records))
    back = app.snapshot()["home"]["archives"][0]["return_pct"]
    expect(abs(float(back) - float(got_return)) < 1e-6,
           "导入后收益率：期望 %r（导出时），实际 %r" % (got_return, back))
    app.click("archive.close")
    g.ctx["pack_path"] = str(pack)
    return "包 %s（%d 项）→ 删 → 导入：收益率 %r 一致" % (
        pack.name, len(names), back)


def step_archive_delete(g: Gate) -> str:
    """§3 删除单条存档：二次确认之后才真删。"""
    app = g.app
    ensure_clean(g)
    before = len(app.snapshot()["home"]["archives"])
    expect(before >= 1, "没有存档可删（前置流程没跑通）")
    _open_archive(g, "archive.delete")
    app.click("archive.delete")
    expect(app.wait_until(lambda: app.visible("confirm.dialog"), timeout=30),
           "archive.delete：期望弹二次确认")
    app.click("confirm.no")
    expect(app.wait_until(lambda: not app.visible("confirm.dialog"), timeout=30),
           "confirm.no：期望关掉确认框")
    expect(len(app.snapshot()["home"]["archives"]) == before,
           "点了「取消」却删了：%d → %d" % (before, len(app.snapshot()["home"]["archives"])))
    app.click("archive.delete")
    app.wait_until(lambda: app.visible("confirm.dialog"), timeout=30)
    app.click("confirm.yes")
    ok = app.wait_until(
        lambda: len(app.snapshot()["home"]["archives"]) == before - 1, timeout=30)
    expect(ok, "确认删除后：期望 %d 条，实际 %d" % (before - 1,
                                                     len(app.snapshot()["home"]["archives"])))
    # 同 `archive.pack`：条数先到、`hidden` 后到；不等框收起点 `archive.close` 会点空
    expect(app.wait_until(lambda: not app.visible("confirm.dialog"), timeout=30),
           "删档确认后 confirm.dialog 没收起")
    app.click("archive.close")
    return "取消不动、确认才删（%d → %d）" % (before, before - 1)


def step_settings_four(g: Gate) -> str:
    """§3 设置：四段页签 + 改一项真写回内核。"""
    app = g.app
    ensure_clean(g)
    app.click("nav.settings")
    expect(wait_screen(app, "settings", 30), "nav.settings 后没到设置屏（screen=%r）"
           % screen(app))
    seen = []
    for name in ("appearance", "training", "data", "about"):
        app.click("settings.tab." + name)
        expect(app.wait_until(
            lambda: app.attr("settings.tab." + name, "aria-selected") == "true", timeout=30),
            "settings.tab.%s：期望 aria-selected=true" % name)
        seen.append(name)
    app.click("settings.tab.training")
    expect(app.wait_for("settings.field.fee_rate", 30), "训练段没有 settings.field.fee_rate")
    before = app.snapshot()["settings"]["fee_rate"]
    app.fill("settings.field.fee_rate", "0.004")
    app.press("Tab")
    ok = app.wait_until(lambda: abs(float(app.snapshot()["settings"]["fee_rate"]) - 0.004) < 1e-9,
                        timeout=30)
    expect(ok, "settings.field.fee_rate：期望 0.004，实际 %r（改前 %r）"
           % (app.snapshot()["settings"]["fee_rate"], before))
    app.click("nav.home")
    return "四段都切过：%s；费率 %r → 0.004" % ("/".join(seen), before)


def step_theme_daynight(g: Gate) -> str:
    """流程 6：日夜切换各走一遍关键屏，结构不变只换 token。"""
    app = g.app
    ensure_clean(g)
    if screen(app) != "home":
        app.click("nav.home")
    wait_screen(app, "home", 30)

    def theme_state() -> tuple:
        return (app.eval_js("document.body.dataset.theme"),
                app.eval_js("getComputedStyle(document.body).backgroundColor"),
                txt(app, "settings.theme"))

    day = theme_state()
    expect(day[0] == "day", "body[data-theme]：期望 day，实际 %r" % (day[0],))
    app.click("theme.toggle")
    ok = app.wait_until(lambda: theme_state()[0] == "night", timeout=30)
    expect(ok, "theme.toggle：期望切到 night，实际 %r" % (theme_state(),))
    night = theme_state()
    expect(night[1] != day[1], "换主题后 body 背景色没变（都是 %r）" % (day[1],))
    expect(app.eval_js("document.body.dataset.screen") == "home",
           "换主题把屏幕切走了（screen=%r）" % app.eval_js("document.body.dataset.screen"))
    app.click("theme.toggle")
    expect(app.wait_until(lambda: theme_state()[0] == "day", timeout=30),
           "theme.toggle 再点：期望回 day，实际 %r" % (theme_state(),))
    return "日 %s → 夜 %s → 日（只换颜色，屏不变）" % (day[1], night[1])


def step_theme_persist(g: Gate) -> str:
    """流程 6：调色改一项 → 重启内核 → 仍生效（写 `cache/theme.json`）。"""
    app = g.app
    ensure_clean(g)
    app.click("nav.settings")
    wait_screen(app, "settings", 30)
    if not app.visible("theme.tweaks"):            # 外观段才按钮；先切页签
        app.click("settings.tab.appearance")
        expect(app.wait_for("theme.tweaks", 30), "外观段里没有 theme.tweaks")
    if not app.visible("theme.color.accent"):     # 外观段默认就把调色面板摊开
        app.click("theme.tweaks")
    expect(app.wait_until(lambda: app.visible("theme.color.accent"), timeout=30),
           "theme.tweaks：期望调色面板打开")
    app.settle()          # 面板刚摊开，取色器里的值要一拍才写进去（docs/05 §6）
    before = app.value("theme.color.accent")
    target = "#123456" if str(before).lower() != "#123456" else "#654321"
    def committed() -> bool:
        shown = app.eval_js(
            "getComputedStyle(document.body).getPropertyValue('--accent').trim()")
        return str(shown).lower() == target

    for attempt in range(3):
        app.commit_value("theme.color.accent", target)
        if app.wait_until(committed, timeout=12):
            break
    ok = app.wait_until(
        lambda: str(app.eval_js(
            "getComputedStyle(document.body).getPropertyValue('--accent').trim()")).lower()
        == target, timeout=30)
    if not ok:
        diagnosis = app.eval_js(
            "(() => {const colors = {};"
            " ['bg','panel','fg','accent','up','down','line','muted'].forEach(function (k) {"
            "   const el = document.querySelector('[data-id=\"theme.color.' + k + '\"]');"
            "   colors[k] = el ? el.value : null; });"
            " return {theme: document.body.dataset.theme, colors: colors,"
            "   radius: (document.querySelector('[data-id=\"theme.radius\"]')||{}).value,"
            "   sent: (JJS.state.sent || []).slice(-4),"
            "   cssAccent: getComputedStyle(document.body).getPropertyValue('--accent').trim()};"
            " })()")
        raise StepFail("调色：期望 --accent 变 %s，实际 %r；现场 %s"
                       % (target, app.eval_js(
                           "getComputedStyle(document.body)"
                           ".getPropertyValue('--accent').trim()"),
                          json.dumps(diagnosis, ensure_ascii=False)))
    theme_file = g.root / "theme.json"
    expect(theme_file.is_file(), "cache/theme.json 没落盘（%s）" % theme_file)
    theme_name = app.eval_js("document.body.dataset.theme")

    def stored_accent() -> str:
        try:
            saved = json.loads(theme_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        return str((saved.get(theme_name) or {}).get("accent") or "").lower()

    # 界面先把颜色给用户、内核 180ms 后才写盘（`schedulePushTheme`）：等落盘再判
    ok = app.wait_until(lambda: stored_accent() == target, timeout=30)
    if not ok:
        diag = app.eval_js(
            "(() => ({theme: document.body.dataset.theme,"
            " accentCss: getComputedStyle(document.body).getPropertyValue('--accent').trim(),"
            " sent: (JJS.state.sent || []).map(function (s) { return s.cmd; }).slice(-6),"
            " sentRes: (JJS.state.sent || []).slice(-3),"
            " tokens: (JJS.state.tokens || {}),"
            " kernelTokensKey: JJS.state.kernelTokensKey || '',"
            " snapTheme: ((JJS.state.snap || {}).theme || null)}))()")
        try:
            saved_now = json.loads(theme_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            saved_now = "读不出来：%s" % exc
        raise StepFail("theme.json[%s].accent：期望 %s，实际 %r；现场 %s；盘上 %s" % (
            theme_name, target, stored_accent(), json.dumps(diag, ensure_ascii=False),
            json.dumps(saved_now, ensure_ascii=False)[:400]))

    app.restart_kernel()
    expect(app.wait_for("train.start", timeout=60), "重起后首页没回来")
    ok = app.wait_until(
        lambda: str(app.eval_js(
            "getComputedStyle(document.body).getPropertyValue('--accent').trim()")).lower()
        == target, timeout=30)
    if not ok:
        state = app.eval_js(
            "(() => ({theme: document.body.dataset.theme,"
            " accent: getComputedStyle(document.body).getPropertyValue('--accent').trim(),"
            " snapTheme: (JJS.state.snap && JJS.state.snap.theme && JJS.state.snap.theme.theme)"
            " || null, screen: document.body.dataset.screen}))()")
        saved = {}
        try:
            saved = json.loads(theme_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        raise StepFail("重起后 --accent：期望仍是 %s，实际 %r；界面=%r；theme.json.theme=%r，"
                       "day.accent=%r，night.accent=%r"
                       % (target, state.get("accent"), state, saved.get("theme"),
                          (saved.get("day") or {}).get("accent"),
                          (saved.get("night") or {}).get("accent")))
    app.click("nav.settings")
    app.click("theme.tweaks")
    app.wait_until(lambda: app.visible("theme.color.accent"), timeout=30)
    shown = app.expect(lambda: str(app.value("theme.color.accent")).lower(),
                       lambda value: value == target, what="theme.color.accent")
    expect(shown == target,
           "重起后取色器里的值：期望 %s，实际 %r" % (target, shown))
    app.click("theme.tweaks.close")
    app.click("nav.home")
    return "调色 accent %s → %s：落 theme.json、重起后仍在" % (before, target)


def step_ui_tablet_buttons(g: Gate) -> str:
    """流程 6 + `docs/02` §2：平板分辨率下 12 个按钮 ≥64dp（规格 68 / 宽 104 / 命中 48）。"""
    roster = ["order.buy", "order.sell", "order.hold",
              "replay.next", "replay.play", "replay.speed.1", "replay.speed.2",
              "replay.speed.4", "session.finish", "order.submit"]
    # 票 06：做空没开的一局，开空/平空**整条移除**（docs/02 §9），所以花名册按这一局
    # 的 `allow_short` 算 —— 10 个，或者 12 个。移除本身在下面有一条正向断言。
    env = {"JJS_CAPABILITIES": "touch=1,dpi=2"}
    root = g.root.parent / (g.root.name + "-tablet")
    with uiapp.App(root=root, resource_lib=g.resource_lib, seed=g.seed,
                   window_size=TABLET_WINDOW, timeout=120.0, keep=g.app.keep,
                   env=env) as tablet:
        expect(tablet.wait_for("train.start", timeout=120), "平板能力下首页没起来")
        caps = tablet.snapshot()["capabilities"]
        expect(caps["touch"] is True, "capabilities.touch：期望 true，实际 %r" % caps["touch"])
        ready = tablet.wait_until(
            lambda: tablet.eval_js(
                "(() => {const b = document.querySelector('[data-id=\"train.start\"]');"
                " const d = document.querySelector('[data-test=\"data.summary\"]');"
                " if (!b || !d) return false;"
                " return b.disabled === false"
                " && (d.textContent || '').indexOf('资源库就绪') >= 0;})()"), timeout=120)
        if not ready:
            raise StepFail("%.0fs 内首页没就绪（train.start 仍灰）：data.summary=%r，"
                           "内核日志尾：%r" % (
                               120, txt(tablet, "data.summary"),
                               tablet._kernel_log_tail(400)))
        expect(tablet.eval_js("document.body.dataset.touch") == "true",
               "body[data-touch]：期望 true，实际 %r"
               % tablet.eval_js("document.body.dataset.touch"))
        tablet.click("train.start")
        expect(tablet.wait_until(lambda: tablet.snapshot()["phase"] == "training", 120),
               "平板能力下点 train.start 没进 training")
        expect(tablet.wait_until(
            lambda: tablet.eval_js("document.body.dataset.screen") == "live", 60),
            "平板能力下没切到实战屏（screen=%r）"
            % tablet.eval_js("document.body.dataset.screen"))
        allow_short = bool((tablet.snapshot().get("session") or {}).get("allow_short"))
        measured = []
        for ident in roster:
            if ident == "order.submit":
                tablet.click("order.buy")
                expect(tablet.wait_until(lambda: tablet.visible("order.dialog"), timeout=30),
                       "平板下点 order.buy 没出下单框（order.submit 量不到）")
            box = tablet.bounding_box(ident)
            expect(box is not None, "%s：取不到盒子" % ident)
            measured.append({"id": ident, "w": round(box["width"], 1),
                             "h": round(box["height"], 1)})
        tablet.click("order.cancel")
        if allow_short:
            roster[2:2] = ["order.short", "order.cover"]
            measured = [dict(item) for item in measured]
            for ident in ("order.short", "order.cover"):
                box = tablet.bounding_box(ident)
                expect(box is not None, "%s：这一局开着做空，却量不到盒子" % ident)
                measured.append({"id": ident, "w": round(box["width"], 1),
                                 "h": round(box["height"], 1)})
        else:
            # docs/02 §9：不存在的交易动作**整条移除**，不是置灰。这是票 06 的正向判据。
            leftovers = tablet.eval_js(
                "(() => {const out = [];"
                " ['order.short', 'order.cover'].forEach((id) => {"
                "   const b = document.querySelector('[data-id=\"' + id + '\"]');"
                "   if (b && !b.hidden && getComputedStyle(b).display !== 'none') out.push(id);"
                " }); return out;})()")
            expect(not leftovers,
                   "做空关着，操作条上却留着 %r（期望整条移除，不是置灰）" % (leftovers,))
        short = [item for item in measured if item["h"] < 64 or item["w"] < 104]
        tablet.shot("04-tablet")
        detail = ("%d 个按钮（这一局%s做空）：最小高 %.0f / 最小宽 %.0f（规格高 68 / 宽 104；"
                  "docs/00 §6 的下限 64dp）" % (
                      len(measured), "开" if allow_short else "没开",
                      min(item["h"] for item in measured),
                      min(item["w"] for item in measured)))
        expect(not short,
               "平板尺寸不达标（期望每个按钮高 ≥64dp 且宽 ≥104，规格 68/104）：%s；"
               "全部实测 %s" % (
                   "；".join("%s=%.0f×%.0f" % (item["id"], item["w"], item["h"])
                             for item in short),
                   "；".join("%s=%.0f×%.0f" % (item["id"], item["w"], item["h"])
                             for item in measured)))
        spec = [item for item in measured if item["h"] < 68 or item["w"] < 104]
        if spec:
            detail += "；低于规格 68/104 的有 %d 个" % len(spec)
        return detail


def _order_on(app: uiapp.App, side_id: str, qty: int) -> None:
    """在**任意一条** UI 车道上下一单（票 06 的除权日那一步有自己的夹具库与宿主）。"""
    app.click(side_id)
    expect(app.wait_until(lambda: app.visible("order.dialog"), timeout=30),
           "%s：期望 order.dialog 弹出" % side_id)
    app.fill("order.qty", str(qty))
    app.click("order.submit")
    if not app.wait_until(lambda: not app.visible("order.dialog"), timeout=30):
        raise StepFail("%s：提交后 order.dialog 没关（多半被内核拒了：%r）"
                       % (side_id, txt(app, "order.error") if app.exists("order.error") else ""))


def _home_ready(app: uiapp.App, timeout: float = 120.0) -> bool:
    """首页就绪：`train.start` 可点、数据条说「资源库就绪」（与 `start.entry` 同一条判据）。"""
    return app.wait_until(
        lambda: app.eval_js(
            "(() => { const b = document.querySelector('[data-id=\"train.start\"]');"
            " const d = document.querySelector('[data-test=\"data.summary\"]');"
            " if (!b || !d) return false;"
            " return b.disabled === false"
            " && (d.textContent || '').indexOf('资源库就绪') >= 0; })()"), timeout=timeout)


def _pin_start_params(app: uiapp.App) -> None:
    """把开局参数钉成「本金 10 万 / 跨度 313 / 开做空」（票 06 的期望值就按这三个写死）。"""
    app.click("train.chip.cash")
    expect(app.wait_for("train.cash.100000", 30), "点 train.chip.cash 后资金面板没展开")
    app.click("train.cash.100000")
    expect(app.wait_until(lambda: "100,000" in txt(app, "start.cash"), timeout=30),
           "start.cash：期望含「100,000」，实际 %r" % txt(app, "start.cash"))
    app.click("train.chip.cash")
    app.click("train.chip.span")
    expect(app.wait_for("train.span.313", 30), "点 train.chip.span 后跨度面板没展开")
    app.click("train.span.313")
    expect(app.wait_until(lambda: "313 个交易日" in txt(app, "start.span"), timeout=30),
           "start.span：期望「313 个交易日」，实际 %r" % txt(app, "start.span"))
    app.click("train.chip.span")
    app.click("train.chip.short")
    expect(app.wait_for("train.toggle.short", 30), "点 train.chip.short 后做空面板没展开")
    app.settle()          # 面板刚展开，开关状态要一拍才写进 DOM（docs/05 §6）
    if app.attr("train.toggle.short", "aria-pressed") != "true":
        app.click("train.toggle.short")
        expect(app.wait_until(
            lambda: app.attr("train.toggle.short", "aria-pressed") == "true", timeout=30),
            "train.toggle.short：期望 aria-pressed=true（除权日四向要开空）")
    app.click("train.chip.short")
    expect(app.wait_until(lambda: "开启" in txt(app, "start.short"), timeout=30),
           "start.short：期望「开启」，实际 %r" % txt(app, "start.short"))


def _start_fixture(app: uiapp.App, where: str) -> dict[str, Any]:
    """在夹具库上开一局，返回那一局的快照（窗口与除权日都是定死的）。"""
    app.click("train.start")
    expect(app.wait_until(lambda: app.snapshot().get("phase") == "training", 60),
           "%s：train.start 后 60s 没进 training（phase=%r）"
           % (where, app.snapshot().get("phase")))
    expect(wait_screen(app, "live", 30), "%s：开局后没到实战屏（screen=%r）" % (where, screen(app)))
    return app.snapshot()


def _abandon(app: uiapp.App) -> None:
    """回主界面 → 确认框选「放弃」（第二局要用同一个夹具重新开）。"""
    app.click("nav.back")
    expect(app.wait_until(lambda: app.visible("confirm.dialog"), timeout=30),
           "nav.back：期望弹 confirm.dialog")
    app.click("confirm.abandon")
    expect(app.wait_until(lambda: app.snapshot().get("phase") == "idle", timeout=30),
           "confirm.abandon 后 phase 期望 idle，实际 %r" % app.snapshot().get("phase"))


def step_trade_exrights(g: Gate) -> str:
    """§1 除权日交易（票 06）：复权价下「涨跌是真涨跌、开空不被判跌停、权益到分不变形」。

    为什么这一步自带夹具库与宿主：随机开局的窗口里不会正好有除权日，而这一步要判的正是
    **除权日那一天**的行为。夹具（`analysis/exrights_lib.py`）把三件事定死：

    * 跨度 313 + 400 根 → `blind.pick` 的起点恒为 122、窗口 278 根、除权日恒是窗口第 2 根；
    * 未复权 20.00 → 10.25（**−48.75%**，票面那个「假跌」的形状），因子 0.5 → 复权后
      10.00 → 10.25（**+2.50%**）；
    * 本金 10 万、100 股：跨除权日权益 **100022.00**；多空各 100 股的对冲仓 **99994.00**。

    判据（票面三条 + `docs/04` §2）：状态条的 `change_pct` 是 +2.50% 而不是 −48.75%；
    除权日四向各下一笔都成交（开空不再被判跌停）；持仓跨过除权日的权益与真实收益率一致。

    **环境隔离（票 12 补）**：这一步自己造夹具库、自己起宿主，所以必须把「读哪个数据源」的
    环境变量一起摘干净 —— `adr/0017` §6 第 1/3 条是「`JJS_PACK` 有值就以包为准」，外层如果是
    包模式（`JJS_PACK=full-1.0.0.jjspack`），这一步会读到 **3,789 只真包**、窗口 313 根而不是夹具的
    278 根（实测 `session.total：期望 278，实际 313`）。`YF_RESOURCE_LIB` 是 v1 的旧名字、在
    `paths.resource_lib_candidates()` 里**排在 `JJS_RESOURCE_LIB` 前面**，一并摘掉。
    断言一个字没放宽：判的仍是同一份夹具上的除权日。
    """
    lib = exrights_lib.build(g.root.parent / (g.root.name + "-exrights-lib"))
    root = g.root.parent / (g.root.name + "-exrights-run")
    with uiapp.App(root=root, resource_lib=lib, seed=g.seed, window_size=(1440, 900),
                   timeout=120.0, keep=g.app.keep,
                   env={"JJS_PACK": "", "YF_RESOURCE_LIB": ""}) as app:
        if not _home_ready(app, 120):                     # 起不来时才读现场（不提前读 DOM）
            raise StepFail("除权日夹具：120s 内首页没就绪（data.summary=%r，日志尾：%r）"
                           % (txt(app, "data.summary") if app.exists("data.summary") else "",
                              app._kernel_log_tail(400)))     # noqa: SLF001 — 起不来时要点名
        _pin_start_params(app)

        # ---- 第一局：多头跨过除权日（权益到分）--------------------------
        snap = _start_fixture(app, "除权日夹具·第一局")
        expect(snap["session"]["total"] == exrights_lib.WINDOW_TOTAL,
               "session.total：期望 %d（跨度 313 + 400 根的确定性窗口），实际 %r"
               % (exrights_lib.WINDOW_TOTAL, snap["session"]["total"]))
        expect((snap["session"].get("adjust") or {}).get("basis") == "qfq",
               "session.adjust.basis：期望 qfq（读到了因子表），实际 %r"
               % (snap["session"].get("adjust"),))
        expect(snap["session"]["symbol"] is None
               and str(snap["session"]["symbol_label"]).startswith("GP"),
               "双盲：期望 symbol=null、假名 GP 开头，实际 %r / %r"
               % (snap["session"]["symbol"], snap["session"]["symbol_label"]))
        expect(snap["session"]["bar"]["close"] == exrights_lib.ADJ_BEFORE,
               "第 1 根收盘：期望 %r（除权前的复权价），实际 %r"
               % (exrights_lib.ADJ_BEFORE, snap["session"]["bar"]["close"]))

        _order_on(app, "order.buy", exrights_lib.LOT)
        expect(app.wait_until(
            lambda: abs(float(app.snapshot()["account"]["cash"]) - exrights_lib.CASH_AFTER_BUY)
            < 1e-9, timeout=30),
            "买开 100 股后 account.cash：期望 %r，实际 %r"
            % (exrights_lib.CASH_AFTER_BUY, app.snapshot()["account"]["cash"]))
        snap = app.snapshot()
        expect(abs(float(snap["account"]["equity"]) - exrights_lib.EQUITY_AFTER_BUY) < 1e-9,
               "除权日前夜 equity：期望 %r，实际 %r"
               % (exrights_lib.EQUITY_AFTER_BUY, snap["account"]["equity"]))
        expect(wait_text(app, "account.cash", lambda text: text == "¥98,997.00",
                         timeout=30),
               "account.cash 文本：期望 ¥98,997.00，实际 %r" % txt(app, "account.cash"))

        app.click("replay.next")
        expect(app.wait_until(lambda: int(app.snapshot()["session"]["index"]) == 1, timeout=30),
               "replay.next：期望走到窗口第 2 根（除权日），实际 %r"
               % (app.snapshot()["session"].get("index"),))
        expect(wait_text(app, "status.change_pct",
                         lambda text: text == "+2.50%", timeout=30),
               "status.change_pct：期望「+2.50%%」（复权后的真涨跌），实际 %r"
               % txt(app, "status.change_pct"))
        snap = app.snapshot()
        bar = snap["session"]["bar"]
        expect(bar["close"] == exrights_lib.ADJ_ON_EVENT
               and bar["prev_close"] == exrights_lib.ADJ_BEFORE,
               "除权日那根：期望 前收 %r / 收盘 %r，实际 %r / %r"
               % (exrights_lib.ADJ_BEFORE, exrights_lib.ADJ_ON_EVENT,
                  bar["prev_close"], bar["close"]))
        expect(bar["change_pct"] == exrights_lib.EVENT_CHANGE_PCT,
               "session.bar.change_pct：期望 %r（复权口径），实际 %r"
               % (exrights_lib.EVENT_CHANGE_PCT, bar["change_pct"]))
        expect(abs(float(snap["account"]["equity"]) - exrights_lib.EQUITY_ON_EVENT) < 1e-9,
               "跨除权日 equity：期望 %r（本金 10 万 + 100 股），实际 %r"
               % (exrights_lib.EQUITY_ON_EVENT, snap["account"]["equity"]))
        expect(wait_text(app, "stats.float_pnl",
                         lambda text: text.startswith("+¥22.00"), timeout=30),
               "stats.float_pnl：期望 «+¥22.00 …»（100 × (10.25 − 10.03)），实际 %r"
               % txt(app, "stats.float_pnl"))
        app.settle()
        expect(not any("-48.75" in line for line in body_text(app).splitlines()),
               "状态条/正文里还出现了未复权的 −48.75%（复权口径没生效）")
        first_equity = snap["account"]["equity"]

        # ---- 第二局：多空各 100 股跨过除权日 + 四向各下一笔 -------------
        _abandon(app)
        snap = _start_fixture(app, "除权日夹具·第二局")
        expect(snap["session"]["total"] == exrights_lib.WINDOW_TOTAL,
               "第二局 session.total：期望 %d，实际 %r"
               % (exrights_lib.WINDOW_TOTAL, snap["session"]["total"]))
        _order_on(app, "order.buy", exrights_lib.LOT)
        _order_on(app, "order.short", exrights_lib.LOT)
        expect(app.wait_until(
            lambda: abs(float(app.snapshot()["account"]["cash"]) - exrights_lib.CASH_AFTER_HEDGE)
            < 1e-9, timeout=30),
            "多空各 100 股后 account.cash：期望 %r，实际 %r"
            % (exrights_lib.CASH_AFTER_HEDGE, app.snapshot()["account"]["cash"]))
        app.click("replay.next")
        expect(app.wait_until(lambda: int(app.snapshot()["session"]["index"]) == 1, timeout=30),
               "第二局 replay.next：期望走到除权日，实际 %r"
               % (app.snapshot()["session"].get("index"),))
        expect(app.wait_until(
            lambda: abs(float(app.snapshot()["account"]["equity"])
                        - exrights_lib.EQUITY_ON_EVENT_HEDGE) < 1e-9, timeout=30),
            "对冲仓跨除权日 equity：期望 %r（两腿同因子，一分不动），实际 %r"
            % (exrights_lib.EQUITY_ON_EVENT_HEDGE, app.snapshot()["account"]["equity"]))
        actions = []
        for side_id in ("order.sell", "order.cover", "order.buy", "order.short"):
            before = len(app.snapshot()["trades"])
            _order_on(app, side_id, exrights_lib.LOT)
            expect(app.wait_until(
                lambda: len(app.snapshot()["trades"]) == before + 1, timeout=30),
                "%s：除权日这一单没成交（order.error=%r）"
                % (side_id, txt(app, "order.error") if app.exists("order.error") else ""))
            actions.append(str(app.snapshot()["trades"][-1]["action"]))
        expect(actions == ["卖平仓", "买平仓", "买开仓", "卖开仓"],
               "除权日四向动作：期望 卖平仓/买平仓/买开仓/卖开仓，实际 %r" % (actions,))
        return ("除权日：change_pct +2.50%%（未复权 −48.75%%）｜开空通过｜四向 %s｜"
                "跨除权日 equity %.2f（对冲 %.2f）"
                % ("→".join(actions), float(first_equity),
                   exrights_lib.EQUITY_ON_EVENT_HEDGE))


#: 执行顺序：先首页（开局前的四步），再一局，再结算/存档，最后外壳与主题
SEQUENCE: tuple[tuple[str, Callable[[Gate], str], tuple[str, ...]], ...] = (
    ("start.entry", step_start_entry, ()),
    ("start.params", step_start_params, ("start.entry",)),
    ("start.span", step_start_span, ("start.entry",)),
    ("start.blind", step_start_blind, ("start.entry",)),
    ("shell.route", step_shell_route, ("start.entry",)),
    ("flow.random_start", step_flow_random_start, ("start.span", "start.blind")),
    ("chart.daily", step_chart_daily, ("flow.random_start",)),
    ("chart.periods", step_chart_periods, ("flow.random_start",)),
    ("chart.indicators", step_chart_indicators, ("chart.periods",)),
    ("chart.zoom", step_chart_zoom, ("chart.daily",)),
    ("replay.play", step_replay_play, ("flow.random_start",)),
    ("trade.four_way", step_trade_four_way, ("flow.random_start",)),
    ("live.position", step_live_position, ("trade.four_way",)),
    ("nav.back", step_nav_back, ("trade.four_way",)),
    ("note.reason", step_note_reason, ("trade.four_way",)),
    ("menu.annotation", step_menu_annotation, ("flow.random_start",)),
    ("menu.rulers", step_menu_rulers, ("flow.random_start",)),
    ("menu.stop", step_menu_stop, ("flow.random_start",)),
    ("menu.indicator_params", step_menu_indicator_params, ("flow.random_start",)),
    ("menu.overlay", step_menu_overlay, ("flow.random_start",)),
    ("menu.chart_settings", step_menu_chart_settings, ("flow.random_start",)),
    ("menu.draw", step_menu_draw, ("flow.random_start",)),
    ("tools.trade_history", step_tools_trade_history, ("trade.four_way",)),
    ("tools.journal", step_tools_journal, ("tools.trade_history",)),
    ("csv.export", step_csv_export, ("trade.four_way",)),
    ("session.expiry", step_session_expiry, ("trade.four_way",)),
    ("session.finish", step_session_finish, ("session.expiry",)),
    ("settle.summary", step_settle_summary, ("session.finish",)),
    ("settle.full_stats", step_settle_full_stats, ("settle.summary",)),
    ("settle.jump", step_settle_jump, ("settle.summary",)),
    # 原版明细读的是 `records\history.ini`：结算写档之后才有行（顺序即依赖）
    ("tools.orig_detail", step_tools_orig_detail, ("archive.list",)),
    ("archive.list", step_archive_list, ("session.finish",)),
    ("archive.resume", step_archive_resume, ("archive.list",)),
    ("archive.pack", step_archive_pack, ("archive.resume",)),
    ("archive.delete", step_archive_delete, ("archive.pack",)),
    ("settings.four", step_settings_four, ("shell.route",)),
    ("theme.daynight", step_theme_daynight, ("shell.route",)),
    ("theme.persist", step_theme_persist, ("theme.daynight",)),
    ("ui.tablet_buttons", step_ui_tablet_buttons, ("flow.random_start",)),
    # 票 06：除权日交易（自带夹具库 + 自己的宿主，与上面那一局互不干扰）
    ("trade.exrights", step_trade_exrights, ()),
)


# --------------------------------------------------------------------------- 资源库

def resolve_resource_lib(explicit: str | None) -> Path:
    """`$env:YF_RESOURCE_LIB` → `$env:JJS_RESOURCE_LIB` → v1 主 clone → 仓库旁。

    找不到就**直接失败**：门不许在没数据的机器上假装绿（`docs/00` §6 的第 1 条要真行情）。
    """
    candidates: list[tuple[str, str]] = []
    if explicit:
        candidates.append(("--resource-lib", explicit))
    for name in ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB"):
        if os.environ.get(name, "").strip():
            candidates.append(("$env:" + name, os.environ[name].strip()))
    candidates.append(("v1 主 clone", r"E:\ai_project\trader-pratice\resource_lib"))
    candidates.append(("仓库旁", str(ROOT / "resource_lib")))
    for label, raw in candidates:
        path = Path(raw)
        if path.is_dir() and any(path.iterdir()):
            return path
    raise SystemExit("找不到行情资源库：试过 " + "；".join(
        "%s=%s" % (label, raw) for label, raw in candidates)
        + "\naccept_v0 不在没有数据的机器上跑绿（docs/00 §6 第 1 条）。")


def git_info() -> dict[str, str]:
    """报告要能回答「这次绿是哪份代码的绿」（评审 B2）。

    `head` 是**开跑前**的提交，`head_after` 是**跑完**的提交；两者不同说明跑的过程中
    工作树被改写过（并行提交 / checkout），这份报告就**不能**当结论用 —— 报告里标
    `"stale": true` 并在控制台喊一声。`dirty` 记「有没有未提交改动」，同样是为了让
    读报告的人知道被验的到底是哪份代码。
    """
    def run(*args: str) -> str:
        try:
            import subprocess
            out = subprocess.run(["git"] + list(args), cwd=str(ROOT),
                                 capture_output=True, text=True, timeout=15)
            return out.stdout.strip()
        except Exception:  # noqa: BLE001
            return ""
    return {"branch": run("rev-parse", "--abbrev-ref", "HEAD"),
            "head": run("rev-parse", "--short", "HEAD"),
            "dirty": "1" if run("status", "--porcelain") else "0"}


def git_head_now() -> str:
    """跑完再看一眼 HEAD（与 `git_info()["head"]` 比，用来判「跑的过程中被改写」）。"""
    return git_info()["head"]


# --------------------------------------------------------------------------- selfcheck

def selfcheck() -> int:
    """证明门有牙齿：把 `status.price` 的断言故意改坏（期望 +1），门必须变红。"""
    print("[selfcheck] 把 status.price 的期望改成「末根收盘 +1」，门必须变红、退出码 1")
    original = step_chart_daily

    def broken(gate: Gate) -> str:
        app = gate.app
        got = read(app, tests=("chart.period_label",))
        expect(T(got, "chart.period_label") == "日", "period")
        close = float(app.snapshot()["session"]["bar"]["close"])
        shown = txt(app, "status.price")
        want = fmt.price_text(close + 1.0)     # ← 故意错一位（selfcheck 的「改坏」）
        expect(shown == want,
               "status.price：期望 %s（末根收盘+1，selfcheck 故意改坏），实际 %r（真值 %s）"
               % (want, shown, fmt.price_text(close)))
        return "不该跑到这里"

    globals()["step_chart_daily"] = broken
    try:
        code, report = run_gate(seed=1, keep=False,
                                json_path=str(Path(tempfile.gettempdir())
                                              / "jjs-selfcheck.json"),
                                quiet=False, title="selfcheck",
                                only_until="chart.daily",
                                mutate={"chart.daily": broken})
    finally:
        globals()["step_chart_daily"] = original
    failed = [step for step in report["steps"] if step["status"] != "pass"]
    print("[selfcheck] 退出码 %d，失败 %d 步：%s" % (
        code, len(failed), "、".join(step["key"] for step in failed) or "（无）"))
    if code == 1 and any(step["key"] == "chart.daily" for step in failed):
        print("[selfcheck] ✓ 门有牙齿：一条断言改坏就红")
        return 0
    print("[selfcheck] ✗ 门没牙齿：改坏断言后仍然绿（退出码 %d）" % code)
    return 1


# --------------------------------------------------------------------------- 主流程

def decide(*, product_missing: list[str], env_keys: set[str], fatal: object,
           early_reads: list[dict[str, Any]]) -> tuple[bool, str]:
    """门的三态判决：**只有**没缺项、没致命错、没读早了才是绿。

    「读早了」单独成一条否决项，是因为它是这半年三条 flake 的共同形状（`docs/05` §6）：
    读到的可能是上一帧，这种绿不算绿。它压过 `env`：环境缺东西还能说「下次再跑」，
    读早了说明这条断言本身不可信。
    """
    if product_missing or fatal or early_reads:
        return False, "red"
    if env_keys:
        return False, "env"
    return True, "green"


def build_driver(*, root: str | Path, resource_lib: str | Path | None, seed: int | None,
                 keep: bool, device: dict[str, Any] | None = None) -> Any:
    """这一趟由谁跑页面：PC（默认）还是平板的调试壳（`--device`，内嵌内核）。

    两条路的面**一模一样**（`uiapp.App` 的那个面）：40 步一行不改，只换宿主。
    设备驱动是 `analysis/device_app.py` 的 `DeviceApp` —— 同接口、惰性构造（`__enter__` 才起壳）。
    """
    if device is not None:
        from analysis import device_app                 # noqa: PLC0415 — 只有设备跑才要它

        adb = device.get("adb")
        if not hasattr(adb, "shell"):                   # 给的是路径（CLI）→ 造一个 Adb
            adb = device_app.lab.Adb(device_app.lab.find_adb(str(adb) if adb else None))
        adb.serial = device_app.lab.pick_device(adb, device.get("serial"))
        return device_app.DeviceApp(adb=adb, mirror_root=root, keep=keep, timeout=120.0)
    return uiapp.App(root=root, resource_lib=resource_lib, seed=seed,
                     window_size=(1440, 900), timeout=90.0, keep=keep)


# --------------------------------------------------------------------------- 报告落点

def report_target(explicit: str | Path | None = None) -> Path:
    """这次跑的报告写哪：`--json` > `$JJS_ACCEPT_JSON` > `analysis/reports/accept_v0.json`。

    纯查表，不碰磁盘 —— 所以「用例不踩 `e2e` 那份」这件事可以一条纯逻辑用例钉住
    （`analysis/tests/test_accept_run.py`）。空字符串当作没设（命令行里 `$env:X=` 很常见）。
    """
    if explicit is not None and str(explicit).strip():
        return Path(explicit)
    raw = os.environ.get(ENV_REPORT_JSON, "").strip()
    return Path(raw) if raw else REPORT_DEFAULT


def resolve_seed(seed: int | None, env: Mapping[str, str] | None = None) -> int:
    """这一局用哪个 seed：`--seed` > `$JJS_SEED` > :data:`DEFAULT_SEED`（纯函数，票 03）。

    以前这里只有 `seed or SystemRandom().randint(...)` 一条路，于是
    `gate --seed 42 --lane e2e` **钉不住那一局**：`gate.py` 只把 `42` 塞进子进程的
    `JJS_SEED`，而门自己不读它，照样掷骰子。三段顺序就是修法：

    * 显式 `--seed`（含 `gate --seed` 塞进来的那个）：人说了算；
    * `$JJS_SEED`：**门是被别人钉住的**（合并钩子 / 种子矩阵 / `--lane soak --seed`）；
    * 都没有 → 钉死的常量。坏值（`JJS_SEED=abc`）按「没设」处理，与内核 `_env_seed()`
      同一口径（`api.py`：`int()` 失败就当没给）。
    """
    if seed is not None:
        return int(seed)
    raw = str(((os.environ if env is None else env).get(ENV_SEED) or "")).strip()
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    return DEFAULT_SEED


def random_seed() -> int:
    """人工探索用的随机 seed（**只有显式 `--random-seed` 才走到这里**）。

    为什么还留着随机：2026-12-05 之前的两只真缺陷（历史 ST 档位套错年、取 3 位传输副本）
    都是随机局撞出来的。随机不是坏东西，坏的是「红了的那一局复现不出来」——
    所以它从默认值降级成一个选项，跑出来的 seed 会打在第一行与报告里。
    """
    return random.SystemRandom().randint(1, SEED_RANDOM_MAX)


def run_gate(seed: int | None, keep: bool, json_path: str | None,
             quiet: bool = False, title: str = "accept_v0",
             resource_lib: str | None = None,
             only_until: str | None = None,
             mutate: dict[str, Callable[[Gate], str]] | None = None,
             device: dict[str, Any] | None = None,
             ) -> tuple[int, dict[str, Any]]:
    """跑一遍门。`only_until` / `mutate` 只给 `--selfcheck` 用。

    真门永远跑全部 40 步、不改任何断言（`only_until=None, mutate=None`）。
    selfcheck 用 `mutate` 把一条断言故意改坏、用 `only_until` 跑到那里就收工 ——
    机制一模一样（同一条 `run_gate`、同一份报告、同一个退出码），只是省两分钟。

    `seed` 是**建议值**：走 :func:`resolve_seed`（显式 > `$JJS_SEED` > `DEFAULT_SEED`），
    报告里记的是解析之后的那个数 —— `gate.json` 的 `seed` 也是照它抄的（票 03）。

    `device` 给了就在平板的调试壳里跑（P3b 票 07）：同一条 40 步、同一份断言，
    只是宿主换成了「WebView + 内嵌 CPython」（`device_app.DeviceApp`）。
    """
    resolved_seed = resolve_seed(seed)
    lib = resolve_resource_lib(resource_lib)
    if not build_marker.ensure_idle(title, lib):
        # 库在被重写（回填 / 清洗 / 重建索引）：这一趟**一步都不跑**，退 2（票 01）。
        # 判定与文案只有一处（`build_marker.ensure_idle`），`gate.py` 用的是同一个函数。
        # **不写报告**：盘上那份 `accept_v0.json` 是发布证据之一，留一份「被挡住」的进去
        # 会被当一次结论读 —— 而被挡住的一趟本来就不是结论。
        return 2, {
            "ok": False, "verdict": "env", "version": juejinshu.version(),
            "resource_lib": str(lib), "seed": resolved_seed, "steps": [],
            "env_reason": "库在施工（资源库正在被重写，一步都没跑）",
            "coverage": {"covered": [], "missing": list(ALL_KEYS)},
        }
    started_at = datetime.now().astimezone()
    started = time.perf_counter()
    root = Path(tempfile.mkdtemp(prefix="jjs-accept-"))
    report: dict[str, Any] = {
        "ok": False, "version": juejinshu.version(), "started_at": started_at.isoformat(timespec="seconds"),
        "duration_ms": 0, "seed": resolved_seed, "resource_lib": str(lib),
        "git": git_info(), "steps": [], "coverage": {"covered": [], "missing": list(ALL_KEYS)},
        "artifacts": [], "artifacts_failed": 0, "total_keys": len(ALL_KEYS),
        "driver": {"kind": "device-embedded" if device is not None else "pc",
                   "mirror": str(root) if device is not None else None},
    }
    print("[%s] seed=%d 资源库=%s 临时根=%s%s" % (
        title, resolved_seed, lib, root,
        "（设备：调试壳 + 内嵌内核，40 步不改）" if device is not None else ""))
    try:
        with build_driver(root=root, resource_lib=lib, seed=resolved_seed,
                          keep=keep, device=device) as app:
            gate = Gate(app, resolved_seed, str(lib))
            for key, fn, needs in SEQUENCE:
                if mutate and key in mutate:
                    fn = mutate[key]
                gate.run(key, fn, needs)
                step = gate.steps[-1]
                mark = "✓" if step["status"] == "pass" else "✗"
                print("  %s %-22s %5d ms  %s" % (mark, step["key"], step["ms"],
                                                 step["detail"][:110]))
                if only_until and key == only_until:
                    break
            report["steps"] = gate.steps
            report["coverage"] = gate.coverage()
            report["artifacts"] = gate.artifacts
            # 读早了（`docs/05` §6）：这一轮里「发完动作不到 50 ms 就读 DOM」的记录。
            # 它是这半年来三条 flake 的共同形状，所以不再只当告警：记录进报告，非空即判红。
            report["early_reads"] = app.early_reads
            if gate.env_failed:
                report["env_failed"] = sorted(gate.env_failed)
                report["env_reason"] = next(iter(gate.env_failed.values()))
            report["artifacts_failed"] = int(getattr(gate, "artifacts_failed", 0))
            if device is not None:
                # 设备跑的现场：壳的地址 / 数据包 / 输入翻译（右键→长按、滚轮→捏合……）。
                # 这些**不是**判据，是读报告的人判断「这一绿灯是不是在真机上拿到的」用的。
                report["driver"].update({
                    "adb": getattr(getattr(app, "adb", None), "path", None),
                    "serial": getattr(getattr(app, "adb", None), "serial", None),
                    "device_root": getattr(app, "device_root", None),
                    "device_port": (getattr(app, "boot", {}) or {}).get("port"),
                    "pack": (getattr(app, "boot", {}) or {}).get("pack"),
                    "boot_ms": (getattr(app, "boot", {}) or {}).get("boot_ms"),
                    "page_url": (getattr(app, "boot", {}) or {}).get("url"),
                    "input_fallbacks": list(getattr(app, "input_fallbacks", []) or []),
                    "notes": list(getattr(app, "notes", []) or []),
                })
            if keep:
                print("[%s] 保留临时根：%s" % (title, root))
                report["artifacts"].append({"kind": "root", "path": str(root)})
    except BaseException as exc:  # noqa: BLE001 — 宿主级失败也要落报告
        report["steps"] = report.get("steps") or []
        from analysis import tablet_lab as _lab        # noqa: PLC0415 — 只有设备跑才可能抛它
        if isinstance(exc, _lab.EnvError):
            # 设备没连 / APK 没装 / 壳起不来：**环境**不合格（退 2），不是产品红。
            report["env_reason"] = str(exc)
            report["env_failed"] = ["driver"]
        else:
            report.setdefault("fatal", "%s: %s" % (type(exc).__name__, exc))
        if not quiet:
            traceback.print_exc()
    report["duration_ms"] = int((time.perf_counter() - started) * 1000)
    # 「这次绿是哪份代码的绿」（评审 B2）：跑完再看一眼 HEAD，跑的过程中被改写就标 stale。
    head_after = git_head_now()
    report.setdefault("git", {})
    report["git"]["head_after"] = head_after
    if head_after and report["git"].get("head") and head_after != report["git"]["head"]:
        report["stale"] = True
        print("[%s] 警告：跑的过程中 HEAD 变了（%s → %s）—— 这份报告不能当结论，"
              "冻结分支后重跑" % (title, report["git"]["head"], head_after), flush=True)
    by_key = {step["key"]: step["status"] for step in report["steps"]}
    missing = [key for key in ALL_KEYS if by_key.get(key) != "pass"]
    report["coverage"] = {"covered": [key for key in ALL_KEYS if by_key.get(key) == "pass"],
                          "missing": missing}
    env_keys = set(report.get("env_failed") or [])
    product_missing = [key for key in missing if key not in env_keys]
    early = report.get("early_reads") or []
    if env_keys and not report["steps"]:
        # **一步都没跑**且是环境问题（设备没连 / APK 没装）：退出 2。
        # 不能交给 `decide`：那 40 行全是「缺项」，会被读成产品红（本轮新增的 `--device` 路径）。
        report["ok"], report["verdict"] = False, "env"
    else:
        report["ok"], report["verdict"] = decide(product_missing=product_missing,
                                                 env_keys=env_keys,
                                                 fatal=report.get("fatal"),
                                                 early_reads=early)
    if early:
        # 门红了要说得清是哪一行：读的是哪个控件、隔了多少毫秒。
        print("[%s] 读早了 %d 次（发完动作不到 50 ms 就读 DOM，docs/05 §6）：%s" % (
            title, len(early),
            "、".join("%s(%s) %sms" % (item["read"], item["id"], item["gap_ms"])
                     for item in early[:6]) + ("…" if len(early) > 6 else "")), flush=True)
    if only_until:
        # selfcheck 只跑了一段：报告里标出来，别让人误当成一次真门的结果
        report["partial"] = True
        report["only_until"] = only_until
    target = report_target(json_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failed_keys = [key for key in ALL_KEYS if by_key.get(key) != "pass"]
    if report["ok"]:
        summary = "全绿"
    elif report["verdict"] == "env" and not report["steps"]:
        summary = "环境不合格（一步都没跑）"
    else:
        summary = "红：" + "、".join(failed_keys[:8]) + ("…" if len(failed_keys) > 8 else "")
    print("[%s] %s｜失败 %d 步｜覆盖 %d/%d｜%d ms｜seed=%d｜HEAD=%s%s｜报告 %s" % (
        title, summary, len(failed_keys), len(report["coverage"]["covered"]), len(ALL_KEYS),
        report["duration_ms"], resolved_seed,
        (report.get("git") or {}).get("head") or "?",
        "（stale：跑的过程中被改写过）" if report.get("stale") else "",
        target))
    if report["verdict"] == "env":
        print("[%s] 环境不合格（%s）—— 不算产品红，重跑一次" % (
            title, report.get("env_reason") or "?"), flush=True)
        return 2, report
    return (0 if report["ok"] else 1), report


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001 — 非 TTY 时可能不给改
            pass
    parser = argparse.ArgumentParser(prog="accept_v0", description="v0 端到端门")
    parser.add_argument("--seed", type=int, default=None,
                        help="固定种子（缺省 = $JJS_SEED，再缺省 = 钉死的 %d）" % DEFAULT_SEED)
    parser.add_argument("--random-seed", action="store_true",
                        help="人工探索用：显式掷一个随机 seed（跑出来的数会打在第一行与报告里）")
    parser.add_argument("--keep", action="store_true", help="保留临时 JJS_ROOT 与截图")
    parser.add_argument("--json", dest="json_path", default=None, help="报告落点")
    parser.add_argument("--resource-lib", default=None, help="行情资源库路径（默认四跳探测）")
    parser.add_argument("--selfcheck", action="store_true",
                        help="证明门有牙齿：故意改坏一条断言，必须变红")
    parser.add_argument("--device", action="store_true",
                        help="在真平板的调试壳里跑这 40 步（P3b 票 07：**内嵌内核**，"
                             "`am start` 不带 `-e url`；同一条门、同一份断言，只换宿主）。"
                             "配 --adb / --serial；报告默认落 accept_v0-embedded.json")
    parser.add_argument("--adb", default=None, help="（--device）adb 可执行文件")
    parser.add_argument("--serial", default=None, help="（--device）设备序列号")
    args = parser.parse_args(argv)
    if args.selfcheck:
        return selfcheck()
    device = {"adb": args.adb, "serial": args.serial} if args.device else None
    seed = random_seed() if args.random_seed else args.seed
    if args.random_seed:
        print("[accept_v0] --random-seed：这一局的 seed=%d（人工探索；复现就带 --seed %d）"
              % (seed, seed), flush=True)
    json_path = args.json_path
    if device is not None and not json_path:
        # 设备跑的结果**不许**盖掉 PC 门那份 `accept_v0.json`：两份证据各落各的。
        json_path = str(REPORT_DEFAULT.with_name("accept_v0-embedded.json"))
    code, _report = run_gate(seed=seed, keep=args.keep, json_path=json_path, device=device)
    return code


if __name__ == "__main__":
    raise SystemExit(main())


# -*- coding: utf-8 -*-
r"""`analysis/gate.py` —— 唯一入口：**选 → 跑 → 判 → 写报告**。

```powershell
python analysis\gate.py --lane docs          # 提交前（0.7 s + 公开面扫描 2 s）
python analysis\gate.py --lane fast          # 默认迭代门（今天 69 s，含体验冒烟 5 s）
python analysis\gate.py --lane pytest        # 只问「全量用例绿不绿」（两步：not heavy + heavy，10–11 min）
python analysis\gate.py --lane ui            # 改了界面
python analysis\gate.py --lane e2e           # 只问 39 键（约 75 s；seed 钉死，见 docs/05 §3.1）
python analysis\gate.py --lane seeds         # 种子矩阵：8 只固定 seed 各开一局（7 s，只走内核路径）
python analysis\gate.py --lane teeth         # 证明门有牙齿
python analysis\gate.py --lane doctor        # 环境体检：解释器/依赖/hooksPath/资源库（1 s）
python analysis\gate.py --lane full          # 收工（约 6 min）
python analysis\gate.py --lane soak --repeat 3
python analysis\gate.py --changed            # 按 git diff 选车道
```

**两条已建好、以前只在有人想起时才跑的高速检查，现在都是车道里的一步**（票 04）：
文档车道的第二步是**公开面扫描**（`analysis/tools_scan_public.py`，约 2 s：行情数据 / 凭据 /
私人绝对路径有没有混进会进仓库的文件），快速车道的第一步是**体验冒烟**
（`tools/exp.py --check --all`，7 个场景各起一次内核 → 快照 → 需要的再开局，约 5 s）。
两条都不依赖资源库：冒烟缺库时**跳过并说明**（退 0，不是假红），扫描只读 git 清单与文件。

退出码只有三种：`0` 全绿 / `1` 产品红 / `2` 环境或用法错误（重跑 / 改命令）。
口径见 `docs/05-测试框架.md` §1，设计见 `.scratch/gate/design.md`。

**`full` 里那两条满载敏感的用例单列一步**（票 05）：`test_accept_run` 的整局 39 步与
`test_cdp_smoke` 的进程树都带 `heavy`，`full` 跑 `-m "not heavy"` + `-m heavy` 两步 ——
不是缩判据（`full` 仍一条不少），是把它们从「和 1600 条抢 CPU」的场面里摘出来，
红了也知道该怪谁。`--lane pytest` 同样是这两步（合起来 = 全量），只是不带 docs / e2e /
journey / tablet780。

这一版是**骨架**（设计第 2 步的 2a）：选车道、跑子进程、判退出码、写 `gate.json` 都已可用；
两件事按设计故意留到后面：

* `--key` 要 conftest 的 `--jjs-key` 与 39 键打标（2c），没落地前直接拒绝，不静默跑全量；
* 诊断包（`fail/<lane>-<stamp>/`）是第 3 步 3c，现在 `failures[].bundle` 一律 `null`。

**只有一套选择口径**：`-m`。第 1 步 marker 化之前这里还留着一条「`-m ui` 命中 0 条就退回
文件 glob」的降级路径，marker 落地后它永远不可达，已删（设计 3a-1：快慢由 marker 说了算，
不再有第二个真值）。`selector` 里也不会再出现 `--ignore`。
"""
from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import contextvars
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8")          # AGENTS T1：控制台是 GBK

from juejinshu.core.store import write_json_atomic  # noqa: E402  T6：替换要重试

from analysis import bundles                        # noqa: E402  诊断包目录规则（与 conftest 共用）
from analysis import build_marker                   # noqa: E402  资源库「施工中」标记（票 01）


def _accept_v0():
    """`accept_v0` 的 39 键与 SHA 戳只从这里来（不抄第二份）。

    迟到导入：`accept_v0` 会拖进 `uiapp` 与 `cdp`（0.43 s 实测），而 `--lane docs`
    是提交钩子要跑的那条车道 —— 它一条浏览器用例都不跑，不该为这份 import 图付钱。
    """
    from analysis import accept_v0      # noqa: PLC0415
    return accept_v0

PY = sys.executable
TESTS = "analysis/tests"
CHECKS = "analysis/check_docs.py"
GATE = "analysis/accept_v0.py"
JOURNEY = "analysis/journey.py"
TABLET_JOURNEY = "analysis/tablet_journey.py"
SEED_MATRIX = "analysis/seed_matrix.py"
#: 两条「已建好但没接线」的高速检查（票 04）：一个起 7 次内核（约 5 s），一个扫公开面（约 2 s）。
EXP = "tools/exp.py"
SCAN_PUBLIC = "analysis/tools_scan_public.py"
#: 冒烟的报告：**不进库**。它是这一步的读数，不是发布证据（`cache/` 已忽略，AGENTS T4）——
#: 与 `seed-matrix.json` 的区别就在这里：那份是收口要入库存档的证据，这份每跑一次就变。
SMOKE_REPORT = "cache/.gate/smoke.json"
#: 各车道实时输出日志目录（运行期文件，不入库；AGENTS T4）：长跑时可随时 tail 查进度。
LOG_DIR = ROOT / "cache" / ".gate"
HEARTBEAT_S = 60.0
_QUIET: contextvars.ContextVar[bool] = contextvars.ContextVar("jjs_gate_quiet", default=False)
#: 种子矩阵的报告：**入库**（`docs/05` §2 的车道表点着它），与本文件一起提交。
SEED_MATRIX_JSON = "analysis/reports/seed-matrix.json"
#: 780 那一档的平板旅程报告：与 909 的 sim 报告分开落盘，两条档位互不覆盖。
TABLET_780_JSON = "analysis/reports/tablet-journey-780.json"
#: 体验审计与形式化核验脚本（ADR-0032，独立车道 `ux` / `formal`，运行期报告落 `cache/.gate/`）。
UX_AUDIT = "analysis/ux/audit.py"
UX_REPORT = "cache/.gate/ux-audit.json"
FORMAL_VERIFY = "analysis/formal/verify_formal.py"
FORMAL_REPORT = "cache/.gate/formal.json"
REPORT_DEFAULT = ROOT / "analysis" / "reports" / "gate.json"

EXIT_OK, EXIT_RED, EXIT_ENV = 0, 1, 2
VALID_LANES = ("docs", "fast", "pytest", "ui", "e2e", "teeth", "journey", "full", "soak",
               "seeds", "doctor", "ux", "formal")

#: `heavy`：满载下会抖的两条（票 05）—— `test_accept_run` 里真跑整局 39 步的那条、
#: `test_cdp_smoke` 里数进程树的那条。它们**不是不重要**，而是量大：一条自带一整套浏览器，
#: 和 1600 条串行跑到最后时，别的树同时在跑门就会把它们挤到超时（2026-11-30 的两次 `full`
#: 红都是这一类，单跑都绿）。`full` 因此把它们拆成**单独一步**，红了也能一眼看出是谁。
HEAVY_EXPR = "heavy"
#: `full` 的第一条 pytest 步：全量减去 `heavy`。两条合起来仍是「一条不少」。
FULL_EXPR = "not heavy"

#: `--lane pytest` 的**卡死兜底**（不是性能判据，与 `JOURNEY_TIMEOUT_S` 同一个道理）。
#: 这条车道本来就要跑全量（含两条整局），空闲 10–11 min；600 s 那个默认值在满载时
#: 会把它掐死 —— 2026-11-30 实测 `--lane pytest` 第一步就撞在 600.0 s 上，一条用例没跑完。
#: 长车道给长兜底：1800 s 只用来区分「慢」和「卡死」。
PYTEST_LANE_TIMEOUT_S = 1800

#: 体验旅程的**卡死兜底**，不是性能判据（每条旅程自己的 `budget.seconds` 才是：`full_cycle`
#: 420 s、`intraday` 180 s…）。六条旅程里 `full_cycle` 要连点 299 下，机器冷或忙时单按成本
#: 从 90 ms 涨到 700 ms，一趟就从 55 s 拉到 4 分钟 —— 240 s 会把它误判成卡死（2026-11-28
#: 的 `--lane full` 就这么红过一次，同代码单跑 51 s）。兜底放到 600 s，与 pytest 同一口径。
JOURNEY_TIMEOUT_S = 600
#: `fast` 车道排掉的两层：真起浏览器的（`ui`）与真跑门/整局的（`slow`）。
#: `gate` 层不再被排除：门自己的**轻**用例（花名册、报告形状、诊断包目录规则）本来就是纯逻辑，
#: 排掉它们只是让 fast 少验一块；真正要几分钟的那几条自己带 `slow`（`test_accept_run.py` 里真跑
#: 门与 selfcheck 的两条），排的仍是它们。`teeth` 跑的是同一层里**不带 slow** 的那一半。
FAST_EXPR = "not ui and not slow"

#: 体验冒烟的卡死兜底（不是性能判据：7 个场景实测 4–5 s）。每个场景自己还有 25 s 的
#: 起内核上限（`tools/exp.py` 的 `READY_TIMEOUT`），七次串起来最坏约 175 s —— 300 s 只用来
#: 区分「慢」和「卡死」。
SMOKE_TIMEOUT_S = 300
#: 公开面扫描的兜底：381–464 个文件实测 1.1–2 s，60 s 足够；它只读 git 清单与文本。
SCAN_TIMEOUT_S = 60


# --------------------------------------------------------------------------- 值对象

@dataclass(frozen=True)
class Selection:
    """「跑什么」的纯值。空 `lanes` 是合法的，`main` 会把它当用法错误（退出 2）。"""

    lanes: frozenset[str] = frozenset({"fast"})
    markers: frozenset[str] = frozenset()      # 只收窄 `fast` 车道
    files: tuple[str, ...] = ()                # 只给「改了 analysis/tests/**」
    keys: tuple[str, ...] = ()
    repeat: int = 1
    changed: tuple[str, ...] = ()
    forced: str | None = None
    reason: str = ""
    notes: tuple[str, ...] = ()
    k: str = ""                                # `-k` 表达式：造一次失败只要几秒


@dataclass(frozen=True)
class PlannedStep:
    kind: str                                  # docs | pytest | accept | selfcheck
    lane: str
    timeout_s: int = 600
    expr: str = ""                             # pytest -m（唯一的选择口径）
    files: tuple[str, ...] = ()                # 只给「改了 analysis/tests/**」用
    k: str = ""                                # pytest -k（`--k` 透传）


@dataclass(frozen=True)
class Plan:
    selection: Selection
    steps: tuple[PlannedStep, ...]
    notes: tuple[str, ...] = ()


# --------------------------------------------------------------------------- 选（纯函数）

def selection_of(lane_spec: str | None = None, *, keys: Sequence[str] = (),
                 repeat: int = 1, reason: str = "显式 --lane", k: str = "") -> Selection:
    """把 `--lane a,b` 解析成 `Selection`。未知车道 / 未知键一律抛 `ValueError`。"""
    if lane_spec is None or not lane_spec.strip():
        lanes = ("fast",)
    else:
        lanes = tuple(part.strip() for part in lane_spec.split(",") if part.strip())
    unknown = [lane for lane in lanes if lane not in VALID_LANES]
    if unknown:
        raise ValueError("未知车道 %s（可选：%s）" % (unknown, " / ".join(VALID_LANES)))
    picked = tuple(keys)
    bad = [key for key in picked if key not in _accept_v0().ALL_KEYS]
    if bad:
        raise ValueError("未知键 %s（39 个键的唯一来源是 accept_v0.ALL_KEYS，见 docs/03 §14）" % bad)
    return Selection(lanes=frozenset(lanes), keys=picked, repeat=max(1, int(repeat)),
                     reason=reason, k=str(k or "").strip())


def selection_from_changed(paths: Sequence[str], *, lane_spec: str | None = None,
                           keys: Sequence[str] = (), repeat: int = 3) -> Selection:
    """`docs/05` §7 的八条映射。纯函数：只吃路径，不碰磁盘。"""
    lanes: set[str] = set()
    markers: set[str] = set()
    files: list[str] = []
    forced: str | None = None
    notes: list[str] = []
    norm = [str(p).replace("\\", "/") for p in paths]

    for path in norm:
        if path.startswith("docs/01"):
            forced = "full"
            notes.append("docs/01 改过 → 强制 full（39 个键的清单可能对不上）")
        elif path.startswith("docs/"):
            lanes.add("docs")
        elif path.startswith(("juejinshu/core/", "juejinshu/domain/", "juejinshu/data/")):
            lanes |= {"docs", "fast"}
            markers |= {"domain", "kernel"}      # 口径变了两层都要看
        elif path.startswith("juejinshu/kernel/") or "/providers/" in path:
            lanes |= {"docs", "fast", "ui"}
            markers |= {"kernel", "ui"}          # 协议变了两边都要看
        elif path.startswith("juejinshu/ui/"):
            lanes |= {"docs", "ui"}
        elif path.startswith("analysis/tests/"):
            files.append(path)
        elif path in ("analysis/gate.py", "analysis/accept_v0.py",
                      "analysis/uiapp.py", "analysis/cdp.py"):
            lanes |= {"teeth", "e2e"}            # 门自己改过 → 必须证明还能变红
        else:
            lanes.add("fast")

    if not lanes and not files and forced is None:
        lanes.add("fast")
        notes.append("工作树没有可归类的改动 → 跑 fast（不是「没有东西要跑」）")
    if files:
        lanes.add("files")

    if forced is not None:
        lanes = {forced}
    elif lane_spec is not None and lane_spec.strip():
        requested = set(selection_of(lane_spec, keys=keys, repeat=repeat).lanes)
        kept = lanes & requested
        if files:
            kept |= {"files"}
        if not (kept - {"files"}):
            notes.append("--lane %s 与 --changed 的推导没有交集 → 选择为空" % lane_spec)
        lanes = kept

    return Selection(lanes=frozenset(lanes), markers=frozenset(markers),
                     files=tuple(files), keys=tuple(keys), repeat=max(1, int(repeat)),
                     changed=tuple(norm), forced=forced, notes=tuple(notes),
                     reason="changed:%s" % ("full" if forced == "full" else ",".join(sorted(lanes))))


def whole_suite_steps(prefix: str, timeout_s: int, k: str = "") -> tuple[PlannedStep, ...]:
    """全量用例的**两步**：`-m "not heavy"` + `-m heavy`（票 05）。

    合起来仍是「一条不少」（`full` 与 `--lane pytest` 都靠这一步保证覆盖），分成两步只为
    把满载敏感的那两条（整局 39 步 / 进程树）从「和 1600 条抢 CPU」的场面里摘出来 ——
    那种红不是产品红：2026-11-30 实测 `--lane pytest` 一趟全量里就它一条红，单跑 21.8 s 绿。
    `prefix` 只是两步在 `gate.json` / 诊断包目录里的名字（`full` / `full-heavy` 等）。

    **`-k` 只给 `not heavy` 那一步**（评审 R1 §9）：`--k` 是用来「造一次失败只要几秒」的探针，
    它命中的用例几乎必然在那一千八百条里；两步都塞 `k` 时，另一步必然 0 条 ——
    `_run_step` 把 0 条判成环境红（`exit=2`），于是 `--lane pytest --k <普通用例>` 变成假红。
    只给第一步之后，`heavy` 那两步照旧跑（它是判据的一部分，不因探针而消失）；
    反过来「`-k` 只命中 heavy 那条」时第一步会 0 条 —— 那是**如实**的「没命中」，
    报错里会点名 `--k`（见 `_run_step`），要单跑那一条请直接用 pytest。
    """
    return (PlannedStep("pytest", prefix, timeout_s, expr=FULL_EXPR, k=k),
            PlannedStep("pytest", prefix + "-heavy", timeout_s, expr=HEAVY_EXPR))


def plan(sel: Selection, *, timeout_s: int = 600) -> Plan:
    """把 `Selection` 变成一串要跑的子进程。纯函数：不读 marker、不碰磁盘。"""

    notes = ([sel.reason] if sel.reason else []) + list(sel.notes)
    lanes = set(sel.lanes)

    if "full" in lanes or sel.forced == "full":
        return Plan(sel, (
            PlannedStep("docs", "docs", 120),
            # 两条高速检查也在收口那一趟里（票 04）：`full` 不许比一次提交验得少。
            # 排在 pytest 前面 —— 两条合计约 7 s，红了不必等 8 分钟后的 accept 才露面。
            PlannedStep("scan", "scan", SCAN_TIMEOUT_S),
            PlannedStep("smoke", "smoke", SMOKE_TIMEOUT_S),
            # 种子矩阵排在 docs 后面（票 03）：整条 `full` 里**最便宜的一条判据**
            # （7 s、只起内核），它红就意味着「门钉的那一局开不起来了」—— 那种红不该
            # 等到 8 分钟后的 accept 才露面。收口时它必须跑，所以放在车道里，不靠人记得手补。
            PlannedStep("seeds", "seeds", timeout_s),
            # 1619 条拆成「全量减 heavy」+「heavy」两步（票 05）：合起来一条不少，
            # 但满载敏感的那两条不再和整局抢 CPU —— 它们单列一步，红的时候只怪它们自己。
            #
            # 兜底与 `--lane pytest` 同一个口径（`retro-2026-12-05` 收口实测）：`not heavy` 这一步
            # 2026-12-05 在收口那一趟里**撞在默认的 600 s 上**（`full` 的 9 步里只有它红，别的全绿：
            # docs / scan / smoke / seeds / heavy / e2e / journey / tablet780）。500 s 是 1.0.0 的
            # 读数，那时全量 1873 条；现在 2324 条，同一台机器上空闲也要 600 s 上下。
            # 600 s 只用来区分「慢」和「卡死」，长车道给长兜底 —— 这不是性能判据。
            *whole_suite_steps("full", max(int(timeout_s), PYTEST_LANE_TIMEOUT_S)),
            PlannedStep("accept", "e2e", 300),
            PlannedStep("journey", "journey", JOURNEY_TIMEOUT_S),  # 六条旅程，见下
            PlannedStep("tablet_journey", "tablet780", 240),       # 平板 780 那一档的画线旅程
        ), tuple(notes))

    steps: list[PlannedStep] = []
    if "doctor" in lanes:
        # 环境体检排在最前：环境不合格时后面每一条都会红，先看体检能省掉一次 60 s 的误判。
        # 它**只**在这条车道里出现（别的车道一条都不带），否则每次 fast 都要多花 1 s。
        steps.append(PlannedStep("doctor", "doctor", 120))
    if "docs" in lanes:
        steps.append(PlannedStep("docs", "docs", 120))
        # 公开面扫描（票 04）：查「会进仓库的文件」里有没有行情数据 / 凭据 / 私人绝对路径。
        # 它和 `check_docs` 是同一批读者（提交前那一次），所以进文档车道而不是快速车道：
        # 2 s 的代价，换来「误提交一次私人路径」这种不可逆事故在钩子上就被挡住。
        steps.append(PlannedStep("scan", "scan", SCAN_TIMEOUT_S))
    if "pytest" in lanes:
        # 「只想知道全量用例绿不绿」：`analysis/tests` 一条不落（`not heavy` + `heavy` 合起来
        # 就是全量，含 slow），不跑 docs / e2e / journey / tablet780。退出码与门同口径（票 05）。
        # 为什么也拆两步：满载敏感的那条在 1665 条的尾巴上会抖红（单跑 21.8 s 绿），
        # 拆分让「红的是谁」一眼可见；兜底单独放宽（见 PYTEST_LANE_TIMEOUT_S）。
        steps.extend(whole_suite_steps("pytest", max(int(timeout_s), PYTEST_LANE_TIMEOUT_S),
                                       sel.k))
    if "fast" in lanes:
        # 体验冒烟（票 04）：7 个场景各起一次内核 → `/api/snapshot` → 需要的再 `train.start`，
        # **不开窗口**，实测 4–5 s。排在 pytest **前面**：它是整条车道里最便宜的一条判据，
        # 而它红的意思是「内核起不来」—— 那种红让 1600 条用例各自失败一次要读十分钟才看得出来。
        # 缺资源库时它自己跳过（退 0 + 说明），不制造假红（`--skip-missing-lib`）。
        steps.append(PlannedStep("smoke", "smoke", SMOKE_TIMEOUT_S))
        expr = FAST_EXPR
        if sel.markers:
            expr += " and (%s)" % " or ".join(sorted(sel.markers))
        steps.append(PlannedStep("pytest", "fast", timeout_s, expr=expr, k=sel.k))
    if "files" in lanes and sel.files:
        steps.append(PlannedStep("pytest", "files", timeout_s, files=sel.files, k=sel.k))
    if "ui" in lanes:
        # 迭代门里的 `ui` 不跑 `slow`（评审 S7）：`test_ui_idle_redraw.py` 的 30 s 静止档带
        # `slow`，它属于 `soak`（下面那条表达式仍是 `ui`，所以三趟 soak 才会跑它）。
        steps.append(PlannedStep("pytest", "ui", timeout_s, expr="ui and not slow", k=sel.k))
    if "e2e" in lanes:
        steps.append(PlannedStep("accept", "e2e", 300))
    if "seeds" in lanes:
        # 种子矩阵（票 03）：N 个固定 seed 各开一局，**只走内核路径**（不起 Edge、不做 CDP）。
        # 它是「随机性」唯一被允许存在的地方 —— 门本身钉一个 seed，覆盖交给这条车道。
        # 一条命令跑完整个矩阵；红了点名 seed，不重跑（`analysis/seed_matrix.py` 的判据）。
        steps.append(PlannedStep("seeds", "seeds", timeout_s))
    if "journey" in lanes:
        # 体验旅程：真人路径 + 探针，判红只看 high。和 e2e 分开成一条车道，
        # 因为「功能在不在」与「顺不顺手」是两件事（docs/07）。
        steps.append(PlannedStep("journey", "journey", JOURNEY_TIMEOUT_S))
        # 平板 780 档（真机 Edge 标签态的形状）：只跑画线那条。909 的 sim 环把它挡住了，
        # 而 780 下浮动条会撞上「上方放不下」的钳位 —— 2026-11-29 就是这么漏过一条真缺陷的。
        steps.append(PlannedStep("tablet_journey", "tablet780", 240))
    if "teeth" in lanes:
        # 牙齿 = selfcheck（改坏一条断言必须红）+ 门那一层的轻用例（花名册 / 报告形状 /
        # 诊断包规则）。真跑门的两条带 `slow`，不在这里陪跑，否则 `teeth` 从 5 s 变成 5 分钟。
        steps.append(PlannedStep("selfcheck", "teeth", 300))
        steps.append(PlannedStep("pytest", "teeth", timeout_s, expr="gate and not slow"))
    if "soak" in lanes:
        # soak 跑整个 ui 层（**含** `slow`）：30 s 静止档、整局这类长用例只在 soak/full 里出现
        # （评审 S7），迭代门的 `ui` 已把它排掉。
        for index in range(max(1, sel.repeat)):
            steps.append(PlannedStep("pytest", "soak[%d]" % (index + 1), timeout_s,
                                     expr="ui", k=sel.k))
    if "ux" in lanes:
        # 12 维定量体验审计 + 基线棘轮 + 13 条实时 DOM 金丝雀（ADR-0032）
        steps.append(PlannedStep("ux", "ux", max(int(timeout_s), 300)))
    if "formal" in lanes:
        # TLA+ 状态机穷举 + 6 项故障注入自证（ADR-0032）
        steps.append(PlannedStep("formal", "formal", 120))
    return Plan(sel, tuple(steps), tuple(notes))


# --------------------------------------------------------------------------- 体检（doctor，票 02）

#: 依赖体检的三件：`pytest` 跑用例、`websockets` 是内核协议、`numpy` 是 v1 黄金对照要的
#: （`analysis/tests/test_indicators_v1.py` → v1 的 `yifei_clone.indicators` → `import numpy`）。
#: 第三条是 2026-11-30 补的：写进 `pyproject.toml` 之前，干净 venv 跑 `--lane fast` 是 96 条假红。
DOCTOR_DEPS = ("pytest", "websockets", "numpy")

#: 资源库四跳，顺序 = `accept_v0.resolve_resource_lib`（**门**的那份，也是 `--lane e2e` /
#: `journey` 真正用的那份）。注意它与**产品**那四跳（`core.paths.resource_lib_candidates()`：
#: YF → JJS → `<data_root>` → 仓库旁）**不是同一份**：产品没有 v1 主 clone 那一跳，所以
#: `python -m juejinshu` 在这些机器上首屏会说「找不到行情资源库」（AGENTS T2）。
#: 体检问的是「门能不能跑」，所以跟门那份对齐；两处分叉由 `_live_lib()` 的交叉核对拦住。
LIB_HOPS = ("$env:YF_RESOURCE_LIB", "$env:JJS_RESOURCE_LIB", "v1 主 clone", "<仓库>/resource_lib")

#: v1 主 clone 的默认位置（`accept_v0.resolve_resource_lib` 的第三跳；可用 `$JJS_V1_ROOT` 改，
#: 与 `analysis/tests/v1_golden.py` 同一个变量名 —— 一台机器上只有一份 v1 仓库）。
LIB_V1_DEFAULT = r"E:\ai_project\trader-pratice"


@dataclass(frozen=True)
class Check:
    """体检的一条。`ok` 为假时 `detail` 必须说清「缺什么 + 怎么补」，别只说「失败」。"""

    name: str
    ok: bool
    detail: str


def python_version_matches(actual: str, pin: str) -> bool:
    """`3.12.14` 与 `.python-version` 的 `3.12` 是否一致（pin 只到次版本时按前缀比）。"""
    want = str(pin or "").strip().lstrip("v")
    got = str(actual or "").strip()
    if not want or not got:
        return False
    return got == want or got.startswith(want + ".")


def declared_dist_names(pyproject_text: str) -> tuple[str, ...]:
    """`[project].dependencies` 里的项目名（`numpy>=2.0` → `numpy`）。

    读的是**仓库里写的那份**，不是「这台机器装了什么」：`uv sync` 只装写进去的东西，
    「本机有、仓库没写」正是干净环境必红的那个洞。
    """
    try:
        data = tomllib.loads(pyproject_text)
    except Exception:                                        # noqa: BLE001 - 坏 TOML 由别处报
        return ()
    raw = (data.get("project") or {}).get("dependencies") or []
    names: list[str] = []
    for item in raw:
        name = re.split(r"[<>=!~\[\s;(]", str(item), maxsplit=1)[0].strip().lower()
        if name:
            names.append(name.replace("_", "-"))
    return tuple(names)


def missing_modules(declared: Sequence[str], available: Sequence[str]) -> tuple[str, ...]:
    """声明的依赖里哪几条这个解释器 import 不到。纯函数：`available` 由调用方算。"""
    have = {str(name).lower().replace("_", "-") for name in available}
    return tuple(str(name) for name in declared
                 if str(name).lower().replace("_", "-") not in have)


def importable_modules(names: Sequence[str]) -> tuple[str, ...]:
    """这个解释器能 import 的名字（`find_spec` 不执行被测代码，几十微秒）。"""
    out: list[str] = []
    for name in names:
        try:
            if importlib.util.find_spec(name) is not None:
                out.append(name)
        except (ImportError, ValueError, AttributeError):
            continue
    return tuple(out)


def hooks_path_matches(raw: str | None, root: Path | None = None) -> bool:
    """`core.hooksPath` 是否指向**本仓库**的 `.githooks`（相对路径按仓库根解析）。

    它是**机器本地配置**（`git config core.hooksPath`），不在仓库里、新 clone 也没有 ——
    所以它只能靠体检发现，文档里写一句「装钩子」是查不出漏的。

    判据是**绝对路径相等**（评审 R1 §8）：只比末段 `.githooks` 时，指到别的仓库（甚至
    别的批次的树）的 `.githooks` 也算绿 —— 那台机器上的提交门跑的是别人那份门脚本，
    而体检一句话都不说。相对路径照 git 的口径按仓库根解析。
    """
    text = str(raw or "").strip()
    if not text:
        return False
    base = Path(root or ROOT)
    target = Path(text.replace("\\", "/")).expanduser()
    if not target.is_absolute():
        target = base / target
    try:
        return target.resolve() == (base / ".githooks").resolve()
    except OSError:
        return False


def lib_usable(path: Path) -> bool:
    """一跳「算找到了」：目录存在且非空（与 `accept_v0.resolve_resource_lib` 同一口径）。"""
    try:
        return path.is_dir() and any(path.iterdir())
    except OSError:
        return False


def resource_lib_hops(env: Mapping[str, str] | None = None, *,
                      root: Path | None = None) -> tuple[tuple[str, Path], ...]:
    """资源库四跳：`(标签, 路径)`。纯函数 —— 只吃 env 与仓库根，不碰磁盘。

    顺序 = `accept_v0.resolve_resource_lib`（门的那份）：v1 旧变量 → 本产品变量 →
    v1 主 clone → 仓库旁。体检要回答的是「门能不能跑」，所以跟门走、不跟产品走
    （产品那四跳里没有 v1 主 clone，见 AGENTS T2）。
    """
    env = os.environ if env is None else env
    base = Path(root or ROOT)
    hops: list[tuple[str, Path]] = []
    for label, name in ((LIB_HOPS[0], "YF_RESOURCE_LIB"), (LIB_HOPS[1], "JJS_RESOURCE_LIB")):
        raw = str(env.get(name) or "").strip()
        if raw:
            hops.append((label, Path(raw).expanduser()))
    v1_root = str(env.get("JJS_V1_ROOT") or "").strip() or LIB_V1_DEFAULT
    hops.append((LIB_HOPS[2], Path(v1_root).expanduser() / "resource_lib"))
    hops.append((LIB_HOPS[3], base / "resource_lib"))
    return tuple(hops)


def first_usable_lib(hops: Sequence[tuple[str, Path]],
                     usable: Callable[[Path], bool] = lib_usable,
                     ) -> tuple[str, Path] | None:
    """按顺序找第一跳能用的，返回 `(标签, 路径)`；都找不到就 `None`。"""
    for label, path in hops:
        if usable(path):
            return label, path
    return None


def _git_hooks_path(root: Path) -> str | None:
    """`git config --get core.hooksPath`（读不到就给 None，由调用方说缺什么）。"""
    try:
        done = subprocess.run(["git", "config", "--get", "core.hooksPath"], cwd=str(root),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=15)
    except Exception:                                        # noqa: BLE001
        return None
    return (done.stdout or "").strip() or None


def _live_lib() -> Path | None:
    """门自己的答案：`accept_v0.resolve_resource_lib(None)`。

    四跳都找不到时那个函数是 `SystemExit`（不是异常），所以这里单独接住 —— 体检要**报**它，
    不该跟着一起退 2。它是这一条的**唯一真源**：`resource_lib_hops` 只是给它补标签，
    两处分叉时体检会把这句说出来（比再抄一份 hop 表更可靠）。
    """
    try:
        return Path(_accept_v0().resolve_resource_lib(None))
    except SystemExit:
        return None
    except Exception:                                        # noqa: BLE001
        return None


def _marker_lib() -> Path | None:
    """「施工中」标记按哪个库判：四跳里第一条能用的（与体检第 5 条同一份 hop 表）。

    刻意**不**走 `_live_lib()`：那一条会拖进 `accept_v0`（连带 `uiapp` + `cdp`，实测 0.43 s），
    而这条判据在**每条车道**上都要过一遍 —— `--lane docs` 现在是 1.6 s，不该为它涨 25%。
    两份解析万一分叉，体检第 5 条会把「两处解析分叉了」直接说出来（doctor 是人的出口）。
    """
    hit = first_usable_lib(resource_lib_hops())
    return None if hit is None else Path(hit[1])


# --------------------------------------------------------------------------- 种子（票 03）
#
# 2026-12-05 之前：`--seed` 只被塞进子进程的 `JJS_SEED`，而 `accept_v0` **不读**它 ——
# 于是「`gate --seed 42 --lane e2e` 钉住这一局」是个假象，门照样掷骰子（合并钩子被随机
# 撞红两次，其中一次把合并堵死）。现在链子是：`effective_seed()` → `env["JJS_SEED"]`
# → `accept_v0.resolve_seed()` → 内核 `Context.seed`，报告里记的是**真正用的那个数**。
#
# 钉的数只有一个落点（`accept_v0.DEFAULT_SEED`）：本文件与合并钩子
# （`analysis/pre_merge.py`）都读它，`analysis/tests/test_seed_pin.py` 钉着「不许第二份」。

def effective_seed(explicit: int | None = None,
                   env: Mapping[str, str] | None = None) -> tuple[int, str]:
    """这一跑用哪个 seed，以及它是从哪来的（纯函数）。

    顺序与门那边**同一个口径**（`accept_v0.resolve_seed`）：`--seed` > `$JJS_SEED` >
    钉死的常量。返回 `(seed, 来源)`，来源是 `--seed` / `$JJS_SEED` / `pinned` 之一 ——
    报告里要写清「这一跑是被人钉的，还是按默认值走的」。
    """
    if explicit is not None:
        return int(explicit), "--seed"
    raw = str(((os.environ if env is None else env).get("JJS_SEED") or "")).strip()
    if raw:
        try:
            return int(raw), "$JJS_SEED"
        except ValueError:
            pass
    return int(_accept_v0().DEFAULT_SEED), "pinned"


def seed_fields(plan_obj: Plan, seed: int | None = None,
                env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """`gate.json` 的三个 seed 字段（纯函数，票 03）。

    * `seed`：真正传下去的那个数（不是「命令行写了什么」）；
    * `seed_source`：它从哪来（`--seed` / `$JJS_SEED` / `pinned`）；
    * `seed_applied`：这一跑里有没有步**真的用到**它（今天只有 `accept` 吃掉它；
      `--lane docs` 记着 seed 但标明没用上，免得有人以为文档门也在掷骰子）。
    """
    value, source = effective_seed(seed, env)
    applied = any(step.kind == "accept" for step in plan_obj.steps)
    return {"seed": value, "seed_source": source, "seed_applied": applied}


def doctor_checks(root: Path | None = None, *,
                  env: Mapping[str, str] | None = None,
                  version: tuple[int, int, int] | None = None,
                  available: Sequence[str] | None = None,
                  hooks_path: str | None = None,
                  usable: Callable[[Path], bool] | None = None,
                  resolve: Callable[[], Path | None] | None = None) -> list[Check]:
    """体检五条（票 02 的四件事，依赖拆成「声明」与「能 import」两条）。

    外部世界的东西全部可注入（版本 / 能 import 的包 / hooksPath / 库探测 / 门的库解析），
    所以 `analysis/tests/test_gate_doctor.py` 不必起子进程、也不依赖本机装了什么。
    """
    base = Path(root or ROOT)
    env = os.environ if env is None else env
    got_version = tuple(version or sys.version_info[:3])
    have = tuple(available) if available is not None else importable_modules(DOCTOR_DEPS)
    hooks = hooks_path if hooks_path is not None else _git_hooks_path(base)
    usable = usable or lib_usable
    live_lib = resolve or _live_lib
    checks: list[Check] = []

    # 1 解释器版本：本机 PATH 上是 3.14，仓库 pin 是 3.12（`.python-version`）。
    try:
        pin = (base / ".python-version").read_text(encoding="utf-8").strip()
    except OSError:
        pin = ""
    got = "%d.%d.%d" % got_version[:3]
    if python_version_matches(got, pin):
        checks.append(Check("解释器版本", True, "%s = `.python-version` %s" % (got, pin)))
    else:
        checks.append(Check(
            "解释器版本", False,
            "这个解释器是 %s，`.python-version` 要 %s → 用树内 `.venv\\Scripts\\python.exe`"
            "（`uv sync` 会照 .python-version 建），别用 PATH 上的 python"
            % (got, pin or "（缺 .python-version 文件）")))

    # 2 依赖写进仓库：`uv sync` 只装 pyproject.toml 里写的东西。
    try:
        pyproject = (base / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        pyproject = ""
    declared = declared_dist_names(pyproject)
    absent = tuple(name for name in DOCTOR_DEPS if name not in declared)
    if not absent:
        checks.append(Check("依赖声明", True,
                            "`pyproject.toml` 声明了 %s" % " / ".join(DOCTOR_DEPS)))
    else:
        checks.append(Check(
            "依赖声明", False,
            "`pyproject.toml` 少了 %s → 加进 `[project].dependencies` 再 `uv lock`"
            "（干净 venv 全靠这一行）" % " / ".join(absent)))

    # 3 依赖真的能 import：声明对了但环境没装（或装到别的解释器上）同样跑不动。
    gone = missing_modules(DOCTOR_DEPS, have)
    if not gone:
        checks.append(Check("依赖可 import", True, "%s 都在" % " / ".join(DOCTOR_DEPS)))
    else:
        checks.append(Check(
            "依赖可 import", False,
            "这个解释器 import 不到 %s → 在仓库根跑 `uv sync`（别 pip 装到系统解释器）"
            % " / ".join(gone)))

    # 4 hooksPath：没有 CI，钩子是唯一每次提交都过的门（机器本地配置，新 clone 没有）。
    if hooks_path_matches(hooks, base):
        checks.append(Check("core.hooksPath", True,
                            "%s（钩子解释器走 `.githooks/_python.sh`："
                            "`$JJS_PYTHON` → 树内 `.venv`）" % hooks))
    else:
        checks.append(Check(
            "core.hooksPath", False,
            "现在是 %r，要指向本仓库的 `%s` → `git config core.hooksPath .githooks`"
            "（指到别的仓库的 `.githooks` 也在这里判红：那台机器的提交门跑的是别人那份；"
            "没 CI，这一条不通就等于没有提交门）"
            % (hooks or "（没设置）", (base / ".githooks").resolve())))

    # 5 资源库四跳：`fast` / `pytest` 不需要它，`e2e` / `journey` 与门本体要。
    hops = resource_lib_hops(env, root=base)
    hit = first_usable_lib(hops, usable)
    try:
        live = live_lib()
    except SystemExit:                                       # 真源的「找不到」是 SystemExit
        live = None
    if live is not None:
        detail = "门用的是 %s" % live
        if hit is None or Path(hit[1]) != Path(live):
            detail += "（体检自己的四跳给出 %s —— 两处解析分叉了，改 gate.resource_lib_hops）" % (
                "都没有" if hit is None else hit[1])
        env_names = ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB")
        if not any(env.get(name, "").strip() for name in env_names):
            # 库能找到 ≠ 门里的**子进程**能找到：`--lane e2e` / `journey` / `full` 起的是新进程，
            # `analysis/tests/conftest.py` 那条「从 v1_golden 桥接 `YF_RESOURCE_LIB`」只对 pytest
            # 进程生效。2026-12-01 的 `--lane full` 就是这么红的：体检五条全绿，而 e2e 4 步红
            # （archive.delete / settings.four / theme.daynight / theme.persist）+ 6 skipped。
            checks.append(Check("资源库四跳", False,
                                detail + "；**但 `YF_RESOURCE_LIB` / `JJS_RESOURCE_LIB` 都没设** —— "
                                "`--lane e2e` / `journey` / `full` 起的是子进程，看不到 conftest 的桥接，"
                                "那几步会缺库（`requires_lib` 用例 skip、门本体报 RESOURCE_MISSING）→ "
                                "设 `$env:YF_RESOURCE_LIB=%s`" % live))
            return checks
        checks.append(Check("资源库四跳", True, detail))
    else:
        detail = ("四跳都没有可用的库（%s）→ 设 `$env:YF_RESOURCE_LIB` 指到 resource_lib；"
                  "只跑 `fast` / `pytest` 不需要它"
                  % "；".join("%s=%s" % (label, path) for label, path in hops))
        if hit is not None:
            detail += "；但体检自己的四跳命中了 %s —— 两处解析分叉了（gate.resource_lib_hops）" % (
                hit[1],)
        checks.append(Check("资源库四跳", False, detail))
    return checks


def doctor_exit(checks: Sequence[Check]) -> int:
    """全过 `0`，否则 `2`（环境问题，不是产品红 —— 与门的三态同口径）。"""
    return EXIT_OK if all(item.ok for item in checks) else EXIT_ENV


def _run_doctor_step(step: PlannedStep, *, quiet: bool = False) -> dict[str, Any]:
    """在门自己的进程里体检（不是子进程）：逐条打印，结论进 `gate.json`。"""
    started = time.perf_counter()
    checks = doctor_checks()
    lines: list[str] = []
    for item in checks:
        line = "%s %s：%s" % ("ok" if item.ok else "NO", item.name, item.detail)
        lines.append(line)
        if not quiet:
            print("[doctor] %s %s：%s" % ("✓" if item.ok else "✗", item.name, item.detail),
                  flush=True)
    bad = [item for item in checks if not item.ok]
    code = doctor_exit(checks)
    return {
        "name": step.lane, "kind": step.kind, "ok": code == EXIT_OK, "exit": code,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "passed": len(checks) - len(bad), "failed": 0, "skipped": 0, "errors": 0,
        "retries": None, "instances": None,
        "selector": "doctor（环境体检 %d 条）" % len(checks), "report": None,
        # 体检不通过是**环境**问题（退出 2），不是产品红：failed 留 0，理由走 env_reason。
        "env_reason": None if not bad else "体检 %d 条不通过：%s" % (
            len(bad), "、".join(item.name for item in bad)),
        "output_tail": "\n".join(lines),
    }


# --------------------------------------------------------------------------- 跑

def changed_paths(cwd: Path | None = None) -> list[str]:
    """`git diff --name-only HEAD` + 未跟踪文件（今天 `docs/05` 就是未跟踪的）。

    `cwd` 只为单测服务：真跑时永远是仓库根。
    """
    where = str(cwd or ROOT)
    out: list[str] = []
    for argv in (["diff", "--name-only", "HEAD"], ["ls-files", "--others", "--exclude-standard"]):
        try:
            done = subprocess.run(["git", "-c", "core.quotepath=false"] + argv, cwd=where,
                                  capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=20)
        except Exception:                                        # noqa: BLE001
            continue
        out += [line.strip() for line in done.stdout.splitlines() if line.strip()]
    return sorted(set(out))


def _step_argv(step: PlannedStep) -> tuple[str, ...]:
    if step.kind == "doctor":
        # 体检不是子进程：同一条判据要被 `test_gate_doctor.py` 当纯逻辑调，起进程只为打印
        # 不值。`run()` 认得这个空元组（`_run_doctor_step` 在本进程里查）。
        return ()
    if step.kind == "docs":
        return (PY, CHECKS)
    if step.kind == "accept":
        return (PY, GATE)
    if step.kind == "selfcheck":
        return (PY, GATE, "--selfcheck")
    if step.kind == "seeds":
        # 种子矩阵（票 03）：N 个固定 seed 各开一局，**只走内核路径**（不起 Edge、不做 CDP）。
        # 报告落一份入库的 `seed-matrix.json` —— 车道绿/红的读数在它里面，不在 gate.json 里。
        return (PY, SEED_MATRIX, "--json", SEED_MATRIX_JSON)
    if step.kind == "smoke":
        # 体验冒烟（票 04）：7 个场景各起一次内核。`--skip-missing-lib` 是接线专用的开关
        # —— 缺库时跳过并说明（退 0），人手动跑时不带它，仍能看到逐行 FAIL 的排查起点。
        # `--report` 把结论落一份给 `smoke_readings()` 读（报告不进库，见 SMOKE_REPORT）。
        return (PY, EXP, "--check", "--all", "--skip-missing-lib", "--report", SMOKE_REPORT)
    if step.kind == "scan":
        # 公开面扫描（票 04）：默认输出就是给人读的报告（哪个文件哪一行、什么类别、怎么处理）。
        return (PY, SCAN_PUBLIC)
    if step.kind == "journey":
        return (PY, JOURNEY)
    if step.kind == "tablet_journey":
        # 只跑一条、钉 780：真机那台平板的浏览器标签态就是这个高度（`docs/05` §12.2 `tab`）。
        return (PY, TABLET_JOURNEY, "--mode", "sim", "--only", "drawings_touch",
                "--viewport", "1363x780", "--json", TABLET_780_JSON)
    if step.kind == "ux":
        return (PY, UX_AUDIT, "--canaries", "--report", UX_REPORT)
    if step.kind == "formal":
        return (PY, FORMAL_VERIFY, "--report", FORMAL_REPORT)
    argv: list[str] = [PY, "-m", "pytest"]
    argv += list(step.files) if step.files else [TESTS]
    argv += ["-q", "--tb=short"]
    if step.expr:
        argv += ["-m", step.expr]
    if step.k:
        argv += ["-k", step.k]
    return tuple(argv)


_SCAN_FINDING = re.compile(r"^\s+\[(?P<kind>[^\]]+)\]\s+(?P<id>\S+)\s+(?P<match>.*?)\s*←\s*(?P<fix>.+)$")
_SCAN_COUNT = re.compile(r"扫描文件：(\d+) 个")


def parse_scan_findings(text: str) -> list[dict[str, str]]:
    """`tools_scan_public.py` 的输出 → 一条一条命中（`{id, kind, match, fix}`）。

    只读「未豁免命中」那一段（`  [类别] 路径:行  命中 ← 怎么处理`）：
    豁免那一段是 `  - 绝对路径：129 处` 形状，不该被当成命中 —— 扫到「结论：」就收手。
    退出 1 却一条都解析不出来，是**文案形状变了**，由调用方报成「解析断链」而不是「0 处」。
    """
    inside = False
    found: list[dict[str, str]] = []
    for line in text.splitlines():
        if "未豁免命中：" in line:
            inside = True
            continue
        if line.startswith("[scan] 结论"):
            inside = False
            continue
        if not inside:
            continue
        hit = _SCAN_FINDING.match(line)
        if hit:
            found.append(hit.groupdict())
    return found


def smoke_readings(report: Mapping[str, Any]) -> dict[str, Any]:
    """体验冒烟的报告 → 这一步的读数（`run()` 抄进 `gate.json`）。

    三种结论分开记，不互相冒充：

    * **绿**：`passed` = 起了几个场景（7/7 才是绿）；
    * **红**：`failed_ids` 是 `exp:<场景>`，`failure_details` 里带那句 detail 与单跑复现命令；
    * **跳过**（缺资源库）：`skipped=1` + `skipped_note`，`passed`/`failed` 都是 0 ——
      跳过既不是绿（一个场景都没验）也不是红（不是产品缺陷）。
    """
    if report.get("skipped"):
        return {"passed": 0, "failed": 0, "skipped": 1, "failed_ids": [],
                "failure_details": {}, "scenarios": 0,
                "skipped_note": str(report.get("reason") or "缺资源库（报告没写原因）")}
    rows = list(report.get("rows") or [])
    red = [row for row in rows if not row.get("ok")]
    return {
        "passed": len(rows) - len(red), "failed": len(red), "skipped": 0,
        "failed_ids": ["exp:%s" % row.get("scenario") for row in red],
        "failure_details": {
            "exp:%s" % row.get("scenario"):
                "场景 %s 没起来：%s｜单跑复现：python tools\\exp.py --check %s"
                % (row.get("scenario"), row.get("detail") or "?", row.get("scenario"))
            for row in red},
        "skipped_note": None, "scenarios": len(rows),
    }


def _exec_logged(argv: Sequence[str], *, env: dict[str, str], timeout_s: float,
                 lane: str, log_path: Path, quiet: bool = False) -> tuple[int, str]:
    """运行子进程并把 stdout+stderr 实时写入 `log_path`，长跑每 60s 打一行心跳。"""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    next_beat = started + HEARTBEAT_S
    timed_out = False
    with open(log_path, "wb") as log_fh:
        proc = subprocess.Popen(list(argv), cwd=str(ROOT), stdout=log_fh, stderr=subprocess.STDOUT,
                                env=env)
        while True:
            try:
                code = int(proc.wait(timeout=0.5))
                break
            except subprocess.TimeoutExpired:
                now = time.perf_counter()
                if now - started >= timeout_s:
                    timed_out = True
                    if os.name == "nt":
                        try:
                            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                           timeout=20)
                        except Exception:
                            pass
                    try:
                        proc.kill()
                        proc.wait(timeout=5)
                    except Exception:
                        pass
                    code = EXIT_ENV
                    break
                if not quiet and now >= next_beat:
                    print("[gate]   ... %-10s running %.0fs  log=%s"
                          % (lane, now - started, _rel(log_path)), flush=True)
                    next_beat = now + HEARTBEAT_S
    raw_text = log_path.read_text(encoding="utf-8", errors="replace")
    text = (raw_text + ("\n" if raw_text and not raw_text.endswith("\n") else "")
            + "超时 %d s（卡死兜底）：%s\n" % (timeout_s, list(argv))
            if timed_out else raw_text)
    return code, text


def _run_step(step: PlannedStep, env: dict[str, str]) -> dict[str, Any]:
    # 每条车道自己说清楚是哪条：conftest 的车道守卫读 `JJS_LANE`（docs/05 §4），
    # 传一句人话理由进去它认不出来。
    env = {**env, "JJS_LANE": step.lane}
    argv = list(_step_argv(step))
    selector = step.kind if step.kind != "pytest" else " ".join(argv[3:])

    log_path = LOG_DIR / ("%s-%s.log" % (step.lane, step.kind))
    started = time.perf_counter()
    code, text = _exec_logged(argv, env=env, timeout_s=step.timeout_s,
                              lane=step.lane, log_path=log_path, quiet=_QUIET.get())
    duration = int((time.perf_counter() - started) * 1000)

    result: dict[str, Any] = {
        "name": step.lane, "kind": step.kind, "ok": code == EXIT_OK, "exit": code,
        "duration_ms": duration, "passed": 0, "failed": 0, "skipped": 0, "errors": 0,
        "retries": None, "instances": None, "selector": selector, "report": None,
        "env_reason": None,
    }
    if step.kind == "pytest":
        counts = parse_pytest(text)
        result.update(passed=counts["passed"], failed=counts["failed"],
                      skipped=counts["skipped"], errors=counts["errors"])
        result["failed_ids"] = counts["failed_ids"]
        if "no tests ran" in text:
            # `-k` 命中不到也是 0 条：那是「这次探针没命中」，不是 marker 配错 —— 分开说。
            hint = ("`--k %s` 没命中任何用例（要单跑那条请直接用 pytest）" % step.k
                    if step.k else "marker 或 --ignore 没生效")
            result.update(ok=False, exit=EXIT_ENV,
                          env_reason="选择为空（0 条用例）：" + hint)
    elif step.kind == "selfcheck":
        # `--selfcheck` 返回 0 = 门确实变红了（牙齿有效），返回非 0 才是假门
        if code == EXIT_OK:
            result["ok"] = True
        elif code == EXIT_ENV:
            result.update(env_reason="selfcheck 环境失败")
        result["failed"] = 0 if code == EXIT_OK else 1
    elif step.kind == "seeds":
        # 计数与「红的是哪个 seed」由 `run()` 按矩阵自己的报告填（报告里有逐 seed 一行）；
        # 这里只把两种退出码翻译成红/环境，**不补跑**（矩阵自己也没有重试分支）。
        if code == EXIT_ENV:
            result.update(env_reason="种子矩阵判为环境失败（退出 2）")
        elif code != EXIT_OK:
            result["failed"] = 1
    elif step.kind == "smoke":
        # 冒烟（票 04）：计数只从它自己的报告里来（`smoke_readings`）—— 这里**绝不**读 stdout
        # 里的 pytest 汇总行，也不重跑。跳过的情形由 `run()` 从报告里认出来。
        if code == EXIT_ENV:
            result.update(env_reason="体验冒烟判为环境失败（退出 2）：看输出里的 [冒烟] 行")
        elif code != EXIT_OK:
            result["failed"] = 1
    elif step.kind == "scan":
        # 公开面扫描（票 04）：红要能点名「哪个文件哪一行、命中什么类别、怎么处理」
        # （报告里每行都带 `← 怎么处理`）；绿也要有读数（扫了多少个文件）。
        missing = _SCAN_COUNT.search(text)
        result["selector"] = SCAN_PUBLIC + ("（%s 个文件）" % missing.group(1) if missing else "")
        if code == EXIT_ENV:
            result.update(env_reason="公开面扫描判为环境失败（退出 2）：不是 git 仓库 / git 不可用")
        else:
            findings = parse_scan_findings(text)
            result["passed"] = 0 if code != EXIT_OK else 1
            result["failed"] = 0 if code == EXIT_OK else max(1, len(findings))
            result["failed_ids"] = [item["id"] for item in findings]
            result["failure_details"] = {
                item["id"]: "%s｜%s" % (item["kind"], item["fix"]) for item in findings}
            if code != EXIT_OK and not findings:
                # 退出 1 却一条都没解析出来：那是**文案形状变了**，不是「0 处命中」。
                result["failed_ids"] = ["tools_scan_public.py::未豁免命中"]
                result["failure_details"] = {"tools_scan_public.py::未豁免命中":
                                             "退出 1 但没解析出命中行（输出格式变了？）："
                                             "看 output_tail，别把 0 条当干净"}
    elif step.kind == "ux":
        if code == EXIT_ENV:
            result.update(env_reason="ux 审计判为环境失败（退出 2）")
        elif code != EXIT_OK:
            result["failed"] = 1
        else:
            result["passed"] = 1
    elif step.kind == "formal":
        if code == EXIT_ENV:
            result.update(env_reason="formal 核验判为环境失败（退出 2）")
        elif code != EXIT_OK:
            result["failed"] = 1
        else:
            result["passed"] = 1
    else:
        if code == EXIT_ENV:
            result.update(env_reason="check_docs / accept_v0 判为环境失败")
        elif code != EXIT_OK:
            # docs 红 = 文档与代码对不上；accept 红 = 39 键里有红的。都算产品红
            result["failed"] = 1
    result["output_tail"] = text[-2000:]
    return result


def _rel(path: Path | None) -> str | None:
    """报告里的路径一律相对仓库根（换台机器也读得懂）。"""
    if path is None:
        return None
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def _collect_bundle(run: Path, test_id: str,
                    result: dict[str, Any]) -> Path | None:
    """把这一步的失败接到 conftest 落的现场上，返回那个目录（没有现场就 None）。

    **只有 `ui` 失败才有现场**：`conftest` 在失败那一刻建 `<run>/NN-<slug>/` 并写四件 +
    `step.txt`（没有注册的 App 就什么都不建）。gate 按同一份规则（`bundles.find_case`）找过去，
    补 `pytest.txt`。纯逻辑的失败不落空壳 —— `fail/` 里每一份都得是能读的现场
    （`--lane fast` 那 5 条既有红因此一个目录都不新增）。
    """
    case = bundles.find_case(run, test_id)
    if case is None:
        return None
    try:
        (case / "pytest.txt").write_text(
            (result.get("output_tail") or "") + "\n", encoding="utf-8")
    except OSError as exc:                       # 盘写不动不该拖垮判决
        print("[gate] 诊断包写不进去（%s）：%s" % (case, exc), flush=True)
    return case


def _run_accept_report() -> dict[str, Any] | None:
    """读门刚写的那份报告（只读，不替它做主）。"""
    path = ROOT / "analysis" / "reports" / "accept_v0.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return None


def _run_journey_report(since: float | None = None) -> dict[str, Any] | None:
    """读体验旅程刚写的那份报告（`analysis/reports/journey.json`）。

    `since` 是这一步的开跑时刻：文件比它还老就说明是**上一次**跑留下的，
    宁可返回 None，也不把上一轮的结论当成这一轮的（实测踩过：21:45 的报告被
    21:48 的车道当成自己的结果读走）。
    """
    path = ROOT / "analysis" / "reports" / "journey.json"
    try:
        if since is not None and path.stat().st_mtime + 0.5 < since:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return None


def _run_seed_report(since: float | None = None) -> dict[str, Any] | None:
    """读种子矩阵刚写的那份报告（`analysis/reports/seed-matrix.json`，票 03）。

    `since` 与 `_run_journey_report` 同一个道理：比这一步还老的文件是上一轮留下的，
    把它的红绿当成这一轮的结论，等于替矩阵「重跑一次看看」。
    """
    path = ROOT / SEED_MATRIX_JSON
    try:
        if since is not None and path.stat().st_mtime + 0.5 < since:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return None


def _run_smoke_report(since: float | None = None) -> dict[str, Any] | None:
    """读体验冒烟刚写的那份报告（`cache/.gate/smoke.json`，票 04）。

    `since` 与另外两份同一个道理：比这一步还老的文件是上一轮留下的 —— 上一轮的 7/7
    不许被当成这一轮的结论（`cache/` 是运行期目录，跨跑残留是常态）。
    """
    path = ROOT / SMOKE_REPORT
    try:
        if since is not None and path.stat().st_mtime + 0.5 < since:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return None


def run(plan_obj: Plan, *, json_path: str | Path | None = None, keep: bool = False,
        quiet: bool = False, seed: int | None = None) -> dict[str, Any]:
    """按 plan 跑，写 `gate.json`，返回整份报告（`report["exit"]` 是结论）。"""
    started_at = datetime.now().astimezone()
    git = dict(_accept_v0().git_info())
    env = dict(os.environ)
    env["JJS_LANE"] = ",".join(sorted(plan_obj.selection.lanes))
    # 钉 seed（票 03）：**每一条车道**都把解析后的那个数交给子进程（`accept` / 内核 /
    # 起内核的用例都读它）。以前只在显式 `--seed` 时才塞 —— 于是默认值一路落到
    # `accept_v0` 的 `SystemRandom()`，同一条命令每一跑都是另一局。
    seeds = seed_fields(plan_obj, seed, env)
    env["JJS_SEED"] = str(seeds["seed"])
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if not quiet:
        print("[gate] seed=%d（来源 %s；%s）"
              % (seeds["seed"], seeds["seed_source"],
                 "这一跑里有 accept 步，它就用这个数" if seeds["seed_applied"]
                 else "这一跑没有 accept 步，没有步掷骰子（seeds 车道用自己的那 8 只）"),
              flush=True)

    notes = list(plan_obj.notes)

    lanes: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    artifacts_failed = 0
    created_bundles: list[Path] = []
    clock = time.perf_counter()
    fatal: str | None = None
    for step in plan_obj.steps:
        step_env = dict(env)
        bundle_at = bundles.run_dir(ROOT, step.lane, started_at)
        if step.kind == "pytest":
            # 目录**不预建**：绿的一步一个目录都不许留（conftest 只在失败时 mkdir）
            step_env["JJS_BUNDLE_DIR"] = str(bundle_at)
        if step.kind == "accept":
            # `e2e` 步**永远**写默认那份 `analysis/reports/accept_v0.json`：报告入库与
            # `docs/05` §12.8 都指着它。`JJS_ACCEPT_JSON` 是给「从用例里再起一遍门」用的
            # （票 05：`test_accept_run` 不许和这一步抢同一个文件），不许漏进这条车道。
            step_env.pop(_accept_v0().ENV_REPORT_JSON, None)
        step_wall = time.time()          # 这一步的开跑时刻：读报告时用来分「这一轮的」与「上一轮的」
        token = _QUIET.set(quiet)
        try:
            result = _run_doctor_step(step, quiet=quiet) if step.kind == "doctor" \
                else _run_step(step, step_env)
        finally:
            _QUIET.reset(token)
        if step.kind == "accept":
            report = _run_accept_report()
            result["report"] = "analysis/reports/accept_v0.json"
            if report is not None:
                if not report.get("ok"):
                    result["failed"] = result["failed"] or 1
                if report.get("stale"):
                    result["env_reason"] = "accept_v0 报告 stale（跑的过程中工作树被改写）"
                result["passed"] = len((report.get("coverage") or {}).get("covered") or [])
                result["skipped"] = len((report.get("coverage") or {}).get("missing") or [])
            if result["failed"]:
                # 红了要能复现那一局（票 03）：失败行点名**红的那几个键 + 这一局的 seed**。
                missing = list(((report or {}).get("coverage") or {}).get("missing") or [])
                ids = ["accept_v0::%s" % key for key in (missing or ["?"])][:8]
                why = ("39 键里这一步红｜这一局的 seed=%d｜复现：python analysis\\accept_v0.py"
                       " --seed %d" % (seeds["seed"], seeds["seed"]))
                result["failed_ids"] = ids
                result["failure_details"] = {name: why for name in ids}
        elif step.kind == "journey":
            report = _run_journey_report(step_wall)
            result["report"] = "analysis/reports/journey.json"
            if report is not None:
                summary = report.get("summary") or {}
                if not report.get("ok"):
                    result["failed"] = result["failed"] or 1
                if report.get("stale"):
                    result["env_reason"] = "journey 报告 stale（跑的过程中工作树被改写）"
                result["passed"] = int(summary.get("passed") or 0)
                result["skipped"] = int(summary.get("journeys") or 0) - result["passed"]
                result["high"] = int(summary.get("high") or 0)
        elif step.kind == "seeds":
            # 种子矩阵（票 03）：逐 seed 的读数在它自己的报告里，这里只抄计数与**点名的 seed**
            # —— `failures[]` 里因此有一行 `seed=<N>`，人能照着它 `--seed` 复现那一局。
            matrix = _run_seed_report(step_wall)
            result["report"] = SEED_MATRIX_JSON
            if matrix is None:
                # 子进程跑了却没写出报告：这是环境问题（写盘 / 落点被改），不是产品红。
                result.update(env_reason="种子矩阵没写出报告（%s）" % SEED_MATRIX_JSON)
            else:
                summary = matrix.get("summary") or {}
                result["passed"] = int(summary.get("passed") or 0)
                result["failed"] = int(summary.get("failed") or 0)
                result["skipped"] = 1 if matrix.get("skipped") else 0
                red = [row for row in (matrix.get("cases") or []) if not row.get("ok")]
                result["failed_ids"] = ["seed=%s" % row.get("seed") for row in red]
                result["failure_details"] = {
                    "seed=%s" % row.get("seed"):
                        "%s｜%s" % (row.get("band"), row.get("detail")) for row in red}
                if matrix.get("skipped"):
                    # 缺资源库按票面口径「跳过 + 说明」：不制造假红，但也别装成跑过
                    # （`passed`/`failed` 是 0，`notes` 里写明为什么）。
                    result.update(ok=True, exit=EXIT_OK, env_reason=None,
                                  passed=0, failed=0, skipped=1)
                    notes.append("种子矩阵跳过：%s" % (matrix.get("reason") or "缺资源库"))
        elif step.kind == "smoke":
            # 体验冒烟（票 04）：读数全在它自己的报告里（7 个场景各一行），这里只抄。
            # 与种子矩阵同一个形状，两种「没跑成」分开：
            #   * 缺库 → 跳过（`skipped` + 一句原因，退 0）：不制造假红；
            #   * 报告该在却不在 → 环境（写盘 / 落点被改），不是产品红。
            smoke = _run_smoke_report(step_wall)
            result["report"] = SMOKE_REPORT
            if smoke is None:
                result.update(env_reason="体验冒烟没写出报告（%s）" % SMOKE_REPORT)
            else:
                readings = smoke_readings(smoke)
                result.update(passed=readings["passed"], failed=readings["failed"],
                              skipped=readings["skipped"],
                              failed_ids=readings["failed_ids"],
                              failure_details=readings["failure_details"])
                # 报告在，它就是权威读数：`exp.py` 的退出 2 只是它自己的三态说法
                # （「这台机器起不来内核」），门这一侧看到的是**具体哪几个场景**没起来 ——
                # 那要按红报（票 04 判据：内核起不来 → 快速车道红），不许被环境码吞掉。
                result["env_reason"] = None
                if readings["skipped"]:
                    result.update(ok=True, exit=EXIT_OK, env_reason=None)
                    notes.append("冒烟跳过：%s" % readings["skipped_note"])
        lanes.append(result)
        if result["exit"] > EXIT_RED and result["kind"] == "pytest":
            fatal = "pytest 无法完成（退出码 %d）：%s" % (result["exit"], result["selector"])
        failed_ids = list(result.get("failed_ids") or [])
        details = dict(result.get("failure_details") or {})
        for test_id in failed_ids:
            # 种子矩阵的「失败项」是 seed 而不是用例：它没有浏览器现场，`detail` 就是那句话
            # （`seed=1876｜ge1000｜内核抽到的假名 …≠ 清单 …`）。只有 pytest 才去找现场。
            bundle = None if test_id in details else _collect_bundle(bundle_at, test_id, result)
            if bundle is not None:
                if bundle_at not in created_bundles:
                    created_bundles.append(bundle_at)
                if not list(bundle.glob("shot-*.png")):
                    artifacts_failed += 1        # 截图失败只记账，不判红（docs/05 §6）
            detail = details.get(test_id)
            if detail is None:
                detail = ("见该 bundle 的 step.txt / pytest.txt" if bundle
                          else "没有浏览器现场（纯逻辑失败）：见该车道输出尾")
            failures.append({"lane": result["name"], "test": test_id, "key": None,
                             "status": "fail", "retries": 0,
                             "bundle": _rel(bundle), "detail": detail,
                             # accept 步的失败带上这一局的 seed（票 03）：报告即复现命令。
                             **({"seed": seeds["seed"]} if result["kind"] == "accept" else {})})
        if not quiet:
            print("[gate] %-9s %-7s exit=%d %5.1fs  %s" % (
                result["name"], result["kind"], result["exit"],
                result["duration_ms"] / 1000.0, result["selector"][:90]), flush=True)
            # 红的时候把人话尾巴带出来：`check_docs` 的「修法：改哪个文件」全在这几行里，
            # 钩子只跑 `--lane docs` 时不许把它扣在 gate.json 里（提交的人看不到报告）。
            # 公开面扫描多给几行（票 04）：它的红是一串「文件:行 + 类别 + 怎么处理」，
            # 12 行只够看见半张单子。
            tail = [line for line in (result.get("output_tail") or "").splitlines()
                    if line.strip()]
            if result["exit"] != EXIT_OK:
                for line in tail[-(24 if step.kind == "scan" else 12):]:
                    print("[gate]   | " + line[:160], flush=True)
            elif step.kind in ("seeds", "smoke", "scan", "ux", "formal"):
                # 这三步的读数**就是**它们自己那几行（种子一局一行 / 冒烟一场景一行 /
                # 扫描「多少个文件、多少处未豁免」）：绿的时候也带出来，
                # 否则「绿」只是一句没有分母的话（要读数得另外去翻各自的报告）。
                for line in tail[-10:]:
                    print("[gate]   | " + line[:160], flush=True)

    head_after = _accept_v0().git_info().get("head")
    stale = bool(git.get("head") and head_after and git["head"] != head_after)
    ok, code, label = verdict(lanes, stale=stale, fatal=fatal)
    finished_at = datetime.now().astimezone()
    pruned = [] if keep else bundles.prune(ROOT, bundles.KEEP_DEFAULT)

    report: dict[str, Any] = {
        "version": "1.0",
        "lane": ",".join(sorted(plan_obj.selection.lanes)),
        "ok": ok,
        "exit": code,
        "verdict": label,
        "started_at": started_at.isoformat(timespec="seconds"),
        "finished_at": finished_at.isoformat(timespec="seconds"),
        "duration_ms": int((time.perf_counter() - clock) * 1000),
        "git": {**git, "head_after": head_after},
        "stale": stale,
        # 票 03：这三个字段回答「这一跑是哪一局、那个数从哪来、有没有步真的用到它」。
        # `seed` 记的是**真正传下去的那个**（以前记的是命令行写了什么，缺省时是 null）。
        **seeds,
        "repeat": plan_obj.selection.repeat,
        "timeout_s": max((step.timeout_s for step in plan_obj.steps), default=0),
        "filters": {
            "lane_spec": plan_obj.selection.reason,
            "markers": sorted(plan_obj.selection.markers),
            "files": list(plan_obj.selection.files),
            "keys": list(plan_obj.selection.keys),
            "changed": list(plan_obj.selection.changed),
            "forced": plan_obj.selection.forced,
            "reason": plan_obj.selection.reason,
            "k": plan_obj.selection.k,
        },
        "lanes": lanes,
        "failures": failures,
        "artifacts_failed": artifacts_failed,
        "notes": notes + ([fatal] if fatal else []) +
                 (["keep：诊断包一份不删"] if keep else []) +
                 (["滚动删了 %d 份旧诊断包：%s" % (
                     len(pruned), "、".join(path.name for path in pruned))] if pruned else []),
        "host": {"python": "%d.%d.%d" % sys.version_info[:3],
                 "os": sys.platform, "lane_env": env.get("JJS_LANE")},
    }
    write_report(report, json_path or REPORT_DEFAULT)
    if not quiet:
        if created_bundles and not keep:
            print("[gate] 诊断包 %d 份，滚动留 %d 份（--keep 可全留）"
                  % (len(created_bundles), bundles.KEEP_DEFAULT), flush=True)
        print(tail_line(report), flush=True)
    return report


# --------------------------------------------------------------------------- 判（纯函数）

_SUMMARY = re.compile(r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed)")


def parse_pytest(text: str) -> dict[str, Any]:
    """从 pytest 输出里取计数与失败用例 id。取**最后一行**含 ` in ` 的汇总行。"""
    passed = failed = skipped = errors = 0
    for line in text.splitlines():
        if " in " not in line:
            continue
        hits = _SUMMARY.findall(line)
        if not hits:
            continue
        passed = failed = skipped = errors = 0
        for number, kind in hits:
            if kind == "passed":
                passed = int(number)
            elif kind == "failed":
                failed = int(number)
            elif kind == "skipped":
                skipped = int(number)
            else:
                errors = int(number)
    failed_ids = [line.split(" ", 1)[1].strip().split(" - ", 1)[0].strip()
                  for line in text.splitlines()
                  if line.startswith("FAILED ") and " " in line]
    return {"passed": passed, "failed": failed, "skipped": skipped,
            "errors": errors, "failed_ids": failed_ids}


def verdict(lanes: Sequence[dict[str, Any]], *, stale: bool = False,
            fatal: str | None = None) -> tuple[bool, int, str]:
    """退出码只由这里推一次。`red` 优先于 `env`（确定的事实先报）。"""
    if fatal:
        return False, EXIT_ENV, "crash"
    red = any((lane.get("failed") or 0) > 0 or (lane.get("errors") or 0) > 0
              for lane in lanes)
    if red:
        return False, EXIT_RED, "red"
    if stale:
        return False, EXIT_ENV, "stale"
    if any(lane.get("env_reason") for lane in lanes):
        return False, EXIT_ENV, "env"
    return True, EXIT_OK, "green"


def write_report(report: dict[str, Any], path: str | Path) -> None:
    write_json_atomic(path, report)


def tail_line(report: dict[str, Any]) -> str:
    passed = sum(int(lane.get("passed") or 0) for lane in report.get("lanes", []))
    failed = sum(int(lane.get("failed") or 0) for lane in report.get("lanes", []))
    skipped = sum(int(lane.get("skipped") or 0) for lane in report.get("lanes", []))
    git = report.get("git") or {}
    # `seed=` 在这一行上（票 03）：红了以后最先要回答的问题就是「哪一局」，
    # 而这一行是钩子、人、`git log` 唯一都会读到的那一行。
    seed = report.get("seed")
    seed_bit = "" if seed is None else " seed=%d" % int(seed)
    return ("[gate] lane=%s verdict=%s ok=%d exit=%d %d passed %d failed %d skipped "
            "%.1fs%s HEAD=%s dirty=%s%s") % (
        report.get("lane"), report.get("verdict"), 1 if report.get("ok") else 0,
        int(report.get("exit", 2)), passed, failed, skipped,
        int(report.get("duration_ms", 0)) / 1000.0, seed_bit,
        git.get("head"), git.get("dirty"),
        "  [stale]" if report.get("stale") else "")


# --------------------------------------------------------------------------- 入口

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gate", description="车道入口：选 → 跑 → 判 → 写 analysis/reports/gate.json")
    parser.add_argument("--lane", default=None,
                        help="docs / fast / pytest / ui / e2e / seeds / teeth / journey / full /"
                             " soak / doctor / ux / formal，逗号并列")
    parser.add_argument("--changed", action="store_true", help="按 git diff 选车道（docs/05 §7）")
    parser.add_argument("--key", action="append", default=[],
                        help="按 docs/03 §14 的覆盖键选用例（2c 未落地，现在会拒绝）")
    parser.add_argument("--repeat", type=int, default=3, help="soak 连跑次数")
    parser.add_argument("--k", default="", help="pytest -k 表达式（造一次失败只要几秒）")
    parser.add_argument("--seed", type=int, default=None,
                        help="透传 JJS_SEED（缺省 = $JJS_SEED，再缺省 = 门钉死的那个数）")
    parser.add_argument("--json", default=str(REPORT_DEFAULT), help="报告落点")
    parser.add_argument("--keep", action="store_true", help="保留全部诊断包（第 3 步）")
    parser.add_argument("--timeout", type=int, default=600, help="单步卡死兜底秒数")
    parser.add_argument("--quiet", action="store_true", help="只打尾行判决")
    args = parser.parse_args(argv)

    if args.key:
        print("[gate] 退出 2：--key 还没落地（设计 2c：conftest 的 --jjs-key + 39 键打标）。\n"
              "        先做第 1 步 marker 化，再按 docs/05 §9 给用例打 key；现在跑全量没有意义。")
        return EXIT_ENV

    try:
        if args.changed:
            selection = selection_from_changed(changed_paths(), lane_spec=args.lane,
                                               keys=args.key, repeat=args.repeat)
        else:
            selection = selection_of(args.lane, keys=args.key, repeat=args.repeat)
    except ValueError as exc:
        print("[gate] 用法错误：%s" % exc)
        return EXIT_ENV
    if args.k:
        selection = dataclasses.replace(selection, k=args.k.strip())

    plan_obj = plan(selection, timeout_s=args.timeout)
    if not plan_obj.steps:
        print("[gate] 退出 2：选择为空（--lane 与 --changed 没有交集）。")
        return EXIT_ENV

    # 库在施工 → 退 2、**一条用例都不跑**（票 01）：施工期跑出来的红是环境的产物，
    # 而它长得跟产品缺陷一模一样（2026-12-01 那次 338 s 就白在这里）。
    # 判定只有一处（`build_marker.ensure_idle`），`accept_v0` 用的是同一个函数。
    # 豁免只给「整条选择只有体检」：`doctor` 是「环境不合格」的出口，施工期更需要它，挡了人就没法自查。
    only_doctor = bool(plan_obj.steps) and all(step.kind == "doctor" for step in plan_obj.steps)
    if not only_doctor and not build_marker.ensure_idle("gate", _marker_lib()):
        return EXIT_ENV

    report = run(plan_obj, json_path=args.json, keep=args.keep,
                 quiet=args.quiet, seed=args.seed)
    return int(report["exit"])


if __name__ == "__main__":
    raise SystemExit(main())

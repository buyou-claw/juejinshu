# -*- coding: utf-8 -*-
r"""`analysis/seed_matrix.py` —— 种子矩阵：N 个**固定 seed** 各开一局，只看内核（票 03）。

```powershell
python analysis\seed_matrix.py                       # 跑整张矩阵，报告落 analysis/reports/seed-matrix.json
python analysis\seed_matrix.py --list                # 只打印这张表（不起内核）
python analysis\seed_matrix.py --only 1876,317       # 只跑这几只 seed（排障用）
python tools\... 不进来：本模块只用 stdlib + juejinshu（不依赖 tools/）
```

## 为什么有这条车道

门钉住了一个 seed（`accept_v0.DEFAULT_SEED`）之后，「哪一局」就固定了 —— 代价是**别的局
没人跑了**。1.0.0 期间随机 seed 抓到过两个真缺陷（历史 ST 档位套错年、取 3 位传输副本），
那正是「多跑几局」的价值。所以随机不是取消，是**挪到这里**：一张固定的清单，N 个固定 seed，
覆盖票面点名的几档局面，跑在收口那一趟。

**只走内核路径**：起 `python -m juejinshu serve` → `/api/snapshot` → `train.start` →
读回 `session`。不起 Edge、不做 CDP —— 一局 0.7 s 量级，整张表几十秒（`tools/exp.py --check`
那 4 s 的七个场景是同一个起法，但这里是 `analysis/` 自己的实现，不依赖 `tools/`）。

## 判据（`docs/05` §3.1）

* 一只 seed 一行：**内核抽到的假名与窗口根数必须就是清单里那一行**。不一致就红 ——
  这正是「`JJS_SEED` 被塞进 env、门却不读」那个旧缺陷的形状（每跑一局都不同）。
* 「库变了」与「内核不听 seed」分开说：前者是域层自己重算的抽签也变了（重落基线），
  后者是内核没读到 `JJS_SEED`。
* **任一种子红就是真红，不许「重跑一次看看」**：一个 seed 只跑一次，模块里没有重试分支
  （`analysis/tests/test_seed_matrix.py::test_each_seed_is_run_exactly_once_even_when_one_is_red`
  用调用次数钉着）。红了就照着那一行的 `seed` 单跑 `--only`，那是**诊断**，不是重跑取绿。
* **缺资源库 → 跳过 + 说明**（票面 §4 口径）：报告里 `skipped: true`、退出码 0，
  `cases` 留空 —— 不制造假红，但也别把「跳过」读成「跑过且绿」。

## 清单为什么写死

「哪只票落在哪个价位档、哪几只窗口里跨除权」是从资源库算出来的**一次**结论，算完就写进
`CASES`（本文件）。运行时**不重算全库、不用现算的名单判自己**：域层会重算一遍用来对比
（对不上就是「库变了」，点名 seed），但**判据里的期望值只有这一份**。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8")          # AGENTS T1：控制台是 GBK

from juejinshu.data.resource import ResourceLibrary          # noqa: E402
from juejinshu.domain import blind                           # noqa: E402

EXIT_OK, EXIT_RED, EXIT_ENV = 0, 1, 2
REPORT_DEFAULT = ROOT / "analysis" / "reports" / "seed-matrix.json"

#: 起一次内核的卡死兜底（不是性能判据：一局 0.7 s 量级，30 s 只用来区分「慢」和「卡死」）。
KERNEL_TIMEOUT_S = 30.0
#: 一次 HTTP 往返的兜底（`/api/snapshot` 有几十 KB，本机实测 5–20 ms）。
HTTP_TIMEOUT_S = 20.0
#: 等 `data.ready` 的上限（探测后台线程扫一遍库的时间，`tools/exp.py` 也是这个量级）。
PROBE_TIMEOUT_S = 30.0

#: 票面点名的四档价位（`<1` / `1–10` / `100–1000` / `1000+`）。`b10_100` 不在票面那四档里，
#: 但端到端门钉的那一局正好落在这里，所以它也在表里（多一档不是缺口）。
BANDS = ("lt1", "b1_10", "b100_1000", "ge1000")
#: 票面点名的两档窗口：浅（60 个交易日）/ 长（313 个交易日，产品默认跨度）。
WINDOWS = ("shallow", "long")
#: 窗口档 → 交易日跨度（`docs/04` §3 的 `span_days`；313 是 `Settings` 的默认值）。
SPANS = {"shallow": 60, "long": 313}

#: 判据原文进报告（红了以后读报告的人第一眼要看到「这不是重试能解决的」）。
POLICY = ("任一种子红就是真红，不许「重跑一次看看」：每个 seed 只跑一次，"
          "本模块没有重试分支；红了照那一行的 seed 单跑 --only 是诊断，不是重跑取绿。")


@dataclass(frozen=True)
class SeedCase:
    """矩阵里的一行：一只 seed + 它**应该**抽到的那个局面（固定清单）。"""

    seed: int
    band: str                 # 票面价位档（`BANDS` 之一，或 `b10_100`）
    window: str               # `shallow` / `long`（`WINDOWS`）
    span_days: int            # 窗口跨度（交易日）= `train.start` 的 `span_days`
    symbol: str               # 域层该抽到的票（真代码；不进快照，只进报告）
    label: str                # 内核该报的假名（`session.symbol_label`）
    window_days: int          # 窗口根数 = `session.total`
    exrights: int             # 窗口里跨了几次除权（0 = 没跨）
    note: str = ""

    def as_expect(self) -> dict[str, Any]:
        return {"symbol": self.symbol, "label": self.label,
                "window_days": self.window_days, "span_days": self.span_days,
                "exrights": self.exrights, "note": self.note}


#: **这张表就是判据**（见模块头「清单为什么写死」）。四档价位、浅/长两档窗口、
#: 五只窗口内跨除权的票（其中 `1876` 是 1000 元以上的那只）。8 只 seed ≈ 6 s 内核。
#: 第一行是**端到端门钉的那一只**：`e2e` 那一局开不起来的话，矩阵先红在这里，
#: 不用等 80–110 s 的浏览器门（`accept_v0.DEFAULT_SEED` 与它是同一个数）。
CASES: tuple[SeedCase, ...] = (
    SeedCase(20261205, "b10_100", "long", 313, "sh603777", "GP84055473", 313, 0,
             note="e2e 门钉的那一只（accept_v0.DEFAULT_SEED）"),
    SeedCase(248, "lt1", "shallow", 60, "sh600261", "GP46275504", 60, 0,
             note="<1 元的票（0.48 元）"),
    SeedCase(317, "lt1", "long", 313, "sz300237", "GP97823082", 313, 2,
             note="<1 元 + 窗口内跨两次除权"),
    SeedCase(6, "b1_10", "shallow", 60, "sz000026", "GP49255033", 60, 1,
             note="1–10 元 + 浅窗口 + 跨除权"),
    SeedCase(7, "b1_10", "long", 313, "sz002247", "GP59479338", 313, 1,
             note="1–10 元 + 长窗口 + 跨除权"),
    SeedCase(55, "b100_1000", "long", 313, "sh688202", "GP51039798", 313, 1,
             note="100–1000 元（科创板）+ 跨除权"),
    SeedCase(212, "b100_1000", "shallow", 60, "sz000596", "GP04444245", 60, 0,
             note="100–1000 元 + 浅窗口"),
    SeedCase(1876, "ge1000", "long", 313, "sh600519", "GP31801846", 313, 2,
             note="1000 元以上 + 窗口内跨两次除权"),
)


# --------------------------------------------------------------------------- 纯逻辑：覆盖与判定

def coverage_gaps(cases: Sequence[SeedCase]) -> tuple[str, ...]:
    """这张表自己有没有把票面点名的那几档排进去（缺一档就红，别等内核跑完才发现）。"""
    gaps: list[str] = []
    bands = {case.band for case in cases}
    for band in BANDS:
        if band not in bands:
            gaps.append("价位档 %s（%s）" % (band, _band_hint(band)))
    windows = {case.window for case in cases}
    for window in WINDOWS:
        if window not in windows:
            gaps.append("窗口 %s（%d 个交易日）" % (window, SPANS[window]))
    if not any(case.exrights for case in cases):
        gaps.append("除权票（窗口内跨除权的一只都没有）")
    if len({case.seed for case in cases}) != len(cases):
        gaps.append("同一只 seed 在表里出现两次（「N 个 seed」就是假的）")
    return tuple(gaps)


def _band_hint(band: str) -> str:
    return {"lt1": "<1 元", "b1_10": "1–10 元", "b100_1000": "100–1000 元",
            "ge1000": "1000 元以上"}.get(band, band)


def kernel_view(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """内核那一侧的读数（只取这几项：快照不给真代码，双盲靠假名认局）。

    `phase` 是快照的**顶层**字段（`session` 分区里没有它），其余三项在 `session` 里。
    """
    session = snapshot.get("session") or {}
    return {"label": session.get("symbol_label"), "total": int(session.get("total") or 0),
            "span_days": int(session.get("span_days") or 0),
            "phase": snapshot.get("phase"), "index": int(session.get("index") or 0)}


def judge(case: SeedCase, *, kernel: Mapping[str, Any] | None = None,
          domain: Mapping[str, Any] | None = None, error: str = "") -> tuple[bool, str]:
    """一只 seed 的判决（纯函数）：`(绿?, 一句话)`。**每一条都点名 seed。**

    `domain` 是域层用同一只 seed 重算出来的抽签（票、假名、窗口根数、价位档、除权次数），
    `kernel` 是内核快照里的读数。两者与 `case`（固定清单）比：

    * 域层对不上清单 → **库/池变了**（重落基线），不是产品缺陷；
    * 内核对不上清单但域层对得上 → **内核没听 `JJS_SEED`**（网关没传 / 内核没读）；
    * 价位档对不上 → 这一档没人覆盖了（矩阵的覆盖缺口，票面判据 2）。
    """
    head = "seed=%d" % case.seed
    if error:
        return False, "%s 没跑起来：%s" % (head, error)

    if domain is not None:
        drift = (domain.get("symbol") != case.symbol
                 or domain.get("label") != case.label
                 or int(domain.get("window_days") or 0) != case.window_days)
        if drift:
            return False, (
                "%s 库/池变了：域层现在抽到 %s（假名 %s、窗口 %s 根），固定清单是 %s"
                "（%s、%d 根）—— 换库 / 重建池之后要重落基线（重新算一遍 CASES），"
                "不是重跑" % (head, domain.get("symbol"), domain.get("label"),
                              domain.get("window_days"), case.symbol, case.label,
                              case.window_days))
        if domain.get("band") != case.band:
            return False, (
                "%s 价位档不对：清单说这一行该是 %s，抽到的 %s（%s 元）落在 %s "
                "—— 这一档没人覆盖了" % (head, case.band, domain.get("symbol"),
                                    domain.get("price"), domain.get("band")))
        if int(domain.get("exrights") or 0) != case.exrights:
            return False, (
                "%s 除权覆盖不对：清单说窗口里跨 %d 次除权，域层数到 %s 次（%s）"
                % (head, case.exrights, domain.get("exrights"), domain.get("symbol")))

    if kernel is None:
        return False, "%s 没跑起来：内核没有回快照" % head
    if kernel.get("label") != case.label:
        return False, (
            "%s 内核抽到的不是这一局：内核假名 %s，清单 %s —— JJS_SEED 没被尊重"
            "（`gate.run` 塞进子进程 env 的那个数没人读？还是 `Session.open` 没拿到 seed？）"
            % (head, kernel.get("label"), case.label))
    if int(kernel.get("total") or 0) != case.window_days:
        return False, ("%s 窗口根数不对：内核 %s 根，清单 %d 根（跨度 %d 个交易日）"
                       % (head, kernel.get("total"), case.window_days, case.span_days))
    if int(kernel.get("span_days") or 0) != case.span_days:
        return False, ("%s 跨度不对：内核报 span_days=%s，这一行要 %d"
                       % (head, kernel.get("span_days"), case.span_days))
    if kernel.get("phase") != "training":
        return False, ("%s 开局后 phase=%s（该是 training）：这一局没开起来"
                       % (head, kernel.get("phase")))
    price = None if domain is None else domain.get("price")
    return True, ("%s 钉住了：%s｜%s｜%s %d 根｜%s 元｜窗口内跨除权 %d 次"
                  % (head, case.label, case.band, case.window, case.window_days,
                     "?" if price is None else price, case.exrights))


# --------------------------------------------------------------------------- 资源库与内核

def resolve_library(explicit: str | Path | None = None) -> tuple[Path | None, str]:
    """这次用哪份资源库：`--lib` > 四跳（与门同一张表）> `None`。

    四跳不另写一份：`analysis/gate.py` 的 `resource_lib_hops()` / `lib_usable()` 就是
    `--lane doctor` 第 5 条用的那一份（`accept_v0.resolve_resource_lib` 是它的真源，
    两处分叉时体检会直接说出来）。
    """
    from analysis import gate as gate_mod                     # noqa: PLC0415 — 只为 hop 表

    if explicit is not None and str(explicit).strip():
        path = Path(str(explicit)).expanduser()
        if gate_mod.lib_usable(path):
            return path, "--lib"
        return None, "--lib（%s 不可用）" % path
    hit = gate_mod.first_usable_lib(gate_mod.resource_lib_hops())
    if hit is None:
        return None, "四跳都没找到资源库（%s）" % "、".join(
            label for label, _path in gate_mod.resource_lib_hops())
    return Path(hit[1]), hit[0]


class KernelDown(RuntimeError):
    """内核没起来 / 没回快照（环境问题，不是产品红；`run_case` 把它变成 `error` 字段）。"""


def _kernel_env(root: Path, ready: Path, lib: Path, seed: int) -> dict[str, str]:
    env = dict(os.environ)
    # 我们自己决定这几项：`JJS_SEED` 是这一行的 seed，库是传进来的那份，
    # 数据根每次新建（上一局的设置/存档不跟过来，`test_kernel_*` 同一个做法）。
    env.pop("JJS_SEED", None)
    env.pop("JJS_DATA_ROOT", None)
    env.pop("JJS_PACK", None)          # 矩阵问的是资源库，不是某个数据包
    env["JJS_ROOT"] = str(root)
    env["JJS_PORT"] = "0"
    env["JJS_READY_FILE"] = str(ready)
    env["JJS_RESOURCE_LIB"] = str(lib)
    env["JJS_SEED"] = str(seed)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("PYTHONUTF8", "1")
    return env


def _http_json(base: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if payload is None:
        request = urllib.request.Request(base + path, method="GET")
    else:
        request = urllib.request.Request(
            base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_data_ready(base: str, timeout: float = PROBE_TIMEOUT_S) -> dict[str, Any]:
    """等后台探测把 `data.ready` 走开（`docs/03` §7 的 ResourceProbe）。

    没有这一步时 `train.start` 会撞 `RESOURCE_MISSING`：内核刚起来那一下数据还没扫完，
    那不是产品缺陷，等它一拍就行（`tools/exp.py` 的 `wait_data_ready` 是同一个道理）。
    """
    deadline = time.time() + timeout
    snap = _http_json(base, "/api/snapshot")
    data = snap.get("data") or {}
    while time.time() < deadline and not data.get("ready") \
            and str(data.get("state") or "") == "probing":
        time.sleep(0.05)
        snap = _http_json(base, "/api/snapshot")
        data = snap.get("data") or {}
    return snap


def open_kernel_session(*, seed: int, span_days: int, lib: str | Path,
                        timeout_s: float = KERNEL_TIMEOUT_S,
                        keep: bool = False,
                        log_path: Path | None = None) -> dict[str, Any]:
    """起一个内核、开一局、把 `session` 快照读回来（这把 seed 就是这么被验的）。

    返回 `{"session": …, "snapshot": …, "ms": int, "port": int}`。
    内核起不来 / 没回快照 → :class:`KernelDown`（**不是**产品红：`run_case` 记成 `error`）。
    """
    lib = Path(lib)
    root = Path(tempfile.mkdtemp(prefix="jjs-seed-"))
    ready = root / "ready.json"
    started = time.perf_counter()
    proc: subprocess.Popen[bytes] | None = None
    log_handle = None
    try:
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_handle = log_path.open("wb")
            stdout = log_handle
        else:
            stdout = subprocess.DEVNULL
        proc = subprocess.Popen(
            [sys.executable, "-m", "juejinshu", "serve", "--port", "0"],
            cwd=str(ROOT), env=_kernel_env(root, ready, lib, seed),
            stdout=stdout, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        port = _wait_port(proc, ready, timeout_s)
        base = "http://127.0.0.1:%d" % port
        wait_data_ready(base, timeout_s)
        answer = _http_json(base, "/api/command",
                            {"cmd": "train.start", "args": {"span_days": int(span_days)}})
        if not answer.get("ok"):
            error = answer.get("error") or {}
            raise KernelDown("train.start 被拒：%s %s" % (
                error.get("code") or "?", error.get("text") or error))
        snapshot = answer.get("snapshot") or {}
        session = snapshot.get("session") or {}
        return {"session": session, "snapshot": snapshot,
                "ms": int((time.perf_counter() - started) * 1000), "port": port}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise KernelDown("HTTP/读文件失败：%s" % exc) from None
    finally:
        _stop(proc)
        if log_handle is not None:
            try:
                log_handle.close()
            except OSError:
                pass
        if keep:
            # 现场留着就要说得出在哪：红了要翻的是 `<根>/logs/kernel.out.log`。
            print("[seeds] seed=%d 的临时根保留：%s" % (seed, root), flush=True)
        else:
            _rmtree(root)


def _wait_port(proc: "subprocess.Popen[bytes]", ready: Path, timeout_s: float) -> int:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            payload = json.loads(ready.read_text(encoding="utf-8"))
            port = int(payload["port"])
            if port > 0:
                return port
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if proc.poll() is not None:
            raise KernelDown("内核启动即退出（exit=%s）" % proc.returncode)
        time.sleep(0.05)
    raise KernelDown("内核 %.0fs 内没起来（没等到 ready 文件）" % timeout_s)


def _stop(proc: "subprocess.Popen[bytes] | None") -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _rmtree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


# --------------------------------------------------------------------------- 域层的那一局

def domain_pick(case: SeedCase, resource: Any) -> dict[str, Any]:
    """域层用同一只 seed 重算一遍那一局（票、假名、窗口、价位、窗口内除权次数）。

    为什么要有这一半：快照是**双盲**的（不给真代码），所以「这一档价位到底覆盖没有」
    「库是不是换了」只能在这里问。判据里的**期望值**仍然来自 `CASES`，这里只是对照。
    """
    pick = blind.pick(resource, case.span_days, random.Random(case.seed))
    bars = list(resource.daily_bars(pick.symbol))
    first = bars[pick.start_index].date if bars else 0
    last = bars[pick.stop_index].date if bars else 0
    price = float(bars[pick.start_index].close) if bars else 0.0
    table = resource.factors()
    row = None if table is None else table.rows.get(pick.symbol)
    events = 0 if row is None else sum(1 for date, _factor in row.points
                                       if first < date <= last)
    return {"symbol": pick.symbol, "label": pick.label,
            "window_days": pick.stop_index - pick.start_index + 1,
            "start": int(first), "stop": int(last), "price": round(price, 2),
            "band": band_of(price), "exrights": events,
            "stock_bars": int(pick.total)}


def band_of(price: float) -> str:
    """价位档（与 `CASES` 里那一列同一套切法）。"""
    if price < 1:
        return "lt1"
    if price < 10:
        return "b1_10"
    if price < 100:
        return "b10_100"
    if price < 1000:
        return "b100_1000"
    return "ge1000"


def run_case(case: SeedCase, *, lib: str | Path | None = None, resource: Any = None,
             keep: bool = False, log_dir: Path | None = None) -> dict[str, Any]:
    """跑一只 seed：内核一局 + 域层对照。**失败不抛**（判决由 :func:`judge` 做）。"""
    started = time.perf_counter()
    domain: dict[str, Any] | None = None
    try:
        if lib is None:
            raise KernelDown("没有资源库路径，开不了局")
        resource = resource if resource is not None else ResourceLibrary(Path(lib))
        # 域层重算必须在「内核那侧同一个数据根」的条件下做（见 `_same_data_root_as_kernel`）。
        with _same_data_root_as_kernel():
            domain = domain_pick(case, resource)
        log_path = None if log_dir is None else Path(log_dir) / ("seed-%d.log" % case.seed)
        opened = open_kernel_session(seed=case.seed, span_days=case.span_days,
                                     lib=lib, keep=keep, log_path=log_path)
        return {"kernel": kernel_view(opened["snapshot"]), "session": opened["session"],
                "domain": domain, "ms": int((time.perf_counter() - started) * 1000)}
    except Exception as exc:                                  # noqa: BLE001 — 判决在 judge
        return {"error": "%s: %s" % (type(exc).__name__, exc),
                "domain": domain, "ms": int((time.perf_counter() - started) * 1000)}


class _same_data_root_as_kernel:
    """域层重算时把 `JJS_ROOT` 指到一个空目录 —— **与内核子进程看到的同一条件**。

    `blind.pick` → `pool.active_codes` 会在 `JJS_POOL=smoke` 时读 `<数据根>/smoke.json`。
    内核那侧的数据根是这一局新建的空目录（没有 `smoke.json` → 退回全量池），而本进程
    的数据根可能是仓库的 `cache/`（那儿恰好有 `smoke.json`）—— 两边就会抽到不同的池子。
    这里把本进程的数据根也挪空，两边的抽签条件才是同一个。
    """

    def __enter__(self) -> Path:
        self._saved = {name: os.environ.get(name) for name in ("JJS_ROOT", "JJS_DATA_ROOT")}
        self._root = Path(tempfile.mkdtemp(prefix="jjs-seed-domain-"))
        os.environ.pop("JJS_DATA_ROOT", None)
        os.environ["JJS_ROOT"] = str(self._root)
        return self._root

    def __exit__(self, *_exc: object) -> None:
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        _rmtree(self._root)


# --------------------------------------------------------------------------- 跑整个矩阵

def _git_info() -> dict[str, Any]:
    """报告里的「这份绿是哪份代码的绿」（只读；不依赖 `tools/`）。"""
    out: dict[str, Any] = {"branch": None, "head": None, "dirty": None}
    try:
        for key, argv in (("branch", ["rev-parse", "--abbrev-ref", "HEAD"]),
                          ("head", ["rev-parse", "--short", "HEAD"]),
                          ("dirty", ["status", "--porcelain"])):
            done = subprocess.run(["git", *argv], cwd=str(ROOT), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=20)
            text = (done.stdout or "").strip()
            out[key] = str(len(text.splitlines())) if key == "dirty" else (text or None)
    except Exception:                                         # noqa: BLE001 — 报告不许因它崩
        pass
    return out


def run_cases(cases: Sequence[SeedCase], *,
              runner: Callable[..., dict[str, Any]] | None = None,
              lib: str | Path | None = None, keep: bool = False,
              log_dir: Path | None = None, quiet: bool = False) -> dict[str, Any]:
    """跑一整张矩阵，返回报告（**不写盘**）。每个 seed 只调用一次，没有重试分支。"""
    started_at = datetime.now().astimezone()
    clock = time.perf_counter()
    runner = runner or run_case
    resource = None
    if runner is run_case and lib is not None:
        resource = ResourceLibrary(Path(lib))          # 一份资源库对象给整张表复用

    notes: list[str] = []
    gaps = coverage_gaps(cases)
    if gaps:
        notes.append("固定清单自己就不覆盖票面那几档：%s" % "；".join(gaps))

    rows: list[dict[str, Any]] = []
    for case in cases:
        outcome = runner(case, lib=lib, resource=resource, keep=keep, log_dir=log_dir)
        ok, detail = judge(case, kernel=outcome.get("kernel"), domain=outcome.get("domain"),
                           error=str(outcome.get("error") or ""))
        row = {"seed": case.seed, "band": case.band, "window": case.window,
               "span_days": case.span_days, "expect": case.as_expect(),
               "kernel": outcome.get("kernel"), "domain": outcome.get("domain"),
               "ok": ok, "detail": detail, "ms": int(outcome.get("ms") or 0)}
        rows.append(row)
        if not quiet:
            mark = "✓" if ok else "✗"
            print("[seeds] %-9s %-9s %-7s %3d 根  %s  %s %5.2fs  %s" % (
                "seed=%d" % case.seed, case.band, case.window, case.window_days,
                case.symbol, mark, row["ms"] / 1000.0, detail), flush=True)

    passed = sum(1 for row in rows if row["ok"])
    failed = len(rows) - passed
    kernel_up = any(row["kernel"] is not None for row in rows)
    summary = {"seeds": len(rows), "passed": passed, "failed": failed,
               "bands": sorted({row["band"] for row in rows}),
               "windows": sorted({row["window"] for row in rows}),
               "exrights": sum(1 for case in cases if case.exrights),
               "runtime_s": round(time.perf_counter() - clock, 1)}
    if gaps:
        ok_all, verdict, code = False, "red", EXIT_RED
    elif failed and not kernel_up:
        # 一只内核都没起来：环境（python 坏了 / 库读不动），不是产品红。
        ok_all, verdict, code = False, "env", EXIT_ENV
        notes.append("全部 seed 都没能起内核：按环境不合格处理（退 2），不是产品红")
    elif failed:
        ok_all, verdict, code = False, "red", EXIT_RED
    else:
        ok_all, verdict, code = True, "green", EXIT_OK

    report = {
        "version": "1.0", "lane": "seeds", "ok": ok_all, "exit": code, "verdict": verdict,
        "policy": POLICY,
        "started_at": started_at.isoformat(timespec="seconds"),
        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "duration_ms": int((time.perf_counter() - clock) * 1000),
        "git": _git_info(), "cases": rows, "summary": summary,
        "skipped": False, "reason": None, "notes": notes,
    }
    if not quiet:
        print("[seeds] %d/%d 绿（%d 个 seed、%d 档价位、含除权 %d 只、浅窗口 %d / 长窗口 %d）｜%.1fs"
              % (passed, len(rows), len(rows), len(summary["bands"]), summary["exrights"],
                 sum(1 for case in cases if case.window == "shallow"),
                 sum(1 for case in cases if case.window == "long"), summary["runtime_s"]),
              flush=True)
        for note in notes:
            print("[seeds] 注意：%s" % note, flush=True)
    return report


def _empty_report(reason: str, *, verdict: str, code: int) -> dict[str, Any]:
    """没有跑成任何一局的报告（缺库跳过 / `--lib` 指错）。

    `cases` 留空是判据的一部分：半份 cases 会被读成「跑过且绿」。
    """
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    return {
        "version": "1.0", "lane": "seeds", "ok": code == EXIT_OK, "exit": code,
        "verdict": verdict, "policy": POLICY, "started_at": now, "finished_at": now,
        "duration_ms": 0, "git": _git_info(), "cases": [],
        "summary": {"seeds": 0, "passed": 0, "failed": 0, "bands": [], "windows": [],
                    "exrights": 0, "runtime_s": 0.0},
        "skipped": verdict == "skipped", "reason": reason, "notes": [reason],
    }


def run(cases: Sequence[SeedCase] = CASES, *, lib: str | Path | None = None,
        json_path: str | Path | None = REPORT_DEFAULT, quiet: bool = False,
        keep: bool = False) -> dict[str, Any]:
    """整条车道：找库 → 跑矩阵 → 写报告。

    两件「没跑成」不是一回事，出口也不同：

    * **四跳都找不到库**（机器上就没有）→ 跳过：`skipped: true`、退 0、`cases` 空、说清原因。
      不制造假红 —— 缺库不是产品缺陷；
    * **显式 `--lib` 指的库不可用**（人打错了路径 / 库半拉子）→ 环境错：退 2。这一条不能跳过，
      否则一个打错的路径会静默变成一条绿。
    """
    path, source = resolve_library(lib)
    if path is None:
        explicit = lib is not None and str(lib).strip()
        reason = ("--lib 指的库不可用（%s）：种子矩阵一局都没跑" % source if explicit
                  else "没有可用的资源库（%s）：种子矩阵跳过，不起内核、不制造假红" % source)
        report = _empty_report(reason, verdict="env" if explicit else "skipped",
                              code=EXIT_ENV if explicit else EXIT_OK)
        if not quiet:
            print("[seeds] %s：%s" % ("不跑" if explicit else "跳过", reason), flush=True)
        if json_path is not None:
            _write(report, json_path)
        return report

    report = run_cases(cases, lib=path, quiet=quiet, keep=keep)
    report["resource_lib"] = str(path)
    report["resource_lib_from"] = source
    if json_path is not None:
        _write(report, json_path)
    return report


def _write(report: Mapping[str, Any], path: str | Path) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    from juejinshu.core.store import write_json_atomic       # noqa: PLC0415 — T6：替换要重试

    write_json_atomic(target, dict(report))


# --------------------------------------------------------------------------- 入口

def _selected(cases: Sequence[SeedCase], only: str) -> tuple[SeedCase, ...]:
    wanted = {int(part) for part in str(only).replace(" ", "").split(",") if part}
    picked = tuple(case for case in cases if case.seed in wanted)
    return picked or tuple(cases)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="seed_matrix",
        description="种子矩阵：N 个固定 seed 各开一局，只走内核路径（票 03）")
    parser.add_argument("--lib", default=None, help="资源库目录（缺省按门那四跳找）")
    parser.add_argument("--json", default=str(REPORT_DEFAULT), help="报告落点（'' = 不写盘）")
    parser.add_argument("--only", default="", help="只跑这几只 seed（逗号分隔，排障用）")
    parser.add_argument("--list", action="store_true", help="只打印这张表，不起内核")
    parser.add_argument("--keep", action="store_true", help="保留每局的临时数据根（要写一条 log 时用）")
    parser.add_argument("--quiet", action="store_true", help="只打尾行")
    args = parser.parse_args(argv)

    cases = _selected(CASES, args.only) if args.only else CASES
    if args.list:
        print("[seeds] %d 只 seed（%s）" % (len(CASES), "、".join(str(c.seed) for c in CASES)))
        for case in CASES:
            print("  seed=%-9d %-9s %-7s %3d 根  %s %s｜窗口内跨除权 %d 次｜%s"
                  % (case.seed, case.band, case.window, case.window_days, case.symbol,
                     case.label, case.exrights, case.note))
        gaps = coverage_gaps(CASES)
        print("[seeds] 覆盖：%s" % ("齐（四档价位 + 浅/长窗口 + 除权票）" if not gaps
                                   else "缺 " + "；".join(gaps)))
        return EXIT_OK if not gaps else EXIT_RED

    target = args.json or None
    report = run(cases, lib=args.lib, json_path=target, quiet=args.quiet, keep=args.keep)
    return int(report["exit"])


if __name__ == "__main__":
    raise SystemExit(main())

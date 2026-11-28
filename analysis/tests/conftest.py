"""pytest 公共设置：把仓库根塞进 sys.path；统一「这一批测试看的是哪个资源库」。

为什么要在 conftest 里定资源库：测试里有两套探测
* `v1_golden.LIB_PATH`（测试真值的来源，找不到 v1 仓库/资源库时跳过实测用例）；
* `KernelContext`（被测内核，走产品自己的四跳探测 `docs/03` §3）。

不设 `YF_RESOURCE_LIB` 时两者会分叉：黄金对照认为「有数据、照测」，而内核认为「没资源库」，
于是满屏 `RESOURCE_MISSING` 假红（2026-11-21 合并票 13 时实测 38 条）。这里把测试侧的
结论**显式**告诉内核：既然这批用例要拿真数据当基准，就统一用同一个库。

* 环境里已经给了 `YF_RESOURCE_LIB` / `JJS_RESOURCE_LIB` → 尊重它，不动；
* 都没有、本机也找不到 v1 资源库 → 什么都不设，需要数据的用例按 `requires_lib` 跳过；
* 显式要验「没有资源库」的用例自己在函数里 `monkeypatch.delenv(...)`，不受影响。
"""
from __future__ import annotations

import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_ENV_VARS = ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB")


def _bridge_resource_lib() -> str | None:
    if any(os.environ.get(name, "").strip() for name in _ENV_VARS):
        return None
    try:
        from v1_golden import LIB_PATH  # 同目录，pytest 已把 tests 放进 sys.path
    except Exception:  # pragma: no cover - 极端情况下没有 v1_golden 也不该拖垮收集
        return None
    if LIB_PATH is None:
        return None
    return str(LIB_PATH)


_BRIDGED = _bridge_resource_lib()
if _BRIDGED:
    os.environ["YF_RESOURCE_LIB"] = _BRIDGED


# --------------------------------------------------------------------------- 车道守卫
#
# `docs/05` §4：`docs` 与 `fast` 两条车道不许起浏览器。`gate.py` 用 `JJS_LANE` 告诉子进程
# 它属于哪条车道；没有这个环境变量（直接 `pytest`）时守卫不装 —— 那时人已经在手动选车道了。
#
# 为什么不拦子进程：`docs/05` §4 的原话是「任何子进程启动直接抛」，但 L2（`test_kernel_*`、
# `test_shell_launcher`）本来就要起 `python -m juejinshu serve` 与启动器，拦了会把半条快车道
# 打成红。守卫拦的是**浏览器**，那才是「快车道被悄悄拖慢」的唯一来源。

LANE = os.environ.get("JJS_LANE", "").strip()
GUARDED_LANES = ("docs", "fast")


def _calling_test_file() -> str:
    """报错要点名是哪个测试文件干的（不然只有一句「不许起浏览器」）。

    跳过本文件自己的帧：`_calling_test_file` 是被 `_refuse` 叫的，第一帧永远是 conftest。
    """
    frame = sys._getframe(1)
    fallback = "?"
    while frame is not None:
        name = frame.f_code.co_filename.replace("\\", "/")
        base = name.rsplit("/", 1)[-1]
        if "/analysis/tests/" in name and base != "conftest.py":
            if base.startswith("test_"):
                return base
            fallback = fallback if fallback != "?" else base
        frame = frame.f_back
    return fallback


def _doomed(what: str):
    def _refuse(self, *args: object, **kwargs: object) -> None:
        raise RuntimeError(
            "%s 被调用了，但这是 %s 车道：该车道不许起浏览器（docs/05-测试框架.md §4 车道守卫）。"
            "出事的文件是 %s —— 碰浏览器的文件必须带 `pytest.mark.ui`（由 `-m ui` 收走），"
            "或者把这条用例挪出快车道。"
            % (what, LANE, _calling_test_file()))

    return _refuse


def _install_lane_guard() -> bool:
    if LANE not in GUARDED_LANES:
        return False
    from analysis import cdp, uiapp             # 迟到导入：别的车道不必碰这两个模块
    uiapp.App.__init__ = _doomed("uiapp.App()")
    cdp.CDP.launch = _doomed("cdp.CDP.launch()")
    return True


_GUARDED = _install_lane_guard()


def pytest_report_header(config: object) -> str:      # noqa: ARG001 - pytest 的签名
    return "[lane] JJS_LANE=%s 浏览器守卫=%s 诊断包=%s" % (
        LANE or "（未设）", "开" if _GUARDED else "关", BUNDLE_DIR or "（不落）")


# --------------------------------------------------------------------------- 读早了判红
#
# `docs/05` §6：发完动作不到 50 ms 就读 DOM，是这半年三条 flake 的共同形状。
# `uiapp.App` 一直在数（`dom_read_alerts`），但只告警；2026-11-28 收口阶段六处红全是它，
# 于是把判决权从「人看日志」收回到测试自己：一条用例里只要多出一次，这条用例就红。

@pytest.fixture(autouse=True)
def _no_early_dom_reads():
    """用例里出现过「读早了」就判红，并点名读的是哪个控件、隔了多少毫秒。"""
    from analysis import uiapp

    mark = len(uiapp.EARLY_READS)
    yield
    late = uiapp.EARLY_READS[mark:]
    if late:
        detail = "、".join("%s(%s) %.0fms" % (item["read"], item["id"], item["gap_ms"])
                          for item in late[:5])
        pytest.fail("读早了 %d 次（发完动作 <50 ms 就读 DOM，docs/05 §6）：%s%s"
                    % (len(late), detail, "…" if len(late) > 5 else ""), pytrace=False)


# --------------------------------------------------------------------------- 失败诊断包
#
# `docs/05` §6：失败即落 `analysis/reports/fail/<lane>-<stamp>/NN-<slug>/`。
# gate 定 run 目录（`JJS_BUNDLE_DIR`），这里定用例子目录并写 `step.txt`；
# 四件现场由 `uiapp.diagnostics()` 落，`pytest.txt` 由 gate 事后补。
# **绿的一步一个目录都不建**：目录只在失败那一刻 mkdir。

BUNDLE_DIR = os.environ.get("JJS_BUNDLE_DIR", "").strip()


def current_app() -> object | None:
    """最近一个还活着的宿主（注册表在 `analysis.uiapp` 里：conftest 与测试文件是同名的
    两个模块对象，注册表放这里会分家）。"""
    from analysis import uiapp                       # 迟到导入：纯逻辑车道不必碰浏览器宿主
    return uiapp.current_app()


def _step_text(item: object, report: object) -> str:
    """`step.txt`：控件编号 + 期望/实际（断言原文）+ 该步耗时 + last_action 尾部。"""
    app = current_app()
    actions = list(getattr(app, "last_action", []) or [])[-6:]
    widget = actions[-1].get("id") if actions else "（这一条没动过控件）"
    lines = [
        "test: %s" % getattr(item, "nodeid", "?"),
        "控件编号: %s" % widget,
        "该步耗时: %d ms" % int(getattr(report, "duration", 0.0) * 1000),
        "期望/实际（断言原文，尾部 40 行）:",
    ]
    body = str(getattr(report, "longrepr", "") or "").splitlines()[-40:]
    lines += ["  " + line for line in body]
    alerts = list(getattr(app, "dom_read_alerts", []) or [])[-3:]
    lines.append("读早了 %d 次（发完动作不足 50 ms 就读 DOM，docs/05 §6）" %
                 len(getattr(app, "dom_read_alerts", []) or []))
    for alert in alerts:
        lines.append("  %s(%s) gap=%sms" % (alert.get("read"), alert.get("id"),
                                            alert.get("gap_ms")))
    lines.append("last_action（最后 6 条）:")
    for index, action in enumerate(actions, start=1):
        lines.append("  %d. %s %s ts=%s" % (index, action.get("verb"), action.get("id"),
                                            action.get("ts")))
    return "\n".join(lines) + "\n"


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if not BUNDLE_DIR or report.outcome != "failed" or report.when != "call":
        return report
    app = current_app()
    if app is None:
        # 没有浏览器现场可抓（纯逻辑用例）：不建目录、不留空壳 —— `fail/` 只收有现场的失败
        return report
    from analysis import bundles                     # 与 gate 共用同一份命名规则

    session = item.session
    index = int(getattr(session, "_jjs_bundle_seq", 0)) + 1
    session._jjs_bundle_seq = index
    case = bundles.case_dir(BUNDLE_DIR, index, item.nodeid)
    try:
        case.mkdir(parents=True, exist_ok=True)
        app.diagnostics(case)                        # 四件；单件失败它自己吞
        (case / "step.txt").write_text(_step_text(item, report), encoding="utf-8")
    except Exception as exc:                         # noqa: BLE001 — 证据写不动也不许改判决
        print("[bundle] 写诊断包失败（%s）：%s" % (case, exc), flush=True)
    return report

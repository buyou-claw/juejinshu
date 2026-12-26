# -*- coding: utf-8 -*-
"""平板环 · 完整一局（体验环）：把 `analysis/ux/journeys` 的真人路径放到平板视口下**真跑一遍**。

为什么另起一环（2026-11-28 复核）：几何契约只证明「排得下、点得中」，证明不了「一局真的能走完」。
用户要的是完整体验 —— 推 300 根、切 8 个周期、开指标、画线、下单、结算、存档、回首页。
这些路径仓库里已经有（`full_cycle` / `first_run` / `drawings` / `intraday` / `theme_keys` /
`empty_state`，共 243 步 / 409 次点击），本文件只是把**同一个** `journey.run_step` 放到平板条件下驱动，
于是「PC 上的完整一局」和「平板上的一局」走的是同一份脚本、同一套断言。

两种模式：

* `--mode sim`（默认）：PC headless Edge，窗口 1363×909、`Emulation.setDeviceMetricsOverride`
  钉视口 1363×909 与 DPR 2.5、`JJS_CAPABILITIES=touch=1,dpi=2.5`。**每一屏**都顺手量几何契约。
* `--mode device`：真平板（ADB）。内核在 PC、浏览器在平板、CDP 从 `adb forward` 接管，
  点击派发成**触摸**（`cdp.CDP.touch_mode`）。触摸屏没有右键，带 `right_click_menu` 的旅程
  会在这台设备上停在第一步并记成 `blocked`，不是红 —— 那是 P2 工具轨要解决的。

退出码与门同口径：0 全绿 / 1 产品红 / 2 环境不合格。

**报告落点**（2026-11-30 起）：缺省落**聚合一份 + 每条旅程各一份** —— 聚合那份沿用
`tablet-journey-<mode>.json` / `tablet-journey-embedded.json`（入库的证据，名字不改），
每条旅程另落 `tablet-journey-<mode 或 embedded>-<journey>.json`，跑几条就几份、互不覆盖
（先跑画线再跑首跑，画线那份不会再被盖掉）；`--json` 显式给了就只按它落。

设备形态（`--apk --embedded`）还有一条语义：**这是本趟旅程的第一局** —— 开壳之前
`device_app` 会把设备侧的 `records/*`、`config.json`、`theme.json`、`annotations.json` 清掉并回读，
清不掉就报环境不合格（`--keep` 除外，它表示「留着现场排障」）。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator, Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _extra in (str(ROOT), str(HERE)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

from analysis import cdp as cdp_mod            # noqa: E402
from analysis import journey as J              # noqa: E402
from analysis import tablet_contract as contract  # noqa: E402
from analysis import tablet_lab as lab         # noqa: E402
from analysis import uiapp                     # noqa: E402
from analysis.ux import probe as probe_mod     # noqa: E402

#: 平板基线：逻辑视口 1363×909、DPR 2.5（`adr/0016`；真机同一组数，见 `docs/05` §12.4）。
VIEW_W, VIEW_H, DPR = 1363, 909, 2.5
CAPS = {"JJS_CAPABILITIES": "touch=1,dpi=2.5"}
REPORT_DEFAULT = HERE / "reports" / "tablet-journey.json"
#: 默认跑的旅程：完整一局 + 首跑闭环 + 触摸画线（第三条只走工具轨/准星/连续线段/选中/兜底）
DEFAULT_JOURNEYS = ("full_cycle", "first_run", "drawings_touch")
#: 只在**旅程自己声明的检查点**上量几何。
#: 不在每次 `click` 之后量：点开确认框 / 气泡的那一刻，浮层压着操作条是**正常**的，
#: 在那上面判「按钮点不准」等于把「用户正在用一个弹窗」当成缺陷（2026-11-28 实测撞了两屏）。
CHECKPOINT_OPS = frozenset({"wait_screen", "wait_phase", "expect_text", "expect_eval",
                            "expect_visible", "expect_disabled", "expect_snapshot",
                            "probe", "shot"})


def _allow() -> set[str]:
    data = json.loads(lab.ALLOWLIST_PATH.read_text(encoding="utf-8"))
    return set(data["entries"])


# --------------------------------------------------------------------------- 报告落点
#
# 2026-11-30 白丢过一次证据：`--json` 只按 `--mode` 起名，先跑 `drawings_touch` 再跑 `first_run`
# 就把画线那份**覆盖**掉了（而它是当时唯一一条画线证据）。语义定成：
#
# * **聚合一份**：`tablet-journey-<mode>.json` / `tablet-journey-embedded.json` —— 这两个名字
#   装着入库的证据（`tablet-journey-sim/device/embedded.json`），**不许改名**；
# * **每条旅程一份**：`<聚合名去掉 .json>-<旅程>.json`，跑几条就落几份，互不覆盖；
# * `--json` 显式给了就**只**按它落（调用方明确要一个落点时不替它猜）。

def aggregate_name(mode: str, *, embedded: bool = False) -> str:
    """聚合报告的**文件名**（不带目录）：`tablet-journey-embedded.json` / `-<mode>.json`。"""
    return "tablet-journey-embedded.json" if embedded else "tablet-journey-%s.json" % mode


def journey_name(mode: str, journey: str, *, embedded: bool = False) -> str:
    """单条旅程那份的文件名：聚合名去掉 `.json` 再拼 `-<旅程>`。"""
    stem = aggregate_name(mode, embedded=embedded)[:-len(".json")]
    return "%s-%s.json" % (stem, journey)


def report_paths(*, mode: str, embedded: bool, journeys: Sequence[str],
                 explicit: str | None = None,
                 default: Path | None = None) -> list[tuple[Path, tuple[str, ...]]]:
    """这一趟落哪几份报告：`[(路径, 这份里装哪几条旅程), …]`（第一项永远是聚合那份）。

    `explicit`（`--json`）给了就只剩它一项；否则聚合一份 + 每条旅程一份。一份报告里装几条
    旅程是**内容**，不是名字 —— 单跑一条时聚合与 `-<旅程>` 内容相同，那也是故意的：
    「先跑画线、再跑首跑」不该把画线那份覆盖掉（2026-11-30 丢的就是它）。
    """
    if explicit:
        return [(Path(explicit), tuple(journeys))]
    base = Path(default) if default is not None else REPORT_DEFAULT
    out = [(base.with_name(aggregate_name(mode, embedded=embedded)), tuple(journeys))]
    for name in journeys:
        out.append((base.with_name(journey_name(mode, name, embedded=embedded)), (name,)))
    return out


def make_payload(results: Sequence[dict[str, Any]], *, mode: str, embedded: bool,
                 view_w: int = VIEW_W, view_h: int = VIEW_H, dpr: float = DPR) -> dict[str, Any]:
    """一份报告的形状（聚合与单条旅程**同一份**形状：读的人不用学两套）。"""
    env_hit = any(r.get("env") for r in results)
    red = [r for r in results if not r["ok"] and not r.get("env")]
    return {"kind": "tablet-journey", "mode": mode,
            "form": "embedded" if embedded else "debug-loop",
            "profile": {"viewport": {"w": view_w, "h": view_h}, "dpr": dpr},
            "journeys": list(results),
            "verdict": "env" if env_hit else ("fail" if red else "pass")}


def _probe(app: uiapp.App) -> dict[str, Any]:
    return dict(app.eval_js(lab.PROBE_JS + "\n;__jjsProbe({hitMin: %s})" % contract.HIT_MIN) or {})


#: 这些屏允许纵向滚动（内容型屏，长短随这一局的情况变）。
#: 「整屏不滚」是训练屏与首页的口径（三段式要一次看全）；结算屏信息多，滚 42 px 不是缺陷
#: —— 2026-11-28 真机 1363×780 实测就是 42 px。
SCROLL_OK = frozenset({"settle"})


def _sample(app: uiapp.App, allow: set[str]) -> tuple[dict[str, Any], list[str]]:
    """一次几何读数。首页没有图表，所以 `require_chart` 跟着屏走。"""
    probe = _probe(app)
    screen = (probe.get("screen") or {}).get("name")
    bad = contract.failures(probe, allow_small=allow,
                            require_fit=(screen not in SCROLL_OK),
                            require_chart=(screen == "live"),
                            require_scale=(screen == "live"))
    return probe, bad


@contextlib.contextmanager
def _open_sim(lib: Path | None, seed: int, keep: bool) -> Iterator[uiapp.App]:
    """PC：定死视口 + 触摸仿真（`touch_mode=True` 走真实 touch tap，与真机同口径）。"""
    with uiapp.App(resource_lib=lib, seed=seed, window_size=(VIEW_W, VIEW_H),
                   timeout=90.0, keep=keep, env=dict(CAPS)) as app:
        app.cdp.emulate_device(device_scale_factor=DPR, width=VIEW_W, height=VIEW_H)
        app.cdp.touch_enable()
        app.cdp.touch_mode = True
        app.wait_until(lambda: app.eval_js("[innerWidth, innerHeight]") == [VIEW_W, VIEW_H],
                       timeout=15)
        # 先等能力位落定：P2 的 48 命中与工具轨都挂在 `body[data-touch="true"]` 上，
        # 第一帧快照还没到时量到的是 PC 尺寸（那不是缺陷，是还没换挡）。
        app.wait_until(lambda: app.eval_js("document.body.dataset.touch") == "true", timeout=30)
        yield app


@contextlib.contextmanager
def _open_device(lib: Path | None, seed: int, args: argparse.Namespace) -> Iterator[uiapp.App]:
    """真平板：内核在 PC、浏览器在平板、CDP 经 `adb forward` 接管，点击派发成触摸。"""
    adb = lab.Adb(lab.find_adb(args.adb))
    adb.serial = lab.pick_device(adb, args.serial)
    # 每次一份干净的内核根：旅程从「0 局」开始，存档目录不能跨次累积
    # （2026-11-28 实测：固定用同一个目录，第二次跑的第一步就红在「home.stat.sessions 实际 1 局」）。
    root = Path(args.tmp) if args.tmp else Path(tempfile.mkdtemp(prefix="jjs-tablet-journey-"))
    app = uiapp.App(root=root, resource_lib=lib, seed=seed, env=dict(CAPS), timeout=90.0)
    port = app.start_kernel_only()
    url = "http://127.0.0.1:%d/" % port
    fwd = 0
    rotation = None
    try:
        adb.run("reverse", "tcp:%d" % port, "tcp:%d" % port)
        adb.shell("input keyevent KEYCODE_WAKEUP")
        rotation = (adb.shell("settings get system accelerometer_rotation").strip(),
                    adb.shell("settings get system user_rotation").strip())
        adb.shell("settings put system accelerometer_rotation 0")
        adb.shell("settings put system user_rotation 1")
        time.sleep(1.0)
        # Edge 与调试壳（P3a）只差「谁在跑那个页面」，接管方式同一套（`lab.open_window`）
        fwd, target, page = lab.open_window(adb, url, apk=bool(getattr(args, "apk", False)))
        app.cdp = page
        # 平板上那个标签刚打开：等到应用真的挂上（`train.start` 在 DOM 里）再开跑
        page.wait_for('[data-id="train.start"]', timeout=40)
        # 同 `_open_sim`：等能力位落定再量几何/再画线
        app.wait_until(lambda: app.eval_js("document.body.dataset.touch") == "true", timeout=30)
        yield app
    finally:
        if rotation:
            adb.shell("settings put system accelerometer_rotation %s" % rotation[0], check=False)
            adb.shell("settings put system user_rotation %s" % rotation[1], check=False)
        if fwd:
            adb.run("forward", "--remove", "tcp:%d" % fwd, check=False)
        adb.run("reverse", "--remove", "tcp:%d" % port, check=False)
        app.close()


@contextlib.contextmanager
def _open_embedded(lib: Path | None, seed: int, args: argparse.Namespace) -> Iterator[uiapp.App]:
    """嵌入形态（P3b 票 07）：壳自己起内核，PC 只经 adb forward 接管 CDP —— 没有 PC 内核。

    与 `_open_device` 的差别只有三件：不起 `start_kernel_only()`、不做 `adb reverse`、
    `open_window` 的启动命令不带 `-e url`。`journey.run_step` 与断言一条不改。
    """
    from analysis import device_app                     # noqa: PLC0415 — 只有设备跑才要它

    adb = lab.Adb(lab.find_adb(args.adb))
    adb.serial = lab.pick_device(adb, args.serial)
    root = Path(args.tmp) if args.tmp else Path(tempfile.mkdtemp(prefix="jjs-embedded-"))
    # `keep` 透传：设备侧「干净一局」由驱动自己清（`device_app`），而 `--keep` 是
    # 「留着现场排障」——不清、也不在收尾 `am force-stop`（报告里记 `clean=skipped(keep)`）。
    app = device_app.DeviceApp(adb=adb, mirror_root=root, timeout=90.0,
                               keep=bool(getattr(args, "keep", False)))
    app.start()
    try:
        # 与 `_open_device` 同一条前提：页面上 `train.start` 在、能力位落定，再开跑
        app.cdp.wait_for('[data-id="train.start"]', timeout=60)
        app.wait_until(lambda: app.eval_js("document.body.dataset.touch") == "true", timeout=30)
        yield app
    finally:
        app.close()


def driver_notes(app: Any) -> dict[str, Any]:
    """设备侧读数的落点（票 06 补口）：`DeviceApp.notes` 里是「干净一局」的三档读数
    （`clean=ok(…)` / `clean=skipped(keep)` / `clean=unreadable(…)`）。

    为什么要进旅程报告：2026-12-01 真机两连跑卡在 `first_run` 第 27 步，第一件要回答的事
    就是「这一趟到底清没清」——读数只在 `DeviceApp` 的对象上，报告里没有，就得回头翻代码。
    `uiapp.App`（sim / 调试壳）没有 `notes`，那时返回空 dict，报告形状不变。
    """
    notes = list(getattr(app, "notes", None) or [])
    return {"notes": notes} if notes else {}


def run_one(spec: dict[str, Any], *, mode: str, lib: Path | None, seed: int,
            args: argparse.Namespace) -> dict[str, Any]:
    allow = _allow()
    started = time.perf_counter()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    result: dict[str, Any] = {
        "name": spec["name"], "title": spec.get("title", ""), "mode": mode,
        "ok": False, "blocked": None, "steps": [], "geometry": [],
        "clicks": 0, "seconds": 0.0, "steps_total": len(spec.get("steps") or []),
    }
    opener = (_open_sim(lib, seed, bool(args.keep)) if mode == "sim"
              else (_open_embedded(lib, seed, args) if getattr(args, "embedded", False)
                    else _open_device(lib, seed, args)))
    ctx: dict[str, Any] = {"clicks": 0, "shots": []}
    last_key: tuple[str | None, tuple[str, ...]] = (None, ())
    print("[tablet-journey] %-12s %s（%s）" % (spec["name"], spec.get("title", ""), mode))
    try:
        with opener as app:
            probes = probe_mod.Probes(app)
            if mode != "sim":                      # 设备侧读数：清没清、包名、端口（票 06）
                result["driver"] = driver_notes(app)
            try:
                for index, step in enumerate(spec.get("steps") or [], 1):
                    op = str(step.get("op"))
                    touched = time.perf_counter()
                    try:
                        detail = J.run_step(app, probes, step, ctx)
                        status, message = "pass", detail
                    except J.EnvFail as exc:
                        status, message = "env", "环境失败：%s" % exc
                    except J.StepFail as exc:
                        status, message = "fail", str(exc)
                    except Exception as exc:                       # noqa: BLE001
                        dead = J._dead_reason(app)
                        status = "env" if dead else "fail"
                        message = ("环境失败（%s）：%s: %s" % (dead, type(exc).__name__, exc)
                                   if dead else "%s: %s" % (type(exc).__name__, exc))
                    spent = int((time.perf_counter() - touched) * 1000)
                    result["steps"].append({"n": index, "op": op, "status": status,
                                            "detail": message, "ms": spent,
                                            "target": step.get("id") or step.get("selector")
                                            or step.get("test") or step.get("name")
                                            or step.get("screen") or ""})
                    print("  %s %2d %-12s %5d ms  %s" % (
                        "✓" if status == "pass" else "✗", index, op, spent, str(message)[:90]))
                    if status != "pass":
                        J._release_held_touch(app, ctx)
                    # 检查点上量几何：换屏或这一屏的红变了才记（同屏 4 Hz 重绘不重复付钱）
                    if op in CHECKPOINT_OPS:
                        probe, bad = _sample(app, allow)
                        screen = (probe.get("screen") or {}).get("name")
                        key = (screen, tuple(sorted(bad)))
                        if key != last_key:
                            result["geometry"].append({
                                "step": index, "op": op, "screen": screen,
                                "summary": contract.summary(probe), "failures": bad})
                            last_key = key
                    if status != "pass":
                        try:                       # 现场：与 `journey.py` 同一套诊断包（截图 + 快照）
                            J._capture_failure(app, ctx, spec, stamp, index)
                            result["bundle"] = str(J.SHOT_DIR / stamp / spec["name"])
                        except Exception:          # noqa: BLE001 — 诊断包不能盖掉真正的失败
                            pass
                        break
            finally:
                J._release_held_touch(app, ctx)
            result["clicks"] = int(ctx["clicks"])
            # 旅程自己的体验探针：`high` 与 `journey.py` 同一条口径（medium 记账不翻红）；
            # 保留去重后的 `items` 明细，避免只剩 total 数字查不出哪条告警。
            findings = J._dedupe([f.to_dict() for f in probes.findings])
            result["findings"] = {"total": len(findings),
                                  "high": [f for f in findings if f.get("severity") == "high"],
                                  "items": findings}
    except lab.EnvError as exc:
        # 环境不合格要说得出**为什么**（`device_app` 的「干净一局」就是从这里把
        # 「先清设备」+ 命令递到人眼前的：它以前只进 JSON，屏幕上什么都不说）。
        result["env"] = str(exc)
        print("  [环境] %s" % str(exc).replace("\n", "\n  "))
    except Exception as exc:                                   # noqa: BLE001
        result["fatal"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        result["seconds"] = round(time.perf_counter() - started, 1)
        geo_bad = [line for row in result["geometry"] for line in row["failures"]]
        result["geometry_failures"] = geo_bad
        steps_ok = all(s["status"] == "pass" for s in result["steps"]) and \
            len(result["steps"]) == result["steps_total"]
        high = (result.get("findings") or {}).get("high") or []
        result["ok"] = bool(steps_ok and not geo_bad and not high and not result.get("env")
                            and not result.get("fatal"))
    return result


def main(argv: Sequence[str] | None = None) -> int:
    global VIEW_W, VIEW_H
    parser = argparse.ArgumentParser(
        description="平板环 · 完整一局（真人路径在平板视口/真平板上真跑）")
    parser.add_argument("--mode", choices=("sim", "device"), default="sim")
    parser.add_argument("--viewport", default=None,
                        help="（sim）逻辑视口 WxH，缺省 1363x909（`adr/0016` 基线）；"
                             "1363x780 是真机 Edge 标签态那一档（`docs/05` §12.2 的 `tab`）")
    parser.add_argument("--only", default=None,
                        help="跑这几条（逗号分隔，如 drawings_touch,first_run）；可跑：%s；缺省跑 %s"
                             % (" / ".join(sorted(lab_spec_names())),
                                " + ".join(DEFAULT_JOURNEYS)))
    parser.add_argument("--all", action="store_true", help="跑全部六条")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--lib", default=None)
    parser.add_argument("--json", default=None,
                        help="报告落点（缺省 analysis/reports/tablet-journey-<mode>.json，"
                             "两种模式的读数各留一份）")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--adb", default=None, help="（device）adb 可执行文件")
    parser.add_argument("--serial", default=None, help="（device）设备序列号")
    parser.add_argument("--tmp", default=None, help="（device）内核根目录")
    parser.add_argument("--apk", action="store_true",
                        help="（device）走调试壳（P3a）：`am start -n %s -e url …`，"
                             "CDP 接 `webview_devtools_remote_<pid>`" % lab.APK_ACT)
    parser.add_argument("--embedded", action="store_true",
                        help="（P3b 票 07）嵌入形态：**必须配 --mode device --apk**。壳自己起内核"
                             "（`am start` 不带 `-e url`），PC 只接管 CDP；报告落 "
                             "tablet-journey-embedded.json")
    args = parser.parse_args(argv)

    if args.embedded and (args.mode != "device" or not args.apk):
        print("[tablet-journey] --embedded 必须配 --mode device --apk："
              "内嵌内核只存在于调试壳里（sim 是 PC 内核，device 不带 --apk 是 Edge）")
        return 2

    if args.viewport:
        try:
            raw_w, raw_h = str(args.viewport).lower().split("x")
            VIEW_W, VIEW_H = int(raw_w), int(raw_h)
        except ValueError:
            print("[tablet-journey] --viewport 要写成 1363x780 这样：%r" % args.viewport)
            return 2
        if VIEW_W < 600 or VIEW_H < 480:
            print("[tablet-journey] --viewport 太小，量不出平板形状：%dx%d" % (VIEW_W, VIEW_H))
            return 2

    lib = J.resolve_lib(args.lib)
    if args.only:
        names = [part.strip() for part in str(args.only).split(",") if part.strip()]
    elif args.all:
        names = [spec["name"] for spec in J.load_specs()]
    else:
        names = list(DEFAULT_JOURNEYS)
    specs = [spec for spec in J.load_specs() if spec["name"] in names]
    missing = set(names) - {spec["name"] for spec in specs}
    if missing:
        print("[tablet-journey] 没有这些旅程：%s" % "、".join(sorted(missing)))
        return 2

    results = [run_one(spec, mode=args.mode, lib=lib,
                       seed=args.seed if args.seed is not None else int(spec.get("seed") or 42),
                       args=args) for spec in specs]
    env_hit = any(r.get("env") for r in results)
    red = [r for r in results if not r["ok"] and not r.get("env")]
    payload = make_payload(results, mode=args.mode, embedded=bool(args.embedded),
                           view_w=VIEW_W, view_h=VIEW_H, dpr=DPR)
    # 落盘：聚合一份 + 每条旅程一份（`--json` 显式给了就只按它落）。见上面「报告落点」。
    by_name = {r["name"]: r for r in results}
    written: list[Path] = []
    for path, members in report_paths(mode=args.mode, embedded=bool(args.embedded),
                                      journeys=[r["name"] for r in results],
                                      explicit=args.json):
        body = make_payload([by_name[name] for name in members], mode=args.mode,
                            embedded=bool(args.embedded),
                            view_w=VIEW_W, view_h=VIEW_H, dpr=DPR)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
        written.append(path)

    print("[tablet-journey] %s → %s" % (
        {"pass": "绿", "fail": "红", "env": "环境不合格"}.get(payload["verdict"]), written[0]))
    for extra in written[1:]:
        print("  [报告] %s" % extra)
    for r in results:
        line = "  %-12s 步 %d/%d 点 %d 次 %.1f s" % (
            r["name"], len(r["steps"]), r["steps_total"], r["clicks"], r["seconds"])
        if r.get("blocked"):
            line += "  停：%s" % r["blocked"]
        print(line)
        for failure in r.get("geometry_failures") or []:
            print("    [几何] " + failure)
        for step in r["steps"]:
            if step["status"] != "pass":
                print("    [%s] 第 %d 步 %s：%s" % (step["status"], step["n"],
                                                   step["op"], step["detail"]))
    return 2 if env_hit else (1 if red else 0)


def lab_spec_names() -> list[str]:
    return [spec["name"] for spec in J.load_specs()]


if __name__ == "__main__":
    raise SystemExit(main())

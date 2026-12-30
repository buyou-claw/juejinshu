# -*- coding: utf-8 -*-
"""12 维定量体验审计与实时 DOM 金丝雀入口（ADR-0032）。

```powershell
python analysis\\ux\\audit.py --canaries --report cache\\.gate\\ux-audit.json
python analysis\\ux\\audit.py --shots cache\\.gate\\ux-shots
python analysis\\ux\\audit.py --update-baseline
```

覆盖三档视口（桌面 1440×900 / 平板 1363×780 / 窄屏 392×851）× 日/夜双主题 +
`prefers-reduced-motion`；所有动作走真实点击，判红按「基线棘轮（NEW 阻断）+
13 条实时 DOM 变异金丝雀全命中」双重口径。退出码：0 绿 / 1 产品红 / 2 环境不合格。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8")

from analysis import uiapp                              # noqa: E402
from analysis.accept_v0 import DEFAULT_SEED, resolve_resource_lib  # noqa: E402
from analysis.ux import baseline as baseline_mod        # noqa: E402
from analysis.ux import probe as probe_mod              # noqa: E402
from juejinshu.core.store import write_json_atomic      # noqa: E402

REPORT_DEFAULT = ROOT / "cache" / ".gate" / "ux-audit.json"
EXIT_OK, EXIT_RED, EXIT_ENV = 0, 1, 2


def _set_viewport(app: uiapp.App, width: int, height: int, *, mobile: bool = False) -> None:
    assert app.cdp is not None
    del mobile
    app.cdp.emulate_device(width=width, height=height, device_scale_factor=1.0)
    time.sleep(0.18)


def _set_reduced_motion(app: uiapp.App, enabled: bool) -> None:
    assert app.cdp is not None
    val = "reduce" if enabled else "no-preference"
    app.cdp._send("Emulation.setEmulatedMedia", {
        "features": [{"name": "prefers-reduced-motion", "value": val}],
    })
    time.sleep(0.08)


def _ensure_theme(app: uiapp.App, want: str) -> None:
    cur = str(app.eval_js("document.body.dataset.theme") or "")
    if cur == want:
        return
    app.click("theme.toggle")
    ok = app.wait_until(lambda: app.eval_js("document.body.dataset.theme") == want, timeout=5.0)
    if not ok:
        raise RuntimeError(f"切换主题到 {want} 超时（当前 {app.eval_js('document.body.dataset.theme')!r}）")
    time.sleep(0.12)


def _scan_scene(app: uiapp.App, name: str, *, include_reduced_motion: bool = False,
                shots_dir: Path | None = None) -> dict[str, Any]:
    probes = probe_mod.Probes(app)
    probes.audit_all(include_reduced_motion=include_reduced_motion)
    findings = []
    for item in probes.findings:
        row = item.to_dict()
        row["scene"] = name
        findings.append(row)
    shot_path: str | None = None
    if shots_dir is not None:
        shots_dir.mkdir(parents=True, exist_ok=True)
        dst = shots_dir / f"{name}.png"
        assert app.cdp is not None
        import base64
        data = app.cdp._send("Page.captureScreenshot", {
            "format": "png",
            "fromSurface": True,
            "captureBeyondViewport": False,
        })
        dst.write_bytes(base64.b64decode(data["data"]))
        shot_path = str(dst)
    return {
        "scene": name,
        "measured": probes.measured,
        "skipped": probes.skipped,
        "by_probe": dict(probes.by_probe),
        "findings": findings,
        "shot": shot_path,
    }


def _run_canary(app: uiapp.App, name: str, expect_probe: str,
                setup_js: str, cleanup_js: str,
                probe_fn_name: str, *, reduced_motion: bool = False) -> dict[str, Any]:
    """注入一条真实 DOM 缺陷，运行对应探针验证必抓，随后复原 DOM。"""
    caught = False
    matched: list[dict[str, Any]] = []
    err: str | None = None
    try:
        if reduced_motion:
            _set_reduced_motion(app, True)
        probes = probe_mod.Probes(app)
        app.eval_js(setup_js)
        time.sleep(0.05)
        getattr(probes, probe_fn_name)()
        matched = [f.to_dict() for f in probes.findings
                   if f.probe == expect_probe or f.probe.startswith(expect_probe)]
        caught = bool(matched)
    except Exception as exc:                      # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            app.eval_js(cleanup_js)
        except Exception:                         # noqa: BLE001
            pass
        if reduced_motion:
            try:
                _set_reduced_motion(app, False)
            except Exception:                     # noqa: BLE001
                pass
    return {"name": name, "expect": expect_probe, "caught": caught,
            "hits": len(matched), "error": err}


def run_canaries(app: uiapp.App) -> list[dict[str, Any]]:
    """13 条实时 DOM 变异金丝雀（须在实战屏有 SVG 时运行）。"""
    rm = "(id => { const el = document.getElementById(id); if (el) el.remove(); })"
    cases = [
        ("canary_console_error", "console.error",
         "console.error('canary-probe-error')", "void 0", "drain", False),
        ("canary_layout_overflow", "layout.overflow",
         "(() => { const d = document.createElement('div'); d.id='c_ov'; "
         "d.style.cssText='position:absolute;left:0;top:0;width:3200px;height:10px;'; "
         "document.body.appendChild(d); })()",
         f"{rm}('c_ov')", "overflow", False),
        ("canary_hit_small", "hit.small",
         "(() => { const b = document.createElement('button'); b.id='c_sm'; "
         "b.setAttribute('data-id','canary.small'); b.textContent='x'; "
         "b.style.cssText='position:fixed;left:20px;top:60px;width:14px;height:14px;padding:0;min-width:0;min-height:0;'; "
         "document.body.appendChild(b); })()",
         f"{rm}('c_sm')", "hit_sizes", False),
        ("canary_hit_overlap", "hit.overlap",
         "(() => { for (const k of ['a','b']) { const b = document.createElement('button'); "
         "b.id='c_ho_'+k; b.setAttribute('data-id','canary.ho.'+k); b.textContent=k; "
         "b.style.cssText='position:fixed;left:40px;top:80px;width:60px;height:32px;'; "
         "document.body.appendChild(b); } })()",
         f"(() => {{ {rm}('c_ho_a'); {rm}('c_ho_b'); }})()", "hit_overlap", False),
        ("canary_ui_occluded", "ui.occluded",
         "(() => { const b = document.createElement('button'); b.id='c_occ_b'; "
         "b.setAttribute('data-id','canary.occ'); b.textContent='ok'; "
         "b.style.cssText='position:fixed;left:80px;top:120px;width:80px;height:36px;z-index:900;'; "
         "const cov = document.createElement('div'); cov.id='c_occ_d'; "
         "cov.style.cssText='position:fixed;left:70px;top:110px;width:120px;height:60px;background:#000;z-index:950;'; "
         "document.body.appendChild(b); document.body.appendChild(cov); })()",
         f"(() => {{ {rm}('c_occ_b'); {rm}('c_occ_d'); }})()", "occluded", False),
        ("canary_text_clip", "text.clip",
         "(() => { const s = document.createElement('div'); s.id='c_tc'; "
         "s.setAttribute('data-test','canary.clip'); s.textContent='这是一段很长会被截断的测试文本内容'; "
         "s.style.cssText='position:fixed;left:20px;top:140px;width:40px;overflow:hidden;white-space:nowrap;'; "
         "document.body.appendChild(s); })()",
         f"{rm}('c_tc')", "text_clip", False),
        ("canary_text_overlap", "text.overlap",
         "(() => { for (const [k,t] of [['1','重叠文本甲'],['2','重叠文本乙']]) { "
         "const p = document.createElement('p'); p.id='c_to_'+k; p.textContent=t; "
         "p.style.cssText='position:fixed;left:120px;top:160px;width:100px;height:24px;margin:0;'; "
         "document.body.appendChild(p); } })()",
         f"(() => {{ {rm}('c_to_1'); {rm}('c_to_2'); }})()", "text_overlap", False),
        ("canary_font_too_small", "font.too_small",
         "(() => { const s = document.createElement('span'); s.id='c_fs'; s.textContent='极小文字'; "
         "s.style.cssText='position:fixed;left:20px;top:180px;font-size:8px;color:#000;background:#fff;'; "
         "document.body.appendChild(s); })()",
         f"{rm}('c_fs')", "font_and_contrast", False),
        ("canary_color_contrast", "color.contrast",
         "(() => { const s = document.createElement('span'); s.id='c_cc'; s.textContent='低对比文本'; "
         "s.style.cssText='position:fixed;left:20px;top:200px;font-size:14px;color:#d6d6d6;background:#ffffff;'; "
         "document.body.appendChild(s); })()",
         f"{rm}('c_cc')", "font_and_contrast", False),
        ("canary_color_semantic", "color.semantic",
         "(() => { const s = document.createElement('span'); s.id='c_sem'; s.className='num'; "
         "s.textContent='+5.20%'; "
         "s.style.cssText='position:fixed;left:20px;top:220px;font-size:14px;color:rgb(20,180,60);background:#fff;'; "
         "document.body.appendChild(s); })()",
         f"{rm}('c_sem')", "semantic_color", False),
        ("canary_unlabeled_control", "ui.unlabeled_control",
         "(() => { const b = document.createElement('button'); b.id='c_ul'; "
         "b.style.cssText='position:fixed;left:20px;top:240px;width:32px;height:32px;'; "
         "document.body.appendChild(b); })()",
         f"{rm}('c_ul')", "unlabeled_controls", False),
        ("canary_svg_text_overlap", "svg.text_overlap",
         "(() => { const svg = document.querySelector('svg.chart-svg'); if (!svg) return; "
         "const ns = 'http://www.w3.org/2000/svg'; "
         "for (const [k,t] of [['1','100.00'],['2','100.50']]) { "
         "const tx = document.createElementNS(ns,'text'); tx.id='c_sv_'+k; "
         "tx.setAttribute('x','120'); tx.setAttribute('y','120'); tx.textContent=t; "
         "svg.appendChild(tx); } })()",
         f"(() => {{ {rm}('c_sv_1'); {rm}('c_sv_2'); }})()", "svg_text", False),
        ("canary_reduced_motion", "motion.reduced",
         "(() => { const st = document.createElement('style'); st.id='c_rm_st'; "
         "st.textContent='@keyframes c_spin{from{opacity:.5}to{opacity:1}} "
         "#c_rm_el{animation:c_spin 2s linear infinite !important;}'; "
         "const d = document.createElement('div'); d.id='c_rm_el'; d.textContent='anim'; "
         "d.style.cssText='position:fixed;left:20px;top:280px;width:40px;height:20px;'; "
         "document.head.appendChild(st); document.body.appendChild(d); })()",
         f"(() => {{ {rm}('c_rm_el'); {rm}('c_rm_st'); }})()", "reduced_motion", True),
        ("canary_semantic_placeholder", "semantic.placeholder_text",
         "(() => { const s = document.createElement('span'); s.id='c_sp'; "
         "s.textContent='收益 NaN% (undefined)'; "
         "s.style.cssText='position:fixed;left:20px;top:300px;font-size:13px;color:#000;background:#fff;'; "
         "document.body.appendChild(s); })()",
         f"{rm}('c_sp')", "semantic_integrity", False),
        ("canary_semantic_empty_chart", "semantic.domain_integrity",
         "(() => { const svg = document.querySelector('svg.chart-svg'); if (!svg) return; "
         "window.__c_saved_svg = Array.from(svg.childNodes); while (svg.firstChild) svg.removeChild(svg.firstChild); })()",
         "(() => { const svg = document.querySelector('svg.chart-svg'); "
         "if (svg && Array.isArray(window.__c_saved_svg)) { "
         "for (const n of window.__c_saved_svg) svg.appendChild(n); delete window.__c_saved_svg; } })()",
         "semantic_integrity", False),
        ("canary_error_surface_leak", "semantic.error_hygiene",
         "(() => { const el = document.querySelector('[data-id=\"app.toast\"]'); "
         "const tx = document.querySelector('[data-test=\"toast.text\"]'); "
         "if (!el || !tx) return; window.__c_toast_prev = {hidden: el.hidden, text: tx.textContent}; "
         "tx.textContent = 'RuntimeError: Traceback (most recent call last): File \"srv.py\"'; "
         "el.hidden = false; })()",
         "(() => { const el = document.querySelector('[data-id=\"app.toast\"]'); "
         "const tx = document.querySelector('[data-test=\"toast.text\"]'); "
         "if (el && tx && window.__c_toast_prev) { tx.textContent = window.__c_toast_prev.text; "
         "el.hidden = window.__c_toast_prev.hidden; delete window.__c_toast_prev; } })()",
         "semantic_integrity", False),
    ]
    return [_run_canary(app, *c[:5], reduced_motion=c[5]) for c in cases]


def run_audit(*, seed: int = DEFAULT_SEED, lib: Path | None = None,
              with_canaries: bool = True, shots_dir: Path | None = None,
              update_baseline: bool = False, profile: str = "audit",
              report_path: Path | None = None, quiet: bool = False) -> dict[str, Any]:
    started = time.perf_counter()
    if lib is None:
        try:
            lib = Path(resolve_resource_lib(None))
        except SystemExit as exc:
            return {"ok": False, "exit": EXIT_ENV, "env_reason": str(exc),
                    "scenes": [], "canaries": [], "findings": []}

    scenes: list[dict[str, Any]] = []
    canaries: list[dict[str, Any]] = []
    env_reason: str | None = None
    try:
        with uiapp.App(resource_lib=lib, seed=seed, window_size=(1440, 900),
                       timeout=60.0, headless=True) as app:
            app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=15.0)
            app.wait_until(lambda: not app.eval_js("document.querySelector('[data-id=\"train.start\"]').disabled"),
                           timeout=15.0)
            time.sleep(0.2)

            # 1) 桌面首页 日/夜
            _set_viewport(app, 1440, 900)
            _ensure_theme(app, "day")
            scenes.append(_scan_scene(app, "desktop_home_day", shots_dir=shots_dir))
            _ensure_theme(app, "night")
            scenes.append(_scan_scene(app, "desktop_home_night", shots_dir=shots_dir))

            # 2) 桌面设置 日/夜
            app.click("nav.settings")
            app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "settings", timeout=6.0)
            time.sleep(0.15)
            scenes.append(_scan_scene(app, "desktop_settings_night", shots_dir=shots_dir))
            _ensure_theme(app, "day")
            scenes.append(_scan_scene(app, "desktop_settings_day", shots_dir=shots_dir))

            # 3) 窄屏（392×851）首页 + 设置
            _set_viewport(app, 392, 851, mobile=True)
            _ensure_theme(app, "night")
            scenes.append(_scan_scene(app, "narrow_settings_night", shots_dir=shots_dir))
            app.click("nav.home")
            app.wait_until(lambda: app.eval_js("document.body.dataset.screen") == "home", timeout=6.0)
            time.sleep(0.15)
            _ensure_theme(app, "day")
            scenes.append(_scan_scene(app, "narrow_home_day", shots_dir=shots_dir))

            # 4) 切回桌面开局 → 推两根 → 真实买一笔 → 扫描实战屏（桌面日/夜 + 减动效 + 平板 1363×780 日/夜）
            _set_viewport(app, 1440, 900, mobile=False)
            app.click("train.start")
            app.wait_ui_phase("training", screen="live", timeout=15.0)
            app.click("replay.next")
            app.click("replay.next")
            time.sleep(0.35)
            app.click("order.buy")
            app.wait_until(lambda: app.visible("order.submit"), timeout=6.0)
            app.click("order.submit")
            app.wait_until(lambda: not app.visible("order.submit"), timeout=6.0)
            app.click("replay.next")
            time.sleep(0.4)

            _ensure_theme(app, "day")
            scenes.append(_scan_scene(app, "desktop_live_day", shots_dir=shots_dir))

            _ensure_theme(app, "night")
            _set_reduced_motion(app, True)
            scenes.append(_scan_scene(app, "desktop_live_night_reduced",
                                      include_reduced_motion=True, shots_dir=shots_dir))
            _set_reduced_motion(app, False)

            if with_canaries:
                canaries = run_canaries(app)

            _set_viewport(app, 1363, 780)
            _ensure_theme(app, "day")
            scenes.append(_scan_scene(app, "tablet_live_day", shots_dir=shots_dir))
            _ensure_theme(app, "night")
            scenes.append(_scan_scene(app, "tablet_live_night", shots_dir=shots_dir))

            # 5) 结束并结算 → 扫描结算屏日/夜
            _set_viewport(app, 1440, 900)
            app.click("session.finish")
            app.wait_until(lambda: app.visible("confirm.settle"), timeout=6.0)
            app.click("confirm.settle")
            app.wait_ui_phase("reviewing", screen="settle", timeout=10.0)
            time.sleep(0.3)
            scenes.append(_scan_scene(app, "desktop_settle_night", shots_dir=shots_dir))
            _ensure_theme(app, "day")
            scenes.append(_scan_scene(app, "desktop_settle_day", shots_dir=shots_dir))
    except Exception as exc:                      # noqa: BLE001
        env_reason = f"{type(exc).__name__}: {exc}"

    all_findings = [f for sc in scenes for f in sc["findings"]]
    total_measured = sum(int(sc["measured"]) for sc in scenes)
    total_skipped = sum(int(sc["skipped"]) for sc in scenes)
    probe_totals: dict[str, int] = {}
    for sc in scenes:
        for k, v in (sc.get("by_probe") or {}).items():
            probe_totals[k] = probe_totals.get(k, 0) + int(v)

    if update_baseline and env_reason is None:
        baseline_mod.save(all_findings, profile=profile)

    base = baseline_mod.load(profile=profile)
    ratchet = baseline_mod.diff(all_findings, base)

    missed_canaries = [c for c in canaries if not c["caught"]]
    high_findings = [f for f in all_findings if f.get("severity") == probe_mod.HIGH]
    new_findings = ratchet["new"]

    if env_reason:
        code, ok = EXIT_ENV, False
    elif missed_canaries or new_findings or total_measured == 0:
        code, ok = EXIT_RED, False
    else:
        code, ok = EXIT_OK, True

    report = {
        "version": "1.0",
        "ok": ok,
        "exit": code,
        "env_reason": env_reason,
        "duration_s": round(time.perf_counter() - started, 2),
        "seed": seed,
        "profile": profile,
        "summary": {
            "scenes": len(scenes),
            "measured": total_measured,
            "skipped": total_skipped,
            "findings_total": len(all_findings),
            "findings_high": len(high_findings),
            "ratchet_new": len(new_findings),
            "ratchet_still": len(ratchet["still"]),
            "ratchet_fixed": len(ratchet["fixed"]),
            "canaries_total": len(canaries),
            "canaries_caught": len(canaries) - len(missed_canaries),
            "by_probe": probe_totals,
        },
        "ratchet": ratchet,
        "canaries": canaries,
        "scenes": scenes,
    }
    if report_path is not None:
        write_json_atomic(report_path, report)
    if not quiet:
        s = report["summary"]
        print(
            f"[ux-audit] exit={code} scenes={s['scenes']} measured={s['measured']} "
            f"findings={s['findings_total']} (high={s['findings_high']}) "
            f"ratchet(new={s['ratchet_new']} still={s['ratchet_still']} fixed={s['ratchet_fixed']}) "
            f"canaries={s['canaries_caught']}/{s['canaries_total']} ({report['duration_s']}s)",
            flush=True,
        )
        if env_reason:
            print(f"[ux-audit] ENV_FAIL: {env_reason}", flush=True)
        for item in new_findings[:15]:
            print(f"  [NEW/{item['severity']}] {item.get('scene')} {item['probe']} @ {item['where']}: {item['detail']}",
                  flush=True)
        for c in missed_canaries:
            print(f"  [CANARY_MISSED] {c['name']} expect={c['expect']} err={c.get('error')}", flush=True)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="掘金鼠 12 维定量体验审计与金丝雀自证")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--lib", default=None, help="显式资源库目录")
    ap.add_argument("--canaries", action="store_true", help="运行 13 条实时 DOM 变异金丝雀")
    ap.add_argument("--no-canaries", dest="canaries", action="store_false")
    ap.set_defaults(canaries=True)
    ap.add_argument("--shots", default=None, help="保存各场景截图的目录")
    ap.add_argument("--update-baseline", action="store_true", help="刷新 analysis/ux/baselines/audit.json")
    ap.add_argument("--profile", default="audit")
    ap.add_argument("--report", default=str(REPORT_DEFAULT), help="JSON 报告落点")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    lib_path = Path(args.lib) if args.lib else None
    shots_dir = Path(args.shots) if args.shots else None
    report_path = Path(args.report) if args.report else None
    res = run_audit(seed=args.seed, lib=lib_path, with_canaries=args.canaries,
                    shots_dir=shots_dir, update_baseline=args.update_baseline,
                    profile=args.profile, report_path=report_path, quiet=args.quiet)
    return int(res["exit"])


if __name__ == "__main__":
    raise SystemExit(main())

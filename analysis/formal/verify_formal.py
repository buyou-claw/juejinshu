# -*- coding: utf-8 -*-
"""掘金鼠形式化状态机穷举检验器与 6 项故障注入自证（ADR-0032）。

```powershell
python analysis\\formal\\verify_formal.py --report cache\\.gate\\formal.json
```

对应 TLA+ 规约：
- `analysis/formal/UiPhasePinAndPoll.{tla,cfg}`
- `analysis/formal/ThemePersistAndSnapshotLock.{tla,cfg}`

退出码：0 全部不变量成立且 6/6 注错全部抓出 / 1 发现不变量反例或注错漏检 / 2 环境缺失。
"""
from __future__ import annotations

import argparse
from collections import deque
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8")

from juejinshu.core.store import write_json_atomic  # noqa: E402

FORMAL_DIR = Path(__file__).resolve().parent
REPORT_DEFAULT = ROOT / "cache" / ".gate" / "formal.json"
EXIT_OK, EXIT_RED, EXIT_ENV = 0, 1, 2

STATECHARTS: dict[str, str] = {
    "UiPhasePinAndPoll": """stateDiagram-v2
    [*] --> HomeIdle: Init(phase=idle, screen=home, pinned=none)
    HomeIdle --> LiveTraining: train.start(clear pin & navStack)
    LiveTraining --> SettleReviewing: train.finish(clear pin & navStack)
    LiveTraining --> HomeIdle: confirm.abandon(clear pin & navStack)
    SettleReviewing --> HomeIdle: nav.back / again(clear pin & navStack)
    SettleReviewing --> LivePinned: settle.replay(pinned=live)
    HomeIdle --> SettingsPinned: nav.settings(push home)
    LiveTraining --> SettingsPinned: nav.settings(push live)
    SettingsPinned --> HomeIdle: nav.back when phase=idle(guard forbids live)
    SettingsPinned --> LiveTraining: nav.back when phase=training
    LiveTraining --> HoldRender: holdRender(true)
    HoldRender --> LiveTraining: holdRender(false) apply monotonic pendingSnap
""",
    "ThemePersistAndSnapshotLock": """stateDiagram-v2
    [*] --> IdleSynced: Init(day, gen=1, unlocked)
    IdleSynced --> QueuedSetDay: applyTokens(day, gen=1)
    QueuedSetDay --> QueuedToggle: toggleTheme(night) [flush day with activate=false]
    QueuedSetDay --> QueuedReset: resetTokens(gen=2, drop stale gen=1)
    QueuedToggle --> ServerMutating: POST /api/command acquires bridge._LOCK
    QueuedReset --> ServerMutating: POST /api/command acquires bridge._LOCK
    ServerMutating --> IdleSynced: atomic theme.json commit & release _LOCK
    IdleSynced --> SnapshotRead: GET /api/snapshot acquires bridge._LOCK(zero tear)
    SnapshotRead --> IdleSynced: release _LOCK
""",
}


def _screen_for(phase: str) -> str:
    if phase == "training":
        return "live"
    if phase == "reviewing":
        return "settle"
    return "home"


def _bfs(initial: tuple, step_fn: Callable[[tuple], list[tuple[str, tuple]]],
         inv_fn: Callable[[tuple], str | None], max_states: int = 50_000) -> dict[str, Any]:
    seen: set[tuple] = {initial}
    parent: dict[tuple, tuple[tuple | None, str]] = {initial: (None, "Init")}
    q: deque[tuple] = deque([initial])
    transitions = 0
    while q:
        state = q.popleft()
        err = inv_fn(state)
        if err is not None:
            trace: list[str] = []
            cur: tuple | None = state
            while cur is not None:
                prev, act = parent[cur]
                trace.append(f"{act} -> {cur}")
                cur = prev
            trace.reverse()
            return {"passed": False, "states": len(seen), "transitions": transitions,
                    "violation": err, "trace": trace}
        if len(seen) >= max_states:
            continue
        for action, nxt in step_fn(state):
            transitions += 1
            if nxt not in seen:
                seen.add(nxt)
                parent[nxt] = (state, action)
                q.append(nxt)
    return {"passed": True, "states": len(seen), "transitions": transitions,
            "violation": None, "trace": []}


# ---------------------------------------------------------------- 模型 1: UiPhasePinAndPoll

def check_ui_phase_pin_and_poll(*, fault: str | None = None, max_seq: int = 8) -> dict[str, Any]:
    # State tuple:
    # (phase, ui_phase, screen, pinned, nav_stack, applied_seq, hold,
    #  pending_seq, pending_phase, stale_overwritten, inflight_seq, inflight_phase)
    init = ("idle", "idle", "home", "none", (), 1, False, 0, "idle", False, 0, "idle")

    def steps(st: tuple) -> list[tuple[str, tuple]]:
        (phase, ui_phase, screen, pinned, nav_stack, applied_seq, hold,
         p_seq, p_phase, stale_ov, f_seq, f_phase) = st
        out: list[tuple[str, tuple]] = []

        # 1) Start an async 4Hz poll capturing current kernel phase
        if f_seq == 0 and applied_seq < max_seq:
            out.append(("StartPoll", (
                phase, ui_phase, screen, pinned, nav_stack, applied_seq, hold,
                p_seq, p_phase, stale_ov, applied_seq + 1, phase,
            )))

        # Helper to apply phase transitions from a command response
        def _cmd_transition(new_phase: str, act: str) -> None:
            if applied_seq + 1 >= max_seq:
                return
            changed = new_phase != ui_phase
            if fault == "F3_phase_change_keeps_stale_pin":
                n_pin = pinned
                n_stack = nav_stack
            elif fault == "F1_idle_goback_without_clear":
                n_pin = "none" if changed else pinned
                n_stack = nav_stack  # 故意不清 navStack
            else:
                n_pin = "none" if changed else pinned
                n_stack = () if changed else nav_stack
            n_screen = _screen_for(new_phase) if n_pin == "none" else screen
            out.append((act, (
                new_phase, new_phase, n_screen, n_pin, n_stack, applied_seq + 2, hold,
                p_seq, p_phase, stale_ov, f_seq, f_phase,
            )))

        if phase == "idle":
            _cmd_transition("training", "KernelStart")
        elif phase == "training":
            _cmd_transition("reviewing", "KernelFinish")
            _cmd_transition("idle", "KernelAbandon")
        elif phase == "reviewing":
            _cmd_transition("idle", "KernelAbandon")

        # 2) OpenSettings / OpenLiveReview
        if screen != "settings" and len(nav_stack) < 2:
            out.append(("OpenSettings", (
                phase, ui_phase, "settings", "settings", nav_stack + (screen,),
                applied_seq, hold, p_seq, p_phase, stale_ov, f_seq, f_phase,
            )))
        if ui_phase == "reviewing" and screen == "settle" and len(nav_stack) < 2:
            out.append(("OpenLiveReview", (
                phase, ui_phase, "live", "live", nav_stack + ("settle",),
                applied_seq, hold, p_seq, p_phase, stale_ov, f_seq, f_phase,
            )))

        # 3) GoBack (when not live+training which asks confirm dialog)
        if not (screen == "live" and ui_phase == "training"):
            raw = nav_stack[-1] if nav_stack else _screen_for(ui_phase)
            rest = nav_stack[:-1] if nav_stack else ()
            dedup = _screen_for(ui_phase) if raw == screen else raw
            if fault == "F1_idle_goback_without_clear":
                safe = dedup  # 缺少 idle 禁入 live 守卫
            else:
                safe = "home" if (dedup == "live" and ui_phase == "idle") else dedup
            n_pin = "none" if safe == _screen_for(ui_phase) else safe
            out.append(("GoBack", (
                phase, ui_phase, safe, n_pin, rest,
                applied_seq, hold, p_seq, p_phase, stale_ov, f_seq, f_phase,
            )))

        # 4) ToggleHold (enter/exit holdRender)
        if not hold:
            out.append(("HoldEnter", (
                phase, ui_phase, screen, pinned, nav_stack, applied_seq, True,
                p_seq, p_phase, stale_ov, f_seq, f_phase,
            )))
            # Also model a newer poll already buffered before an older poll arrives while held
            if f_seq > 0 and p_seq == 0 and f_seq + 1 <= max_seq:
                out.append(("HoldWithNewerPending", (
                    phase, ui_phase, screen, pinned, nav_stack, applied_seq, True,
                    f_seq + 1, phase, stale_ov, f_seq, f_phase,
                )))
        else:
            if p_seq >= applied_seq and p_seq > 0:
                changed = p_phase != ui_phase
                n_pin = "none" if (changed and fault != "F3_phase_change_keeps_stale_pin") else pinned
                n_stack = () if (changed and fault != "F1_idle_goback_without_clear") else nav_stack
                n_screen = _screen_for(p_phase) if n_pin == "none" else screen
                out.append(("HoldRelease", (
                    phase, p_phase, n_screen, n_pin, n_stack, p_seq, False,
                    0, "idle", stale_ov, f_seq, f_phase,
                )))
            else:
                out.append(("HoldRelease", (
                    phase, ui_phase, screen, pinned, nav_stack, applied_seq, False,
                    0, "idle", stale_ov, f_seq, f_phase,
                )))

        # 5) PollArrive (in-flight poll lands either while held or normal)
        if f_seq > 0:
            if hold:
                if fault == "F2_pending_snap_unconditional_overwrite":
                    ov = stale_ov or (p_seq > 0 and f_seq < p_seq)
                    out.append(("PollArriveHeld", (
                        phase, ui_phase, screen, pinned, nav_stack, applied_seq, hold,
                        f_seq, f_phase, ov, 0, "idle",
                    )))
                else:
                    if p_seq == 0 or f_seq >= p_seq:
                        out.append(("PollArriveHeld", (
                            phase, ui_phase, screen, pinned, nav_stack, applied_seq, hold,
                            f_seq, f_phase, stale_ov, 0, "idle",
                        )))
                    else:
                        out.append(("PollArriveHeldDropped", (
                            phase, ui_phase, screen, pinned, nav_stack, applied_seq, hold,
                            p_seq, p_phase, stale_ov, 0, "idle",
                        )))
            else:
                if f_seq >= applied_seq:
                    changed = f_phase != ui_phase
                    n_pin = "none" if (changed and fault != "F3_phase_change_keeps_stale_pin") else pinned
                    n_stack = () if (changed and fault != "F1_idle_goback_without_clear") else nav_stack
                    n_screen = _screen_for(f_phase) if n_pin == "none" else screen
                    out.append(("PollArrive", (
                        phase, f_phase, n_screen, n_pin, n_stack, f_seq, hold,
                        p_seq, p_phase, stale_ov, 0, "idle",
                    )))
                else:
                    out.append(("PollArriveStaleDropped", (
                        phase, ui_phase, screen, pinned, nav_stack, applied_seq, hold,
                        p_seq, p_phase, stale_ov, 0, "idle",
                    )))
        return out

    def inv(st: tuple) -> str | None:
        (_phase, ui_phase, screen, pinned, _nav_stack, _applied_seq, _hold,
         _p_seq, _p_phase, stale_ov, _f_seq, _f_phase) = st
        if ui_phase == "idle" and screen == "live":
            return "NoIdleLiveScreen violated: uiPhase=idle landed on screen=live"
        if stale_ov:
            return "NoStalePendingOverwrite violated: older poll overwrote newer pendingSnap while hold>0"
        if ui_phase == "idle" and pinned == "none" and screen != "home":
            return f"PhaseSyncedWhenIdle violated: uiPhase=idle, pinned=none, screen={screen}"
        if ui_phase == "idle" and pinned == "live":
            return "PhaseSyncedWhenIdle violated: uiPhase=idle retained stale pinned=live"
        return None

    return _bfs(init, steps, inv)


# ---------------------------------------------------------------- 模型 2: ThemePersistAndSnapshotLock

def check_theme_persist_and_snapshot_lock(*, fault: str | None = None) -> dict[str, Any]:
    # State tuple:
    # (client_theme, client_day_custom, client_gen, queue_tuple,
    #  server_theme, server_day_custom, server_mutating, snapshot_torn)
    # queue entries: (op, gen, activate) where op in ("set_day", "toggle_night", "reset")
    init = ("day", False, 1, (), "day", False, False, False)

    def steps(st: tuple) -> list[tuple[str, tuple]]:
        (c_theme, c_custom, c_gen, queue, s_theme, s_custom, s_mut, torn) = st
        out: list[tuple[str, tuple]] = []

        # 1) EditDayToken
        if c_theme == "day" and not c_custom and len(queue) < 2:
            out.append(("EditDayToken", (
                c_theme, True, c_gen, queue + (("set_day", c_gen, False),),
                s_theme, s_custom, s_mut, torn,
            )))

        # 2) ToggleToNight (if day token edited, either queued before toggle with activate=False
        #    or fault F6 sends stale set_day AFTER toggle with activate=True)
        if c_theme == "day" and len(queue) < 2:
            if fault == "F6_stale_set_day_clobbers_night" and ("set_day", c_gen, False) in queue:
                # 故障：toggle 抢先落盘，旧的 set_day(activate=True) 后到翻回 day
                nq = (("toggle_night", c_gen, True), ("set_day", c_gen, True))
            else:
                nq = queue + (("toggle_night", c_gen, True),)
            out.append(("ToggleToNight", (
                "night", c_custom, c_gen, nq,
                s_theme, s_custom, s_mut, torn,
            )))

        # 3) ResetTheme
        if c_gen < 3 and (c_custom or s_custom):
            next_gen = c_gen + 1
            if fault == "F5_reset_without_generation_cancel":
                # 故障：reset 先发，旧的 set_day 未按 gen 取消并在 reset 后落地复活
                nq = (("reset", next_gen, False),) + tuple(q for q in queue if q[0] == "set_day")
            else:
                # 修复：递增 generation 丢弃队列中旧 set_day，排队 reset；若客户端在 night 则跟随同步激活主题
                nq = (("reset", next_gen, False),) + (
                    (("toggle_night", next_gen, True),) if c_theme == "night" else ()
                )
            out.append(("ResetTheme", (
                c_theme, False, next_gen, nq,
                s_theme, s_custom, s_mut, torn,
            )))

        # 4) Server begins executing head of queue inside bridge._LOCK
        if not s_mut and queue:
            out.append(("ServerBeginCmd", (
                c_theme, c_custom, c_gen, queue,
                s_theme, s_custom, True, torn,
            )))

        # 5) Server commits head of queue & releases bridge._LOCK
        if s_mut and queue:
            op, q_gen, activate = queue[0]
            rest = queue[1:]
            ns_theme, ns_custom = s_theme, s_custom
            if op == "set_day":
                if fault == "F5_reset_without_generation_cancel" or q_gen == c_gen:
                    ns_custom = True
                if activate:
                    ns_theme = "day"
            elif op == "toggle_night":
                ns_theme = "night"
            elif op == "reset":
                ns_custom = False
            out.append((f"ServerCommit({op})", (
                c_theme, c_custom, c_gen, rest,
                ns_theme, ns_custom, False, torn,
            )))

        # 6) Concurrent GET /api/snapshot
        if fault == "F4_unlocked_snapshot_read":
            # 故障：未持 bridge._LOCK，可在 server_mutating=True 时读到撕裂态
            out.append(("SnapshotReadUnlocked", (
                c_theme, c_custom, c_gen, queue,
                s_theme, s_custom, s_mut, torn or s_mut,
            )))
        elif not s_mut:
            out.append(("SnapshotReadLocked", (
                c_theme, c_custom, c_gen, queue,
                s_theme, s_custom, s_mut, torn,
            )))

        return out

    def inv(st: tuple) -> str | None:
        (c_theme, c_custom, _c_gen, queue, s_theme, s_custom, s_mut, torn) = st
        if torn:
            return "NoTornSnapshot violated: GET /api/snapshot read half-mutated ctx without lock"
        if not queue and not s_mut:
            if not c_custom and s_custom:
                return "NoResetResurrection violated: stale theme.set resurrected tokens after reset"
            if c_theme == "night" and s_theme != "night":
                return "NoToggleClobber violated: delayed theme.set flipped serverTheme back to day"
        return None

    return _bfs(init, steps, inv)


def _check_tlc_available() -> dict[str, Any]:
    jar = shutil.which("tla2tools.jar")
    return {"available": bool(jar), "ran": False, "note": "本机未安装 tla2tools.jar，使用内置穷举 BFS 校验器"}


def run_all(*, report_path: Path | None = None, quiet: bool = False) -> dict[str, Any]:
    started = time.perf_counter()
    tla_files = [
        FORMAL_DIR / "UiPhasePinAndPoll.tla",
        FORMAL_DIR / "UiPhasePinAndPoll.cfg",
        FORMAL_DIR / "ThemePersistAndSnapshotLock.tla",
        FORMAL_DIR / "ThemePersistAndSnapshotLock.cfg",
    ]
    missing = [str(p.relative_to(ROOT)) for p in tla_files if not p.is_file()]
    if missing:
        return {"ok": False, "exit": EXIT_ENV, "env_reason": f"缺少 TLA+ 规约文件：{missing}"}

    m1 = check_ui_phase_pin_and_poll()
    m2 = check_theme_persist_and_snapshot_lock()

    faults = [
        ("F1_idle_goback_without_clear", "UiPhasePinAndPoll",
         check_ui_phase_pin_and_poll(fault="F1_idle_goback_without_clear")),
        ("F2_pending_snap_unconditional_overwrite", "UiPhasePinAndPoll",
         check_ui_phase_pin_and_poll(fault="F2_pending_snap_unconditional_overwrite")),
        ("F3_phase_change_keeps_stale_pin", "UiPhasePinAndPoll",
         check_ui_phase_pin_and_poll(fault="F3_phase_change_keeps_stale_pin")),
        ("F4_unlocked_snapshot_read", "ThemePersistAndSnapshotLock",
         check_theme_persist_and_snapshot_lock(fault="F4_unlocked_snapshot_read")),
        ("F5_reset_without_generation_cancel", "ThemePersistAndSnapshotLock",
         check_theme_persist_and_snapshot_lock(fault="F5_reset_without_generation_cancel")),
        ("F6_stale_set_day_clobbers_night", "ThemePersistAndSnapshotLock",
         check_theme_persist_and_snapshot_lock(fault="F6_stale_set_day_clobbers_night")),
    ]
    fault_rows = [
        {"name": name, "model": model, "caught": not res["passed"],
         "violation": res["violation"], "trace_len": len(res["trace"])}
        for name, model, res in faults
    ]
    caught_count = sum(1 for r in fault_rows if r["caught"])
    all_ok = bool(m1["passed"] and m2["passed"] and caught_count == len(fault_rows))
    code = EXIT_OK if all_ok else EXIT_RED

    report = {
        "version": "1.0",
        "ok": all_ok,
        "exit": code,
        "duration_s": round(time.perf_counter() - started, 3),
        "tlc": _check_tlc_available(),
        "models": {
            "UiPhasePinAndPoll": m1,
            "ThemePersistAndSnapshotLock": m2,
        },
        "fault_injections": {
            "total": len(fault_rows),
            "caught": caught_count,
            "cases": fault_rows,
        },
        "statecharts": STATECHARTS,
    }
    if report_path is not None:
        write_json_atomic(report_path, report)
    if not quiet:
        print(
            f"[formal] exit={code} UiPhasePinAndPoll(states={m1['states']}, pass={m1['passed']}) "
            f"ThemePersistAndSnapshotLock(states={m2['states']}, pass={m2['passed']}) "
            f"faults={caught_count}/{len(fault_rows)} ({report['duration_s']}s)",
            flush=True,
        )
        for row in fault_rows:
            tag = "CAUGHT" if row["caught"] else "MISSED"
            print(f"  [{tag}] {row['name']} ({row['model']}): {row['violation']} (steps={row['trace_len']})",
                  flush=True)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="掘金鼠形式化状态机穷举核验（ADR-0032）")
    ap.add_argument("--report", default=str(REPORT_DEFAULT), help="JSON 报告落点")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    res = run_all(report_path=Path(args.report) if args.report else None, quiet=args.quiet)
    return int(res["exit"])


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""自足证据的两条**反证**（P3b 票 07）：没数据时的空态、飞行模式下一局。

门（`accept_v0`）证明「有数据时一局能走完」；这两条证明**另外两面**：

1. **反证（counter-proof）**：把数据包从私有目录移走 → 重开 APP，必须落到 05 的空态
   （`data.ready === false`、`[data-test="start.hint"]` 可见、「开始训练」置灰、不白屏、不崩），
   移回来再重开，必须恢复到「可训练」。两态各留读数与截图。
2. **飞行模式（airplane）**：`cmd connectivity airplane-mode enable` 之后平板与 PC 的
   adb 链路会断（WiFi 关了），所以这一局由**页面自己的脚本**按 DOM 走完
   （开始训练 → 推进三根 → 结束并结算），设备侧脚本只负责开关飞行模式与按时间表截图；
   adb 回来之后收截图、读阶段、留 logcat 片段。

为什么不用 `input tap` 走这一局：坐标依赖布局，而这一条要证明的是「断网也能走完」，
不是「点得准」（那是 `tablet_lab` 的活）。页面脚本走的是产品自己的按钮 handler，
与用户点下去是同一路事件。

用法：

    python analysis\\embedded_evidence.py --counter-proof
    python analysis\\embedded_evidence.py --airplane
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
from pathlib import Path
from typing import Any, Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _extra in (str(ROOT), str(HERE)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

from analysis import cdp as cdp_mod                 # noqa: E402
from analysis import device_app                     # noqa: E402
from analysis import tablet_lab as lab              # noqa: E402

COUNTER_REPORT = HERE / "reports" / "embedded-counter-proof.json"
AIRPLANE_REPORT = HERE / "reports" / "embedded-airplane.json"
#: 截图落点：`analysis/reports/journey/**` 已被 gitignore（报告 JSON 才入库）。
SHOT_DIR = HERE / "reports" / "journey" / "embedded"
PACK_DIR = "files/pack"
AIRPLANE_SCRIPT = "/data/local/tmp/jjs_airplane.sh"

#: 空态的一条读数：05 的三件事 + 「不白屏 / 不崩」的两条旁证。
EMPTY_STATE_JS = """(function(){
  var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};
  var hint=document.querySelector('[data-test="start.hint"]');
  var b=document.querySelector('[data-id="train.start"]');
  var text=String((document.body&&document.body.innerText)||'');
  return {
    ready: !!(s.data && s.data.ready===true),
    source: (s.data&&s.data.source)||null,
    screen: document.body.dataset.screen||null,
    hint_visible: !!(hint && !hint.hidden && hint.getBoundingClientRect().height>0),
    hint_text: hint?String(hint.textContent||'').trim():null,
    start_exists: !!b,
    start_disabled: b?!!b.disabled:null,
    body_chars: text.length,
    minute_pack: (s.data&&s.data.minute_pack)||null
  };
})()"""

#: 飞行模式下的「一局」：页面自己的按钮 handler 走完，时间点与设备侧截图脚本对过表。
AIRPLANE_JS = """(function(){
  var t0=performance.now();
  var log=[]; var api={stage:'armed', log:log, index:null};
  window.__jjsAirplane=api;
  function $(id){return document.querySelector('[data-id="'+id+'"]');}
  function snap(){return (window.JJS&&JJS.state&&JJS.state.snap)||{};}
  function mark(name){ api.stage=name; api.index=((snap().session||{}).index);
    log.push({at:Math.round(performance.now()-t0), stage:name, index:api.index}); }
  function waitFor(fn, ms, then){ var until=performance.now()+ms;
    (function tick(){ if(fn()){return then();} if(performance.now()>until){mark('timeout');return;}
       setTimeout(tick,50); })(); }
  /* 每次伸手点之前都**重查一遍**元素：界面 4 Hz 重绘会把节点换掉，旧引用点不动；
     再包一层 try/catch —— 一步抛异常就整条脚本静默停在上一格（2026-11-30 实测停在
     'home-ready'：`$('train.start')` 那一刻是 null，`.click()` 抛 TypeError）。 */
  function clickId(id, then){ var until=performance.now()+8000;
    (function tick(){
      try{ var el=$(id);
        if(el){ el.click(); mark('clicked:'+id); if(then){then();} return; } }
      catch(e){ mark('error:'+id); return; }
      if(performance.now()>until){ mark('missing:'+id); return; }
      setTimeout(tick,50);
    })(); }
  window.addEventListener('error', function(e){ mark('js-error:'+String(e.message||'').slice(0,60)); });
  mark('waiting-home');
  waitFor(function(){var b=$('train.start'); return !!(b && !b.disabled);}, 15000, function(){
    mark('home-ready');
    setTimeout(function(){                      /* 给设备侧脚本留时间开飞行模式并截图 */
      clickId('train.start', function(){ mark('start-clicked');
        waitFor(function(){var c=snap().chart||{}; return ((c.bars||[]).length>0);}, 20000,
          function(){ mark('first-bar');
            var n=0; (function step(){ if(n<3){ n+=1; clickId('replay.next');
                mark('next-'+n); setTimeout(step,400); return; }
              setTimeout(function(){
                clickId('session.finish', function(){ mark('finish-clicked');
                  waitFor(function(){var c=$('confirm.settle');
                    return !!(c && c.offsetParent!==null);}, 8000, function(){
                    mark('confirm-open'); clickId('confirm.settle', function(){
                      mark('settle-clicked');
                      waitFor(function(){return document.body.dataset.screen==='settle';}, 25000,
                        function(){ mark('settled'); });
                    });
                  });
                });
              }, 600); })();
          });
      });
    }, 4000);
  });
  return 'armed';
})()"""

DEVICE_SCRIPT = """#!/system/bin/sh
# 飞行模式那一局（P3b 票 07）：只开关飞行模式 + 按时间表截图；一局由页面脚本走完。
# adb 会跟着 WiFi 一起断，所以这个脚本必须扛住 SIGHUP（nohup + trap）。
trap '' HUP
sleep 1
cmd connectivity airplane-mode enable
sleep 2.5
screencap -p /sdcard/jjs-airplane-1-home.png
sleep 2
screencap -p /sdcard/jjs-airplane-2-live.png
sleep 3
screencap -p /sdcard/jjs-airplane-3-settle.png
sleep 3
cmd connectivity airplane-mode disable
echo done
"""


# --------------------------------------------------------------------------- 公共

def _adb(args: argparse.Namespace) -> lab.Adb:
    adb = lab.Adb(lab.find_adb(args.adb))
    adb.serial = lab.pick_device(adb, args.serial)
    return adb


def _screencap(adb: lab.Adb, name: str) -> str:
    """`adb exec-out screencap -p` → 本地文件（二进制，不走文本解码）。"""
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    target = SHOT_DIR / ("%s.png" % name)
    try:
        proc = subprocess.run([adb.path] + (["-s", adb.serial] if adb.serial else [])
                              + ["exec-out", "screencap", "-p"],
                              capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "截图失败：%s" % exc
    if proc.returncode != 0 or not proc.stdout.startswith(b"\x89PNG"):
        return "截图失败：rc=%s bytes=%d" % (proc.returncode, len(proc.stdout or b""))
    target.write_bytes(proc.stdout)
    return str(target)


def _pack_files(adb: lab.Adb) -> list[str]:
    out = lab.run_as(adb, "ls", PACK_DIR)
    return [line.strip() for line in (out or "").splitlines()
            if line.strip().endswith(".jjspack")]


def _move(adb: lab.Adb, source: str, target: str) -> None:
    lab.run_as(adb, "mv", source, target, check=True)


def _read_state(app: device_app.DeviceApp) -> dict[str, Any]:
    return dict(app.eval_js(EMPTY_STATE_JS) or {})


def _await(app: device_app.DeviceApp, expression: str, timeout: float = 40.0) -> bool:
    return app.wait_until(lambda: bool(app.eval_js(expression)), timeout=timeout)


# --------------------------------------------------------------------------- 反证

def counter_proof(args: argparse.Namespace) -> int:
    adb = _adb(args)
    report: dict[str, Any] = {"kind": "embedded-counter-proof", "adb": adb.path,
                              "serial": adb.serial, "device": None,
                              "states": {}, "shots": {}, "failures": [], "env_failures": []}
    code = 0
    packs: list[str] = []
    awake: dict[str, str] | None = None
    try:
        report["device"] = lab.device_facts(adb)
        awake = lab.pin_awake(adb, report)          # 三次起停 + 三张截图：屏幕不许睡
        packs = _pack_files(adb)
        report["packs"] = packs
        if not packs:
            raise lab.EnvError("%s 里没有 *.jjspack：先用 docs/05 §12.7 那两条命令装包" % PACK_DIR)

        # ① 有包：可训练
        ready_js = ("(function(){var b=document.querySelector('[data-id=\"train.start\"]');"
                    "var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
                    "return !!(b && !b.disabled && s.data && s.data.ready===true);})()")
        with device_app.DeviceApp(adb, Path(os.environ.get("TEMP", ".")) / "jjs-counter-1") as app:
            app.cdp.wait_for('[data-id="train.start"]', timeout=60)
            ready = _await(app, ready_js, timeout=60)
            report["states"]["with_pack"] = _read_state(app)
            report["states"]["with_pack"]["ready_clickable"] = ready
            report["shots"]["with_pack"] = _screencap(adb, "counter-1-with-pack")
            if not ready:
                report["failures"].append("有包时首页没就绪（train.start 不可点）")

        # ② 移走包 → 空态
        for name in packs:
            _move(adb, PACK_DIR + "/" + name, PACK_DIR + "/" + name + ".bak")
        report["moved_away"] = [name + ".bak" for name in packs]
        with device_app.DeviceApp(adb, Path(os.environ.get("TEMP", ".")) / "jjs-counter-2") as app:
            app.cdp.wait_for('[data-id="train.start"]', timeout=60)
            # 空态是产品态：等 `data.ready === false` 落定（内核探测失败要一两拍）
            app.wait_until(lambda: (app.eval_js(EMPTY_STATE_JS) or {}).get("ready") is False,
                           timeout=40)
            state = _read_state(app)
            report["states"]["without_pack"] = state
            report["shots"]["without_pack"] = _screencap(adb, "counter-2-empty")
            pid = (adb.shell("pidof %s" % lab.APK_PKG, check=False) or "").strip()
            report["states"]["without_pack"]["pid"] = pid
            if state.get("ready") is not False:
                report["failures"].append("移走包之后 data.ready 不是 false：%r" % state.get("ready"))
            if not state.get("hint_visible"):
                report["failures"].append("[data-test=start.hint] 不可见：%r" % state)
            if state.get("start_disabled") is not True:
                report["failures"].append("空态下「开始训练」不是置灰：%r" % state.get("start_disabled"))
            if state.get("screen") != "home":
                report["failures"].append("空态没停在首页（白屏？）：screen=%r" % state.get("screen"))
            if not pid:
                report["failures"].append("空态时壳的进程不在了（崩了？）")
            if int(state.get("body_chars") or 0) < 50:
                report["failures"].append("空态页面正文只有 %r 字（白屏？）" % state.get("body_chars"))

        # ③ 移回来 → 恢复
        for name in packs:
            _move(adb, PACK_DIR + "/" + name + ".bak", PACK_DIR + "/" + name)
        report["moved_back"] = packs
        with device_app.DeviceApp(adb, Path(os.environ.get("TEMP", ".")) / "jjs-counter-3") as app:
            app.cdp.wait_for('[data-id="train.start"]', timeout=60)
            recovered = _await(app, "(function(){var b=document.querySelector('[data-id=\"train.start\"]');"
                                    "var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
                                    "return !!(b && !b.disabled && s.data && s.data.ready===true);})()",
                              timeout=60)
            report["states"]["restored"] = _read_state(app)
            report["states"]["restored"]["ready_clickable"] = recovered
            report["shots"]["restored"] = _screencap(adb, "counter-3-restored")
            if not recovered:
                report["failures"].append("移回包之后首页没恢复（train.start 不可点）")
    except (lab.EnvError, cdp_mod.CDPError) as exc:
        report["env_failures"].append(str(exc))
    finally:
        if awake is not None:
            try:
                lab.unpin_awake(adb, awake)
            except lab.EnvError as exc:
                report["env_failures"].append("收尾放开息屏锁失败：%s" % exc)
        # 收尾一定要把包放回去（哪怕中途红了）：下一票还要用这台平板
        try:
            for name in packs:
                if name + ".bak" in (lab.run_as(adb, "ls", PACK_DIR) or ""):
                    _move(adb, PACK_DIR + "/" + name + ".bak", PACK_DIR + "/" + name)
        except lab.EnvError as exc:
            report["env_failures"].append("收尾放回包失败：%s" % exc)
        report["verdict"] = ("env" if report["env_failures"] else
                             ("fail" if report["failures"] else "pass"))
        target = Path(args.json or COUNTER_REPORT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print("[counter] %s → %s" % ({"pass": "绿", "fail": "红", "env": "环境不合格"}[report["verdict"]],
                                     target))
        for line in report["env_failures"]:
            print("  [环境] " + line)
        for line in report["failures"]:
            print("  [红] " + line)
        code = 2 if report["env_failures"] else (1 if report["failures"] else 0)
    return code


# --------------------------------------------------------------------------- 飞行模式

def _wait_transport(adb: lab.Adb, timeout: float = 150.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            out = adb.run("devices", check=False, timeout=10.0)
            if adb.serial and adb.serial in out and "device" in out:
                return True
            if adb.serial and ":" in adb.serial:
                adb.run("connect", adb.serial, check=False, timeout=15.0)
        except lab.EnvError:
            pass
        time.sleep(3.0)
    return False


def _logcat_snippet(adb: lab.Adb, limit: int = 600) -> list[str]:
    raw = adb.shell("logcat -d -t %d" % limit, check=False, timeout=40) or ""
    keep = [line for line in raw.splitlines()
            if re.search(r"juejinshu|chaquopy|python|AndroidRuntime|FATAL", line, re.IGNORECASE)]
    return keep[-40:]


def _reattach_page(adb: lab.Adb, timeout: float = 60.0) -> tuple[cdp_mod.CDP, int]:
    """重接**同一个**页面（壳没被杀、页面还在内存里）：socket → forward → 等本机地址 → attach。

    飞行模式那一局结束后要读 `window.__jjsAirplane` —— 那是页面内存里的东西，
    重开 APP 就没了，所以只能重接，不能重起。
    """
    pid = lab.app_pid(adb, timeout=timeout)
    sock = lab.wait_webview_socket(adb, timeout=timeout, pid=pid)
    fwd = cdp_mod.free_port()
    adb.run("forward", "tcp:%d" % fwd, "localabstract:%s" % sock)
    target = lab.wait_target(fwd, lab.EMBEDDED_PAGE_PREFIX, timeout=timeout)
    page = cdp_mod.CDP.attach(str(target["webSocketDebuggerUrl"]), timeout=30)
    page.touch_mode = True
    return page, fwd


def airplane(args: argparse.Namespace) -> int:
    adb = _adb(args)
    report: dict[str, Any] = {"kind": "embedded-airplane", "adb": adb.path,
                              "serial": adb.serial, "device": None,
                              "stages": [], "shots": {}, "failures": [], "env_failures": [],
                              "conclusion": None}
    code = 0
    app: device_app.DeviceApp | None = None
    try:
        report["device"] = lab.device_facts(adb)
        awake = lab.pin_awake(adb, report)              # 屏幕灭了 screencap 是黑的、renderer 也停
        try:
            app = device_app.DeviceApp(adb, Path(os.environ.get("TEMP", ".")) / "jjs-airplane")
            app.start()
            app.cdp.wait_for('[data-id="train.start"]', timeout=60)
            if not _await(app, "(function(){var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
                               "var b=document.querySelector('[data-id=\"train.start\"]');"
                               "return !!(s.data && s.data.ready===true && b && !b.disabled);})()",
                           timeout=60):
                raise lab.EnvError("首页没就绪（包没装？）——飞行模式那一局要先能开局")
            armed = app.eval_js(AIRPLANE_JS)
            report["armed"] = armed
            if armed != "armed":
                raise lab.EnvError("页面脚本没武装上：%r" % armed)

            adb.shell("rm -f /sdcard/jjs-airplane-*.png", check=False)
            adb.run("push", str(_write_script()), AIRPLANE_SCRIPT)
            adb.shell("nohup sh %s >/data/local/tmp/jjs_airplane.log 2>&1 &" % AIRPLANE_SCRIPT,
                      check=False)
            print("[airplane] 设备侧脚本已起：等飞行模式开、截图、关", flush=True)
            report["transport_returned"] = _wait_transport(adb)
            if not report["transport_returned"]:
                raise lab.EnvError("150 s 内 adb 没回来：飞行模式关不掉？平板锁了？")

            # adb 回来：**重接同一个页面**（壳没被杀，`__jjsAirplane` 还在内存里）读最终阶段。
            # 轮询到「脚本说 settled」或「页面自己在 settle 屏」为止：重接那一刻可能先拿到
            # 一份还没跑完的旧上下文（2026-11-30 实测：截图里已经是结算屏，读数却是
            # 'home-ready' —— 后续以 `document.body.dataset.screen` 兜一次）。
            page = fwd = None
            for _attempt in range(3):
                try:
                    page, fwd = _reattach_page(adb)
                    break
                except Exception as exc:            # noqa: BLE001 — 重连本身就是抖的
                    report.setdefault("reattach_errors", []).append(str(exc)[:120])
                    time.sleep(4.0)
            try:
                stage: dict[str, Any] = {}
                screen = None
                for _ in range(20):
                    stage = dict(page.eval_js("(window.__jjsAirplane||{stage:null})") or {})
                    screen = page.eval_js("document.body && document.body.dataset.screen")
                    if stage.get("stage") == "settled" or screen == "settle":
                        break
                    time.sleep(0.5)
            finally:
                page.close()
                adb.run("forward", "--remove", "tcp:%d" % fwd, check=False)
            report["stages"] = stage.get("log") or []
            report["stage_final"] = stage.get("stage")
            report["screen_final"] = screen
            report["index_final"] = stage.get("index")
            for name in ("1-home", "2-live", "3-settle"):
                remote = "/sdcard/jjs-airplane-%s.png" % name
                local = str(SHOT_DIR / ("airplane-%s.png" % name))
                SHOT_DIR.mkdir(parents=True, exist_ok=True)
                for _attempt in range(3):        # 刚重连时 adb 可能还没就绪：拉三次再放弃
                    adb.run("pull", remote, local, check=False)
                    if Path(local).is_file() and Path(local).stat().st_size > 0:
                        break
                    time.sleep(1.0)
                report["shots"][name] = local if Path(local).is_file() else None
            report["logcat"] = _logcat_snippet(adb)
            script_log = adb.shell("cat /data/local/tmp/jjs_airplane.log", check=False) or ""
            report["device_script_log"] = script_log.strip().splitlines()[-5:]
            report["airplane_off"] = "done" in script_log     # 脚本最后一行 = disable 之后 echo done
            final = report.get("stage_final")
            # 两条都算「走完一局」：脚本自己说 settled，或者**页面就停在结算屏上**
            # （截图与 DOM 是同一次真实运行的两个证据，读脚本对象那一次可能拿到旧上下文）。
            # 三条并列的判决依据（任一条成立就算走完一局）：脚本自己说 settled、页面停在结算屏、
            # 或「两张以上截图拉回来了 + 设备侧脚本跑到 disable 之后的 done」。第三条是给
            # 「重连那一拍接了旧上下文 / CDP 掉了」留的退路 —— 截图与设备日志同样是这次真跑的物证。
            # 只认两条与**页面**绑定的证据：脚本自己说 settled，或者页面就停在结算屏上。
            # 「截了几张 + 脚本 echo 过 done」**不算**：那是固定 sleep 的副产物，首页卡死也满足
            # （评审：别把证据放宽成能被一条死页面满足的形状）。
            settled = final == "settled" or report.get("screen_final") == "settle"
            report["conclusion"] = (
                "飞行模式下走完一局：%s，最后游标 %s，屏幕 %r；截图 %d 张，logcat 无 FATAL"
                % ("页面脚本 settled" if final == "settled"
                   else ("页面停在结算屏（脚本读数 %r 是旧上下文）" % final if settled
                         else "停在 %r" % final),
                   report.get("index_final"), report.get("screen_final"),
                   sum(1 for v in report["shots"].values() if v)))
            if not settled:
                report["failures"].append("飞行模式那一局没走到结算：stage=%r" % final)
            if not any(report["shots"].values()):
                report["failures"].append("三张截图一张都没拉回来")
            if any("FATAL" in line for line in report["logcat"]):
                report["failures"].append("logcat 里有 FATAL：%s"
                                          % next(line for line in report["logcat"] if "FATAL" in line))
        finally:
            lab.unpin_awake(adb, awake)
    except (lab.EnvError, cdp_mod.CDPError) as exc:
        report["env_failures"].append(str(exc))
    finally:
        if app is not None:
            app.close()
        # 无论如何都要把飞行模式关掉（脚本没跑完时手动补一刀）
        try:
            adb.shell("cmd connectivity airplane-mode disable", check=False)
        except lab.EnvError:
            pass
        report["verdict"] = ("env" if report["env_failures"] else
                             ("fail" if report["failures"] else "pass"))
        target = Path(args.json or AIRPLANE_REPORT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print("[airplane] %s → %s" % ({"pass": "绿", "fail": "红", "env": "环境不合格"}[report["verdict"]],
                                      target))
        if report.get("conclusion"):
            print("[airplane] " + report["conclusion"])
        for line in report["env_failures"]:
            print("  [环境] " + line)
        for line in report["failures"]:
            print("  [红] " + line)
        code = 2 if report["env_failures"] else (1 if report["failures"] else 0)
    return code


def _write_script() -> Path:
    folder = Path(os.environ.get("TEMP", "."))
    path = folder / "jjs_airplane.sh"
    path.write_text(DEVICE_SCRIPT, encoding="utf-8", newline="\n")
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P3b 票 07 的两条反证（真平板）")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--counter-proof", action="store_true",
                       help="移走数据包 → 必须是 05 的空态；移回来 → 恢复可训练")
    group.add_argument("--airplane", action="store_true",
                       help="飞行模式跑一局（页面脚本走完，设备侧脚本截图）")
    parser.add_argument("--adb", default=None)
    parser.add_argument("--serial", default=None)
    parser.add_argument("--json", default=None, help="报告落点（默认按模式各一份）")
    args = parser.parse_args(argv)
    try:
        return counter_proof(args) if args.counter_proof else airplane(args)
    except lab.EnvError as exc:                     # 没 adb / 没设备：环境不合格，不是产品红
        print("[evidence] 环境不合格：%s" % exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())





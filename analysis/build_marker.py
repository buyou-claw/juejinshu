# -*- coding: utf-8 -*-
r"""资源库「施工中」标记：一份**跨工作树**共享的状态，门撞上就退 2。

## 治的是什么

1.0.0 期间回填资源库那一小时：另一张票的 `accept_v0` 两次 338 s 全红（`WinError 10061
内核连接被拒`），第三张票的 39 步 5 跑 5 红 —— 事后判定全是环境（库在被重写），但那两次
338 s 是真花掉的。病根不是「库坏了」，是**门不知道库正在被改**，于是把「正在施工」演成
「产品坏了」。这张票让门在开跑之前先问一句「库现在能不能跑」。

## 为什么落在仓库外

标记必须**跨树可见**：A 树在回填共享资源库，B 树的门要能看见同一份标记。写在任何一棵树里
都等于没写（别的树看不见），写进资源库更是把 7 GB 只读数据区弄脏。所以落点是**机器级**状态
目录，按**解析出来的资源库绝对路径**做 key：

```
%LOCALAPPDATA%\juejinshu\build\<sha1(库绝对路径)>.json      # $JJS_BUILD_STATE 可整段覆盖
```

同一个库不管从哪棵树、哪个进程碰，算出来的文件名都一样 —— 这就是「一份标记」。

## 谁写、谁只读

| 工具 | 动不动库 | 写标记 |
|---|---|---|
| `tools/rebuild_lib.py`（回填 / `--clean-quality` 清洗） | 写 | 是 |
| `tools/factor_build.py`（写 `<库>/adjust/factors.json`） | 写 | 是 |
| `tools/scan_lib.py` | **只读**（`open_db(writable=False)`，报告写到 `--report`） | 否 |
| `tools/pack_build.py` | **只读**（读库，写的是 `--out` 指的包） | 否 |

## 三条过期判据（任一成立就不再阻止）

1. **pid 不在了** —— 崩溃 / 被 kill 之后没人删标记，下一次不许被它挡到 12 h；
2. **心跳停了** —— 心跳是标记文件的 mtime（`claim` 里一个守护线程定时 `os.utime`），
   超过 `HEARTBEAT_TTL_S`（10 min）没刷新就当施工者已经不在了；
3. **起始时间超过硬上限** —— `MAX_AGE_S`（12 h）：一次回填最多这么久，超过就是脏标记。

过期不静默：打印「检测到过期标记，已忽略（原因）」再继续跑，别让人以为门在无缘无故地跑。
"""
from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# AGENTS T1：本机控制台是 GBK，这一层会打印中文（「库在施工」/「检测到过期标记」）。
# 与 `accept_v0.main` 同一写法：非 TTY、已被 pytest 换成捕获对象时 reconfigure 可能没有。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")           # type: ignore[union-attr]
    except Exception:                                   # noqa: BLE001 - 不给改就算了
        pass

#: 仓库根：标记**不许**落在这里面（也不许落在资源库里，见模块开头）。
REPO = ROOT

#: 状态目录的整段覆盖（反证与用例靠它隔离）。
STATE_ENV = "JJS_BUILD_STATE"

#: 心跳间隔：`claim` 的守护线程每这么久刷一次标记文件的 mtime。
HEARTBEAT_S = 60.0
#: 心跳阈值：超过这么久没刷新 = 施工者不在了（进程冻住 / 被 kill / pid 被复用）。
HEARTBEAT_TTL_S = 600.0
#: 起始时间硬上限：一次回填最多 12 h，超过就是脏标记（心跳也救不了）。
MAX_AGE_S = 12 * 3600.0

#: 标记文件的键长（sha1 全 40 位；文件名就是它，不掺可读前缀 —— 可读信息在 JSON 里）。
KEY_CHARS = 40

#: 「building」= 生效中；「expired」= 有一条过期判据成立；「idle」= 没有标记。
BUILDING, EXPIRED, IDLE = "building", "expired", "idle"


# --------------------------------------------------------------------------- 落点

def state_dir(env: Mapping[str, str] | None = None) -> Path:
    """机器级状态目录：`$JJS_BUILD_STATE` → `%LOCALAPPDATA%\\juejinshu\\build`。

    POSIX 上退到 `$XDG_STATE_HOME`（缺省 `~/.local/state`）+ `juejinshu/build`：这张票的
    本机是 Windows，但「一份跨树共享的状态」这件事不该只在 Windows 上成立。
    """
    env = os.environ if env is None else env
    raw = str(env.get(STATE_ENV) or "").strip()
    if raw:
        return Path(raw).expanduser()
    if os.name == "nt":
        base = str(env.get("LOCALAPPDATA") or "").strip()
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:                                              # pragma: no cover - 本机是 Windows
        base = str(env.get("XDG_STATE_HOME") or "").strip()
        root = Path(base) if base else Path.home() / ".local" / "state"
    return root / "juejinshu" / "build"


def lib_key(lib: str | os.PathLike[str]) -> str:
    """资源库绝对路径 → 标记文件名（sha1）。**归一化在这里做，只在做一次。**

    `normcase` 在 Windows 上把大小写与斜杠一起抹平，`normpath` 吃掉 `..` 与尾分隔符 ——
    同一个库的几种写法必须落到同一个 key（不然标记只在写它的那棵树里生效）。
    """
    text = os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(lib))))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def marker_path(lib: str | os.PathLike[str], *, env: Mapping[str, str] | None = None) -> Path:
    """某个库的标记文件落点。"""
    return state_dir(env) / ("%s.json" % lib_key(lib))


def command_line(argv: Sequence[str] | None = None) -> str:
    """记录用的命令行：`sys.argv` 原样（带空格的路径引起来，人照着能跑）。

    `subprocess.list2cmdline` 只做引用与转义，不起进程。
    """
    parts = [str(part) for part in (sys.argv if argv is None else argv)]
    return subprocess.list2cmdline(parts) if parts else ""


# --------------------------------------------------------------------------- 值对象

@dataclasses.dataclass(frozen=True)
class BuildMarker:
    """标记的内容：**谁 / 哪个进程 / 什么命令 / 从几点 / 改哪个目录**。"""

    lib: str
    tool: str
    pid: int
    command: str
    started_at: str                      # ISO 8601，带时区
    path: Path | None = None             # 标记文件（读出来的才填）
    heartbeat_age_s: float = 0.0         # 距上一次心跳多久（= mtime 的年龄）
    age_s: float = 0.0                   # 距起始时间多久

    def started_local(self) -> str:
        """「从几点」：本地时间、秒级（`_fmt` 只给人和门看，不参与判定）。"""
        try:
            stamp = datetime.fromisoformat(self.started_at)
        except (TypeError, ValueError):
            return self.started_at or "?"
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone()
        return stamp.strftime("%Y-%m-%d %H:%M:%S")


@dataclasses.dataclass(frozen=True)
class State:
    """一次查询的结论。`kind` 只用 `BUILDING` / `EXPIRED` / `IDLE` 三个值。"""

    kind: str
    marker: BuildMarker | None = None
    reason: str = ""
    path: Path | None = None

    @property
    def blocked(self) -> bool:
        return self.kind == BUILDING


# --------------------------------------------------------------------------- 存活探测

def pid_alive(pid: int) -> bool:
    """这个 pid 还活着吗？**说不清时按活着算**（宁可信它在施工，也不要放一条假红进来）。

    Windows 上不能用 `os.kill(pid, 0)`：那个 `0` 是 `CTRL_C_EVENT`，真的会给进程组发
    Ctrl-C（Python 文档：Windows 只认 CTRL_C_EVENT / CTRL_BREAK_EVENT 这一个特例），
    所以这里走 `OpenProcess` + `GetExitCodeProcess`。POSIX 上 `os.kill(pid, 0)` 才是探测。
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        return _win_pid_alive(pid)
    try:                                               # pragma: no cover - 本机是 Windows
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:                            # 别人的进程：在，只是不给我查
        return True
    except OSError:
        return True
    return True


def _win_pid_alive(pid: int) -> bool:
    """`OpenProcess` + `GetExitCodeProcess`；`ERROR_ACCESS_DENIED` 也算活着（与 POSIX 同口径）。"""
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    error_access_denied = 5

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                            ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return ctypes.get_last_error() == error_access_denied
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


# --------------------------------------------------------------------------- 读

def _marker_from_payload(payload: Mapping[str, object], path: Path, *,
                         now: float) -> BuildMarker:
    started = str(payload.get("started_at") or "")
    try:
        age = max(0.0, now - datetime.fromisoformat(started).timestamp())
    except (TypeError, ValueError):
        age = 0.0
    try:
        beat = max(0.0, now - path.stat().st_mtime)
    except OSError:
        beat = 0.0
    return BuildMarker(
        lib=str(payload.get("lib") or ""),
        tool=str(payload.get("tool") or "?"),
        pid=int(payload.get("pid") or 0),
        command=str(payload.get("command") or ""),
        started_at=started,
        path=path,
        heartbeat_age_s=beat,
        age_s=age,
    )


def read(lib: str | os.PathLike[str], *, env: Mapping[str, str] | None = None,
         now: float | None = None) -> State:
    """读这个库的标记并判过期。**不删**（删标记是施工者与人的事，读者只报告）。"""
    path = marker_path(lib, env=env)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return State(IDLE, path=path)
    except OSError as exc:                             # 读不动：别把门卡死，报成过期
        return State(EXPIRED, reason="标记读不动（%s）" % exc, path=path)
    try:
        payload = json.loads(text)
    except ValueError:
        return State(EXPIRED, reason="标记不是合法 JSON", path=path)
    if not isinstance(payload, dict):
        return State(EXPIRED, reason="标记内容不是对象", path=path)
    marker = _marker_from_payload(payload, path, now=time.time() if now is None else now)
    if not pid_alive(marker.pid):
        return State(EXPIRED, marker, "pid %d 已不在" % marker.pid, path)
    if marker.heartbeat_age_s > HEARTBEAT_TTL_S:
        return State(EXPIRED, marker, "心跳停在 %.0f 分钟前（阈值 %.0f 分钟）"
                     % (marker.heartbeat_age_s / 60.0, HEARTBEAT_TTL_S / 60.0), path)
    if marker.age_s > MAX_AGE_S:
        return State(EXPIRED, marker, "起始时间超过 %.0f h 硬上限"
                     % (MAX_AGE_S / 3600.0), path)
    return State(BUILDING, marker, "", path)


# --------------------------------------------------------------------------- 门那一侧

def describe(state: State) -> str:
    """把一次查询翻成**人能照着做**的两三行（门与 `accept_v0` 共用这一份文案）。"""
    marker = state.marker
    if marker is None:
        return "库在施工：%s（标记 %s 读不出内容）" % (state.path, state.path)
    lines = [
        "库在施工：%s（pid %d）从 %s 起在改 %s"
        % (marker.tool, marker.pid, marker.started_local(), marker.lib),
        "  命令：%s" % (marker.command or "（没记，看 pid %d）" % marker.pid),
    ]
    return "\n".join(lines)


def ensure_idle(title: str, lib: str | os.PathLike[str] | None, *,
                env: Mapping[str, str] | None = None, stream: object | None = None,
                now: float | None = None) -> bool:
    """「这个库现在能跑吗」。`True` = 放行；`False` = 施工中，调用方退 2（一条用例都不跑）。

    判定只有这一处：`gate.py` 与 `accept_v0.py` 都调它，别在两边各抄一份口径。
    过期标记不阻止，但**要说一句**（「检测到过期标记，已忽略」）。
    """
    if lib is None:
        return True                                    # 没有库可判：那条红由车道自己报
    out = sys.stdout if stream is None else stream
    state = read(lib, env=env, now=now)
    if state.kind == IDLE:
        return True
    if state.kind == EXPIRED:
        print("[%s] 检测到过期标记，已忽略（%s）：%s"
              % (title, state.reason, state.path), file=out, flush=True)
        return True
    print("[%s] %s" % (title, describe(state)), file=out, flush=True)
    print("   这一趟不跑用例、退出 2（与「环境不合格」同口径）—— 现在跑出来的红是施工的产物，"
          "不是产品缺陷。", file=out, flush=True)
    print("   等它收工；确认它已经不在（`python analysis\\build_marker.py` 看存活 / 心跳）就删"
          " %s，或等心跳 %.0f 分钟停 / %.0f h 硬上限自动过期。"
          % (state.path, HEARTBEAT_TTL_S / 60.0, MAX_AGE_S / 3600.0), file=out, flush=True)
    return False


# --------------------------------------------------------------------------- 写

def write_marker(lib: str | os.PathLike[str], *, tool: str, command: str,
                 pid: int | None = None, started_at: str | None = None,
                 env: Mapping[str, str] | None = None) -> BuildMarker:
    """落一份标记（`claim` 的底层；反证与手工造现场也用它）。

    原子写 + 重试走 `core.store.write_json_atomic`（AGENTS T6：Windows 上替换会撞
    「文件正被读」）。
    """
    from juejinshu.core.store import write_json_atomic      # noqa: PLC0415

    started = started_at or datetime.now().astimezone().isoformat(timespec="seconds")
    payload = {
        "lib": str(Path(os.path.abspath(os.fspath(lib)))),
        "tool": str(tool),
        "pid": int(os.getpid() if pid is None else pid),
        "command": str(command),
        "started_at": started,
    }
    path = marker_path(lib, env=env)
    write_json_atomic(path, payload)
    return BuildMarker(lib=payload["lib"], tool=payload["tool"], pid=payload["pid"],
                       command=payload["command"], started_at=started, path=path)


@contextlib.contextmanager
def claim(tool: str, command: str, lib: str | os.PathLike[str], *,
          env: Mapping[str, str] | None = None, beat: float = HEARTBEAT_S,
          stream: object | None = None) -> Iterator[BuildMarker]:
    """「我要动这个库了」：登记标记 → 心跳 → 收场时删掉（Ctrl-C / 异常 / 正常结束都删）。

    心跳是标记文件的 mtime：一个守护线程每 `beat` 秒 `os.utime` 一次。守护线程不用 join
    —— 进程没了它也没了，那正是「pid 不在了」那条判据要看的场面。
    """
    out = sys.stdout if stream is None else stream
    marker = write_marker(lib, tool=tool, command=command, env=env)
    stop = threading.Event()

    def _beat() -> None:
        while not stop.wait(beat):
            try:
                os.utime(marker.path)                  # type: ignore[arg-type]
            except OSError:                            # 文件被谁删了：心跳没意义了
                return

    thread = threading.Thread(target=_beat, name="jjs-build-heartbeat", daemon=True)
    thread.start()
    print("[build] 施工标记 %s（%s pid=%d）—— 跑完即删；别的车道撞上会退 2"
          % (marker.path, marker.tool, marker.pid), file=_text_stream(out), flush=True)
    try:
        yield marker
    finally:
        stop.set()
        with contextlib.suppress(OSError):
            Path(marker.path or "").unlink()
        print("[build] 施工标记已撤（%s）" % marker.path, file=_text_stream(out), flush=True)


def _text_stream(stream: object) -> object:
    return stream


# --------------------------------------------------------------------------- 人怎么自查

def status_lines(env: Mapping[str, str] | None = None, *,
                 now: float | None = None) -> list[str]:
    """状态目录里现在有谁：`python analysis\\build_marker.py` 的输出。

    「门说库在施工，可我没在跑任何东西」时用这一条：它把每份标记的 tool / pid / 存活 /
    心跳 / 起始时间列出来，**判过期用与门同一套判据**（`read` / `pid_alive`），不另立口径。
    标记文件坏了也要列（否则「门说在施工、这里说没有」就成了新的谜）。
    """
    env = os.environ if env is None else env
    directory = state_dir(env)
    lines = ["[build_marker] 状态目录 %s" % directory]
    try:
        paths = sorted(path for path in directory.glob("*.json"))
    except OSError as exc:
        lines.append("  读不动：%s" % exc)
        return lines
    if not paths:
        lines.append("  没有施工中的标记")
        lines.append("  现在跑门不会因为「库在施工」退 2")
        return lines
    stamp = time.time() if now is None else now
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            lines.append("  %s：读不出来（%s）" % (path, exc))
            continue
        if not isinstance(payload, dict):
            lines.append("  %s：内容不是对象" % (path,))
            continue
        marker = _marker_from_payload(payload, path, now=stamp)
        alive = pid_alive(marker.pid)
        lines.append("  %s" % path)
        lines.append("    %s pid=%d 存活=%s 心跳=%.0f 秒前 从 %s 起"
                     % (marker.tool, marker.pid, "是" if alive else "否",
                        marker.heartbeat_age_s, marker.started_local()))
        lines.append("    命令：%s" % (marker.command or "（没记）"))
        lines.append("    库：%s" % (marker.lib or "（没记）"))
        state = read(marker.lib or ".", env=env, now=stamp) if marker.lib else None
        if state is not None and state.kind == EXPIRED:
            lines.append("    → 判过期（%s）：门会忽略它" % state.reason)
        elif state is not None and state.kind == IDLE:
            lines.append("    → 标记文件与库对不上（%s 不是它的 key），门不会因此退 2"
                         % path.name)
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    """`python analysis\\build_marker.py`：只读，列出现在谁在施工（不删任何东西）。"""
    for _stream in (sys.stdout, sys.stderr):           # AGENTS T1：控制台是 GBK
        try:
            _stream.reconfigure(encoding="utf-8")       # type: ignore[union-attr]
        except Exception:                               # noqa: BLE001
            pass
    for line in status_lines():
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""APK 内嵌内核的启动器（`tablet-p3b` 票 06）。

Android 侧只有一个调用面：`MainActivity` 在后台线程里调

```java
PyObject port = py.getModule("jjsboot")
        .callAttr("start", root, uiDir, packPath, 0, dpi).toInt();
```

拿到端口之后 `new WebView` 载 `http://127.0.0.1:<port>/` —— 从这一行起，平板上不再需要 PC。

**为什么是一个独立文件、不放进 `juejinshu/`**：它不是产品的一部分，是**容器**的一部分
（和 `MainActivity.java` 同级放在 `android/app/src/main/python/`）。产品内核不知道自己在
APK 里、也不知道界面被解到了哪儿；把「根目录 / 界面目录 / 数据包」这三件事塞进内核
就等于给 PC 形态也开了一条缝（`adr/0017` §6：`JJS_PACK` 是唯一的缝，别再开第二条）。

**这一层做的四件事**（对应票面四条判据）：

1. **端口由内核挑**：`127.0.0.1:0` 绑定后把实际端口回给 Java（写死端口在真机上会撞残留进程）；
2. **根目录**：`JJS_ROOT` 指向应用私有目录里的 `jjs-root`（存档 / 设置 / 主题 / 日志都在里面，
   覆盖安装不清）；同一份根目录换不换包都由 Java 说了算；
3. **数据包**：给了 `JJS_PACK` 指向的文件就读包（坏包当场抛，不静默回落目录）；没给就把
   `JJS_PACK` **清掉**，内核于是说 `data.source == "none"`，界面按 05 的空态说话；
4. **界面目录**：`KernelServer(ui_dir=…)` 这个参数本来就有（`juejinshu/kernel/server.py`），
   这里把解出来的那份传进去 —— `server.py` 一行没改。

外加两件真机上必须有的东西：

* **`boot.json`**（写在根目录）：端口、界面目录、包、PID、Python 版本、耗时。真机上取证据
  `adb shell run-as com.juejinshu.shell cat files/jjs-root/boot.json` 一条命令就够，
  不必靠猜端口；
* **Python 侧异常落文件**：`logs/python.log`。Java 侧自己的日志在 `files/logs/`
  （`crash.log` 记未捕获异常），两边都留，因为「闪退」可能发生在任何一侧。

`touch=1` 是**容器的事实**，不是产品开关：平板上没有右键，长按就是那个菜单（`adr/0018`）。
PC 形态的值仍由 `JJS_CAPABILITIES` 各自决定（门自己给 `touch=1,dpi=2.5`），这里只是把
内嵌形态该说的那句话说出来 —— 不说的话，平板上会显示键位角标、右键菜单永远不出现。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

#: 端口 0 = 让内核自己挑一个空闲端口（**不要**改成固定值：真机上残留进程会撞车）。
DEFAULT_PORT = 0

#: 这一层会改的环境变量（`stop()` 把原值放回去：同一个进程里跑两次不串味）。
ENV_KEYS = ("JJS_ROOT", "JJS_PACK", "JJS_PORT", "JJS_CAPABILITIES")

#: 已起的服务器：端口 → `KernelServer`（`stop()` 收摊用；同时起两个也支持，
#: 设备环的「端口不许写死」那条判据就是这么量的）。
_SERVERS: dict[int, Any] = {}
_LOCK = threading.Lock()
#: 第一次 `start()` 时记下的原环境（`None` = 原来没有这个变量）。
_SAVED_ENV: dict[str, str | None] = {}
#: 异常钩子只装一次（每次 `start()` 都装会套娃，栈越打越长）。
_HOOKED = False


class BootError(RuntimeError):
    """起不来时给 Java 的**一句话**：Activity 直接把它贴到错误页上，别让用户看白屏。"""


def start(
    root: Any,
    ui_dir: Any,
    pack_path: Any = None,
    port: int = DEFAULT_PORT,
    dpi: float | None = None,
) -> int:
    """起内核，返回**实际**端口。Java 那边就等这一个整数。

    | 参数 | 是什么 | 空的时候 |
    |---|---|---|
    | `root` | 应用私有目录里的 `jjs-root`（存档/设置/主题/日志） | 必填 |
    | `ui_dir` | 首启从 APK 解出来的界面目录（要有 `index.html`） | 必填 |
    | `pack_path` | `files/pack/*.jjspack` 里那一个 | `None` = 没装数据（05 的空态） |
    | `port` | 恒为 0（内核自己挑）；调试时可以指定 | 0 |
    | `dpi` | 设备像素比（`DisplayMetrics.density`），只作为能力上报 | `None` = 不上报 |

    失败一律 `BootError`（一句话 + 已写进 `logs/python.log` 的完整栈）。
    """
    started = time.monotonic()
    root_path = Path(str(root))
    ui_path = Path(str(ui_dir))
    pack = Path(str(pack_path)) if pack_path not in (None, "") else None

    index = ui_path / "index.html"
    if not index.is_file():
        raise BootError(
            "界面资源没解出来：%s 里没有 index.html。"
            "（首启解出失败时，上一条 shell.log 会写清是哪个资产、卡在哪一步）" % ui_path)
    if pack is not None and not pack.is_file():
        raise BootError("数据包不在：%s（推进 files/pack/ 之后重开 APP）" % pack)

    try:
        root_path.mkdir(parents=True, exist_ok=True)
        (root_path / "logs").mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BootError("根目录建不出来：%s（%s）" % (root_path, exc)) from None

    _install_hooks(root_path)
    _apply_env(root_path, ui_path, pack, port, dpi)

    from juejinshu.kernel import api as kernel_api      # noqa: PLC0415 — 起内核才要
    from juejinshu.kernel.server import KernelServer     # noqa: PLC0415

    try:
        context = kernel_api.KernelContext(root=root_path)
        server = KernelServer(context, ui_dir=ui_path, host="127.0.0.1", port=int(port))
        bound = int(server.start())
    except BootError:
        raise
    except Exception as exc:                              # noqa: BLE001 — 任何异常都要变成一句话
        _append(root_path, "启动内核失败：\n" + traceback.format_exc())
        # 这次没起来：把环境还原（不然同一个进程里的**下一次**启动会读到上一个人的 JJS_PACK /
        # JJS_ROOT —— 门里那 220 条红就是漏了这一句）
        with _LOCK:
            alone = not _SERVERS
        if alone:
            _restore_env()
        raise BootError(_one_line(exc)) from None

    with _LOCK:
        _SERVERS[bound] = server
    _write_receipt(root_path, bound, ui_path, pack, started)
    return bound


def stop(port: int | None = None) -> None:
    """收摊：`port=None` 收掉本进程起的全部内核（`start()` 改过的环境变量一并还原）。"""
    with _LOCK:
        targets = list(_SERVERS) if port is None else [int(port)]
        servers = [(key, _SERVERS.pop(key)) for key in targets if key in _SERVERS]
    for _key, server in servers:
        try:
            server.shutdown()
        except Exception:                                 # noqa: BLE001 — 收摊失败不算错
            pass
    if not _SERVERS:
        _restore_env()


def url(port: int) -> str:
    """WebView 要载的地址（只有一处拼，Java 不会自己拼字符串）。"""
    return "http://127.0.0.1:%d/" % int(port)


# ---------------------------------------------------------------- 环境与日志

def _apply_env(root: Path, ui: Path, pack: Path | None, port: int, dpi: float | None) -> None:
    """把容器的四件事落成环境变量（内核每次构造 `KernelContext` 时读的就是它们）。"""
    global _SAVED_ENV
    with _LOCK:
        if not _SAVED_ENV:
            _SAVED_ENV = {key: os.environ.get(key) for key in ENV_KEYS}
    os.environ["JJS_ROOT"] = str(root)
    os.environ["JJS_PORT"] = str(int(port))
    if pack is None:
        os.environ.pop("JJS_PACK", None)      # 没装数据 = 05 的空态，不是「保留上一次的包」
    else:
        os.environ["JJS_PACK"] = str(pack)
    caps = "touch=1"
    if dpi is not None:
        caps += ",dpi=%s" % (("%.2f" % float(dpi)).rstrip("0").rstrip("."))
    os.environ["JJS_CAPABILITIES"] = caps


def _restore_env() -> None:
    global _SAVED_ENV
    with _LOCK:
        saved, _SAVED_ENV = _SAVED_ENV, {}
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _append(root: Path, text: str) -> None:
    """往 `logs/python.log` 追加一段（写不了就算了：日志永远不许把启动带崩）。"""
    try:
        path = Path(root) / "logs" / "python.log"
        with path.open("a", encoding="utf-8") as handle:
            handle.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text.rstrip()))
    except OSError:
        pass


def _install_hooks(root: Path) -> None:
    """未捕获异常（主线程与 `threading` 里的线程）都落一份文件：闪退之后有现场。"""
    global _HOOKED
    if _HOOKED:
        return
    _HOOKED = True
    previous = sys.excepthook

    def excepthook(kind, value, tb):                     # noqa: ANN001 — 与标准签名一致
        _append(root, "未捕获异常：\n" + "".join(traceback.format_exception(kind, value, tb)))
        previous(kind, value, tb)                        # 原钩子照调：logcat 里也要有

    sys.excepthook = excepthook
    threading.excepthook = lambda args: _append(       # noqa: E731 — 标准钩子，一行足够
        root, "线程里的未捕获异常（%s）：\n%s"
        % (getattr(args.thread, "name", "?"),
           "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))))


def _one_line(exc: BaseException) -> str:
    """异常 → 错误页上那一句话：`KernelError` 用它自己的中文，别的用类名 + 内容。"""
    text = getattr(exc, "text", None)
    if isinstance(text, str) and text:
        return "%s（%s）" % (text, getattr(exc, "code", exc.__class__.__name__))
    message = str(exc).strip() or exc.__class__.__name__
    return message.splitlines()[0][:300]


def _write_receipt(root: Path, port: int, ui: Path, pack: Path | None,
                   started: float) -> None:
    """`boot.json`：真机上取证据的一条命令（端口、界面、包、耗时都在里面）。"""
    receipt = {
        "port": port,
        "url": url(port),
        "root": str(root),
        "ui_dir": str(ui),
        "pack": str(pack) if pack is not None else None,
        "pid": os.getpid(),
        "python": sys.version.split()[0],
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "boot_ms": int((time.monotonic() - started) * 1000),
    }
    target = root / "boot.json"
    try:
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        _append(root, "boot.json 写不出来：%s" % exc)

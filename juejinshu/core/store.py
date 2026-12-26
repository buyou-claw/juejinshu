"""存储层：JSON 原子写、坏文件回退、日志、迁移记录（`docs/03` §2/§3）。

三条硬规矩：
1. 写盘 = 临时文件 + `os.replace`（中途断电也不会留下半个 JSON）；
2. 坏 JSON **只记日志、回退默认**，不弹窗、不崩；
3. 日志是旁路：日志写不进去也不许影响业务。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import paths

LOG_MAX_BYTES = 1024 * 1024  # 滚动上限 1 MB（docs/03 §3）


# ---------------------------------------------------------------- 日志
def append_log(text: str, path: Path | str | None = None) -> None:
    """追加一行日志。任何失败都吞掉（日志不是业务）。"""
    target = Path(path) if path is not None else paths.log_path()
    stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} {text}\n"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if target.stat().st_size > LOG_MAX_BYTES:
                os.replace(target, target.with_name(target.name + ".1"))
        except FileNotFoundError:
            pass
        with open(target, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
    except OSError:
        pass


# ---------------------------------------------------------------- 读写
_WRITE_LOCK = threading.RLock()


def write_json_atomic(path: Path | str, data: Any) -> None:
    """临时文件 + `os.replace` 原子替换；父目录自动创建。

    **Windows 上替换会偶发 `WinError 5`（拒绝访问）**：目标文件此刻正被别的读者打开
    （杀软扫描、索引器、或任何 `open()` 没带 FILE_SHARE_DELETE 的读法）。这不是磁盘坏了，
    等几十毫秒再换就行 —— 所以这里重试几次（评审复跑时实测到：门每 50 ms 读一次
    `theme.json`，正好把内核那次 `os.replace` 顶掉，调色看起来「没落盘」）。
    """
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))


def write_text_atomic(path: Path | str, text: str) -> None:
    """文本/JSON 共用的原子写盘：唯一临时文件 + fsync + 进程内锁 + 忙等重试的 `os.replace`。

    给「生成物脚本」用（`tools/pool_build.py`、`tools/smoke_build.py`）与设置/配置落盘共用，
    唯一临时文件名配合锁避免 `ThreadingHTTPServer` 并发写同一个 `.tmp` 触发 `WinError 2`。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _WRITE_LOCK:
        fd, raw_tmp = tempfile.mkstemp(
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
        )
        tmp = Path(raw_tmp)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            replace_with_retry(tmp, target)
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise


#: 「别处正开着这个文件」在 Windows 上的两种码：拒绝访问 / 被另一进程占用
_REPLACE_BUSY = {5, 32}


def replace_with_retry(tmp: Path | str, target: Path | str, tries: int = 6) -> None:
    """`os.replace` 的忙等重试（退避 20/40/60… ms）；仍然失败就把原异常抛给调用方。

    给「一次落一个大文件」的生成物用（`tools/pack_build.py` 的包与它的 `.sha256` / 摘要）：
    目标文件正被读着的时候替换会撞 `WinError 5`，那是一次共享冲突，不是永久失败
    （`AGENTS.md` T6）。落盘逻辑只有这一处，别在调用点手抄一份重试循环。
    """
    source, dest = Path(tmp), Path(target)
    for attempt in range(tries):
        try:
            os.replace(source, dest)
            return
        except PermissionError as exc:                 # WinError 5 走这里
            if (getattr(exc, "winerror", None) not in _REPLACE_BUSY
                    and attempt == tries - 1):
                raise
            if attempt == tries - 1:
                raise
        except OSError as exc:                         # 32 = ERROR_SHARING_VIOLATION
            if getattr(exc, "winerror", None) not in _REPLACE_BUSY or attempt == tries - 1:
                raise
        time.sleep(0.02 * (attempt + 1))


def read_json(path: Path | str, default_factory: Callable[[], Any] = dict) -> Any:
    """读 JSON；不存在或坏掉都回退 `default_factory()` 并记一条日志。"""
    target = Path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default_factory()
    except OSError as exc:
        append_log(f"[WARN] 读不了 {target}：{exc}；用默认值")
        return default_factory()
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        append_log(f"[WARN] 坏 JSON：{target}（{exc}）；用默认值")
        return default_factory()


class JsonStore:
    """一个 JSON 文件的读写口（config / theme / 存档都用它）。"""

    def __init__(self, path: Path | str, default_factory: Callable[[], Any] = dict) -> None:
        self.path = Path(path)
        self.default_factory = default_factory

    def load(self) -> Any:
        data = read_json(self.path, self.default_factory)
        if not isinstance(data, type(self.default_factory())):
            append_log(f"[WARN] {self.path} 顶层类型不对；用默认值")
            return self.default_factory()
        return data

    def save(self, data: Any) -> None:
        write_json_atomic(self.path, data)


class Migrations:
    """`migrations.json`：记录一次性数据迁移做没做过（幂等）。"""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else paths.migrations_path()

    def _read(self) -> dict:
        data = read_json(self.path, dict)
        if not isinstance(data, dict):
            data = {}
        applied = data.get("applied")
        if not isinstance(applied, dict):
            data["applied"] = {}
        return data

    def is_applied(self, name: str) -> bool:
        return name in self._read()["applied"]

    def mark_applied(self, name: str, version: int = 1) -> None:
        data = self._read()
        if name in data["applied"]:
            return
        data["applied"][name] = {
            "version": version,
            "at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        write_json_atomic(self.path, data)

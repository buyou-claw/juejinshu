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
def write_json_atomic(path: Path | str, data: Any) -> None:
    """临时文件 + `os.replace` 原子替换；父目录自动创建。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=1)
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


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

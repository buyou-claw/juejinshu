"""快照组装（`docs/03` §7）：`snapshot(ctx)` = 全局字段 + 各 provider 的分区。

每票只改自己那个 `providers/<name>.py`，本文件不动 —— 这是并行不打架的关键。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .. import __version__
from ..core import config, paths, theme as theme_mod
from ..core.state import StateMachine
from ..data import resource as resource_mod
from .providers import home, live, settle, settings as settings_provider, tools

# 分区归属（一个 provider 一票，顺序即拼装顺序）
PROVIDERS = (home, live, settle, settings_provider, tools)

DEFAULT_CAPABILITIES = {"touch": False, "file_import": True,
                        "window_controls": True, "dpi": 1.0}


class KernelContext:
    """内核运行期状态：一个进程一份，命令与快照共用。"""

    def __init__(
        self,
        root: Path | str | None = None,
        resource_lib: resource_mod.ResourceLibrary | None = None,
        seed: int | None = None,
    ) -> None:
        self.root = Path(root) if root is not None else paths.data_root()
        self.settings = config.load(self.root / "config.json")
        self.theme = theme_mod.load(self.root / "theme.json")
        self.state = StateMachine()
        self.resource = (resource_lib if resource_lib is not None
                         else resource_mod.find_resource_lib())
        self.seed = seed if seed is not None else _env_seed()
        self.ui: dict[str, Any] = {"toast": None}


def _env_seed() -> int | None:
    raw = os.environ.get(paths.ENV_SEED, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def capabilities() -> dict[str, Any]:
    """设备能力；`JJS_CAPABILITIES`（`touch=0/1,dpi=1.0`）可覆盖，门用它模拟平板。"""
    caps = dict(DEFAULT_CAPABILITIES)
    raw = os.environ.get(paths.ENV_CAPABILITIES, "").strip()
    if not raw:
        return caps
    for chunk in raw.split(","):
        key, _, value = chunk.partition("=")
        key, value = key.strip(), value.strip()
        if key == "touch" and value in ("0", "1"):
            caps["touch"] = value == "1"
        elif key == "dpi":
            try:
                caps["dpi"] = float(value)
            except ValueError:
                pass
    return caps


def snapshot(ctx: KernelContext) -> dict[str, Any]:
    """全量快照：字段只增不改，未实现的分区给默认值。"""
    snap: dict[str, Any] = {
        "version": __version__,
        "phase": ctx.state.phase,
        "capabilities": capabilities(),
    }
    for provider in PROVIDERS:
        snap.update(provider.build(ctx))
    return snap

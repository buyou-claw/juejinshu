"""主题：`theme.json`（`docs/02` §10 schema 1）。

一份布局、两套 token：日间 / 夜间只差颜色，圆角与字号两套各存一份。
坏文件回退默认 + 记日志；写盘原子；导入先校验 schema。
**均线色与红涨绿跌语义不在可调范围**（`adr/0003`）。
"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from . import paths, store
from .errors import KernelError
from .store import append_log

SCHEMA = 1
THEME_NAMES = ("day", "night")
COLOR_KEYS = ("bg", "panel", "fg", "accent", "up", "down", "line", "muted")
NUMERIC_KEYS = {"radius": (0, 40), "fontScale": (0.8, 1.6)}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

DAY = {
    "bg": "#f3f5f9", "panel": "#ffffff", "fg": "#0e1726", "accent": "#e8467c",
    "up": "#ea3b3b", "down": "#18a05a", "line": "#e3e8f0", "muted": "#69747f",
    "radius": 14, "fontScale": 1.0,
}
NIGHT = {
    "bg": "#0b1220", "panel": "#111a2b", "fg": "#e9eef7", "accent": "#ff5c8a",
    "up": "#ff5a5a", "down": "#2fbf74", "line": "#1e2a40", "muted": "#8b97ad",
    "radius": 14, "fontScale": 1.0,
}
DEFAULT = {"schema": SCHEMA, "theme": "day", "day": DAY, "night": NIGHT}


def default_theme() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT)


def _sanitize_tokens(raw: Any, fallback: dict[str, Any]) -> dict[str, Any]:
    out = dict(fallback)
    if not isinstance(raw, dict):
        return out
    for key in COLOR_KEYS:
        value = raw.get(key)
        if isinstance(value, str) and _HEX.match(value):
            out[key] = value
    for key, (low, high) in NUMERIC_KEYS.items():
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        number = float(value) if key == "fontScale" else int(value)
        if low <= number <= high:
            out[key] = number
    return out


def sanitize(raw: Any) -> dict[str, Any]:
    """把任意输入纠成合法主题：缺的补默认、坏的丢掉、未知键忽略。"""
    out = default_theme()
    if not isinstance(raw, dict):
        return out
    if raw.get("theme") in THEME_NAMES:
        out["theme"] = raw["theme"]
    out["day"] = _sanitize_tokens(raw.get("day"), DAY)
    out["night"] = _sanitize_tokens(raw.get("night"), NIGHT)
    return out


def validate(raw: Any) -> dict[str, Any]:
    """导入前校验：schema 必须是 1；给了的色值/数值必须合法。返回清洗后的主题。"""
    if not isinstance(raw, dict):
        raise KernelError("INVALID_THEME", "主题文件不是一个 JSON 对象")
    if raw.get("schema") != SCHEMA:
        raise KernelError("INVALID_THEME", f"主题 schema 必须是 {SCHEMA}")
    if raw.get("theme") is not None and raw["theme"] not in THEME_NAMES:
        raise KernelError("INVALID_THEME", "主题名只能是 day / night")
    for name in THEME_NAMES:
        tokens = raw.get(name)
        if tokens is None:
            continue
        if not isinstance(tokens, dict):
            raise KernelError("INVALID_THEME", f"{name} 必须是一个对象")
        for key in COLOR_KEYS:
            if key in tokens and not (isinstance(tokens[key], str)
                                      and _HEX.match(tokens[key])):
                raise KernelError("INVALID_THEME", f"{name}.{key} 不是 #rrggbb")
        for key, (low, high) in NUMERIC_KEYS.items():
            if key not in tokens:
                continue
            value = tokens[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise KernelError("INVALID_THEME", f"{name}.{key} 不是数字")
            if not (low <= value <= high):
                raise KernelError("INVALID_THEME", f"{name}.{key} 超出 {low}..{high}")
    return sanitize(raw)


def load(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else paths.theme_path()
    raw = store.read_json(target, dict)
    if not isinstance(raw, dict):
        append_log(f"[WARN] {target} 不是对象；用默认主题")
        return default_theme()
    if raw.get("schema") != SCHEMA:
        append_log(f"[WARN] {target} schema={raw.get('schema')!r}；用默认主题")
        return default_theme()
    return sanitize(raw)


def save(theme: dict[str, Any], path: Path | str | None = None) -> None:
    target = Path(path) if path is not None else paths.theme_path()
    store.write_json_atomic(target, sanitize(theme))


def reset(path: Path | str | None = None) -> dict[str, Any]:
    """重置成内置默认（写盘并返回）。"""
    save(default_theme(), path=path)
    return default_theme()


def tokens_for(theme: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    """取某一套 token；`name` 缺省用主题自己的 day/night。"""
    key = name if name in THEME_NAMES else theme.get("theme", "day")
    return dict(theme.get(key) or DAY)

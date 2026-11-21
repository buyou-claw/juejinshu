"""主题：`theme.json`（`docs/02` §10 schema 1）。

一份布局、两套 token：日间 / 夜间只差颜色，圆角与字号两套各存一份。
坏文件回退默认 + 记日志；写盘原子；导入先校验 schema。
**均线色与红涨绿跌语义不在可调范围**（`adr/0003`）。
"""
from __future__ import annotations

import copy
import json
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
# `docs/02` §1「固定不可调」：均线色不是 token，调色面板与 `theme.set` 都碰不到它。
# 红涨绿跌同理 —— 语义固定，只有 `up`/`down` 两个 token 的**色值**可调。
LOCKED_KEYS = ("ma", "ma5", "ma10", "ma20", "k_up_semantic")
_TOP_KEYS = ("schema", "theme", "day", "night")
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


def validate(raw: Any, strict: bool = False) -> dict[str, Any]:
    """导入前校验：schema 必须是 1；给了的色值/数值必须合法。返回清洗后的主题。

    `strict=True` 额外查键集（导入用户选的文件时用）：多一个来路不明的键就报错，
    而不是悄悄丢掉 —— 用户点「导入」以后应该知道这个文件到底被接受没有。
    """
    if not isinstance(raw, dict):
        raise KernelError("INVALID_THEME", "主题文件不是一个 JSON 对象")
    if raw.get("schema") != SCHEMA:
        raise KernelError("INVALID_THEME", f"主题 schema 必须是 {SCHEMA}")
    if raw.get("theme") is not None and raw["theme"] not in THEME_NAMES:
        raise KernelError("INVALID_THEME", "主题名只能是 day / night")
    if strict:
        unknown = [k for k in raw if k not in _TOP_KEYS]
        if unknown:
            raise KernelError("INVALID_THEME",
                              f"主题文件有不明字段：{', '.join(map(str, unknown))}")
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
        if strict:
            unknown = [k for k in tokens if k not in COLOR_KEYS and k not in NUMERIC_KEYS]
            if unknown:
                raise KernelError("INVALID_THEME",
                                  f"主题文件有不明字段：{name}.{', '.join(map(str, unknown))}")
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
    cleaned = sanitize(raw)
    dropped = _dropped(raw, cleaned)
    if dropped:
        append_log(f"[WARN] {target} 有 {len(dropped)} 个值不合法已忽略："
                   f"{', '.join(dropped[:8])}；其余照用")
    return cleaned


def _dropped(raw: dict[str, Any], cleaned: dict[str, Any]) -> list[str]:
    """列出被 `sanitize` 丢掉的键（坏值 / 固定不可调的均线色 / 没登记过的键）。"""
    out: list[str] = []
    if raw.get("theme") is not None and raw["theme"] not in THEME_NAMES:
        out.append(f"theme={raw['theme']!r}")
    for name in THEME_NAMES:
        given = raw.get(name)
        if not isinstance(given, dict):
            continue
        for key, value in given.items():
            if key not in COLOR_KEYS and key not in NUMERIC_KEYS:
                out.append(f"{name}.{key}")
            elif cleaned[name].get(key) != value:
                out.append(f"{name}.{key}")
    return out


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


# ---------------------------------------------------------------- 调色（`theme.set`）
def set_tokens(
    theme: dict[str, Any],
    tokens: Any,
    name: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """把一批 token 写进某一套主题，返回 `(新主题, 实际写入的键, 被忽略的键)`。

    - 目标主题缺省 = 当前主题（`day`/`night` 各存一套，`docs/02` §10）；
    - 色值必须是 `#rrggbb`，数值必须在范围内 —— 坏值**这一条**丢掉，其余照写（不整段失败，
      因为调色面板是滑杆/取色器，一条坏值不该把另外七条也废掉）；
    - 均线色（`ma*`）与未登记的键一律进 `ignored`：它们不在可调范围（`docs/02` §1）。
    """
    out = copy.deepcopy(theme if isinstance(theme, dict) else DEFAULT)
    target = name if name in THEME_NAMES else out.get("theme", "day")
    if target not in THEME_NAMES:
        target = "day"
    current = _sanitize_tokens(out.get(target), DAY if target == "day" else NIGHT)
    applied: dict[str, Any] = {}
    ignored: list[str] = []
    for key, value in (tokens or {}).items() if isinstance(tokens, dict) else ():
        if key in COLOR_KEYS and isinstance(value, str) and _HEX.match(value):
            current[key] = value
        elif key in NUMERIC_KEYS and not isinstance(value, bool) \
                and isinstance(value, (int, float)) \
                and NUMERIC_KEYS[key][0] <= value <= NUMERIC_KEYS[key][1]:
            current[key] = float(value) if key == "fontScale" else int(value)
        else:
            ignored.append(str(key))
            continue
        applied[str(key)] = current[key]
    out[target] = current
    return out, applied, ignored


def toggle(theme: dict[str, Any]) -> dict[str, Any]:
    """日夜切换：只换 `theme` 名，两套 token 各自不动（`adr/0003`）。"""
    out = copy.deepcopy(theme if isinstance(theme, dict) else DEFAULT)
    out["theme"] = "night" if out.get("theme") == "day" else "day"
    return out


# ---------------------------------------------------------------- 导出 / 导入
def export_path_default(root: Path | str | None = None) -> Path:
    """不传 `path` 时导出到哪：`<JJS_ROOT>\\theme.export.json`。"""
    base = Path(root) if root is not None else paths.jjs_root()
    return base / "theme.export.json"


def export_to(theme: dict[str, Any], path: Path | str) -> Path:
    """把当前主题导成 schema 1 的文件（可直接拿回来导入）。"""
    target = Path(path)
    store.write_json_atomic(target, sanitize(theme))
    return target


def read_source(path: Path | str | None = None, text: str | None = None) -> str:
    """导入素材：`path` 读盘 / `text` 直接用（界面用文件选择器读出来的内容）。"""
    if text is not None:
        return text
    if path is None:
        raise KernelError("INVALID_THEME", "没有给主题文件")
    target = Path(path)
    try:
        return target.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise KernelError("INVALID_THEME", f"找不到主题文件：{target}") from None
    except OSError as exc:
        raise KernelError("INVALID_THEME", f"读不了主题文件：{exc}") from None


def parse_imported(raw_text: str) -> dict[str, Any]:
    """解析 + 严格校验一段主题 JSON；不合法抛 `INVALID_THEME`（中文）。"""
    try:
        data = json.loads(raw_text)
    except (json.JSONDecodeError, ValueError) as exc:
        raise KernelError("INVALID_THEME", f"主题文件不是合法 JSON：{exc}") from None
    return validate(data, strict=True)


def import_from(
    path: Path | str | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    """读入并校验一份主题文件；**不落盘**（调用方 `save()`，这样校验失败就不动现有主题）。"""
    return parse_imported(read_source(path=path, text=text))

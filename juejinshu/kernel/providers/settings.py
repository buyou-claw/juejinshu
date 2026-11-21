"""`settings` / `theme` 两个分区 + 本票的 7 条命令（票 12）。

`docs/03` §5 里归本票的命令：`theme.toggle` / `theme.set` / `theme.reset` /
`theme.export` / `theme.import` / `settings.update` / `data.import_pack`。
实现落在本文件，命令挂在 `bridge.register()`（其它票照同一路子接自己的命令）。

三条边界（`docs/02` §6/§10、`docs/03` §9）：

1. 设置是「下一局的默认参数」：写 `cache/config.json`，**不碰**正在跑的那一局；
2. 主题是「一份布局两套颜色」：写 `cache/theme.json`（schema 1），坏文件回退默认 + 日志；
3. 均线色与红涨绿跌不在可调范围：`theme.set` 只认 8 个界面色 + `radius`/`fontScale`。
"""
from __future__ import annotations

import base64
import binascii
import datetime as _dt
import inspect
import os
import struct
from pathlib import Path
from typing import Any

from ... import __version__
from ...core import config
from ...core import theme as theme_mod
from ...core.errors import KernelError
from ...core.store import append_log, read_json, write_json_atomic
from .. import bridge

# 分钟数据包的头（`adr/0004`：文件头 + 证券索引 + 每只一块）。PC 端只校验头。
PACK_MAGIC = b"JJSDPACK"
PACK_VERSION = 1
PACK_HEADER_BYTES = 12          # magic(8) + version(u16 LE) + header(u16 LE)
PACK_MARKER = "minute_pack.json"  # 校验通过后记一笔（给设置页显示「已导入」）


# ---------------------------------------------------------------- 小工具
def _now() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _fmt_size(num: int) -> str:
    """字节 → 人读的大小（资源库是 GB 级，小库退到 MB/KB）。"""
    gb = num / (1024 ** 3)
    if num >= 1024 ** 3:
        return f"{gb:.1f} GB"
    if num >= 1024 ** 2:
        return f"{num / 1024 ** 2:.1f} MB"
    if num >= 1024:
        return f"{num / 1024:.1f} KB"
    return f"{num} B"


_SIZE_CACHE: dict[tuple[str, int], int] = {}
_EXPORT_READY: bool | None = None   # 票 11 落地与否：快照 4 Hz，别每拍去读源码


def dir_bytes(path: Path | str) -> int | None:
    """目录体积（递归累加文件大小）。目录不在/读不了 → None（界面显示 `—`）。

    结果按 `(路径, 目录 mtime)` 缓存：快照在 4 Hz 轮询，7 GB / 7708 个文件不许每拍走一遍。
    """
    root = Path(path)
    try:
        key = (str(root), root.stat().st_mtime_ns)
    except OSError:
        return None
    if key in _SIZE_CACHE:
        return _SIZE_CACHE[key]
    total = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                try:
                    total += os.path.getsize(os.path.join(dirpath, name))
                except OSError:
                    continue
    except OSError:
        return None
    if len(_SIZE_CACHE) > 32:
        _SIZE_CACHE.clear()
    _SIZE_CACHE[key] = total
    return total


def _data_partition(ctx: Any) -> dict[str, Any]:
    """读 `data` 分区（票 03 的地盘）：设置页的「资源库路径 / 数据包状态」跟着它走。"""
    try:
        from . import home

        data = home.build(ctx).get("data") or {}
    except Exception as exc:  # 数据层炸了不许把设置页一起带走
        append_log(f"[WARN] 读 data 分区失败：{exc}")
        return {}
    return data if isinstance(data, dict) else {}


def _is_stub(fn: Any) -> bool:
    """函数是不是票 01 留的桩（桩体里只有 `not_implemented(...)`）。

    存档包导出归票 11：它没落地之前，设置页的「导出存档包」置灰并写明原因
    （`docs/03` §11：置灰必须给原因）。11 号票换掉实现，这里自动变成可用。
    """
    try:
        source = inspect.getsource(fn)
    except (OSError, TypeError):
        return True
    return "not_implemented(" in source


def _pack_export_capability() -> dict[str, Any]:
    """导出存档包归票 11：桩还在就置灰 + 写明原因；11 换掉实现后这里自动变可用。"""
    global _EXPORT_READY
    if _EXPORT_READY is None:
        from ...domain import archive

        _EXPORT_READY = not _is_stub(archive.export_pack)
    return {
        "available": _EXPORT_READY,
        "reason": "" if _EXPORT_READY else
        "存档包导出由 11 号票接入（domain/archive.export_pack 还是桩）",
    }


def _minute_pack_view(data: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """分钟数据包：票 03 给状态，本票给「已校验/已导入」的落地记录。"""
    pack = dict(data.get("minute_pack") or {})
    state = pack.get("state", "none")
    marker = read_json(ctx.root / PACK_MARKER, dict)
    imported = marker if isinstance(marker, dict) and marker.get("name") else None
    text = {"none": "未导入", "near10y": "近 10 年", "full": "全量"}.get(state, "未导入")
    if imported:
        text = f"{text}（已校验：{imported.get('name')}）"
    return {
        "state": state,
        "path": pack.get("path"),
        "years": pack.get("years"),
        "text": text,
        "imported": imported,
    }


# ---------------------------------------------------------------- 两个分区
def _theme_section(ctx: Any) -> dict[str, Any]:
    return {
        "theme": ctx.theme.get("theme", "day"),
        "tokens": {"day": dict(ctx.theme.get("day") or {}),
                   "night": dict(ctx.theme.get("night") or {})},
    }


def _settings_section(ctx: Any) -> dict[str, Any]:
    data = _data_partition(ctx)
    settings = ctx.theme
    font_scale = float(theme_mod.tokens_for(settings).get("fontScale", 1.0))
    resource_path = data.get("resource_path")
    size = dir_bytes(resource_path) if resource_path else None
    payload: dict[str, Any] = ctx.settings.to_dict()
    payload.update({
        # 外观 2
        "theme": settings.get("theme", "day"),
        "font_scale": font_scale,
        "font_scale_label": next((label for value, label in config.FONT_SCALES
                                  if abs(value - font_scale) < 0.001), "中"),
        # 数据 3
        "resource_path": resource_path,
        "resource_bytes": size,
        "resource_size": _fmt_size(size) if size is not None else None,
        "minute_pack": _minute_pack_view(data, ctx)["text"],
        "records_dir": str(ctx.root / "records"),
        # 关于 1
        "version": __version__,
        # 元数据 / 能力位
        "meta": config.meta_payload(),
        "minute_pack_view": _minute_pack_view(data, ctx),
        "pack_export": _pack_export_capability(),
        "pack_import": {"formats": [f"JJSDPACK v{PACK_VERSION}"],
                        "header_bytes": PACK_HEADER_BYTES},
        "theme_export_default": str(theme_mod.export_path_default(ctx.root)),
    })
    return payload


def build(ctx: Any) -> dict[str, Any]:
    return {"settings": _settings_section(ctx), "theme": _theme_section(ctx)}


# ---------------------------------------------------------------- 落盘
def _config_path(ctx: Any) -> Path:
    return Path(ctx.root) / "config.json"


def _theme_path(ctx: Any) -> Path:
    return Path(ctx.root) / "theme.json"


def _save_settings(ctx: Any, settings: config.Settings) -> None:
    config.save(settings, path=_config_path(ctx))
    ctx.settings = settings


def _save_theme(ctx: Any, theme: dict[str, Any]) -> None:
    theme_mod.save(theme, path=_theme_path(ctx))
    ctx.theme = theme


# ---------------------------------------------------------------- 命令：设置
def _apply_appearance(ctx: Any, values: Any) -> None:
    """外观段：`theme`（日/夜）与 `font_scale`（小/中/大）——落在 `theme.json`。"""
    if not isinstance(values, dict):
        raise KernelError("BAD_SETTINGS", "values 必须是一个对象")
    unknown = [k for k in values if k not in ("theme", "font_scale")]
    if unknown:
        raise KernelError("BAD_SETTINGS", f"外观段没有这些项：{', '.join(map(str, unknown))}")
    theme = ctx.theme
    name = values.get("theme")
    if name is not None:
        if name not in theme_mod.THEME_NAMES:
            raise KernelError("BAD_SETTINGS", "主题只能是 day / night")
        theme = dict(theme)
        theme["theme"] = name
    if "font_scale" in values:
        theme, _applied, ignored = theme_mod.set_tokens(
            theme, {"fontScale": values["font_scale"]}, theme.get("theme"))
        if ignored:
            low, high = theme_mod.NUMERIC_KEYS["fontScale"]
            raise KernelError("BAD_SETTINGS", f"字号应在 {low} ~ {high} 之间")
    _save_theme(ctx, theme)
    append_log(f"[INFO] settings.update appearance → {theme.get('theme')}"
               f" fontScale={theme_mod.tokens_for(theme).get('fontScale')}")


def cmd_settings_update(ctx: Any, args: dict[str, Any]) -> None:
    """`settings.update {section, values}`：改的是**下一局**的默认参数。

    训练段 → `cache/config.json`；外观段 → `cache/theme.json`；数据/关于段没有可改项。
    校验不过就抛错、一个字节都不写（`BAD_SETTINGS` + 中文）。
    """
    section = args.get("section")
    section = section if isinstance(section, str) else ""
    values = args.get("values")
    if section == "appearance":
        _apply_appearance(ctx, values)
        return
    if section == "training":
        new = config.update(ctx.settings, values)
        _save_settings(ctx, new)
        append_log(f"[INFO] settings.update training {sorted((values or {}).keys())}")
        return
    raise KernelError("BAD_SETTINGS", f"这一段没有可改的项：{section or '(空)'}")


# ---------------------------------------------------------------- 命令：主题
def cmd_theme_toggle(ctx: Any, args: dict[str, Any]) -> None:
    """日夜切换并持久化（`docs/02` §3 的「夜间」按钮）。"""
    _save_theme(ctx, theme_mod.toggle(ctx.theme))
    append_log(f"[INFO] theme.toggle → {ctx.theme.get('theme')}")


def cmd_theme_set(ctx: Any, args: dict[str, Any]) -> None:
    """`theme.set {theme?, tokens?}`：改调色 token（8 色 + 圆角 + 字号）。

    `ma*`（均线色）与任何未登记的键一律忽略并记日志 —— 它们不在可调范围（`docs/02` §1）。
    """
    tokens = args.get("tokens")
    if tokens is None:
        tokens = {}
    if not isinstance(tokens, dict):
        raise KernelError("INVALID_THEME", "tokens 必须是一个对象")
    name = args.get("theme")
    if name is not None and name not in theme_mod.THEME_NAMES:
        raise KernelError("BAD_SETTINGS", "主题只能是 day / night")
    theme, applied, ignored = theme_mod.set_tokens(ctx.theme, tokens, name)
    if name in theme_mod.THEME_NAMES:
        theme["theme"] = name
    _save_theme(ctx, theme)
    if ignored:
        append_log(f"[WARN] theme.set 忽略不可调的键：{', '.join(ignored)}"
                   f"（均线色与红涨绿跌固定，见 docs/02 §1）")
    append_log(f"[INFO] theme.set {theme.get('theme')} {sorted(applied)}")


def cmd_theme_reset(ctx: Any, args: dict[str, Any]) -> None:
    """回到内置默认（两套都回默认，`docs/02` §10）。"""
    ctx.theme = theme_mod.reset(path=_theme_path(ctx))
    append_log("[INFO] theme.reset → 默认 token")


def cmd_theme_export(ctx: Any, args: dict[str, Any]) -> None:
    """`theme.export {path?}`：导出成 schema 1 的主题文件。"""
    raw = args.get("path")
    target = Path(raw) if isinstance(raw, str) and raw.strip() else \
        theme_mod.export_path_default(ctx.root)
    try:
        theme_mod.export_to(ctx.theme, target)
    except OSError as exc:
        raise KernelError("THEME_EXPORT_FAILED", f"主题导出失败：{exc}") from None
    append_log(f"[INFO] theme.export → {target}")


def cmd_theme_import(ctx: Any, args: dict[str, Any]) -> None:
    """`theme.import {path?|text?}`：先校验 schema 与键集，通过才替换现有主题。"""
    text = args.get("text")
    path = args.get("path")
    if not isinstance(text, str) and not isinstance(path, str):
        raise KernelError("INVALID_THEME", "没有给主题文件")
    imported = theme_mod.import_from(path=path, text=text if isinstance(text, str) else None)
    _save_theme(ctx, imported)
    append_log(f"[INFO] theme.import ← {path or '(界面选择的文件)'}")


# ---------------------------------------------------------------- 命令：数据包
_SUPPORTED = f"支持的只有 {PACK_MAGIC.decode()} v{PACK_VERSION}（文件头 {PACK_HEADER_BYTES} 字节）"


def _pack_error(reason: str) -> KernelError:
    """所有「包不认」的失败都带上同一条格式说明：用户得知道该换成什么。"""
    return KernelError("PACK_INVALID", f"{reason}；{_SUPPORTED}")


def _head_from_args(args: dict[str, Any]) -> tuple[bytes, str, int | None]:
    """取数据包的头 12 字节：`path` 读盘 / `head_b64` 由界面文件选择器送上来。"""
    path = args.get("path")
    if isinstance(path, str) and path.strip():
        target = Path(path)
        try:
            size = target.stat().st_size
            with open(target, "rb") as fh:
                return fh.read(PACK_HEADER_BYTES), target.name, size
        except FileNotFoundError:
            raise _pack_error(f"找不到数据包：{target}") from None
        except OSError as exc:
            raise _pack_error(f"读不了数据包：{exc}") from None
    head_b64 = args.get("head_b64")
    if isinstance(head_b64, str) and head_b64.strip():
        try:
            head = base64.b64decode(head_b64, validate=True)
        except (binascii.Error, ValueError):
            raise _pack_error("文件头不是合法的 base64") from None
        name = str(args.get("name") or "（未命名）")
        size = args.get("bytes") if isinstance(args.get("bytes"), int) else None
        return head, name, size
    raise _pack_error("没有选到文件")


def _check_pack_header(head: bytes) -> int:
    """校验头：magic + 版本 + 头长得够。返回版本号；不认识就抛 `PACK_INVALID`。"""
    if len(head) < PACK_HEADER_BYTES:
        raise _pack_error(f"文件太短：只有 {len(head)} 字节，读不出 {PACK_HEADER_BYTES} 字节的文件头")
    if head[:len(PACK_MAGIC)] != PACK_MAGIC:
        raise _pack_error("不认识的数据包格式")
    version, header_bytes = struct.unpack("<HH", head[len(PACK_MAGIC):PACK_HEADER_BYTES])
    if version != PACK_VERSION:
        raise _pack_error(f"数据包版本 {version} 不支持（本版只认 v{PACK_VERSION}）")
    if header_bytes < PACK_HEADER_BYTES:
        raise _pack_error(f"文件头长度 {header_bytes} 小于 {PACK_HEADER_BYTES} 字节")
    return version


def cmd_data_import_pack(ctx: Any, args: dict[str, Any]) -> None:
    """`data.import_pack {path?|head_b64?,name?,bytes?}`：PC 端只做文件选择 + 头校验。

    通过就记一笔 `<JJS_ROOT>/minute_pack.json`（设置页显示「已校验」）；不通过给中文错误，
    绝不静默失败（票面判据 4）。
    """
    head, name, size = _head_from_args(args)
    version = _check_pack_header(head)
    marker = {
        "name": name,
        "path": str(args.get("path")) if isinstance(args.get("path"), str) else None,
        "size": size,
        "version": version,
        "checked_at": _now(),
    }
    write_json_atomic(Path(ctx.root) / PACK_MARKER, marker)
    append_log(f"[INFO] data.import_pack 校验通过：{name}（v{version}）")


# ---------------------------------------------------------------- 注册
def register_commands() -> None:
    """把本票的 7 条命令挂上（`api.py` import 本模块时执行一次）。"""
    bridge.register("settings.update", cmd_settings_update)
    bridge.register("theme.toggle", cmd_theme_toggle)
    bridge.register("theme.set", cmd_theme_set)
    bridge.register("theme.reset", cmd_theme_reset)
    bridge.register("theme.export", cmd_theme_export)
    bridge.register("theme.import", cmd_theme_import)
    bridge.register("data.import_pack", cmd_data_import_pack)


register_commands()

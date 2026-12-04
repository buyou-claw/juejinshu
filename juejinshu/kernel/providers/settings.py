"""`settings` / `theme` 两个分区 + 本票的 7 条命令（票 12）。

`docs/03` §5 里归本票的命令：`theme.toggle` / `theme.set` / `theme.reset` /
`theme.export` / `theme.import` / `settings.update` / `data.import_pack`。
实现落在本文件，命令挂在 `bridge.register()`（其它票照同一路子接自己的命令）。

三条边界（`docs/02` §6/§10、`docs/03` §9）：

1. 设置是「下一局的默认参数」：写 `cache/config.json`，**不碰**正在跑的那一局；
2. 主题是「一份布局两套颜色」：写 `cache/theme.json`（schema 1），坏文件回退默认 + 日志；
3. 均线色与红涨绿跌不在可调范围：`theme.set` 只认 8 个界面色 + `radius`/`fontScale`。

第 4 条是本批（release-1.0）补的：**设置·数据段的「分钟数据包」说的是导入状态，不是档位**。
三态 = 未导入 / 已校验 / 版本不符，判据是「内核此刻读的包」（`JJS_PACK`）与导入记录
（`<data_root>\\minute_pack.json`）；格式校验一律走 `data/filepack.py`（`adr/0017`），
本次包导入**不复制整包**（7.41 GB 的包两端读同一个文件，`adr/0022` 决定 7）。
"""
from __future__ import annotations

import base64
import binascii
import datetime as _dt
import inspect
import os
import shutil
from pathlib import Path
from typing import Any

from ... import version
from ...core import config
from ...core import paths
from ...core import theme as theme_mod
from ...core.errors import KernelError
from ...core.store import append_log, read_json, write_json_atomic
from ...data import filepack
from .. import bridge

# ---------------------------------------------------------------- 分钟数据包（票 12）
#
# 格式真值是 `docs/adr/0017-数据包格式与自足APK口径.md`，**常量只在 `data/filepack.py`**
# （§1.3：同一批五个人照着两份数值清单写，改了一份就是「格式没变但读不出来」）。
# 所以这里一个格式数字都不写：magic / 版本 / 头长 / 索引定长 / 记录定长 / 错误码全部
# 从 `filepack` 取。票 12 之前这里另有一套 12 字节伪头（`adr/0004` 的旧形状）与本文件
# 自己的 magic 常量 —— 那套是假格式（真包头 160 B），连同「读前 12 字节就算通过」的路径
# 一起删净：现在只剩 `_supported()` / `inspect_pack()` 两个出口，判据全在 `filepack`。

#: 导入记录（`data_root()` 下，不进仓库）：**只记路径与校验读数，不复制包本体**。
PACK_MARKER = "minute_pack.json"

#: 导入前要在这个盘上留的余量：标记 + 解出来的索引（3,789 × 112 B ≈ 0.42 MB）+ 日志与临时文件。
#: PC 走「原地校验」，包本体不复制，所以门槛远小于「拷副本」那条路（见 `import_need()`）。
IMPORT_RESERVE_BYTES = 8 * 1024 * 1024

#: 设置·数据段的三个状态（票 12）。`text` 与 `minute_pack_view` 的字段由 `_pack_status()`
#: 一处拼出来 —— 界面只负责把 `settings.minute_pack` 原样印出来（`docs/02` §6）。
PACK_NONE, PACK_VERIFIED, PACK_MISMATCH = "none", "verified", "mismatch"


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


# ---------------------------------------------------------------- 数据包：路径与标记
def _data_root(ctx: Any) -> Path:
    """运行期数据根：`paths.data_root()`（`JJS_DATA_ROOT` → `JJS_ROOT` → 仓库 `cache`）。

    显式换了 `ctx.root`（测试 / 嵌入）而环境里没给根 → 用 `ctx.root`：内核把
    `config.json` / `theme.json` / `records/` 都写在那儿，标记再写去别处就成了
    「一个进程两套运行期数据」。环境给了根就以环境为准（门的隔离靠它）。
    """
    given = (os.environ.get(paths.ENV_DATA_ROOT, "").strip()
             or os.environ.get(paths.ENV_ROOT, "").strip())
    if given:
        return paths.data_root()
    return Path(getattr(ctx, "root", None) or paths.data_root())


def marker_path(ctx: Any) -> Path:
    """导入记录落在 `<data_root>\\minute_pack.json`（运行期数据根，不进仓库）。"""
    return _data_root(ctx) / PACK_MARKER


def _read_marker(ctx: Any) -> dict[str, Any] | None:
    """读导入记录；没有 / 读坏了就是 `None`（坏标记不该把设置页一起带走）。"""
    got = read_json(marker_path(ctx), dict)
    if isinstance(got, dict) and str(got.get("path") or "").strip():
        return dict(got)
    return None


def _fmt_day(date: int) -> str | None:
    """`20250102` → `"2025-01-02"`；0 → `None`（与 `filepack._fmt` 同口径，不另立一套）。"""
    return filepack._fmt(date)                              # noqa: SLF001 — 同一个口径


def _supported() -> str:
    """「支持什么格式」那一句 —— 数字全部来自 `filepack`，这里不抄第二份。"""
    return (f"{filepack.MAGIC.decode()} v{filepack.FORMAT_VERSION}"
            f"（文件头 {filepack.HEADER_LEN} B、索引 {filepack.INDEX_REC} B/票、"
            f"K 线 {filepack.REC} B/根、整文件 sha256 + 每块 CRC32）")


# ---------------------------------------------------------------- 数据包：校验与空间
def free_bytes(path: Path | str) -> int | None:
    """这个盘还剩多少（字节）；读不到 → `None`（不编一个数出来）。"""
    try:
        return int(shutil.disk_usage(str(path)).free)
    except OSError:
        return None


def import_need(size: int, *, copies: bool = False) -> int:
    """导入要留的空间：**PC 不复制包**（`adr/0022` 决定 7：两端读同一个文件）。

    * 原地校验（PC / `JJS_PACK`）→ 标记 + 索引缓存，`IMPORT_RESERVE_BYTES`；
    * 拷副本（设备侧把包放进私有目录，`adr/0022` 决定 2）→ **2 × 体积**（源 + 副本）。

    同一个函数给两条路算门槛，免得「PC 要 15 GB」「设备要 8 GB」这种两套说法。
    """
    return int(size) * 2 if copies else IMPORT_RESERVE_BYTES


def _preflight_space(directory: Path, need: int, *, what: str = "导入") -> int | None:
    """**动手之前**问空间（票面判据 3）：不够就 `PACK_NO_SPACE`，并写出还差多少。"""
    free = free_bytes(directory)
    if free is not None and free < need:
        raise KernelError(
            "PACK_NO_SPACE",
            f"空间不够：{what}要在 {directory} 留 {_fmt_size(need)}，现在只剩 "
            f"{_fmt_size(free)}，还差 {_fmt_size(need - free)}")
    return free


def inspect_pack(path: Path | str) -> dict[str, Any]:
    """验一个 `.jjspack`：**文件头 → 证券索引 → 整文件摘要**（`adr/0017` §3 的装包路径）。

    坏包一律由 `filepack` 抛 `PackError`，本函数**不吞、不改错误码、不返回半截读数**：

    | 坏法 | 错误码 |
    |---|---|
    | 错 magic（不是包 / 拷了别的文件） | `PACK_BAD_MAGIC` |
    | 错版本（format_version 高于本实现） | `PACK_BAD_VERSION` |
    | 截断（文件比头里声明的短 / 索引与块对不上） | `PACK_BLOCK_TRUNCATED` |
    | 字节被改（块 CRC32 / 整文件摘要不符） | `PACK_CHECKSUM_MISMATCH` |
    | 索引越界（条数或偏移与头不符） | `PACK_INDEX_OUT_OF_RANGE` |

    摘要那一遍是整文件 sha256（7.41 GB 约 10–30 s）：**只在导入这条路上跑**，不进快照、
    不进读取路径（`adr/0017` §3：两层校验分工，合并就是把随机开局变成几分钟）。
    """
    target = Path(path)
    packed = filepack.FilePack(target)          # 160 B 头 + 索引（逐条查偏移是否落在数据区）
    try:
        header = packed.header
        packed.verify()                         # 整文件 sha256（头里那 32 B 按 0 参与）
    finally:
        packed.close()
    return {
        "path": str(target),
        "name": target.name,
        "size": int(target.stat().st_size),
        "format_version": int(header.format_version),
        "packer_version": int(header.packer_version),
        "codes": int(header.code_count),
        "digest": header.file_digest.hex(),
        "digest8": header.file_digest.hex()[:8],
        "minute_start": _fmt_day(header.first_minute_date),
        "minute_end": _fmt_day(header.last_minute_date),
        "daily_start": _fmt_day(header.first_daily_date),
        "daily_end": _fmt_day(header.last_daily_date),
    }


#: 标记指向的包的头读数，按 `(路径, mtime_ns, size)` 缓存：快照 4 Hz 会一直问同一只包。
_MARKER_PROBE_CACHE: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}


def _probe_marker_pack(marker: dict[str, Any]) -> dict[str, Any]:
    """标记指向的包现在还认不认 —— 只读 160 B 头，不动包、不复制、不验摘要。

    返回 `{ok, code, text, format_version, size}`。**版本不符要报出那个版本号**：
    `read_header()` 在版本偏高时只抛错，所以补一次 `peek_version()`（只读 12 字节）。
    """
    raw = marker.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return {"ok": False, "code": "RESOURCE_MISSING", "text": "导入记录里没有包路径"}
    target = Path(raw)
    try:
        info = target.stat()
    except OSError:
        return {"ok": False, "code": "RESOURCE_MISSING", "text": f"包不在了：{target}"}
    stamp = (int(info.st_mtime_ns), int(info.st_size))
    cached = _MARKER_PROBE_CACHE.get(raw)
    if cached is not None and cached[0] == stamp:
        return dict(cached[1])
    try:
        header = filepack.read_header(target)
    except KernelError as exc:
        result: dict[str, Any] = {
            "ok": False, "code": exc.code, "text": exc.text,
            "size": int(info.st_size),
            "format_version": (filepack.peek_version(target)
                               if exc.code == filepack.PACK_BAD_VERSION else None),
        }
    else:
        result = {"ok": True, "code": None, "text": "",
                  "size": int(info.st_size),
                  "format_version": int(header.format_version),
                  "digest": header.file_digest.hex()}
    if len(_MARKER_PROBE_CACHE) > 8:                        # 只留最近几只包，别长成缓存泄漏
        _MARKER_PROBE_CACHE.clear()
    _MARKER_PROBE_CACHE[raw] = (stamp, dict(result))
    return result


def _same_path(left: Any, right: Any) -> bool:
    """两个路径说的是不是同一个文件（大小写与分隔符都不较真：Windows）。"""
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    try:
        return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))
    except (OSError, ValueError):
        return left == right


def _pack_status(ctx: Any) -> dict[str, Any]:
    """设置·数据段的三个状态（票 12）：`none` 未导入 / `verified` 已校验 / `mismatch` 版本不符。

    事实只有两处：**内核此刻读的包**（`ctx.pack`，`JJS_PACK` 那条缝）与**导入记录**
    （`data_root()/minute_pack.json`）。本函数只读：不动盘、不复制包、不重算摘要
    （摘要的读数在标记里；没标记就报包头自称的那一条，`digest_source` 写明来源）。

    `text` 就是设置页那一行印的字（`settings.minute_pack`），措辞只在这里拼一次。
    """
    marker = _read_marker(ctx)
    live = getattr(ctx, "pack", None)
    live_path = getattr(ctx, "pack_path", None)
    live_header = getattr(live, "header", None) if live is not None else None
    probed = _probe_marker_pack(marker) if marker is not None else None

    def view(state: str, text: str, *, path: Any = None, name: Any = None,
             version: Any = None, size: Any = None, digest: Any = None,
             digest_source: Any = None, codes: Any = None, checked_at: Any = None,
             hint: str = "") -> dict[str, Any]:
        return {
            "state": state,
            "text": text,
            "path": path,
            "name": name,
            "format_version": version,
            "size": size,
            "size_text": _fmt_size(size) if size else None,
            "digest8": (digest or "")[:8] or None,
            "digest_source": digest_source,
            "codes": codes,
            "checked_at": checked_at,
            "hint": hint,
            "live_path": live_path,
            "live_source": str(getattr(ctx, "pack_source", "none") or "none"),
        }

    # ① 版本不符：标记指向的包能读出头，但格式版本高于本实现（`adr/0017` §2 决定 3）
    if probed is not None and probed.get("code") == filepack.PACK_BAD_VERSION:
        got = probed.get("format_version")
        name = Path(str(marker.get("path"))).name
        return view(PACK_MISMATCH,
                    f"版本不符 · {name}：格式 v{got}，本版只认 v{filepack.FORMAT_VERSION}",
                    path=marker.get("path"), name=name, version=got,
                    size=probed.get("size"), checked_at=marker.get("checked_at"),
                    hint="这一份不会被读（不猜、不降级）；换 v1 格式的包，或升级程序")

    # ② 标记在、包读不了（不见了 / 头坏了 / 不是包）：退回「未导入」，把原因写进 hint
    if probed is not None and not probed["ok"]:
        return view(PACK_NONE, "未导入",
                    hint=f"导入记录指向的包读不了：{probed['text']}")

    # ③ 标记在、头也读得出来，但**不是当初验过的那一份**（大小变了 = 被换过）：
    #    摘要这时候不能照抄标记里的（那是老包的），所以不给「已校验」，要人重新导入一次
    if (probed is not None and probed["ok"] and marker.get("size")
            and int(probed.get("size") or 0) != int(marker.get("size"))):
        name = Path(str(marker.get("path"))).name
        return view(PACK_NONE, "未导入",
                    path=str(marker.get("path")), name=name,
                    size=probed.get("size"),
                    hint=f"{name} 与导入记录对不上（记的是 {_fmt_size(int(marker['size']))}，"
                         f"盘上是 {_fmt_size(int(probed['size']))}）：重新导入一次再读")

    # ③ 已校验：内核正在读这只包（`JJS_PACK` → `FilePack` 起得来 = 头与索引都过了）
    if live is not None and isinstance(live_path, str):
        same = marker is not None and _same_path(marker.get("path"), live_path)
        if same:
            digest = marker.get("digest")
            source = "marker"
            version = marker.get("format_version")
            size = marker.get("size")
            codes = marker.get("codes")
            checked_at = marker.get("checked_at")
        else:
            digest = live_header.file_digest.hex() if live_header is not None else None
            source = "header"
            version = int(live_header.format_version) if live_header is not None else None
            size = int(live_header.file_length) if live_header is not None else None
            codes = int(live_header.code_count) if live_header is not None else None
            checked_at = None
        name = Path(live_path).name
        return view(PACK_VERIFIED, _verified_text(name, version, size, digest),
                    path=live_path, name=name, version=version, size=size,
                    digest=digest, digest_source=source, codes=codes, checked_at=checked_at,
                    hint="" if same else "这只包是 JJS_PACK 给的，没走过导入记录")

    # ④ 标记在、包也读得出来，但本进程没在用它（JJS_PACK 没指、或指了别的文件）
    if probed is not None and probed["ok"]:
        name = marker.get("name") or Path(str(marker.get("path"))).name
        return view(PACK_VERIFIED,
                    _verified_text(name, marker.get("format_version"),
                                   marker.get("size"), marker.get("digest")) + "（重启后生效）",
                    path=marker.get("path"), name=name,
                    version=marker.get("format_version"), size=marker.get("size"),
                    digest=marker.get("digest"), digest_source="marker",
                    codes=marker.get("codes"), checked_at=marker.get("checked_at"),
                    hint="包已校验；本进程读的不是它 —— 换包要重启内核（adr/0017 §6 第 4 条）")

    # ⑤ 什么都没有
    return view(PACK_NONE, "未导入",
                hint="还没有导入记录；JJS_PACK 指向一个 .jjspack 即可读包（adr/0017 §6）")


def _verified_text(name: str, version: Any, size: Any, digest: Any) -> str:
    """「已校验」那一行：**哪只包 + 格式版本 + 体积 + 摘要前 8 位**（`adr/0022` 决定 5）。"""
    parts = [f"已校验 · {name}"]
    if version is not None:
        parts.append(f"v{version}")
    if size:
        parts.append(_fmt_size(int(size)))
    if digest:
        parts.append(str(digest)[:8])
    return " · ".join(parts)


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
    pack = _pack_status(ctx)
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
        "minute_pack": pack["text"],
        "records_dir": str(ctx.root / "records"),
        # 关于 1
        "version": version(),
        # 元数据 / 能力位
        "meta": config.meta_payload(),
        "minute_pack_view": pack,
        "pack_export": _pack_export_capability(),
        "pack_import": _pack_import_capability(ctx),
        "theme_export_default": str(theme_mod.export_path_default(ctx.root)),
    })
    return payload


def _pack_import_capability(ctx: Any) -> dict[str, Any]:
    """「导入数据包」这条路的门槛与格式（界面照它写提示，票 13 的直接入口也读它）。

    `copies=False` 是 PC 的口径：**原地校验、不复制整包**（`adr/0022` 决定 7）；
    设备侧把包拷进私有目录时按 `need_bytes` 判空间（同一套函数，`import_need(copies=True)`）。
    这里**不给剩余空间**：那是每帧都会变的读数（快照要钉死字节、4 Hz 也犯不上做 syscall），
    空间在 `data.import_pack` 那一下现算，不够就报差额。
    """
    directory = _data_root(ctx)
    need = import_need(0)
    return {
        "formats": [_supported()],
        "magic": filepack.MAGIC.decode(),
        "format_version": int(filepack.FORMAT_VERSION),
        "header_bytes": int(filepack.HEADER_LEN),
        "copies": False,
        "need_bytes": need,
        "need_text": _fmt_size(need),
        "root": str(directory),
        "marker": str(marker_path(ctx)),
        "checks": ["magic", "version", "header", "index", "digest"],
    }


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
def _pack_error(reason: str) -> KernelError:
    """「包不认」的失败都带上同一条格式说明：用户得知道该换成什么（`docs/03` §11）。"""
    return KernelError("PACK_INVALID", f"{reason}；支持的只有 {_supported()}")


def _probe_head(head_b64: str) -> tuple[bytes, int]:
    """浏览器送来的文件头：解码后判 **magic 与版本**（前 12 字节里，`filepack.head_facts`）。

    判不过就按 `filepack` 的错误码抛（`PACK_BAD_MAGIC` / `PACK_BAD_VERSION` /
    `PACK_BLOCK_TRUNCATED`）；判得过也只说明**头是对的**，索引与摘要还要整包。
    """
    try:
        head = base64.b64decode(head_b64, validate=True)
    except (binascii.Error, ValueError):
        raise _pack_error("文件头不是合法的 base64") from None
    return filepack.head_facts(head)


def cmd_data_import_pack(ctx: Any, args: dict[str, Any]) -> None:
    """`data.import_pack {path}`：验整包（头 → 索引 → 整文件摘要）→ 预检空间 → 写标记。

    三条口径（票面判据 2/3，`adr/0017` §3 与 `adr/0022` 决定 7）：

    1. **不复制整包**：标记只记路径与校验读数，PC 与设备读同一个文件；
    2. **空间与版本都在动手之前问**：不够报差额（`PACK_NO_SPACE`）、版本不认识报
       `PACK_BAD_VERSION`（不必把 7.41 GB 验完才发现读不了）；
    3. **浏览器文件选择器只送得上来文件头**（`head_b64`）：magic 与版本能判，
       索引与整文件摘要判不了 —— 于是这里**不给「已校验」**，直接说清要用 `path`。
       假装验过就是票面要删掉的那种假格式。
    """
    path_arg = args.get("path")
    if isinstance(path_arg, str) and path_arg.strip():
        target = Path(path_arg.strip())
        if not target.is_file():
            raise _pack_error(f"找不到数据包：{target}")
        directory = _data_root(ctx)
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise KernelError("PACK_INVALID", f"建不了数据根 {directory}：{exc}") from None
        size = target.stat().st_size
        # 先问空间（余量 + 不复制整包），再读那 7 GB 的摘要
        _preflight_space(directory, import_need(size))
        facts = inspect_pack(target)            # 坏包在这里按 filepack 的错误码抛，不写标记
        marker = dict(facts)
        marker.update({"checked_at": _now(), "verified": True,
                       "checks": ["magic", "version", "header", "index", "digest"]})
        write_json_atomic(marker_path(ctx), marker)
        append_log(f"[INFO] data.import_pack 校验通过：{marker['name']}"
                   f"（v{marker['format_version']}，{_fmt_size(marker['size'])}，"
                   f"摘要 {marker['digest8']}）")
        return

    head_b64 = args.get("head_b64")
    if isinstance(head_b64, str) and head_b64.strip():
        _magic, version = _probe_head(head_b64)
        raise KernelError(
            "PACK_INVALID",
            f"这个文件的头是对的（{filepack.MAGIC.decode()} v{version}），但浏览器只送得上来"
            "文件头：索引范围与整文件摘要验不了，验不了就不能记「已校验」；"
            f"PC 端请用 path 给出包文件的本机路径（JJS_PACK 指向它）。支持的只有 {_supported()}")
    raise _pack_error("没有选到文件")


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

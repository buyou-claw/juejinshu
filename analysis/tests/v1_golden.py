"""v1 黄金对照桥（只读）：现算 v1 的解析/聚合结果，给 v2 当独立真值。

为什么单独一个文件：`docs/04` §4/§10 的口径是 **v1 HEAD `f4fe513` 的代码事实**，
所以「v2 算对了没有」的最终判据只能是「和 v1 同一份数据算出来的数一样」。
本文件**不抄 v1 的代码**，只 `import` 它（`sys.path` 临时加 v1 仓库根），
这样 v1 改了、v2 的对照就跟着改，不会出现「抄了一份然后两边一起错」。

本机没有 v1 仓库 / 没有资源库时不自爆：
`V1_ROOT` / `LIB_PATH` 是 `None`，测试用 `requires_lib` / `requires_v1` 跳过。

只读：不写 v1 仓库、不建缓存文件。
"""
from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest

# v1 仓库根（`yifei_clone/` 的上一层）。可用环境变量改，默认本机路径。
V1_ROOT_ENV = "JJS_V1_ROOT"
DEFAULT_V1_ROOT = r"E:\ai_project\trader-pratice"

# 资源库探测顺序与产品一致：v1 变量 → 本产品变量 → v1 仓库内。
LIB_ENV_VARS = ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB")


def _first_dir(paths: list[str]) -> Path | None:
    for raw in paths:
        if not raw:
            continue
        path = Path(raw)
        if (path / "coverage.db").is_file():
            return path
    return None


def _resolve_lib() -> Path | None:
    env = [os.environ.get(name, "").strip() for name in LIB_ENV_VARS]
    fallback = str(Path(DEFAULT_V1_ROOT) / "resource_lib")
    return _first_dir([*env, fallback])


def _resolve_v1_root() -> Path | None:
    raw = os.environ.get(V1_ROOT_ENV, "").strip() or DEFAULT_V1_ROOT
    root = Path(raw)
    return root if (root / "yifei_clone" / "datasource.py").is_file() else None


LIB_PATH: Path | None = _resolve_lib()
V1_ROOT: Path | None = _resolve_v1_root()

requires_lib = pytest.mark.skipif(LIB_PATH is None, reason="本机没有行情资源库（跳过实测）")
requires_v1 = pytest.mark.skipif(
    V1_ROOT is None or LIB_PATH is None,
    reason="本机没有 v1 仓库或资源库（跳过黄金对照）",
)


@lru_cache(maxsize=1)
def v1() -> Any:
    """v1 的 `yifei_clone.datasource`（进程内只 import 一次）。"""
    assert V1_ROOT is not None
    root = str(V1_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    from yifei_clone import datasource  # noqa: PLC0415 — 延迟到用时才 import

    return datasource


@lru_cache(maxsize=4)
def v1_bars(code: str, kind: str) -> tuple[Any, ...]:
    """用 v1 的 `_unpack_lib_bars` 现算一只票的 bars（`kind` = daily|bars）。"""
    import zlib  # noqa: PLC0415

    assert LIB_PATH is not None
    path = LIB_PATH / kind / f"{code}.bin.z"
    if not path.is_file():
        return ()
    return tuple(v1()._unpack_lib_bars(zlib.decompress(path.read_bytes())))


def v1_daily(code: str) -> tuple[Any, ...]:
    return v1_bars(code, "daily")


def v1_minutes(code: str) -> tuple[Any, ...]:
    return v1_bars(code, "bars")


def v1_week(code: str) -> tuple[Any, ...]:
    return tuple(v1().resample(list(v1_daily(code)), "week"))


def v1_month(code: str) -> tuple[Any, ...]:
    return tuple(v1().resample(list(v1_daily(code)), "month"))


def v1_merge_minutes(code: str, period: int) -> tuple[Any, ...]:
    """v1 `merge_minutes()` 的整段结果（不折算 —— v2 的折算另算）。"""
    return tuple(v1().merge_minutes(list(v1_minutes(code)), period))


def v1_scale_to_daily(code: str) -> tuple[Any, ...]:
    """v1 `ResourceLibrarySource._scale_to_daily()` 的折算结果（库内日线当因子）。"""
    bars = list(v1_minutes(code))
    if not bars:
        return ()
    src = v1().ResourceLibrarySource.__new__(v1().ResourceLibrarySource)
    # 只借它的折算方法：把需要的两个属性手工接上（不构造主源、不连库）
    src.root = str(LIB_PATH)
    src.bars_dir = str(Path(LIB_PATH) / "bars")
    src._daily_file_cache = {code: list(v1_daily(code))}
    src._scale_cache = {}
    src.primary = None
    return tuple(src._scale_to_daily(code, bars))

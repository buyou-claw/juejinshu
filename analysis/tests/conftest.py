"""pytest 公共设置：把仓库根塞进 sys.path；统一「这一批测试看的是哪个资源库」。

为什么要在 conftest 里定资源库：测试里有两套探测
* `v1_golden.LIB_PATH`（测试真值的来源，找不到 v1 仓库/资源库时跳过实测用例）；
* `KernelContext`（被测内核，走产品自己的四跳探测 `docs/03` §3）。

不设 `YF_RESOURCE_LIB` 时两者会分叉：黄金对照认为「有数据、照测」，而内核认为「没资源库」，
于是满屏 `RESOURCE_MISSING` 假红（2026-11-21 合并票 13 时实测 38 条）。这里把测试侧的
结论**显式**告诉内核：既然这批用例要拿真数据当基准，就统一用同一个库。

* 环境里已经给了 `YF_RESOURCE_LIB` / `JJS_RESOURCE_LIB` → 尊重它，不动；
* 都没有、本机也找不到 v1 资源库 → 什么都不设，需要数据的用例按 `requires_lib` 跳过；
* 显式要验「没有资源库」的用例自己在函数里 `monkeypatch.delenv(...)`，不受影响。
"""
from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_ENV_VARS = ("YF_RESOURCE_LIB", "JJS_RESOURCE_LIB")


def _bridge_resource_lib() -> str | None:
    if any(os.environ.get(name, "").strip() for name in _ENV_VARS):
        return None
    try:
        from v1_golden import LIB_PATH  # 同目录，pytest 已把 tests 放进 sys.path
    except Exception:  # pragma: no cover - 极端情况下没有 v1_golden 也不该拖垮收集
        return None
    if LIB_PATH is None:
        return None
    return str(LIB_PATH)


_BRIDGED = _bridge_resource_lib()
if _BRIDGED:
    os.environ["YF_RESOURCE_LIB"] = _BRIDGED

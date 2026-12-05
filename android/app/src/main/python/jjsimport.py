"""APK 侧「装数据」的容器胶水（票 13）。

和 `jjsboot.py` 一样：**这不是产品内核的一部分**，是容器（`MainActivity`）的一只手。
它只做三件产品不关心的事，每个函数的算法都在产品里（`adr/0017` §6 的唯一那道缝）：

| 这个函数 | 谁在用 | 真值在哪 |
|---|---|---|
| `pack_home(root)` / `first_pack(root)` | 壳决定包放哪、启动时读哪个 | `providers/settings.py::pack_home/find_pack`（同一份，不另写） |
| `space_plan(root, size)` | 选完文件、**动手之前**问空间 | `settings.pack_import_plan()`（2 × 体积、差额现算，`adr/0022` 决定 2） |
| `facts(pack, out)` | 真机取证据：以为 PC 上同一份包作对照 | `domain/periods.py` 的 8 周期（与内核同一份聚合） |

**为什么 `facts` 在容器里而不在 `/api/*` 上**：双盲的快照按设计只给「已揭示 + 左侧窗口」，
不会给你整条序列；而要回答「设备上装的这份包与 PC 读的同一份是否一致」又必须读整条。
所以这条读整条的路只存在于**证据环**（`-e facts` 起一次、写一个 json、人看），
不进产品 API、也不给界面开开关。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

#: 证据文件的名字（壳写在 `<jjs-root>/pack-facts.json`；`run-as cat` 一条命令就取走）。
FACTS_NAME = "pack-facts.json"

#: `facts()` 默认抽几只票（首 / 中 / 尾）：全量包 3,789 只逐只聚合会让证据环跑成分钟级。
DEFAULT_SAMPLE = 3


def pack_home(root: Any) -> str:
    """包落位的目录：`<root>/pack`（与内核 `settings.pack_home()` 同一个式子）。"""
    from juejinshu.kernel.providers import settings      # noqa: PLC0415 — 起内核才要

    return str(settings.pack_home(Path(str(root))))


def first_pack(root: Any) -> str:
    """`<root>/pack` 里那一个 `.jjspack`；没有就回空串（Java 侧拿空串当「没装数据」）。

    `.part` 不认：导入没做完的那份在断电之后必须是**看不见**的（票 13 判据 4）。
    """
    from juejinshu.kernel.providers import settings      # noqa: PLC0415

    found = settings.find_pack(Path(str(root)))
    return str(found) if found is not None else ""


def space_plan(root: Any, size: Any) -> dict[str, Any]:
    """动手之前的空间计划（`ok` / `need` / `free` / `short` / `text`）—— 全部来自内核那一个函数。

    `size` 由 Java 从 `OpenableColumns.SIZE` 读到；读不到时传 -1/0（内核按「要 0 字节」算，
    `ok` 恒真：不因为量不到就挡人，但也不编一个剩余空间出来）。

    **`text` 一律是 `str`**（不是 `None`）：壳那边只会 `toString()`（Chaquopy 的 `PyObject`
    没有 `isNone()`，2026-12-05 真机上编译期就撞了这一条）。
    """
    from juejinshu.kernel.providers import settings      # noqa: PLC0415

    plan = dict(settings.pack_import_plan(int(size or 0), settings.pack_home(Path(str(root)))))
    plan["text"] = str(plan.get("text") or "")
    return plan


def facts(pack_path: Any, out_path: Any = None, sample: int = DEFAULT_SAMPLE) -> dict[str, Any]:
    """一份包的三组读数：票数 / 年份区间 / 8 个周期各自的根数（按票抽样）。

    读法就是内核那一套：`periods.open_pack(JJS_PACK=…)` → `bars(code, period)`。
    设备与 PC 各跑一次，三组读数逐项比 —— 这就是「装完后与 PC 抽样一致」的证据。
    """
    from juejinshu import version                        # noqa: PLC0415
    from juejinshu.domain import periods                 # noqa: PLC0415

    target = Path(str(pack_path))
    started = time.time()
    pack = periods.open_pack(env={"JJS_PACK": str(target)})
    if pack is None:                                     # pragma: no cover - 壳保证给了路径
        raise RuntimeError("读不到这个包：%s" % target)
    header = pack.header
    codes = [str(row["code"]) for row in pack.lib.stocks()]
    picked = _sample(codes, max(1, int(sample)))
    per_period: dict[str, dict[str, int]] = {}
    for code in picked:
        per_period[code] = {period: len(pack.bars(code, period)) for period in periods.PERIODS}
    out: dict[str, Any] = {
        "pack": str(target),
        "name": target.name,
        "bytes": int(target.stat().st_size),
        "version": version(),
        "codes": int(header.code_count),
        "stocks": len(codes),
        "daily_start": _day(header.first_daily_date),
        "daily_end": _day(header.last_daily_date),
        "minute_start": _day(header.first_minute_date),
        "minute_end": _day(header.last_minute_date),
        "format_version": int(header.format_version),
        "digest8": header.file_digest.hex()[:8],
        "sampled": picked,
        "periods": per_period,
        "totals": {period: sum(row[period] for row in per_period.values())
                   for period in periods.PERIODS},
        "seconds": round(time.time() - started, 2),
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if out_path not in (None, ""):
        out_file = Path(str(out_path))
        out_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_file.with_name(out_file.name + ".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, out_file)
    return out


def _sample(codes: list[str], count: int) -> list[str]:
    """首 / 中 / 尾三只（不足就全给）：抽样要能复现，所以不是随机。"""
    if len(codes) <= count:
        return list(codes)
    if count == 1:
        return [codes[0]]
    step = (len(codes) - 1) / float(count - 1)
    return [codes[int(round(i * step))] for i in range(count)]


def _day(value: Any) -> str | None:
    """`20260227` → `"2026-02-27"`；0 → `None`（与 `filepack._fmt` 同口径）。"""
    from juejinshu.data import filepack                  # noqa: PLC0415

    return filepack._fmt(int(value or 0))                # noqa: SLF001 — 同一个口径

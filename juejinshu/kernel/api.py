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
from ..domain import periods
from .providers import home, live, settle, settings as settings_provider, tools

# 分区归属（一个 provider 一票，顺序即拼装顺序）
PROVIDERS = (home, live, settle, settings_provider, tools)

DEFAULT_CAPABILITIES = {"touch": False, "file_import": True,
                        "window_controls": True, "dpi": 1.0}


class KernelContext:
    """内核运行期状态：一个进程一份，命令与快照共用。

    数据源有两条路（`format.md` §7 的唯一缝）：`JJS_PACK` 有值就读单文件数据包，
    没有就走资源库目录。**选择只在启动时做一次**（换包 = 重启内核，P4 再谈热换）：

    * `pack_source` / `pack_path`：`"pack"` / `"directory"` / `"none"` 与它对应的路径
      （快照 `data.source` / `data.pack_path` 原样报出去）；
    * `pack`：包模式下是接上 8 周期聚合的 `FilePack`（坏包 / 路径不在 → 这里就抛，
      **不静默回落到目录**）；目录模式下是 `None`；
    * `resource`：包模式下就是 `pack.lib`（鸭子类型的包目录），于是 `session._resource()`、
      `domain/pool.py`、`home` 的 `summary` / `calendar_values` 一行不改就能跑。
    """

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
        # 取数口唯一的一条缝：包优先；包读不了就抛，不许悄悄退回目录（`format.md` §7）
        self.pack_source, self.pack_path = periods.pack_source()
        self.pack = periods.open_pack() if self.pack_source == periods.PACK else None
        if self.pack is not None:
            self.resource = self.pack.lib
        else:
            self.resource = (resource_lib if resource_lib is not None
                             else resource_mod.find_resource_lib())
            # 目录模式：`data.pack_path` 报**实际用的那个库**（`resource_lib=` 注入也要同源，
            # 否则快照里 `resource_path` 与 `pack_path` 会各说一套）
            if self.resource is not None:
                self.pack_source = periods.DIRECTORY
                self.pack_path = str(getattr(self.resource, "path", "") or "")
            else:
                self.pack_source, self.pack_path = periods.NONE, None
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


# ---------------------------------------------------------------- 序列化前的瘦身（tablet-p1 票 02）
#: 图形数据的小数位上限。只作用于 `chart.bars[].o/h/l/c/v` 与 `chart.indicators.*`；
#: `account` / `trades` / `settlement` / `settings` / `session` 一个字节都不动（口径照 `docs/04`）。
CHART_DECIMALS = 3
#: `chart.bars[]` 行里要收敛的五个价位键（`t` 是时间戳，`docs/03` §7）
BAR_VALUE_KEYS = ("o", "h", "l", "c", "v")


def _chart_number(value: float, digits: int = CHART_DECIMALS) -> float:
    """一个浮点收敛到 `digits` 位；`-0.0` 归一成 `0.0`（JSON 里不留负零）。

    只是 `round()`，**不**补零、**不**转字符串：整数值照样是 `1000.0`（`json` 的最短表示），
    不会写出 `1000.000`。
    """
    rounded = round(value, digits)
    return 0.0 if rounded == 0 else rounded


def _slim_value(value: Any) -> Any:
    """递归收敛容器里的浮点（dict / list / tuple 造新对象；其它类型原样返回）。"""
    if isinstance(value, float):
        return _chart_number(value)
    if isinstance(value, dict):
        return {key: _slim_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_slim_value(item) for item in value]
    return value


def _slim_bar(row: dict[str, Any]) -> dict[str, Any]:
    """一行 `chart.bars`：只收敛那五个价位键，`t` 与将来加的键原样带过。"""
    out = dict(row)
    for key in BAR_VALUE_KEYS:
        got = out.get(key)
        if isinstance(got, float):
            out[key] = _chart_number(got)
    return out


def slim(snapshot: dict[str, Any]) -> dict[str, Any]:
    """**序列化前的纯函数**：收敛 `chart` 里两处图形数据的小数位（`tablet-p1` 票 02）。

    为什么在组装之后、序列化之前：

    * `domain` / `providers` 的返回值是**口径真值**（`docs/04` 的价位与指标），精度收敛只
      属于「传输」这一层 —— 放在这里，`domain` 层单测的期望值一行都不用改；
    * 只碰 `chart.bars[].o/h/l/c/v` 与 `chart.indicators.*`；其余分区（账目、成交、结算、
      设置、会话）与 `chart` 的其它键**原样引用**（4 Hz 每帧都跑，不深拷贝不搬账目）；
    * 纯函数：不就地改入参，返回新 dict（同一份快照再序列化还是原值）。

    为什么不改 provider 的返回值：`live._bar_row()` / `indicators.compute()` 是双盲口径的
    唯一真值来源，也是「指标末值 == 只喂已揭示 bars 现算」那条判据的对照物；在那里取整
    等于把口径改成了约数。
    """
    chart = snapshot.get("chart")
    if not isinstance(chart, dict):
        return snapshot
    out = dict(snapshot)
    trimmed = dict(chart)
    bars = chart.get("bars")
    if isinstance(bars, list):
        trimmed["bars"] = [_slim_bar(row) if isinstance(row, dict) else row for row in bars]
    if "indicators" in chart:
        trimmed["indicators"] = _slim_value(chart["indicators"])
    out["chart"] = trimmed
    return out

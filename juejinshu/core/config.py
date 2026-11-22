"""Settings：v1 `engine.Settings` 的 15 项去掉 `keep_lines` = **14 项** + `config.json` 读写。

字段名、默认值、取值范围照 v1（`docs/00` D03），**不改名**：存档、CSV、设置页
都按这些名字对齐。v0.1 删了「保留画线」（画线工具在 v1 就没了，这个开关不起作用，
`adr/0010` 的后果段、`.scratch/v0.1/spec.md` 的「删字段」）：读旧配置时该键被
`from_dict` 的 `FIELD_META` 白名单自然忽略，不报错、也不记坏值日志。
设置里的值是「下一局的默认参数」，不影响已开局（`docs/02` §6）。

坏文件、坏取值都**逐字段回退默认**并记日志，不弹窗、不崩（`docs/03` §3）。
`settings.update` 走 `parse_update()`：**严格**（坏值给中文错误、一个字节都不写），
因为那是用户按下去的动作；`load()` 才是宽容的那一侧（文件是机读状态，不是命令）。
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths, store
from .errors import KernelError
from .store import append_log


@dataclass(slots=True)
class Settings:
    """一局训练的默认参数。字段顺序即 v1 的顺序（`keep_lines` 已删，v0.1）。"""

    initial_cash: float = 100000.0
    fee_rate: float = 0.003
    lot: int = 100
    allow_short: bool = False
    allow_t0: bool = False
    hide_date: bool = True
    hide_name: bool = True
    forbid_back: bool = False
    span_days: int = 313
    random_stock: bool = True
    clear_watchlist: bool = False
    set_stop_on_buy: bool = False
    price_limit: bool = True
    pool_filter: str = "stock"

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Settings":
        """宽容读入：坏字段回默认并记日志（`docs/03` §3：坏文件不弹窗、不崩）。"""
        raw = data or {}
        base: dict[str, Any] = {}
        for name in FIELD_META:
            if name not in raw:
                continue
            value, ok = _coerce(name, raw[name])
            if not ok:
                append_log(f"[WARN] config.json 的 {name}={raw[name]!r} 不合法；"
                           f"该字段用默认值 {value!r}")
            base[name] = value
        return cls(**base)

    def validated(self) -> "Settings":
        """逐字段纠错：非法 / 缺失 / 类型不对 → 该字段回默认值。"""
        fixed: dict[str, Any] = {}
        for name in FIELD_META:
            fixed[name] = _coerce(name, getattr(self, name))[0]
        return Settings(**fixed)


DEFAULT = Settings()

#: v0.1 删掉的字段名。读入时 `from_dict` 只遍历 `FIELD_META`，它们本来就被忽略；
#: 这一条管的是**写回**：`save()` 保留非 `Settings` 键（票 08 的指标选择也住这个文件），
#: 如果不点名，旧 `config.json` 里的死键会一代代跟着活到新版（票面判据「config 里不再有它」）。
RETIRED_KEYS: tuple[str, ...] = ("keep_lines",)

# ---------------------------------------------------------------- 设置页的落位
# `docs/03` §6 的 14 个 `settings.field.<name>` 定稿名，**逐字照抄、不许改名**：
# 训练 8（= v1 `Settings` 字段名，`keep_lines` 已删）+ 外观 2 + 数据 3 + 关于 1（只读显示行）。
PAGE_FIELDS: tuple[str, ...] = (
    "initial_cash", "span_days", "fee_rate", "allow_short", "allow_t0", "price_limit",
    "pool_filter", "set_stop_on_buy",
    "theme", "font_scale",
    "resource_path", "minute_pack", "records_dir",
    "version",
)

SECTIONS: tuple[str, ...] = ("appearance", "training", "data", "about")

# 每一段露哪些字段（`docs/02` §6 的表；数据段与关于段只有只读行）
SECTION_FIELDS: dict[str, tuple[str, ...]] = {
    "appearance": ("theme", "font_scale"),
    "training": PAGE_FIELDS[:8],
    "data": ("resource_path", "minute_pack", "records_dir"),
    "about": ("version",),
}

# 字号档位（`docs/02` §6「小/中/大」）：界面点一下轮一档，内核只认这三个值。
FONT_SCALES: tuple[tuple[float, str], ...] = ((0.9, "小"), (1.0, "中"), (1.15, "大"))

# 字段元数据：标签给设置页、range 给校验、section 给四个 tab。
FIELD_META: dict[str, dict[str, Any]] = {
    "initial_cash": {"label": "初始资金", "kind": "float", "section": "training",
                     "min": 1000.0, "max": 100_000_000.0, "step": 1000.0, "unit": "元"},
    "fee_rate": {"label": "交易费率", "kind": "float", "section": "training",
                 "min": 0.0, "max": 0.05, "step": 0.0005, "unit": ""},
    "lot": {"label": "每手股数", "kind": "int", "section": "training",
            "min": 1, "max": 100_000, "step": 100, "unit": "股"},
    "allow_short": {"label": "允许做空", "kind": "bool", "section": "training"},
    "allow_t0": {"label": "允许 T+0", "kind": "bool", "section": "training"},
    "hide_date": {"label": "隐藏日期", "kind": "bool", "section": "training"},
    "hide_name": {"label": "隐藏股票名称", "kind": "bool", "section": "training"},
    "forbid_back": {"label": "禁止 K 线回退", "kind": "bool", "section": "training"},
    "span_days": {"label": "训练跨度", "kind": "int", "section": "training",
                  "min": -100_000, "max": 5000, "step": 1, "unit": "交易日",
                  "note": "<=0 表示不限（回放整条历史）"},
    "random_stock": {"label": "随机选股", "kind": "bool", "section": "training"},
    "clear_watchlist": {"label": "清空自选", "kind": "bool", "section": "training"},
    "set_stop_on_buy": {"label": "买入时设止损", "kind": "bool", "section": "training"},
    "price_limit": {"label": "涨跌停限制", "kind": "bool", "section": "training"},
    "pool_filter": {"label": "随机选股池", "kind": "enum", "section": "training",
                    "choices": ["stock", "all"],
                    "note": "stock=只留个股（排除 ETF/LOF 与北交所）；all=不过滤"},
}


def _coerce(name: str, value: Any) -> tuple[Any, bool]:
    """按字段元数据把一个值纠正成合法值。

    返回 `(值, 是否合法)`：合法就数值化，不合法就 `(默认值, False)`。
    宽容的 `load()` 用它逐字段回退；严格的 `parse_value()` 在 `ok=False` 时抛错。
    """
    default = getattr(DEFAULT, name)
    meta = FIELD_META[name]
    kind = meta["kind"]
    if kind == "bool":
        return (value, True) if isinstance(value, bool) else (default, False)
    if kind == "enum":
        return (value, True) if value in meta["choices"] else (default, False)
    if isinstance(value, bool):  # bool 是 int 的子类，先排掉
        return default, False
    try:
        number = int(value) if kind == "int" else float(value)
    except (TypeError, ValueError):
        return default, False
    if number != number:  # NaN
        return default, False
    if not (meta["min"] <= number <= meta["max"]):
        return default, False
    return number, True


def parse_value(name: str, raw: Any) -> Any:
    """严格解析一个字段值；不合法抛 `KernelError("BAD_SETTINGS", 中文)`。

    与 `_coerce` 的差别只在失败侧：`settings.update` 是用户按下去的动作，
    坏值必须当面说清楚，不能悄悄改成默认值再回一句「成功」。
    """
    if name not in FIELD_META:
        raise KernelError("BAD_SETTINGS", f"设置里没有这一项：{name}")
    meta = FIELD_META[name]
    label, kind = meta["label"], meta["kind"]
    if kind == "bool":
        if not isinstance(raw, bool):
            raise KernelError("BAD_SETTINGS", f"{label} 只能是开或关")
        return raw
    if kind == "enum":
        choices = " / ".join(meta["choices"])
        if raw not in meta["choices"]:
            raise KernelError("BAD_SETTINGS", f"{label} 只能是 {choices}")
        return raw
    if isinstance(raw, bool):
        raise KernelError("BAD_SETTINGS", f"{label} 必须是数字")
    try:
        number = int(raw) if kind == "int" else float(raw)
    except (TypeError, ValueError):
        raise KernelError("BAD_SETTINGS", f"{label} 必须是数字") from None
    if number != number:
        raise KernelError("BAD_SETTINGS", f"{label} 必须是数字")
    low, high = meta["min"], meta["max"]
    if not (low <= number <= high):
        raise KernelError("BAD_SETTINGS", f"{label} 应在 {low} ~ {high} 之间")
    return number


def parse_update(values: Any) -> dict[str, Any]:
    """把 `settings.update` 的 `values` 整段校验成合法值（全成或全不成）。"""
    if not isinstance(values, dict):
        raise KernelError("BAD_SETTINGS", "values 必须是一个对象")
    return {str(name): parse_value(str(name), raw) for name, raw in values.items()}


def update(settings: Settings, values: Any) -> Settings:
    """按 `values` 生成一份新 `Settings`（不落盘；调用方负责 `save()`）。"""
    data = settings.to_dict()
    data.update(parse_update(values))
    return Settings(**data)


def load(path: Path | str | None = None) -> Settings:
    """读 `config.json`；不存在 / 坏 JSON / 坏取值都回退默认。"""
    target = Path(path) if path is not None else paths.config_path()
    data = store.read_json(target, dict)
    if not isinstance(data, dict):
        append_log(f"[WARN] {target} 不是对象；用默认设置")
        return Settings()
    return Settings.from_dict(data)


def save(settings: Settings, path: Path | str | None = None) -> None:
    """写 `config.json`；**保留非 Settings 键**（例如界面状态 `ui_state`）。

    票 08 的指标选择与参数存在同一个文件里，早先这里直接 `write_json_atomic(settings.to_dict())`
    会把它们整段抹掉（票 08 只好在 `providers/live.py` 里做 3 秒一次的自愈补写）。根因在保存这一侧：
    谁只负责 15 项，就不该顺手删掉别人的段。

    反过来，**已删掉的老字段**（`RETIRED_KEYS`）要顺手抹掉：它们不在 `FIELD_META` 里，
    不点名就会被当成「别人的段」原样留下来。
    """
    target = Path(path) if path is not None else paths.config_path()
    payload = settings.to_dict()
    existing = store.read_json(target, dict)
    if isinstance(existing, dict):
        for key, value in existing.items():
            if key not in payload and key not in RETIRED_KEYS:
                payload[key] = value
    store.write_json_atomic(target, payload)


def meta_payload() -> dict[str, Any]:
    """给 `providers/settings.py` 的分段元数据（界面按它渲染四个 tab）。"""
    return {
        "fields": FIELD_META,
        "order": list(FIELD_META),
        "sections": list(SECTIONS),
        # 设置页的四段落位（`docs/02` §6 / `docs/03` §6）：字段名逐字照定稿表
        "section_fields": {name: list(fields) for name, fields in SECTION_FIELDS.items()},
        "page_fields": list(PAGE_FIELDS),
        "font_scales": [{"v": v, "label": label} for v, label in FONT_SCALES],
    }

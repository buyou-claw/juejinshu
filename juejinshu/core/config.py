"""Settings：v1 `engine.Settings` 的全部 15 项 + `cache/config.json` 读写。

字段名、默认值、取值范围照 v1（`docs/00` D03），**不改名**：存档、CSV、设置页
都按这些名字对齐。设置里的值是「下一局的默认参数」，不影响已开局（`docs/02` §6）。

坏文件、坏取值都**逐字段回退默认**并记日志，不弹窗、不崩（`docs/03` §3）。
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths, store
from .store import append_log


@dataclass(slots=True)
class Settings:
    """一局训练的默认参数。字段顺序即 v1 的顺序。"""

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
    keep_lines: bool = True
    set_stop_on_buy: bool = False
    price_limit: bool = True
    pool_filter: str = "stock"

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Settings":
        base = {f.name: (data or {})[f.name] for f in dataclasses.fields(cls)
                if f.name in (data or {})}
        return cls(**base).validated()

    def validated(self) -> "Settings":
        """逐字段纠错：非法 / 缺失 / 类型不对 → 该字段回默认值。"""
        fixed: dict[str, Any] = {}
        for name in FIELD_META:
            fixed[name] = _coerce(name, getattr(self, name))
        return Settings(**fixed)


DEFAULT = Settings()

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
    "keep_lines": {"label": "保留画线", "kind": "bool", "section": "training"},
    "set_stop_on_buy": {"label": "买入时设止损", "kind": "bool", "section": "training"},
    "price_limit": {"label": "涨跌停限制", "kind": "bool", "section": "training"},
    "pool_filter": {"label": "随机选股池", "kind": "enum", "section": "training",
                    "choices": ["stock", "all"],
                    "note": "stock=只留个股（排除 ETF/LOF 与北交所）；all=不过滤"},
}


def _coerce(name: str, value: Any) -> Any:
    """按字段元数据把一个值纠正成合法值；纠不了就用默认值。"""
    default = getattr(DEFAULT, name)
    meta = FIELD_META[name]
    kind = meta["kind"]
    if kind == "bool":
        return value if isinstance(value, bool) else default
    if kind == "enum":
        return value if value in meta["choices"] else default
    if isinstance(value, bool):  # bool 是 int 的子类，先排掉
        return default
    try:
        number = int(value) if kind == "int" else float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    if not (meta["min"] <= number <= meta["max"]):
        return default
    return number


def load(path: Path | str | None = None) -> Settings:
    """读 `config.json`；不存在 / 坏 JSON / 坏取值都回退默认。"""
    target = Path(path) if path is not None else paths.config_path()
    data = store.read_json(target, dict)
    if not isinstance(data, dict):
        append_log(f"[WARN] {target} 不是对象；用默认设置")
        return Settings()
    return Settings.from_dict(data)


def save(settings: Settings, path: Path | str | None = None) -> None:
    target = Path(path) if path is not None else paths.config_path()
    store.write_json_atomic(target, settings.to_dict())


def meta_payload() -> dict[str, Any]:
    """给 `providers/settings.py` 的分段元数据（界面按它渲染四个 tab）。"""
    return {
        "fields": FIELD_META,
        "order": list(FIELD_META),
        "sections": ["appearance", "training", "data", "about"],
    }

"""存档（票 11 实现）：11 列、`history.ini` 兼容镜像、`.zip` 存档包、列表/删除/续训。

11 列名与宽度逐字照 v1 `records.ARCHIVE_COLUMNS`（`docs/00` D09、`adr/0005` 单源）。
"""
from __future__ import annotations

from typing import Any

from . import not_implemented

# (列名, 列宽) —— 与 v1 的 ListView 列宽一致
ARCHIVE_COLUMNS: tuple[tuple[str, int], ...] = (
    ("存档编号", 80), ("训练日期", 150), ("起止K线", 120), ("天数", 70),
    ("初始资金", 90), ("结束资金", 90), ("盈亏", 100), ("月收益率", 80),
    ("年收益率", 80), ("本次总收益", 100), ("当前状态", 32),
)
ARCHIVE_NAMES: tuple[str, ...] = tuple(name for name, _w in ARCHIVE_COLUMNS)


def list_records(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
    raise not_implemented("domain/archive.list_records")


def save_record(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise not_implemented("domain/archive.save_record")


def resume_record(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise not_implemented("domain/archive.resume_record")


def delete_record(*args: Any, **kwargs: Any) -> None:
    raise not_implemented("domain/archive.delete_record")


def export_pack(*args: Any, **kwargs: Any) -> str:
    raise not_implemented("domain/archive.export_pack")


def import_pack(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise not_implemented("domain/archive.import_pack")

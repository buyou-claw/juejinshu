"""`DataPack`：行情数据的唯一抽象（`adr/0006`）。

`bars(symbol, period, start, end)` 是两端共用的窄口：PC 读资源库目录（票 03），
平板读单个数据包，上层无感。8 个级别的聚合在 `domain/periods.py`，不在这里。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Sequence


class DataPack(ABC):
    """一只票、一个周期、一个区间的 K 线。返回按时间升序的 mapping 列表。"""

    @abstractmethod
    def bars(
        self,
        symbol: str,
        period: str,
        start: str | None = None,
        end: str | None = None,
    ) -> Sequence[Any]:
        """取 bars；`start`/`end` 为 `YYYY-MM-DD`，None 表示不限。"""
        raise NotImplementedError

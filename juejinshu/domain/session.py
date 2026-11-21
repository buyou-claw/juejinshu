"""训练会话（票 04 实现）：开局 / 推进 / 四向下单 / 到期 / 结算。

票 01 只钉四个方法名与顺序 —— `accept_v0` 与 `providers/live.py` 都按它们调用。
"""
from __future__ import annotations

from typing import Any

from . import not_implemented


class Session:
    """一局训练。所有状态在读入后不可变，推进返回新快照。"""

    def __init__(self, settings: Any = None) -> None:
        self.settings = settings

    def open(self, config: dict[str, Any]) -> dict[str, Any]:
        """开局：选票选段、建游标，返回会话快照。"""
        raise not_implemented("domain/session.Session.open")

    def next_bar(self) -> dict[str, Any]:
        """推进一根 K 线，返回新的会话快照（到期时 `expired=True`）。"""
        raise not_implemented("domain/session.Session.next_bar")

    def submit_order(self, side: str, qty: int, price: float) -> dict[str, Any]:
        """提交四向之一：买开 / 卖平 / 卖开 / 买平。"""
        raise not_implemented("domain/session.Session.submit_order")

    def snapshot(self) -> dict[str, Any]:
        """当前会话的只读快照（供 `providers/live.py` 拼装）。"""
        raise not_implemented("domain/session.Session.snapshot")

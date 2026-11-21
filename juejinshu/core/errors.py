"""内核错误：唯一的一种「能到界面」的失败（`docs/03` §4）。

约定：`code` 是给代码/门看的稳定串（大写蛇形），`text` 是给用户看的中文。
界面按 `error.text` 提示，不崩屏。
"""
from __future__ import annotations

from typing import Any

# 已知错误码的中文兜底文案。别在调用点各写一套，改这里。
DEFAULT_TEXTS = {
    "UNKNOWN_CMD": "未知命令",
    "NOT_IMPLEMENTED": "功能尚未实现",
    "BAD_PHASE": "当前状态不允许这个操作",
    "BAD_CHOICE": "无效的选择",
    "BAD_REQUEST": "请求格式不对",
    "DATA_NOT_READY": "行情数据还没准备好",
    "RESOURCE_MISSING": "找不到行情资源库",
    "INVALID_THEME": "主题文件格式不对",
    "BAD_SETTINGS": "设置项取值不合法",
}


class KernelError(Exception):
    """带错误码的内核异常。"""

    def __init__(self, code: str, text: str = "") -> None:
        self.code = str(code)
        self.text = str(text) or DEFAULT_TEXTS.get(self.code, self.code)
        super().__init__(f"{self.code}: {self.text}")

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "text": self.text}

    def __repr__(self) -> str:  # 便于测试失败信息
        return f"KernelError({self.code!r}, {self.text!r})"

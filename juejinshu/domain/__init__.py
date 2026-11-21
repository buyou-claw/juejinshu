"""domain：口径层。只依赖 `core`/`data`，不 import `kernel`/`ui`。

本票（01）只固定**签名**：九个模块先建桩，实现由票 04/06/08/09/10/11 替换。
桩一律抛 `KernelError("NOT_IMPLEMENTED", ...)`，绝不静默返回假数据 ——
「看起来跑通了但数字是编的」比报错更难查。
"""
from __future__ import annotations

from ..core.errors import KernelError


def not_implemented(where: str) -> KernelError:
    """统一构造「某模块还没实现」的错误。"""
    return KernelError("NOT_IMPLEMENTED", f"{where} 由后续票实现")

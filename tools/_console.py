# -*- coding: utf-8 -*-
r"""`tools/` 共用的控制台小事：UTF-8 代码页、`say()`、`rule()`。

为什么单独一个文件（评审 R1 §10）：`tools/exp.py`、`tools/patch_roundtrip.py`、
`tools/probe_device.py` 各抄了一份「把 Windows 控制台切成 UTF-8 + 打印 + 画分隔线」，
连 `rule()` 的默认宽度都不一样（64 / 68 / 72）。抄三份的代价不是行数，是**改一处忘两处** ——
哪天 `SetConsoleOutputCP` 要加个错误分支，另外两份就悄悄留在旧写法上。

口径（与 `AGENTS.md` T1 是同一件事的两个方向）：

* `utf8_console()` 只在 **Windows 且 stdout 是终端** 时切代码页：控制台默认 936，UTF-8 字节
  直接打出去会整屏乱码；被重定向到文件/管道时不动 —— 那时编码由调用方与 `PYTHONIOENCODING`
  决定，替它改只会让 `>` 出来的文件变成另一种编码。
* `say()` 一律 `flush=True`：这些工具的输出常与子进程（git / pytest / adb）交错，不 flush
  会出现「自己的话排在别人后面」的假现场。
* `rule()` 只负责把标题顶到左边、右边补横线；宽度是**字符数**，不是显示宽度 —— 这里不做
  中日韩双宽换算，那种精修留给人看的场合自己做。
"""
from __future__ import annotations

import os
import sys
import unicodedata

#: 分隔线的默认宽度（原来是三份 64 / 68 / 72，统一成 68：够放下最长的那几条标题）
DEFAULT_RULE_WIDTH = 68


def utf8_console() -> None:
    """Windows 控制台默认代码页 936：把 UTF-8 字节直接打出去会整屏乱码（T1 的另一半）。"""
    if os.name != "nt":
        return
    try:
        if not sys.stdout.isatty():
            return
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
    except Exception:            # 没有控制台（pythonw）或 API 不可用都不该影响启动
        pass


def width(text: object) -> int:
    """显示宽度：中文/全角算 2，其余算 1（表格对齐与分隔线都靠它）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in str(text))


def say(*parts: object) -> None:
    """打一行（立即 flush：这些工具的输出常与子进程交错）。"""
    print(*parts, flush=True)


def rule(title: str = "", size: int = DEFAULT_RULE_WIDTH) -> None:
    """一行分隔线；给了标题就写成 `- 标题 ----…`（标题超长时不再补横线）。

    `size` 是**显示宽度**：中文标题占两格，按字符数算会把线顶歪。
    """
    if not title:
        say("-" * size)
        return
    head = "- %s " % title
    say(head + "-" * max(0, size - width(head)))

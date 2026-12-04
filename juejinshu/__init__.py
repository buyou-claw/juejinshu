"""掘金鼠双盲测试 · 内核。

分层见 `docs/03` §2：`ui → kernel → domain → core/data`。
本包不含任何第三方依赖（`http.server` 等标准库除外）。

## 版本号只有这一个真值（`docs/03` §4.1）

`__version__` 是**产品版本**的唯一字面量，`version()` 是它的唯一读取口。四处引用都只经
`version()` 取值：`/api/health`、快照 `version`、关于页静态首帧（`ui/index.html` 里写
`{{version}}` 占位符，`kernel/server.py` 在发出去之前替换）、`--version`。

**别在别处再写一遍这个数字**：四处各写一份正是「版本单一真值」这张票要消灭的东西。
`analysis/tests/test_version_single_truth.py` 会把「改真值，四处一起变」和「产品代码里
不许出现第二份版本字面量」两条都验一遍。
"""

from __future__ import annotations

#: 产品版本（对外发布号）。语义化：minor 不破坏存档与 CSV 字段（`GLOSSARY`）。
__version__ = "1.0.0"

PRODUCT_NAME = "掘金鼠双盲测试"
PACKAGE_ID = "com.juejinshu.blind"


def version() -> str:
    """产品版本的**唯一读取口**；四处引用都调它，改 `__version__` 就四处一起变。

    为什么要有这个函数而不是让各处 `from . import __version__`：`from ... import`
    在导入那一刻就把字符串绑死了，`monkeypatch.setattr(juejinshu, "__version__", …)`
    改不到已经绑过去的副本 —— 「同源」就只剩一句口号。函数体每次都读模块全局，
    于是「改真值 → 四处一起变」是可测的真机制。
    """
    return __version__

# -*- coding: utf-8 -*-
"""票 05 · 「DPR 上限只有一处」的结构判据（`kernel` 层，进 `fast` 车道）。

为什么单独成文件（评审 S9）：这条判据不碰浏览器，原来却挂在 `test_canvas_dpr.py` 里，
而那个文件整块 `pytestmark = pytest.mark.ui` —— 于是它**永远不进 `fast`**，改名/复制上限
这类回归只能在 170 s 的 ui 车道里才被发现。降级到 `kernel` 层之后，提交钩子的 `fast`
就会跑它。

判据是**结构**而不是行为（行为那半边在 `test_canvas_dpr.py`：真起 Edge 读
`data-render-scale`）。结构这里只能保证一件事：**上限只有一个真值** ——
`MAX_DPR` 只出现在 `chart.js`、只有一个定义、只被 `Math.min(…, MAX_DPR)` 用一次；
`window.devicePixelRatio` 只在 `chart.js` 读、且不多于两处（算比例 + 挂换屏监听）；
`data-render-scale` 只有 `chart.js` 写。

**它不是行为证明**：把 `renderScale()` 写成错的（例如 `Math.max`）这一层看不出来 ——
那一半由 `test_canvas_dpr.py` 的三条真读数用例钉住。两层合起来才覆盖票面的第 6 条。

扫描范围是 `juejinshu/ui/**/*.js` **整棵树**（评审 N4：原来只查写死的 `app.js` /
`menu.js` / `screens.live.js` 三个文件名，新加一个 `screens.xxx.js` 就漏了）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.kernel

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "juejinshu" / "ui"
#: 票面的上限。本文件是这条真值的**独立**一份（从规格抄的），产品里那份由下面第一条钉住
CAP = 2


def _strip_comments(text: str) -> str:
    """去掉 `/**/` 与 `//` 注释：判据数的是**代码**，不是说明文字。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _sources() -> dict[str, str]:
    """`juejinshu/ui/**/*.js` 的**全部**源码（去注释），键是相对 `ui/` 的 posix 路径。"""
    assert UI.is_dir(), "找不到 %s" % UI
    paths = sorted(UI.rglob("*.js"))
    assert paths, "juejinshu/ui 下没有 js"
    return {path.relative_to(UI).as_posix(): _strip_comments(path.read_text(encoding="utf-8"))
            for path in paths}


def test_the_dpr_cap_lives_in_exactly_one_place():
    """上限只写一次：改一个数字就能换到 3 倍屏（票面第 6 条）。

    `MAX_DPR` 只在 `chart.js`、只定义一次、值就是 `2`；其它 ui 文件一个字都不许提它。
    """
    code = _sources()
    assert "chart.js" in code, "`juejinshu/ui/chart.js` 不在（路径变了？）"

    caps = re.findall(r"MAX_DPR\s*=\s*([0-9.]+)", code["chart.js"])
    assert caps == [str(CAP)], "上限常量的定义应只有一处且为 %d，实得 %r" % (CAP, caps)

    holders = sorted(name for name, text in code.items() if "MAX_DPR" in text)
    assert holders == ["chart.js"], (
        "`MAX_DPR` 只许出现在 chart.js（实得 %r）：复制一份就是第二份真值" % (holders,))


def test_the_ratio_reading_has_no_second_written_down_number():
    """比例只用 `Math.min(…, MAX_DPR)` 算：代码里不许再出现写死的 `2` / `3` 当上限。"""
    code = _sources()
    text = code["chart.js"]
    assert re.search(r"Math\.min\([^)]*MAX_DPR\s*\)", text), (
        "`renderScale()` 该写成 `Math.min(devicePixelRatio, MAX_DPR)`（唯一的收口处）")
    literal = re.search(r"Math\.min\([^)]*,\s*([23](?:\.\d+)?)\s*\)", text)
    assert literal is None, (
        "chart.js 里还有第二处写死的比例上限（`Math.min(…, %s)`）：上限只许一个真值"
        % (literal.group(1) if literal else "",))


def test_only_chart_js_reads_the_device_ratio_and_owns_the_reading():
    """`window.devicePixelRatio` 只读两处（算比例 + 挂换屏监听），读数只由 `chart.js` 写。"""
    code = _sources()

    readers = {name: text.count("window.devicePixelRatio")
               for name, text in code.items() if "window.devicePixelRatio" in text}
    assert list(readers) == ["chart.js"], (
        "`window.devicePixelRatio` 只许在 chart.js 读（实得 %r）" % (readers,))
    assert readers["chart.js"] == 2, (
        "chart.js 里读了 %d 次 `window.devicePixelRatio`：只许两处（`renderScale()` 算比例、"
        "`watchRatio()` 拼 `matchMedia` 串），多一处就是第二份真值" % readers["chart.js"])

    writes = sorted(name for name, text in code.items()
                    if 'setAttribute("data-render-scale"' in text)
    assert writes == ["chart.js"], (
        "`data-render-scale` 只许 chart.js 写（实得 %r）" % (writes,))


if __name__ == "__main__":                       # 便于单跑：`python analysis/tests/test_canvas_dpr_static.py`
    sys.exit(pytest.main([__file__, "-q"]))

# -*- coding: utf-8 -*-
"""票 02 · 界面契约的静态门（不起浏览器）。

断言对象是"用户/门能看见的接口"，不是实现细节：
  1. `docs/03` §6 **表格行**里的每一个控件编号都必须在 `juejinshu/ui/index.html` 里落到 DOM；
     §6 的「目标编号」清单是设计口径（本版未落地），不算控件，反过来也不许出现在 DOM；
  2. `docs/03` §6 末尾 `data-test` 表里的每一个可读钩子也必须在 DOM 里；
  3. 编号命名与唯一性（重复只允许文档明说可重复的：存档行 / 买卖点 / 结算行）；
  4. 置灰的可点元素必须写明原因（`docs/03` §11：`disabled` + `title`）；
  5. 两套主题只换 token（`adr/0003`、AGENTS 硬规矩 5）：主题块里只许出现自定义属性。

期望值一律从文档解析（独立来源），不从 CSS/HTML 反推，避免自证。
"""
from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "03-实现架构与接口契约.md"
DOC02 = ROOT / "docs" / "02-界面规格.md"
HTML = ROOT / "juejinshu" / "ui" / "index.html"
CSS = ROOT / "juejinshu" / "ui" / "styles.css"

# 编号允许大小写混排：`docs/03` §6 本身就有 `chart.period.1M` 与 `theme.fontScale`。
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(\.[A-Za-z0-9_]+)*$")
PLACEHOLDER_RE = re.compile(r"^[a-z][a-z0-9]*(\.[a-z0-9_]*)*(\.<[a-z]+>)$")

# `docs/03` §6 里被反引号包住、但**不是**控件编号的词（属性名 / 参数名）。
NOT_IDS = {
    "data-side",
    "data-seq",
    "data-archive-id",
    "data-id",
    "data-test",
    "name",
}

# 文档明说可重复出现的编号（一个存档行一个、一个买卖点一个）。
REPEATABLE = {"home.archive.row", "chart.marker", "settle.marker.row"}


def _section(text: str, num: int) -> str:
    """取 `## <num>` 到下一个 `## ` 之间的正文。"""
    m = re.search(rf"^## {num} .*$", text, re.M)
    if not m:
        raise AssertionError(f"docs/03 找不到 §{num}")
    rest = text[m.end():]
    m2 = re.search(r"^## ", rest, re.M)
    return rest[: m2.start()] if m2 else rest


def _backticked(chunk: str) -> list[str]:
    return re.findall(r"`([^`\n]+)`", chunk)


def documented_ids() -> list[str]:
    """`docs/03` §6 **表格行**里的全部编号（含 `<name>`/`<key>` 占位写法）。

    只扫表格行：表格后面还有举例性的散段（`settings.field` 的 15 个定稿名、
    12 组快捷键说明、「目标编号」清单），那些反引号里是**字段名 / 键名 / 未落地的设计编号**，
    不是这一版的控件编号；把它们也当编号扫，会让"文档补一句说明"变成"界面缺一个控件"的假红。
    目标编号由 `target_ids()` 单独读，反向断言它们不许出现在 DOM（见 `test_target_ids_stay_out_of_dom`）。
    """
    head, _, _ = _section(DOC.read_text(encoding="utf-8"), 6).partition("**可读值钩子**")
    rows = "\n".join(line for line in head.splitlines() if line.lstrip().startswith("|"))
    out = []
    for tok in _backticked(rows):
        tok = tok.strip()
        if tok in NOT_IDS or tok.startswith("data-"):
            continue
        if ID_RE.match(tok) or PLACEHOLDER_RE.match(tok):
            out.append(tok)
    if not out:
        raise AssertionError("docs/03 §6 没解析出任何编号")
    return out


#: §6 里「目标编号」清单的标题（设计口径，本版未落地）。
TARGET_MARK = "**目标编号"


def target_ids() -> list[str]:
    """`docs/03` §6「目标编号」清单里的设计编号（本版**未落地**，不算控件）。

    这张清单是「登记现状，不登记设计」的落点：写在这里的编号不许出现在 DOM；
    落地了就先挪进 §6 上表，再让 DOM 里有它 —— 两个方向都有用例盯着。
    """
    text = _section(DOC.read_text(encoding="utf-8"), 6)
    found = text.find(TARGET_MARK)
    if found < 0:
        raise AssertionError("docs/03 §6 找不到「目标编号」清单")
    block = re.search(r"```[a-z]*\n(.*?)```", text[found:], re.S)
    if not block:
        raise AssertionError("docs/03 §6 的「目标编号」清单没有代码块")
    return [tok for tok in block.group(1).split()
            if ID_RE.match(tok) or PLACEHOLDER_RE.match(tok)]


def documented_test_hooks() -> list[str]:
    """`docs/03` §6 末尾 `data-test` 代码块里的全部钩子名。"""
    _, _, tail = _section(DOC.read_text(encoding="utf-8"), 6).partition("**可读值钩子**")
    block = re.search(r"```[a-z]*\n(.*?)```", tail, re.S)
    if not block:
        raise AssertionError("docs/03 §6 末尾没有 data-test 代码块")
    return [t for t in block.group(1).split() if ID_RE.match(t)]


class _Tags(HTMLParser):
    """收集所有开始标签的属性（含 `<template>` 里的）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def parse_html() -> list[tuple[str, dict[str, str | None]]]:
    if not HTML.exists():
        raise AssertionError(f"产品界面还没落盘：{HTML}")
    p = _Tags()
    p.feed(HTML.read_text(encoding="utf-8"))
    return p.tags


def _id_pattern(expr: str) -> re.Pattern[str]:
    """把文档里的占位写法（`settings.field.<name>`）变成匹配实际编号的正则。"""
    if PLACEHOLDER_RE.match(expr):
        prefix = re.escape(expr).replace(r"\<", "<").replace(r">", ">")
        prefix = re.sub(r"<[a-z]+>", r"[a-z0-9_]+", prefix)
        return re.compile(rf"^{prefix}$")
    return re.compile(rf"^{re.escape(expr)}$")


# ---------------------------------------------------------------- 编号齐全


def test_all_documented_control_ids_are_in_dom():
    tags = parse_html()
    have = [a.get("data-id") for _, a in tags if a.get("data-id")]
    missing = []
    for expr in documented_ids():
        pat = _id_pattern(expr)
        if not any(pat.match(h or "") for h in have):
            missing.append(expr)
    assert not missing, "docs/03 §6 的控件编号没落到 DOM：" + ", ".join(missing)


def test_all_documented_readout_hooks_are_in_dom():
    tags = parse_html()
    have = {a.get("data-test") for _, a in tags if a.get("data-test")}
    missing = [h for h in documented_test_hooks() if h not in have]
    assert not missing, "docs/03 §6 的 data-test 钩子没落到 DOM：" + ", ".join(missing)


def test_target_ids_stay_out_of_dom():
    """「目标编号」是给下一版的设计口径：落地前不许出现在 DOM。

    反向的假红比正向更难发现 —— 控件先落了地、文档还把它当「未落地」挂着，下一个人就会
    按文档去改一个其实已经能点的地方。清单本身也不许被清空（清空 = 这道检查空转）。
    """
    exprs = target_ids()
    assert exprs, "docs/03 §6 的「目标编号」清单空了：这条检查会变成空转"
    tags = parse_html()
    have = [a.get("data-id") for _, a in tags if a.get("data-id")]
    landed = [expr for expr in exprs if any(_id_pattern(expr).match(h or "") for h in have)]
    assert not landed, (
        "这些编号还挂在「目标编号（本版未落地）」里、却已经落到 DOM："
        "从清单里删掉、挪进 §6 上表 —— %r" % (landed,)
    )


# ------------------------------------------------------------ 命名与唯一性


def test_data_ids_are_lowercase_dotted_and_unique():
    tags = parse_html()
    seen: dict[str, int] = {}
    bad: list[str] = []
    for _, attrs in tags:
        did = attrs.get("data-id")
        if not did:
            continue
        if not ID_RE.match(did):
            bad.append(did)
        seen[did] = seen.get(did, 0) + 1
    assert not bad, "编号必须小写点分：%r" % (bad,)
    dup = {k: v for k, v in seen.items() if v > 1 and k not in REPEATABLE}
    assert not dup, "编号在同一份 DOM 里重复（门会点到不确定的元素）：%r" % (dup,)


def test_every_disabled_control_says_why():
    tags = parse_html()
    silent = []
    for tag, attrs in tags:
        if "disabled" not in attrs or tag not in {"button", "input", "select", "textarea"}:
            continue
        if not (attrs.get("title") or "").strip():
            silent.append(attrs.get("data-id") or attrs.get("id") or tag)
    assert not silent, "置灰元素必须用 title 写明原因（docs/03 §11）：%r" % (silent,)


# ------------------------------------------------------ 两套主题只换 token


def _blocks(css: str, selector_pat: str) -> list[str]:
    out = []
    for m in re.finditer(rf"{selector_pat}\s*\{{(.*?)\}}", css, re.S):
        out.append(m.group(1))
    return out


def test_theme_blocks_define_only_tokens():
    css = CSS.read_text(encoding="utf-8")
    blocks = _blocks(css, r'body\[data-theme="[a-z]+"\]')
    assert len(blocks) >= 2, "styles.css 里应有两个主题块（day/night）"
    for block in blocks:
        for decl in [d.strip() for d in block.split(";") if d.strip()]:
            assert decl.startswith("--"), (
                "主题块里只许出现 token（自定义属性）；出现了一条布局/样式声明：%r" % decl
            )


def test_theme_block_values_match_spec():
    """`docs/02` §10 的默认 token 必须一字不差地出现在主题块里。"""
    spec = DOC02.read_text(encoding="utf-8")
    m = re.search(r"## 10 `cache/theme\.json`.*?```json\n(.*?)```", spec, re.S)
    assert m, "docs/02 §10 找不到 theme.json 示例"
    import json

    data = json.loads(m.group(1))
    css = CSS.read_text(encoding="utf-8")
    for theme_name in ("day", "night"):
        block = _blocks(css, rf'body\[data-theme="{theme_name}"\]')
        assert block, f"styles.css 缺 {theme_name} 主题块"
        text = block[0]
        for key, value in data[theme_name].items():
            var = {
                "radius": "--r-card",
                "fontScale": "--fs",
            }.get(key, f"--{key}")
            if isinstance(value, str):
                assert re.search(rf"{re.escape(var)}\s*:\s*{re.escape(value)}\b", text), (
                    f"{theme_name} 主题块里 {var} 不等于 docs/02 §10 的 {value}"
                )
            # 数值型（radius / fontScale）允许用 calc 表达，见 test_layout_tokens


def test_no_color_literals_outside_tokens():
    """颜色只能来自 token（`adr/0003`）：`--` 声明以外不许写 #rrggbb。"""
    css = CSS.read_text(encoding="utf-8")
    css_nocomment = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    offenders = []
    for line in css_nocomment.splitlines():
        s = line.strip()
        if not s or s.startswith("--") or re.match(r"^--[a-z-]+\s*:", s):
            continue
        if re.search(r"#[0-9a-fA-F]{3,8}\b", s):
            offenders.append(s)
    assert not offenders, "颜色写进了声明而不是 token：%r" % (offenders[:5],)


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except AssertionError as exc:
                print("FAIL", name, exc)

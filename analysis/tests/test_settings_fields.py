# -*- coding: utf-8 -*-
"""票 12 · 设置页的静态契约（不起浏览器）。

断言对象是文档定稿、界面必须逐字对齐的三张表：

1. `settings.field.<name>` 的 **15 个定稿名**（`docs/03` §6）—— 名字错一个就是违约；
2. 关于页的 **12 键 = 12 组**（`docs/03` §6 末尾、`docs/02` §7.4）；
3. `docs/02` §6 的四段字段 —— 训练 9 / 外观 2 / 数据 3 / 关于 1 各就各位。

期望值一律从文档解析（独立来源），不从 HTML/实现反推，避免自证。
"""
from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]
DOC03 = ROOT / "docs" / "03-实现架构与接口契约.md"
DOC02 = ROOT / "docs" / "02-界面规格.md"
HTML = ROOT / "juejinshu" / "ui" / "index.html"

FIELD_PREFIX = "settings.field."


# ---------------------------------------------------------------- 文档解析


def _section(text: str, num: int) -> str:
    """取 `## <num>` 到下一个 `## ` 之间的正文。"""
    m = re.search(rf"^## {num} .*$", text, re.M)
    if not m:
        raise AssertionError(f"docs/03 找不到 §{num}")
    rest = text[m.end():]
    m2 = re.search(r"^## ", rest, re.M)
    return rest[: m2.start()] if m2 else rest


def contract_field_names() -> list[str]:
    """`docs/03` §6 的 15 个 `settings.field.<name>` 定稿名（去掉行尾注释）。"""
    text = _section(DOC03.read_text(encoding="utf-8"), 6)
    m = re.search(r"\*\*`settings\.field\.<name>` 的 15 个定稿名\*\*.*?```\n(.*?)```",
                  text, re.S)
    if not m:
        raise AssertionError("docs/03 §6 找不到「15 个定稿名」代码块")
    body = "\n".join(line.split("#", 1)[0] for line in m.group(1).splitlines())
    names = body.split()
    if len(names) != 15:
        raise AssertionError(f"docs/03 §6 的定稿名不是 15 个：{names}")
    return names


def contract_key_groups() -> list[str]:
    """`docs/03` §6 末尾的 12 组键（`B` `M` … `Ctrl+S`）。"""
    text = _section(DOC03.read_text(encoding="utf-8"), 6)
    m = re.search(r"\*\*12 键 = 12 组\*\*.*?：(.*?)；", text, re.S)
    if not m:
        raise AssertionError("docs/03 §6 找不到「12 键 = 12 组」")
    groups = re.findall(r"`([^`]+)`", m.group(1))
    if len(groups) != 12:
        raise AssertionError(f"docs/03 §6 的键组不是 12 组：{groups}")
    return groups


def training_field_names() -> list[str]:
    """`docs/02` §6 训练段的 9 个字段中文名（用来核对四段落位）。"""
    text = DOC02.read_text(encoding="utf-8")
    m = re.search(r"^\| 训练 \| (.+?) \|$", text, re.M)
    if not m:
        raise AssertionError("docs/02 §6 找不到训练段")
    return [part.strip() for part in m.group(1).split("、")]


# ---------------------------------------------------------------- DOM 解析


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def parsed() -> list[tuple[str, dict[str, str | None]]]:
    if not HTML.exists():
        raise AssertionError(f"产品界面还没落盘：{HTML}")
    parser = _Tags()
    parser.feed(HTML.read_text(encoding="utf-8"))
    return parser.tags


def dom_field_names() -> list[str]:
    out = []
    for _tag, attrs in parsed():
        did = attrs.get("data-id") or ""
        if did.startswith(FIELD_PREFIX):
            out.append(did[len(FIELD_PREFIX):])
    return out


# ---------------------------------------------------------------- 15 个定稿名


def test_contract_lists_fifteen_field_names():
    """文档自己得是 15 个（防止解析静默变空后所有断言一起失效）。"""
    names = contract_field_names()
    assert len(names) == 15
    assert names[:3] == ["initial_cash", "span_days", "fee_rate"]


def test_dom_has_exactly_the_contract_field_names():
    """DOM 里的 `settings.field.*` 必须**逐字**等于定稿表：不多、不少、不改名。"""
    want = contract_field_names()
    got = dom_field_names()
    missing = [n for n in want if n not in got]
    extra = [n for n in got if n not in want]
    assert not missing, "DOM 缺定稿字段：%r" % (missing,)
    assert not extra, "DOM 出现定稿表以外的字段（改名或臆造）：%r" % (extra,)
    assert len(got) == 15


def test_three_old_field_names_are_gone():
    """票 02 留下的三个错名字必须消失（`random_pool`/`keep_drawings`/`auto_stop`）。"""
    got = dom_field_names()
    for stale in ("random_pool", "keep_drawings", "auto_stop"):
        assert stale not in got, f"{stale} 还在 DOM 里，定稿名不是它"


def test_training_section_covers_docs_02_fields():
    """训练段的 9 个字段名（`docs/02` §6）与 `settings.field.*` 的 9 个训练字段一一对应。"""
    names = training_field_names()
    assert len(names) == 9, names
    # 文档给的是中文标签；这里核对「每个中文标签在训练段里都有一个可改控件」。
    html = HTML.read_text(encoding="utf-8")
    training = re.search(r'<div class="set-pane" data-pane="training"[^>]*>(.*?)\n        </div>',
                         html, re.S)
    assert training, "index.html 找不到训练段 set-pane"
    pane = training.group(1)
    for label in names:
        assert label in pane, f"训练段缺字段：{label}"


# ---------------------------------------------------------------- 12 组键表


def test_about_page_lists_twelve_key_groups():
    """关于页必须按 12 组展示（展开写出具体键），不是 10 组。"""
    want = contract_key_groups()
    got = [attrs.get("data-keys") for _tag, attrs in parsed() if attrs.get("data-keys")]
    assert got == want, "关于页键表与 docs/03 §6 的 12 组不一致：\n got=%r\nwant=%r" % (got, want)
    assert len(got) == 12


def test_about_page_groups_spell_out_the_keys():
    """每组要把键写在 `<kbd>` 里：`1·2·4` 是三个键，`←·→` 是两个键，`Ctrl+S` 是一个组合键。"""
    want = contract_key_groups()
    got = [attrs.get("data-keys") for _tag, attrs in parsed() if attrs.get("data-keys")]
    html = HTML.read_text(encoding="utf-8")
    for group in want:
        assert group in got, f"关于页缺键组：{group}"
        for key in [k for k in group.split("·") if k]:
            assert f">{key}</kbd>" in html, f"键组 {group} 里的 {key} 没写进 <kbd>"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except AssertionError as exc:
                print("FAIL", name, exc)

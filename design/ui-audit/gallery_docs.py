# -*- coding: utf-8 -*-
"""图库的两份派生件：`LIST.md`（清单）与 `manifest.json`（给工具读的一份）。

**唯一真源是 `index.html` 里的 `const DATA`**（图库页就是按它编号渲染的）。
`shoot_home.py` 写的是它；这个脚本把另外两份从它渲染出来，别再手写。

为什么收成一处：`LIST.md` 曾经是手写镜像，2026-11-22 那批（首页 chip → 参数卡、
存档抽屉删「继续训练」）就漏了——清单还在说「高级设置展开 / 保留画线」；而
`manifest.json` 与 `DATA` 的编号顺序也不同，按它的下标去落图会写到错的编号上
（踩过：抽屉那两张拍完落到了 85/91，真正该覆盖的是 87/88）。

```powershell
python design\\ui-audit\\gallery_docs.py            # 写 LIST.md + manifest.json，再自检一遍
python design\\ui-audit\\gallery_docs.py --check     # 只自检，不写盘（不一致退出码 1）
```
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

AUDIT = Path(__file__).resolve().parent
INDEX = AUDIT / "index.html"
LIST = AUDIT / "LIST.md"
MANIFEST = AUDIT / "manifest.json"


def load_pages() -> list[dict]:
    """取 `index.html` 里 `const DATA = {...};` 的 `pages`（与图库页同一份数据）。"""
    html = INDEX.read_text(encoding="utf-8")
    head = "const DATA = "
    start = html.index(head) + len(head)
    end = html.index(";\nconst pages = DATA.pages;", start)
    return json.loads(html[start:end])["pages"]


def render(pages: list[dict]) -> str:
    groups: list[str] = []
    buckets: dict[str, list[dict]] = {}
    for page in pages:
        group = str(page.get("group") or "未分组")
        if group not in buckets:
            buckets[group] = []
            groups.append(group)
        buckets[group].append(page)

    lines = [
        "# 界面审核 · 图库清单",
        "",
        f"共 {len(pages)} 张，按下面顺序逐页看。入口：`design/ui-audit/index.html`。",
        "",
        "> 本文件由 `index.html` 的 `DATA.pages` 生成"
        "（`python design\\ui-audit\\gallery_docs.py`）。改说明请改那里：手改这里会在下一次生成时被覆盖。",
        "",
    ]
    number = 1
    for group in groups:
        rows = buckets[group]
        first, last = number, number + len(rows) - 1
        span = f"{first}" if first == last else f"{first}–{last}"
        lines += [f"## {group}（{len(rows)} 张，{span}）", "", "| # | 图 | 说明 |", "|---|---|---|"]
        for page in rows:
            title = str(page.get("title") or page.get("slug") or "")
            note = str(page.get("note") or "").replace("|", "\\|")
            lines.append(f"| {number} | {title} | {note} |")
            number += 1
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def manifest_payload(pages: list[dict]) -> list[dict]:
    """`manifest.json` 的形状：`[{slug, group, title, note}]`，顺序与图库编号一致。"""
    return [{"slug": str(page.get("slug") or ""), "group": str(page.get("group") or ""),
             "title": str(page.get("title") or ""), "note": str(page.get("note") or "")}
            for page in pages]


def drift(pages: list[dict]) -> list[str]:
    """两份派生件与真源不一致的地方（每次跑都自检，自检过了才算收工）。"""
    bad: list[str] = []
    if LIST.is_file():
        want = render(pages)
        if LIST.read_text(encoding="utf-8") != want:
            bad.append("LIST.md 与 DATA 不一致（跑一次 gallery_docs.py 重写）")
    if MANIFEST.is_file():
        got = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if got != manifest_payload(pages):
            bad.append("manifest.json 与 DATA 不一致（跑一次 gallery_docs.py 重写）")
    return bad


def sync_all() -> list[str]:
    """写 LIST.md + manifest.json，返回剩下的差异（正常应为空）。"""
    pages = load_pages()
    LIST.write_text(render(pages), encoding="utf-8", newline="")
    MANIFEST.write_text(json.dumps(manifest_payload(pages), ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8", newline="")
    print("[gallery] %d 张：LIST.md 与 manifest.json 已从 DATA 重写" % len(pages))
    return drift(pages)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gallery_docs", description="重写图库清单与 manifest")
    parser.add_argument("--check", action="store_true", help="只自检，不写盘")
    args = parser.parse_args(argv)

    pages = load_pages()
    if args.check:
        bad = drift(pages)
    else:
        bad = sync_all()
    for item in bad:
        print("[WARN]", item)
    print("[gallery] 自检：%s（%d 张）" % ("通过" if not bad else "有差异", len(pages)))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())

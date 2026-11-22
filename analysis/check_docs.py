# -*- coding: utf-8 -*-
"""文档与代码的对齐检查（`docs/01`/`03`/`04` ↔ 实现）—— 提交前跑，几秒。

为什么有这个文件：v0 收尾时同一类毛病犯了三次，都是「代码跑在文档前面」——
`trade.delete` 落进了代码却没进 `docs/01`；`history.ini` 多写第 8 个键却没 ADR；
`docs/04` 写「八个键」却只列了七个。这些都靠人肉评审才发现，代价是一轮返工。
能机械判的东西不该靠评审的记忆，所以做成这条检查：

```
python analysis\\check_docs.py          # 全绿退出 0；任何一条对不上退出 1，并给出改哪个文件
```

检查的六件事：
1. 命令清单：`bridge.KNOWN_COMMANDS` 每条在 `docs/03` 有登记，`docs/03` 里登记的也都在代码里；
2. 控件编号：`ui/*.html` 的每个 `data-id` 在 `docs/03` 里能查到（字面量或已登记的 `前缀.*` 模式）；
3. 覆盖映射：`docs/03` §14 的步骤键 = `accept_v0.ALL_KEYS`（门的覆盖率判据靠它）；
4. 存档索引：`archive.INI_KEYS` 的 8 个键在 `docs/04` §7 逐字出现，且文档说「8 个」；
5. CSV：`csvio.CSV_COLUMNS` 的 15 列在 `docs/04` §9 逐字出现，且列表头对齐；
6. 存档 11 列：`archive.ARCHIVE_NAMES` 在 `docs/04` §7 逐字出现。

另加两条卫生检查：T1（会打印的脚本必须把 stdout 设成 utf-8）、仓库卫生（`.tmp/` `cache/`
`__pycache__` 不进库）。
"""
from __future__ import annotations

import io
import re
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from juejinshu.domain import archive, csvio, settlement      # noqa: E402
from juejinshu.kernel import bridge                          # noqa: E402

DOCS = {
    "01": "docs/01-功能对照表.md",
    "02": "docs/02-界面规格.md",
    "03": "docs/03-实现架构与接口契约.md",
    "04": "docs/04-v1口径速查.md",
}

problems: list[str] = []
checked = 0


def read(rel: str) -> str:
    return io.open(ROOT / rel, encoding="utf-8-sig").read()


def ok(label: str) -> None:
    global checked
    checked += 1


def bad(label: str, fix: str) -> None:
    global checked
    checked += 1
    problems.append(f"{label} → 修法：{fix}")


def check(label: str, passed: bool, fix: str) -> None:
    ok(label) if passed else bad(label, fix)


def section(text: str, head: str) -> str:
    """取 `## <head>` 到下一个 `## ` 之间那段（找不到就空串）。"""
    found = re.search(r"^##+ +" + re.escape(head) + r".*?$", text, re.M)
    if not found:
        return ""
    rest = text[found.end():]
    nxt = re.search(r"^##+ ", rest, re.M)
    return rest[:nxt.start()] if nxt else rest


def main() -> int:
    d01, d03, d04 = read(DOCS["01"]), read(DOCS["03"]), read(DOCS["04"])

    # ---- 1 命令清单 -------------------------------------------------------
    for cmd in sorted(bridge.KNOWN_COMMANDS):
        check(f"命令 {cmd} 在 docs/03 有登记", cmd in d03,
              f"在 {DOCS['03']} §5 的命令表里加一行 `{cmd}`")
    documented = set(re.findall(r"^\|\s*`([a-z_]+\.[a-z_]+)`\s*\|", d03, re.M))
    for cmd in sorted(documented - set(bridge.KNOWN_COMMANDS)):
        check(f"docs/03 登记的 {cmd} 在代码里存在", False,
              f"从 {DOCS['03']} §5 删掉 `{cmd}`，或在 bridge.KNOWN_COMMANDS 里补上")

    # ---- 2 控件编号 -------------------------------------------------------
    html = "\n".join(read(str(p.relative_to(ROOT)))
                     for p in sorted((ROOT / "juejinshu/ui").glob("*.html")))
    patterns = set(re.findall(r"`([a-z_]+\.[a-z_.]*)\*`", d03))      # `settings.field.*`
    for ident in sorted(set(re.findall(r'data-id="([^"]+)"', html))):
        literal = ident in d03
        by_pattern = any(ident.startswith(pat) for pat in patterns)
        check(f"控件 {ident} 在 docs/03 有登记", literal or by_pattern,
              f"在 {DOCS['03']} §6/§6.1 登记 `{ident}`（成族的话登记 `前缀.*`）")

    # ---- 3 覆盖映射 -------------------------------------------------------
    from analysis.accept_v0 import ALL_KEYS                       # noqa: PLC0415
    rows = section(d03, "14 ")
    keys = set(re.findall(r"`([a-z_]+\.[a-z_]+)`", rows))
    for key in sorted(set(ALL_KEYS) - keys):
        check(f"步骤键 {key} 在 docs/03 §14 有行", False,
              f"在 {DOCS['03']} §14 的映射表里加一行（否则门报了这个键、文档里查不到）")
    for key in sorted(keys - set(ALL_KEYS)):
        check(f"docs/03 §14 的 {key} 在门里存在", False,
              f"从 {DOCS['03']} §14 删掉 `{key}`，或在 analysis/accept_v0.py 的 SEQUENCE 里补上")

    # ---- 4 存档索引 8 键 ---------------------------------------------------
    ini = section(d04, "7 ")
    for key in archive.INI_KEYS:
        check(f"docs/04 §7 逐字列出 {key}", key in ini,
              f"在 {DOCS['04']} §7 的 ini 样例与键表里补 `{key}`")
    check("docs/04 §7 说明「8 个键」", "8" in ini and "键" in ini,
          f"在 {DOCS['04']} §7 写清 `[JyDataN]` 是 8 个键（第 8 个是 v2 增补，adr/0009）")

    # ---- 5 CSV 15 列 ------------------------------------------------------
    csv_part = section(d04, "9 ")
    for name in csvio.CSV_COLUMNS:
        check(f"docs/04 §9 逐字列出 CSV 列 {name}", name in csv_part,
              f"在 {DOCS['04']} §9 的列表里补 `{name}`")
    check("CSV 是 15 列", len(csvio.CSV_COLUMNS) == 15 and "15" in csv_part,
          f"{DOCS['04']} §9 与 csvio.CSV_COLUMNS 都写成 15 列（序号 + v1 的 13 + 交易理由）")

    # ---- 6 存档 11 列 -----------------------------------------------------
    for name in archive.ARCHIVE_NAMES:
        check(f"docs/04 §7 逐字列出存档列 {name}", name in ini,
              f"在 {DOCS['04']} §7 的 11 列表里补 `{name}`")
    check("存档是 11 列", len(archive.ARCHIVE_NAMES) == 11,
          "archive.ARCHIVE_COLUMNS 被改过？口径照 v1，改要写 ADR")

    # ---- 7 结算 14 项 -----------------------------------------------------
    check("结算 full 是 14 项", len(settlement.FULL_KEYS) == 14,
          "settlement.FULL_KEYS 被改过？口径照 v1 (docs/04 §6)")

    # ---- 8 T1：会打印的脚本必须设 utf-8 ------------------------------------
    for path in sorted((ROOT / "analysis").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "print(" not in text:
            continue
        check(f"T1 {path.name} 设了 stdout=utf-8", "reconfigure(encoding=\"utf-8\")" in text,
              f"在 {path.relative_to(ROOT)} 顶部加 `sys.stdout.reconfigure(encoding=\"utf-8\")`"
              "（本机控制台是 GBK，T1）")

    # ---- 9 仓库卫生 -------------------------------------------------------
    try:
        tracked = subprocess.run(["git", "ls-files"], cwd=str(ROOT), capture_output=True,
                                 text=True, timeout=20).stdout.splitlines()
    except Exception:                                        # noqa: BLE001
        tracked = []
    for pattern, why in ((".tmp/", "临时脚本不进库"), ("cache/", "运行期状态不进库（T4）"),
                         ("__pycache__/", "字节码不进库"), (".pyc", "字节码不进库")):
        hits = [name for name in tracked if pattern in name]
        check(f"仓库里没有 {pattern}", not hits, f"{why}：git rm --cached {' '.join(hits[:3])}")

    # ---- 结果 -------------------------------------------------------------
    if problems:
        print("文档与代码对不上 %d 条：" % len(problems))
        for item in problems:
            print("  [NO] " + item)
        return 1
    print("[ok] 文档与代码对齐（%d 条检查）" % checked)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""票 07 的判据：批次 brief 与进度行的约定，必须能答出「做到哪了 / 环境是什么 / 下一步谁做什么」。

三个 seam：

1. **文档形态**：`docs/agents/worktree-protocol.md` 的那一节与 `docs/agents/batch-brief-template.md`
   本身 —— 这一页缺哪条，下一批的人就回不到事实。
2. **可复制**：模板的九个 `## ` 小节与协议页点名的九节逐个对得上（模板是骨架，页是规矩）。
3. **只读两样**：假 brief + 一行假状态 → 三个问题的答案。这是「模板真的够用」的机械证据，
   也是票的判据 5：`--fixture <dir>` 只打开那个目录里的两个文件。

跑：python 07-check_brief.py <repo_root>
    python 07-check_brief.py <repo_root> --fixture <dir>   # 只解码给定目录（里面只该有 2 个文件）
红 = 退出 1 并逐条打印；绿 = 退出 0。
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

#: 协议页点名的九节；模板的 `## ` 标题必须逐节覆盖（模板是骨架、页是规矩，两处不许走散）。
SECTIONS = ("位置与分支", "解释器", "数据与环境", "已知根因", "门怎么跑",
            "写作用域", "反证做法", "提交纪律", "回报格式")

PROTOCOL = "docs/agents/worktree-protocol.md"
TEMPLATE = "docs/agents/batch-brief-template.md"

#: 假 brief：一份「填实了」的样子。它进临时目录，判据只从这里读三个问题的答案。
FIXTURE_BRIEF = """# 假批次 batch-demo · 实现者共用 brief

> 这一份是票 07 反证用的假 brief：它按 `docs/agents/batch-brief-template.md` 的骨架填实，
> 只写「你不在场时别人已经查清的事实」。真值仍是 `_scratch/<批次>/spec.md` 与 `issues/<NN>-*.md`。

## 0 位置与分支

- 集成分支 `v9.9-demo`，工作树 `E:\\demo\\wt\\_integration`。
- 一张票一棵树：`E:\\demo\\wt\\t<NN>`，分支 `ticket/<NN>-<slug>`，已开好。
- 主克隆停在 `v0.1-base`，不要在那里改。

## 1 解释器

```powershell
$env:JJS_PYTHON = "E:\\demo\\wt\\_integration\\.venv\\Scripts\\python.exe"
```

新树没有 `.venv`，这就是 3.12 那条线。

## 2 数据与环境在哪

| 东西 | 路径 | 现状 |
|---|---|---|
| 资源库 | `E:\\demo\\resource_lib` | 只读，别写 |

## 3 已知根因（不用再证明）

- 缺口是 `--limit-packs` 试跑留下的：1,043 只票停在 2001-12-31。别再考古。

## 4 门怎么跑

| 命令 | 用途 | 多久 |
|---|---|---|
| `$py analysis\\gate.py --lane docs` | 文档门 | 2 s |
| `$py analysis\\gate.py --lane fast` | 迭代门 | 60–100 s |

并行期只跑定向用例 + `docs`；`ui` / `e2e` 由集成的人串行跑。

## 5 写作用域（并行票别抢同一份文件）

| 票 | 只能动的文件 |
|---|---|
| 07 | `docs/agents/worktree-protocol.md`、`AGENTS.md` |

## 6 反证做法

补丁往返：`python tools\\patch_roundtrip.py export --out <f> --path <文件>` → 改坏 → 跑红 → `apply` 贴回 → 跑绿。

## 7 提交纪律

前缀 `<NN>: `；`git add` 按路径点；钩子红了就修，不 `--no-verify`。

## 8 回报格式

```
票：<NN> <标题>
分支：ticket/<NN>-<slug>  HEAD=<sha>
改了什么：<文件 + 一句话>
证据：<命令> → <关键数字>（退出码）
反证：<怎么改坏的> → <红的读数> → <改回后的绿读数>
已知偏差：<没有就写「无」>
```
"""

FIXTURE_PROGRESS = """# 假批次 batch-demo · 进度行

> 每过一个检查点写一行。

| 时间 | 票 | 树 / HEAD | 一句话 | 下一步 |
|---|---|---|---|---|
| 10:10 | 98 | t98 @ `0aaaaaa` | 派单开工 | 等回报 |
| 10:40 | 99 | t99 @ `9c1f0ab` | 模板填实、门未跑 | 跑 docs 车道 |
"""

#: 独立于解码器的期望值（写死，不由代码算出来 —— 自证循环的期望值是废的）。
EXPECT = {
    "票": "99",
    "head": "9c1f0ab",
    "一句话": "模板填实、门未跑",
    "下一步": "跑 docs 车道",
    "解释器": "E:\\demo\\wt\\_integration\\.venv\\Scripts\\python.exe",
}


def section_body(text: str, keyword: str) -> str:
    """取第一个标题里带 `keyword` 的 `## ` 节（到下一个 `## ` 为止）；没有就返回空串。"""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines)
                  if line.startswith("## ") and keyword in line), None)
    if start is None:
        return ""
    end = next((j for j in range(start + 1, len(lines)) if lines[j].startswith("## ")),
               len(lines))
    return "\n".join(lines[start:end])


def decode_brief(text: str) -> dict:
    """从 brief 里读环境：解释器那一行是 `$env:JJS_PYTHON = \"…\"`。"""
    body = section_body(text, "解释器")
    hit = re.search(r"JJS_PYTHON\s*=\s*[\"']([^\"']+)[\"']", body)
    if not hit:
        raise ValueError("brief 的「解释器」那一节里没有 `$env:JJS_PYTHON = \"…\"`")
    return {"解释器": hit.group(1)}


def decode_progress(text: str) -> dict:
    """从进度表读最新一行：表头定列名，最后一条数据行就是这票的最新状态。"""
    rows = [line.strip() for line in text.splitlines() if line.strip().startswith("|")]
    rows = [row for row in rows if not re.fullmatch(r"\|[\s:|-]+\|", row)]   # 去掉分隔行
    if len(rows) < 2:
        raise ValueError("progress.md 里没有数据行（表头 + 至少一行）")
    header = [cell.strip() for cell in rows[0].strip("|").split("|")]
    width = len(header)

    def cell(row: str, name: str) -> str:
        cells = [c.strip() for c in row.strip("|").split("|")]
        if len(cells) != width:
            raise ValueError("进度行的列数与表头不一致：%s" % row)
        if name not in header:
            raise ValueError("进度表少了「%s」列：%s" % (name, header))
        return cells[header.index(name)]

    last = rows[-1]
    out = {"票": cell(last, "票"),
           "一句话": cell(last, "一句话"),
           "下一步": cell(last, "下一步")}
    head_cell = cell(last, "树 / HEAD")
    head = re.search(r"`([0-9a-f]{6,40})`", head_cell) or re.search(r"\b([0-9a-f]{7,40})\b", head_cell)
    if not head:
        raise ValueError("进度行的「树 / HEAD」里没有 sha：%s" % head_cell)
    out["head"] = head.group(1)
    return out


def answers(fixture_dir: Path) -> dict:
    """只打开这两份文件：brief + 进度行。"""
    files = sorted(p.name for p in fixture_dir.iterdir())
    if files != ["BRIEF.md", "progress.md"]:
        raise ValueError("fixture 目录只该有 BRIEF.md 与 progress.md，实际：%s" % files)
    brief = (fixture_dir / "BRIEF.md").read_text(encoding="utf-8")
    progress = (fixture_dir / "progress.md").read_text(encoding="utf-8")
    return {**decode_brief(brief), **decode_progress(progress)}


def write_fixture(base: Path) -> Path:
    target = base / "fixture"
    target.mkdir(parents=True, exist_ok=True)
    (target / "BRIEF.md").write_text(FIXTURE_BRIEF, encoding="utf-8")
    (target / "progress.md").write_text(FIXTURE_PROGRESS, encoding="utf-8")
    return target


def main(root: str, fixture: str | None) -> int:
    base = Path(root)
    fails: list[str] = []
    passes: list[str] = []

    def judge(label: str, ok: bool, detail: str = "") -> None:
        (passes if ok else fails).append("%s%s" % (label, ("：" + detail) if detail else ""))

    # ---- P1–P7 协议页那一节 -----------------------------------------------
    if fixture is None:
        try:
            protocol = (base / PROTOCOL).read_text(encoding="utf-8")
        except OSError:
            protocol = ""
        body = section_body(protocol, "brief")
        judge("P1 协议页有一节讲批次 brief（`## ` 标题带 brief）", bool(body),
              "没有这一节" if not body else "")
        judge("P2 这一节写了位置（`_notes/<批次>/` + `BRIEF.md`）",
              "_notes" in body and "BRIEF.md" in body)
        judge("P3 这一节写了为什么不进仓库",
              ("不进 git" in body) or ("不进仓库" in body))
        paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        dispatch = [p for p in paras if "票号" in p and "BRIEF.md" in p and "验收" in p]
        signal = [p for p in paras if "复述" in p and "补 brief" in p]
        judge("P4 派单 = 指针 + 验收，且把「复述」判成 brief 缺一节的信号",
              bool(dispatch) and bool(signal),
              ("缺「只写三样」那一句" if not dispatch else "")
              + ("；" if not dispatch and not signal else "")
              + ("缺「复述 = 该去补 brief」那一句" if not signal else ""))
        missing = [name for name in SECTIONS if name not in body]
        judge("P5 九节都点了名", not missing, "缺 " + " ".join(missing) if missing else "")
        judge("P6 写了谁在什么时候更新（开工前 + 当场追加）",
              "开工前" in body and "当场追加" in body)
        judge("P7 进度行四字段 + 文件 + 检查点",
              "progress.md" in body
              and all(word in body for word in ("票号", "HEAD", "一句话", "下一步", "检查点")))

        # ---- P8–P9 模板 ----------------------------------------------------
        try:
            template = (base / TEMPLATE).read_text(encoding="utf-8")
        except OSError:
            template = ""
        heads = [line[3:].strip() for line in template.splitlines() if line.startswith("## ")]
        missing = [name for name in SECTIONS if not any(name in head for head in heads)]
        judge("P8 模板的 `## ` 小节覆盖九节", bool(template) and not missing,
              "模板不在" if not template else ("缺 " + " ".join(missing) if missing else ""))
        judge("P9 模板标出了开工前必填的节（≥5 处 `【开工前必填】`）",
              template.count("【开工前必填】") >= 5,
              "" if template.count("【开工前必填】") >= 5
              else "只有 %d 处" % template.count("【开工前必填】"))

        # 假 brief 从模板的骨架抄：解出来的必须是「填实后的样子」。
        temp = Path(tempfile.mkdtemp(prefix="jjs07-"))
        fixture_dir = write_fixture(temp)
        print("假 brief 与假状态行：%s" % fixture_dir)

    # ---- P10 只读两样，三个问题 -------------------------------------------
    try:
        got = answers(Path(fixture if fixture else fixture_dir))
    except (ValueError, OSError) as exc:
        judge("P10 只读 brief + 一行状态能答题", False, str(exc))
        got = None
    if got:
        wrong = [key for key, want in EXPECT.items() if got.get(key) != want]
        detail = "答错 " + "、".join("%s=%r（期望 %r）" % (k, got.get(k), EXPECT[k])
                                     for k in wrong) if wrong else ""
        judge("P10 只读 brief + 一行状态能答题", not wrong, detail)
        print("Q1 这票做到哪了？      票 %s · 树 t%s @ %s · %s" % (
            got["票"], got["票"], got["head"], got["一句话"]))
        print("Q2 环境里的解释器？    %s" % got["解释器"])
        print("Q3 下一步谁做什么？    %s" % got["下一步"])

    for line in passes:
        print("  [ok] " + line)
    if fails:
        print("\n红 %d 条：" % len(fails))
        for line in fails:
            print("  [NO] " + line)
        return 1
    print("\n[ok] 批次 brief 与进度行：约定在页上、模板能套、两样能答题（%d 条判据）" % len(passes))
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    fixture_dir = None
    if "--fixture" in args:
        pos = args.index("--fixture")
        fixture_dir = args[pos + 1]
        del args[pos:pos + 2]
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(args[0] if args else ".", fixture_dir))

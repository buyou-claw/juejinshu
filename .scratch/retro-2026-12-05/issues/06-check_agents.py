# -*- coding: utf-8 -*-
"""票 06 的判据（不进仓库）：AGENTS.md 只留「不变量 + 指针」。

seam 1：AGENTS.md 这份文本本身（agent 每轮都读的那一份）。
seam 2：AGENTS.md → docs/05 §2 的指针链（冷启动：只读 AGENTS.md 的新手要能一次走到车道说明）。
seam 3：仓库自己的文档门（`analysis/check_docs.py`）与车道门（`python analysis/gate.py --lane docs`）——
        由外部命令跑，这个脚本只判前两个 seam。

跑：python check_agents.py <repo_root>
红 = 退出 1 并逐条打印；绿 = 退出 0。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

#: 瘦身目标：206 → 这份上限。判据是「显著下降」，不是精确到行。
LINE_LIMIT = 120
#: `analysis/gate.py` 的 `VALID_LANES` —— 车道集合是不变量，必须能在 AGENTS.md 里认出来。
LANES = ("docs", "fast", "pytest", "ui", "e2e", "teeth", "journey", "full", "soak",
         "seeds", "doctor")
#: 硬规矩的编号被别处引用（`docs/05` §1/§8 → 7；`adr/0015` → 9；`adr/0024` → 8；
#: `docs/agents/issue-tracker.md` → 10），所以编号不能挪。
RULES = range(1, 11)
#: 陷阱编号同样被引用（`analysis/*.py`、`.agents/skills`、`docs/03`），不能删号。
TRAPS = range(1, 13)

DATE = re.compile(r"20\d\d-\d\d-\d\d")
COUNT = re.compile(r"\d[\d,]*\s*(?:条|步|击)")
DURATION = re.compile(r"\d+(?:\.\d+)?\s*(?:s\b|秒|分钟|min\b)")
STAGES = re.compile(r"\bP[1-4][ab]?\b")
LANE_TABLE_POINTER = re.compile(r"docs/05-测试框架\.md")
READINGS_POINTER = re.compile(r"analysis/reports/")


def main(root: str) -> int:
    base = Path(root)
    agents = (base / "AGENTS.md").read_text(encoding="utf-8")
    lines = agents.splitlines()
    frame = (base / "docs/05-测试框架.md").read_text(encoding="utf-8")
    frame_lines = frame.splitlines()

    fails: list[str] = []
    passes: list[str] = []

    def judge(label: str, ok: bool, detail: str = "") -> None:
        (passes if ok else fails).append("%s%s" % (label, ("：" + detail) if detail else ""))

    # ---- A1 日期即读数 -----------------------------------------------------
    hits = [(no, line.strip()[:60]) for no, line in enumerate(lines, 1) if DATE.search(line)]
    judge("A1 没有带日期的读数", not hits,
          "%d 处，第一处 L%d：%s" % (len(hits), hits[0][0], hits[0][1]) if hits else "")

    # ---- A2 条数即读数 -----------------------------------------------------
    hits = [(no, line.strip()[:60]) for no, line in enumerate(lines, 1) if COUNT.search(line)]
    judge("A2 没有「N 条 / N 步 / N 击」这种会变的条数", not hits,
          "%d 处，第一处 L%d：%s" % (len(hits), hits[0][0], hits[0][1]) if hits else "")

    # ---- A3 耗时即读数 -----------------------------------------------------
    hits = [(no, line.strip()[:60]) for no, line in enumerate(lines, 1) if DURATION.search(line)]
    judge("A3 没有「N s / 秒 / 分钟」这种耗时读数", not hits,
          "%d 处，第一处 L%d：%s" % (len(hits), hits[0][0], hits[0][1]) if hits else "")

    # ---- A4 阶段表压成指针 -------------------------------------------------
    stage_lines = [(no, line) for no, line in enumerate(lines, 1) if STAGES.search(line)]
    stage_bad = [(no, line.strip()[:70]) for no, line in stage_lines if "adr/" not in line]
    judge("A4 P1–P4 只作为指针出现（每条提到它的行都带 adr 指针）",
          not stage_bad and len(stage_lines) <= 2,
          "占 %d 行，其中没带 adr 的 %d 行；第一处 L%d：%s"
          % (len(stage_lines), len(stage_bad), stage_bad[0][0], stage_bad[0][1])
          if stage_bad or len(stage_lines) > 2 else "")

    # ---- A5 行数显著下降 ---------------------------------------------------
    judge("A5 行数 ≤ %d" % LINE_LIMIT, len(lines) <= LINE_LIMIT, "现在 %d 行" % len(lines))

    # ---- A6 读数看哪里：指针在 --------------------------------------------
    judge("A6 车道说明有指针（docs/05 + §2）",
          bool(LANE_TABLE_POINTER.search(agents)) and "§2" in agents)
    judge("A6 读数有指针（analysis/reports/）", bool(READINGS_POINTER.search(agents)))

    # ---- A7 车道集合认得出来 ----------------------------------------------
    missing = [lane for lane in LANES if "`%s`" % lane not in agents]
    judge("A7 十一条车道名都在", not missing, "缺 " + " ".join(missing) if missing else "")

    # ---- A8 硬规矩编号没挪（外部有引用）-----------------------------------
    missing = [str(n) for n in RULES if not re.search(r"^\|\s*%d\s*\|" % n, agents, re.M)]
    judge("A8 硬规矩 1–10 逐条还在（编号被 docs/05、adr/0015、adr/0024、issue-tracker 引用）",
          not missing, "缺 " + " ".join(missing) if missing else "")

    # ---- A9 陷阱编号没挪（analysis/*、.agents/skills、docs/03 引用）--------
    # 编号可以写在 `###` 标题里，也可以写在表格的一行里 —— 判据是「T<n> 这个号还在」，
    # 不是「必须是几级标题」（15 个文件按号引用，号挪了就指向别的坑）。
    heads = {int(m.group(1)): line for line in lines
             for m in [re.match(r"^(?:### |\| )T(\d+)\b", line)] if m}
    missing = [n for n in TRAPS if n not in heads]
    dated = [(n, heads[n].strip()[:50]) for n in TRAPS if n in heads and DATE.search(heads[n])]
    judge("A9 陷阱 T1–T12 逐条还在且标题不带日期", not missing and not dated,
          ("缺 %s " % missing if missing else "") + ("标题带日期：%s" % dated if dated else ""))

    # ---- A10 冷启动：只读 AGENTS.md 走到车道表 -----------------------------
    # 第 1 跳：AGENTS.md 里回答「我要跑门」的那一行。
    hop1 = [(no, line) for no, line in enumerate(lines, 1) if "gate.py --lane" in line]
    # 第 2 跳：那一行**所在的整节**里必须有一行同时点名 docs/05 与 §2。
    # 「一次可达」判的是同一节内可达（往前往后都算）—— 新手从这一节读下来就该看见落点。
    hop2_ok = False
    hop2_where = 0
    if hop1:
        hit = hop1[0][0] - 1
        start = 0
        for no in range(hit, -1, -1):
            if lines[no].startswith("## "):
                start = no
                break
        end = len(lines)
        for no in range(hit, len(lines)):
            if lines[no].startswith("## "):
                end = no
                break
        for no in range(start, end):
            if LANE_TABLE_POINTER.search(lines[no]) and "§2" in lines[no]:
                hop2_ok, hop2_where = True, no + 1
                break
    judge("A10 冷启动：AGENTS.md 有跑门那一行，且同一节内一次指到 docs/05 §2",
          bool(hop1) and hop2_ok,
          "没有 `gate.py --lane` 那一行" if not hop1 else
          ("同一节里没有「docs/05 + §2」的指针" if not hop2_ok else ""))
    # 第 3 跳：落点真有「## 2 车道」那张表。
    landing = [no for no, line in enumerate(frame_lines, 1) if re.match(r"^## 2 ", line)]
    judge("A10 落点 docs/05 有「## 2 车道」", bool(landing),
          "" if landing else "docs/05 里找不到 `## 2 ` 那一节")

    print("冷启动指针链：AGENTS.md L%s（`gate.py --lane …`）→ AGENTS.md L%s（docs/05 §2）"
          "→ docs/05 L%s（## 2 车道）"
          % (hop1[0][0] if hop1 else "-", hop2_where or "-", landing[0] if landing else "-"))

    for line in passes:
        print("  [ok] " + line)
    if fails:
        print("\n红 %d 条：" % len(fails))
        for line in fails:
            print("  [NO] " + line)
        return 1
    print("\n[ok] AGENTS.md 只剩不变量与指针（%d 条判据）" % len(passes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "."))

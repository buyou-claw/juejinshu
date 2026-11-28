# -*- coding: utf-8 -*-
r"""`analysis/pre_merge.py` —— 合并门前的那一道：按改动面选车道，别让 merge 裸奔。

```powershell
python analysis\pre_merge.py            # 按 index（即将成为 merge 提交的内容）选
python analysis\pre_merge.py --dry-run  # 只看决定，不跑门
```

## 为什么需要它

`.githooks` 原来只有 `commit-msg` 与 `pre-commit`：**任何 `git merge` 都不跑门**，
而 `--lane fast` 是 `-m "not ui and not slow"` —— 39 步验收不在里面。

2026-11-28 的实测代价：票 04 的静止帧短路把「`pinned` 松开后切回相位屏」一起吞了，
四棵树各自全绿，合并之后 `accept_v0` 22 步红、`--lane e2e` 300 s 超时。**没有任何一道门看这一刀。**

## 判据（按改动面，不按人记得）

| 改了 | 合并前必须跑 |
|---|---|
| 恒跑 | `--lane docs`（文档↔代码对齐，约 2 s） |
| `juejinshu/ui/**` | `--lane e2e`（39 步，80–110 s）；`--lane fast` 一并跑 |
| `juejinshu/kernel/**` | `--lane fast` |
| 只改 `.scratch/**` / `*.md` | 只有 `docs` |

`--lane e2e` 只压在 `ui/**` 上：它是唯一「界面行为变了、快用例却看不见」的改法。
闸门总预算按 90 s 量级设计；真超了先报，不要退成「什么都不跑」。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8")          # AGENTS T1：控制台是 GBK

GATE = ROOT / "analysis" / "gate.py"

#: 改动面 → 额外车道。顺序即执行顺序（便宜的在前，红了早停）。
BY_PATH: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("juejinshu/ui/", ("fast", "e2e")),
    ("juejinshu/kernel/", ("fast",)),
    ("juejinshu/core/", ("fast",)),
    ("juejinshu/data/", ("fast",)),
    ("analysis/", ("fast",)),
)


def staged_files(rev_range: str | None = None) -> list[str]:
    """这次合并要落进去的文件（相对第一父）。

    merge 时 index 已经是合并结果，`git diff --cached --name-only` 就是答案；
    手工预演（`--dry-run` 且没有进行中的 merge）时退成「工作区相对 HEAD 的改动」。
    """
    if rev_range:
        cmd = ["git", "diff", "--name-only", rev_range]
    else:
        cmd = ["git", "diff", "--cached", "--name-only"]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    files = [line.strip() for line in (out.stdout or "").splitlines() if line.strip()]
    if files:
        return files
    if rev_range:
        return []
    fallback = subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True)
    return [line.strip() for line in (fallback.stdout or "").splitlines() if line.strip()]


def pick_lanes(files: list[str]) -> tuple[str, ...]:
    """恒跑 `docs`；其余按改动面加。返回去重后的有序元组。"""
    lanes: list[str] = ["docs"]
    text = "\n".join(files)
    for prefix, extra in BY_PATH:
        if prefix in text:
            for lane in extra:
                if lane not in lanes:
                    lanes.append(lane)
    return tuple(lanes)


def interpreter_note() -> str:
    """一行环境自述：判门用的解释器与仓库声明的解释器是不是同一个。

    这不是闸门（红了也不拦），因为换解释器是人的决定；但它必须出现在每次合并门的
    开头 —— 2026-11-28 那次「两套解释器跑同一个门、结论不同」吵了两轮才发现。
    """
    version = "%d.%d" % sys.version_info[:2]
    declared = ""
    try:
        declared = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
    except OSError:
        declared = "?"
    mark = "一致" if declared and declared in version else "不一致（人判）"
    return "[pre-merge] python %s（%s）；.python-version=%s → %s" % (
        sys.version.split()[0], sys.executable, declared or "?", mark)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="合并门：按改动面选车道")
    parser.add_argument("--dry-run", action="store_true", help="只打印决定，不跑门")
    parser.add_argument("--range", dest="rev_range", default=None,
                        help="手工预演：给出 <base>..<head> 而不是读 index")
    args = parser.parse_args(argv)

    files = staged_files(args.rev_range)
    lanes = pick_lanes(files)

    print(interpreter_note())
    print("[pre-merge] 改动面 %d 个文件；车道 %s" % (len(files), ",".join(lanes)))
    for name in files[:40]:
        print("  -", name)
    if len(files) > 40:
        print("  … 另有 %d 个" % (len(files) - 40))

    if args.dry_run or not files:
        if not files:
            print("[pre-merge] 没有可判的改动（干净的 index），不跑门")
        return 0

    for lane in lanes:
        print("[pre-merge] >>> gate --lane %s" % lane, flush=True)
        code = subprocess.call([sys.executable, str(GATE), "--lane", lane])
        if code != 0:
            print("[pre-merge] lane=%s 红了（exit=%d）：修完再合并，不要 --no-verify"
                  % (lane, code))
            return code
    print("[pre-merge] 全绿：%s" % ",".join(lanes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

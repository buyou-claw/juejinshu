# -*- coding: utf-8 -*-
r"""`tools/jmerge.py` —— 一条命令合并：先把生成物恢复成 `HEAD` 版本，再 `git merge`。

```powershell
python tools\jmerge.py -m "merge: 03 生成物不再挡住合并" v0.8-integration
python tools\jmerge.py -m "merge: 03 自证" v0.8-integration --keep-dirty   # 脏副本留一份
python tools\jmerge.py -m "…" v0.8-integration --dry-run                   # 只打印，不合并
```

## 为什么不是钩子做（这是这张票的真实难点）

`.githooks/pre-merge-commit` 跑得太晚。工作树里脏的 `analysis/reports/*.json` 会让
`git merge` 在**开始之前**就退回来：

```
error: Your local changes to the following files would be overwritten by merge:
        analysis/reports/gate.json
```

那一刻钩子还没被叫到 —— 2026-11-30 这一批四个合并撞了四次，一次都没栽在门上，全栽在这句话上。
所以修复点是**合并这条命令本身**：

1. `analysis/pre_merge.py --restore-generated`：恢复逻辑的**唯一落点**（只碰
   `analysis/reports/**`；`--keep-dirty` 时把被覆盖的脏副本留到 `.tmp_dirty/reports-<stamp>/`
   并打印路径）；
2. 原样 `git merge -m … <ref>`：合并门照旧由 `pre-merge-commit` 跑，这里**不重写一遍门**。

## 口径偏离（`docs/agents/review-checklist.md` §4）

票上写的判据是「人为把 `analysis/reports/gate.json` 改脏，`git merge` 一次成功」。机制上它
落成「**一条命令**一次成功」：`git merge` 单条命令救不了它之前就被拒的那个 merge，`-m` 也不
解决工作树脏。偏离已写进 `docs/agents/worktree-protocol.md`（「生成物：`merge=ours`」一节）。

## 退出码

`0` 合并完成（或 `--dry-run`）；`1` 有冲突 / 被 git 拒（照 git 的码传出去）；
`2` 用法或环境（恢复那一步失败、已经有进行中的合并、不在 git 仓库里）。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")          # AGENTS T1：控制台是 GBK

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXIT_OK, EXIT_RED, EXIT_ENV = 0, 1, 2

USAGE = r'python tools\jmerge.py -m "merge: <NN> <标题>" <ref> [--keep-dirty] [--dry-run]'


def repo_root(cwd: Path | None = None) -> Path | None:
    """仓库根（`tools/` 可能在任意一层被调起来；`git merge` 统一在根上跑）。"""
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(cwd or Path.cwd()),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    text = (done.stdout or "").strip()
    if done.returncode != 0 or not text:
        return None
    return Path(text)


def merge_in_progress(root: Path) -> bool:
    """`MERGE_HEAD` 在 = 上一次合并没解完就有人想再合一次（`.git` 在 worktree 里是文件，别拼路径）。"""
    done = subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=str(root),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.returncode == 0


def restore_argv(root: Path, *, keep_dirty: bool, dry_run: bool) -> list[str]:
    """要跑的「恢复生成物」那条命令（逻辑在 `analysis/pre_merge.py`，这里只搭参数）。"""
    argv = [sys.executable, str(Path(root) / "analysis" / "pre_merge.py"), "--restore-generated"]
    if keep_dirty:
        argv.append("--keep-dirty")
    if dry_run:
        argv.append("--dry-run")
    return argv


def merge_argv(message: str, refs: list[str]) -> list[str]:
    """`-m` 是必须的：别用 `--no-edit`，它产的 `Merge branch …` 不在五种前缀里。"""
    return ["git", "merge", "-m", message, *refs]


def _run(argv: list[str], root: Path) -> int:
    return int(subprocess.call([str(part) for part in argv], cwd=str(root)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一条命令合并：先恢复生成物，再 git merge")
    parser.add_argument("-m", "--message", default="",
                        help='合并提交的标题（照 issue-tracker.md：`merge: <NN> <标题>`）')
    parser.add_argument("refs", nargs="*", help="要并进来的 ref（通常是 v0.x-integration）")
    parser.add_argument("--keep-dirty", action="store_true",
                        help="被覆盖的脏副本留一份到 .tmp_dirty/reports-<stamp>/（路径会打出来）")
    parser.add_argument("--dry-run", action="store_true", help="只打印两步要跑什么，不写盘、不合并")
    args = parser.parse_args(argv)

    message = (args.message or "").strip()
    refs = [str(ref).strip() for ref in args.refs if str(ref).strip()]
    if not message or not refs:
        print("[jmerge] 用法：%s" % USAGE)
        print("[jmerge] 为什么要 `-m`：`--no-edit` 产出的 `Merge branch …` 不在 "
              "`docs/agents/issue-tracker.md` 的五种前缀里（记录不合规）")
        return EXIT_ENV

    root = repo_root()
    if root is None:
        print("[jmerge] 这里不是 git 仓库（`git rev-parse --show-toplevel` 失败）："
              "先 cd 到你的树")
        return EXIT_ENV
    if merge_in_progress(root):
        print("[jmerge] 已经有进行中的合并（MERGE_HEAD 在）：先把冲突解完 "
              "`git add … && git commit`，或者 `git merge --abort`")
        return EXIT_ENV

    restore = restore_argv(root, keep_dirty=args.keep_dirty, dry_run=args.dry_run)
    print("[jmerge] ① 恢复生成物：%s" % " ".join(restore[1:]), flush=True)
    code = _run(restore, root)
    if code != EXIT_OK:
        print("[jmerge] 恢复生成物这一步失败了（exit=%d）：不合并，先修它" % code)
        return code

    merge = merge_argv(message, refs)
    print("[jmerge] ② %s" % " ".join(merge), flush=True)
    if args.dry_run:
        print("[jmerge] （--dry-run）只打印，不合并")
        return EXIT_OK

    code = _run(merge, root)
    if code == EXIT_OK:
        print("[jmerge] 合并完成（合并门由 .githooks/pre-merge-commit 跑）；"
              "跑过门之后 `analysis/reports/*.json` 会再脏，属正常（门自己会重新生成）")
    elif code == EXIT_RED:
        print("[jmerge] 冲突或被 git 拒（exit=1）：解冲突自己解完 "
              "`git add <路径> && git commit -m \"merge: …\"`，别把冲突留给集成的人")
        print("[jmerge] 两种常见的「不是冲突」：")
        print("  · 「local changes would be overwritten」→ 脏的不止 analysis/reports/**"
              "（那一组已经被恢复了），看 git 点名的是哪条路径，自己去处理；")
        print("  · 「untracked working tree files would be overwritten」→ 被合并方要**新建**的路径"
              "在你树里是未跟踪文件。`restore_generated()` 不会替你删未跟踪文件"
              "（analysis/reports/** 里那一份可能是某次设备环唯一的证据）：先拷走，再删。")
    return code


if __name__ == "__main__":
    raise SystemExit(main())

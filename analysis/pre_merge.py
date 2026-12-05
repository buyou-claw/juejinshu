# -*- coding: utf-8 -*-
r"""`analysis/pre_merge.py` —— 合并门前的那一道：按改动面选车道，别让 merge 裸奔。

```powershell
python analysis\pre_merge.py            # 按 index（即将成为 merge 提交的内容）选
python analysis\pre_merge.py --dry-run  # 只看决定，不跑门
python analysis\pre_merge.py --restore-generated [--keep-dirty]   # 只恢复生成物（tools\jmerge.py 调它）
```

## 为什么要先恢复生成物（票 03，2026-11-30）

`analysis/reports/*.json` 入库，而每跑一次门就会变。`.gitattributes` 的 `merge=ours` 只决定
**合并时内容取谁**，决定不了「工作树脏了能不能开工」：脏的生成物让 `git merge` 在**开始之前**
就退回来（`error: Your local changes to the following files would be overwritten by merge`），
`.githooks/pre-merge-commit` 那时还没被叫到 —— 在钩子里恢复等于太晚，那是 2026-11-30 这一批
四个合并撞了四次的那句话。

所以恢复逻辑落在这里，由**合并那条命令**（`tools/jmerge.py`）在 `git merge` 之前调用；
`analysis/pre_merge.py` 自己跑车道之前也恢复一次 —— 合并钩子（`.githooks/pre-merge-commit`）
调的就是它，于是票 03 勾1 的字面口径（「钩子在跑门之前把生成物恢复成 `HEAD` 版本」）成立：
门是在一份干净的 `analysis/reports/**` 上开跑的。它仍然救不了「`git merge` 一开始就被 git
自己拒掉」那件事（恢复发生在钩子里，太晚），那一条由 `tools/jmerge.py` 在更早的地方解决
（口径偏离见下）。

* `restore_generated()` 是**唯一落点**：只对 `GENERATED_PATHS`（今天 = `analysis/reports`）
  做 `git reset`（index 里也暂存了生成物时）+ `git checkout --`，别的路径一个字节不动；
* `--keep-dirty` 时把被覆盖的脏副本留到 `.tmp_dirty/reports-<stamp>/`（`.tmp*` 已被
  `.gitignore` 收掉，不进库），并把路径打出来；
* 没有脏文件时**什么都不做**，也不建空目录。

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
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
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

# --------------------------------------------------------------------------- 生成物（票 03）
#
# 那一批四个合并撞了四次 `error: Your local changes to the following files would be
# overwritten by merge`。`merge=ours` 解决不了：它管**合并内容取谁**，而这里是
# **工作树脏了不许开工**，且拒绝发生在 `pre-merge-commit` 之前 —— 钩子里恢复等于太晚。
# 恢复逻辑因此落在本模块，由合并那条命令（`tools/jmerge.py`）在 `git merge` 之前调。

#: 生成物那一组路径（相对仓库根）。**恢复只碰这里**；别把 `GENERATED_PATHS` 扩大成整个
#: `analysis/`：那不是生成物，恢复它会吃掉别人的半成品（`worktree-protocol.md` 那条）。
GENERATED_PATHS: tuple[str, ...] = ("analysis/reports",)

#: 脏副本的落脚点。`.tmp*` 这一族已被 `.gitignore` 收掉（仓库卫生第 10 条），不会进库。
DIRTY_KEEP_ROOT = ".tmp_dirty"

#: 会被外层 git 导出、并且能**把命令指到另一个仓库上**的定位变量。`restore_generated(root=…)`
#: 的语义是「git 一律打在这个仓库上」，所以这几个不带进子进程。2026-11-30 的现场：合并钩子里
#: `GIT_DIR` 指向真实仓库，于是 `restore_generated(root=临时仓库)` 读到的是真实仓库的一长串
#: 脏报告 —— 一次提交钩子把两个临时仓库用例判红在一句莫名其妙的话上。
#:
#: 这一份列表是**全仓库唯一的一份**（评审 R1 §10）：`tools/patch_roundtrip.py` 原来自己抄了
#: 一份 9 个变量的，两处口径（5 vs 9）迟早分叉。合并之后取并集 —— 多剥几个只会更安全
#: （`GIT_OBJECT_DIRECTORY` / `GIT_ALTERNATE_OBJECT_DIRECTORIES` / `GIT_NAMESPACE` /
#: `GIT_CEILING_DIRECTORIES` 同样能把对象库或搜索边界钉到别处）；配置类的 `GIT_CONFIG_*`
#: **不剥**：测试与 CI 靠它做隔离。
ENV_LOCATORS: tuple[str, ...] = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                                 "GIT_PREFIX", "GIT_COMMON_DIR",
                                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                                 "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES")


def git_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """给子进程 git 用的环境：剥掉 `ENV_LOCATORS`。

    仓库位置由 `cwd` 说（`restore_generated` 的 `root`），不由环境变量说 —— 两处说法打架时
    环境变量赢，赢出来的是别人的仓库。
    """
    env = dict(os.environ if base is None else base)
    for key in ENV_LOCATORS:
        env.pop(key, None)
    return env

#: `git` 的替身签名：`(argv, cwd) -> CompletedProcess`。用例靠它把「决定」与「真跑」分开。
GitRun = Callable[[list[str], Path], "subprocess.CompletedProcess[str]"]


def diff_argv(rev_range: str | None = None) -> list[str]:
    """`staged_files` 用的 `git diff` 参数。抽成纯函数只为让「别把引号带回来」可判。

    `-c core.quotePath=false`：默认开着时非 ASCII 路径会被加引号并转成八进制
    （`"docs/05-\\346\\265\\213…"`），`pick_lanes()` 的 `prefix in text` 与合并日志里那句
    「改动面 N 个文件」都会读出引号 —— 与 `.githooks/pre-commit` 那个坑是同一个
    （`retro-2026-12-05` 票 08）。
    """
    base = ["-c", "core.quotePath=false", "diff", "--name-only"]
    return base + ([rev_range] if rev_range else ["--cached"])


def staged_files(rev_range: str | None = None) -> list[str]:
    """这次合并要落进去的文件（相对第一父）。

    merge 时 index 已经是合并结果，`git diff --cached --name-only` 就是答案；
    手工预演（`--dry-run` 且没有进行中的 merge）时退成「工作区相对 HEAD 的改动」。

    两条 git 一律走 `git_env()`（评审 R1 §6）：`_git()` 早就剥了 `ENV_LOCATORS`，这里漏了 ——
    同一个函数里两套口径，钩子里（`GIT_DIR` 指向真实仓库）就会读出**别人仓库**的改动面，
    于是「合并门该跑哪几条车道」按另一个仓库的改动算。
    """
    cmd = ["git", *diff_argv(rev_range)]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env=git_env())
    files = [line.strip() for line in (out.stdout or "").splitlines() if line.strip()]
    if files:
        return files
    if rev_range:
        return []
    fallback = subprocess.run(["git", *diff_argv(None)[:-1], "HEAD"],
                              cwd=ROOT, capture_output=True, text=True, env=git_env())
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


class GitError(RuntimeError):
    """git 自己失败了（不是「有脏文件」那种正常情况）。退出码 2：环境问题。"""


@dataclass(frozen=True)
class RestorePlan:
    """一次「恢复生成物」的决定，纯值：备份哪些、备份到哪、要 checkout 什么。

    只由 `parse_status_z` 的结果推出来，不碰磁盘、不跑 git —— 用例因此能纯逻辑地
    钉「只碰这一组路径」「没有脏文件就不建目录」这两条。
    """

    dirty: tuple[str, ...] = ()        # 工作树与 HEAD 不同（含被删）
    staged: tuple[str, ...] = ()       # index 与 HEAD 不同（只 checkout 治不了它）
    untracked: tuple[str, ...] = ()    # 未跟踪的新报告：**不动**（可能是某次设备环唯一的证据）
    paths: tuple[str, ...] = GENERATED_PATHS
    backup_dir: Path | None = None

    @property
    def changed(self) -> bool:
        """有东西要恢复吗。未跟踪的不算：`checkout` 不覆盖它们，也就不需要恢复。"""
        return bool(self.dirty or self.staged)

    @property
    def files(self) -> tuple[str, ...]:
        """要被覆盖的那些文件，去重保序（同一份既脏又暂存时只算一次）。"""
        seen: list[str] = []
        for rel in self.dirty + self.staged:
            if rel not in seen:
                seen.append(rel)
        return tuple(seen)


@dataclass(frozen=True)
class RestoreResult:
    plan: RestorePlan
    copied: tuple[str, ...] = ()            # 备份成功的（相对路径）
    missing: tuple[str, ...] = ()           # 脏但工作树里已经没了（被删），没有内容可留
    ran: tuple[tuple[str, ...], ...] = ()   # 真跑过的 git 子命令（自证与用例读它）
    dry_run: bool = False


def parse_status_z(raw: str) -> tuple[list[str], list[str], list[str]]:
    """`git status --porcelain -z -- <paths>` 的输出 → (工作树脏, index 脏, 未跟踪)。

    `-z` 的形状是 `XY <path>\\0`：X = index 相对 HEAD，Y = 工作树相对 index。重命名/复制
    （X 为 `R`/`C`）后面还跟着一个「原路径」条目 —— 不跳过去，下一轮就会把原路径当成
    一条乱码条目（`-z` 分隔的是条目，不是行）。
    """
    dirty: list[str] = []
    staged: list[str] = []
    untracked: list[str] = []
    parts = raw.split("\0")
    index = 0
    while index < len(parts):
        entry = parts[index]
        index += 1
        if len(entry) < 4:                       # `XY <path>` 最短也是 4 个字符
            continue
        code, rel = entry[:2], entry[3:]
        if code[0] in "RC":
            index += 1                           # 跳掉「原路径」那一条
        if code == "??":
            untracked.append(rel)
            continue
        if code[0] not in " ":
            staged.append(rel)
        if code[1] not in " ":
            dirty.append(rel)
    return dirty, staged, untracked


def plan_restore(dirty: Sequence[str], staged: Sequence[str], *, untracked: Sequence[str] = (),
                 root: Path = ROOT, keep_dirty: bool = False, stamp: str | None = None,
                 paths: tuple[str, ...] = GENERATED_PATHS) -> RestorePlan:
    """把「脏了哪些」变成一个决定（纯函数）。

    备份目录只在**真会覆盖东西**且要 `--keep-dirty` 时才出现：一棵干净的树上合并，事后
    不该多出 `.tmp_dirty/reports-<stamp>/` 这种空壳（今天的 `fail/` 诊断包也是同一条口径：
    绿的一步一个目录都不建）。
    """
    dirty, staged, untracked = tuple(dirty), tuple(staged), tuple(untracked)
    backup: Path | None = None
    if keep_dirty and (dirty or staged):
        stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
        group = Path(paths[0]).name if paths else "generated"
        backup = Path(root) / DIRTY_KEEP_ROOT / ("%s-%s" % (group, stamp))
    return RestorePlan(dirty=dirty, staged=staged, untracked=untracked,
                       paths=tuple(paths), backup_dir=backup)


def _default_run(args: list[str], root: Path) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=git_env())


def _git(args: list[str], root: Path, run: GitRun | None = None) -> "subprocess.CompletedProcess[str]":
    done = (run or _default_run)(list(args), Path(root))
    if done.returncode != 0:
        raise GitError("git %s 失败（exit=%d）：%s"
                       % (" ".join(args), done.returncode,
                          ((done.stderr or "") + (done.stdout or "")).strip()))
    return done


def _backup(root: Path, plan: RestorePlan) -> tuple[list[str], list[str]]:
    """把会被覆盖的脏副本按相对路径拷到 `plan.backup_dir`（保结构，便于直接看/贴回）。"""
    copied: list[str] = []
    missing: list[str] = []
    assert plan.backup_dir is not None          # 只在 plan_restore 给了目录时才调
    for rel in plan.files:
        source = Path(root) / rel
        if not source.is_file():
            missing.append(rel)                 # 工作树里被删了：没内容可留，checkout 会拿回来
            continue
        target = plan.backup_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied.append(rel)
    return copied, missing


def restore_generated(*, root: Path = ROOT, keep_dirty: bool = False, dry_run: bool = False,
                      stamp: str | None = None, paths: tuple[str, ...] = GENERATED_PATHS,
                      run: GitRun | None = None) -> RestoreResult:
    """把生成物恢复成 `HEAD` 版本 —— **唯一落点**。

    钩子（`.githooks/pre-merge-commit`）与 `tools/jmerge.py` 都**不**自己写
    `git checkout --`；要恢复生成物就调这里（命令行入口 `--restore-generated`）。

    只对 `paths` 这一组路径做两件事，别的路径一个字节都不动：

    1. index 里也暂存了生成物 → `git reset -q -- <paths>`（实测：只 `checkout --` 时
       工作树会被「恢复」成那份**暂存版**，`git merge` 照样被挡 —— 2026-11-30 的探针）；
    2. `git checkout -- <paths>`：工作树回到 `HEAD` 版本。

    `--keep-dirty` 时先把被覆盖的脏副本拷到 `.tmp_dirty/<组>-<stamp>/`（路径由
    `print_restore` 打出来）。没有脏文件时一次写盘都不做。
    """
    raw = _git(["status", "--porcelain", "-z", "--", *paths], root, run).stdout or ""
    dirty, staged, untracked = parse_status_z(raw)
    plan = plan_restore(dirty, staged, untracked=untracked, root=root, keep_dirty=keep_dirty,
                        stamp=stamp, paths=paths)
    ran: list[tuple[str, ...]] = [("status", "--porcelain", "-z", "--", *paths)]
    if not plan.changed or dry_run:
        return RestoreResult(plan=plan, ran=tuple(ran), dry_run=dry_run)

    copied: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    if plan.backup_dir is not None:
        copied, missing = _backup(root, plan)
    if plan.staged:
        reset = ["reset", "-q", "--", *paths]
        _git(reset, root, run)
        ran.append(tuple(reset))
    checkout = ["checkout", "--", *paths]
    _git(checkout, root, run)
    ran.append(tuple(checkout))
    return RestoreResult(plan=plan, copied=tuple(copied), missing=tuple(missing),
                         ran=tuple(ran))


def print_restore(result: RestoreResult) -> None:
    """一句话说清「动了什么、脏副本在哪」（备份没人看的原因之一是路径没打出来）。"""
    plan = result.plan
    scope = "、".join(plan.paths)
    if not plan.changed:
        print("[restore] 生成物干净（%s）：不动工作树%s"
              % (scope, "（--dry-run）" if result.dry_run else ""))
        return
    if result.dry_run:
        print("[restore] --dry-run：会恢复 %d 份生成物（%s），没有写盘"
              % (len(plan.files), scope))
        for rel in plan.files[:10]:
            print("  -", rel)
        if plan.backup_dir is not None:
            print("[restore] --keep-dirty 会留一份到 %s" % plan.backup_dir)
        return
    print("[restore] 生成物脏 %d 份（%s）→ 恢复成 HEAD 版本" % (len(plan.files), scope))
    for rel in plan.files[:10]:
        print("  -", rel)
    if len(plan.files) > 10:
        print("  … 另有 %d 份" % (len(plan.files) - 10))
    if plan.backup_dir is not None:
        print("[restore] 脏副本已留：%s（%d 份）" % (plan.backup_dir, len(result.copied)))
        if result.missing:
            print("[restore] 其中 %d 份在工作树里已被删、没内容可留：%s"
                  % (len(result.missing), "、".join(result.missing[:5])))
    if plan.untracked:
        print("[restore] 另有 %d 份未跟踪的报告没动（`checkout` 不覆盖它们）" % len(plan.untracked))


def restore_cli(*, keep_dirty: bool = False, dry_run: bool = False,
                stamp: str | None = None) -> int:
    """`--restore-generated` 的壳：退出码 0 全好 / 2 git 失败（环境，不合并）。"""
    try:
        result = restore_generated(keep_dirty=keep_dirty, dry_run=dry_run, stamp=stamp)
    except GitError as exc:
        print("[restore] %s" % exc)
        return 2
    print_restore(result)
    return 0


def lane_argv(lane: str) -> list[str]:
    """跑一条车道的命令行（票 03：**显式带 seed**）。

    2026-12-05 之前这里是 `[python, gate.py, "--lane", lane]` —— 一个 seed 都不传。
    而门那一侧的缺省是 `random.SystemRandom()`，于是「合并钩子补跑的端到端那一局」
    每次都是另一局：1.0.0 期间它随机撞红两次，其中一次把合并堵死要人裁决。

    现在这里显式带上门钉的那个 seed（`gate.effective_seed()` 的唯一口径，与
    `accept_v0.DEFAULT_SEED` 同一个数）：钩子补跑的那一局与人在本地跑的那一局是同一局，
    红了照着这一行重跑就行。`docs` / `fast` 这类没有随机步的车道也照样带上 ——
    **一条规则、不分叉**；它们有没有真的用到由 `gate.json` 的 `seed_applied` 说明。
    """
    from analysis import gate as gate_mod           # noqa: PLC0415 — 只有跑门时才需要它

    seed, _source = gate_mod.effective_seed(None)
    return [sys.executable, str(GATE), "--lane", lane, "--seed", str(seed)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="合并门：按改动面选车道")
    parser.add_argument("--dry-run", action="store_true", help="只打印决定，不跑门")
    parser.add_argument("--range", dest="rev_range", default=None,
                        help="手工预演：给出 <base>..<head> 而不是读 index")
    parser.add_argument("--restore-generated", action="store_true",
                        help="只做一件事：把生成物恢复成 HEAD 版本（tools\\jmerge.py 合并前调它）")
    parser.add_argument("--keep-dirty", action="store_true",
                        help="被覆盖的脏副本留一份到 .tmp_dirty/<组>-<stamp>/ 并打印路径")
    parser.add_argument("--stamp", default=None, help="固定备份目录名（自证/复现用）")
    args = parser.parse_args(argv)

    if args.restore_generated:
        return restore_cli(keep_dirty=args.keep_dirty, dry_run=args.dry_run, stamp=args.stamp)

    files = staged_files(args.rev_range)
    lanes = pick_lanes(files)

    print(interpreter_note())
    print("[pre-merge] 改动面 %d 个文件；车道 %s" % (len(files), ",".join(lanes)))
    for name in files[:40]:
        print("  -", name)
    if len(files) > 40:
        print("  … 另有 %d 个" % (len(files) - 40))

    # 跑门之前先把生成物恢复成 `HEAD`（票 03 勾1 的字面口径：**钩子**也恢复）。
    # 钩子在 `git merge` 开始之后才被叫到，那时 git 已经放行了脏报告（拒绝发生在钩子之前），
    # 但门一跑就会把 `analysis/reports/*.json` 再写脏 —— 于是下一个 `git merge` 又被挡。
    # 入口这里统一恢复，`tools/jmerge.py`（合并那条命令）与钩子走的是同一个函数。
    if not args.dry_run:
        try:
            print_restore(restore_generated(keep_dirty=args.keep_dirty, stamp=args.stamp))
        except GitError as exc:
            print("[pre-merge] 恢复生成物失败（%s）：不跑门，先修它" % exc)
            return 2

    if args.dry_run or not files:
        if not files:
            print("[pre-merge] 没有可判的改动（干净的 index），不跑门")
        return 0

    for lane in lanes:
        argv_lane = lane_argv(lane)
        print("[pre-merge] >>> %s" % " ".join(argv_lane[1:]), flush=True)
        code = subprocess.call(argv_lane)
        if code != 0:
            print("[pre-merge] lane=%s 红了（exit=%d）：修完再合并，不要 --no-verify"
                  % (lane, code))
            return code
    print("[pre-merge] 全绿：%s" % ",".join(lanes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

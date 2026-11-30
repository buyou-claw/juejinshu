# -*- coding: utf-8 -*-
"""补丁往返：一条命令把「导出 → 撤改动 → 跑红 → 贴回」做对（`retro-2026-11-30` 票 10）。

为什么需要它
------------
要拿「改动前红 / 改动后绿」的证据，只有一条安全的手顺：**先把改动导出成补丁，再撤**。
这一批我按 `docs/agents/worktree-protocol.md` 抄了那条手顺，卡在第一个字符上：

```powershell
git diff -- x.py > .tmp\\x.patch     # PowerShell 5.1 写出来的是 UTF-16（每行 CRLF + 文件头 FF FE）
git checkout -- x.py                # 撤得很顺
git apply .tmp\\x.patch              # 读不了：git 只说 patch 坏了，不说「你的壳把编码换了」
```

三处未提交的修改只能凭上下文重贴。这条坑在 `home/AGENTS.md` 里有（第 5 条），而**仓库自己的**
陷阱表原来只到 T11 —— 从仓库出发的 agent 看不到它（现在是 `AGENTS.md` 的 T12）。
本工具把这条手顺收成两条命令，把编码与换行在**工具内部**钉死：

```
python tools\\patch_roundtrip.py export --out .tmp_x\\before.patch [--path tools\\probe_device.py ...]
git checkout -- <补丁里点名的文件>          # 只撤这些（补丁已经落地，撤的前提是它）
python -m pytest ... -q                     # 拿「改动前红」，尾行记下来
python tools\\patch_roundtrip.py apply .tmp_x\\before.patch
```

口径（三条，都在这一个文件里，别在别处再写一份）
------------------------------------------------
1. **导出走 `git diff --output=<f>`**：git 自己写文件，UTF-8 无 BOM、LF —— 不经过 shell 的重定向，
   所以 PowerShell 的默认编码（5.1 是 UTF-16，7 是 UTF-8 无 BOM）**够不着**它。顺带 `-c
   core.quotePath=false`，中文路径不会被转成 `\\346\\226\\207` 那种八进制串。
2. **`apply` 先验编码再动手**：文件头是 UTF-16 BOM（`FF FE` / `FE FF`）或前几 KB 里成片出现 `\\x00`
   → **不动工作树**，直接退 2 并给出两条修法（重新 `export`，或 `Out-File -Encoding utf8` 转一次）。
   这一条就是这次事故的机械防线：坏补丁永远到不了 `git apply`。
3. **换行按「整篇」判**：PS 写出来的补丁**每一行**都是 CRLF（连 `diff --git` / `---` / `@@` 都是），
   那种整篇去掉 `\\r` 再喂给 `git apply`（走 stdin，不改盘上的补丁文件）；只有**内容行**带 `\\r`
   的（真·CRLF 文件）原样保留 —— 那是文件自己的换行，动了就把内容改坏。

退出码（与门同口径）
--------------------
* `0` 导出成功 / 贴回成功；
* `1` 这次往返没有意义：导出时**没有改动**（补丁是空的）或 `apply` **打不上**（上下文对不上）；
* `2` 环境或用法：不是 git 仓库、没有 git、补丁不存在 / 不是 UTF-8 / 是 UTF-16、参数错。

不做的事
--------
* 不 `git stash`（`refs/stash` 属于整个仓库，多棵树并行时谁 `stash` 谁可能 `pop` 到别人那份）；
* 不 `git checkout --` 帮人撤（那是**人的**一步，撤哪些文件由导出时打印的那一行说了算）；
* 不碰 `analysis/reports/**` 这类生成物：补丁只装你点名（或工作树里）的改动。
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

sys.stdout.reconfigure(encoding="utf-8")


def _utf8_console() -> None:
    """Windows 控制台默认代码页 936：把 UTF-8 字节直接打出去会整屏乱码（T1 的另一半）。"""
    if os.name != "nt":
        return
    try:
        if not sys.stdout.isatty():
            return
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
    except Exception:            # 没有控制台（pythonw）或 API 不可用都不该影响启动
        pass


_utf8_console()

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0"

EXIT_OK = 0
#: 这次往返没有意义：导出时没有改动，或补丁打不上
EXIT_BAD_PATCH = 1
#: 环境或用法：不是 git 仓库、没有 git、补丁不存在 / 不是 UTF-8 / 是 UTF-16、参数错
EXIT_ENV = 2

#: 缺省补丁落点（`.gitignore` 的 `.tmp*` 覆盖）
DEFAULT_DIR = ".tmp_x"

#: 「哪条文件改动」的三种写法之一：`diff --git a/x b/y`（带引号的空格路径也认）
_DIFF_GIT_RE = re.compile(r'^diff --git "?a/(.*?)"? "?b/(.*?)"?$')

#: UTF-16 的两条 BOM
_UTF16_BOMS = ((b"\xff\xfe", "UTF-16LE"), (b"\xfe\xff", "UTF-16BE"))
#: UTF-8 的 BOM。**会真的遇上**：PowerShell 5.1 的 `Out-File -Encoding utf8` 带它（PS 7 的 `utf8` 不带），
#: 而 `git apply` 不会替人剥 BOM —— 第一行变成 `\ufeffdiff --git …` 就报「unrecognized input」。
#: 补丁里 BOM 没有任何意义，所以这里当「换行/编码口径」的一部分顺手剥掉（并说一声）。
UTF8_BOM = b"\xef\xbb\xbf"
#: 判定「像 UTF-16」的抽样长度（BOM 之外的第二条证据：ASCII 文本里不该成片出现 0x00）
SAMPLE = 4096
#: 抽样里 0x00 占到这么大比例就当 UTF-16（正常 UTF-8 文本里 0x00 基本不会出现）
NUL_RATIO = 0.10

USAGE = ("python tools\\patch_roundtrip.py export --out <补丁> [--path <文件> ...] [--repo <目录>]"
         " | apply <补丁> [--check-only] [--repo <目录>]")

HELP = """\
补丁往返：导出补丁（UTF-8/LF）与贴回（先验编码，再 git apply）

用法
  %s

子命令
  export --out <补丁>      用 `git diff --output=<补丁>` 导出（不经过 shell 重定向，所以永远是 UTF-8）
         --path <文件>     只导出这几条路径（可重复；缺省 = 工作树里的全部改动）
  apply  <补丁>            贴回：先挡 UTF-16 / 非 UTF-8，再 `git apply --check`，通过了才真打
         --check-only      只做检查，不动工作树

通用
  --repo <目录>            在哪个仓库里跑（缺省 = 本仓库根 %s）
  --version / --help

为什么不用 `git diff > 补丁`
  PowerShell 5.1 的 `>` / `Out-File` 默认写 UTF-16（每行 CRLF + 文件头 FF FE），`git apply` 读不了。
  要么用本工具（内部走 `git diff --output`），要么 `git diff --output=<补丁>`，要么
  `Out-File -Encoding utf8`（三选一，别用裸 `>`）。PS 5.1 的 `-Encoding utf8` 会带 BOM，
  `apply` 时顺手剥掉，所以这两条修法都真能贴回。撤改动只用补丁往返，别用 `git checkout --` 裸撤。

退出码
  0 导出 / 贴回成功 · 1 没有改动可导出、或补丁打不上 · 2 环境或用法（不是 git 仓库、补丁是 UTF-16 …）
""" % (USAGE, ROOT)


# --------------------------------------------------------------------- 异常

class PatchError(RuntimeError):
    """本工具的基类异常。"""


class UsageError(PatchError):
    """命令行用法不对（退 2）。"""


class EnvProblem(PatchError):
    """环境不合格：没有 git、不是仓库、补丁的编码不能用（退 2）。"""


class BadPatch(PatchError):
    """这次往返没有意义：没有改动可导出，或补丁打不上（退 1）。"""


# --------------------------------------------------------------------- 输出

def say(*parts: object) -> None:
    print(*parts, flush=True)


def rule(title: str = "", size: int = 68) -> None:
    if not title:
        say("-" * size)
        return
    head = "- %s " % title
    say(head + "-" * max(0, size - len(head)))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------- 编码口径

def looks_utf16(data: bytes) -> str | None:
    """这堆字节像不像 UTF-16？像就返回一句人话（**为什么像**），不像返回 `None`。

    两条证据，任何一条成立就算：
    * 文件头是 `FF FE` / `FE FF`（BOM）—— PowerShell 5.1 的 `>` 与 `Out-File` 默认就是这一种；
    * 前 `SAMPLE` 字节里 `0x00` 占到 `NUL_RATIO` 以上（UTF-16 的 ASCII 文本每隔一个字节就是 0，
      而正常 UTF-8 补丁里几乎没有 `0x00`）。第二条是给「无 BOM 的 UTF-16」留的兜底。
    """
    if not data:
        return None
    for bom, name in _UTF16_BOMS:
        if data.startswith(bom):
            return "文件头是 %s BOM（%s）" % (name, bom.hex(" ").upper())
    head = data[:SAMPLE]
    zeros = head.count(0)
    if head and zeros / float(len(head)) >= NUL_RATIO:
        return "前 %d 字节里有 %d 个 0x00（%.0f%%）：UTF-16 没有 BOM 的形态" % (
            len(head), zeros, 100.0 * zeros / len(head))
    return None


def decode_patch(data: bytes) -> str:
    """补丁 → 文本。**挡在 UTF-16 之前**：那一种不是「解码失败」，是「导出方式错了」。

    修法写在异常里（重新 `export` / `Out-File -Encoding utf8`）：只说「不是 UTF-8」，
    人会去改文件；说明是壳干的，人才会去改命令。
    """
    reason = looks_utf16(data)
    if reason is not None:
        raise EnvProblem(
            "补丁不是 UTF-8：%s。这是 PowerShell 的 `>` / `Out-File` 干的（PS 5.1 默认 UTF-16）。"
            "修法二选一：① 用 `python tools\\patch_roundtrip.py export --out <补丁>` 重新导出"
            "（内部走 `git diff --output`）；② 把现有补丁转一次："
            "`Get-Content -Raw <补丁> | Out-File -Encoding utf8 <新补丁>`（本工具不替你动原文件）" % reason)
    try:
        # `utf-8-sig`：带 BOM 的那种也认（PS 5.1 的 `Out-File -Encoding utf8` 就带），
        # 解出来的文本不带 `\ufeff` —— 统计与报错里不要那个看不见的字符。
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EnvProblem("补丁不是 UTF-8（%s，第 %d 字节）。导出要么 `git diff --output=<补丁>`，"
                         "要么 `Out-File -Encoding utf8`" % (exc.reason, exc.start)) from None


def normalise_patch(data: bytes) -> tuple[bytes, str]:
    """编码/换行的口径：剥 UTF-8 BOM、整篇 CRLF 拉回 LF。返回 (bytes, 说明)。

    ① **UTF-8 BOM 剥掉**：PS 5.1 的 `Out-File -Encoding utf8` 写的是「UTF-8 + BOM」，而
    `git apply` 不剥 BOM（第一行变成 `\\ufeffdiff --git …` 就报 unrecognized input）。补丁里 BOM
    没有语义，剥掉最安全 —— 这样「重新 export」与「Out-File 转一次」两条修法都真的能贴回。
    ② **整篇 CRLF → LF**：PS 写出来的那一份，连 `diff --git` / `---` / `@@` 这些**信封行**都以
    CRLF 结尾；而真·CRLF 文件的补丁里，信封行仍是 LF、只有内容行带 `\\r`。前者去掉 `\\r` 才是 git
    想要的，后者动了就把文件内容改坏 —— 一条判据分开这两种，比「统一换行」安全。
    """
    notes: list[str] = []
    if data.startswith(UTF8_BOM):
        data = data[len(UTF8_BOM):]
        notes.append("去掉 UTF-8 BOM（PowerShell 5.1 的 `Out-File -Encoding utf8` 加的）")
    if b"\r\n" not in data:
        notes.append("换行 LF（原样）")
        return data, "；".join(notes)
    lines = data.split(b"\n")
    ends_with_cr = [line.endswith(b"\r") for line in lines[:-1]]
    if ends_with_cr and all(ends_with_cr):
        notes.append("换行整篇 CRLF → LF（PowerShell 写的那种）")
        return data.replace(b"\r\n", b"\n"), "；".join(notes)
    notes.append("换行混合（内容行带 CR），原样交给 git")
    return data, "；".join(notes)


# --------------------------------------------------------------------- 补丁内容

def touched_paths(text: str) -> list[str]:
    """补丁里点名的文件（按出现顺序，去重）。

    认三种写法：`+++ b/<路径>`（改动/新增）、`--- a/<路径>`（删除时 `+++` 是 `/dev/null`）、
    以及 `diff --git a/x b/y`（兜底，覆盖只改模式的那种）。带空格的路径 git 会加引号
    （`"a/中 文.md"`），引号先剥掉再砍 `a/` / `b/` 前缀。
    """
    found: list[str] = []

    def add(raw: str) -> None:
        path = raw.strip()
        if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
            path = path[1:-1].strip()
        if path.startswith(("a/", "b/")):
            path = path[2:]
        path = path.rstrip("\t").strip()
        if not path or path == "/dev/null":
            return
        if path not in found:
            found.append(path)

    for line in (text or "").splitlines():
        if line.startswith("+++ "):
            add(line[4:])
        elif line.startswith("--- "):
            add(line[4:])
        elif line.startswith("diff --git "):
            hit = _DIFF_GIT_RE.match(line)
            if hit:
                add(hit.group(2))
    return found


def patch_stats(text: str) -> dict[str, int]:
    """补丁的规模：文件数 / 加了几行 / 删了几行（`+++` / `---` 那两行不算内容）。"""
    files = touched_paths(text)
    added = removed = 0
    for line in (text or "").splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return {"files": len(files), "added": added, "removed": removed}


# --------------------------------------------------------------------- git

@dataclass
class Options:
    """一条命令的全部输入。"""

    command: str = ""
    out: str | None = None
    patch: str | None = None
    paths: list[str] = field(default_factory=list)
    repo: str | None = None
    check_only: bool = False
    help: bool = False
    version: bool = False


def parse_args(argv: Sequence[str] | None = None) -> Options:
    """手写解析（子命令 + 少量开关）。`--help` / `--version` 不需要子命令。"""
    tokens = list(sys.argv[1:] if argv is None else argv)
    opts = Options()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in ("-h", "--help"):
            opts.help = True
        elif token == "--version":
            opts.version = True
        elif token in ("--repo", "--out", "--path", "--patch"):
            index += 1
            if index >= len(tokens):
                raise UsageError("`%s` 后面要跟一个值（%s）" % (token, USAGE))
            value = tokens[index]
            if token == "--repo":
                opts.repo = value
            elif token == "--out":
                opts.out = value
            elif token == "--patch":
                opts.patch = value
            else:
                opts.paths.append(value)
        elif token == "--check-only":
            opts.check_only = True
        elif token in ("export", "apply") and not opts.command:
            opts.command = token
        elif token.startswith("-"):
            raise UsageError("不认识的参数 %r（%s）" % (token, USAGE))
        elif opts.command == "apply" and opts.patch is None:
            opts.patch = token                      # `apply <补丁>` 的位置写法
        else:
            raise UsageError("多出来一个参数 %r（%s）" % (token, USAGE))
        index += 1
    if opts.help or opts.version:
        return opts
    if opts.command == "export" and not opts.out:
        raise UsageError("export 要 `--out <补丁>`（%s）" % USAGE)
    if opts.command == "apply" and not opts.patch:
        raise UsageError("apply 要一个补丁路径（%s）" % USAGE)
    if not opts.command:
        raise UsageError("要给子命令 export 或 apply（%s）" % USAGE)
    return opts


def repo_root(raw: str | None) -> Path:
    """在哪个仓库里干活：`--repo` → 本仓库根。必须是 git 仓库（不在仓库里退 2，别在别处猜）。"""
    where = Path(raw).expanduser() if raw else ROOT
    if not where.is_absolute():
        where = (ROOT / where).resolve()
    if not where.is_dir():
        raise EnvProblem("`--repo` 指到 %s，但那个目录不存在" % where)
    done = run_git(["rev-parse", "--show-toplevel"], cwd=where)
    if done.returncode != 0:
        raise EnvProblem(
            "%s 不是 git 仓库（`git rev-parse --show-toplevel` 退 %d）：补丁往返要一个仓库；"
            "用 `--repo <目录>` 指到仓库里" % (where, done.returncode))
    return where


def run_git(args: Sequence[str], *, cwd: Path, stdin: bytes | None = None,
            check: bool = False) -> subprocess.CompletedProcess:
    """跑一条 git。**带超时**（`adr/0016` 的口径：调用一律带超时），失败给出 stderr 原文。

    跑之前先把 `GIT_DIR` / `GIT_WORK_TREE` / `GIT_INDEX_FILE` 这一族从环境里摘掉：本工具会被
    **git 钩子**调用（`pre-commit` 跑门，门跑测试，测试跑这里），而钩子的环境里带着调用者仓库的
    那几个变量。不摘的话，`--repo <别的目录>` 会被它们钉回调用者的仓库 —— 实测表现是
    `git apply` 报 `error: tools/probe_device.py: No such file or directory`（在临时仓库里读的却是
    本仓库的索引）。「在哪儿跑」只由 `--repo` / `cwd` 决定，不许被继承来的环境偷偷改掉。
    """
    command = ["git"] + list(args)
    try:
        done = subprocess.run(command, cwd=str(cwd), input=stdin, env=_git_env(),
                              capture_output=True, timeout=120)
    except FileNotFoundError:
        raise EnvProblem("找不到 git：把它加进 PATH（本工具不替你找 git 的安装位置）") from None
    except subprocess.TimeoutExpired:
        raise EnvProblem("git %s 超过 120 s 没回：仓库被别的进程锁着？"
                         % " ".join(args)) from None
    if check and done.returncode != 0:
        raise EnvProblem("git %s 失败（%d）：%s"
                         % (" ".join(args), done.returncode,
                            (done.stderr or done.stdout).decode("utf-8", "replace").strip()))
    return done


#: 会被 git 传给钩子、并且能把「在哪个仓库里干活」偷偷换掉的那一族环境变量。
#: **只摘这一族**：`GIT_CONFIG_GLOBAL` / `GIT_CONFIG_NOSYSTEM` 是配置，测试与 CI 都靠它做隔离。
_REPO_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_PREFIX",
             "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES")


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in _REPO_ENV:
        env.pop(name, None)
    return env


def _text(done: subprocess.CompletedProcess) -> str:
    return (done.stderr or done.stdout).decode("utf-8", "replace").strip()


# --------------------------------------------------------------------- export

def default_patch(*, stamp: str | None = None) -> Path:
    """缺省补丁落点：`<仓库>\\.tmp_x\\<时间戳>.patch`（`.tmp*` 被 `.gitignore` 覆盖）。"""
    import time

    name = stamp or time.strftime("%Y%m%d-%H%M%S")
    return ROOT / DEFAULT_DIR / ("%s.patch" % name)


def _encoding_note(data: bytes, newline_mode: str) -> str:
    """「编码 + 换行」那一行说的必须是**盘上那份**的实情，不是我们希望的实情。"""
    bom = "，带 UTF-8 BOM（apply 前剥掉）" if data.startswith(UTF8_BOM) else ""
    return "UTF-8%s；%s" % (bom, newline_mode)


def cmd_export(opts: Options) -> int:
    """`git diff --output=<补丁>`（不经过 shell 重定向）→ 验编码 / 换行 → 报规模与下一步。"""
    where = repo_root(opts.repo)
    out = Path(opts.out).expanduser()
    if not out.is_absolute():
        out = (where / out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    args = ["-c", "core.quotePath=false", "diff", "--no-color",
            "--output=%s" % out, "--"] + list(opts.paths)
    done = run_git(args, cwd=where)
    if done.returncode != 0:
        raise EnvProblem("导出失败（git diff 退 %d）：%s" % (done.returncode, _text(done)))
    data = out.read_bytes() if out.is_file() else b""
    if not data:
        out.unlink(missing_ok=True)                 # 空的补丁只会误导下一个人
        raise BadPatch("这次没有可导出的改动（工作树与索引一致%s）：补丁没写，什么都不用撤"
                       % ("，路径 %s" % " ".join(opts.paths) if opts.paths else ""))
    text = decode_patch(data)                       # UTF-16 / 非 UTF-8 在这里就挡住（退 2）
    normalised, newline_mode = normalise_patch(data)
    stats = patch_stats(text)
    files = touched_paths(text)
    rule("导出补丁")
    say("补丁    %s（%s B）" % (out, f"{len(data):,}"))
    say("编码    %s" % _encoding_note(data, newline_mode))
    say("内容    %d 个文件，+%d / -%d 行；sha256 %s"
        % (stats["files"], stats["added"], stats["removed"], sha256_hex(data)[:16]))
    say("相对    %s" % _rel(out, where))
    for path in files:
        say("        %s" % path)
    if normalised != data:
        say("注意    盘上的补丁是整篇 CRLF 的（谁用 `Out-File` 写过了）：apply 时会按 LF 喂给 git，"
            "文件本身没被改")
    rule("下一步（撤改动之前，先确认补丁在这里）")
    if files:
        say("  撤改动  git checkout -- %s" % " ".join(files))
    else:
        say("  撤改动  git checkout -- <上面那些文件>")
    say("  跑红    python -m pytest <那条用例> -q     # 尾行记下来")
    say("  贴回    python tools\\patch_roundtrip.py apply \"%s\"" % out)
    say("  （别用 `git checkout --` 裸撤：补丁先落地，撤才有退路 —— AGENTS.md T12）")
    return EXIT_OK


def _rel(path: Path, where: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(where).resolve()))
    except (ValueError, OSError):
        return str(path)


# --------------------------------------------------------------------- apply

def cmd_apply(opts: Options) -> int:
    """读补丁 → 挡编码 → `git apply --check -` → `git apply -`（走 stdin，不改盘上的补丁）。"""
    where = repo_root(opts.repo)
    patch = Path(str(opts.patch)).expanduser()
    if not patch.is_absolute():
        patch = (ROOT / patch).resolve()
    if not patch.is_file():
        raise EnvProblem("补丁不存在：%s" % patch)
    data = patch.read_bytes()
    if not data:
        raise BadPatch("补丁是空文件：%s（导出时大概一条改动都没有）" % patch)
    text = decode_patch(data)                       # UTF-16 → 退 2，工作树一个字节都不动
    payload, newline_mode = normalise_patch(data)
    stats = patch_stats(text)
    files = touched_paths(text)
    rule("贴回补丁")
    say("补丁    %s（%s B）" % (patch, f"{len(data):,}"))
    say("编码    %s" % _encoding_note(data, newline_mode))
    say("内容    %d 个文件，+%d / -%d 行；sha256 %s"
        % (stats["files"], stats["added"], stats["removed"], sha256_hex(data)[:16]))
    if not files:
        raise BadPatch("补丁里一条文件路径都没有（`+++ b/…` 全缺）：这不是 git 的 diff 输出")
    args = ["apply"]
    check = run_git(args + ["--check", "-"], cwd=where, stdin=payload)
    if check.returncode != 0:
        raise BadPatch("补丁打不上（git apply --check 退 %d）：%s\n"
                       "  常见原因：工作树里那些文件已经被改回去了 / 换行了 / 补丁是针对别的提交导出的。"
                       "先 `git status --porcelain` 看那几行，再决定是撤干净重贴还是重新导出"
                       % (check.returncode, _text(check)))
    say("检查    git apply --check 通过")
    if opts.check_only:
        say("结论    --check-only：只检查，工作树没动")
        return EXIT_OK
    done = run_git(args + ["-"], cwd=where, stdin=payload)
    if done.returncode != 0:
        raise BadPatch("补丁打到一半不动了（git apply 退 %d）：%s\n  用 `git status --porcelain` 看"
                       " 已经贴回去哪几个文件" % (done.returncode, _text(done)))
    say("贴回    %d 个文件" % len(files))
    for path in files:
        say("        %s" % path)
    rule("下一步")
    say("  看回来的是不是你要的那几行：git status --porcelain %s" % " ".join(files))
    say("  再跑一次那条用例，这次应该是绿的（红尾行与绿尾行都要留在证据里）")
    return EXIT_OK


# --------------------------------------------------------------------- 入口

def main(argv: Sequence[str] | None = None) -> int:
    try:
        opts = parse_args(argv)
    except UsageError as exc:
        say("[用法] " + str(exc))
        return EXIT_ENV
    if opts.help:
        print(HELP, end="", flush=True)
        return EXIT_OK
    if opts.version:
        say("patch_roundtrip.py %s" % VERSION)
        return EXIT_OK
    runner = cmd_export if opts.command == "export" else cmd_apply
    try:
        return runner(opts)
    except UsageError as exc:
        say("[用法] " + str(exc))
        return EXIT_ENV
    except EnvProblem as exc:
        say("[环境] " + str(exc))
        return EXIT_ENV
    except BadPatch as exc:
        say("[没成] " + str(exc))
        return EXIT_BAD_PATCH
    except PatchError as exc:
        say("[没成] " + str(exc))
        return EXIT_BAD_PATCH


if __name__ == "__main__":
    raise SystemExit(main())

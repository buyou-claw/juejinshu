"""钩子按暂存路径决定跑哪条车道（`retro-2026-12-05` 票 08）。

为什么有这个文件：分类原来是 `.githooks/pre-commit` 里的两句 `grep`。`git diff --cached
--name-only` 默认 `core.quotePath=true`，非 ASCII 路径会被**加引号并转成八进制**：

    "docs/05-\\346\\265\\213\\350\\257\\225\\346\\241\\206\\346\\236\\266.md"

而行首锚点判据 `^(docs/|…)` **永远匹配不上以 `"` 开头的行** —— 于是「只改了一个字的文档」
也走 `docs,fast` 支：2,038 条、200 s 上下。这一批 8 张票的提交没有一次落到 `docs` 支，
退档线 90 s 因此从来没被真正检验过。慢钩子的下场是 `--no-verify` 常态化，这条就是燃料。

改成这样：钩子用 `git diff --cached --name-only -z` 把路径**按 NUL 分隔**喂进来（`-z` 下
git 不做任何转义），分类落在本模块的纯函数里，每条规则都能在
`analysis/tests/test_hook_gate.py` 里被改坏、被看见。

退出码（钩子直接用）：
- `--mode forbidden`：0 = 暂存区没有 `.tmp/` / `cache/`；1 = 有，名单打到 stderr。
- `--mode needs-fast`：0 = 要跑 `--lane docs,fast`；1 = 只跑 `--lane docs`。
- 2 = 读进来的路径是**带引号的转义形态**（有人把 `-z` 去掉了吧），或用法错。宁可当场炸，
  也不要静默跑错车道：静默的代价是每次提交白等 200 s。

单独跑（排查用）：

    git diff --cached --name-only -z | python analysis/hook_gate.py --mode needs-fast; echo $?
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable, Sequence

VERSION = "1.0"

#: 控制台是 GBK（AGENTS T1）：不重设的话，中文名单打到钩子 stderr 上会按 cp936 编一遍，
#: 人看到的是乱码，而 `git commit` 的报错里那一行正是「哪个文件不该进库」。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")            # type: ignore[union-attr]
    except Exception:                                    # noqa: BLE001 - 非 TTY / 已包装就跳过
        pass

#: 只算文档的目录（照 `.githooks/pre-commit` 原判据一字不差地搬过来）。
DOC_PREFIXES = ("docs/", ".scratch/", ".audit/", "skills/")
#: `tools/**` 里只有 `.md` 算文档 —— `tools/exp.py` 是代码。
TOOLS_PREFIX = "tools/"
#: 顶层 `.md`（`README.md` / `AGENTS.md` / `GLOSSARY.md` 都在这一档）。
TOP_LEVEL_MD_SUFFIX = ".md"
#: 这两棵树不进库（AGENTS T4）；进了暂存区就是错的，与车道无关。
FORBIDDEN_PREFIXES = (".tmp/", "cache/")


class QuotedPath(ValueError):
    """读到了被 git 转义加引号的路径 —— 说明喂进来的是 `--name-only` 而不是 `--name-only -z`。"""


def parse_paths(raw: bytes) -> list[str]:
    """`git diff --cached --name-only -z` 的原始字节 → 路径列表。

    `-z` 的形状是 `path\\0path\\0`（末尾可能多一个空记录）。带引号的路径不在这里「猜」着
    解回原样：那是把 bug 藏起来。看到引号就抛 `QuotedPath`，让人去修调用方。
    """
    text = raw.decode("utf-8", errors="surrogateescape")
    paths = [part for part in text.split("\0") if part]
    for path in paths:
        if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
            raise QuotedPath(
                "暂存路径是带引号的转义形态（%s）：git 的 core.quotePath 把它编码了，"
                "行首判据会全部落空。用 `git diff --cached --name-only -z` 喂进来。" % path[:80])
    return paths


def is_doc(path: str) -> bool:
    """这条路径只改文档/票据？判据与 `.githooks/pre-commit` 原来的正则等价。"""
    if path.startswith(DOC_PREFIXES):
        return True
    if path.startswith(TOOLS_PREFIX):
        return path.endswith(TOP_LEVEL_MD_SUFFIX)
    # 顶层（路径里没有分隔符）的 `.md`
    return "/" not in path and path.endswith(TOP_LEVEL_MD_SUFFIX)


def needs_fast(paths: Iterable[str]) -> bool:
    """有没有一条路径是「文档以外」的？有就得多跑 `fast`。空暂存区不算。"""
    return any(not is_doc(path) for path in paths)


def forbidden(paths: Iterable[str]) -> list[str]:
    """暂存区里 `.tmp/` 与 `cache/` 的路径（AGENTS T4：它们不进库）。"""
    return [path for path in paths if path.startswith(FORBIDDEN_PREFIXES)]


def _read_stdin() -> bytes:
    return sys.stdin.buffer.read()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="按暂存路径回答：钩子该跑哪条车道（票 08）",
        epilog="路径从 stdin 读，NUL 分隔：`git diff --cached --name-only -z | hook_gate.py --mode …`")
    parser.add_argument("--mode", choices=("forbidden", "needs-fast"), required=True)
    parser.add_argument("--version", action="version", version="hook_gate.py " + VERSION)
    args = parser.parse_args(argv)

    try:
        paths = parse_paths(_read_stdin())
    except QuotedPath as exc:
        sys.stderr.write("[hook_gate] %s\n" % exc)
        return 2

    if args.mode == "forbidden":
        hits = forbidden(paths)
        if not hits:
            return 0
        sys.stderr.write("[pre-commit] .tmp/ 与 cache/ 不进库（AGENTS T4）："
                         "`git rm --cached <文件>`\n")
        for path in hits:
            sys.stderr.write("  %s\n" % path)
        return 1

    return 0 if needs_fast(paths) else 1


if __name__ == "__main__":
    sys.exit(main())

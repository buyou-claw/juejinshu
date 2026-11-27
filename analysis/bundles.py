"""失败诊断包的目录规则（`docs/05` §6）。gate 与 conftest 共用这一份，不各写一套。

```
analysis/reports/fail/<lane>-<YYYYmmdd-HHMMSS>/     ← gate 每跑一个 pytest 步定一个
    NN-<nodeid-slug>/                               ← conftest 每次失败建一个
        snapshot.json / state.sent /
        kernel.log.tail / shot-<name>.png           ← uiapp.diagnostics 落
        step.txt                                    ← conftest 落（控件 / 期望 / 实际 / 耗时）
        pytest.txt                                  ← gate 把该步输出尾落进来
```

两边的约定只有这一份实现：`gate.py` 靠 `slug()` 反查 conftest 建的目录，conftest 靠
`case_dir()` 命名。谁改规则都只改这里，另一边自动跟上。
"""
from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path

#: 滚动保留几份（按目录名排序，删旧的）
KEEP_DEFAULT = 5
_SLUG_MAX = 60


def root(repo_root: str | Path) -> Path:
    return Path(repo_root) / "analysis" / "reports" / "fail"


def stamp(when: datetime | None = None) -> str:
    return (when or datetime.now().astimezone()).strftime("%Y%m%d-%H%M%S")


def run_dir(repo_root: str | Path, lane: str, when: datetime | None = None) -> Path:
    """`<lane>-<YYYYmmdd-HHMMSS>`：一个 pytest 步一份，步里所有失败共用。"""
    return root(repo_root) / ("%s-%s" % (lane, stamp(when)))


def slug(nodeid: str) -> str:
    """`analysis/tests/test_x.py::test_y[k=1]` → `test-x-py-test-y-k-1`。

    只留 `[a-z0-9-]`：路径分隔符、`::`、方括号都压成 `-`，长度封顶 60。
    Windows 上还要避开保留名与超长路径，所以宁可压短。
    """
    text = nodeid.replace("::", " ").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return cleaned[:_SLUG_MAX].strip("-") or "case"


def case_dir(run: str | Path, index: int, nodeid: str) -> Path:
    return Path(run) / ("%02d-%s" % (index, slug(nodeid)))


def find_case(run: str | Path, nodeid: str) -> Path | None:
    """在 `run` 下按 slug 找 conftest 建的那个目录（编号由 conftest 定，gate 不猜）。"""
    matches = sorted(p for p in Path(run).glob("*-%s" % slug(nodeid)) if p.is_dir())
    return matches[0] if matches else None


def prune(repo_root: str | Path, keep: int = KEEP_DEFAULT) -> list[Path]:
    """按**写入时间**留最近 `keep` 份，返回删掉的那些。`keep <= 0` 一份不删（`--keep`）。

    为什么按 mtime 而不是目录名：车道名在前缀里（`soak[1]-…` 的 `s` 排在 `ui-…` 的 `u`
    前面），按名排序会把刚写的 soak 包立刻当成最旧的删掉 —— 2026-11-22 的 soak 三次
    失败一个包都没留下，就是这么没的。目录名里的时间戳仍是给人看的顺序。
    """
    if keep <= 0:
        return []
    base = root(repo_root)
    if not base.is_dir():
        return []
    dirs = sorted((path for path in base.iterdir() if path.is_dir()),
                  key=lambda path: (path.stat().st_mtime, path.name))
    victims = dirs[:-keep] if len(dirs) > keep else []
    for path in victims:
        shutil.rmtree(path, ignore_errors=True)
    return victims

"""`analysis/hook_gate.py` 的判据：钩子按暂存路径决定跑哪条车道。

为什么单独有这个文件（`retro-2026-12-05` 票 08）：分类原来是 `.githooks/pre-commit` 里的两句
`grep`，而行首锚点在 `core.quotePath=true` 下**永远匹配不上**中文名路径 ——

    "docs/05-\\346\\265\\213\\350\\257\\225\\346\\241\\206\\346\\236\\266.md"

于是「只改了一个字的文档」也走 `docs,fast` 支：2,038 条、200 s 上下。这一批 8 张票的提交
没有一次落到 `docs` 支，退档线 90 s 因此从来没被真正检验过。分类搬进纯函数之后，
每一条规则都能在这里被改坏、被看见。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from analysis import hook_gate                                        # noqa: E402

#: 真跑钩子那一套（`RECORDER` / `_sh` / `SH`）住在 `test_gate_doctor.py`：同一目录，
#: pytest 已把 `analysis/tests` 放进 `sys.path`（`conftest.py` 的注释）。**不在这里抄第二份** ——
#: 抄了就会各自漂移，而它维护的是两件容易错的事：剥 `GIT_*` / `JJS_*`、给 PATH 补 sh 自己的目录。
from test_gate_doctor import _sh                                      # noqa: E402

#: 纯逻辑：判路径、不碰内核、不碰浏览器。归 `domain` 层（`docs/05` §4）。
pytestmark = pytest.mark.domain

HOOK = ROOT / ".githooks" / "pre-commit"


# --------------------------------------------------------------------------- 快支 / fast 支

@pytest.mark.parametrize("path", [
    "docs/05-测试框架.md",           # 中文名文档：这就是那个坑
    "docs/01-功能对照表.md",
    "docs/12-发布检查单.md",
    ".scratch/retro-2026-12-05/spec.md",
    ".scratch/retro-2026-12-05/票据.md",
    ".audit/batch.tsv",
    "skills/foo/SKILL.md",
    "tools/exp.md",                  # tools 下只认 .md
    "README.md",                     # 顶层 .md
    "AGENTS.md",
    "GLOSSARY.md",
])
def test_doc_only_paths_stay_on_the_docs_lane(path: str) -> None:
    assert hook_gate.needs_fast([path]) is False, (
        "%s 只该跑 `--lane docs`：它是文档/票据，跑 fast 就是白等 200 s" % path)


@pytest.mark.parametrize("path", [
    "juejinshu/kernel/api.py",
    "juejinshu/ui/app.js",
    "analysis/gate.py",
    "analysis/tests/test_hook_gate.py",
    "tools/exp.py",                  # .py 不是 .md，仍要 fast
    ".githooks/pre-commit",
    "pytest.ini",
])
def test_code_paths_need_the_fast_lane(path: str) -> None:
    assert hook_gate.needs_fast([path]) is True


def test_one_code_file_among_docs_still_needs_fast() -> None:
    """只要有一只非文档文件，就得跑 fast —— 不能因为文档多就放行。"""
    assert hook_gate.needs_fast(["docs/05-测试框架.md", "analysis/gate.py"]) is True


def test_empty_staging_is_cheap() -> None:
    assert hook_gate.needs_fast([]) is False


# --------------------------------------------------------------------------- 禁入路径

@pytest.mark.parametrize("path", [".tmp/patch.diff", "cache/pool.json"])
def test_tmp_and_cache_are_forbidden(path: str) -> None:
    assert hook_gate.forbidden([path]) == [path]


def test_dot_tmp_sibling_is_not_the_tmp_tree() -> None:
    """`.tmp_x/` 不是 `.tmp/`：旧判据 `\\.tmp/.*` 也不认它，别把它一起挡了。"""
    assert hook_gate.forbidden([".tmp_x/a.py"]) == []


def test_forbidden_reports_every_hit_not_just_the_first() -> None:
    hit = hook_gate.forbidden(["docs/05-测试框架.md", ".tmp/a.txt", "cache/b.json"])
    assert hit == [".tmp/a.txt", "cache/b.json"]


def test_forbidden_only_matches_the_front_of_the_path() -> None:
    """`docs/.tmp/x` 不是暂存区里的 `.tmp/` 树；旧的 `grep -qxE` 也不认它。"""
    assert hook_gate.forbidden(["docs/.tmp/x.md", "juejinshu/cache/y.py"]) == []


# --------------------------------------------------------------------------- 读入形状

def test_paths_are_read_nul_separated_and_decoded_as_utf8() -> None:
    raw = "docs/05-测试框架.md".encode("utf-8") + b"\0" + b"juejinshu/kernel/api.py\0"
    assert hook_gate.parse_paths(raw) == ["docs/05-测试框架.md", "juejinshu/kernel/api.py"]


def test_parse_paths_ignores_the_trailing_empty_record() -> None:
    assert hook_gate.parse_paths(b"a.py\0\0") == ["a.py"]


def test_quoted_path_raises_instead_of_silently_misclassifying() -> None:
    """退回 `--name-only`（引号回来）时不许静默降级成「文档」或「代码」，要当场炸。"""
    quoted = b'"docs/05-\\346\\265\\213\\350\\257\\225\\346\\241\\206\\346\\236\\266.md"\0'
    with pytest.raises(hook_gate.QuotedPath):
        hook_gate.parse_paths(quoted)


# --------------------------------------------------------------------------- CLI

def _run_cli(mode: str, paths: list[str], cwd: Path | None = None):
    raw = "".join(p + "\0" for p in paths).encode("utf-8")
    return subprocess.run([sys.executable, str(ROOT / "analysis" / "hook_gate.py"), "--mode", mode],
                          input=raw, capture_output=True, cwd=str(cwd or ROOT))


def test_cli_needs_fast_exit_codes_drive_the_hook_branch() -> None:
    assert _run_cli("needs-fast", ["docs/05-测试框架.md"]).returncode == 1   # 只跑 docs
    assert _run_cli("needs-fast", ["analysis/gate.py"]).returncode == 0     # 跑 docs,fast


def test_cli_forbidden_names_the_files_on_stderr() -> None:
    done = _run_cli("forbidden", ["docs/05-测试框架.md", ".tmp/a.txt"])
    assert done.returncode == 1
    assert ".tmp/a.txt" in done.stderr.decode("utf-8")


def test_cli_forbidden_passes_when_clean() -> None:
    assert _run_cli("forbidden", ["docs/05-测试框架.md"]).returncode == 0


# --------------------------------------------------------------------------- 钩子本身
#
# 下面两条断的是**钩子的 shell 文本**，这是**故意的**（`docs/agents/review-checklist.md` §6
# 允许结构层留这一类用例：只查「这段文本在不在、有没有退回某种写法」，不查行为）：
# 它们防的是「把分类退回 `git diff --cached --name-only` + `grep` 行首锚点」这种**删掉代码**
# 的退步 —— 一旦退回，`core.quotePath` 的转义会让中文名文档重新走进 `fast` 支，而**行为层的
# 用例抓不到它**（`hook_gate.py` 自己的单测仍会全绿：纯函数没变，是调用方变了）。
# 所以这两条不是「漏写行为用例」的替代品，是行为用例之外的另一格：行为由上面的
# `test_*_paths_*` / `test_cli_*` 与下面的 `test_a_classifier_crash_*` 钉着。

def test_hook_no_longer_anchors_on_grepped_paths() -> None:
    """静态判据：退回 `grep -qvE '^(docs/|…'` 这种行首锚点就红。"""
    text = HOOK.read_text(encoding="utf-8")
    assert "hook_gate.py" in text, "钩子的分类必须走 analysis/hook_gate.py"
    assert "grep -qvE" not in text, "行首锚点判据在 core.quotePath=true 下永远匹配不上中文名路径"
    assert "-z" in text, "暂存路径要按 NUL 分隔读入（-z），否则非 ASCII 路径会被加引号"


def test_hook_keeps_the_docs_fast_split() -> None:
    text = HOOK.read_text(encoding="utf-8")
    assert "--lane docs,fast" in text and "--lane docs" in text


#: 只对 `--mode needs-fast` 回 **2** 的记录器：模拟「分类器自己失败了」。
#: 它不是 python（`$JJS_PY` 只当解释器那一格用），照 `test_gate_doctor.RECORDER` 的形状：
#: 把 argv 逐行记进 `$JJS_RECORD`，再按参数回退出码。带 shebang 是必须的 —— MSYS 的
#: `access(X_OK)` 认 shebang，不认 `chmod +x`（2026-12-01 实测）。
RECORDER_FAILS_CLASSIFY = (
    "#!/bin/sh\n"
    "printf '%s\\n' \"$@\" >> \"$JJS_RECORD\"\n"
    "for a in \"$@\"; do\n"
    "    if [ \"$a\" = \"needs-fast\" ]; then exit 2; fi\n"
    "done\n"
    "exit 0\n"
)


def test_a_classifier_crash_is_not_read_as_docs_only(tmp_path) -> None:
    """分类器退 2 → 钩子必须**当场退 2**，不许把它读成「只改文档」（评审 R1 的 H2）。

    旧写法 `if 分类器; then docs,fast; else docs; fi` 把 `2` 一起塞进 `else`：分类器自己失败
    了，门却安安静静只跑 `docs` —— 冒烟（只在 `fast` 里）与 `fast` 全被跳过，而退出码是绿的。
    `analysis/hook_gate.py` 的模块头与 `docs/05` §3.3 都写着「带引号就退 2：宁可当场炸」，
    钩子却把那个 2 吃掉了 —— 判据与实现不一致，红的是钩子。

    这条用例**真跑钩子**（不是读文本）：`$JJS_PYTHON` 指成上面那个记录器。
    """
    recorder = tmp_path / "recorder-fails-classify.sh"
    recorder.write_text(RECORDER_FAILS_CLASSIFY, encoding="utf-8")
    record = tmp_path / "record.txt"

    done = _sh([str(HOOK)], cwd=ROOT,
               extra_env={"JJS_PYTHON": str(recorder), "JJS_RECORD": str(record)})

    assert done.returncode == 2, (done.stdout, done.stderr)
    assert "分类器自己失败了" in done.stderr, (
        "要说清「分类器自己失败了」，别让人去猜哪边坏了：%s" % done.stderr)

    calls = record.read_text(encoding="utf-8").splitlines() if record.is_file() else []
    assert "analysis/hook_gate.py" in calls, "钩子没走分类器：%s" % calls
    assert "needs-fast" in calls, "钩子没问「要不要 fast」：%s" % calls
    assert "analysis/gate.py" not in calls, (
        "分类器失败之后还去跑门 —— 这就是静默降级（只跑 docs / 或跑错车道）：%s" % calls)


# --------------------------------------------------------------------------- 合并门同一处

def test_pre_merge_diff_reads_unquoted_paths() -> None:
    """合并门的 `staged_files()` 吃的是同一份输出：去掉 `core.quotePath=false` 就红。"""
    from analysis import pre_merge

    argv = pre_merge.diff_argv()
    assert "core.quotePath=false" in argv
    assert argv[-1] == "--cached"

    argv = pre_merge.diff_argv("v1.0-integration")
    assert "core.quotePath=false" in argv
    assert argv[-1] == "v1.0-integration"


def test_pre_merge_picks_docs_only_for_a_chinese_doc_path() -> None:
    """引号一旦回来，`pick_lanes` 就会把中文名文档读成「别的文件」——这里钉住它认得。"""
    from analysis import pre_merge

    assert pre_merge.pick_lanes(["docs/05-测试框架.md"]) == ("docs",)
    assert pre_merge.pick_lanes(["juejinshu/ui/app.js"]) == ("docs", "fast", "e2e")

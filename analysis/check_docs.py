# -*- coding: utf-8 -*-
"""文档与代码的对齐检查（`docs/01`/`03`/`04` ↔ 实现）—— 提交前跑，几秒。

为什么有这个文件：v0 收尾时同一类毛病犯了三次，都是「代码跑在文档前面」——
`trade.delete` 落进了代码却没进 `docs/01`；`history.ini` 多写第 8 个键却没 ADR；
`docs/04` 写「八个键」却只列了七个。这些都靠人肉评审才发现，代价是一轮返工。
能机械判的东西不该靠评审的记忆，所以做成这条检查：

```
python analysis\\check_docs.py          # 全绿退出 0；任何一条对不上退出 1，并给出改哪个文件
```

检查的八件事：
1. 命令清单：`bridge.KNOWN_COMMANDS` 每条在 `docs/03` 有登记，`docs/03` 里登记的也都在代码里；
2. 控件编号：`ui/*.html` 的每个 `data-id` 在 `docs/03` 里能查到（字面量或已登记的 `前缀.*` 模式）；
3. 覆盖映射：`docs/03` §14 的步骤键 = `accept_v0.ALL_KEYS`（门的覆盖率判据靠它）；
4. 存档索引：`archive.INI_KEYS` 的 8 个键在 `docs/04` §7 逐字出现，且文档说「8 个」；
5. CSV：`csvio.CSV_COLUMNS` 的 15 列在 `docs/04` §9 逐字出现，且列表头对齐；
6. 存档 11 列：`archive.ARCHIVE_NAMES` 在 `docs/04` §7 逐字出现；
7. **层的声明与行为一致**（`docs/05` §4）：碰浏览器的测试文件必须带 `pytest.mark.ui`，
   每个测试文件的模块级 `pytestmark` 必须声明一个层，引用 `requires_lib`/`requires_v1`
   就必须真的用上（整文件或逐条装饰器），`pytest.ini` 必须注册七个 mark；
8. 结算 14 项：`settlement.FULL_KEYS` 仍是 14 项（口径照 v1，`docs/04` §6）。

另加两条卫生检查：T1（会打印的脚本必须把 stdout 设成 utf-8）、仓库卫生（`.tmp/` `cache/`
`__pycache__` 不进库）。
第 11 条（`docs/05` §4）：调真门的测试必须带 `slow`，防「快车道悄悄变慢」。
第 12 条：文档里的池子数字只跟**入库生成物** `analysis/pool-counts.json` 比
（`tools/pool_build.py` 写，随代码提交）。不读活库、也不读运行期 `cache/pool.json` ——
「门读环境」正是这一条以前的病（票 02）；生成物不在 / 坏了就**红并指路**，不降级成跳过。
第 13 条（`docs/agents/issue-tracker.md` 生命周期）：`.scratch/<批次>/` 下 `spec.md` 与
`issues/` 必须成对出现 —— 只有一半就是「批次入库入了一半」；`.scratch/gate/` 这类运行期
目录不是批次，两个都没有时这条空转并在输出里说明跳过。
第 14 条（`docs/05` §12.8 的读数表）：读数表里点名的每个 `analysis/reports/<名字>.json`
都必须真在仓库里 —— 盘上有 **且** 进了 `git ls-files`（未入库的报告不是证据，评审 R1 §11），
不对就红并指名行号与路径（只查路径，不查内容）。
"""
from __future__ import annotations

import ast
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

#: 「当前状态」口径的池子说法：只认这两种写法，历史粗测（带 `作废` / `粗测` / `→` 的行）不认。
POOL_CLAIMS = (
    re.compile(r"训练池[^。\n|]{0,14}?([0-9][0-9,]{2,5})\s*只"),
    re.compile(r"当前\s*([0-9][0-9,]{2,5})\s*只"),
)
#: 「排除了几只」的说法。
POOL_EXCLUDED = re.compile(r"(?:被)?排除的?\s*([0-9][0-9,]{2,5})\s*只")
POOL_SKIP = ("作废", "粗测", "校正", "对不上", "→")

#: 池子数的**唯一真值**：入库生成物（`tools/pool_build.py` 写、随代码提交）。
#:
#: 2026-12-05（票 02）：以前这里读的是运行期 `cache/pool.json`，读不到就 `pool.codes(ResourceLibrary(...))`
#: 现算活库。1.0.0 回填期池子从 2,632 涨到 3,546，于是第 12 条对**每一棵树**都红，
#: 全队的提交被它堵住，只能靠「只在这一条上 `--no-verify`」的临时授权过去 —— 门变成了环境。
#: 现在「这份数对应哪一版库」写在生成物里（`library` 段），库怎么变都不影响门；
#: 要更新数字就重跑 `python tools\pool_build.py` 并把生成物一起提交（`docs/09` §7）。
#: **不能**放 `analysis/reports/`：那里 `.gitattributes` 标了 `merge=ours`，并行树合并时会静默取旧那份。
COUNTS_REL = "analysis/pool-counts.json"


def pool_counts_path(root: Path) -> Path:
    """生成物在树里的位置（`root` 是参数而不是模块级 `ROOT`：用例在 `tmp_path` 里造）。"""
    return Path(root) / COUNTS_REL


def _artifact_problem(payload: object) -> str | None:
    """生成物的形状判据：缺键 / 类型不对 / 自相矛盾 → 一句人能照着修的话。"""
    if not isinstance(payload, dict):
        return "%s 的顶层不是 JSON 对象" % COUNTS_REL
    block = payload.get("pool")
    if not isinstance(block, dict) or not isinstance(block.get("count"), int):
        return "%s 缺 `pool.count`（或不是整数）" % COUNTS_REL
    excluded = payload.get("excluded")
    if not isinstance(excluded, dict) or not isinstance(excluded.get("count"), int):
        return "%s 缺 `excluded.count`（或不是整数）" % COUNTS_REL
    items = excluded.get("items")
    if isinstance(items, (dict, list)) and len(items) != excluded["count"]:
        return ("%s 的 `excluded.count`=%d 与清单 %d 条不一致（生成物被手改过？）"
                % (COUNTS_REL, excluded["count"], len(items)))
    return None


def pool_counts_artifact(root: Path) -> tuple[dict | None, str | None]:
    """读入库生成物：`(载荷, None)` 或 `(None, 为什么不能用)`。

    「不能用」也要能说清是哪一种 —— 不在、坏了、形状不对的修法各不相同，糊成一句
    「没有生成物」会把人指错方向。
    """
    import json

    path = pool_counts_path(root)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "%s 不在仓库里" % COUNTS_REL
    except OSError as exc:
        return None, "%s 读不动（%s）" % (COUNTS_REL, exc)
    try:
        payload = json.loads(text)
    except ValueError as exc:
        return None, "%s 不是合法 JSON（%s）" % (COUNTS_REL, exc)
    problem = _artifact_problem(payload)
    if problem:
        return None, problem
    return payload, None


def pool_size(root: Path) -> int | None:
    """训练池的只数：**只认入库生成物** `analysis/pool-counts.json`（不在/坏了 → None）。

    不读 `cache/pool.json`、不现算活库：前者是运行期副本（每个 worktree、每个数据根都不同），
    后者让门跟着资源库的进度红绿。资源库怎么变都不该影响文档门（票 02）。
    """
    payload, _problem = pool_counts_artifact(root)
    return payload["pool"]["count"] if payload is not None else None


def pool_excluded(root: Path) -> int | None:
    """被排除的只数：同一个生成物的 `excluded.count`；没有生成物就是 None。"""
    payload, _problem = pool_counts_artifact(root)
    return payload["excluded"]["count"] if payload is not None else None


def pool_claims(root: Path) -> list[tuple[str, int, int]]:
    """文档里「训练池 N 只 / 当前 N 只」的当前口径说法：(相对路径, 行号, 数)。"""
    return _scan_claims(root, POOL_CLAIMS)


def pool_excluded_claims(root: Path) -> list[tuple[str, int, int]]:
    """文档里「排除 N 只」的当前口径说法。"""
    return _scan_claims(root, (POOL_EXCLUDED,))


def _scan_claims(root: Path, patterns: tuple[re.Pattern[str], ...]
                 ) -> list[tuple[str, int, int]]:
    found: list[tuple[str, int, int]] = []
    doc_paths = sorted((root / "docs").rglob("*.md"))
    glossary = root / "GLOSSARY.md"
    if glossary.is_file():
        doc_paths.append(glossary)
    for path in doc_paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            if any(marker in line for marker in POOL_SKIP):
                continue
            for pattern in patterns:
                for match in pattern.finditer(line):
                    value = int(match.group(1).replace(",", ""))
                    found.append((str(path.relative_to(root)).replace("\\", "/"), line_no, value))
    return found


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


#: 路径里任意一段（含首段、含文件名本身）以 `.tmp` 开头就算临时物：`.tmp/`、`.tmp_x/`、
#: `.tmpXXX` 都抓得住。返回**是否命中**，判据只有这一份。
def _is_tmp_path(name: str) -> bool:
    for part in str(name).replace("\\", "/").split("/"):
        if part.startswith(".tmp"):
            return True
    return False


#: 一句话就能判「这个测试文件真起浏览器」的六个抓手。前四条是 `docs/05` §4 的原话，
#: 后两条（`cdp.CDP(` / `import cdp`）补上第 5 个漏网文件 `test_cdp_smoke.py` —— 它绕过
#: `uiapp` 直连 CDP，只按 `docs/05` 的字面判据会漏掉 7 条真起 Edge 的用例。
BROWSER_HINTS = ("uiapp.App(", "from analysis import uiapp", "import uiapp",
                 "cdp.CDP(", "from analysis import cdp", "import cdp")
#: 层标记与 `pytest.ini` 必须注册的七个 mark（`docs/05` §4 + 第 3 步的 `isolate`）
LAYER_MARKS = ("domain", "kernel", "ui", "gate")
MARKERS = ("domain", "kernel", "ui", "gate", "slow", "key", "isolate")
#: 模块级 skipif：整文件按「有没有资源库 / v1 仓库」跳过
SKIP_MARKS = ("requires_lib", "requires_v1")
#: 真门的两个慢入口（`docs/05` §4 第 11 条）：一条进了快车道就是两分钟起步
GATE_CALLS = ("run_gate", "selfcheck")


def module_marks(text: str) -> set[str]:
    """模块级 `pytestmark` 声明的标记名（`pytest.mark.ui` → `ui`，直接引用的 → 它的名字）。"""
    found: set[str] = set()
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "pytestmark"
                for target in node.targets):
            for sub in ast.walk(node.value):
                if isinstance(sub, ast.Name):
                    found.add(sub.id)
                elif (isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Attribute)
                      and sub.value.attr == "mark"):
                    found.add(sub.attr)
    return found


def applied_anywhere(text: str, name: str) -> bool:
    """`requires_lib` / `requires_v1` 是否真的落在用例上。

    三种合法写法都算：整文件 `pytestmark = requires_lib`（或写进那个列表）、逐条
    `@requires_lib`、函数体里的 `if not requires_lib: pytest.skip(...)`。
    只 import 不用 = 跳过开关丢了：没资源库的机器上那些用例会跑并在产品上炸。
    """
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Name) and node.id == name:
            return True
    return False


# --------------------------------------------------------------------------- 第 11 条：慢标记
#
# 检查对象是「调真门的测试有没有带 slow」。用 `ast` 而不是正则：注释与字符串里出现
# `run_gate(` / `selfcheck(` 的地方不止一处（`test_accept_v0.py` 就写着 `"def selfcheck(" in
# source`），按文本扫会红在根本不会跑的地方，然后这条检查就被人关掉了。


def mark_names(expr: ast.AST) -> set[str]:
    """表达式里出现的 `pytest.mark.<name>`（列表、元组、`pytest.mark.slow()` 都吃）。"""
    found: set[str] = set()
    for sub in ast.walk(expr):
        if (isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Attribute)
                and sub.value.attr == "mark"
                and isinstance(sub.value.value, ast.Name) and sub.value.value.id == "pytest"):
            found.add(sub.attr)
    return found


def _assign_values(tree: ast.Module, name: str) -> list[ast.AST]:
    """模块级 `name = ...` 的右值（`pytestmark` 允许写好几处）。"""
    values: list[ast.AST] = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == name for target in node.targets):
            values.append(node.value)
    return values


def _slow_bound(tree: ast.Module) -> set[str]:
    """模块级绑到 `pytest.mark.slow` 的名字（`SLOW = pytest.mark.slow` 这种别名）。

    主写法是 `@pytest.mark.slow`；认别名只是为了不冤枉人。
    """
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and "slow" in mark_names(node.value):
            names |= {target.id for target in node.targets if isinstance(target, ast.Name)}
    return names


def _gate_handles(tree: ast.Module) -> tuple[set[str], set[str], set[str]]:
    """`accept_v0` 的别名、`analysis` 的别名、直接 import 进来的慢入口。

    三种写法都要认：`from analysis import accept_v0 [as av]`、`import analysis.accept_v0 [as av]`
    （不带 `as` 时绑的名字是 `analysis`，调用长成 `analysis.accept_v0.run_gate(...)`）、
    `from analysis.accept_v0 import run_gate [as g]`。
    """
    modules: set[str] = set()
    packages: set[str] = set()
    direct: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == "analysis.accept_v0":
                direct |= {alias.asname or alias.name for alias in node.names
                           if alias.name in GATE_CALLS}
            elif node.module == "analysis":
                modules |= {alias.asname or alias.name for alias in node.names
                            if alias.name == "accept_v0"}
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "analysis.accept_v0":
                    if alias.asname:
                        modules.add(alias.asname)
                    else:
                        packages.add("analysis")
                elif alias.name == "analysis":
                    packages.add(alias.asname or "analysis")
    return modules, packages, direct


def _is_gate_call(func: ast.AST, modules: set[str], packages: set[str], direct: set[str]) -> bool:
    if isinstance(func, ast.Name):
        return func.id in direct
    if not isinstance(func, ast.Attribute) or func.attr not in GATE_CALLS:
        return False
    owner = func.value
    if isinstance(owner, ast.Name):
        return owner.id in modules
    return (isinstance(owner, ast.Attribute) and owner.attr == "accept_v0"
            and isinstance(owner.value, ast.Name) and owner.value.id in packages)


def scan_gate_calls(text: str) -> tuple[list[str], list[str]]:
    """（调了真门的测试函数, 其中没带 `slow` 的那几个），按源码顺序。

    只认**真的 import 进来再调**的那种写法，注释、字符串、`getattr` 拼出来的名字都不算。
    只认直接调用：把 `run_gate` 藏进 helper 再间接调，这里看不见（今天三条都是直接调）。
    """
    tree = ast.parse(text)
    modules, packages, direct = _gate_handles(tree)
    aliases = _slow_bound(tree)
    module_slow = any("slow" in mark_names(value) or
                      any(isinstance(sub, ast.Name) and sub.id in aliases
                          for sub in ast.walk(value))
                      for value in _assign_values(tree, "pytestmark"))

    called: list[tuple[int, str]] = []
    unslow: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test"):
            continue
        if not any(isinstance(sub, ast.Call) and _is_gate_call(sub.func, modules, packages, direct)
                   for sub in ast.walk(node)):
            continue
        called.append((node.lineno, node.name))
        marked = module_slow or any(
            "slow" in mark_names(dec) or (isinstance(dec, ast.Name) and dec.id in aliases)
            for dec in node.decorator_list)
        if not marked:
            unslow.append((node.lineno, node.name))
    return ([name for _line, name in sorted(called)],
            [name for _line, name in sorted(unslow)])


def pool_findings(root: Path, expected: int) -> list[tuple[str, int, int]]:
    """文档里与真实池子数不一致的说法：(相对路径, 行号, 错的那个数)。"""
    return [item for item in pool_claims(root) if item[2] != expected]


# --------------------------------------------------------------------------- 第 12 条：池子数只认生成物

# 2026-11-28：`2641` 从票 03 一路写进 `docs/08`，真实是 `2632`；ADR 的校正表也留着旧数。
# 三处互相矛盾，最后靠评审逐份读文档才发现。数字有唯一真值就该机械查 —— 但真值**不能是环境**：
# 1.0.0 回填期池子从 2,632 涨到 3,546，凡是「读不到 `pool.json` 就现算活库」的那一版，
# 第 12 条对每一棵树都红，全队的提交被它堵住（票 02 的来历）。
#
# 所以判据落成三句：
# 1. 真值是**入库的生成物** `analysis/pool-counts.json`（`tools/pool_build.py` 写、随代码提交）；
# 2. 文档里的「训练池 N 只 / 当前 N 只 / 排除 N 只」只跟它比 —— 资源库怎么变都不影响门；
# 3. 生成物不在 / 坏了 → 红，并在修法里写清「先跑生成器、再把生成的那份提交」，不降级成跳过。
#
# 第四条是「防空转」（评审 R1 的 S2）：**两半各自**要求「至少扫到一处说法」。写法一变
# （口径句被改写 / 被删），那半就再也匹配不上任何东西 —— 不判红的话它会一直绿下去，
# 而「绿」在这里的意思是「没有任何东西被检查」。原来只有池子数那半有 `bool(claims)` 兜底，
# 排除数那半没有：把文档里两处「排除 243 只」删掉，第 12 条照样绿。

def check_pool_counts(root: Path) -> None:
    """第 12 条落地：池子说法与生成物一致；生成物不在就是红（并指路）。"""
    payload, problem = pool_counts_artifact(root)
    if payload is None:
        check("第12条 池子生成物 %s 可用" % COUNTS_REL, False,
              "%s → 先跑 python tools\\pool_build.py 并把生成的那份提交"
              "（git add %s）；门只跟这份生成物比，不再现算活库（docs/09 §7）"
              % (problem, COUNTS_REL))
        return

    expected_pool = payload["pool"]["count"]
    claims = pool_claims(root)
    wrong = pool_findings(root, expected_pool)
    for rel, line, value in wrong:
        check(f"第12条 {rel}:{line} 的池子数字 = {expected_pool}", False,
              f"把这一行的 {value} 改成 {expected_pool}"
              f"（{COUNTS_REL} 的实数；历史粗测要标「作废/粗测」才跳过）")
    pool_fix = ("一条池子说法都没扫到，这条防线已经空转（写法变了？）"
                " → 先确认文档里的口径句，再回来看 POOL_CLAIMS") if not claims else (
                "%d 处与生成物的池子数 %d 不一致，见上面逐条" % (len(wrong), expected_pool))
    check(f"第12条 %d 处池子说法都是 {expected_pool} 只" % len(claims),
          bool(claims) and not wrong, pool_fix)

    # 「排除了几只」同一个生成物：`excluded.count`（生成物里连清单一起落着）。
    # 兜底与池子数那半**同一个写法**（评审 R1 的 S2）：一处说法都没扫到也是红 ——
    # 否则把文档里那两处「排除 243 只」删掉，这条判据照样绿，等于一半在空转。
    expected_excluded = payload["excluded"]["count"]
    out_claims = pool_excluded_claims(root)
    out_wrong = [item for item in out_claims if item[2] != expected_excluded]
    for rel, line, value in out_wrong:
        check(f"第12条 {rel}:{line} 的排除数 = {expected_excluded}", False,
              f"把这一行的 {value} 改成 {expected_excluded}"
              f"（{COUNTS_REL} 的 `excluded.count`；历史粗测要标「作废/粗测」才跳过）")
    out_fix = ("一处排除数说法都没扫到，这条防线已经空转（写法变了？）"
               " → 先确认文档里的「排除 N 只」口径句（docs/04 §1.1、docs/11 §1），"
               "再回来看 POOL_EXCLUDED") if not out_claims else (
               "%d 处与生成物的 `excluded.count` %d 不一致，见上面逐条"
               % (len(out_wrong), expected_excluded))
    check(f"第12条 %d 处排除数说法都是 {expected_excluded} 只" % len(out_claims),
          bool(out_claims) and not out_wrong, out_fix)


# --------------------------------------------------------------------------- 第 13 条：批次票据成对
#
# 2026-11-30 复盘第 5 条：七个实现者各自在自己树里勾票、写交付证据，`.scratch/` 未跟踪，分支上
# 一点痕迹都没有 —— 收口时只能靠账本重建。口径改成「批次进行中入库、结项那一提交里删除」之后，
# 「半套批次」就必须能被机械看见：只有 `spec.md` 没有 `issues/` = 规格写了没拆票；只有 `issues/`
# 没有 `spec.md` = 票是从哪儿来的没人知道。
#
# 判据是「成对」，不是「必有」：干净 clone 没有 `.scratch/`、或者 `.scratch/gate/` 这种运行期
# 目录（只有 design.md），都不判红 —— 一条天天红的检查最后一定被人关掉（第 11 条的同一条理由）。
# 空转时输出里要写明「没扫到批次，跳过」，否则一条永远绿的检查等于没有。


def scan_batches(root: Path) -> tuple[list[str], list[str]]:
    """扫 `root/.scratch/<批次>/`：(认出的批次名, 半套批次的缺口描述)，都按名字排序。

    一个目录算「批次」的条件：它下面有 `spec.md` 或 `issues/`，二者至少一个；两个都没有的
    目录（`.scratch/gate/` 这类运行期目录）不是批次，不参与判定。`root` 是参数而不是
    模块级 `ROOT`：用例在 `tmp_path` 里造批次，不碰真仓库。
    """
    base = Path(root) / ".scratch"
    batches: list[str] = []
    gaps: list[str] = []
    if not base.is_dir():
        return batches, gaps
    for sub in sorted(path for path in base.iterdir() if path.is_dir()):
        has_spec = (sub / "spec.md").is_file()
        has_issues = (sub / "issues").is_dir()
        if not (has_spec or has_issues):
            continue
        batches.append(sub.name)
        if not has_spec:
            gaps.append(".scratch/%s/ 有 issues/ 但没有 spec.md" % sub.name)
        elif not has_issues:
            gaps.append(".scratch/%s/ 有 spec.md 但没有 issues/" % sub.name)
    return batches, gaps


def check_batches(root: Path) -> None:
    """第 13 条落地：批次票据成对；空转打一行「没扫到批次，跳过」并记一条通过。

    有缺口时**只报缺口本身**（一条缺口一条检查），不再叠一条「N 个批次只入库了一半」的
    汇总 —— 同一处缺陷报两次，红的时候要多读两行，改的时候也容易被当成两个问题。
    """
    batches, gaps = scan_batches(root)
    if not batches:
        print("[skip] 没扫到批次（.scratch/<批次>/ 下既没有 spec.md 也没有 issues/），第13条跳过")
        check("第13条 批次票据（没扫到批次，跳过）", True, "")
        return
    if not gaps:
        check("第13条 %d 个批次的 spec.md 与 issues/ 都在" % len(batches), True, "")
        return
    for gap in gaps:
        check("第13条 " + gap, False,
              "批次进行中入库时 spec.md 与 issues/NN-*.md 是成对的：补上缺的那一半；"
              "批次已结项就在结项那一提交里把 .scratch/<批次>/ 整个删掉，不留半套"
              "（docs/agents/issue-tracker.md 生命周期）")


# --------------------------------------------------------------------------- 第 14 条：读数表点名的报告必须在
#
# 2026-11-30 的评审抓到：`docs/05` 写着「三张截图 / 设备日志 done」，而入库的
# `embedded-airplane.json` 是 `verdict=env` —— 一句话读起来像证据，文件里却没有证据。
# 「内容是否支撑那句话」只有人能判（`docs/agents/review-checklist.md` §2），但「点名的文件在不在」
# 是机械的：文档点了一个具体路径，那个路径就该在仓库里。
#
# 判据口径（只查这三样，多一样都不查）：
# 1. **只看读数表**：markdown 表格里，**表头含「读数」或「证据」**的那几张 —— `§12.8` 的
#    `| 要回答的问题 | 命令 | 读数 |` 与同节「真机读数」的 `| 项 | 读数 | 证据 |`。
#    正文里的路径（「读数落 `analysis/reports/…`」）与表头别的表不查：那是叙述与流水账，
#    不是「这一行的读数落在这份文件里」。按「整个 `docs/05`」查会把通配与目录全判红。
# 2. **只认具体文件名**：`analysis/reports/<名字>.json`。目录（`analysis/reports/fail/`、
#    `analysis/reports/journey/`）、通配（`analysis/reports/*.json`）、占位
#    （`analysis/reports/tablet-journey-embedded-<journey>.json`）都不是「点名的一份证据」。
# 3. 截图（`analysis/reports/*.png`）也不查：`.gitignore` 里 `analysis/reports/` 下被忽略的
#    只有 `*.png` / `fail/` / `journey/`，**没有任何 `.json`** —— 所以「只认具体 `.json`」这一条
#    同时就是「运行期产物不算」。
#
# 只查路径，不查内容：文件里有几条读数、读数是否支撑那句话，归评审。

#: 表头里出现这两个词之一，这张表就是「读数表」（两张现有报表各命中一个）。
READING_TABLE_HEADS = ("读数", "证据")
#: 读数表里的具体报告文件名。字符类不含 `*` `<` `>` `/`，通配与占位自然漏不进来。
REPORT_CLAIM = re.compile(r"analysis/reports/([A-Za-z0-9][A-Za-z0-9._-]*\.json)")
#: 点名一行出错时抄进证据的原文长度（`§12.8` 有几行近 400 字）
EXCERPT_CHARS = 70


def _table_blocks(text: str) -> list[list[tuple[int, str]]]:
    """markdown 表格分块：连续的 `|` 行算一张表，返回每张表的 [(行号, 原文)]。"""
    blocks: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("|"):
            current.append((line_no, line))
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def scan_report_claims(text: str) -> tuple[list[tuple[int, str]], int]:
    """读数表里点名的报告：([(行号, 相对路径)], 扫到的读数表行数)。

    `text` 是参数而不是去读文件：用例在 `tmp_path` 里造表，不碰真 `docs/05`。
    表头是第一行；只有表头含 `READING_TABLE_HEADS` 的表格才扫。
    """
    claims: list[tuple[int, str]] = []
    rows = 0
    for block in _table_blocks(text):
        if not any(marker in block[0][1] for marker in READING_TABLE_HEADS):
            continue
        for line_no, line in block:
            rows += 1
            for match in REPORT_CLAIM.finditer(line):
                claims.append((line_no, "analysis/reports/" + match.group(1)))
    return claims, rows


def tracked_files(root: Path) -> set[str] | None:
    """`git ls-files` 的结果（相对仓库根）；读不到（不是仓库 / 没有 git）给 `None`。

    第 10 条（仓库卫生）与第 14 条（读数表点名的报告）共用这一份：**「入库了没有」只有
    一个来源**。评审 R1 §11 之前第 14 条用的是 `is_file()` —— 盘上有、git 里没有的报告
    也算证据，而那正是「本地跑出来一份就不入库」的假绿。
    """
    try:
        done = subprocess.run(["git", "ls-files"], cwd=str(root), capture_output=True,
                              text=True, timeout=20)
    except Exception:                                        # noqa: BLE001
        return None
    if done.returncode != 0:
        return None
    return {line.strip() for line in (done.stdout or "").splitlines() if line.strip()}


def missing_reports(claims: list[tuple[int, str]], exists) -> list[tuple[int, str]]:
    """点名的报告里哪些不存在。`exists(path) -> bool` 由调用方注入（真实的那个是
    `(root / path).is_file`），用例就不用造整个仓库。"""
    return [(line, path) for line, path in claims if not exists(path)]


def untracked_reports(claims: list[tuple[int, str]], tracked: set[str]) -> list[tuple[int, str]]:
    """点名的报告里哪些**在盘上但没入库**（第 14 条的第二半，评审 R1 §11）。

    只看 `is_file()` 时，「跑出来一份、忘了 `git add`」与「真入库的证据」长得一模一样；
    未入库的那份换台机器、换个 clone 就不存在了，它不是证据。
    """
    return [(line, path) for line, path in claims if path not in tracked]


def _excerpt(text: str, line_no: int) -> str:
    """出错那行的原文（压掉多余空白，超长截断）—— 红了要能一眼看见是哪一行。"""
    lines = text.splitlines()
    line = lines[line_no - 1].strip() if 0 < line_no <= len(lines) else ""
    return line[:EXCERPT_CHARS] + ("…" if len(line) > EXCERPT_CHARS else "")


def check_reports(root: Path, tracked: set[str] | None = None) -> None:
    """第 14 条落地：读数表点名的报告必须**在仓库里**；一处不对就红并指名「哪一行、哪个路径」。

    「在仓库里」= 盘上有 **且** 在 `git ls-files` 里（评审 R1 §11，与第 10 条同一个来源）：
    只看 `is_file()` 时，本地跑出来却忘了入库的那份报告也算证据 —— 换个 clone 它就不在了。
    不是 git 仓库（`tracked is None`，用例的 `tmp_path` 就是）时只查盘上有没有，不制造假红。

    空转不静默：一张读数表都没扫到（表头改了写法？）时打一行「没扫到读数表路径，第14条跳过」
    并记一条通过 —— 一条永远绿的检查等于没有，但也别为「今天没有这张表」制造假红。
    """
    rel = "docs/05-测试框架.md"
    try:
        text = (Path(root) / rel).read_text(encoding="utf-8")
    except OSError:
        print("[skip] 没读到 %s，第14条跳过" % rel)
        check("第14条 读数表路径（没读到 docs/05，跳过）", True, "")
        return
    claims, rows = scan_report_claims(text)
    if not claims:
        print("[skip] 没扫到读数表路径，第14条跳过")
        check("第14条 读数表路径（没扫到，跳过）", True, "")
        return
    missing = missing_reports(claims, lambda path: (Path(root) / path).is_file())
    if tracked is None:
        tracked = tracked_files(root)
    absent = [] if tracked is None else untracked_reports(
        [item for item in claims if item not in missing], tracked)
    if not missing and not absent:
        check("第14条 读数表 %d 行、%d 处报告路径都在且已入库" % (rows, len(claims)), True, "")
        return
    # 一处缺陷一条红：不再叠一条汇总（第 13 条的同一条理由 —— 红的时候少读一行）。
    for line_no, path in missing:
        check("第14条 %s:%d 点名的 %s 不存在（原文：%s）"
              % (rel, line_no, path, _excerpt(text, line_no)), False,
              "把这一行换成真实落盘的文件名，或先把那份报告跑出来入库；"
              "内容对不对归评审（docs/agents/review-checklist.md §2），这条只查路径")
    for line_no, path in absent:
        check("第14条 %s:%d 点名的 %s 没入库（盘上有，git ls-files 里没有）"
              % (rel, line_no, path), False,
              "`git add %s` 之后重跑：未入库的报告不是证据，换个 clone 就不在了"
              "（第 10 条与这条同一个来源：git ls-files）" % path)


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

    # ---- 7 层的声明与行为一致（docs/05 §4）---------------------------------
    for path in sorted((ROOT / "analysis" / "tests").glob("test_*.py")):
        text = path.read_text(encoding="utf-8-sig")
        marks = module_marks(text)
        issues: list[str] = []          # 别叫 problems：那会遮住模块级的累积列表，main 永远返回 0
        touches = [hint for hint in BROWSER_HINTS if hint in text]
        if touches and "ui" not in marks:
            issues.append(f"碰浏览器（`{touches[0]}`）却没声明 ui 层")
        if not (marks & set(LAYER_MARKS)):
            issues.append("模块级 `pytestmark` 没声明层（domain/kernel/ui/gate 选一个）")
        for skip in SKIP_MARKS:
            if re.search(r"\b%s\b" % skip, text) and not applied_anywhere(text, skip):
                issues.append(f"引用了 `{skip}` 却没用上（整文件 `pytestmark`、`@{skip}`、"
                              f"或函数体里的 `if not {skip}` 都算）")
        check(f"第7条 {path.name} 的层声明与行为一致", not issues,
              "；".join(issues) + f" → 改 {path.relative_to(ROOT)} 顶部那一行 "
              f"`pytestmark = pytest.mark.<层>`（docs/05 §4）")
    ini_text = read("pytest.ini") if (ROOT / "pytest.ini").is_file() else ""
    for name in MARKERS:
        check(f"第7条 pytest.ini 注册了 mark `{name}`",
              bool(re.search(r"^\s{4}%s\s*:" % re.escape(name), ini_text, re.M)),
              f"在 pytest.ini 的 markers 段注册 `{name}`（--strict-markers 会拦下没注册的 mark）")

    # ---- 8 结算 14 项 -----------------------------------------------------
    check("结算 full 是 14 项", len(settlement.FULL_KEYS) == 14,
          "settlement.FULL_KEYS 被改过？口径照 v1 (docs/04 §6)")

    # ---- 9 T1：会打印的脚本必须设 utf-8 ------------------------------------
    for path in sorted((ROOT / "analysis").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "print(" not in text:
            continue
        check(f"T1 {path.name} 设了 stdout=utf-8", "reconfigure(encoding=\"utf-8\")" in text,
              f"在 {path.relative_to(ROOT)} 顶部加 `sys.stdout.reconfigure(encoding=\"utf-8\")`"
              "（本机控制台是 GBK，T1）")

    # ---- 10 仓库卫生 ------------------------------------------------------
    tracked = tracked_files(ROOT) or []           # 与第 14 条同一个来源（git ls-files）
    # `.tmp` 这一族**没有固定形状**：`.tmp/`、`.tmp_*`、`.tmpXXX` 都是同一件事（临时目录
    # 被误提交）。判据写成子串 `".tmp/"` 时抓不到 `.tmp_probe5_run/…` —— 2026-11 那次
    # 真被提上去过一次，而这条检查当时是绿的（评审 A8）。所以用路径分量前缀匹配。
    tmp_hits = [name for name in tracked if _is_tmp_path(name)]
    check("仓库里没有 .tmp*", not tmp_hits,
          "临时脚本不进库：git rm --cached %s（`.tmp/`、`.tmp_*`、`.tmpXXX` 都算）"
          % " ".join(tmp_hits[:3]))
    for pattern, why in (("cache/", "运行期状态不进库（T4）"),
                         ("__pycache__/", "字节码不进库"), (".pyc", "字节码不进库")):
        hits = [name for name in tracked if pattern in name]
        check(f"仓库里没有 {pattern}", not hits, f"{why}：git rm --cached {' '.join(hits[:3])}")

    # ---- 11 调真门的用例必须带 slow（docs/05 §4）---------------------------
    # 防「快车道悄悄变慢」：`fast` 的表达式只看 `slow`，一条漏标的 `run_gate` 就能把 42 s
    # 顶到两分钟，而所有红绿灯全绿 —— 涨速却没有任何信号，比红了更难查。
    called: list[str] = []
    unslow: list[str] = []
    for path in sorted((ROOT / "analysis" / "tests").glob("test_*.py")):
        hits, missing = scan_gate_calls(path.read_text(encoding="utf-8-sig"))
        called += ["analysis/tests/%s::%s" % (path.name, name) for name in hits]
        unslow += ["analysis/tests/%s::%s" % (path.name, name) for name in missing]
    if called:
        fix = ("；".join(unslow) + " 调了 `run_gate`/`selfcheck` 却没带 `@pytest.mark.slow`"
               " → 给这些用例加 `@pytest.mark.slow`（`fast` 的 `-m \"not ui and not slow\"`"
               " 会排掉它们，docs/05 §4）")
    else:
        fix = ("一条 `run_gate`/`selfcheck` 调用都没扫到，这道防线已经空转（入口改名了？）"
               " → 先确认 accept_v0 的入口名，再回来看 scan_gate_calls")
    check("第11条 调真门的 %d 条用例都带 slow" % len(called), bool(called) and not unslow, fix)

    # ---- 12 池子数字与生成物一致 -------------------------------------------
    # 真值是入库生成物 `analysis/pool-counts.json`：不读活库、不读 `cache/pool.json`；
    # 生成物不在就是红并指路。口径与来历见 `check_pool_counts()` 上面那段注释。
    check_pool_counts(ROOT)

    # ---- 13 批次票据：spec.md 与 issues/ 成对出现（issue-tracker 生命周期）------
    # 票据「进行中入库」之后，`git ls-files` 里能看见的合格批次一定是一对：规格 + 票。
    # 缺一半就说明有人漏提交了另一半 —— 这种事在分支上肉眼看不出来，只能机械查。
    check_batches(ROOT)

    # ---- 14 读数表点名的报告必须在（docs/05 §12.8）-------------------------
    # 「文档里写了一条读数，那条读数指向的文件就必须在仓库里」（2026-11-30 复盘第 9 条）。
    # 只查路径：内容是否支撑那句话归评审（docs/agents/review-checklist.md §2）。
    check_reports(ROOT)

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

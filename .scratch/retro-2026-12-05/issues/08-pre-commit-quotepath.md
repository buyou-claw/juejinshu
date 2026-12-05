# 08: 提交钩子被中文文件名骗了——只改文档也跑满 `fast`（200 s）

**What to build:** 钩子按暂存路径分类时，中文文件名不再让「只改文档」的提交落进 `docs,fast` 支；分类本身变成有判据的纯函数。

**Touches:** `analysis/hook_gate.py`（新建）、`.githooks/pre-commit`、`analysis/pre_merge.py`、`analysis/tests/test_hook_gate.py`（新建）、`analysis/tests/test_gate_doctor.py`、`docs/05-测试框架.md`

**Blocked by:** 04（钩子现在的形状是 04 定的）

**Status:** resolved

## 为什么

`git diff --cached --name-only` 默认 `core.quotePath=true`，非 ASCII 路径会被**加引号并转成八进制**：

```
"docs/05-\346\265\213\350\257\225\346\241\206\346\236\266.md"
```

`.githooks/pre-commit` 第 37 行的判据是 `grep -qvE '^(docs/|\.scratch/|…)'` —— 锚点在行首，而这一行以 `"` 开头，**永远匹配不上**。于是**任何碰到中文名文档的提交都走 `docs,fast` 支**：2,038 条用例、200 s 上下，哪怕这次只改了一个字。

本批实测：`docs/05`、`docs/01`、`GLOSSARY.md` 之外的中文名文档几乎覆盖了整个 `docs/`；这一批 8 张票的提交钩子没有一次落到 `docs` 支（票 04 的读数 207.5 s、票 06 的 215.9 s 都是这么来的）。这是「慢钩子 → `--no-verify` 常态化」这条老毛病的真正燃料：**退档线 90 s 从来没被真正检验过，因为快支从来没被走到过。**

发现者：票 06（它在收票记录里写了「钩子在暂存路径含非 ASCII 时走 `docs,fast` 支；既有行为」）。

## 判据

- [x] 钩子的路径分类不再依赖 `grep` 的行首锚点：暂存路径以 **NUL 分隔**读入（`-z`），或用 `-c core.quotePath=false` 输出，非 ASCII 路径不再被转义
- [x] 分类本身是**纯函数**（`analysis/hook_gate.py`），有单测：中文名文档进 `docs` 支、代码文件进 `docs,fast` 支、`.tmp/` 与 `cache/` 仍被挡、`analysis/tests/**` 进 `docs,fast` 支
- [x] 一次性判据（静态）：`pre-commit` 里不再出现 `grep -qvE '^(docs/|…'` 这种行首锚点判据（改回 grep 就红）
- [x] 反证 A：把分类函数的文档白名单去掉一项（或让它恒返回「要 fast」）→ 单测红 + 钩子在只改文档的提交上真跑 `fast`
- [x] 反证 B：在 `-z` 读入路径上故意退回 `--name-only`（引号回来了）→ 单测红并点名被转义的路径
- [x] 实测：只改 `docs/05-测试框架.md` 一个字的提交，钩子墙钟从 200 s 级降到 `docs` 支的读数（记下来）
- [x] 文档：`docs/05` 的车道说明里写清「钩子怎么决定跑哪条车道」与这个坑（被引号骗过一次）

## 边界

- 不改退档线（90 s），不改 `--lane docs,fast` 的组合本身：这一票只修「明明只改文档却跑 fast」。
- `analysis/pre_merge.py` 的 `staged_files()` 也吃同一份带引号的输出（合并日志里能看见 `"docs/05-\346…"`）：同一处修法，一并改，并让它有单测。

## 交付证据（2026-12-05）

**改了什么**

| 文件 | 内容 |
|---|---|
| `analysis/hook_gate.py`（新，约 190 行） | 分类纯函数：`parse_paths()`（NUL 分隔，带引号就抛 `QuotedPath`）/ `is_doc()` / `needs_fast()` / `forbidden()`；CLI `--mode forbidden|needs-fast`，退出码 0/1，带引号退 2 |
| `.githooks/pre-commit` | 两句 `grep` 换成 `staged_paths() { git diff --cached --name-only -z; }` + `"$JJS_PY" analysis/hook_gate.py --mode …` |
| `analysis/pre_merge.py` | `staged_files()` 走新的纯函数 `diff_argv()`（`-c core.quotePath=false`），合并日志里的改动面不再是引号形态 |
| `analysis/tests/test_hook_gate.py`（新，35 条） | 中文名文档走 `docs` / 代码走 `docs,fast` / `.tmp`·`cache` 仍被拦 / `.tmp_x` 不误伤 / NUL 解码 / 带引号必炸 / CLI 退出码 / 钩子静态判据 / `pre_merge` 同一处 |
| `analysis/tests/test_gate_doctor.py` | 那条「每条钩子都从 helper 取解释器」的断言跟着改（`pre-commit` 的第一个 `$JJS_PY` 调用现在是分类器） |
| `docs/05-测试框架.md` §3.3 | 写清钩子现在怎么判、以及这个坑 |

**读数**

- `pytest analysis/tests/test_hook_gate.py -q` → **35 passed**（0.6 s）。
- 旧判据 vs 新判据（同一次暂存：只改 `docs/05-测试框架.md`）：`--name-only` 输出是
  `"docs/05-\346\265\213\350\257\225\346\241\206\346\236\266.md"`，喂给旧的 `grep -qvE '^(docs/|…)'`
  判「要 fast」；喂给 `hook_gate.py --mode needs-fast` 判「只跑 docs」。
- `check_docs.py` → **457 条全绿**（exit 0）；`--lane docs` → **green 3.1 s**（docs 2.1 + scan 0.9，469 文件 0 处未豁免）。
- 代码提交（本次实现）：钩子 `--lane docs,fast` → **259.8 s**，`2073 passed / 0 failed / 5 skipped`，冒烟 7/7（6.1 s）。**这就是修复前每一张票都在付的账。**
- 只改文档的提交（就是这条收票提交本身）：见下面「判据 6 的实测」一行。

**顺带抓到的真问题**：这条修复第一次提交时，`pre-commit` 自己把它挡下来了 ——
`test_gate_doctor.py::test_every_hook_gets_its_interpreter_from_the_helper[pre-commit-analysis/gate.py]`
红（它断言 `pre-commit` 的第一个 `$JJS_PY` 调用是 `analysis/gate.py`）。钩子按设计工作了 230.2 s
之后拒收，改成「分类器 + 门都必须在记录器里」才放行。
**判据 6 的实测（这一票最值钱的读数）**：只改 `.scratch/…/08-*.md` 的提交 ——
**钩子挂钟 `4.3 s`**，`lane=docs verdict=green`（docs 2.x + scan 1.0，一条 `fast` 都没跑）。
同一个仓库、同一台机器上，改一行 `.py` 的提交是 **259.8 s**。**58 倍。**

**反证（三刀都真红，改回各自复绿，工作树最后只剩生成物脏）**

| 刀 | 改坏什么 | 红的读数 | 改回 |
|---|---|---|---|
| A | `hook_gate.DOC_PREFIXES` 去掉 `docs/` | `4 failed / 31 passed`：三条中文名文档用例 + `test_cli_needs_fast_exit_codes_drive_the_hook_branch` | 35 passed 0.6 s |
| B | `parse_paths()` 去掉「带引号就抛 `QuotedPath`」 | `test_quoted_path_raises_instead_of_silently_misclassifying` 1 failed | 35 passed 0.7 s |
| C | 钩子退回 `--name-only \| grep -qvE '^(docs/\|…'` | `test_hook_no_longer_anchors_on_grepped_paths` 1 failed（静态判据：改回 grep 就红） | 35 passed 0.6 s |

三刀都没有改判据本身去迁就实现 —— A/B/C 各自对应一条**独立**的判据，谁把这条防线拆了都会红。
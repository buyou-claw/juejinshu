# 10: PowerShell 重定向陷阱与补丁工具

**What to build:** 「导出补丁 → 撤改动 → 证明修前红 → 贴回来」这条手顺不再靠人记得编码。这一批我用
`git diff -- x.py > .tmp\x.patch` 导出补丁，PowerShell 5.1 写的是 UTF-16，`git apply` 读不了，
三处未提交的修改被 `git checkout --` 掉、只能凭上下文重贴。这条坑在 `home/AGENTS.md` 里有，仓库自己的
陷阱表 T1–T7 里没有，而 agent 是从仓库出发的。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] `AGENTS.md` 陷阱表加一条：`>` / `Out-File` 默认编码不是 UTF-8，导出补丁要么 `git diff --output=<f>`、
      要么 `Out-File -Encoding utf8`；撤改动只用补丁往返，不用 `git checkout --` 裸撤 —— 见 T12
- [x] 或（更好）给一个 `tools/patch_roundtrip.py export|apply`：一条命令导出与贴回，内部保证 UTF-8 与 CRLF 口径
      —— 做了，且两条都做了
- [x] 判据：用这个手顺真的做一次「红→绿」取证（导出、撤、跑出红、贴回、跑出绿），把两头尾行写进交付证据
      —— 见下，**两轮**（故意写坏的一轮 + 真·PowerShell 事故复现的一轮）

## 交付证据

**实现**

| 文件 | 是什么 |
|---|---|
| `tools/patch_roundtrip.py` | `export`（内部 `git diff --output=<f>`，UTF-8/LF，`-c core.quotePath=false` 认中文路径）/ `apply`（读补丁 → 挡 UTF-16 与非 UTF-8 → 剥 UTF-8 BOM、整篇 CRLF 拉回 LF → `git apply --check -` → `git apply -`，走 stdin 不改盘上的补丁）；跑 git 前**摘掉继承来的 `GIT_DIR` / `GIT_WORK_TREE` / `GIT_INDEX_FILE`**（见下「门」那段） |
| `analysis/tests/test_patch_roundtrip.py` | `gate` 层 24 条：UTF-16 三种形态、BOM、整篇 CRLF vs 内容行 CRLF、补丁点名的文件、命令行、**真 git 的一次性仓库跑完整往返**（export → 撤 → apply / UTF-16 被挡 / `--check-only` / 打不上 / 钩子环境不劫持 `--repo`） |
| `AGENTS.md` | 陷阱表加 T12（`>` 写 UTF-16 的实测字节、两条合规写法、补丁往返、工具入口） |

口径写在工具里而不是靠人记：`apply` 在 `git apply` **之前**挡掉编码问题（坏补丁到不了 git），
`export` 打印「撤哪几个文件 + 贴回哪条命令」，把撤改动这一步的退路先落地。

**门**（`HEAD=1e073de`，改动都在工作树里）

```
python analysis\gate.py --lane docs        → [gate] lane=docs verdict=green ok=1 exit=0 0 passed 0 failed 0 skipped 2.1s
python analysis\gate.py --lane docs,fast   → [gate] lane=docs,fast verdict=green ok=1 exit=0 1502 passed 0 failed 1 skipped 132.8s
                                             （docs 3.3 s / fast 128.8 s）
```

`fast` 里那 78 条新用例 = 本票 24 条 + 票 07 的 54 条（单跑
`pytest analysis\tests\test_tools_probe.py analysis\tests\test_patch_roundtrip.py -q` → `78 passed`）。

**这条车道抓到了两个真问题，都不是「机器抖」**：

1. `test_relative_mirror_is_resolved_against_the_repo` 原来断言「工作树里没有 `.tmp_x\`」，而本票的补丁
   就落在 `.tmp_x\` —— **判据管得太宽**（仓库里有没有那个目录不归它管）。改成只断言「这一条镜像没留下」。
2. 第一次 `git commit` 被钩子拦下：5 条新用例红，报错里是
   `error: tools/probe_device.py: No such file or directory`。根因是**从钩子里被调用时环境带着本仓库的
   `GIT_DIR` / `GIT_WORK_TREE` / `GIT_INDEX_FILE`** —— 我那些「一次性仓库」的 `git apply` 于是读的是本仓库的
   索引。修法两面：工具在跑 git 前摘掉那一族变量（「在哪儿跑」只由 `--repo` 决定），测试的 `_git()` 也摘
   （不然连 `git init` 都会跑错仓库）。回归用例：`test_inherited_git_dir_does_not_hijack_the_target_repository`
   + 测试侧 `_git_env()`；实测带着 `GIT_DIR=<本仓库>` 跑，24 条照样全绿。

**红 → 绿取证（第一轮：故意把 UTF-16 那道防线写坏）**

```
# ① 写坏：looks_utf16 变成恒 None（UTF-16 的两种形态都失效）
python -m pytest analysis\tests\test_patch_roundtrip.py -q
4 failed, 17 passed in 2.45s
  FAILED ::test_ps_written_patch_is_recognised_by_its_bom
  FAILED ::test_utf16_without_bom_is_recognised_by_the_nul_bytes
  FAILED ::test_decode_refuses_utf16_before_it_touches_anything_and_names_the_fix
  FAILED ::test_apply_refuses_a_utf16_patch_and_leaves_the_worktree_alone

# ② 把这一版（写坏的）放进索引，再把修好的放回工作树，然后**用这个工具自己导出补丁**
git add tools/patch_roundtrip.py analysis/tests/test_patch_roundtrip.py
python tools\patch_roundtrip.py export --out .tmp_x\t10-utf16-guard.patch --path tools\patch_roundtrip.py
补丁    …\.tmp_x\t10-utf16-guard.patch（541 B）
编码    UTF-8 无 BOM；换行 LF（原样）
内容    1 个文件，+0 / -1 行；sha256 c1258db0f7645da7
  撤改动  git checkout -- tools/patch_roundtrip.py

# ③ 撤到坏状态 → 跑红（红尾行）
git checkout -- tools/patch_roundtrip.py
python -m pytest analysis\tests\test_patch_roundtrip.py -q
4 failed, 17 passed in 2.26s

# ④ 贴回 → 跑绿（绿尾行）
python tools\patch_roundtrip.py apply .tmp_x\t10-utf16-guard.patch
检查    git apply --check 通过
贴回    1 个文件 / tools/patch_roundtrip.py
python -m pytest analysis\tests\test_patch_roundtrip.py -q
21 passed in 2.09s
```

**红 → 绿取证（第二轮：把事故本身在 PowerShell 里复现一遍）**

```
# ① 用票面那条手顺导出（`>`，不是 --output）
git diff -- tools/patch_roundtrip.py > .tmp_x\ps-written.patch
首 4 字节 ff fe 64 00    （UTF-16LE BOM）；7,806 B

# ② 原样的痛：git 只说补丁坏了，不说编码
git apply .tmp_x\ps-written.patch
error: No valid patches in input (allow with "--allow-empty")    退出 128

# ③ 同一个补丁交给工具：退 2，工作树一个字节不动
python tools\patch_roundtrip.py apply .tmp_x\ps-written.patch
[环境] 补丁不是 UTF-8：文件头是 UTF-16LE BOM（FF FE）。这是 PowerShell 的 `>` / `Out-File` 干的（PS 5.1 默认 UTF-16）。
修法二选一：① 用 `python tools\patch_roundtrip.py export --out <补丁>` 重新导出 …；② `Get-Content -Raw <补丁> | Out-File -Encoding utf8 <新补丁>`
退出 2

# ④ 走修法②（PS 5.1 的 -Encoding utf8 带 BOM，且整篇 CRLF）
Get-Content -Raw .tmp_x\ps-written.patch | Out-File -Encoding utf8 .tmp_x\ps-fixed.patch
首 4 字节 ef bb bf 64；82 行 CRLF

# ⑤ 撤到坏状态 → 跑红；再用转好的补丁贴回 → 跑绿
git checkout -- tools/patch_roundtrip.py
python -m pytest analysis\tests\test_patch_roundtrip.py -q
6 failed, 17 passed in 3.25s
python tools\patch_roundtrip.py apply .tmp_x\ps-fixed.patch
编码    UTF-8，带 UTF-8 BOM（apply 前剥掉）；换行 去掉 UTF-8 BOM…；换行整篇 CRLF → LF（PowerShell 写的那种）
检查    git apply --check 通过
贴回    1 个文件 / tools/patch_roundtrip.py
python -m pytest analysis\tests\test_patch_roundtrip.py -q
23 passed in 3.03s
```

第二轮的 ③/④ 是这一票真正的收获：**`Out-File -Encoding utf8` 在 PS 5.1 上带 BOM**，而 `git apply`
不剥 BOM —— 所以「修法②」若只照抄文档，会在下一步再撞一次。工具把 BOM 与整篇 CRLF 一起处理掉了，
两条修法都真的能贴回。

**收尾**：工作树干净（`git status --porcelain` 空），`tools/patch_roundtrip.py` 是修好 + 带 BOM 处理的最终版；
`.tmp_x/` 与 `.tmp_pack/` 一样被 `.gitignore` 的 `.tmp*` 覆盖，补丁文件不入库。

# 03: 门与合并钩子钉 seed，随机性改成一条专门的车道

**What to build:** 门绿不绿不再取决于随机掷出的那一局；把"多 seed 覆盖"变成一条跑内核路径的便宜车道，跑在它该跑的地方。

**Touches:** `analysis/gate.py`、`analysis/pre_merge.py`、`analysis/accept_v0.py`、`analysis/seed_matrix.py`（新）、`analysis/reports/seed-matrix.json`（生成物）、`docs/05-测试框架.md`、`analysis/tests/test_seed_{pin,matrix,kernel}.py`（新）

**Blocked by:** 01

**Status:** resolved

## 为什么

`accept_v0` 默认随机 seed。1.0.0 期间：合并钩子补跑的端到端门被随机 seed 撞红两次（其中一次把合并堵死，要集成的人裁决）；收口时界面门跑了 **5 次**才绿，4 次红都是计时判据偶发（双击、`LayoutCount`）。反过来，随机 seed 也确实抓到过两个真缺陷（历史 ST 档位套错年、取 3 位传输副本）—— 所以不是取消随机，是**把它放到能复现的地方**。

## 判据

- [x] 端到端车道与合并钩子补跑的那一步，用**固定 seed**（写死并记在报告里），失败时把 seed 打在失败行上
- [x] 新增一条**种子矩阵车道**：跑 N 个固定 seed（覆盖 <1 元 / 1–10 元 / 100+ / 1000+ 价位的票、含除权票、浅窗口与长窗口），只走内核路径（不点界面），单跑几分钟内
- [x] 种子矩阵车道在收口时跑，读数入库；任一种子红就是真红，不许「重跑一次看看」
- [x] 反证：把矩阵里某个 seed 的预期改坏一处 → 该车道红并点名 seed；改回 → 绿
- [x] 文档：说明哪些门钉 seed、哪些跑矩阵、随机 seed 什么时候还值得用

## 交付证据

实现提交 `bfd31d4`（`03: 门与合并钩子钉 seed，随机性让位给 -lane seeds 种子矩阵`），
合并提交 `f45c806`（`merge: 03 …`，并入 `v1.0-integration` 的 `274db60`，生成物取集成那份，无冲突）；
收票随本文件所在的那条 `03: ` 提交入库。

### 1 钉 seed（三处断链都接上）

```
# 断链：gate._step_argv(accept) 只给 (PY, GATE)（一个 --seed 都不传）
#       gate.run() 只塞 env["JJS_SEED"]，而 accept_v0.run_gate 不读它 → 2208 行 SystemRandom
#       pre_merge.main() 是 gate --lane <lane>（同样不传 seed）
# 接法：一个数一个落点 accept_v0.DEFAULT_SEED = 20261205
#       accept_v0.resolve_seed() 与 gate.effective_seed() 同一口径：--seed > $JJS_SEED > 常量
#       gate.run() 每跑都把解析后的数写进 JJS_SEED；gate.json 记 seed / seed_source / seed_applied
#       失败行带 seed：tail_line() 恒有 seed=…；accept 红时 failures[] 里那行有 seed 与「复现：--seed N」
#       pre_merge.lane_argv() 显式 --seed（合并日志：>>> … --seed 20261205）

$py analysis\gate.py --lane e2e          # 第 1 跑
→ exit=0  verdict=green  40 passed / 0 failed  65.5 s  seed=20261205 HEAD=bfd31d4
$py analysis\gate.py --lane e2e          # 第 2 跑（同一条命令）
→ exit=0  verdict=green  40 passed / 0 failed  64.6 s  seed=20261205 HEAD=bfd31d4

# 两跑 accept_v0.json 对照（.tmp_seed/cmp_e2e.py）
run1: {"seed": 20261205, "ok": true, "steps": 40, "passed": 40, "digest": "cfd9c1aeb34db209"}
run2: {"seed": 20261205, "ok": true, "steps": 40, "passed": 40, "digest": "cfd9c1aeb34db209"}
seed 相同: True    步骤状态逐条相同: True
```

`--seed` 显式覆盖仍成立（人工探索）：

```
$py analysis\gate.py --lane seeds --seed 999
→ [gate] lane=seeds verdict=green … seed=999 HEAD=bfd31d4      （gate.json: seed=999 / source=--seed）
```

### 2 种子矩阵车道 `--lane seeds`（新）

8 只固定 seed，只走内核路径（`python -m juejinshu serve` → `/api/snapshot` → `train.start` → 读回 `session`，
**不起 Edge、不做 CDP**），清单写死在 `analysis/seed_matrix.py::CASES`，读数落 `analysis/reports/seed-matrix.json`：

```
$py analysis\gate.py --lane seeds
→ exit=0  verdict=green  8 passed / 0 failed  6.5 s  seed=20261205

[seeds] seed=20261205 b10_100   long    313 根  sh603777  ✓  seed=20261205 钉住了：GP84055473｜b10_100｜long 313 根｜14.5 元｜窗口内跨除权 0 次
[seeds] seed=248      lt1       shallow  60 根  sh600261  ✓  seed=248 钉住了：GP46275504｜lt1｜shallow 60 根｜0.48 元｜窗口内跨除权 0 次
[seeds] seed=317      lt1       long    313 根  sz300237  ✓  seed=317 钉住了：GP97823082｜lt1｜long 313 根｜0.95 元｜窗口内跨除权 2 次
[seeds] seed=6        b1_10     shallow  60 根  sz000026  ✓  seed=6 钉住了：GP49255033｜b1_10｜shallow 60 根｜6.2 元｜窗口内跨除权 1 次
[seeds] seed=7        b1_10     long    313 根  sz002247  ✓  seed=7 钉住了：GP59479338｜b1_10｜long 313 根｜1.97 元｜窗口内跨除权 1 次
[seeds] seed=55       b100_1000 long    313 根  sh688202  ✓  seed=55 钉住了：GP51039798｜b100_1000｜long 313 根｜180.44 元｜窗口内跨除权 1 次
[seeds] seed=212      b100_1000 shallow  60 根  sz000596  ✓  seed=212 钉住了：GP04444245｜b100_1000｜shallow 60 根｜239.91 元｜窗口内跨除权 0 次
[seeds] seed=1876     ge1000    long    313 根  sh600519  ✓  seed=1876 钉住了：GP31801846｜ge1000｜long 313 根｜1655.28 元｜窗口内跨除权 2 次
[seeds] 8/8 绿（8 个 seed、5 档价位、含除权 5 只、浅窗口 3 / 长窗口 5）｜6.3 s
```

- 第一行就是门钉的那只 seed（`20261205`）：`e2e` 开不起来的话矩阵先红，不用等 80–110 s 的浏览器门；
- `--lane full` 现在带这一步（排在 `docs` 后面，7 s；红了不必等到 8 分钟后的 `accept`）——
  「收口时跑」写在车道里，不靠人记得手补；
- 两种「没跑成」分开出口：四跳都找不到库 → 跳过（`skipped: true`、退 0、`cases` 空）；
  **显式 `--lib` 指错** → 退 2（`python analysis\seed_matrix.py --lib .tmp_seed\nope` 实测 exit=2），
  不许让一个打错的路径静默变成一条绿。

### 3 「任一种子红就是真红，不许重跑一次看看」

- 判据原文进报告（`seed-matrix.json` 的 `policy` 字段），模块里**没有重试分支**：
  `test_each_seed_is_run_exactly_once_even_when_one_is_red` 用假 runner 数调用次数
  （每个 seed 恰好一次、顺序即表序）；
- 种子矩阵 vs 门的分工：门钉一个 seed（可复现），覆盖交给矩阵（8 局），红了照 `seed=` 单跑 `--only` 是诊断。

### 4 反证（改坏一处预期 → 红并点名 seed → 改回 → 绿）

```
$py tools\patch_roundtrip.py export --out .tmp_seed\break-ge1000.patch --path analysis/seed_matrix.py
→ 620 B / sha256 3255f9fa718c5921（CASES 里 1876 那一行的价位档 ge1000 → lt1）

改坏后：$py analysis\gate.py --lane seeds
→ exit=1  verdict=red  7 passed / 1 failed  6.6 s
  [seeds] seed=1876 lt1 long 313 根 sh600519 ✗ seed=1876 价位档不对：清单说这一行该是 lt1，
          抽到的 sh600519（1655.28 元）落在 ge1000 —— 这一档没人覆盖了
  [seeds] 注意：固定清单自己就不覆盖票面那几档：价位档 ge1000（1000 元以上）
  gate.json: failures[0] = {"lane": "seeds", "test": "seed=1876", "detail": "lt1｜seed=1876 价位档不对：…"}

改回（git apply -R 同一份补丁，工作树回到 HEAD 字节）后：$py analysis\gate.py --lane seeds
→ exit=0  verdict=green  8 passed / 0 failed  6.5 s（seed=1876 ge1000 ✓）
```

### 5 用例与门

```
$py -m pytest analysis/tests/test_seed_pin.py analysis/tests/test_seed_matrix.py \
        analysis/tests/test_seed_kernel.py -q
→ 29 passed（3.8 s；含 2 条真起内核的用例：seeded 假名 = 域层算出来的那一局，换 seed 就换局）

$py analysis\gate.py --lane teeth        # 门自己改过（gate.py / accept_v0.py / pre_merge.py）
→ exit=0  verdict=green  373 passed / 0 failed  24.6 s（selfcheck 4.7 s + 19.7 s）

$py analysis\gate.py --lane docs
→ exit=0  verdict=green  2.2 s

$py analysis\gate.py --lane fast
→ exit=0  verdict=green  2009 passed / 0 failed / 5 skipped  210.4 s（并行期实测；提交钩子那次 200.0 s）
  注：`JJS_SEED=20261205` 现在会进每一条车道的子进程 env，全量快用例一条没翻红（下面「已知偏差」有交代）
```

### 6 合并后补测（并入 `v1.0-integration` 的 `274db60` 之后，HEAD `f45c806`，工作树干净）

```
$py analysis\gate.py --lane docs   → exit=0 2.2 s  dirty=0
$py analysis\gate.py --lane seeds  → exit=0 verdict=green 8/8 7.0 s
$py analysis\gate.py --lane e2e    → exit=0 verdict=green 40/40 65.6 s  seed=20261205
analysis/reports/accept_v0.json: "seed": 20261205；gate.json: seed=20261205 / seed_source=pinned / seed_applied=true
```

**已知偏差**

1. `analysis/tests/test_gate_plan.py` 动了一行（`full` 的步骤列表里加了 `seeds`）。它在写作用域之外，
   唯一的替代是「矩阵不进 `full`、靠人记得手补收口那一跑」—— 那与票面判据 3 相反，所以选了这个一行改动；
   本批次没有别的票碰这个文件（01/02/05 的作用域都不含它），不构成合并冲突。
2. `AGENTS.md` 的门表没加 `--lane seeds` 这一行（不在写作用域）。`docs/05` §2/§3.1 是这条车道的真值。
3. `--lane fast` 的 200–210 s 是并行期实测（BRIEF §3 已写明 200–250 s 正常），与 `docs/05` 表里的
   100 s 不是同一回事；表里的数字按 AGENTS「只在收口提交里更新一次」留给收口那趟。

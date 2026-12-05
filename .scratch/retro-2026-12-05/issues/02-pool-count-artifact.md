# 02: 训练池只数改由入库生成物驱动，文档门不再现算活库

**What to build:** 文档里写的训练池只数，与一份**入库的生成物**比；资源库怎么变都不再让文档门随机红绿。

**Blocked by:** None (can start immediately)

**Status:** resolved

**Touches:** `tools/pool_build.py`、`analysis/check_docs.py`、`analysis/pool-counts.json`（新建）、
`docs/09-数据质量.md`、`docs/01`/`docs/04`/`GLOSSARY.md` 的池子数字那一行、`analysis/tests/test_pool_counts.py`（新建）、
`analysis/tests/test_pool_numbers.py`（改判据的信源，见「已知偏差」）

## 为什么

文档门第 12 条现在"读不到 `pool.json` 就现算"。1.0.0 回填期间池子数从 2,632 一路涨到 3,546，于是这条判据对**每一个工作树**都红，全队的提交被它堵住，只能靠"只在这一条上 `--no-verify`"的临时授权过去。

## 判据

- [x] 池子生成工具把只数与排除清单写成**入库的生成物**（报告形态，随代码一起提交），并记录它是在哪个库状态上算出来的
- [x] 文档门只跟生成物比；生成物缺失时**红并指路**（"先跑一次池子生成并提交那一份"），不再现场重算
- [x] 资源库变化不会让文档门自己变红：造一份旧生成物 + 改库 → 门仍按生成物判；重跑生成物 → 门跟着新数
- [x] 三处池子说法（功能对照表 / 口径速查 / 术语表）与生成物一致；第 12 条的失败文案仍给出"改成几"
- [x] 反证：把某一处文档的数改错一位 → 门红并点名文件与行；改回 → 绿
- [x] 文档：说明"池子数只有一个真值、它由谁生成、什么时候要重跑"

## 落点

- `tools/pool_build.py`：算一次池子，写两份 —— 运行期 `pool.json`（产品抽票用，行为不变）与
  **入库的** `analysis/pool-counts.json`。生成物记 `pool.count` / `pool.codes_sha256` /
  `excluded.count` / `excluded.by_reason` / `excluded.items`（代码 → 原因）、`latest_trade_day`、`generated_at`，
  以及 `library` 段（路径、`meta.json` 的 `built_at`、`coverage.db` 的字节数与 sha256、
  `stocks.json` / `meta.json` / `progress.jsonl` 的 sha256、`progress.jsonl` 行数）。
  同一版库连跑两次字节一致（`generated_at` 沿用旧戳）；`--check` 两份都比，一致才退 0；`--artifact` 可改位置。
- `analysis/check_docs.py`：`pool_size()` / `pool_excluded()` 只读生成物（**不读** `cache/pool.json`、
  **不**现算活库）；第 12 条抽成 `check_pool_counts(root)`，生成物不在 / 坏了 → 红并在修法里写
  「先跑 `python tools\pool_build.py` 并把生成的那份提交（`git add analysis/pool-counts.json`）」。
- `analysis/pool-counts.json`：**不放 `analysis/reports/`**（那里 `merge=ours`，并行树会静默取旧那份）。
- 三处文档与 `docs/09` §7：数字改成生成物的实测值（3,546 / 排除 243），并写清「谁生成、谁读、
  什么时候重跑、红了怎么办」。`docs/01` 那一行原来的 `→` 是 `POOL_SKIP` 的历史标记，会把整行跳过 ——
  改成「`stocks.json` 3,789 只，其中训练池 3,546 只」，三处才真正在扫描面上。

## 交付证据

- `python tools\pool_build.py` → 池子 **3,546** 只 / `stocks.json` 3,789 只 / 排除 **243** 只
  （`minute_truncated` 237、`minute_missing` 6）/ 最新交易日 `20260227` / 库 `meta.json` `built_at=2026-12-05T05:02:19`
  / `coverage.db` 331,096,064 B sha256 `ba3eb47f…2a920ae9` / 生成物 9,412 B（退出码 0）；
  `python tools\pool_build.py --check` → 两份都与现算一致（退出码 0）。
- `python -m pytest analysis/tests/test_pool_counts.py -q` → **11 passed**（0.6 s）。
- `python -m pytest analysis/tests/test_pool_numbers.py analysis/tests/test_pool_counts.py analysis/tests/test_gen_tools_write.py -q`
  → **29 passed**。
- `python analysis\check_docs.py` → **446 条检查**，全绿（退出码 0；改前 444，多的两条是排除数说法与它的汇总）。
- `python analysis\gate.py --lane docs` → green 2.7 s（`ok=1 exit=0`）；`--lane teeth` → **313 passed** / 21.4 s；
  `--lane fast` → **1943 passed / 0 failed / 3 skipped** / 221.8 s。提交钩子 `docs,fast` 在 `92027e0` 上绿（257.5 s）。
- 反证（真树、用 `tools\patch_roundtrip.py` 往返）：把 `GLOSSARY.md:65` 的 `3546` 改成 `3547` →
  `[NO] 第12条 GLOSSARY.md:65 的池子数字 = 3546 → 修法：把这一行的 3547 改成 3546（analysis/pool-counts.json 的实数…）`
  + 汇总一条，退出码 **1**；`git checkout -- GLOSSARY.md` → `patch_roundtrip.py apply <补丁>` 贴回 → 446 条 / 退出码 **0**。
- 「库变了不影响门」的机械证据：`test_the_library_moving_on_does_not_move_the_gate_until_the_artifact_is_rebuilt`
  （旧生成物 + 换一个库 → 门仍绿；重跑生成物 → 门红并点名「改成 119」）、
  `test_the_docs_gate_reads_the_count_from_the_artifact_not_the_runtime_copy`（`cache/pool.json` 写成 2 只，
  门仍按生成物判）、`test_a_missing_artifact_is_red_and_points_at_the_generator`、
  `test_the_three_doc_places_are_on_the_scan_surface_and_agree_with_the_artifact`。
- 提交：`92027e0`（本票实现 + 生成物 + 三处文档 + `docs/09` §7），收票提交紧随其后。

## 已知偏差

- 动了 `analysis/tests/test_pool_numbers.py`（派单写的作用域只列了新增的 `test_pool_counts*.py`）：它有三条用例
  直接把 `cache/pool.json` 当成"生成物"，判据的信源一改就必然红。改动是：新增一个 `_artifact()` 造生成物的夹具，
  两条用例改成读 `analysis/pool-counts.json`（并断言 `cache/pool.json` **不再**是信源），其余用例一字未动。
  没有别的票占这个文件。
- `analysis/reports/gate.json` 是跑门留下的生成物（`merge=ours`），按约定没进本票提交。

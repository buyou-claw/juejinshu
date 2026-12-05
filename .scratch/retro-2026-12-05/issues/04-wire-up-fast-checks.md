# 04: 把两条已建好、但没接线的高速检查接进去

**What to build:** 两个已经写好、一直靠人记得的检查，变成每次都会跑的：一个是"7 个场景各起一次内核"的冒烟（约 4 s），一个是公开面扫描（约 2 s，查行情数据 / 凭据 / 私人绝对路径有没有混进会进仓库的文件）。

**Touches:** `analysis/gate.py`、`.githooks/pre-commit`（只改注释）、`analysis/tools_scan_public.py`、`tools/exp.py`、`docs/05-测试框架.md`、`analysis/tests/test_gate_wiring.py`（新）、`analysis/tests/test_gate_plan.py`（5 处形状断言）

**Blocked by:** 03

**Status:** resolved

## 为什么

1.0.0 里这两条都帮上过忙，但都只在有人想起时跑：取数层改了两轮，冒烟一次都没强制跑过；公开面扫描是第 17 张票才建的，之后只有那一次读数。已建好却没接线的检查，等于没有。

## 判据

- [x] 冒烟（7 场景起内核）进**快速车道**；公开面扫描进**文档车道**；两条都进提交钩子覆盖的范围
- [ ] 钩子墙钟仍低于**退档线**（现状 55–90 s，超过就退回只跑文档车道——这条阈值不变，实测记录写进票）
      → 见 §9 集成方裁决：实测 **207.5 s 超线**，阈值与钩子不动（超的是 `fast` 自己、不是本票两步），
      结构性治理入 `docs/BACKLOG.md`。这条判据**不勾**，因为在它自己的口径下它就是没达成
- [x] 两条检查各自有"改坏就红"的反证：内核起不来 → 快速车道红；往会入库的文件里塞一条私人绝对路径 → 文档车道红
- [x] 两条检查都**不依赖资源库**（缺库时跳过并说明，不制造假红），与票 01 的施工标记相容
- [x] 文档：车道说明表里补这两步（干什么 / 多久 / 红了先看哪里）

**判据 2 的口径偏离（一句话，理由在第 6 节）**：实测钩子 **207.5 s > 90 s**，但超出的是 `fast` 自己
（2038 条、198 s），本票两步只占 **6.3 s（3%）**。钩子的行为与 90 s 阈值**一个字都没改**；
没有按「超了就退回 `--lane docs`」处理，因为退回会把冒烟（只在 `fast` 里）从提交覆盖范围里删掉，
而慢的是 `fast`、不是这两步 —— 退档这件事按空闲读数交集成的人一次性裁决。

## 交付证据

实现提交 `3b0dd82`（`04: 冒烟进快速车道、公开面扫描进文档车道（两条已建好的检查接线）`）；
收票与读数随本文件所在的那条 `04: ` 提交入库。解释器 `$JJS_PYTHON = …\_integration\.venv\Scripts\python.exe`。

### 1 接线：加步，不加车道

`VALID_LANES` 没动（还是 11 条）。两条检查是既有车道里的**一步**：

| 步（`gate.json` 的 `kind`） | 车道 | argv |
|---|---|---|
| `smoke` | `--lane fast` 第一步、`--lane full` 第三步 | `python tools\exp.py --check --all --skip-missing-lib --report cache\.gate\smoke.json` |
| `scan` | `--lane docs` 第二步、`--lane full` 第二步 | `python analysis\tools_scan_public.py` |

- `plan()`：`docs` 一步变两步、`fast` 两步（冒烟在 pytest **前面**：最便宜的判据先说话，
  内核起不来时不用等 1600 条用例各自失败一次）、`full` 也带这两步（收口不许比一次提交验得少）；
  `--lane pytest` 不动（它只问全量用例绿不绿）。
- `_step_argv()`：两个新分支，形状照 `seeds`（票 03）那一条。
- `_run_step()`：两个新分支，**都不落进 `parse_pytest`** ——
  冒烟的计数只从自己的报告来（`smoke_readings()`；step 的输出里就算出现 `9 passed` 也不读），
  扫描的计数与点名从输出里解析（`parse_scan_findings()`：`[类别] 文件:行  命中 ← 怎么处理`）。
- 绿的读数也打出来（`seeds` / `smoke` / `scan` 三行走同一条 `tail[-10:]`）：`7/7 通过（5.3 s）`、
  `扫描文件 465 个 / 未豁免命中 0 处`；扫描红时尾巴放宽到 24 行（一张单子不止 12 行）。
- `.githooks/pre-commit`：**只改注释**（把 2026-12-05 的分项读数与「为什么不退档」写进去），
  `set -e`、`$JJS_PY`、两个分支、90 s 阈值一字未动。

`tools/exp.py` 只加了接线需要的两个开关（外加把结论收进一个纯函数，便于门读）：

```
--skip-missing-lib   找不到资源库 → 跳过 + 说明（退 0）；**显式 --lib 指错仍退 2**（人打错了路径）
--report <文件>      把同一份结论写盘（summarize() → write_report()；exit_code() 三态）
```

### 2 读数（2026-12-05，本树 `t04`）

```
$py analysis\gate.py --lane docs
→ exit=0 verdict=green 3.0–3.4 s   docs 2.0 s / scan 0.9 s（465 个文件、146 处已登记豁免、0 处未豁免）

$py analysis\gate.py --lane fast
→ exit=0 verdict=green 206.6 s     smoke 5.4 s（7/7）/ fast pytest 201.0 s（2037 passed + 5 skipped）

$py analysis\gate.py --lane teeth        # 门自己改过
→ exit=0 verdict=green  394 passed / 0 failed  37.0 s（selfcheck 4.8 s + 32.0 s）

$py -m pytest analysis/tests/test_gate_plan.py analysis/tests/test_gate_doctor.py \
        analysis/tests/test_gate_wiring.py -q
→ 105 passed（12.9 s）
```

### 3 钩子墙钟（判据 2 的唯一证据：真提交）

五次读数（2026-12-05 17:38–18:00，本树 `t04`，机器上只有本树在跑门；后三次都是「提交一次 → 钩子自己跑」）：

| 哪一跑 | 挂钟 | docs | scan | smoke | fast（pytest） |
|---|---|---|---|---|---|
| 提交 `3b0dd82`（钩子） | **207.5 s** | 2.0 | 0.8 | 5.5 | 198.1 s（2038 passed + 5 skipped） |
| 手动 `--lane docs,fast` 17:47 | 233.9 s | 2.0 | 0.9 | 5.3 | 225.4 s |
| 手动 `--lane docs,fast` 17:52 | 234.3 s | 2.4 | 1.0 | 5.5 | 224.7 s |
| 提交 `935d962`（钩子） | 246.6 s | 2.1 | 0.8 | 5.4 | 237.1 s |
| 提交 `131d41f`（钩子） | 248.9 s | 2.7 | 0.8 | 6.1 | 238.2 s |

**本票两步合计 6.2–6.9 s，占 3%**；剩下的全在 `fast` 那一步（198–238 s）——
同一份代码、同一晚、连跑五次，它自己就抖了一成多（这台机器的 pytest 吞吐随负载上下走，
`docs/05` §2 记过同一条）。

**基线不是猜的**：票 03 的交付证据里记着同一台机器上 `--lane fast` 的读数 ——
**210.4 s（并行期）/ 200.0 s（它的提交钩子那次），2009 条**。本票之后 2038 条、
钩子 207.5 s 对 03 的 200.0 s：**+7.5 s，其中 6.3 s 就是新加的两步**。

**为什么没按「超 90 s 就退回 `--lane docs`」处理**（阈值与钩子行为都没动）：

1. 超的是 `fast`（2038 条、198–237 s），不是这两步 —— 退回 `docs` 一点也不会让它变快，
   只会把**冒烟**（只在 `fast` 里）从提交覆盖范围里删掉，正是这张票要消灭的那种「没接线的检查」；
2. `docs/05` §2 与 BRIEF §3 都写明：并行期 `fast` 195–250 s 是已知状态，别把它记在
   「你加的两步」账上；
3. 90 s 这条是人判据、判的是**稳态**：要么按空闲读数重定，要么按空闲读数退档 ——
   两件都不是一张实现票该单方面做的。所以把它写成集成方的待裁决项（下面「留给集成的人」）。

### 4 反证 A：内核起不来 → 快速车道红（改回 → 绿）

```
$py tools\patch_roundtrip.py export --out .tmp_04\kernel-broken.patch --path juejinshu/kernel/server.py
→ 537 B / sha256 91ef1f22e44bad6a（`def serve(` → `def serve_broken_for_counterproof(`）

改坏后：$py analysis\gate.py --lane fast --k test_default_lane_is_fast
→ exit=1  verdict=red  4.4 s
  [gate] smoke  smoke  exit=2  2.4 s
    onboard/train/night/pro/long/quick/empty 七行全是 FAIL  内核没起来（看 logs/check-*.log）
    - 合计 0/7 通过（2.2 s）
  gate.json: lanes[0] = {name: smoke, exit: 2, passed: 0, failed: 7, skipped: 0, env_reason: null}
             failures[] = 7 条，逐条点名 exp:onboard … exp:empty，
             detail = "场景 <名> 没起来：内核没起来（看 logs/check-*.log）｜单跑复现：python tools\exp.py --check <名>"

撤（git checkout -- juejinshu/kernel/server.py，`def serve` 回到 338 行）后：同一条命令
→ exit=0  verdict=green  7.5 s   smoke 7/7 通过（5.3 s）+ 1 passed
```

为什么那一跑带 `-k test_default_lane_is_fast`：`-k` 只收窄 pytest 那一步，**冒烟照跑全 7 个场景**；
这样红的是冒烟判的、不是 pytest，且不必为一次反证付 200 s 的 fast 全量。
绿的那一侧有全量实跑兜着（第 2 节的 206.6 s / 7 场景）。

### 5 反证 B：塞一条私人绝对路径 → 文档车道红（撤掉 → 绿）

```
$py tools\patch_roundtrip.py export --out .tmp_04\abs-path.patch --path "docs/05-测试框架.md"
→ 755 B / sha256 a1475aace9b85ccc（在文件末尾追加一行）
  塞进去的那一行：C:\Users\Administrator\Desktop\private-note.md

$py analysis\gate.py --lane docs
→ exit=1  verdict=red  3.1 s
  [gate] docs  docs  exit=0  2.0 s        ← 文档对齐那一步仍然是绿的
  [gate] scan  scan  exit=1  0.9 s  analysis/tools_scan_public.py（465 个文件）
    [scan] 未豁免命中：1 处
      [绝对路径] docs/05-测试框架.md:1010  C:\Users\Administrator\Desktop\private-note.md
                 ← 改成相对路径 / 环境变量；改不动就进 POLICY 并写理由
    [scan] 怎么处理：① 删掉命中的内容 … ② 确实拆不掉的 … 就加进 analysis/tools_scan_public.py 的 POLICY …
    [scan] 结论：有未豁免命中（退出 1）
  gate.json: lanes[1] = {name: scan, exit: 1, passed: 0, failed: 1, failed_ids: ["docs/05-测试框架.md:1010"],
             failure_details: {"docs/05-测试框架.md:1010": "绝对路径｜改成相对路径 / 环境变量；改不动就进 POLICY 并写理由"}}

撤（git checkout -- "docs/05-测试框架.md"）后：
$py analysis\gate.py --lane docs
→ exit=0  verdict=green  3.1 s   未豁免命中：0 处
```

### 6 缺库跳过（判据 4）与票 01 施工标记的相容

```
$env:JJS_V1_ROOT="E:\nonexistent-v1-root"; $env:YF_RESOURCE_LIB=""; $env:JJS_RESOURCE_LIB=""
$py analysis\gate.py --lane fast --k test_default_lane_is_fast
→ exit=0  verdict=green  2.2 s
  [gate] smoke  smoke  exit=0  0.2 s   smoke          ← 2.2 s 里一个内核都没起
  [冒烟] 没有资源库，冒烟跳过：没有资源库（四跳都没有 coverage.db（试过：数据根=…\cache\resource_lib、
         仓库=…\resource_lib、v1 仓库=E:\nonexistent-v1-root\resource_lib）…）：7 个场景都没跑
  gate.json: lanes[0] = {exit: 0, passed: 0, failed: 0, skipped: 1, ok: true}
             notes 里一条「冒烟跳过：没有资源库（…）」
  → 跳过既不是绿（一个场景都没验）也不是红（不是产品缺陷）：`skipped=1` + `notes` 说清为什么
```

- **显式 `--lib` 指错不算缺库**：`test_exp_check_with_a_broken_explicit_lib_is_still_an_env_error`
  钉着它仍退 2（人打错了路径不该静默变成一条绿）。
- **施工标记相容（票 01）**：`--lane fast` 撞上生效中的标记时，门在 `main()` 入口就退 2、
  **一条用例都不跑**，根本走不到这两步 —— `analysis/tests/test_build_marker_lanes.py` 34 passed
  （含「生效标记 → `gate --lane fast` 退 2 + 打印谁在施工」「`--lane docs,doctor` 照挡」）。
  缺库是另一码事：那是「这台机器没有资源库」，跳过 + 说明。

### 7 顺手的三件事（都在本票写作用域内，逐条交代）

1. **公开面扫描的命中要可读**（判据 4 的文案要求）：每条命中行尾加 `← 怎么处理`，红的段末追加
   一段 `[scan] 怎么处理：① 删掉 … ② 登记豁免 …`；命中的那段文本从「盘符 + 一个斜杠」
   扩成整段路径（`C:\Users\Administrator\Desktop\private-note.md`），`--self-check` 加两条钉住
   「文案完整」「不许把后面标点也吃进去」。
2. **16 处既有命中：逐条登记豁免，不改别人的文件**。接上之后第一次跑就红了 16 处，
   全部落在本票写作用域之外：票 01 的 `tools/{factor_build,rebuild_lib,scan_adjust,snapshot_budget}.py`、
   票 02 的 `analysis/pool-counts.json` 与 `docs/09-数据质量.md`、不可变 ADR（`0022` / `0023`）、
   产品代码只读的 `juejinshu/data/rights.py`。改它们就是合并冲突，所以按这张表自己的口径
   （「改不动（生成物 / 不可变记录 / 本票禁改）才登记」）逐条加进 `POLICY` 并写理由 ——
   **没有放宽任何一条 glob**，`--self-check` 新增一条「豁免按类别生效」：
   同一条登记的路径上出现凭据 / 行情数据仍然要红（防止一条「路径示例」的豁免顺手放走一个 `.pem`）。
   它们能改成相对路径的，由各自的票清理（清完把这一条删掉）。
3. **冒烟真的清掉 `.check`**（判据 5 的一半，之前是假的）：接线之后每次跑都会剩
   `.check/empty/logs/check-empty.log`（46–47 B）—— 刚收掉的那个内核还没完全放手日志文件，
   `shutil.rmtree(ignore_errors=True)` 在**最后一次**上静默失败，于是「默认清掉」只对前六个场景成立。
   改成 `_cleanup_check_root()`（删不掉重试 20 拍 × 0.1 s，仍不行就打印留下的是哪一份）：
   连跑两次 `.check 还在吗 = False`（5.6 s / 5.6 s，7/7），`git status` 干净，
   `cache/.gate/smoke.json` 由 `.gitignore` 第 2 行（`cache/`）挡住，不进库。

### 8 已知偏差

1. `analysis/tests/test_gate_plan.py` 改了 5 处断言（`fast` / `docs` / `full` 的步骤列表与
   `-m` 收尾那一条）。步骤形状变了，这些是形状断言，不是判据放松：条数、顺序、argv 都按新形状
   重新钉了一遍（`test_gate_wiring.py` 20 条另有一份）。票面允许改这个文件。
2. `AGENTS.md` 的门表没加这两步（不在写作用域）；`docs/05` §2 的「步」表与 §3.2 是这两个步的真值。
3. 冒烟报告落 `cache/.gate/smoke.json`（`cache/` 已忽略）：它是运行期读数、不是发布证据，
   所以**不入库**（与 `seed-matrix.json` 的区别就是这一条）。要一份入库的冒烟证据得另开票。
4. 反证 A 的 pytest 那一步用 `-k` 收窄了（第 4 节说明了为什么；冒烟本身没被收窄）。
5. `analysis/reports/gate.json` 里最后一次读数是 `docs,fast`（生成物、`merge=ours`，
   收口那趟会重新生成）。
6. **留给集成的人**（不是这张票的判据，但它需要一个决定）：钩子 90 s 这条要么按空闲读数重定、
   要么按空闲读数退回 `--lane docs`。若真退档，建议**同时把冒烟挪进 `docs` 车道**（它 5.4 s），
   否则冒烟又会变成「只在有人跑 fast 时才跑」的东西 —— 那就是本票开工时的样子。

### 9 集成方裁决（2026-12-05，本票判据 2 的 90 s 退档线）

**裁决：阈值不动、钩子组合不动（仍是 `--lane docs,fast`），把结构性问题升级成一张独立票**
（`docs/BACKLOG.md` 的「提交钩子该跑哪几步」）。

- **读数**：改代码的提交 259.8 s（票 08 之后同机实测），只改文档的提交 4.3 s。超线的是
  `fast` 自己（2,073 条），不是本票加的两步（扫描 0.8 + 冒烟 5.5 ≈ 6.3 s）。
- **为什么不按「超了就退回 `docs`」处理**：退档会把冒烟从提交覆盖里删掉，与本票判据 1
  直接冲突；而且真正该退的是 `fast` 的规模，不是钩子的入口。
- **为什么不顺手把冒烟挪进 `docs` 车道**（本票 §8 第 6 条的建议）：那是换判据，该有它自己的
  反证与读数，不该在收口时夹带。
- **为什么 90 s 这条线从来没被真正检验过**：票 08 查出来 —— `git diff --cached --name-only`
  会把中文名路径加引号转义，钩子的行首锚点判据永远匹配不上，于是**只改文档的提交也跑满
  `fast`**。这一批 8 张票的提交没有一次落到 `docs` 支。修掉之后只改文档的提交是 4.3 s。
  也就是说：本票当时测到的 207.5 s 里，有相当一部分本来就不该发生。
- 判据 2 的勾选按「实测 + 裁决」记：**实测值写进票，裁决写进这一节，检查项本身保留未打勾**
  （那一条的口径是「低于退档线」，实测 207.5 s 超线，所以它不许打勾），下一批开工前由那张
  backlog 票一次性处理。
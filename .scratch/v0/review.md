# v0 代码评审记录（基线 `d42f3bb`）

> 对象：`git diff d42f3bb..v0-integration`。评审起点是 `v0-integration @ c84bc48`（01:00:20），
> 收笔时 tip 已是 `9873226`（08:11:55）——**评审期间集成分支又前进了 13 个提交**（见 §6）。
> 所有结论都标了它属于哪个 SHA；凡是运行期间 checkout 被改写的测量，按证据作废（§6）。
>
> 按 `code-review` 的两轴（Standards / Spec）分头核，并排报告（§4）。**没有重跑 `accept_v0`**
> （70–115 s 且会改写 `analysis/reports/accept_v0.json`），沿用仓库里的报告 JSON。
>
> 前一轮评审（`c84bc48`）的 2 blocker + 7 non-blocker 已被 9 个提交修掉（`0dc0db0` … `c112abc`），
> 逐条对照见 §5；原文我逐字留在本文件末尾的附录里。本文不重复列已修项。

## 1 结论

**可以收 v0 的代码与规格实现，但要先修 2 条 blocker**——两条都不是产品缺陷，而是
「**声明与证据对不上**」：提交前缀的规矩两处文档互相打架（`issue-tracker.md` 说未定、
`docs/03` 说已定稿，44/148 条手写提交不合规），以及**门的「全绿」没有钉在 SHA 上**——
我在稳定树 `c84bc48` 上实测到一次红（`1 failed, 986 passed, 1 skipped`），
而这条用例单跑必过，是 4 Hz 重绘把点击插队掉的时序竞态。

规格侧（`docs/00` §6 七条）我逐条核过的都对得上；Standards 侧的代码面（分层、画线禁令、
理由单源、11/15 列口径、主题 token、`cache/` 不入库）全部守住。**blocker 2 条。**

## 2 必须修（blocker）

### B1 提交前缀：两处文档互相打架，44 条手写提交不合已定稿的格式

- **违反**：`AGENTS.md` #1「文档先于代码」/#2「表与实现各说一套」的同类病——这里是
  **文档与文档各说一套**；`docs/03` §12 已把格式定稿，`docs/agents/issue-tracker.md`
  却还写着「未定」。
- **证据**：
  ```
  $ (Get-Content docs\agents\issue-tracker.md)[21]
  - 分支与提交：一张票一个 `ticket/<NN>-<slug>` 分支；提交信息前缀等本仓库的规矩定稿后补在这里

  $ (Get-Content docs\03-实现架构与接口契约.md)[373]
  - 提交信息：`<NN>: <做了什么>`（本仓库定稿，替代 v1 的「依据来源」标签）。
  ```
  而 `git log d42f3bb..9873226 --format=%s` 共 148 条，**61 条不合 `<NN>: `**，其中 44 条是
  手写（`v0: …` 17、`merge: <NN> …` 15、`accept_v0: …` 3、`评审 …` 1、其他 8），
  另 17 条是 git 自生成的 `Merge branch …`（可不算）：
  ```
  $ $all=git log d42f3bb..HEAD --format="%s"; $bad=$all|?{$_ -notmatch '^\d{2}: '}
  total=148 nonconforming=61 handwritten=44
  ```
  44 条前缀里至少有 4 种约定在并行使用（`<NN>:` / `v0:` / `merge:` / `评审`），
  而唯一被文档写下来的只有第一种。
- **最小修法**：把**实际**在用的约定一次写进 `issue-tracker.md:22` 与 `docs/03:374`，
  例如「票内实现 `<NN>: …`／文档与契约 `v0: …`／评审修复 `评审 <编号>: …`／合并
  `merge: <NN> …`」，并注明**历史不回填**（改写 148 条提交的代价远大于收益）。
  这样下一位 agent 不会照 `issue-tracker.md` 读到「未定」各写各的。

### B2 门的「全绿」没钉在 SHA 上；稳定树实测到一次红（时序竞态）

- **违反**：`AGENTS.md` #7「跑过的才算数」、`docs/03:369`（`run_tests.py` 判据 = 「退出码 0，全绿」）、
  `docs/00` §6 末句「全绿 = v0 完成」。
- **证据 ①（有效测量：运行期间无并发提交）** 在 `c84bc48` 上跑全量，**红**：
  ```
  $ git log --pretty='%h %ad %s' -1 c84bc48      # 01:00:20，下一次提交在 02:36:38
  c84bc48 01:00:20 accept_v0: 集成分支上复跑一次（seed=1962938633，全绿 39/39，70 s）

  $ python analysis\run_tests.py -q
  FAILED analysis/tests/test_note_ui.py::test_clicking_the_same_marker_again_folds_it
  analysis\tests\test_note_ui.py:167: AssertionError
  1 failed, 986 passed, 1 skipped in 336.15s
  ```
  同一条用例单跑必过、整文件连跑两次全过 → 是竞态不是产品必错：
  ```
  $ python -m pytest analysis/tests/test_note_ui.py::test_clicking_the_same_marker_again_folds_it -q
  1 passed in 4.01s
  $ python -m pytest analysis/tests/test_note_ui.py -q     # 连跑两次
  11 passed in 15.19s / 11 passed in 13.99s
  ```
  机理：`analysis/tests/test_note_ui.py:166` 的 `app.click("chart.marker")` →
  `analysis/cdp.py:232-243` **先读一次 `_rect()`，再连发 `mouseMoved/mousePressed/mouseReleased`
  三次事件**；而页面每 250 ms（4 Hz）整屏重绘，标记盒子的位置在这中间可能已经变了，
  按下就落在空处。失败断言是 `test_note_ui.py:167` 的 `wait_until(_note is not None, timeout=8)`。
- **证据 ②（无效测量，按纪律作废）** 另外三次全量跑都撞上「跑的过程中 checkout 被改写」：
  `520dab3→c112abc`、`c112abc→05efd4e`、`05efd4e→9873226`。这三次分别是
  `3 failed / 989 passed`、`8 failed / 984 passed`、`1 failed / 991 passed`，但被测代码在
  运行中途被换掉了（内核子进程是按当前工作树起的），**不作任何结论**。唯一一次中途无改写的
  绿跑是 `1c03cba`（`987 passed, 1 skipped`，退出码 0）。
- **证据 ③（结构性）** 报告自身永远落后一代：`analysis/reports/accept_v0.json` 记
  `git.head = c112abc`，而含它的提交是 `0d3a070`（报告没法记自己所在的提交）。
- **最小修法**：
  1. 冻结分支后跑**一次**两道门，把 **SHA** 同时写进汇报与报告（`git.head` 之外再加一个
     `report_commit`，或就让汇报带 SHA）；
  2. `cdp.click` 改成「读两次 rect 一致再点」或「点完等不到就重试一次」——两行代码，
     把 4 Hz 重绘的插队窗口关掉。

## 3 建议修（non-blocker）

| # | 位置 | 问题 | 最小修法 |
|---|---|---|---|
| N1 | `analysis/tests/test_kernel_bridge.py:48-61` | `test_known_but_unimplemented` 是**钉桩期**用例：命令已接上时它只是 `return`，40+ 条命令现在全都走这条分支 → 这条用例现在**恒真**；且它读私有 `bridge._HANDLERS`（L38/40/55），违反票 01「Testing Decisions：不断言内部函数调用、私有字段或实现细节」 | 删掉 `return` 分支，改成断言「清单内每条命令都有 handler」（`bridge.KNOWN_COMMANDS ⊆ …` 的公开口径），或直接删这条（各票已各自覆盖行为） |
| N2 | `analysis/tests/test_shell_ui.py:362-366` | `expected = home.command("train.start", …)`；`if expected.get("ok"): pytest.skip(…)` —— 票 04 已接，`train.start` 必成功 ⇒ 这条**恒跳过**，L369 的 toast 断言永不执行。而 toast 失败路径已由 `test_expiry_ui.py:99-124`、`test_csv_ui.py:125-164` 真覆盖 | 删掉这条，或换成必然失败的命令（如 `chart.period {"period":"bad"}`）重写断言 |
| N3 | `analysis/tests/test_settle_ui.py:47-54` | 模块级 `orders_ready` fixture 用 `NOT_IMPLEMENTED` 决定 `pytest.skip` —— 一旦 `order.submit` 回归成未实现，**整个结算屏 UI 套件从红变绿**（N1 已修的 settings 那处是同类，这里是第二处） | `NOT_IMPLEMENTED` 改 `pytest.fail`；`skip` 只留给「本机无资源库」 |
| N4 | `analysis/tests/test_expiry_ui.py:116-117` | `assert app.wait_until(…) or True` —— `or True` 让这条 `wait_until` 的结果**永远为真**，是死表达式（真正的判据是下一行 L118） | 去掉 `assert … or True`，只留 `wait_until` 调用 |
| N5 | `juejinshu/kernel/providers/live.py`（1293 行 / 81 个顶层 `def`） | 一个「分区文件」承载 04/05/06/07/08/10/13 六张票（图/下单/理由/回放生命周期/标注）；同一句守卫逐字重复 5 处：L317、L396、L670、L1145、L1177（`KernelError("BAD_PHASE", "还没开局：先开始训练")`）。Fowler：Duplicated Code + Divergent Change | 抽一个 `_require_training(ctx)` 收掉 5 处；再按裁判点拆 `live_chart.py / live_order.py / live_note.py / live_replay.py`，`install()` 的注册表留在 `live.py` |
| N6 | `analysis/reports/accept_v0.json` | `git.head` 永远落后一代（结构性的，随 B2 一起修） | 见 B2 修法 1 |
| N7 | `.scratch/v0/issues/*.md` | 14/14 已 `resolved`，但 `docs/agents/issue-tracker.md:9` 写「批次/阶段结项：票据随交付一起删除，**不保留历史需求文档**；证据留在提交信息与门的报告里」 | 收 v0 时删目录，或在票面写一句「留作本轮评审索引」的理由（本文引用了 `01` 的交付证据，删前先搬） |

## 4 两轴并排

### Standards 轴 —— 代码面通过，文档一致性与提交卫生不通过

逐条对 `AGENTS.md` 10 条硬规矩核过：

- **#1/#2（文档先于代码、01 是唯一清单）**：`docs/01` 的 31 行与门报告的 31 个覆盖键一一对上
  （`accept_v0.py:60-70` 的 `COVERAGE_KEYS` 逐字抄 `docs/03` §14），报告的 `coverage.missing = []`。
  `trade.delete` 那行的缺口已在 `0dc0db0` 补上（`docs/01:58`）。**之前的唯一硬伤已修**。
- **#5（双主题只换 token）通过**：`styles.css` 里只有两处主题选择器
  （`body[data-theme="day"]:20` / `body[data-theme="night"]:40`），两块**只有颜色差**，
  `--r-card: 14px`、`--fs: 1` 两边同值；没有第二套字号或布局。
- **#6（理由单源）通过**：`reason` 只有一份，存档/CSV/气泡/结算四处读同一字段，没有
  `remark`/`memo`/`review_note` 第二份备注。
- **#3（口径照 v1）通过**：存档 11 列逐格对上 `docs/04` §7（GBK + CRLF，
  `archive.py:365 text.encode("gbk")`、`:345 "\r\n".join(...)`、`CSZJ/YkNum` 走 `:.0f`）；
  CSV = 序号 + 13 + `交易理由` = **15 列**（`csvio.py:45-49`），`utf-8-sig` + CRLF。
- **#8（PC 先行）通过**——这一条我**专门反查过「是不是偷偷写了平板分支」**，结论是**没写**：
  `app.js:892-895 applyCapabilities()` 只干一件事 `document.body.dataset.touch = String(touch)`，
  JS 里再无任何 `touch` 行为分支；`capabilities.touch` 只落在 CSS 尺寸上。
- **违规项**：只有提交前缀一处（B1）——两处文档互斥 + 44/148 手写提交不合规。

**我核实过、明确「不算违反」的两处**（防止有人照直觉去「修」）：

1. `styles.css:1120-1134` 的 `body[data-touch="true"]` 13 条几何覆盖（顶栏 56 / 工具条 44 /
   操作条 84 / 正文 15px / 按钮 68×104 / 按钮字 16px）**不是第二套布局**：
   `docs/02` §2 的「平板」列把这些数值逐条写死了（`docs/02:32-38`），
   `docs/00` §6 第 6 条又把「平板分辨率下 12 个按钮 ≥64dp」列为 **v0 判据**，
   而门的 `step_ui_tablet_buttons`（`accept_v0.py:1449-1512`）真的另开一个
   `1200×800` 窗口（`JJS_CAPABILITIES=touch=1,dpi=2`）去**量 12 个按钮的盒子**。
   这是照规格实现并被门咬住的活，删掉反而会让 §6.6 无判据。
2. `core/config.py:112 "keep_lines"`（设置里那个「保留画线」开关）**不是 `docs/01` 表外的入口**：
   `docs/03:189`「`settings.field.<name>` 的 15 个定稿名」与 `docs/04:25` 的
   Settings 15 项都把 `keep_lines` 逐字列进去了（口径照 v1，规矩 #3）。
   `docs/01` §4 禁的是**画线工具**（`linetool.py` 那套 UI），不是这个设置项。

### Spec 轴 —— `docs/00` §6 七条逐条成立；缺口在门的可复现性（B2），不在规格

| §6 | 判据 | 我的核法 | 结论 |
|---|---|---|---|
| 1 | 随机开局，跨度 ≥300 交易日 | 报告 `start.span`：「跨度 374 个交易日（300–500 自定义，≥300 判据成立）」；`flow.random_start` 374 | 成立 |
| 2 | 走完一局：8 周期 / 29 指标 / 缩放 / 四向 / 写理由折叠展开 / 到期拦截 / 结算 | 报告 `chart.periods`「8 个周期都切过」、`chart.indicators`「29/29 各点开一次」、`trade.four_way`、`note.reason`、`session.expiry`、`session.finish` 全 pass | 成立 |
| 3 | 结算页 6 项 + 14 项展开；买卖点跳转 | `settle.summary` / `settle.full_stats` / `settle.jump` pass；14 项公式见下 | 成立 |
| 4 | 存档保存/退出/重进/续训；CSV 字段与原版一致 | `archive.list` / `archive.resume` / `archive.delete` / `csv.export` pass；11 列 + 15 列见 §4 Standards | 成立 |
| 5 | 导出存档包 → 导入 → 统计一致 | `archive.pack` pass | 成立 |
| 6 | 日夜各走一遍；调色改一项重启仍生效；平板 12 按钮 ≥64dp | `theme.daynight` / `theme.persist` / `ui.tablet_buttons` pass，且后者是真量盒子（见上） | 成立 |
| 7 | `docs/01` 每行至少覆盖一次，缺一即红 | `COVERAGE_KEYS` 31 键 + 7 流程 + 1 旁支 = 39，报告 `total_keys=39`、`missing=[]` | 成立 |

**关键实现点抽查（读代码，不是读报告）**：

- **双盲隔离在内核侧**：`domain/session.py:199` `return list(self._bars[: self._cursor + 1])`，
  `kernel/providers/live.py:921` 拿的是 `session.bars`（已按游标裁过），本文件 L884-886 的注释
  写明「`bars` 永远是全量已揭示，裁剪点只有渲染层一处」——**未来 bar 根本不出内核**，
  不是靠界面遮挡。
- **到期是锁存位，只拦开仓**：`session.py:534` `self._expired = True`（只在 `open()` 时 L284 复位），
  `session.py:589` `if name in trading.OPENING_SIDES and self.expired: raise KernelError("EXPIRED", …)`
  ——只挡 `buy`/`short`；提示文案一局一次由 `screens.live.js:485-512` 的 `expiryNotice`
  按内核给的 `session.game_id` 判「新的一局」，`continue` 不换 id 故不重弹。
- **结算 14 项与 `docs/04` §6.1 逐条相符**（`domain/statistics.py:127-168`）：#2 持仓市值只算多头
  （`long_value`，符合 §6.1 #2 与 §2.3「别修正它」）；#7/#8 幂公式
  `(1+r)^(1/(days/20.4)) − 1` / `(days/244)`，`r ≤ −1` 或 `periods ≤ 0` → 0（`_force_one`）；
  #9 最大回撤 `peak > 0` 才计（`_max_drawdown:96-106`）；#10 交易次数含开平（`len(trades)`）；
  #14 训练历时 = 唯一日期数（`days_of`）；#13 平均盈亏按平仓笔（§6.3 的 v2 定稿）。
  §6.2 的摘要**直接取 `full()` 的结果**不重算（`summary()` 注释即此判据）。
- **存档 `history.ini`**：GBK + CRLF + 11 列逐格（见 Standards #3）；`adr/0009` 已把
  v1 的 7 个键 + v2 的第 8 个 `Status` 写成决策。
- **CSV 15 列**：`序号 + 13 + 交易理由`，顺序逐字照 `docs/04` §9（含「操 作」中间那个空格）。
- **平板不写生产代码（`adr/0006`）**：`capabilities.touch` 只影响显示（见 Standards #8），
  没有平板容器、没有 `accept_tablet`、没有触摸分支。

## 5 前一轮（`c84bc48`）的 findings 与处置

| 编号 | 内容 | 处置 | 提交 |
|---|---|---|---|
| B1 | `trade.delete` 在 `docs/01` 无落位 | 已修：`docs/01:58` 加行、`docs/02` §5 写清「无二次确认」 | `0dc0db0` |
| B2 | `history.ini` 多出第 8 键 `Status` 无 ADR | 已修：新增 `docs/adr/0009-存档索引增补-Status.md`、`docs/04` §7 列 8 键 | `1dee8f2` `14407fe` |
| N1 | settings 用例把任何开局失败洗成 skip | 已修：只放行环境类错误码 | `624e9d4` |
| N2 | 断言私有 `provider._SIZE_CACHE` | 已修：改行为断言 | `b7d7810` |
| N3 | 两份 `.scratch/t10-*.py` 自写「不入库」却入库 | 已修：删除，票面留一行说明 | `2f86805` |
| N4 | 实战空态文案带内部票号 | 已修：与 `docs/03` §11 统一 | `1c03cba` |
| N5 | `_check_replay` 只查持仓不查资金（删成交可重放出负现金 −300） | 已修：资金逐笔累加，`need > cash + 1e-6` 即 `ORDER_REJECTED` | `520dab3` |
| N6 | 门截图失败静默 | 已修：`artifacts_failed` 计数进报告（现值 0） | `520dab3` |
| N7 | 分钟图缓存 key 用 `id(pack)`，换库不扔缓存 | 已修：`_pack()` 重建时 `setattr(ctx, CHART_CACHE_ATTR, {})`；另加会咬人的碰撞用例 | `520dab3` `c112abc` |

> 我复核过 N7 的原判断：`_pack()`（`live.py:118-128`）把 pack 缓存在 `ctx.PACK_ATTR` 上并返回
> **同一个对象**，`id()` 不会因 GC 回收，所以「地址被回收复用」这条不成立；真正的缺陷只是
> 「换库不清缓存」。修复方向正确。

## 6 关于「评审期间分支在动」

这不是抱怨，是测量纪律问题，写进记录以免后人拿错 SHA 对账：

```
$ git log --pretty='%h %ad %s' --date=format:'%H:%M:%S' c84bc48..9873226 | Measure-Object -Line
13 commits（01:00:20 → 08:11:55）

c84bc48 01:00:20  accept_v0: 集成分支上复跑一次（seed=1962938633，全绿 39/39）
0dc0db0 02:36:38  评审 B1
1dee8f2 02:37:35  评审 B2 / 14407fe 02:37:55 评审 B2
624e9d4 02:40:15  评审 N1        b7d7810 02:41:34 评审 N2
2f86805 02:41:54  评审 N3        1c03cba 02:42:48 评审 N4
520dab3 07:47:56  评审 N5/N6/N7   c112abc 07:50:17 评审 N7（用例改咬人）
0d3a070 07:58:46  accept_v0 复跑（39/39, 94.5s）
05efd4e 07:59:31  01 收票
620699c 08:09:39  01 证据对齐（992 passed / 1 skipped）
9873226 08:11:55  accept_v0 终跑（39/39, 115.5s, artifacts_failed=0）
```

我 5 次全量测试里，**4 次撞上运行期间 checkout 被改写**（我按 `TIP_BEFORE`/`TIP_AFTER` 核出来的）。
因此：**除了 §2 B2 证据①（`c84bc48`，运行期间无并发提交）与 `1c03cba` 那次绿跑，其余一概不作证据。**

## 7 范围外（不建议 v0 做）

- 平板容器 / 触摸手势 / `accept_tablet` / APK（`adr/0006`、`docs/00` §2）。
- 画线工具与 v1 已 `remove` 的 35 组旁支（`docs/01` §4）。
- `live.py` 的按票拆文件：它现在是 1293 行，但 §13 的落点表就是「六票共用 `providers/live.py`」，
  为并行改结构属于 v1 之前不该动的重构；只在「有人要改这块」时顺手拆（N5）。
- 把 `accept_v0` 跑进 `run_tests.py`（现在是两道具独立门，`docs/03:369-370` 有意分开）。

---

# 附：实际跑过的命令与输出尾行

```
$ git rev-parse d42f3bb           → d42f3bbdc814de7faf3d572c651481b41934d995
$ git rev-parse --abbrev-ref HEAD → v0-integration

$ git diff --stat d42f3bb..9873226 | Select-Object -Last 1
 146 files changed, 36732 insertions(+), 84 deletions(-)

$ git log d42f3bb..9873226 --oneline | Measure-Object -Line
 148

$ python analysis\run_tests.py -q            # @c84bc48，运行期间无并发提交
 FAILED analysis/tests/test_note_ui.py::test_clicking_the_same_marker_again_folds_it
 analysis\tests\test_note_ui.py:167: AssertionError
 1 failed, 986 passed, 1 skipped in 336.15s (0:05:36)          [exit 1]

$ python analysis\run_tests.py -q            # @1c03cba（工作树有未提交编辑）
 987 passed, 1 skipped in 264.60s (0:04:24)                     [exit 0]

$ python -m pytest analysis/tests/test_note_ui.py::test_clicking_the_same_marker_again_folds_it -q
 1 passed in 4.01s
$ python -m pytest analysis/tests/test_note_ui.py -q          # ×2
 11 passed in 15.19s / 11 passed in 13.99s

$ python analysis\run_tests.py -q            # 三次撞上 checkout 被改写，作废
 3 failed, 989 passed, 1 skipped in 447.07s  (TIP 520dab3 → c112abc)
 8 failed, 984 passed, 1 skipped in 381.94s  (TIP c112abc → 05efd4e)
 1 failed, 991 passed, 1 skipped in 501.19s  (TIP 05efd4e → 9873226)

$ git status --porcelain     → （空，工作树干净）

$ (Get-Content analysis\reports\accept_v0.json | ConvertFrom-Json)
 ok=True steps=39 total_keys=39 seed=1443826210 dur=94514ms head=c112abc branch=v0-integration
 artifacts_failed=0  nonzero-status-steps=0     # 未重跑 accept_v0，只读现成报告

$ 分层反向 import（三条 grep 全空）
 Select-String -Path juejinshu\{core,domain,data}\*.py -Pattern 'juejinshu\.(kernel|ui)'
 → 无命中

$ 画线（docs/01 §4 的禁令）
 Select-String -Path juejinshu\ui\*.js -Pattern 'trendline|hline|fib|ray|drawLine|drawing'
 → 无命中（门的 menu.no_linetool 也守这条）

$ git check-ignore -v cache/  → .gitignore:2:cache/	cache/

$ 提交前缀合规
 total=148 nonconforming=61 handwritten=44
 (v0: 17 / merge: 15 / accept_v0 3 / 评审 1 / other 8；另 17 条 git 自动 Merge branch)
```

---

# 附录 · 上一轮评审原文（`c84bc48`，已全部处置，留作证据）

> 以下是提交 `520dab3` 里入库的原文，逐字保留；它的 2 blocker + 7 non-blocker 的处置见正文 §5。

# v0 代码评审（2026-11-22，基线 d42f3bb）

> 对象：`v0-integration` @ `c84bc48`，基线 `d42f3bb`（144 文件 / +36043 −83）。
> 门已全绿（`analysis/reports/accept_v0.json` ok:true 39/39；`run_tests.py` 全量复跑见 §9），
> 本评审只找「规矩/规格违反」与「会咬人的实现缺陷」，**没有重跑 accept_v0**（沿用仓库里的报告）。

## 结论

能收 v0 的**代码**，**不能就这么收文档**：**blocker 2 条，都是「代码跑在文档前面」**，
最小修法都是补文档/补 ADR，不动产品代码。另有 7 条 non-blocker（测试 2、门 1、仓库卫生 1、
边界行为 3）。

十项检查里 8 项通过、2 项不通过（#2 `docs/01` 缺落位、#5 附带的存档字段增补无 ADR）；
其余各项我另做了「反查有没有第二份口径」的搜索，没找到。

## 必须修（blocker）

### B1 交易记录的「删」（`trade.delete`）在 `docs/01` 里没有落位

- **违反**：`AGENTS.md` 硬规矩 #1「文档先于代码：要写一个功能，先在 `docs/01` 找到它的落位；
  找不到就先改文档」+ #2「`docs/01` 是功能唯一清单…表与实现各说一套」。
  症状正是 #1 右列那句「代码里出现 01 表没有的入口」。
- **证据**：这是一条**用户能点的入口 + 一条会改写账本的命令**，不是内部胶水。
  ```
  $ Select-String -Path juejinshu\ui\*.html,juejinshu\ui\*.js -Pattern 'trade\.delete'
  index.html:642: <button class="btn-quiet small" data-id="trade.delete" data-seq="" …
  menu.js:504: /** 一行的「删」按钮（克隆模板；模板里那份是 DOM 里唯一的一个 `trade.delete`） */
  menu.js:937: on("trade.delete", function (el) { … send("trade.delete", { seq: Number(seq) });
  $ Select-String -Path juejinshu\kernel\providers\*.py -Pattern 'trade\.delete'
  live.py:727: def _cmd_trade_delete(ctx: Any, args: dict[str, Any]) -> None:
  live.py:730:     session.delete_trade(args.get("seq"))     # 账本按剩下的成交重放
  ```
  而 `docs/01` 全文只有两处「删」：第 14 行（3 条 undecided 存档管理）与第 63 行
  「删除单条存档」—— **都是存档，没有一处是成交**：
  ```
  $ Select-String -Path docs\01-*.md -Pattern '删|delete'
  L14: | 未决 | 3 条存档管理…| v2 先实现「调入存档（续训）」「删除单条」，「清除全部」不做 |
  L63: | 删除单条存档 | 3 条 undecided 之一 | 存档详情「删除」（二次确认） | 流程 4 |
  ```
  `docs/02`（界面规格）同样没有这一行的描写（只有 L51 存档行的「删除」）。
  它只在契约文档里登记过：`docs/03` §5 L160 `| trade.delete | seq（删一笔成交，理由随之消失）| 10 |`、
  §6.1 L226 「07 下单框 … `trade.delete`（票 10 增补）」。
  **登记控件编号 ≠ 加一行功能**：`docs/03` 是契约，`docs/01` 才是唯一清单。
- **为什么算 blocker 而不是风格**：这条命令会**改写现金/持仓/统计/权益曲线**
  （`session.py:661-678` 重放整本账）。v1 没有这个功能，属于「新增功能先加行」的典型场景；
  文档里没有它，后续任何「按 01 表走查一遍」都会漏掉它，而它正好是唯一能改历史账的操作。
  （反面读法：可以当成「交易记录」面板的附属动作，不必单开一行 —— 但它改写账本、v1 无此能力，
  连 `docs/03` 自己都标了「票 10 增补」，按 #1 的判据应当先有行再写代码。）
- **最小修法**（纯文档，不动代码）：
  1. `docs/01` §3 加一行 ——
     `| 删除单笔成交 | v1 无（v2 增补，见 adr/0005 的理由单源验收） | 交易记录行尾「删」 | 流程 3 |`；
  2. `docs/02` §6 交易记录面板补一句「每行末尾有「删」（二次确认在提示条上，删后账本回退）」+ 该按钮的
     `data-test`/`data-id` 已登记在 `docs/03` §6.1，不必再改；
  3. 若不愿动 `docs/01`，就只能把按钮与命令一起撤掉 —— 但票 10 的判据
     （`.scratch/v0/issues/10-*.md:11`「删除一笔成交后，它的理由不再出现在任何地方」）会失去落点，
     所以补文档是更短的路。

### B2 `history.ini` 多出第 8 个键 `Status`，没有 ADR

- **违反**：`AGENTS.md` 硬规矩 #3「**口径照 v1**：…存档字段…一律不改；要改先写 ADR」，
  右列写的症状就是「存档或 CSV 字段变了却没有 ADR」。
- **证据**（v2 写 8 个键，v1 只写 7 个）：
  ```
  $ Select-String -Path juejinshu\domain\archive.py -Pattern 'INI_KEYS' -Context 0,3
  64: INI_KEYS: tuple[str, ...] = ("JyDate", "StartDate", "Startid", "EndDate",
  65:                             "FileName", "CSZJ", "YkNum", "Status")
  63: #: 前 7 个是 v1 逐字，`Status` 是 v2 增补（v1 忽略，`tools.py` 会读）。
  $ 读 v1 原版写盘（E:\ai_project\trader-pratice\yifei_clone\records.py:224-233）
  226: [JyData{r.number}] → JyDate= StartDate= Startid= EndDate= FileName= CSZJ= YkNum=   （7 个，没有 Status）
  ```
  v2 的 `Record.section()`（`archive.py:206-217`）把 `Status` 一起写进盘，
  `docs/04` §7 的 `history.ini` 样例仍是 7 个键。
- **文档里查不到这件事**（`docs/*.md` 与 `docs/adr/*.md` 全文搜 `Status` 只有无关命中，
  搜 `history.ini` 在 ADR 里 0 命中）：
  ```
  $ Select-String -Path docs\*.md,docs\adr\*.md -Pattern 'Status'
  03-…md:L175/L205/L359/L375   （全是 status.expired 这类 UI 编号与票面约定，不是 ini 键）
  $ Select-String -Path docs\*.md,docs\adr\*.md -Pattern '当前状态|Status=|续训中'
  04-v1口径速查.md:L238: | 11 | 当前状态 | 文本（v2 用于「已完成 / 续训中」） |   ← 只是显示列
  $ Select-String -Path docs\adr\*.md -Pattern 'history\.ini|存档键|JyData'   →  （无）
  ```
  `docs/04` §7 第 11 列说的是**列表显示**的取值，不等于「多写一个 ini 键」这件事被批准了。
- **最小修法**（二选一，都是一页纸）：
  1. 在已有的 `docs/adr/0008-v0契约增补.md` 里加一节：「`history.ini` 的 `[JyDataN]` 增补
     `Status=已完成|续训中`；v1 读盘忽略未知键，v2 读盘缺键按 `已完成` 兜底」——
     一句话把字段变更、兼容性、默认值都写清；或在 `docs/04` §7 的样例里补上 `Status=` 并注明
     「v2 增补（v1 无此键，读到就当没有）」。
  2. 不动字段：`Status` 不落 ini，续训状态从明细文件的 `finished` 反推（代价是读盘要开每个
     `jyRec<k>.json`，列表变慢）。**不建议**，只为消掉一条 ADR 去动 IO 不划算。


## 建议修（non-blocker）

### N1 `analysis/tests/test_settings_update.py:260-264` — `except KernelError: pytest.skip(...)` 把任何开局失败洗成 skip

- **违反**：`AGENTS.md` 第 7 条「跑过的才算数」的测试侧；本票要求「skip 是否掩盖问题」。
- **证据**：`Select-String -Pattern 'pytest.skip' analysis\tests\*.py` →
  ```
  test_settings_update.py:262: pytest.skip("train.start 仍是 NOT_IMPLEMENTED（票 04 未落地）")
  test_settings_update.py:263: pytest.skip(f"开局起不来（{exc.code}: {exc.text}）：这台机器没有行情资源库，"
  ```
  两个分支都不看 `exc.code` 就 skip。票 04 已落（`4d1dc43`），262 行那条已是死分支；
  263 行把 `BAD_REQUEST`／`DATA_NOT_READY` 之外的**真缺陷**也一并吞掉。
  本机资源库可解析（`v1_golden.LIB_PATH = E:\ai_project\trader-pratice\resource_lib`），
  所以这条现在是真跑 4 条断言；但哪天 `train.start` 因回归抛错，它只会 skip 不会红。
- **最小修法**：只放行环境类错误码 ——
  `except KernelError as exc:` → `if exc.code not in ("DATA_NOT_READY", "RESOURCE_MISSING"): raise`，
  顺带删掉 261-262 的死分支。

### N2 `analysis/tests/test_settings_data_pack.py:114-118` — 断言私有缓存 `provider._SIZE_CACHE`

- **证据**：
  ```
  monkeypatch.setattr(provider, "_SIZE_CACHE", {})
  ...
  assert len(provider._SIZE_CACHE) == 1
  ```
- **问题**：`first == second` 是行为（该留），`_SIZE_CACHE` 三条是钉实现 —— 把缓存换成
  `functools.lru_cache`／换成按 (path, mtime) 不同粒度存，行为不变而测试变红。
- **最小修法**：删掉 `_SIZE_CACHE` 两条，改成「同一个库连调两次 `dir_bytes`，
  第二次不碰磁盘」的行为断言（例如 `monkeypatch.setattr(Path, "stat", boom)` 后再调一次）。
- 同类但可接受：`bridge._HANDLERS` 在多处被 save/restore 与 `assert cmd in bridge._HANDLERS`
  （`test_kernel_bridge.py`、`test_live_provider.py:95-98`、`test_periods_chart.py:93` 等），
  这是「命令注册表」这一层唯一能定位的地方，暂不建议动。

### N3 `.scratch/t10-note-trace.py`、`.scratch/t10-real-check.py` 已入库，但文件自己写着「不入库」

- **证据**：
  ```
  $ git ls-files | Select-String 't10'
  .scratch/t10-note-trace.py
  .scratch/t10-real-check.py
  $ Get-Content .scratch\t10-real-check.py -TotalCount 3
  """票 10 真数据实测（不入库）：真资源库开一局 → 买一笔 → 写理由 → 导出 CSV → 结算解锁 → 删成交。"""
  ```
  两脚本都把路径写死成 `sys.path.insert(0, r"E:\ai_project\juejinshu-worktrees\t10")`，
  而 `Test-Path E:\ai_project\juejinshu-worktrees\t10` → `False`：现在直接跑不起来。
- **最小修法**：二选一 —— 删掉这两个文件（`10-reason-notes-and-csv.md:32-33` 里已经留了
  命令与结果，证据不靠脚本本身），或者把 `sys.path.insert` 换成 `Path(__file__).parents[2]`
  再把 docstring 的「不入库」改成「证据脚本」。

### N4 `juejinshu/ui/index.html:233` — 空态占位文案带票号

- **证据**：`<div class="ph-inner">K 线区 · 周期 / 指标 / 买卖点由 04 · 05 · 08 号票接入</div>`；
  `screens.live.js:330-332` 只在 `empty && phase === "training"` 时把它换成 `EMPTY_TEXT`，
  其余情形把原文案原样显示。
- **问题**：产品界面里出现「04 · 05 · 08 号票」这种内部编号；`docs/02` 里没有这句文案
  （`AGENTS.md` 第 4 条「文案里的数字都要有来源」的边角）。
- **最小修法**：把 `ph-inner` 的初值改成 `EMPTY_TEXT` 的中文（如「选一只票开始，K 线会出现在这里」），
  再删掉 `screens.live.js` 那段 `data-original` 的备份/还原。

### N5 `juejinshu/domain/session.py:696-721` — 删成交的空跑校验只查持仓、不查资金

- **证据**：`_check_replay()` 只累计 `held["long"]/held["short"]` 并与 `qty` 比；
  `_replay_book()` 逐笔重放 `trading.apply_fill`，**没有**「现金够不够」的回查。
- **后果**：按「买 → 卖（平掉） → 用这笔钱再买满」的顺序打，然后把中间那笔**平仓**删掉，
  重放出来的 `cash` 会变负（下一笔买用的是已经不存在的那笔钱）。见 §5.1 的实测复现。
- **为什么不是 blocker**：v1 也没有「删成交」这个功能（v2 新增，票 10），`docs/03`/`docs/04`
  都没有对它的资金口径作承诺；负现金后仍可平仓、结算，不会崩。
- **最小修法**：`_check_replay` 里带上 `cash` 跑一遍 `apply_fill` 的算术（或直接复用
  `trading.validate_order` 的资金分支），不够就 `ORDER_REJECTED` 并说「删这笔会让后面的
  买入没有资金」。

### N6 `analysis/accept_v0.py:180-186` — 截图失败静默

- **证据**：`def shot(...)` → `except Exception: return None`，不清点。
- **后果**：报告里少图也不会红；截图是「真窗口」类判据的副证据，静默丢证据这件事本身没有闸。
- **最小修法**：把失败记进 `self.failed` 或报告里加一个 `artifacts_failed` 计数（不需要变红）。

### N7 `juejinshu/kernel/providers/live.py:959` — 分钟图缓存 key 用 `id(pack)`，但缓存不持有 pack

- **证据**：
  ```
  live.py:959  key = (id(pack), session.code, period, dates[0], dates[-1])
  live.py:971-973  cache[key] = got        # value 只有 bars，不存 pack
  live.py:120-124  换资源库时 `_pack()` 会重新 `periods.directory_pack(lib)`，
                   旧的 pack 丢掉，`CHART_CACHE_ATTR` 那份缓存**不清**
  ```
- **后果**：`settings` 换数据目录后再开局，若新 pack 恰好占用了旧 pack 的地址、
  同一代码同一周期同一日期区间，就会命中旧库的 bars（一张图从另一个资源库来）。
  概率低，但这是「静默给错数据」这一类的 bug，不报错。
- **最小修法**：`_pack()` 重建时顺手 `setattr(ctx, CHART_CACHE_ATTR, {})`（同一个函数里
  已经有 `setattr(ctx, PACK_ATTR, cached)`，加一行），或 key 里放 pack 本身（能哈希就够）。

## 十项检查结果

| # | 检查 | 结论 | 证据 |
|---|---|---|---|
| 1 | 分层反向 import | 通过 | 见 §1 |
| 2 | `docs/01` 表 vs 实现 | **不通过**：五行落点都在，但有一条界面入口没进表（B1） | 见 §2 |
| 3 | 双主题只换 token | 通过 | 见 §3 |
| 4 | 理由单源 | 通过 | 见 §4 |
| 5 | 口径抽查（11 列 / 14 项 / 15 列 / 费用档位） | 四处抽检全对；另查出存档字段增补无 ADR（B2）；边界行为 N5 | 见 §5、§5.1 |
| 6 | 双盲在内核侧 | 通过 | 见 §6 |
| 7 | 到期锁存位 | 通过 | 见 §7 |
| 8 | 门有没有兜底成绿 | 通过 | 见 §8 |
| 9 | 测试质量 | 通过（附 N1/N2） | 见 §9 |
| 10 | 脏东西 | 通过（附 N3） | 见 §10 |

## 范围外（不建议 v0 做）

1. 把 `.scratch/t*.py` 这类一次性实测脚本统一收进 `analysis/tools/` 并参数化资源库路径 ——
   v0 的证据链已经落在票面 markdown 里，现在动只会多一处要维护的东西。
2. 给 `accept_v0` 的报告加「断言条数 / 截图数」的自我体检 —— 门已经用 `--selfcheck`
   证明了有牙齿，再堆元数据属于 v1 的活。
3. 平板那扇门（`accept_tablet`）—— `docs/00` §6 只要求 `accept_v0` 里量 12 个按钮 ≥64dp
   （本门 `ui.tablet_buttons` 已做到），真触屏门按 `adr/0006` §4 留给平板阶段。

---

# 附：十项检查的证据

## §1 分层反向 import

```
$ python analysis\run_tests.py -q analysis\tests\test_skeleton.py
....................................                                     [100%]
36 passed in 0.63s
```

自己 grep 一遍 `core/`（含子包）里有没有反向 import：

```
$ Select-String -Path juejinshu\core\*.py -Pattern "from\s+\.\.(domain|kernel|ui|data)|import\s+\.\.(domain|kernel|ui|data)"
（无匹配，exit=True）
```

`core/*.py` 的全部 import 只有 `dataclasses / pathlib / typing / json / os / re / copy` 与
`from . import paths, store` / `from .errors import KernelError`（`config.py:10-19`、
`theme.py:7-17`、`state.py:8`、`store.py:8-16` 逐条看过）。`domain` 只 import `..core.*`
（`trading.py:26 from ..core.errors import KernelError`），方向是单向的。

## §2 `docs/01` 表 vs 实现（抽 5 行）

| `docs/01` 行 | 落点 | 证据 |
|---|---|---|
| §1 看盘：主图 + VOL + MACD | `ui/chart.js` | `chart.js:42-44` `/* docs/02 §4：K 线（主图 60% / VOL 13% / MACD 27%） */` `var RATIO = { price: 0.60, vol: 0.13, sub: 0.27 };` |
| §1 周期：5/15/30/60/120/日/周/月（8 条） | `ui/index.html` 工具条 | `index.html:187-194` 八个 `data-id="chart.period.*"`（`5m 15m 30m 60m 120m 1d 1w 1M`） |
| §1 指标：29 个 + 默认 MA/MACD | `domain/indicators.py` + 右键「指标参数」 | `python -c "from juejinshu.domain import indicators as I; print(len(I.ALL_KEYS))"` → `29`；`MAIN_KEYS` 6 个 `('MA','BOLL','BBI','KTN','EXPMA','SAR')`，`SUB_KEYS` 23 个 |
| §1 四向交易：操作条 B/M/X/C | `ui/index.html:290-293` | `data-id="order.buy"`「买入」`<kbd data-key="B">B</kbd>` / `order.sell` M / `order.short` X / `order.cover` C |
| §3 存档列表：首页「最近存档」+ 详情 11 列 | `ui/index.html:134-146`、`608` + `kernel/providers/home.py:195-208` + `domain/archive.py:51-55` | `index.html:137 <h3>最近存档</h3>`、`145 data-archive-id` 行；`608 <table class="dd-table" data-test="archive.columns">`；`archive.ARCHIVE_COLUMNS` 11 个 `(列名, 宽)`，与 `docs/04` §7 逐字同序 |

画线工具残留（`docs/01` §4 明确 remove）：

```
$ Select-String -Pattern "linetool|menu\.line|画线" juejinshu\**\*.py,juejinshu\ui\*.js,juejinshu\ui\*.html,juejinshu\ui\*.css
config.py:112: "keep_lines": {"label": "保留画线", "kind": "bool", "section": "training"},
menu.js:4: 大盘对照 · 图表设置 · 导出 CSV。**没有画线工具**（v1 已删，`docs/01` §2 注）。
index.html:237: <!-- 13 号票：右键层。8 项 = docs/02 §7.3（没有画线工具） -->
index.html:466: <div class="set-row"><span>保留画线</span>
```

- 没有任何 `data-id="menu.line*"` / `menu|m|删除画线` / `menu|m|编辑画线` 入口；
  右键菜单是 8 项（`index.html:238-248`），与 `docs/02` §7.3 一致；门里另有
  `menu.no_linetool` 一步专盯这条（`accept_v0.py:821-833` 断言「菜单 8 项、无 menu.line*、正文无「画线」」）。
- `keep_lines`「保留画线」**不是残留**：它是 `docs/03` §6「`settings.field.<name>` 的 15 个定稿名」
  之一（训练 9 项：`initial_cash span_days fee_rate allow_short allow_t0 price_limit pool_filter
  keep_lines set_stop_on_buy`），`docs/04` §1 的 Settings 15 项里也有 `keep_lines=True`。
  名字属于契约，动它要写 ADR。
- **抽的五行都有落点**；但反查「有没有 01 表没有的入口」时抓到一条 →
  **B1**：交易记录行尾的「删」（`trade.delete`）在 `docs/01` 里没有行，只在 `docs/03` §5/§6.1
  登记过命令与编号。证据见「必须修 B1」。

## §3 双主题只换 token

```
$ Select-String -Path juejinshu\ui\styles.css -Pattern 'body\[data-theme'
20: body[data-theme="day"]{
40: body[data-theme="night"]{
```

两块是**通篇变量声明**（`styles.css:20-38` / `40-58`），两块声明的变量名集合完全相同，
唯一非颜色的两项 `--r-card: 14px` / `--fs: 1` 在两块里**取值一样**（不随主题变）：

```
20-38 白天: --bg --panel --panel2 --fg --muted --line --accent --accent-ink --up --down
            --chart-bg --overlay --hero-a --hero-b --shadow --r-card: 14px --fs: 1
40-58 夜间: 同名 17 项，只有颜色不同
```

再查块内有没有字号/间距/布局属性，以及别处有没有按主题改布局：

```
$ $l[19..54] | Where-Object { $_ -match '(font-size|margin|padding|width|height|gap|display|grid|flex|border-radius|letter-spacing|line-height|left|top)' }
（无输出）
$ Select-String -Pattern 'data-theme' juejinshu\ui\*.css,juejinshu\ui\*.js,juejinshu\ui\*.html
styles.css:20  styles.css:40  index.html:9 (<body data-theme="day" ...>)
```

`radius`/`fontScale` 也是走 token：`app.js:155-156` 把 `radius→--r-card`、`fontScale→--fs`，
`docs/02` §10 的两套主题各存一份（`app.js:61` 注释），没有第二份布局代码。

## §4 理由单源

写入口只有一条链：`note.save` → `live.py:722 session.set_reason(seq, args.get("text"))` →
`session.py:651-659 trade["reason"] = str(text or "").strip()`（写的就是**那一笔成交**的字段）。

```
$ Select-String -Pattern '"note"|备注|comment|notes?\s*=' juejinshu\*.py,juejinshu\**\*.py
config.py:109/117（是字段说明的 "note" 文本，不是存储）
blind.py:38: MASK_NOTE = "已隐藏"
（没有第二种备注存储）
```

读侧全部从 `trades[].reason` 派生，没有第二份真源：

- 快照 `trades[]`：`live.py:549` 投影键里有 `"reason"`；
- 图上标记气泡：`live.py:832-840 reason = str(trade.get("reason") or "")`；
- 交易日志窗：`tools.py:82-87` 从 `row.get("reason")` 取；
- 结算买卖点：`settlement.py:101 "reason": str(trade.get("reason") or "")`；
- CSV 第 15 列：`csvio.py:134 str(trade.get("reason") or "")`；
- 存档包 `reasons.json`：`archive.py:773-784` 是**从 detail 的 trades 派生**（`_reasons_of`），
  不是另存一份。

## §5 口径抽查（`docs/04` 四处各抽 1 条）

**费用/涨跌停档位**（`docs/04` §2.1/§2.5）→ `domain/trading.py`

- `trading.py:113` `total = float(amount) * float(rate)`：只有一个数、不取整，
  没有印花税/过户费/最低佣金（`stamp`/`transfer` 恒 0 但键在）—— 与 §0.1/§2.1 一致。
- `trading.py:46-54` 档位 `主板 .10 / 创业板 .20 / 科创板 .20 / 北交所 .30 / 基金 .10`，
  `ST_LIMIT_PCT = 0.05` 且只在 `pct == BOARD_LIMIT_PCT[BOARD_MAIN]` 时降档（`limit_pct_for` 89-95）；
  `trading.py:101` `round(base*(1±pct) + 1e-9, 2)`（`+1e-9` 没省）；
  `trading.py:287-292` 开多 `price >= up - 1e-6` 拒、开空 `price <= down + 1e-6` 拒，
  且这段在 `if side in OPENING_SIDES` 之外的 `else:`（开仓）分支里 → **平仓不判**（§2.5）。

**14 项统计**（`docs/04` §6.1）→ `domain/settlement.py` + `domain/statistics.py`

抽 #7 月均收益率：#6.1 写 `(1+r)^(1/(days/20.4)) − 1`，`r<=−1 或 days<=0 → 0`。

```
statistics.py:48-49  TRADING_DAYS_PER_YEAR = 244.0 / TRADING_DAYS_PER_MONTH = 20.4
statistics.py:149    monthly = _force_one(ratio, days / TRADING_DAYS_PER_MONTH)
statistics.py:120-124 def _force_one(...): if periods <= 0 or ratio <= -1.0: return 0.0
统计口径也核了 #2（statistics.py:132 `long_value = long_qty * price`，只多头）、
#14（statistics.py:109-117 `max(1, len(唯一日期))`）、#13（146 `Σpnl(平仓)/len(平仓)`）、
#5/#6 两键同值（158-159 都是 `ratio * 100`）。
```

**11 列存档**（`docs/04` §7）→ `domain/archive.py:51-55`：11 个列名+列宽与 §7 的
`ARCHIVE_COLUMNS` 逐字同序；`archive.py:73 DATE_DASH = "\u2014"`（全角破折号）；
`archive.py:191-203` 第 5/6 列 `f"{...:.0f}元"`、第 7 列只有「盈」/「亏」、第 8/9/10 列
`{:.2f}%`，第 8/9 列走**简单除**（`monthly_return` 161-165 `total_return/(days/20)`，
年 240）—— 与 §6.4 的「两处公式不同别统一」一致。

**15 列 CSV**（`docs/04` §9/§9.1）→ `domain/csvio.py`

```
csvio.py:45-49 TRADE_COLUMNS 13 项逐字（含「操 作」中间那个空格）
csvio.py:49    CSV_COLUMNS = ("序号",) + TRADE_COLUMNS + ("交易理由",)   → 15
csvio.py:40-42 utf-8-sig / "," / "\r\n"；row_of 里 price .2f、_basis .3f、pnl_pct*100:.2f%、
               成交数量 int、金额/手续费 .2f、开仓行「盈亏情况/盈亏比率」给空串
```

## §5.1 N5 的实测复现（删成交 → 负现金）

脚本 `.tmp\review_n5_delete_trade.py`（`AGENTS.md` T4：`.tmp/` 不入库，只为可复跑留着）：
假资源库 + `allow_t0=True`，把窗口第 2 根的价格改成 100，打「买 100@10 → 卖 100@100 →
买 9900@10」，然后删掉那笔卖平仓。

```
$ python .tmp\review_n5_delete_trade.py
start_index=287  stop=599  cash=100000.00
buy  100 @ 10.00 -> 1
sell 100 @ 100.00 -> 2
buy 9900 @ 10.00 -> 3
  seq=1 买开仓    qty=100   price=  10.00 cash_after=  98997.00
  seq=2 卖平仓    qty=100   price= 100.00 cash_after= 108967.00
  seq=3 买开仓    qty=9900  price=  10.00 cash_after=   9670.00
删前：cash=9670.00  long.qty=9900
删掉 seq=2（卖平仓）后：cash=-300.00  qty=10000  trades=2
RESULT cash_is_negative=True
```

`_check_replay()` 放它过去（剩下两笔都是开仓，持仓只增不减，没有「假平仓」），
`_replay_book()` 于是把第 3 笔的 99,297 元从只有 98,997 元的账上扣掉 → `cash=-300`。

## §6 双盲在内核侧

`kernel/providers/live.py` 的 `_chart_bars()`（910-926）三条分支都只喂**已揭示**的数据：

```
live.py:921-926
    revealed = session.bars            # 唯一裁剪点，已按游标裁过
    if period == "1d":  return revealed
    if period in periods.DAILY_PERIODS: return periods.aggregate(revealed, period)
    return _minute_window(ctx, session, period)
```

- 周/月：把**已裁过的日线**再聚合，未完成组的 `date` = 组内最后一个交易日 = 游标日
  （`docs/04` §4.2 点名的双盲泄漏点，这里没漏）。
- 分钟：`live.py:956-965` 取 `dates = [bar.date for bar in session.bars][-days:]`，
  再 `pack.bars(code, period, _fmt(dates[0]), _fmt(dates[-1]))` —— `end` 就是**游标日**，
  游标之后的分钟一根都不读。
- `_bar_row()`（977-985）：`hide_date` 时 `t` 直接给空串，`o/h/l/c/v` 是那根已揭示 bar 的值，
  没有把日期塞进别的字段。
- 大盘对照：`overlay_ratios()`（465-498）用 `bisect_right(dates, raw)` 取「该根**之前**最后一根
  指数」，只输出比值/百分比，**不给点位、不给日期**（474-475 注释写明「某日点位是时点指纹」），
  覆盖不全时返回 `covered=False` 不画平线。
- 会话层：`session.py:813-814` `hide_date = settings.hide_date and not finished`、
  `symbol: None if hide_name else self.code`、`bar.time = "" if hide_date`
  （`_bar_payload` 861）—— 打码在核内，不是界面遮。
- CSV 打码也由核内算好递进去：`live.py:751-753 mask["name"] = session.label`（假名）、
  `mask["date"] = csvio.MASK_DATE`；`csvio.py` 只认 `mask`，不认识 `finished`。

## §7 到期锁存位

```
session.py:252   self._expired = self._cursor >= self._stop     # 开局就到期的一根局才成立
session.py:284   self._expired = False                          # 只在 close()（放弃这一局）
session.py:533-535 if self._cursor >= self._stop: self._expired = True; self.playing = False
session.py:791   （seek 的 docstring：不动账本、不写权益曲线、不清 today、**不碰 expired 锁存位**）
```

- 置真点只有两处（开局、`next_bar` 到终点）；回落只有 `close()`（放弃这一局）与下一次开局，
  训练过程中没有「往回翻就复位」的路径 —— `seek()`（787-800）只夹游标。
- 拦截面只有开仓：`trading.py:269-271`
  `if side in OPENING_SIDES and expired: raise KernelError("EXPIRED", ...)`；
  `CLOSING_SIDES` 分支（272-283）完全不看 `expired`。
- providers 侧没有第二道「到期就全拦」的闸：`Select-String -Pattern 'EXPIRED|expired' juejinshu\kernel\providers\*.py`
  只命中 `live.py:1128` 的一句注释，命令层把 `expired=self.expired` 交给
  `session.submit_order`（`session.py:559`）→ `validate_order`，一处口径。
- 到期后 `play()` 不再启动（`session.py:431-433`），`next_bar` 也不推进（527）——
  锁存位与播放状态自洽。

## §8 门有没有兜底成绿

`analysis/accept_v0.py` 的骨架：

```
143-193 Gate：def run(...) 前置失败→status="fail"（不是 skip）；fn 抛 StepFail→fail；
             抛任何其它异常→fail（"门自身/产品抛错都要落报告，不许崩"）
1682-1686 by_key = {...}; missing = [key for key in ALL_KEYS if by_key.get(key) != "pass"]
          report["ok"] = not missing and not report.get("fatal")
```

- 退出码由 `report["ok"]` 决定（`1701`），而 `ok` 要求**每一个** `ALL_KEYS` 都是 `pass`：
  没有「没跑到 = 通过」，没有 `skip` 这个状态。
- 全文件的 `except` 只有 8 处（`Select-String -Pattern '^\s*except\b' | Measure-Object → 8`），逐条看过：
  `170/174` 是计 fail；`183` 截图失败 `return None`（**N6**，不影响绿/红）；
  `1403/1426/1585` 在**已经要报 StepFail 的分支里**读 theme.json / 内核日志尾做诊断，
  读不到就给空串；`1676` `except BaseException` 落 `fatal`，而 `fatal` 会让 `ok=False`；
  `1708` 是 `sys.stdout.reconfigure` 的非 TTY 兜底。**没有 `except: pass` 形式的静默放过。**
- 39 个 step 函数每个都有断言（扫 `expect(`/`wait_until(`/`wait_screen(`/`assert`，
  最少的是 `step_tools_journal` 2 处、`step_start_span` 3 处，最多的 `step_note_reason` 19 处），
  没有「跑一遍返回一句好话」的空步骤。
- 另有 `--selfcheck`（`accept_v0.py:1600-1627`）：把 `chart.daily` 的断言故意改坏再跑到那一步，
  要求退出码变 1 且该步红，否则自己返回 1。门有牙齿这件事是被证明过的，不是自称。

## §9 测试质量

全量复跑（本机 `YF_RESOURCE_LIB` 为空，但 `analysis/tests/v1_golden.py` 的 `LIB_PATH`
回落到 `E:\ai_project\trader-pratice\resource_lib`，资源库用例真跑）：

```
$ python analysis\run_tests.py analysis/tests -q -rs -p no:cacheprovider
SKIPPED [1] analysis\tests\test_shell_ui.py:366: 开局已接（04 号票）：这条失败路径改由别的命令覆盖
987 passed, 1 skipped in 269.31s (0:04:29)
```

- 票面记的「985 passed / 3 skipped」= 988 条总数与本次一致；差的 2 条是资源库相关的
  `requires_lib` skip 在本机变成真跑（`test_periods_v1.py:40`、`test_data_calendar.py:71`
  一类的 `pytest.skip("本机没有资源库")`）。
- 唯一的 skip 是 `test_shell_ui.py:366`「开局已接（04 号票）」，属**死用例**（04 落了，
  这条失败路径已有新覆盖），不是掩盖。
- `xfail` 全库 0 处；`pytest.mark.skipif` 4 处，都是环境判断
  （`test_accept_run.py:32` 的 `ACCEPT_V0_SKIP_SLOW`、`test_shell_launcher.py:123/143` 的
  `kernel_available()`、`v1_golden.py:56/57` 的 `requires_lib/requires_v1`）。
- 掩盖风险 1 条 → **N1**（`test_settings_update.py` 的 `except KernelError: pytest.skip`）。
- 钉实现细节 1 条 → **N2**（`provider._SIZE_CACHE`）。其余 `._xxx` 命中都是测试自己的
  假 pack/假 leg（`self._bars`、`self._code`…）与 `app.cdp._send`（要发原始 CDP 输入事件）。

## §10 脏东西

```
$ git status --short
（空，只有我这次要落盘的 .scratch/v0/review.md）
$ git ls-files cache          →  （无）
$ git check-ignore -v cache   →  .gitignore:2:cache/	cache
$ git check-ignore -v .tmp    →  .gitignore:10:.tmp/	.tmp
$ git ls-files analysis/reports
analysis/reports/.gitkeep
analysis/reports/accept_v0.json      # 证据，该入库
$ git status --ignored --short analysis/reports | Select-Object -First 5
!! analysis/reports/t02-home-day-1200x800.png
!! analysis/reports/t02-home-day-1440x900.png
!! analysis/reports/t02-home-night-1440x900.png
!! analysis/reports/t02-live-night-1440x900.png
!! analysis/reports/t02-resource-missing.png
$ git ls-files | Select-String 'tmp|probe|debug|scratch'
.scratch/t10-note-trace.py
.scratch/t10-real-check.py
.scratch/v0/issues/01..14-*.md        # 票据（AGENTS「Issue tracker」规定放这）
```

- `.gitignore` 覆盖齐：`cache/`、`.tmp/`、`__pycache__/`、`*.py[cod]`、`*.log`、
  `analysis/reports/*.png`（注释写明「报告 JSON 保留入库当证据」）。
- 工作区 10 个 `.tmp/*.py`（`lead_visual.py`、`probe_chart.py`、`resolve_*.py`…）**全部未入库**。
- `.pytest_cache/` 没有被 `.gitignore` 点名，但它自带 `.pytest_cache/.gitignore:2:*`
  （`# Created by pytest automatically.`），`git status --ignored` 显示 `!! .pytest_cache/`，不入库。
- `cache/` 里只有 `logs/`、`probe-disabled/`，是 `AGENTS.md` T4 说的运行期状态，未入库。
- 入库的调试残留 → **N3**（两个 t10 实测脚本）。

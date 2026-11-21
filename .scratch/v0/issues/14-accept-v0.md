# 14: accept_v0 端到端门

**What to build:** 一条命令跑完一局随机双盲（跨度 ≥300 交易日），把 `docs/01` 表里每一行的落位都用到，退出码即结论，报告写明覆盖了哪几行、哪行没覆盖。

**Blocked by:** 06, 07, 08, 09, 10, 11, 12, 13

**Status:** ready-for-human（门已建成并实测；红着的 5 条见「交付证据」——3 条等票 10 合入，2 条是产品缺陷，不在本票可改范围）

- [x] 随机开局（跨度 ≥300 交易日），全程用真实输入驱动真实窗口
- [x] `docs/01` 每一行至少被覆盖一次；未覆盖即红，报告列出缺哪行
- [x] 覆盖：8 周期、指标切换、缩放、四向交易、到期拦截、写理由、结算 14 项、跳转、存档续训、CSV、存档包、日夜切换、调色持久化、平板尺寸下按钮 ≥64dp
- [x] 失败时退出码非零，并指出失败步骤与界面控件编号
- [x] 报告落 `analysis/reports/accept_v0.json`，含覆盖映射与耗时

## 交付证据

### 一、三条命令

```powershell
python analysis\accept_v0.py                         # 跑一遍（随机种子，报告落 analysis/reports/accept_v0.json）
python analysis\accept_v0.py --seed 20260101 --keep  # 固定种子、保留临时 JJS_ROOT 与截图（复现用）
python analysis\accept_v0.py --json out.json         # 报告换个落点
python analysis\accept_v0.py --selfcheck             # 证明门有牙齿：故意改坏一条断言，必须变红
```

试跑本票的用例（慢层约 2 分钟）：

```powershell
python analysis\run_tests.py analysis/tests/test_accept_v0.py -q                    # 形状与花名册（0.3 s）
python analysis\run_tests.py analysis/tests/test_accept_run.py analysis/tests/test_accept_host.py -q
```

### 二、一次真实运行的尾行（2026-11-22T00:21:33+08:00，`--seed 20260101`，与仓库里那份报告逐字对应）

```
[accept_v0] 红：note.reason、menu.indicator_params、csv.export、tools.journal、ui.tablet_buttons｜失败 5 步｜覆盖 34/39｜91557 ms｜seed=20260101｜报告 E:\ai_project\juejinshu-worktrees\t14\analysis\reports\accept_v0.json
```

- 开局：`✓ flow.random_start  随机开局 215 ms：跨度 311 交易日、假名 GP85814348、正文无日期/代码`
- 结构：39 步 = `docs/03` §14 的 31 个行键 + 7 个流程键 + `docs/01` §4 的「画线工具不给入口」1 条
- 结算三连：`✓ settle.summary` → `✓ settle.full_stats`（14 项全有值）→ `✓ settle.jump`（点第 2 行 → 那一根）
- 耗时：91557 ms（其中「推到到期」占了 39051 ms，共 311 根；另有两次关内核重起、一个平板实例）。负载重时会到 160–210 s，门里的等待都是 30–120 s

### 三、`--selfcheck`：改坏一条断言就红

```
[selfcheck] 把 status.price 的期望改成「末根收盘 +1」，门必须变红、退出码 1
  ✓ start.entry / start.params / start.span / start.blind / shell.route / flow.random_start
  ✗ chart.daily  74 ms  status.price：期望 10.12（末根收盘+1，selfcheck 故意改坏），实际 '9.12'（真值 9.12）
[selfcheck] 退出码 1，失败 1 步：chart.daily
[selfcheck] ✓ 门有牙齿：一条断言改坏就红
```

### 四、覆盖清单（34 pass / 5 fail）

> 下表「证据」列是**近三次真实运行的实测样例**（seed 20260101 / 777 / 1804636422），
> 数字会随种子和股票变（跨度、价格、根数不必逐字相同）；`duration`/`seed` 以「二」那一行为准。

| 步骤键 | 结果 | 证据（一次实测的 detail） |
|---|---|---|
| start.entry | pass | 首页就绪，唯一入口 `train.start` 可点 |
| start.params | pass | 资金 500000 生效；高级设置可展开（5 项 chip） |
| start.span | pass | 跨度 311 个交易日（300–500 自定义；`--seed 20260101` 抽到 311） |
| start.blind | pass | 双盲两开关独立可关可开；做空已开启 |
| shell.route | pass | 四屏路由 home→settings→home / archive / tools |
| flow.random_start | pass | 跨度 311、假名 GP85814348、正文无日期/代码（开局后扫描） |
| chart.daily | pass | 日｜MA+MACD｜461 根｜蜡烛 1385 根 |
| chart.periods | pass | 8 个周期都切过：5分/15分/30分/60分/120分/日/周/月 |
| chart.indicators | pass | 29/29 个指标各点开一次（主图 6 + 副图 23） |
| chart.zoom | pass | 461→滚轮 384→↑ 320→↓ 384→恢复 461 |
| replay.play | pass | N 逐根 + 4× 播放（推到第 N 根）+ 暂停后 0 增长 |
| trade.four_way | pass | 买开仓 → 卖平仓 → 卖开仓 → 买平仓（各 200 股） |
| live.position | pass | 买开后 200 股（成本、冻结 200）→ 平完 0 股 |
| nav.back | pass | 二次确认三选一；「继续训练」留在第 6 根 |
| **note.reason** | **fail** | `chart.markers` 是空的：`providers/live.py` 写死 `"markers": []`（票 10 的落位） |
| menu.annotation | pass | 文字标注落盘（chart.annotations 1 条） |
| menu.rulers | pass | 时间 123 个交易日 / 幅度 -15.30% |
| menu.stop | pass | 止损 34.39 画上线 → 再点清除 |
| **menu.indicator_params** | **fail** | 右键后 `chart.indicator.panel` 不开；`menu.js` 调 `JJS.chart.paramsPanel()`，`chart.js` 没导出（产品缺陷 1） |
| menu.overlay | pass | 大盘对照 sh000001 开 → 关 |
| menu.chart_settings | pass | 面板比例可读、线宽 1.5、能关 |
| menu.no_linetool | pass | 菜单 8 项、无 `menu.line*`、正文无「画线」 |
| tools.trade_history | pass | 4 行 × 7 列（时间/动作/价格/数量/金额/费用/理由） |
| **tools.journal** | **fail** | 日志只列有理由的成交（`adr/0005`），四笔 `reason` 全空（票 10 连带项） |
| **csv.export** | **fail** | 内核没登记 `csv.export`（`UNKNOWN_CMD`），界面提示「导出功能未就绪」（票 10） |
| session.expiry | pass | 第 311/311 根到期：徽标「已到期 · 只可平仓」、买被拦（0 成交，38.8 s） |
| session.finish | pass | 三选一 → 结算，phase=reviewing（游标锁在 total-1；结算前又扫了一次双盲） |
| settle.summary | pass | 6 项（收益/胜率/盈亏比/回撤/笔数/历时）齐全，摘要含「跨度 · 训练历时 · 笔数」 |
| settle.full_stats | pass | 14 项展开，14 个键都有值 |
| settle.jump | pass | 点第 2 行 → 第 5 根（`markers[].index` 与 `session.index` 同套） |
| tools.orig_detail | pass | 1 行 × 11 列（只读 · history.ini） |
| archive.list | pass | 首页 1 行存档 → 详情 11 列（逐字照 `docs/04` §7） |
| archive.resume | pass | 重起 413 ms → 续训接上第 310 根（= 存档时的游标）→ 放弃回 idle |
| archive.pack | pass | 包 B1.zip（3 项）→ 删 → 导入：收益率一致 |
| archive.delete | pass | 取消不动、确认才删（1 → 0） |
| settings.four | pass | 四段都切过；费率 0.003 → 0.004 |
| theme.daynight | pass | 日 rgb(243,245,249) → 夜 rgb(11,18,32) → 日（只换颜色） |
| theme.persist | pass | accent 改 #123456：落 `theme.json`、重起后仍在 |
| **ui.tablet_buttons** | **fail** | 平板下 12 个按钮里 4 个不达标：`replay.speed.1|2|4` 各 41×30、`order.submit` 64×43（产品缺陷 2） |

### 五、报告 JSON 前 20 行

```json
{
  "ok": false,
  "version": "2.0.0",
  "started_at": "2026-11-22T00:21:33+08:00",
  "duration_ms": 91557,
  "seed": 20260101,
  "resource_lib": "E:\\ai_project\\trader-pratice\\resource_lib",
  "git": {
    "branch": "ticket/14-accept-v0",
    "head": "4e66701"
  },
  "steps": [
    {
      "key": "start.entry",
      "status": "pass",
      "detail": "首页就绪，唯一入口 train.start 可点（资源库就绪 · 正在读取行情清单…）",
      "ms": 535
    },
```

### 六、发现的产品缺陷（未修，归各自的票）

1. **右键「指标参数」点完没反应**（票 08 ↔ 13 的接口没接上）
   现象：`menu.indicator.params` 点完只弹 toast「指标参数由 08 号票接入」，参数面板不出现。
   控件编号：`menu.indicator.params` / 期望 `chart.indicator.panel` 打开。
   根因：`ui/menu.js:274` 调 `JJS.chart.paramsPanel()`，`ui/chart.js` 没导出这个函数。
2. **平板下 3 个速度钮 + 下单提交不达标**（票 02 的平板尺寸只覆盖了 `.act`）
   现象：`JJS_CAPABILITIES=touch=1,dpi=2`、窗口 1200×800 时 `replay.speed.1/2/4` = 41×30、`order.submit` = 64×43；
   其余 8 个按钮正好 104×68。
   期望：高 ≥64dp（`docs/00` §6 下限）、规格 68dp / 宽 104dp（`docs/02` §2）。
   根因：`styles.css:1096` 的 `body[data-touch="true"] .act{...}` 只命中 `.act`；`.speed` 与弹层按钮不在其中。

### 七、等票 10（理由 / CSV）合入后要转绿的三条

`note.reason`（`chart.markers` 空）、`tools.journal`（理由全空 → 日志空页）、`csv.export`（`UNKNOWN_CMD`）。
合入后 `git merge v0-integration` 再跑一次，这三条转绿 + 上面两条缺陷修掉，门即 `ok: true`。

### 八、提交

```
dda0b29 14: 门宿主加真实输入能力（键盘/滚轮/右键/取色滑杆/选文件/重启内核/批量盒子）
d13a11f 14: accept_v0 门成形（39 步/真实输入/报告 + selfcheck），另加形状与慢层用例
a52d024 Merge branch 'v0-integration' into ticket/14-accept-v0
```

### 九、跑批情况（诚实记录）

- 全量 `python analysis\run_tests.py`（`ACCEPT_V0_SKIP_SLOW=1`）：936 passed / 1 failed / 3 skipped（展开见下）；两次跑批各闪 1 条**既有** UI 用例
  （`test_indicators_ui::test_period_buttons_switch_the_chart_and_the_label`、
  `test_replay_ui::test_speeds_really_scale_the_number_of_bars_advanced`、
  `test_shell_ui::test_home_numbers_come_from_the_snapshot`），单跑全绿 —— 负载下的时序抖动，与本票改动无关
  （本票没碰 `juejinshu/**`；`uiapp.py` 只加能力，`click/text/wait_for` 的选择器对 data-id 完全等价）。
- 慢层两条（真跑门 + selfcheck）约 2 分钟，`ACCEPT_V0_SKIP_SLOW=1` 可跳；收工前的集成分支验证请在**不**跳过的前提下跑。

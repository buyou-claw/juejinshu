# 14: accept_v0 端到端门

**What to build:** 一条命令跑完一局随机双盲（跨度 ≥300 交易日），把 `docs/01` 表里每一行的落位都用到，退出码即结论，报告写明覆盖了哪几行、哪行没覆盖。

**Blocked by:** 06, 07, 08, 09, 10, 11, 12, 13

**Status:** resolved

- [x] 随机开局（跨度 ≥300 交易日），全程用真实输入驱动真实窗口
- [x] `docs/01` 每一行至少被覆盖一次；未覆盖即红，报告列出缺哪行
- [x] 覆盖：8 周期、指标切换、缩放、四向交易、到期拦截、写理由、结算 14 项、跳转、存档续训、CSV、存档包、日夜切换、调色持久化、平板尺寸下按钮 ≥64dp
- [x] 失败时退出码非零，并指出失败步骤与界面控件编号
- [x] 报告落 `analysis/reports/accept_v0.json`，含覆盖映射与耗时

## 交付证据

### 一、四条命令

```powershell
python analysis\accept_v0.py                          # 跑一遍（随机种子，报告落 analysis/reports/accept_v0.json）
python analysis\accept_v0.py --seed 20260101 --keep    # 固定种子 + 保留临时 JJS_ROOT 与截图（复现）
python analysis\accept_v0.py --json out.json           # 报告换落点
python analysis\accept_v0.py --selfcheck               # 证明门有牙齿：故意改坏一条断言，必须变红
```

本票的用例（慢层约 1 分钟）：

```powershell
python analysis\run_tests.py analysis/tests/test_accept_v0.py -q          # 形状与花名册（0.2 s）
python analysis\run_tests.py analysis/tests/test_accept_run.py analysis/tests/test_accept_host.py -q
```

### 二、最终那一跑：**全绿 39/39**

```
[accept_v0] 全绿｜失败 0 步｜覆盖 39/39｜55847 ms｜seed=20260101｜报告 E:\ai_project\juejinshu-worktrees\t14\analysis\reports\accept_v0.json
```

同一份代码另两个种子也全绿：`seed=2117346675` → `全绿｜覆盖 39/39｜61912 ms`。
（四次全绿实测的耗时区间 55–62 s；负载重时 90–160 s，门里等待都是 30–120 s。）

39 步 = `docs/03` §14 的 31 个行键 + 7 个流程键 + `docs/01` §4 的「画线工具不给入口」1 条。

### 三、`--selfcheck`：改坏一条断言就红

```
[selfcheck] 把 status.price 的期望改成「末根收盘 +1」，门必须变红、退出码 1
  ✓ start.entry / start.params / start.span / start.blind / shell.route / flow.random_start
  ✗ chart.daily  17 ms  status.price：期望 10.12（末根收盘+1，selfcheck 故意改坏），实际 '9.12'（真值 9.12）
[selfcheck] 退出码 1，失败 1 步：chart.daily
[selfcheck] ✓ 门有牙齿：一条断言改坏就红
```

### 四、覆盖清单（39/39）

> 「证据」列取自最近一次全绿运行的 `steps[].detail`；跨度/价格/根数随种子和股票变。

| 步骤键 | 实测证据 |
|---|---|
| start.entry | 首页就绪，唯一入口 `train.start` 可点（366 ms） |
| start.params | 资金 500000 生效；高级设置可展开（5 项 chip 就位） |
| start.span | 跨度 311 个交易日（自定义 300–500 落到摘要） |
| start.blind | 双盲两开关独立可关可开（'日期 · 名称' → '名称' → 回来）；做空已开启 |
| shell.route | 四屏路由 home→settings→home / archive / tools（首页收起 `nav.home`，设置屏出现） |
| flow.random_start | 随机开局 123 ms：跨度 311、假名 GP85814348、正文无日期/代码 |
| chart.daily | 日｜MA+MACD｜1469 根｜蜡烛 1471 根 |
| chart.periods | 8 个周期都切过：5分/15分/30分/60分/120分/日/周/月 |
| chart.indicators | **29/29** 个指标各点开一次（主图 6 + 副图 23） |
| chart.zoom | 1469→滚轮 1224→↑ 1020→↓ 1224→恢复 1469 |
| replay.play | N 逐根 + 4× 播放 + 暂停后 0 增长 |
| trade.four_way | 买开仓 → 卖平仓 → 卖开仓 → 买平仓（各 200 股，含费用） |
| live.position | 买开后 200 股（成本、冻结 200）→ 平完 0 股 |
| nav.back | 二次确认三选一；「继续训练」留在第 6 根 |
| note.reason | 折叠→展开（「添加理由」）→收起→双击编辑→ seq=4 存「跌破均线减仓」→ 图上圆点出现 |
| menu.annotation | 文字标注落盘（`chart.annotations` 1 条） |
| menu.rulers | 时间 388 个交易日（≈77.6 周）／幅度 21.34→15.71 = -26.38% |
| menu.stop | 止损线 set 21.34 → clear（`chart.stop` 跟着画/擦） |
| menu.indicator_params | 右键「指标参数」直达面板；`SAR.N`：4 → 7 |
| menu.overlay | 大盘对照 `sh000001` 开 → 关 |
| menu.chart_settings | 图表设置可开可改可关（主图 60% · VOL 13% · MACD 27%；线宽 1.5） |
| menu.no_linetool | 菜单 8 项、无 `menu.line*`、正文无「画线」 |
| tools.trade_history | 4 行 × 8 列：时间/动作/价格/数量/金额/费用/理由/操作（票 10 追加「操作」） |
| tools.journal | 1 行（与 `trades[].reason` 同源，`adr/0005`） |
| csv.export | `交易记录-…csv`：5 行 × 15 列（`序号` … `交易理由`），文件真在盘上 |
| session.expiry | 第 315/315 根到期：徽标「已到期 · 只可平仓」、买被拦（0 成交） |
| session.finish | 三选一 → 结算，phase=reviewing（游标锁在 total-1；结算前又扫了一次双盲） |
| settle.summary | 6 项齐全 + 摘要；**结算页的 `settle.csv` 也点过**，`settlement.csv_path` 与 `settle.csv_path` 都有值 |
| settle.full_stats | 14 项展开，14 个键都有值 |
| settle.jump | 点第 2 行 → 第 5 根（`markers[].index` 与 `session.index` 同套） |
| tools.orig_detail | 1 行 × 11 列（只读 · `history.ini`） |
| archive.list | 首页 1 行存档 → 详情 11 列（逐字照 `docs/04` §7） |
| archive.resume | 重起 420 ms → 续训接上第 314 根（= 存档时游标）→ 放弃回 idle |
| archive.pack | 包 `B1.zip`（3 项）→ 删 → 导入：收益率一致 |
| archive.delete | 取消不动、确认才删（1 → 0） |
| settings.four | 四段都切过；费率 0.003 → 0.004 |
| theme.daynight | 日 `rgb(243,245,249)` → 夜 `rgb(11,18,32)` → 日（只换颜色，屏不变） |
| theme.persist | accent 改 `#123456`：落 `theme.json`、重起后仍生效 |
| ui.tablet_buttons | 12 个按钮最小高 68 / 最小宽 104（规格 68/104；`docs/00` §6 下限 64dp） |

### 五、报告 JSON 前 20 行

```json
{
  "ok": true,
  "version": "2.0.0",
  "started_at": "2026-11-22T00:56:14+08:00",
  "duration_ms": 55847,
  "seed": 20260101,
  "resource_lib": "E:\\ai_project\\trader-pratice\\resource_lib",
  "git": { "branch": "ticket/14-accept-v0", "head": "7589b22" },
  "steps": [
    {
      "key": "start.entry",
      "status": "pass",
      "detail": "首页就绪，唯一入口 train.start 可点（资源库就绪 · 正在读取行情清单…）",
      "ms": 366
    },
```

### 六、指纹：门发现的缺陷，修完之后门自己确认了

| 缺陷 | 修前 | 修后（门里的实测） |
|---|---|---|
| 右键「指标参数」点完面板不开（`menu.js` 调 `JJS.chart.paramsPanel()`，`chart.js` 没导出） | `chart.indicator.panel` 不可见，toast「指标参数由 08 号票接入」 | 面板可见，按当前主图指标给输入框；`SAR.N` 4 → 7 即时生效 |
| 平板下 4 个按钮不达标（`styles.css` 的触摸尺寸只覆盖 `.act`） | `replay.speed.1/2/4` 41×30、`order.submit` 64×43 | 12 个按钮最小 68×104，全部达标 |
| 票 10 未合入时 `note.reason` / `tools.journal` / `csv.export` 三条红着（没跳过） | markers 空、日志空页、`UNKNOWN_CMD` | 四态气泡可用、日志 1 行、CSV 15 列落盘 |

### 七、跑批与提交

**全量跑批**（`ACCEPT_V0_SKIP_SLOW=1 python analysis\run_tests.py`）：

```
985 passed, 3 skipped in 210.56s (0:03:30)
```

本票的 14 条用例（含慢层两条：真跑一次门 + `--selfcheck`）：`14 passed in 62.78s`。

- 慢层（真跑门 + selfcheck）约 1 分钟，`ACCEPT_V0_SKIP_SLOW=1` 可跳；收工前的那次验证是**不**跳的。
- 合并票 10 之后的一次全量跑批里，票 10 自己的 `test_csv_ui.py::test_both_export_paths_produce_byte_identical_files`
  闪了一次红（10 s 的 `wait_until` 在负载下没等到）；单跑 3 passed，紧接着的整批 985 passed —— 负载抖动，
  与本票改动无关（本票没碰 `juejinshu/**`）。
- 没有碰产品代码：本票只改 `analysis/accept_v0.py`、`analysis/uiapp.py`（只加能力）、
  `analysis/tests/test_accept_{v0,run,host}.py`、`analysis/reports/accept_v0.json`、票面。

**提交**（不 push）：

```
797c6d1 14: 门收紧（抽屉按钮要求真可点、平板先等实战屏）+ 证据对齐最终报告
4e66701 14: 收票证据（真门 34/39 的实测尾行、selfcheck、覆盖清单、两条产品缺陷）
a52d024 Merge branch 'v0-integration' into ticket/14-accept-v0
d13a11f 14: accept_v0 门成形（39 步/真实输入/报告 + selfcheck），另加形状与慢层用例
dda0b29 14: 门宿主加真实输入能力（键盘/滚轮/右键/取色滑杆/选文件/重启内核/批量盒子）
```

### 八、合并票 10 之后门自己改了什么（都在 `analysis/` 里，没动产品）

1. **四条断言跟着新接口收紧**：`note.reason` 改成 `docs/02` §7.2 的四态（折叠/展开/收起/双击编辑）+ 图上圆点
   （`data-has-reason`）＋按 `dialogs.note.seq` 认「写进了哪一笔」；`tools.trade_history` 允许票 10 追加的「操作」列；
   `csv.export` 改成「提示 `已导出：<路径>` + 文件真在盘上 + 15 列（末列「交易理由」）」；结算页的 `settle.csv`
   在 `settle.summary` 里验（`settlement.csv_path` 与 `[data-test="settle.csv_path"]`）。
2. **宿主补了三个真输入**：`double_click`（第二下 `clickCount=2`，浏览器才合成 `dblclick`）、
   `click_xy(count=)`、`press(modifiers=)` 改成 `rawKeyDown` 且不带 `text`
   —— 原来 `Ctrl+A` 会往 textarea 里插一个 `a`（实测把理由写成了「a跌破均线减仓」）。
3. **浮层收尾更狠**：`ensure_clean` 连指标面板与图菜单一起收（指标面板悬在图上会把后面的点击吃掉，
   `menu.chart_settings` 的关闭就是这么假红过一次）。
4. **`_open_archive`**：抽屉里的按钮一律以 `visible` 为准（`wait_for` 只问「在不在」，抽屉关着时按钮也在 DOM 里）。

## 收票后追加：门稳定性（2026-11-22 上午，评审 B2 的收口）

评审 B2 说「全绿没钉在 SHA 上、稳定树实测到一次红」。这一轮把它当 blocker 修，结论如下。

### 1 门自己修了什么（都在 `analysis/`，不动产品判据）

| 改动 | 为什么 |
|---|---|
| 报告记 `git.head` + `git.head_after` + `dirty`；两者不同标 `stale: true` | 「这次绿是哪份代码的绿」要能回答；跑中被改写就不算数 |
| 汇总行打 `HEAD=<sha>`，`stale` 时追加提示 | 人看尾行就知道被验的是哪份代码 |
| 浏览器掉线（CDP WebSocket 关闭）标 `status: env`、报告 `env_failed`、退出码 **2** | 环境失败与产品红分开：0=全绿 / 1=产品红 / 2=环境（重跑），不再把掉线算成产品错 |
| `cdp.click`：派发期间按住页面重绘（`JJS.holdRender`）+ 目标查不到时重试（3 次，间隔递增） | 4 Hz 整屏重绘会在「读到坐标」与「按下」之间挪走目标（评审实测的那条竞态） |
| 存档抽屉只认**能点的**按钮（`visible && !disabled`），选中态为空就先点一行 | 抽屉重开时 `archiveId` 是 null，按钮可见但灰 —— 之前判「可见」就点了，续训停在 idle |
| 回首页统一走 `_goto_home`：等 `nav.home` 真能点再点、点完等屏切过去，最多 3 次 | 切屏瞬间 `nav.home` 会有一秒不可见，`archive.*` 连挂三步 |
| 双击进编辑、调色提交：没到位就再来一次（各最多 3 次） | 慢机上第一次双击只落到「展开气泡」中间态 |

### 2 顺带修掉的**产品缺陷**（都是这次跑门暴露的，各带回归用例）

| 缺陷 | 现象 | 修法 |
|---|---|---|
| 调色丢更新 | 界面 `--accent` 已变，`theme.json` 仍是旧值，`state.sent` 里连 `theme.set` 都没有 | `pushTheme` 加闹钟（2 s）+ 失败重发；`fetch` 卡住时不再永久占住 `themeInFlight` |
| 日/夜与内核拉齐用了 `theme.toggle` | 两边本就不同步时会翻到第三个状态，`theme.json.theme` 与界面对不上（界面 day、盘上 night） | 改成幂等的 `theme.set {theme}`（重复发无害） |
| 并发写主题 | `theme.set` 并发时旧快照可能后到，把新颜色盖回去 | `theme.set` 串行化，且在飞时只记「待发」，回来后用最新 token 再发一次 |

### 3 稳定性实测（同一 HEAD `d5f87b1`，空闲机器，连续跑）

```
run1 exit=0｜全绿 39/39｜ 81477 ms｜seed=56528758
run2 exit=0｜全绿 39/39｜128961 ms｜seed=1825034411
run3 exit=0｜全绿 39/39｜105377 ms｜seed=717851428
```

连带的两道门：

```
python analysis\run_tests.py -q      → 992 passed, 1 skipped（HEAD d5f87b1）
python analysis\accept_v0.py --selfcheck → 退出码 1，失败 1 步：chart.daily；✓ 门有牙齿
```

**结论**：门在冻结的 HEAD 上可复现地绿；`exit 2` 把「浏览器掉线」单独分出来，所以「绿」不再被环境噪声污染。


### 4 真正的根因（后来抓到的）

`theme.persist` 反复红，最后一版诊断把错误码记下来了：

```
{"cmd": "theme.set", "ok": false, "code": "INTERNAL",
 "text": "命令 theme.set 执行失败：[WinError 5] 拒绝访问。
         '...\theme.json.tmp' -> '...\theme.json'"}
```

不是界面没发、也不是内核没算 —— 是 **Windows 上 `os.replace` 撞上「目标文件正被别人开着」**。
门每 50 ms 读一次 `theme.json` 判落盘，而 `open()` 在 Windows 上不带 FILE_SHARE_DELETE，
正好把那一次替换顶掉；真实用户那边同样的事由杀软扫描/索引器造成。

修在产品侧：`core/store.write_json_atomic` 对 `os.replace` 做忙等重试（20/40/60… ms，最多 6 次），
仍失败才抛；配套两条用例（重试两次后成功 / 一直拒绝要抛）。**修完连续四次全绿**：

```
run1 exit=0｜全绿 39/39｜115496 ms｜seed=956690522
run2 exit=0｜全绿 39/39｜112500 ms｜seed=949018032
run3 exit=0｜全绿 39/39｜ 86751 ms｜seed=754899041
run4 exit=0｜全绿 39/39｜ 73344 ms｜seed=371256895      （HEAD=754fbe7）
```

`python analysis\run_tests.py -q` → **994 passed, 1 skipped**（HEAD `754fbe7`）。

### 5 最终结论（本页收尾）

```
$ python analysis\accept_v0.py
[accept_v0] 全绿｜失败 0 步｜覆盖 39/39｜99555 ms｜seed=567885758｜HEAD=49a7b00
退出码 0          （报告 git.head = head_after = 49a7b00，dirty=0，artifacts_failed=0）

$ python analysis\run_tests.py -q
994 passed, 1 skipped

$ python analysis\accept_v0.py --selfcheck
退出码 1，失败 1 步：chart.daily   ✓ 门有牙齿
```

**绿/红的口径**（这一轮最后定下来的）：退出码 `0` = 全绿；`1` = 产品红；`2` = 环境失败
（浏览器掉线，或页面被慢机饿到 5 秒算不动 `1+1` —— 不算产品错，重跑）。报告里
`git.head` 与 `git.head_after` 不同即 `stale: true`，那份不算结论。

# 04: 开局与日线实战屏

**What to build:** 点「开始训练」→ 按开局参数随机选一只票和一段历史，进入实战屏：顶部状态条（现价/涨跌/开盘/最高/最低/第 N 天）、日线 K 线、进度条。双盲开启时标题是假名、横轴只给 `T-N`。

**Blocked by:** 03

**Status:** resolved

- [x] 开局 15 项参数全部生效（资金/跨度/做空/隐藏日期/隐藏名称/随机或指定等）
- [x] 隐藏日期时横轴不出现月份、标题不出现真名或真日期
- [x] 连续 100 次随机开局都能取到数据，不出现"进场才发现没数据"
- [x] 状态条数字与图上最后一根 K 线一致（现价=收盘，涨幅由前收算）
- [x] 跨度按交易日计算（默认 313，可 300–500 或不限）

## 落点（实现了什么）

`domain/blind.py`（选票选段）

- `pick(resource, span_days, rng=None, pool_filter="stock", symbol=None)` → `BlindPick(symbol, label, start_index, stop_index, total)`；
  **两轮**判定：先找「窗口整段装得下 span 天」的票，全池都装不下才退到「能给出最长窗口且 ≥ `need`」的那只
  （库比跨度短就停在末根，`docs/04` §3）。
- `window_stop_index / window_start_range / window_days / window_capacity / days_prefix`：`span_days` 按**交易日**换算的唯一入口
  （逐根累加 `max(1,trading_days)`，首次 `>= span` 的那根是终点；`<=0` = 末根）。
- `pick_start_index`：`warmup=121`、`need=max(60, span//2)`、抽 32 次、不够取剩余最多（`docs/04` §8）。
- `new_alias(used, rng)`：`GP` + 8 位数字；`MASK_CODE/MASK_DATE/MASK_NOTE/ORIGIN_TICK` 逐字照 `docs/04` §8。
- `pool_codes(resource, pool_filter)`：`stock` 排除 ETF/LOF/基金/债券/北交所，过滤后空则退回全池。

`domain/session.py`（会话）

- `open(settings, pack, seed=None, symbol=None)` / `next_bar()` / `expired`（锁存）/ `snapshot()` / `close()`；
  `submit_order(side, qty, price)` 仍是 `NOT_IMPLEMENTED`（归票 06/07）。
- `bar` 的 `prev_close` 取上一根收盘（`docs/04` §2.5），`change/change_pct` 由它算。
- 双盲：`symbol` 训练中恒 `null`；`symbol_label` = 假名；隐藏日期时 `bar.time=""`。

`kernel/providers/live.py`（分区 + 命令）

- `session/account/chart/trades/dialogs` 五个分区；`chart.bars` **只给已揭示部分**（`Session.bars` 是唯一裁剪点），
  `zoom = {visible: 已揭示根数, total: 同, pct: 100.0}`（全显示，缩放归 05）。
- 命令：`train.start`（15 项 = `settings` 逐项被 `args` 覆盖，不写回设置）、`nav.back`（训练中只问不动）、
  `train.finish`（`settle|abandon|continue`；`abandon` → idle + 关会话，其余留给票 09）、`replay.next`。
- 对外给 06/07/09 的取用口：`live.current_session(ctx)`。

`ui/chart.js`（K 线）

- `render(bars, opts)`：SVG 蜡烛 + 网格 + 右侧价格轴 + 横轴（隐藏日期给 `T-N`，否则 `MM-DD`）+ 最新价标签；
  `opts.lines` 是 08 递均线的钩子（`[{color, data:[v|null,…]}]`），`opts.visible` 是 05 的缩放钩子。
- 同一份数据 + 同一画布不重画（界面 4 Hz 取快照，461 根不必每秒重画 4 次）。

`ui/screens.live.js` + `index.html`（实战屏）

- 状态条 6 个数字（现价/涨跌/涨幅/开盘/最高/最低）+ 进度 `第 N / total 个交易日 · 隐藏日期` + 到期徽标；
- 空态 `暂无数据，返回重新开局`；返回三选一确认框（`confirm.settle / abandon / continue`）；
- `app.js` 只加一个 `JJS.afterRender(snap)` 钩子（各屏往后挂自己的渲染）。

## 新增测试（`analysis/tests/`）

`test_blind_pick.py`（19）、`test_live_session.py`（16）、`test_live_provider.py`（19）、`test_live_ui.py`（7，真窗口 + 真库）。

## 偏离与契约洞（详见提交报告）

1. **`Session.open` 签名多了 `symbol=`**（票面写 `open(settings, pack, seed=None)`）：判据 1 要求「随机或指定」都能开局，
   指定股票得从开局面板传到域层。加的是带默认值的关键字参数，`test_domain_stubs.py` 的签名断言同步到
   `["self","settings","pack","seed","symbol"]`。
2. **`docs/03` §7 的 `session` 分区加了三个键**：`hide_date / hide_name / allow_short`（只增不改）。
   状态条的「· 隐藏日期」与做空按钮的置灰都要读它们，而 §7 的示例里只有 `start` 分区有这三项。
3. **`session.bar.time` 与 `chart.bars[].t` 一起打码**：§10 只写了 `bars[].t`，但状态条读的是 `session.bar`，
   不带日期的口径必须一致，否则同一根 K 线两个字段一个有一个没有。
4. **`docs/03` §7 的 `warmup` 语义**：§8 写 `warmup=121` 且 `low=max(warmup+1,1)` → 起点 ≥122（左侧 122 根）；
   v1 代码是 `warmup=120` → 起点 ≥121。两边都满足「左侧至少 121 根」，本票按文档（121/122）。
5. **训练中返回的三选一需要三个 `data-id`**（§6 只给了 `confirm.yes/no` 两个）：新增
   `confirm.settle / confirm.abandon / confirm.continue`（只增不改），并把 `JJS.menu.confirm(opts)`（menu.js 里
   标着「04/09 的二次确认」的桩）接上 —— menu.js 本身未改。
6. **`train.finish` 的 `settle` 分支**：本票只保证选择回到内核（清确认框、`phase` 不动），结算屏/统计/存档归票 09；
   `replay.next` 也只是「推进一根」，播放/暂停/速度（`replay.play/pause/speed`）归票 05。
7. **`docs/03` §6 没有实战 K 线画布以外的编号**：图上那张 `<svg class="chart-svg">` 用 class 而不是 `data-id`
   （它不是可点元素，§6 的规则是「可点元素必须有 data-id」）。

## 交付证据（2026-11-21）

- 分支 `ticket/04-start-live-chart`（起点票 03 tip `a972042`），收工前合 `v0-integration`（`7578d3e`，无冲突）
- `python analysis\run_tests.py` → **355 passed**（不带 `YF_RESOURCE_LIB`）；带该变量 → 354 passed / 1 skipped
  （`test_shell_ui.py::test_toast_carries_kernel_text_and_dismisses` 在开局成功后按自己的 `pytest.skip` 跳过）
- 真数据校核（`YF_RESOURCE_LIB`，脚本见报告）：
  - 100 次随机开局 **1986 ms 总 / 19.9 ms 每次**，窗口 **313~313 根**（need=156），起点 187~5713，假名 100/100 不同
  - 开局（选票 + 取日线 + 建窗口）13~34 ms；`sz300202` / `GP85814348` / index=0 / total=313 / expired=False
  - 状态条第 1 根：现价 37.00 = K 线末根 close，涨跌 -0.40 = 37.00−37.40，涨幅 -1.07%；开 37.40 高 37.40 低 36.10
  - 跨度：起点 460 → 终点 772，窗口覆盖 313 个交易日（倒掉末根 312 < 313）；`span=0` → total=2803（到末根）
  - 双盲：`session.symbol=null`、`label=GP85814348`、`bar.time=''`、快照里真代码 False / 真日期 False
  - 到期：推 400 次 2 ms，`index=312/312`、`expired=True`、未来 bar 数 **0**、已揭示 773 = 光标+1
- 真窗口（headless Edge 1440×900，真库）：开局到首屏 **116 ms**（461 根已揭示）；
  正文扫描无 `2\d\d\d-\d\d-\d\d`、无 `sh\d{6}/sz\d{6}`；横轴刻度全是 `T-\d+`；蜡烛 400+ 个 SVG 节点
- 截图留证：`analysis/reports/t04-live-day.png`、`t04-live-night.png`（`*.png` 已 gitignore）

## 交付证据（2026-11-21，合入 `v0-integration`）

- 分支 `ticket/04-start-live-chart`（`74f837f`）→ 集成分支 merge commit `6990f87`（`--no-ff`，无冲突）
- `python analysis\run_tests.py` → **355 passed**（收票实测 115 s，连跑两轮）；带 `YF_RESOURCE_LIB` → **354 passed, 1 skipped**（58 s）
- 100 次随机开局：19.9 ms/次、窗口恒 313 根、假名 100/100 不同
- 状态条与末根一致：现价 37.00 / 涨跌 -0.40 / 涨幅 -1.07%（前收 37.40）
- 双盲：快照与页面正文均无日期、无 sh/sz 代码、无真名；`chart.bars[].t` 全空
- 真窗口开局到首屏 116 ms（判据 < 2 s）
- 收票补测（真窗口 idle 冒烟）：`session.index=0` / `symbol=null` / `data.ready=true` / `symbols=3803`、
  `chart.bars=0`、`status.expired` 隐藏 —— 契约 §7「未开局」口径对得上
- 收票时修掉 `test_live_ui.py::test_expired_badge_follows_the_snapshot_latch` 的竞态：界面 4 Hz 轮询会在
  apply 与读徽标之间把服务器那份（未到期）盖回来（探针实测 1/40 ≈ 2.5%，apply→读 间隔中位 9.8 ms）；
  apply 与读并进同一次 eval 后 0/40。这是测试写法问题，不是实现缺陷。

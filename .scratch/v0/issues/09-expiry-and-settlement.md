# 09: 到期拦截与结算页

**What to build:** 走到跨度末端时状态变「已到期 · 只可平仓」，再开仓被拒并给一次原因；点「结束并结算」（或 Enter）出结算页：6 项指标 + 14 项完整统计 + 买卖点列表，点一行跳到那根 K 线。

**Blocked by:** 07

**Status:** resolved

- [x] 到期后买/开空被拒，文案正确，且不重复弹
- [x] 到期仍可卖出/平空，成交正常
- [x] 结束三选一（结算/放弃/继续）行为正确
- [x] 结算 14 项口径与 v1 同局对比一致（至少收益率/胜率/盈亏比/最大回撤四项逐值核对）
- [x] 买卖点列表点行能跳到对应 K 线并定位

## 交付证据（2026-11-21）

- 分支 `ticket/09-expiry-settlement`（起点 `v0-integration` @ `da33736`）
- `python analysis\run_tests.py` → **818 passed, 9 skipped**（+1 条本机既有超预算用例
  `test_replay_ui::test_one_advance_and_one_zoom_paint_under_100ms`：实测「推进一帧（含命令
  往返）153.6 ms」，预算 <100 ms；同一用例在**干净集成分支 `da33736` 上实测 271.5 ms**
  同样失败 —— 与本票无关，属于本机（headless Edge + 2.4 s 快照重建）的既有超预算）。
  9 skipped = 基线 1 条 + **本票 8 条结算屏 UI 用例**：它们要真成交才验得了买卖点/点行，
  而造单的 `order.submit` 归票 07，本分支上还没接（`orders_ready` 夹具会明确 skip 并说明）。
  与票 07 合过一遍的树上这 13 条 UI 用例全绿（见下「与 07 的交叉验证」）。
- 域层：`juejinshu/domain/statistics.py`（14 项 + 6 项，v1 `engine.py:1269-1318` 逐项）、
  `juejinshu/domain/settlement.py`（`books_of/markers_of/build`）、
  `juejinshu/domain/session.py`（`day_hold`/`trade_days`/`active_day_count`/`seek`/
  `mark_finished`/`game_id`）
- 内核：`kernel/providers/settle.py`（`settle_session` 先强平→统计→写档、`settlement` 分区、
  `settle.jump`）、`kernel/providers/live.py`（`train.finish` 不带 `choice` = 只问不动）、
  `kernel/bridge.py`（+`settle.jump`）
- 界面：`ui/screens.settle.js`（6 项 / 14 项展开 / 买卖点 / 三按钮）、
  `ui/screens.live.js`（到期一次性原因 + 捕获阶段拦截 + `expiryNotice()`）、
  `ui/app.js`（`session.finish` 改发不带 `choice` 的那一发）、`ui/index.html`（「帐户盈亏」用字）、
  `ui/styles.css`（14 项展开可滚 + 等宽数字）
- 14 项真数据实测（`span_days=40`，`sz300202` 2013 段，5 笔成交）：资金余额 108236.25 /
  持仓市值 0.00 / 总资产 108236.25 / 帐户盈亏 8236.25 / 盈亏比率 8.23625% / 收益率 8.23625% /
  月均 4.119026% / 年均 62.059205% / 最大回撤 9.357168% / 交易次数 5 / 胜率 66.666667% /
  盈亏比 7.385929 / 平均盈亏 2745.42 / 训练历时 40 天；摘要 7 项与 full 同名字段**逐值相等**；
  同一批数据上 v1 现算的 13 项**全部一致**（差 0 项，容差 1e-9，比率项 ×100）
- 到期：`EXPIRED` + `训练跨度已走完，只能平仓；点「结束并结算」出结果`；平仓照常成交
  （实测到期后卖 500 股成功）
- 三选一：`train.finish {}` → `dialogs.confirm`（settle/abandon/continue），阶段与持仓不动；
  `settle` 强平后持仓 0 且进 `reviewing`、`abandon` 回 `idle` 不写档、`continue` 留在训练且
  `expired` 不回落
- 点行跳转：marker `#2 index 3` → `session.index 3`、状态条那根 = 成交那根；
  真窗口点行同样绿（与 07 合并后实测）
- 写存档接口（票 11 照此实现）：`archive.save_record(session=, settlement=, root=)`；
  桩期抛 `NOT_IMPLEMENTED` 时本票吞掉并记日志，结算屏照出
- 新增测试 5 个文件：`test_stats_full.py`（12）、`test_stats_v1.py`（2）、
  `test_settle_build.py`（7）、`test_settle_command.py`（13）、`test_settle_ui.py`（9）、
  `test_expiry_ui.py`（4）+ 夹具 `settle_helpers.py`
- 与 07 的交叉验证：在临时 worktree 上把 `ticket/07-order-records` 与本票合并（**无冲突**），
  `test_settle_ui.py` + `test_expiry_ui.py` 连续两轮 **13 passed**

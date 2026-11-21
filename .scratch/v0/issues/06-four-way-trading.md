# 06: 四向交易与持仓

**What to build:** B 买、M 卖、X 开空、C 平空、H 持有。买卖后资金、持仓、成本、T+1 冻结在顶部状态条即时反映；未开做空时 X/C 是灰的并给出原因。

**Blocked by:** 05

**Status:** resolved

- [x] 买入后现金减少、持仓增加、成本价正确；卖出后相反
- [x] 做空关闭时 X/C 置灰，点击提示「开局未勾选允许做空」，不产生任何成交
- [x] 做空开启时能开空、平空，空头持仓与多头分开记账
- [x] T+1 生效：当日买入当日不能卖；T+0 开关打开后可卖
- [x] 费用口径与 v1 一致（佣金/印花税/过户费），一笔成交可逐项核对

> 第 5 条的口径以 `docs/04` §0/§2 为准：v1 实际只有**一个费率** `fee = 成交额 × fee_rate`
> （买卖、开平两侧都收，不取整；没有印花税、过户费、最低佣金）。这里的「逐项核对」= 把
> 成交额 / 费率 / 手续费 / 成本价 / 现金 / 盈亏逐格核到 `docs/04` §2.2 的算例上，
> 快照 `trades[].fees` 保留 `{rate, commission, stamp:0, transfer:0, total}` 五个键，
> 其中后两项恒 0 并有测试钉着（`test_fee_is_amount_times_rate_and_nothing_else`）。

## 交付证据（2026-11-21，合入 v0-integration）

- 分支 `ticket/06-four-way-trading`（`fce580c`）→ 集成分支 `e57b3c0`
- `python analysis\run_tests.py` → **779 passed, 1 skipped**（合入后全量）
- 域层：`juejinshu/domain/trading.py`（费用/整手/最大可买/涨跌停/T+1）、
  `juejinshu/domain/session.py`（四向下单、成交记录、持仓、到期拦截、观望计数、强平）
- 算例逐值（`test_worked_example_buy_open_matches_docs_04_every_digit` /
  `..._next_day_close_...`）：`p=10, qty=9900 → amount=99000.0, fee=297.0, cost=10.03, cash=703.0`；
  次日同价平 → `pnl=-594.0, pnl_pct=-0.005982053838484547, cash=99406.0`
- T+1：当日买当日卖被拒、`allow_t0` 打开可卖、`today` 只在**真的换了一根**时归零
  （`test_same_day_sell_is_blocked_by_t1` / `test_t0_switch_makes_the_same_day_sellable` /
  `test_today_resets_only_when_a_new_bar_really_comes` / `test_force_close_ignores_t1`）
- 涨跌停：主板/创业板/科创板/北交所/ST 五档 + 「平仓不判」（`test_board_tiers_are_the_five_from_docs_04`、
  `test_st_only_lowers_the_main_board_tier`、`test_closing_is_never_blocked_by_the_limit`）
- 多空两本账：`test_long_and_short_are_two_separate_books`、
  `test_closing_the_short_computes_its_own_pnl_and_leaves_the_long_alone`
- 做空关闭：`SHORT_DISABLED` + 文案 `开局未勾选「允许做空」`，成交数为 0
  （`test_short_and_cover_are_refused_when_short_is_off`）
- 到期：`test_expired_blocks_opening_but_not_closing`
- 顺带修掉账户串味：`providers/live.py` 的 `account` 训练中取会话冻结值、idle 取当前设置，
  票 12 的 `test_settings_change_does_not_touch_the_running_session` 转绿
- 共 33 条本票测试：`test_trading_rules.py`（12）+ `test_trading_session.py`（21）

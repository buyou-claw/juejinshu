# 07: 下单对话框与交易记录

**What to build:** 点买/卖/开空/平空弹出下单框（数量、价格，默认最大可买），确认后成交；交易记录里能看到每一笔，取消不产生记录。

**Blocked by:** 06

**Status:** resolved

- [x] 数量校验：100 股整数倍、不超过可买量、资金不足有提示
- [x] 价格默认当前价、可手改，成交价与记录一致
- [x] 取消/关闭对话框不产生成交
- [x] 交易记录按时间倒序，字段至少含 时间/动作/价格/数量/金额/费用
- [x] 键盘 B/M/X/C 与点按钮走同一条下单路径（行为一致）

## 交付证据

### 1 落点（`docs/03` §5/§6/§7/§13 范围内）

| 文件 | 改了什么 |
|---|---|
| `juejinshu/kernel/providers/live.py` | `order.open/submit/cancel/hold` 四条命令；`dialogs.order`（`seq/side/label/qty/price/max_qty/error/blocked`）；`trades[]` 收成 §7 的 12 键投影；账户分区接上 `Session.account()`（06 只写了域层，provider 还是桩，见「偏离」） |
| `juejinshu/ui/menu.js`（下单框） | `renderOrder` 按快照画框（默认值只在 `seq` 变时回填，4 Hz 轮询不擦用户输入）；提交/取消/Esc/点框外；错误写在框里；`JJS.menu.openOrder/submit/cancel` 公开面；交易记录表加「金额」列并**按时间倒序** |
| `juejinshu/ui/index.html` | `order.dialog` 的 `order.title / order.max_qty / order.error` 节点，输入框与按钮解禁；13 的止损提示按原注释「搬进框里」 |
| `juejinshu/ui/styles.css` | `.modal-hint / .modal-error`；`.modal-card .stop-hint` 改成框内一行 |
| `analysis/tests/test_order_provider.py` | 22 条内核口径用例 |
| `analysis/tests/test_order_ui.py` | 12 条真窗口用例 |

键位与按钮：`app.js` 的 `KEYMAP` 把 `B/M/X/C/H` 直接派给 `order.buy/sell/short/cover/hold` 这同一个 `data-id`，
两条路径都走同一个 handler → 同一条 `order.open`；`menu.js` 只按快照渲染，不另存一份真相。

### 2 四条 side 的开框默认值（真资源库，`YF_RESOURCE_LIB=…\resource_lib`，seed 20260101）

```
假名 GP85814348  0/313  首根收盘 37.00
order.open buy  : 默认量=2600  默认价=37.0               max_qty=2600   （docs/04 §2.2：int(100000/(37×1.003)//100)×100）
order.open sell : 默认量=2600  默认价=37.15999984741211  max_qty=2600   （次日；可平量 = 持仓）
order.open short: 默认量=2600  默认价=37.0               max_qty=2600
order.open cover: 默认量=1000  默认价=36.650001525878906 max_qty=1000   （次日；空头持仓 1000）
```

界面把价格格式化成 2 位（37.16）；**没改价**就提交时交回 `bar.close` 原值（口径照 `docs/04` §2.1），
改过价就按用户敲的价成交。

### 3 一笔真实成交的账

```
成交行 {"seq":1,"index":460,"time":"2013-03-08","action":"买开仓","price":37.0,"qty":2600,
        "amount":96200.0,"fees":{"rate":0.003,"commission":288.6,"stamp":0.0,"transfer":0.0,
        "total":288.6},"fee_total":288.6,"cash_after":3511.4,"pnl":null,"reason":""}
账     cash=3511.40  equity=99711.40  long.qty=2600  long.cost=37.1110  frozen=2600
       （96200 + 288.6 = 96488.6；100000 − 96488.6 = 3511.4；成本含费 96488.6/2600 = 37.1110）
```

### 4 五条校验（错误码 / 文案 / 框与账）

| 触发 | 错误码 | 文案（框内 `order.error`，`title` 同句） | `trades` | 账 |
|---|---|---|---|---|
| 数量 150 | `ORDER_REJECTED` | `数量必须是100的整数倍` | 不变 | 不变 |
| 数量 0 | `ORDER_REJECTED` | `数量必须大于0` | 不变 | 不变 |
| 平仓量 > 持仓 | `ORDER_REJECTED` | `平仓数量超过持仓：1000 股`（同日还有 `T+1限制：…可平 0 股`） | 不变 | 不变 |
| 资金不足 | `ORDER_REJECTED` | `可用资金不足：需要 10030.00，可用 1000.00` | 不变 | 不变 |
| 做空关闭 | `SHORT_DISABLED` | `开局未勾选「允许做空」`（按钮置灰 + 同一句 `title`） | 不变 | 不变 |
| 到期开仓 | `EXPIRED` | `训练跨度已走完，只能平仓；点「结束并结算」出结果` | 不变 | 不变 |

被拒时 `order.open` 仍写 `dialogs.order`（`blocked=true` + `error`）——**框不关**、原因就在框里；
`order.submit` 被拒则保留原框（`seq` 不变，用户输入不被覆盖）只换 `error`。

### 5 取消、键位等价、记录倒序

```
取消（按钮/Esc/点框外）三次 → trades 3 → 3，框=None，cash 不变      （test_order_ui.py::test_cancel_escape_and_clicking_outside_all_leave_no_trade）
B 与点「买入」：同一 seed 重放两次 → 两笔成交逐字段相同，两次都发 order.open   （test_key_and_button_take_the_same_path）
H → order.hold：不弹框、0 成交、现金不动                                （test_h_sends_hold_and_never_opens_the_box）
记录：0 笔时「暂无成交记录」；3 笔后表头 时间/动作/价格/数量/金额/费用/理由，行序 = seq 倒序
```

### 6 测试尾行

```
python analysis\run_tests.py -q
  810 passed, 1 skipped, 3 deselected            # 去掉的是 05 的三条计时断言（见下）
  811 passed, 2 failed, 1 skipped                # 全套原样：两条失败都在 test_replay_ui.py

deselect（都不是本票的断言，同一分钟在未改动的 da33736 上同样红）：
  test_replay_ui.py::test_one_advance_and_one_zoom_paint_under_100ms     # 实测 119.6~277 ms，阈值 100 ms
  test_replay_ui.py::test_speeds_really_scale_the_number_of_bars_advanced
  test_replay_ui.py::test_zoom_floor_is_thirty_bars_and_the_pct_button_restores_all
基线对照（git worktree @ da33736，同一台机器同一时刻）：
  全套   778 passed, 1 failed（同一条 100 ms 断言，120.3 ms）, 1 skipped
  单文件 test_replay_ui.py  8 passed, 2 failed（同一条 100 ms 断言，214.3 ms）
```

新增文件：`analysis/tests/test_order_provider.py`（22）、`analysis/tests/test_order_ui.py`（12）。

### 7 与 10 / 11 / 09 的接口约定

* **理由列**（票 10）：`trades[].reason` 早就在行里，交易记录表最后一列直接读它；`note.save` 写入后
  下一轮快照就有值。`tools.journal`（13）同样只认 `reason` 非空的成交。
* **结算页明细**（票 09）：快照 `trades` 是 **§7 的 12 键投影**（不含 `code`/`date`/`side`/`pnl_pct`）。
  `settlement.markers` 要的 `return_pct` 从 `Session.trades`（含 `pnl_pct`、真代码、真日期）取，
  别指望快照投影 —— 双盲下真代码也不该进快照（`docs/03` §10）。
* **存档**（票 11）：`Session.trades` 原样（含 `code`/`date`）才是可归档的那份。

### 偏离契约 / 契约洞（要人裁）

1. **06 的账户分区没接上**：`providers/live.py::_account_section` 一直给桩值（现金 = 初始资金、持仓全 0），
   06 的提交只动了 `domain/session.py`。票 07 的「提交后账与记录一致」在快照层面依赖它，本票按最小改动接上
   `Session.account()`（未开局仍取当前设置的预览值）。06 的用例照旧全绿。
2. **`trades[].time` 双盲下不打码**：`docs/03` §10 的遮罩名单只点名 `chart.bars[].t` 与 `session.bar.time`
   （当前根 = 未来的入口）；成交行是已揭示的那一根，且交易记录页要能读出时间、13 的 `tools.journal`
   也直接用 `trades[].time`（它的用例断言真时间）。双盲下成交记录要不要遮日期（v1 只在 CSV 里写
   「日期已隐藏」）留给票 10 / ADR 定，本票**不擅自加**，并在 `docs/03` 没有新增字段的前提下保持 12 键。
3. **`dialogs.order` 的两个增补字段**（只增不改）：`seq`（界面判断要不要回填默认值）与
   `blocked`（这一单根本下不了 → 输入框与提交键置灰、`title` = 原因）。`docs/03` §7 原文只写了
   「`order`」，没定形状，这里按 §7 的默认值风格补齐。
4. **13 的止损提示搬进下单框**：`index.html` 的注释早就写了「07 的下单框接上后搬进框里」。
   搬进去之后点「买入」弹出的框不再被遮罩挡住那条提示（13 的用例 `test_buy_warns_about_the_stop_…`
   照旧能点到它的关闭按钮）。
5. **`price` 原值 vs 显示值**：资源库的 `close` 是 float32（37.15999984741211）。框里显示 2 位，
   没改价时提交回原值（口径照 v1），改过就按用户输入。`max_qty` 仍由 06 用原值算，边界上
   最多差一手（cents 级），未改 06 的口径。

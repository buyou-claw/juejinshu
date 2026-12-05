# 08: 状态条「账户盈亏」

**What to build:** 不点任何面板就能看到这局到现在的总盈亏：总资产减本局初始资金，金额加百分比，赚红亏绿。

**Blocked by:** 06

**Status:** resolved

- [x] 快照新增「本局初始资金」（只增不改）；局中改设置不影响本局数值（用例：改设置后数值不漂）
- [x] 状态条右上显示「金额 + 百分比」，颜色走 token（红涨绿跌），与 K 线同一套
- [x] 空仓、零成交时显示 0.00；复盘态显示这局终值
- [x] 原有「统计」小面板的浮动盈亏保留，两者文案与口径不冲突；术语表把「账户盈亏」与「浮动盈亏」的分工写死
- [x] DOM 断言文本格式（金额两位、百分比两位、正负号）；内核断言与结算页「帐户盈亏」同值
- [x] 720p 下状态条不换行、不挤压现有四格（附图或断言宽度）

## 实现摘要

- `juejinshu/domain/session.py`：`Session.initial_cash`（property）与 `_initial_cash` / `_initial_settings`
  两个字段；开局在 `_reset_book()` 抓一次。读档（`archive.restore_session`）会把 `settings` 整份换成
  存档里那一份（对象身份变了 → 取存档的值），所以复盘态读得到「这局开局时的资金」。
  `_bar_payload()` 增 `text`（四个价格的显示串，`core/format.py` 唯一一份取位）。
- `juejinshu/kernel/providers/live.py::_account_section`：只增 `initial_cash`（开局后读会话抓的值，
  idle 给「下一局」预览）。快照组装其余部分一个字节没动（票 19 在改体积）。
- `juejinshu/domain/settlement.py::markers_of`：只增 `price_text`（结算行成交价显示串，同一条取位规则）。
- `juejinshu/ui/index.html` + `screens.live.js` + `styles.css`：`.acct` 里新增
  `status.account_pnl` 一格（标签「账户盈亏」），`equity − initial_cash` 现算、千分位、全角括号、
  `up` / `down` 两个 token 类上色；`bar.text.*` 接状态条四格价格。样式只加 `.acct-pnl{flex:0 0 auto}`
  一条，没引入第二套字号/间距。
- `juejinshu/ui/screens.settle.js`：结算行价格改印 `markers[].price_text`（老快照退回两位）。
  **说明**：这一处不在派单时给的改动面清单里，但「结算屏价格显示接到 `core/format.py`」这条判据
  只有它能落（结算行是 `screens.settle.js` 覆盖 app.js 的那一层）；改动只有这一个显示分支。
- `juejinshu/core/ids.py`：登记 `DATA_TEST_STATUS_ACCOUNT_PNL`（`data-test` 常量表只增）。
- `docs/02` §4.1 状态条字段表（账户盈亏 vs 浮动盈亏、空态、720p 口径）、`docs/03` §7 三处只增字段
  注释、`GLOSSARY` 三条（账户盈亏 / 浮动盈亏 / 本局初始资金）。
- `analysis/accept_v0.py`：`status.price` 与结算跳转的价格串改用 `core/format.py` 取位（步骤序列与
  40 个键一个没动）；`test_live_ui` / `test_settle_ui` 的同两条断言同步。
- `analysis/tests/test_kernel_server_gzip.py`：golden 从 271064 → **271164**（+100 B：
  `bar.text` 与 `account.initial_cash` 两个只增字段），sha256 随内容换，理由写进 golden 段。

## 交付证据

### 快照与内核（`--lane fast` 内的 9 条）

```
python -m pytest analysis\tests\test_account_pnl_snapshot.py -q  → 9 passed（0.49 s）
```

- **改设置不漂**：开局 10 万 → 买 100 股 → 推 2 根；`settings.update {training, initial_cash: 50000}`
  之后 `account.initial_cash` 仍是 **100000**、`equity − initial_cash` 与改前逐值相等、`cash` 不动。
- **读档**：局中改成 5 万后再 `archive.save` → 关内核重起 → `archive.resume B1`，
  `account.initial_cash` = **100000**（存档里那一局的值，不是改后的 5 万）。
- **同值（内核）**：结算后 `account.equity − account.initial_cash` ==
  `settlement.full.account_pnl`（pytest.approx；这一局有非零盈亏）。
- **价格取位**：0.7844 → `bar.text` 四键都是 `"0.784"`；≥1 元与 `%.2f` 逐字相同；
  结算 `markers[0].price_text == "0.784"`。

### 真窗口（ui 层 6 条，真内核 + headless Edge + 真资源库）

```
python -m pytest analysis\tests\test_account_pnl_ui.py -q  → 6 passed（6.7 s）
```

- 空仓 / 零成交：`status.account_pnl` 文本 **`0.00（+0.00%）`**，整串匹配
  `^[+-]?[\d,]+\.\d{2}（([+-]\d+\.\d{2})%）$`；标签是「账户盈亏」。
- 有持仓：文本金额 = `equity − initial_cash`（±0.005）、百分比 = `pnl / initial × 100`（±0.01）；
  改设置后文本与 `cash` 都不变。
- 实测评据（seed 20260101，真库）：空仓 **`0.00（+0.00%）`**；持多 `-105.88（-0.11%）`
  （内核 −105.8779）；持空 `+90.12（+0.09%）`（内核 90.1220）；复盘 `-113.46（-0.11%）`
  == 结算 `account_pnl = -113.46195`（同一局）。
- **同值（界面）**：结算 → 点「回看 K 线」→ 状态条金额 == `settlement.full.account_pnl`（±0.005）、
  百分比 == `pnl_ratio`（±0.01）；再 `settle.jump` 到更早一根，终值不变。
- **720p（1280×720）真实几何**（`getBoundingClientRect` / `scrollWidth`）：
  状态条高 **48.0**、`scrollWidth 1280 == clientWidth 1280`；五格同一 `top=69.8`；
  四格宽 **82.4 / 21.0 / 21.0 / 20.0**（空仓时的最小形态），新格 **94.3**、右缘 1212 < 1268；
  每格 `scrollWidth == clientWidth`（文字没被裁）；`flex-wrap: nowrap`。
- 价格：注入 0.7844 的快照 → 状态条四格都显示 `0.784`；结算行用 `price_text` → `0.784`。

### 门

```
python analysis\gate.py --lane docs  → exit=0（2.5 s）
python analysis\gate.py --lane fast  → exit=0（224.4 s，1866 passed / 0 failed / 3 skipped）
python analysis\accept_v0.py --seed 43 → exit=0，全绿 40/40，69,098 ms，HEAD=9868f3d
python analysis\accept_v0.py --seed 43 → exit=0，全绿 40/40，70,127 ms，HEAD=c85bb65（终跑）
```

`accept_v0` 第一次跑在 `replay.play` 被别的树的“清残留”杀掉了 headless Edge
（`ConnectionClosedError`，28 步连红）；清残留后两次重跑都是 **40/40 全绿**，
其中 c85bb65 这一跑之后产品代码一个字节没再动（只改票/证据）。这不是产品红。
`chart.periods` 在 seed 43 上 1.9–2.7 s，没有撞票 19 的超时。

### 提交

- `9868f3d` `08: 状态条账户盈亏（快照 initial_cash / 价格三位显示 / 720p 不挤压）`
  —— 钩子 `docs,fast` 绿（1866 passed）。
- `b0dc2d0`、`94c31bd` `08: 收票…` —— 勾选 / `Status: resolved` / 交付证据 / 实测文本样例。
- `c85bb65` `08: 用例时序…` —— 等结算屏可见再点「回看 K 线」、DOM 与内核同帧比；
  钩子 `docs,fast` 绿（1866 passed），随后 `accept_v0` 40/40 终跑。

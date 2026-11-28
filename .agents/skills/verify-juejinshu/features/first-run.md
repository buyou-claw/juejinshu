# 首跑闭环

新用户从首页走到「打完一局并看到存档」的最短完整路径。58 步、23 次点击、约 7 s（sim）/ 12 s（真机）。

## Sub-features

- 开局入口 `train.start`（资源库没就绪时它应当是 disabled）
- 推 K 线：`replay.next` 逐根；训练屏上 `第 1 / 313 个交易日` 会走数
- 下单框 `order.buy` / `order.sell`：价格 `order.price`、数量 `order.qty`、
  仓位档位 `order.frac.1..4`（1/4、1/2、3/4、全仓），`order.plan_reason` 说人话，`order.cancel` 退出
- 持仓行 `status.tools` 展开/收起
- 结算：`session.finish` → `confirm.settle` → `settle.summary` / `settle.return` /
  `settle.stats.toggle`（明细折叠）/ `settle.csv`（导出）/ `settle.again`（再来一局）
- 存档：回首页后 `home.stat.sessions` 加一，`home.archive.row` 是存档列表的一行

## How to get to it (user POV)

1. 打开应用，等在首页（`data.summary` 说资源库就绪，`start.span` 给出这一局的跨度）
2. 点「开始训练」
3. 连点两下「下一根」，看到行情在动
4. 点「买入」，价格/数量按自己的意思改，按下「提交」
5. 继续推几根，点「结束并结算」，确认
6. 在结算屏看收益与统计，导出 CSV
7. 点「再来一局」，回到首页，看累计局数与最近存档

## Driving it with verify-juejinshu

```powershell
& $py analysis\tablet_journey.py --only first_run               # 平板视口（默认 sim）
& $py analysis\tablet_journey.py --mode device --only first_run # 真平板，触摸
& $py analysis\journey.py --only first_run                      # 原始 PC 口径（1440×900）
& $py analysis\accept_v0.py                                     # 39 步版本，覆盖面更宽
```

读报告 `analysis/reports/tablet-journey-sim.json`，看 `steps` 是否 58/58、`geometry` 有没有失败；
`settle.summary` 形如 `跨度 313 天 · 持仓 1 天 · 2 笔`，`home.stat.sessions` 应变成 `1 局`。

## Gotchas

- `order.price` / `order.qty` 用 `fill()`：它会清空再打字。**真平板上 `Ctrl+A` 不生效**，
  于是改成「验选区 → 不成就按真实退格删」，并在打完后 `blur()` 收软键盘（不收的话触摸坐标会偏 54 px，
  点「提交」会落到背景上，界面送 `order.cancel`，表象是「点了没反应」）。
- 结算屏在 780 高下允许滚 42 px（内容型屏）；「整屏不滚」只要求首页与训练屏。
- 存档计数从 0 开始：真机环每次用新的内核根，固定目录会让这一步直接红在 `0 局 vs 1 局`。

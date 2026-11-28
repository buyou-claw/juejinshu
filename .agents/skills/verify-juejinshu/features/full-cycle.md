# 完整一局（长训 + 多周期 + 指标 + 画图 + 大盘对照）

一局从头到尾的重活：78 步、337 次点击、约 38 s（sim 环）。这是「界面在长训下还站得住」的主证据。

## Sub-features

- **推 300 根**：`replay.next` ×300，状态条的交易日计数、图表窗口、指标都要跟得上
- **8 个周期**：`chart.period.5m / 15m / 30m / 60m / 120m / 1d / 1w / 1M`，切完再回 `1d`，
  每次内核快照的周期字段要跟着变
- **缩放三连**：`chart.zoom.in` / `chart.zoom.pct`（回到 100%）/ `chart.zoom.out`，`chart.zoom_label` 会变
- **指标**：`chart.indicator.menu` 打开，选 `chart.indicator.main.BOLL` 与 `chart.indicator.sub.KDJ`
- **大盘对照**：右键菜单进 `chart.overlay`，图上叠一层对照行情
- **画线与标注**：右键菜单工具 → `mark.hint` 提示 → `mark.editor` 写理由（如 `放量突破，试仓`）→ `mark.save`；
  `chart.ruler` 量出时间与涨跌（例：`时间 782 个交易日（≈156.4 周）  起 25.47 → 终 17.55`）
- **工具窗**：`status.tools` 打开统计/持仓
- **下单与结算**：`order.buy` → `order.qty` → `order.submit` → `session.finish` → `confirm.settle` → `settle.csv` → `settle.again`

## How to get to it (user POV)

开局 → 一路点「下一根」到第 300 根 → 把九个周期按钮挨个点一遍 → 缩放到 100% →
打开指标菜单选主图 BOLL、副图 KDJ → 右键图上打开「大盘对照」→ 右键选趋势线画一条，
在弹出的编辑框里写一句理由保存 → 用标尺量一段 → 打开工具看统计 → 买 100 股 →
结束并结算 → 导出 CSV → 再来一局。

## Driving it with verify-juejinshu

```powershell
& $py analysis\tablet_journey.py --only full_cycle    # 平板视口（1363×909 + DPR 2.5）
& $py analysis\journey.py --only full_cycle           # PC 原始口径
```

报告看 `steps` 78/78、每步的毫秒数（`repeat_click` 那一步是 300 下，几秒属正常），
以及每个检查点的 `geometry`。真机上这条会停在第一个 `right_click_menu` 记 `blocked`（见 gotchas）。

## Gotchas

- **触摸屏没有右键**：这条的右键菜单在真平板上走不通，工具轨是 P2 的范围。
  真机环会停在第一步并写 `blocked`，那不算红，但也不能算过。
- 右键菜单是「在图上按右键」而不是点某个按钮，坐标由 `chart.canvas` 的盒子算，
  所以断言要看菜单项（`menu.stop` 之类）而不是看坐标。
- 300 次点击最容易被机器负载拖慢：慢机上这一条会从 20 s 涨到几分钟，
  超时是 `budget.seconds`（420 s）兜底，不是性能判据。

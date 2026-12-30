# 日内分钟线与跨周期聚合

训练中在 5/15/30/60/120 分钟与日/周/月 8 个周期之间自由切换、缩放与左右平移，并保证只揭示游标及以前的 K 线（零未来函数泄漏）。

## Sub-features

- 8 周期按钮 `chart.period.5m` / `15m` / `30m` / `60m` / `120m` / `1d` / `1w` / `1M`
- 缩放控制 `chart.zoom.in` / `chart.zoom.out` / `chart.zoom.pct` 与键盘 `↑`/`↓`、滚轮、双指捏合
- 左右平移 `←`/`→` 与画布拖拽，保持准星读数与成交价全精度对齐
- 分钟缺口提示 `chart.minute_note`：仅在存在真实缺口时展示，日线自动收起

## How to get to it (user POV)

1. 首页点「开始训练」进入实战屏
2. 依次切到 15 分、5 分、60 分与周线，确认工具栏周期标签与 K 线图同步刷新
3. 连续点击放大/缩小按钮并按 `←`/`→` 平移视口，检查画布刻度与图例无溢出或重叠
4. 推进下一根 K 线，确认分钟视图仅多揭示一个交易日对应的分钟序列

## Driving it with verify-juejinshu

```powershell
& $py analysis\journey.py --only intraday
& $py analysis\gate.py --lane seeds
```

读 `analysis/reports/journey.json` 中 `intraday` 段落与 `analysis/reports/seed-matrix.json`，确认全部周期切换与除权/价位档位通过。

## Gotchas

- 分钟线全量拉取后单屏柱子可达数千根，连点 40 下放大在满载机器上耗时会上升，属于时间预算提醒而非功能红。
- 切换不同数据源或样本池时须清分钟聚合缓存，禁止跨标的复用旧 5m 序列。

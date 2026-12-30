# 大盘对照（深证成指）与 CSV 成交导出

训练与复盘中可叠加五只指数（默认深证成指 `sz399001`）对照相对强弱与超额收益，并支持将完整 15 列成交明细与买卖点理由导出为兼容原版的 CSV 文件。

## Sub-features

- 大盘对照菜单 `chart.overlay.menu`：深证成指 / 上证指数 / 创业板指 / 沪深300 / 中小板指
- 对齐基准切换 `chart.overlay.anchor`（当前视口首根 / 开局首根）与超额收益读数 `chart.overlay_alpha`
- 买卖点理由单源：图上气泡、结算明细行与 CSV 导出共用同一理由字段（`AGENTS.md` 硬规矩 6）
- CSV 导出入口：`settle.csv`（结算屏）与 `menu.csv`（实战右键菜单），导出后显示落盘路径 `settle.csv_path`

## How to get to it (user POV)

1. 训练中点工具栏「对比 ▾」选择深证成指，确认主图叠加金色对照曲线与超额收益
2. 点击「视口对齐」切换基准并关闭对照，核对曲线同步变化
3. 买入/卖出并填写理由后结束结算，点「导出 CSV」确认提示条与落盘路径显示，核对 15 列完整导出

## Driving it with verify-juejinshu

```powershell
& $py analysis\journey.py --only full_cycle
& $py -m pytest analysis/tests/test_csv_ui.py analysis/tests/test_domain_csvio.py -q
```

核对 CSV 15 列顺序与 `docs/04` §9 完全一致（`check_docs.py` 第 5 条同步守卫）。

## Gotchas

- `full_cycle` 旅程钉死 `seed=15` 以确保所选标的区间与深证成指有重叠覆盖；随机冷门早期标的可能无完整指数对照。
- 导出 CSV 后断言提示条前必须等待 `settlement.csv_path` 落定再读 DOM，避免抢跑 4 Hz 界面轮询（`review-checklist.md` §8）。

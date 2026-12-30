# 12 维定量体验审计、基线棘轮与形式化不变量

在功能正确之外，用 12 维真实浏览器定量探针、三视口双主题巡检、基线棘轮与 TLA+ 状态机穷举，持续捕获肉眼易漏的体验退化与偶发并发竞态。

## Sub-features

- 12 维定量体验探针（`analysis/ux/probe.py`）：JS/Console 错误、横纵溢出、最小可点边、按钮重叠、跨层遮挡、文字裁切、文字重叠、过小字号、WCAG AA 双主题对比度、A 股红涨绿跌语义色、无标签图标按钮、SVG 图表文字裁切/重叠、置灰开发文案、减动效守卫
- 基线棘轮（`analysis/ux/baseline.py` + `analysis/ux/baselines/`）：按稳定指纹拆出 `NEW`（阻断）/ `STILL`（记账）/ `FIXED`（提醒销账）
- 12 条实时 DOM 变异金丝雀（`analysis/ux/audit.py --canaries`）：逐项注入真实坏 DOM，证明每条探针都能抓红（`review-checklist.md` §1）
- 形式化状态机核验（`analysis/formal/verify_formal.py`）：`UiPhasePinAndPoll` 与 `ThemePersistAndSnapshotLock` 全状态空间穷举 + 6 项故障注入自证
- 确定性随机性质测试（`analysis/tests/test_trading_properties.py`）：多百轮账本守恒、T+1 冻结与前复权跨除权日连续性

## How to get to it (user POV)

1. 在干净环境运行 `gate.py --lane ux`：自动遍历 `1440×900` 桌面、`1363×780` 平板、`392×851` 窄屏与日/夜双主题、减动效，并跑完 12 条金丝雀
2. 运行 `gate.py --lane formal`：自动穷举相位/钉屏/乱序轮询与主题写队列/快照锁两套状态机并验证 6 项注错全命中
3. 核对 `cache/.gate/ux-audit.json` 与 `cache/.gate/formal.json`，确认 `NEW = 0`、`canaries = 12/12`、`fault_injections = 6/6`

## Driving it with verify-juejinshu

```powershell
& $py analysis\gate.py --lane ux --json cache\.gate\gate-ux.json
& $py analysis\gate.py --lane formal --json cache\.gate\gate-formal.json
& $py -m pytest analysis/tests/test_ux_baseline.py analysis/tests/test_ux_probes_canary.py analysis/tests/test_formal_invariants.py analysis/tests/test_theme_and_nav_races_ui.py analysis/tests/test_trading_properties.py -q
```

## Gotchas

- `ux` 与 `formal` 的运行期报告默认写进 `cache/.gate/`（已在 `.gitignore` 中忽略），绝不污染工作树。
- 刷新体验基线须使用 `analysis/ux/audit.py --update-baseline`，严禁用未修复的 `high` 缺陷去标定基线。

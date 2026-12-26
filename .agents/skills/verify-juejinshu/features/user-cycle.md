# Feature: user_cycle（全流程真实触控闭环）

## Sub-features
- **首页与设置四段**：首页参数条（`train.chip.*` 资金/跨度/做空/隐藏/随机）、高级展开（`train.advanced` / `#adv-rows`）、设置四页签（外观日夜间+字号+微调滑杆+重置/导出、训练参数+浮盈百分比、数据页导入入口与打包按钮状态、关于页 12 组快捷键）。
- **K 线推演与工具**：开局进 `live`、`replay.next` / `replay.play` / `1×/2×/4×`、8 周期切换与收起、BOLL/KDJ 指标参数实时编辑（`ind.*`）、缩放按钮/百分百复位、`chart.pan` 横滑、双指 `pinch`、`chart.more`（`draw.rail.more` 开关 + 长按主图）标注气泡、测距标尺、停画与线宽。
- **触控画线与放大镜**：`draw.rail.segment` / `draw.rail.h` / `draw.rail.golden` / `draw.rail.rect` / `draw.rail.polyline` 与实时放大镜（`svg.chart-overlay [data-role="loupe"]`）、选线浮条（移动/完成/删线/撤销兜底）、工具轨撤销（`draw.rail.undo`）、双手点击取消装填。
- **四向交易与标尺笔记**：`order.buy` / `sell` / `short` / `cover` 含比例键、T+1 当日卖出拦截确认条、成交标记点击/长按改理由、持仓浮盈统计面板、三页签工具抽屉（日记/原名/明细含 `trade.delete` 删单笔）。
- **大盘对照与复盘读档**：五指数切换（`sz399001` / `sh000001` / `sz399006` / `sz399300` / `sz399005`）并校验 `covered` 与轨迹、`视口对齐`/`起点固定`、超额 `α`、`5m` 分时叠加、结算 14 项指标、CSV 导出、复盘回看补画、再来一局回首页；从存档抽屉 `archive.resume` 读档只读回看后，检验禁用推进与复盘加线持久化，点击「返回」无确认直回首页并重开复验。

## How to get to it (user POV)
- 首页（`home`）以 `0 局`、`seed=42` 起步，经「开始训练」进入 `live`，推演、交易、画线、大盘对照、结算回看，再由 `home.archive.row` 重开只读复盘。
- 对应规格：[analysis/ux/journeys/user_cycle.json](../../../../analysis/ux/journeys/user_cycle.json)（297 步，真实点击/输入/触控，零 `command` 绕路与可输入格 JS 设值）。

## Driving it with verify-juejinshu

```powershell
$py = ".venv\Scripts\python.exe"
$env:YF_RESOURCE_LIB = "<resource_lib>"
& $py analysis\tablet_journey.py --mode sim --only user_cycle
& $py analysis\tablet_journey.py --mode sim --viewport 1363x780 --only user_cycle
& $py analysis\tablet_journey.py --mode device --adb "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" --serial <device-serial> --only user_cycle
```

## Gotchas
- `user_cycle` 设了 `requires_touch: true`：走 `tablet_journey.py`（`--mode sim` 与 `--mode device` 均开 `touch_mode=True`，使所有点击派发成真实触摸）。桌面 `journey.py --all` 会将其标记为 `blocked`。
- 实测真机（Xiaomi M367FC）时，已安装的 `1.0.0` 发布版 APK 关了 `WebView` 调试，真机闭环须走 Chromium Edge `--mode device`（勿未确认覆盖安装调试 APK）。
- 零资源库首跑异常门另外由 `python analysis\journey.py --only empty_state` 验证。

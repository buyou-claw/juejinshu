# 规格 · 平板适配 P1：视口站得住 + 每帧成本收敛

- 批次：`tablet-p1`（平板阶段第一刀；后续 P2 触摸/工具轨、P3 容器、P4 数据包与 `accept_tablet`）
- 依据：`adr/0016`（平板开工、尺寸基线、先收包体）、`adr/0018`（划线交互，P2 用）
- 目标机：Xiaomi Pad 9 Pro Max（`M367FC` / `yingtian`），Android 17，Edge 158，DPR 2.5

## Problem Statement

在平板真机上打开同一份界面，训练屏是「看得见、但用不住」的状态：

- **底部被裁**：横屏全屏逻辑视口 1363×909，用浏览器标签打开只有 1363×780。界面按 1440×900 设计，实测页面文档高 876 CSS，比 780 的视口高出 96 px —— 最下面一行 `T-416 / T-364 …` 日期标签正好卡在边缘外，MACD 副图被压成一条细线，指标读数看得见、图看不见。
- **每帧都在搬大包**：训练态一帧快照实测 86 KiB，最坏（1780 根 + MA/MACD 两组指标序列）745 KiB；界面 4 Hz 轮询、播放时 10 Hz，全部走一次 WiFi + 一次 JSON 解析。`chart.indicators` 一项就占 443 KiB，浮点写成 `4.820000171661377` 这种 17 位。
- **静止也在重绘**：没有新数据时，界面仍然每 250 ms 整屏重画一遍；2.5 倍 DPR 的屏上这是纯粹的发热与耗电。
- **线条发虚**：canvas 没有按设备像素比放大 backing store，2.5 倍屏上 K 线是「放大后的低分辨率位图」。

这四件事叠在一起，让「平板上的卡」无法归因：是触摸逻辑、是 745 KiB 的搬运、还是 2.5 倍 DPR 的填充？

## Solution

先把**渲染底座**做对，再碰触摸：

1. 界面在 1363×909（全屏）下完整成立，在 1363×780（浏览器标签）下不崩、功能可达、不再把轴标签丢掉；
2. 同一局同一帧的快照体积降到原来的十分之一量级（最坏 ≤400 KiB 原始、≤100 KiB gzip）；
3. 没有新数据的帧不重绘；
4. 2.5 倍 DPR 下 K 线与文字清晰，但填充成本封顶在 2 倍。

做完这一批，PC 上的观感不变、门的 39 步不变，平板才具备「上触摸」的前置条件。

## User Stories

1. 作为在平板上练一局的人，我希望底部日期轴完整可见，这样我能知道当前走到第几根。
2. 作为在平板上练一局的人，我希望 MACD 副图有可读的高度，而不是被压成一条线。
3. 作为在平板上练一局的人，我希望图表区吃满「去掉状态条和操作条之后」的全部高度，而不是留一条空白或溢出。
4. 作为在平板上练一局的人，我希望浏览器标签模式下即使矮 96 px，也能看清主图并点到所有按钮。
5. 作为在平板上练一局的人，我希望 K 线、均线、坐标文字在高分屏上是清晰的，不发虚、不毛边。
6. 作为在平板上练一局的人，我希望界面在切换主题、切周期、缩放时都不出现「跳一下」的重排。
7. 作为在平板上练一局的人，我希望长训（300 根以上）时界面不烫手、不掉帧。
8. 作为在平板上练一局的人，我希望播放（10 Hz）时推进仍然跟手，不因为数据搬运而卡顿。
9. 作为作者，我希望同一局同一帧的快照体积有可复现的基线数字，这样性能回退能被门抓住。
10. 作为作者，我希望浮点收敛只作用在图形数据上（K 线与指标序列），账目、结算、统计的精度一分不动。
11. 作为作者，我希望静止时不做无意义的重绘，且这件事有可观测的判据，而不是靠肉眼。
12. 作为作者，我希望 DPR 上限是显式常量（2），换到 3 倍屏也不会把填充成本翻三倍。
13. 作为调试者，我希望在 PC 上用 1363×909 与 1363×780 两种视口就能复现平板上的布局问题，不必每次都占着真机。
14. 作为调试者，我希望「视口高度不够」的表现是一条明确的降级规则（裁哪、保哪），而不是各处零散的 `min-height`。
15. 作为维护者，我希望这一批不新增任何前端依赖、不改快照的字段形状，只改数值精度与传输编码。
16. 作为维护者，我希望 `accept_v0` 的 39 步在这一批之后仍然全绿，且不需要改任何一步。
17. 作为维护者，我希望新增的断言都能在改动前后一红一绿，而不是「看起来对」。
18. 作为维护者，我希望这一批做完后，P2 的触摸与工具轨只需要关心交互，不需要再回头处理布局或性能。

## Implementation Decisions

**模块**

- 界面层：`juejinshu/ui/styles.css`（三段式高度分配、副图最小高度、轴标签钳位）、`juejinshu/ui/chart.js`（canvas 尺寸与 DPR、绘制跳过）、`juejinshu/ui/app.js`（快照比较与渲染短路）。
- 内核层：`juejinshu/kernel/server.py`（`Accept-Encoding: gzip` 时压缩 `/api/snapshot`）；`juejinshu/kernel/api.py` 之后新增一个纯函数式的「快照瘦身」步骤，只作用于 `chart.bars` 与 `chart.indicators` 两个数组。

**接口与契约**

- `GET /api/snapshot` 增加 `Content-Encoding: gzip` 支持（客户端带 `Accept-Encoding` 时），**响应体语义不变**；不新增字段。
- 快照里只有 `chart.bars[].o/h/l/c/v` 与 `chart.indicators.*` 的数值收敛到 **3 位小数**；`account` / `trades` / `settlement` / `settings` 一律不动。
- `capabilities` 不变（`touch` / `dpi` 够用）。
- 布局降级规则（写进 `docs/02` §2）：视口高 ≥880 用完整三段式；<880 时**先压主图、后压副图**，副图保底 96 px；主图高度不得低于 280 px；仍不够则允许页面纵向滚动，但状态条与操作条必须常驻可见（`position: sticky`）。

**交互**

- 拉取到与上一帧序列化结果完全相同的快照时，只更新内部状态、不调用任何 `render*`（`state.snap` 仍更新，避免「点了没反应」的错觉）。
- canvas backing store = CSS 尺寸 × `min(devicePixelRatio, 2)`；`ctx.setTransform(scale, 0, 0, scale, 0, 0)` 一次设定，绘制代码保持 CSS 像素坐标。
- 窗口尺寸变化（含旋转、浏览器地址栏收起）走已有的 `ResizeObserver`，重设 backing store 并重绘一次。

**不做**：不改轮询频率（仍 250 ms / 100 ms）、不改快照字段形状、不引入压缩库（用标准库 `gzip`）、不改 `accept_v0` 的步骤。

## Testing Decisions

**什么算好测试**：只断言外部可观察行为 —— 视口与页面几何（`scrollHeight` / `clientHeight` / 元素 `getBoundingClientRect`）、可见读数（`data-test`）、HTTP 响应字节数与编码、以及与帧相关的浏览器计数器（CDP `Performance.getMetrics` 的 `LayoutCount` / `RecalcStyleCount`）。不查 CSS 变量名、不查函数是否被调用、不比对像素快照。

**唯一缝（seam）**：`analysis/uiapp.App`。它已经能一次给到「真内核 + headless Edge + CDP + `window_size` + `env`（塞 `JJS_CAPABILITIES`）」，这一批的所有断言都挂在这一个缝上，不新增第二个。需要的两处小幅扩展：

- `App` 增加读 CDP 指标的方法（`Performance.getMetrics`），供「静止不重绘」判定；
- `App` 增加「带 `Accept-Encoding` 拉一次快照并返回字节数/编码」的取值方法，供体积判定。

**测哪些模块**

- 布局：`analysis/tests/test_shell_tablet_layout.py`（新）—— 在 1363×909 与 1363×780 两种 `window_size` 下开首页与训练屏，断言几何与可见性。
- 体积与编码：`analysis/tests/test_kernel_server_gzip.py`（新）—— 起真内核、真开局，断言 raw 与 gzip 字节数、`Content-Encoding`、以及 `bars/indicators` 的小数位。
- 静止不重绘：`analysis/tests/test_ui_idle_redraw.py`（新）—— 进训练屏、停手 1 s，断言 `LayoutCount` 增量 ≤2；再推进一根，断言有增量。
- DPR：并入 `test_shell_tablet_layout.py` —— 断言 `canvas.width === cssWidth × min(dpr,2)`（用 `JJS_CAPABILITIES` 或窗口 DPR 控制）。

**先例**：`test_shell_ui.py`（几何与尺寸断言）、`test_chart_daily` 段在 `accept_v0` 里的读屏方式、`test_uiapp_smoke.py`（App 起停与 `data-test` 读数）、`journey.py` 的 `full_cycle`（长训 300 根的既有路径）。marker 沿用 `ui` + `slow`，进 `fast` 车道。

## Out of Scope

- 触摸手势（单指拖 / 双指捏合 / 长按 600 ms）、工具轨、连续线段 `polyline`（P2，`adr/0018`）。
- APK 容器、Chaquopy、内嵌 CPython（P3）。
- 数据包格式、打包器、首次导入、SAF（P4）。
- `accept_tablet` 与真机门（P4）。
- 轮询频率调整、二进制协议、WebSocket。
- 任何像素级视觉回归。

## Further Notes

- 这一批**不需要平板在线**：全部在 PC 上以 `window_size=(1363,909|780)` + `JJS_CAPABILITIES=touch=1,dpi=2.5` 复现与验收；真机只做最后一次目视确认。
- 体积目标的两个数（最坏 raw ≤400 KiB、gzip ≤100 KiB）来自实测。raw 侧可复现的那份读数在
  `analysis/reports/snapshot_size.json`（票 02 的夹具：float32 精度假库、seed `20260101`、跨度填满资源库
  → 1902 根 K 线 / 1780 个交易日窗口、MA+MACD）：收敛前 **562.5 KiB** → 浮点 3 位 **264.6 KiB（47.0%）**
  → 再 gzip **67.9–69.6 KiB（12.1–12.4%）**；单做 gzip 是 **218.2–218.9 KiB（38.8–38.9%）**，两个加起来才够。
  gzip 那一段**随 zlib 构建浮动**（zlib 1.3.2 → 69558 B，zlib-ng 1.3.1 → 71286 B），所以它是量级参考、
  不是判据；判据只看 raw（raw 只取决于数据与小数位，同一夹具逐字节可复现）。
  原稿那组数（745 KiB / 48.7% / 12.8% / 单 gzip 26.8%）是更早一次真库粗测，两个比值的量级与实测一致
  （47.0% / 12.1%），只有「单做 gzip」这一项实测偏大——结论不变：**先收浮点，再压传输**。
- 做完这一批再看 P2：如果那时真机上仍觉得慢，下一步动的是「轮询降频 / 增量帧」，而那需要新 ADR。

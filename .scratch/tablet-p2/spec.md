# 规格 · 平板 P2：触屏手势 + 工具轨（画线从「能画」到「好用」）

> 批次 `tablet-p2`；阶段 **P2**（`docs/02` §12、`AGENTS.md` 硬规矩 8）。
> 依据：`adr/0018`（划线交互与连续线段）、`adr/0016`（平板开工、契约只增不改）、`adr/0012`（视图游标与交易游标分离）、
> `adr/0014`（画线八项）、`docs/02` §2 / §7.1 / §7.3 / §7.6、`docs/05` §12–13。
> 前置已交付：P1（`tablet-p1` 五票，合入 `e884c06`；`e2e` 39/39、`fast` 1167）。
> 术语按 `GLOSSARY.md`：**工具轨** / **装填模式（armed）** / **连续线段**。票：`.scratch/tablet-p2/issues/01…09`（9 票，全部 `ready-for-agent`）。

## Problem Statement

P1 把「放在平板上还成不成立」的**几何**与**每帧成本**解决了：1363×909 不滚、三级下限成立、静止帧不重绘、
最坏帧 raw 264.6 KiB / gzip 72.0 KiB。但**手指这件事一行没写**：在 `juejinshu/ui/` 里搜 `touchstart`、
`pointerdown`、`pinch`、`longpress`，命中 **0**。P1 只落了 `data-touch` 尺寸 token 与 `<kbd>` 隐藏
（`styles.css` 1202–1215），交互分支仍然只有 PC 一条。

于是平板上的用户面对四件具体的事：

1. **点不中。** `analysis/tablet_allowlist.json` 记着 **43 条**欠账：41 条是真的小（40 个可点控件 + 1 条提示条 `app.toast`），
   外加 2 条机制本来就不会红、只是登记错了（`train.start` 104×48 够 48 但不够 68 口径；`state.empty` 215×57 是占位框）。
   41 条小的里面，周期 8 键 26 高、缩放三连 20 高、指标三键 28 高、导航五件 33 高（`nav.home/back/tools/archive/settings`，
   与 `theme.toggle` 同高）、参数 chip 五项 32 高、
   图上买卖点 24×24、持仓数量输入框 21×16 —— 手指点这些要「点两次中一次」，而验收门一直把它们记成「欠账」而不是红。
2. **画一条线要 4 个动作、6 秒以上。** 触屏上的路径只能是「长按 600 ms → 等菜单 → 找那一项 → 再点图上两个点」，
   而手指压下去的位置就是落点，落点正被指尖盖着（PC 有 hover 十字线，平板没有）。`chart.crosshair` 在
   DOM 里是个 `<div>`、在代码里是个空函数（`chart.js` 的 `crosshair()`），没有可用读数。
3. **平移没有实现。** `docs/02` §7.4 写着 `← → 平移`，`app.js` 的键位表也把 `←` 映射到 `chart.pan.left`，
   但全仓库没有 `data-id="chart.pan.left"` 的节点、也没有 `chart.pan` 命令 —— 按下去 `byId` 拿到 null，
   一个命令都不发。所以「单指拖动平移」没有可复用的语义，得从头定。
4. **真机门对画线是关着的。** 体验环 `--mode device` 里 `first_run` 已经 58/58 步走完（23 次触摸 12.3 s），
   但 `full_cycle` 与 `drawings` 在第一步就记 `blocked`：触摸屏没有右键。P1 那句「一局真的走完了」只覆盖了
   下单那条路，**画线、指标、大盘那半局在平板上从未被走通**。

一句话：P1 之后平板「看得见、点得中」，但「用得动」还没有。

## Solution

按 `adr/0018` 的七条做成产品，再把 43 条欠账清干净（41 条真的小按四种机制清、2 条登记纠正）—— 后者是 P2 的**机械完工判据**（`docs/05` §12.5）：

1. **手势层**：单指拖 = 平移、双指捏合 = 缩放、长按 600 ms = 出图表菜单、双击 = 退出装填/结束连续线段。
   能力开关只有一个：`capabilities.touch`（落在 `body[data-touch]`），不看 `pointerType`。
2. **工具轨**：实战屏左缘常驻 48dp，六键（连续线段 / 水平线 / 黄金分割 / 矩形 / 更多 / 撤销），只在 `training` + 触摸时出现。
3. **装填模式**：点工具 → 高亮 + 图上提示「画趋势线：拖两个点」；单指画、双指照样平移缩放、双击退出、
   画完一条自动退出（连续线段除外，它要连点顶点）。
4. **准星 + 磁吸**：按下拖动时指尖上方 56dp 出十字准星与读数（价格 / `T-N`），落点取准星；吸到最近的开/高/低/收或整价位（12dp），
   吸住时空心变实心；抬手才提交，抬前可回拖修正。
5. **连续线段（第九种 `kind=polyline`）**：开口折线，顶点 ≥2 才成形；单指点一下加一个顶点，双击或浮动条「完成」结束；
   撤销先删最后一个顶点、删完顶点才撤销整条。
6. **选中即编辑**：点线即选中（加粗 + 每顶点 24dp 手柄 + 浮动条 删除/撤销/完成），拖手柄改顶点，点空白取消。
7. **误画兜底**：每次新增/删除后 4 s snackbar「已画连续线段　撤销」，一次点击回滚（走 `draw.undo`，栈仍 20）。
8. **欠账清零**：41 条小的按四种机制各自清掉（抬盒子 38 / 加命中垫 1 / 不是控件 1 / 改交互归属 1），
   `entries` 与 `deferred` 两段都清空，四视口 + 真机两环仍绿。

## User Stories

1. 作为在平板上练一局的人，我希望单指在图上横向拖动就能把图往左拉看更早的 K 线，这样我不必去找键盘。
2. 作为在平板上练一局的人，我希望两指捏合能缩放、两指拖动也能平移，这样我一只手就能改视野。
3. 作为在平板上练一局的人，我希望长按图表 600 ms 能弹出和 PC 右键完全一样的菜单，这样我不会遇到「平板少一半功能」。
4. 作为在平板上练一局的人，我希望双击能退出「正在画」的状态，这样点错了不用去别的角落找取消。
5. 作为在平板上练一局的人，我希望实战屏左缘常驻一排画线工具，这样画线不必先长按再翻菜单。
6. 作为在平板上练一局的人，我希望点了工具之后图上有明确提示「现在要我做哪一步」，而不是靠猜。
7. 作为在平板上练一局的人，我希望画线时落点显示在指尖上方 56dp 的准星处，这样我的手指不挡住我要对的那根 K 线。
8. 作为在平板上练一局的人，我希望准星能吸到最近的开/高/低/收或整价位，并在吸住时给我一个明确的视觉反馈，这样我不用瞄到像素级。
9. 作为在平板上练一局的人，我希望抬手之前还能回拖修正，这样我不必「画错了再删」。
10. 作为在平板上练一局的人，我希望画完一条线自动退出装填，这样我不会连点出两条重叠的线。
11. 作为在平板上练一局的人，我希望装填时双指仍然能平移缩放，这样我能一边对位一边调整视野。
12. 作为在平板上练一局的人，我希望有一条工具能沿一段趋势连点几个顶点画出折线，这样「一段趋势分三段」能真的画出来。
13. 作为在平板上练一局的人，我希望折线双击或点「完成」才结束，这样我点得快一点也不会被当成画完。
14. 作为在平板上练一局的人，我希望点一下已经画好的线就能选中它，不必再走长按菜单。
15. 作为在平板上练一局的人，我希望选中后每个顶点上出现 24dp 的手柄，拖它就能改那个顶点。
16. 作为在平板上练一局的人，我希望点空白处就取消选中，而不是把线删掉或改坏。
17. 作为在平板上练一局的人，我希望删除一条线只需要「点线 → 删除」两个动作。
18. 作为在平板上练一局的人，我希望误画之后 4 秒内有一个「撤销」按钮可以点，这样我不必记住撤销栈在哪。
19. 作为在平板上练一局的人，我希望连续点画的折线按「先去掉最后一个顶点、再整条撤销」的顺序回退，这样撤销符合我画它的顺序。
20. 作为在平板上练一局的人，我希望周期、缩放、指标、导航这些常用小按钮能一次点中，而不是靠运气。
21. 作为在平板上练一局的人，我希望首页的参数、结算页的三个按钮、图上的买卖点都能一次点中，这样我不用反复试。
22. 作为在平板上练一局的人，我希望竖屏时操作条能横向滑动，把 `1x/2x/4x` 划出来，而不是被裁掉且划不动。
23. 作为在平板上练一局的人，我希望触摸界面里不再出现「右键」「悬停」这类我做不到的说法。
24. 作为作者，我希望「平板一局的画线那一半」能在真机上真的走完，而不是在第一步就记 `blocked`。
25. 作为作者，我希望手势的判定阈值（8dp 位移 / 600 ms 长按 / 280 ms 双击 / 24dp 手柄）只在一处定义，改一次全场生效。
26. 作为作者，我希望平移不改内核、不改快照字段，只在渲染层有一个受钳位的偏移量 —— 视图游标与交易游标仍是两条线（`adr/0012`）。
27. 作为作者，我希望 `polyline` 的加点、改点、撤销都走内核现有的「动作栈」语义，而不是界面自己记账。
28. 作为作者，我希望欠账表清零之后，机制不再打印「可以从表里删」，而是真的没有东西可打印。
29. 作为维护者，我希望 `accept_v0` 的 39 步一步不改仍全绿，`fast` 车道条数只增不减。
30. 作为维护者，我希望 `check_docs` 仍能拦住「文档里的编号/命令/kind 与代码对不上」，包括这次新增的那几条。
31. 作为维护者，我希望这次不引入任何前端依赖、不引入 `<canvas>`、不改快照字段形状。
32. 作为维护者，我希望 43 条欠账里那两条「登记错了」的条目在这次一起纠正，别让它继续冒充欠账。

## Implementation Decisions

**模块（谁归谁）**

| 位置 | 责任 |
|---|---|
| `juejinshu/ui/gesture.js`（新） | 手势识别唯一入口：pointer 事件、阈值常量、平移偏移、捏合缩放、长按、双击 |
| `juejinshu/ui/draw.js`（新） | 工具轨、装填状态机、准星与磁吸、连续线段草稿、选中与手柄、snackbar |
| `juejinshu/ui/chart.js` | `polyline` 的渲染、渲染窗口的 `from` 带上平移偏移、覆盖层容器（准星/橡皮筋/手柄） |
| `juejinshu/ui/menu.js` | `arm()` 抽出「取点模式」供工具轨复用；`menu.draw.polyline` 接上；`openChart()` 允许工具轨调用 |
| `juejinshu/ui/app.js` | `data-touch` 已由快照写入；把 `chart.pan.left/right` 真的接上（现在点了没落点） |
| `juejinshu/ui/index.html` / `styles.css` | 工具轨、snackbar、浮动条的 DOM 与样式；48/68 命中的触摸覆盖块 |
| `juejinshu/kernel/providers/live.py` | 第九种 kind、点数规则、`draw.vertex`、撤销动作 |
| `juejinshu/kernel/bridge.py` | 命令白名单加 `draw.vertex` |

**手势层（唯一开关是能力，不是设备）**

- 监听点：`.chart-wrap`（宿主，**不被重绘替换**）上的 `pointerdown/move/up/cancel` + `setPointerCapture`。
  理由：`chart.js` 每次重画是 `svg.innerHTML = …`，按下与抬起之间换掉节点就会丢事件（`cdp.click_at` 的注释记着
  这次踩坑：40/40 丢）—— 捕获挂在不会被替换的宿主上，4 Hz 重绘与会话推进都不影响一次拖拽。
- 开关：`body[data-touch="true"]`（= 快照 `capabilities.touch`）。**不看 `ev.pointerType`**：模拟环派发的是合成触摸、
  PC 上跑同一份代码，判定必须只认能力。
- `touch-action: none` 加在 `.chart-wrap` 上（触摸时），并显式 `preventDefault` 掉 `gesturestart/change`；
  页面其他区域的滚动不受影响。
- 手势判定（阈值集中在一处，单位 CSS px；平板 1dp = 1 CSS px，`adr/0016` 实测 DPR 2.5 / density 400）：

| 手势 | 判据 | 结果 |
|---|---|---|
| 点 | 位移 ≤8dp 且按下到抬起 ≤260ms，且非第二连点 | 取点 / 选中 / 取消选中 |
| 拖 | 位移 >8dp，单指 | 未装填 → 平移；装填 → 准星跟随 |
| 长按 | 按住 ≥600ms 且位移 ≤8dp | 图上 → `openChart`（同一份 19 项菜单）；标记上 → 理由编辑；装填中 → 忽略 |
| 双击 | 两次点间隔 ≤280ms、落点相距 ≤24dp | 装填中 → 退出装填；连续线段绘制中 → 完成；其余不响应 |
| 捏合 | 第二根手指落下 | 本次手势转双指：取消单指语义（不提交点、不平移），按两指距离比改缩放，两指中点位移改平移 |

- **平移 = 渲染偏移，不改契约**：`chart.js` 在渲染时把窗口起点 `from` 左移一个**本地偏移**（单位：根，钳位
  `0 … len−visible`），默认 0（最新一根贴右）。不改 `chart.zoom.visible`、不改 `chart.view`、不改 `session.index` ——
  `adr/0012` 的两条游标仍是两条线。换周期、换票、结算、`chart.zoom.pct` 归 0；同一局推进新根时保持原偏移（用户在看过去，
  不该被拽回右边）。`chart.pan.left/right` 键走同一个偏移（PC 上那两行文档从此有落点）。
  **钳位为 0 时平移是空操作**（`visible == 全部已揭示`，偏移区间只有 0 一点）—— 门要断言平移，必须先缩进去
  （`chart.zoom {delta:-5}`）再拖，否则断言恒真、红不了。
- **捏合 = `chart.zoom {visible}`**：按 `起始可见根数 ÷ 距离比` 算出目标根数，节流 100ms 发一次、抬手补发最终值。
  内核已钳位（30 … 全部已揭示），界面不重复钳。

**工具轨（`adr/0018` 决定 1，尺寸按产品口径订正）**

- 只在 `training` + `capabilities.touch` 渲染；PC 不渲染这一条（DOM 也不生成，免得 `data-id` 在 PC 上假绿）。
- 宽度 **48dp**、按钮 **48×48**、竖排间距 8dp —— `adr/0018` 原写「按钮 44×44」，与 `docs/02` §2「触控命中 ≥48px」
  冲突，**按 48 落地**（44 会被棘轮判成新红）。图表可用宽度相应减 48（1363 → 1315，K 线步长 −3.5%）。
- 六键：`draw.rail.polyline` / `draw.rail.h` / `draw.rail.golden` / `draw.rail.rect` / `draw.rail.more` / `draw.rail.undo`。
  「更多」弹的是**同一份** `chart.menu`（`adr/0018` 决定 1：右键层 19 项一项不减，工具轨只是快取入口）。
- 触发条件之外的屏（首页/结算/复盘）不渲染；复盘屏的画线入口仍是右键层（复盘不接触摸手势，见 Out of Scope）。

**装填（armed）**

- 状态机：`idle → armed(tool) →（提交一条）→ idle`；连续线段是唯一的例外：`armed(polyline) → drafting(n≥2) → idle`，
  退出条件是双击 / 浮动条「完成」/ 再点同一个工具按钮（toggle）/ 换工具。
- 装填中：轨上按钮高亮（`aria-pressed`）、图上提示行走同一条 `mark.hint`（`docs/02` §7.3 的取点提示）；
  单指画、双指平移缩放不打断装填；长按被禁用（它和拖的起手冲突）。
- 装填与选中互斥：装填开始时清掉选中，选中时点工具先清选中。

**准星与磁吸（`adr/0018` 决定 3）**

- 复用已登记的 `chart.crosshair`（现在是个空 `<div>`），扩展为「十字 + 两个读数标签」：
  价格（右侧，随准星高度）与 `T-N`（底部，随准星横向位置）；读数文案走 `data-test="chart.crosshair.readout"`
  与 `data-test="chart.crosshair.index"`，门按文本断言。
- 位置：落点 = (指尖 x, 指尖 y − 56dp)，钳在绘图区内；离绘图区边缘不足时准星贴边、读数翻到另一侧。
- 磁吸：半径 12dp，候选 = 当前光标所指那根 K 线的 开/高/低/收 + 最近的整价位（按 `decimals` 取整）；
  吸住时准星由空心线变实心线（`data-snap="1"`）。落点取**磁吸后**的 (index, price)。
- 提交时机：`pointerup`；`pointercancel` = 丢弃这次取点（不提交）。抬手前回拖修正不产生任何命令。

**连续线段（第九种 kind，`adr/0018` 决定 4）**

- 内核：`DRAW_KINDS` 加 `polyline`；点数规则从「恰好 N」扩成「八项恰好 N / `polyline` 至少 2」——
  `DRAW_POINT_COUNT` 不动，新增 `DRAW_MIN_POINTS = {"polyline": 2}`；`draw.add` 收 `polyline` 时校验 `len(points) ≥ 2`，
  否则 `BAD_REQUEST`（文案：「连续线段至少要 2 个顶点」）。
- 新命令 **`draw.vertex`**（`docs/03` §5 只增不改）：
  `{id:int, op:"add"|"move", point:{index,price}, at?:int}` —— `add` 追加顶点、`move` 改第 `at` 个顶点；
  只对 `kind=="polyline"` 有效（其他 kind → `BAD_REQUEST`）。两条都往撤销栈压一步
  （`{"op":"vertex.add"|"vertex.move", …}`），`draw.undo` 语义不变：弹一步、按动作反向执行。
- 界面路径：第 1 个顶点只存在界面草稿里（图上只画橡皮筋，不产生 `chart.drawings` 行）；第 2 个顶点落点后发
  `draw.add {kind:"polyline", points:[p1,p2]}` 一次成形；此后每点一下发 `draw.vertex {op:"add"}`。
  这样「画线 N 条」的图例读数永远等于看得见的线数，不会出现「1 顶点、0 像素」的幽灵行。
- 撤销：`draw.undo` 逐顶点回退；顶点退到 2 个之后，再撤一步就整条消失（栈里那条 `add` 负责）——
  与 `adr/0018` 决定 4 的「先删顶点、再撤整条」逐字一致。
- 渲染：`polyline` 用折线串起顶点（`points.length ≥ 2`），端点圆点沿用现有样式；任一点落在渲染窗口外就整条不画
  （与其它八项同一条规矩，画半条比不画更容易读错）。
- 已知限制（写进文档）：撤销栈上限仍是 20。一段折线超过 20 步之后，最早那几步不可撤 —— 与其余画线同口径，不改栈深。

**选中即编辑（`adr/0018` 决定 5）**

- 命中优先级（单指点下时按序判）：浮动条/工具轨 → 顶点手柄 → 已有画线（容差 12dp）→ 标记 → 空白。
- 选中表现：线加粗（1.2 → 2.2）、每个顶点一个 24dp 手柄（视觉 12dp 圆点 + 24dp 透明命中圈）、
  浮动条 `draw.sel.delete` / `draw.sel.undo` / `draw.sel.done`（高 48、宽 ≥96，浮在选中线中点上方的 8dp 处，钳在绘图区内）。
- 拖手柄 = `draw.vertex {op:"move"}`（拖动中只改本地草稿，`pointerup` 发一次命令；取消不动内核）。
- 点空白 = 取消选中（**不**删线、不改线、不平移）；拖空白 = 平移且保持选中（避免误触丢失选中态）。
- 删除 = `draw.delete {id}`（浮动条「删除」），历史口径不变（删掉的也能 `draw.undo` 回来）。

**snackbar（`adr/0018` 决定 6）**

- 每次「新增 / 删除」之后 4 s：`draw.snackbar`（文案「已画连续线段」/「已删画线」+ 按钮 `draw.snackbar.undo`「撤销」）。
  同屏只留一条，新的顶掉旧的（倒计时重置）。按钮高 48、宽 ≥96。
- 点撤销 = `draw.undo`（栈仍 20）；另一条画线操作到来时立刻收起（它已经不对应「上一次」了）。

**触控命中清账（41 条，四种机制）**

| 机制 | 条数 | 用在哪 | 做法 |
|---|---|---|---|
| 抬高盒子（视觉不变，盒子 ≥48×48） | 38 | 周期 8、缩放 3、指标 3、导航 5 + 主题 1（`nav.home/back/tools/archive/settings` + `theme.toggle`）、`status.tools`、`mark.hint` 与它的「取消」、下单框数量/价格、`state.error.retry`、`settle.stats.toggle`、结算行、结算三键、首页存档行、参数 chip 5、`train.advanced` | 触摸块里给 `min-height/min-width:48` 与内边距，字号与视觉尺寸不动；`chart-toolbar` 平板高度 44 → **48**（+4，主图按 0.6 比例让出 2.4，764 视口 296.4 → 294，仍高于下限 280） |
| 透明命中垫 | 1 | `chart.marker`（24×24） | 标记盒子改成 48×48、圆点仍 24；相邻标记间距不足 48 时垫宽按间距收窄，收窄到 <48 的那一屏继续登记在表里（不硬凑） |
| 不是控件 | 1 | `app.toast`（提示条） | 从 `entries` 删掉：它不是可点元素，40 高只是提示条的自然高度 |
| 改交互归属 | 1 | `account.qty`（21×16） | 触摸时该处只读显示（保留 `data-test` 读数），改数量走进下单框的数量框（框内已 48） |

- 表里另外两条**登记纠正**：`train.start`（104×48，48 够 48 但不够 68）与 `state.empty`（215×57 占位框）都不该挂在
  棘轮账上 —— 从 `entries` 删掉；`train.start` 与结算三键的 **68 高**口径改由一条显式断言盯（`docs/02` §2 操作按钮）。
- `deferred` 3 条（`replay.speed.1/2/4` 竖屏划不出来，票 `small-run#18`）随这次一起清：操作条在触摸下真的能横向滚
  （现在 `scrollWidth == clientWidth`，滚不动）——判据用 `tablet_contract.bar_reachable`，不是「一眼全在」。

**文档与登记（与代码同批改，否则 `check_docs` 红）**

- `docs/01`：画线那一行从「八项」改「九项」，点名 `polyline`（`adr/0018` 后果第 3 条）。
- `docs/02`：§2 表「图表工具条 平板 44px」→ 48px；§7.6 的「按钮 44×44dp」→ 48×48；§7.1 补「平移是渲染偏移」。
- `docs/03`：§5 加 `draw.vertex`；§6.1 补这次真正落地的编号（`draw.sel.*`、`draw.snackbar`、`draw.snackbar.undo`）；
  §7 的 `kind` 列表加 `polyline`、`points` 说明改成「八项恰好 N / polyline ≥2」；§6.2 那句「P2 的 canvas 覆盖层」改成
  「覆盖层是 SVG」并写理由（见下「不做」）。
- `adr/0018`：决定 1 的 44×44 → 48×48 就地订正并注明「与 `docs/02` §2 命中口径统一」。
- `analysis/tablet_allowlist.json`：`entries` / `deferred` 清空，`_doc` 改写成「现在是空的；新冒出来的直接红」。
- `AGENTS.md` 的车道表：`ui` 车道 +新的平板用例条数、`journey` 车道加 `drawings_touch`。

**不做（这一批明确不碰）**

- 不引入 `<canvas>` 覆盖层：准星/橡皮筋/手柄都是矢量小件，SVG 覆盖层不需要 DPR 记账、也不参与 4 Hz 重绘；
  `docs/03` §6.2 那段关于 canvas 的接法只是「若用 canvas」的准备，P2 不用它（同批把那段改成现状）。
- 不改快照字段形状、不改轮询频率（仍 250ms / 100ms）、不改 39 步验收的任何一步。
- 不做像素基线、不做手势的「惯性滑动/双指旋转」、不做长按拖动（长按与拖互斥，起手就分流）。
- 不把触摸下沉到内核（内核仍不知道客户端是不是触摸屏，`docs/03` §5）。

## Testing Decisions

**什么算好测试**：只断言外部可观察行为 —— 快照读数（`chart.drawings` / `chart.zoom` / `undo_depth`）、`data-test` 文本
（含这次新增的准星读数）、几何（`getBoundingClientRect` / `elementFromPoint`）、命令回执。不查函数是否被调用、
不比像素、不读 class 名。每条断言都要能在改动前后一红一绿；红不了的不写进判据。

**缝：一条主缝，两把已有的尺，不新增第三个缝**

1. **主缝 `analysis/uiapp.App`**（P1 已选、已在用）：一次给到「真内核 + headless Edge + CDP + 钉视口 + 环境变量」。
   这一批所有行为断言都挂在这里，只做两处扩展（外加一条克制）：
   - `cdp.CDP` 加 `touch_press / touch_move / touch_release / touch_pinch`（现只有单点的 `tap_at`），
     并在触摸能力打开时发一次 `Emulation.setTouchEmulationEnabled{enabled:true, maxTouchPoints:5}`；
   - `App` 加四个薄封装：`touch_tap / touch_drag / touch_pinch / touch_long_press`，全部走「按住重绘 + 等终态」的现成规矩；
   - `App.drawing_ids()` 之类别加 —— 读画线一律走 `snapshot()` 已有的 `chart.drawings`，不新增读数口径。
2. **几何尺（已有）** `analysis/tablet_probe.js` + `analysis/tablet_contract.py`：欠账清零只有这一个判据，
   不另写一套「48px 检查」；探针不加第二个量尺，只在 `targets` 里自然覆盖新编号（工具轨、snackbar、浮动条都带 `data-id`）。
3. **旅程（已有）** `analysis/journey.py` 的 `run_step` + `analysis/ux/journeys/*.json`：加三个 op
   （`long_press`、`touch_drag`、`pinch`），并在 `--mode device` 下把 `right_click_menu` 映射成「长按 → 同一份菜单 → 点同一项」——
   `adr/0018` 的承诺本来就是「平板上长按出同一份菜单」，于是 `drawings.json` 与 `full_cycle.json` **一行不改**就能在真机上跑通。

**测哪些（新增 6 个用例文件 + 1 条旅程，全部进既有车道）**

| 文件 | 判据（选摘） | 车道 |
|---|---|---|
| `analysis/tests/test_tablet_gesture.py` | 先缩进去（`visible < total`）再单指拖 120px → 渲染窗口左移且 `session.index` 不变；捏合 → `chart.zoom.visible` 变小且 `chart.view.index` 不变；长按 650ms → `chart.menu` 可见；双击 → 装填退出；`ArrowLeft` → 与单指拖同一个偏移 | `ui`+`slow` |
| `analysis/tests/test_tablet_draw_rail.py` | 六键可见且 ≥48×48、PC 上不生成、`更多` 弹出 19 项菜单、装填提示行文案、准星读数与落点（`chart.drawings[0].points[0]` 与准星读到的 index/price 一致）、磁吸（`data-snap="1"` 时价格落在 K 线四价之一） | `ui`+`slow` |
| `analysis/tests/test_tablet_polyline.py` | 3 点成形（`kind=polyline`、`points.length==3`）、`draw.vertex add` 后 +1、`draw.undo` 后 −1、撤到 2 点再撤 → 整条消失、双击结束装填、`prices` 与顶点一一对应 | `ui`+`slow` |
| `analysis/tests/test_tablet_select_edit.py` | 点线 → 选中（加粗 + 手柄出现 + 浮动条可见）；手柄 ±11dp 命中、±13dp 不命中；拖手柄 → `points[at]` 变化且 `undo_depth` +1；点空白 → 取消选中且画线数不变 | `ui`+`slow` |
| `analysis/tests/test_tablet_hit_targets.py` | 四视口（1363×909 / 1363×780 / 1222×764 / 909×1234）+ touch：`tablet_contract.failures()` 为空、`entries`/`deferred` 为空、`notes()` 里没有「欠账」也没有「可以从表里删」；`train.start` 与结算三键 68 高 | `ui`+`slow` |
| `analysis/tests/test_kernel_draw_polyline.py` | `polyline` 1 点 → `BAD_REQUEST`；`draw.vertex` 对非 polyline → `BAD_REQUEST`；`move` 改的是第 `at` 个；撤销栈 20 的上限不变；结算/换局/切票清空 | `domain`（进 `fast`） |
| `analysis/ux/journeys/drawings_touch.json` | 工具轨画水平线 → 连续线段 3 点 → 双击完成 → 选中 → 拖手柄 → snackbar 撤销 → 删除 → 图例读数逐次对齐 | `journey`（sim + device） |

**先例**：`test_tablet_contract*.py`（探针 + 合同 + 棘轮）、`test_shell_tablet_layout.py`（几何断言）、
`journey.py` 的 `drawings` / `full_cycle`（画线路径）、`accept_v0` 的 `chart.drawings` 读法。
新用例一律 `pytestmark = [requires_lib, pytest.mark.ui]`（纯内核那条用 `domain`），否则 `check_docs` 第 7 / 11 条会红。

**两环怎么跑**（P1 已有的机制，这一批只是把判据变严）：

- `python analysis\gate.py --lane ui`：四视口 12 条 + 新增的平板用例；
- `python analysis\tablet_lab.py`：真机四视口 + 旋转 + 触摸三下（16 s），并与 `tablet-sim.json` 逐项对照；
- `python analysis\tablet_journey.py --mode device --only drawings`（`first_run` 另跑一次；`--only` 现在是单值，
  票 09 顺带让它接受逗号列表）：真机走完「下单那一局」+「画线那一局」，两条都不许 `blocked`。

## Out of Scope

- **P3a / P3b 容器**（壳 APK、内嵌 CPython、沉浸全屏、旋转锁定）与 **P4 数据包 / `accept_tablet`** —— 本批一行不动。
  P3a 若提前，手势阈值要在 WebView 里复核一次（`touch-action`、overscroll、长按系统菜单三处行为与 Edge 不同）。
- 复盘屏的触摸手势与工具轨（复盘是只读态，画线入口仍是右键层；要接的话是新 ADR）。
- 画线的持久化（按票按周期保存、隐藏、画笔属性）——`adr/0014` 的内存态口径不变。
- 惯性滑动、双指旋转、长按拖动重排、手势自定义。
- 任何像素级视觉回归、任何新前端依赖。

## Further Notes

**票分解（9 票；P1 是 5 票，按欠账实数拆开了）**

| 票 | 内容 | 阻塞 | 估量 |
|---|---|---|---|
| 01 | 手势层与平移（pointer/捕获/阈值/单指拖/捏合/长按/双击 + `chart.pan.*` 接线） | — | 1.5 |
| 02 | 工具轨与装填（六键 48×48、`更多` 复用 19 项菜单、提示行、互斥、自动退出） | 01 | 1 |
| 03 | 准星与磁吸（56dp 偏移、读数钩子、12dp 吸附、空心/实心、抬手提交） | 02 | 1 |
| 04 | 连续线段内核与契约（第九 kind、点数规则、`draw.vertex`、撤销、`docs/03` §5/§7） | — | 1 |
| 05 | 连续线段的触屏画法与选中编辑（草稿橡皮筋、双击完成、24dp 手柄、浮动条、命中优先级） | 01,03,04 | 2 |
| 06 | 误画兜底 snackbar（4 s、一次点击回滚、顶掉旧条） | 04 | 0.5 |
| 07 | 命中清账 A：图表工具条 8+3+3、状态条 5+1、`mark.hint` + 取消、`chart.marker` 垫、竖屏操作条能横滚（`small-run#18`） | — | 1 |
| 08 | 命中清账 B：首页 chip 5 + `train.start` 68 + 存档行、结算 5、下单框 2、`state.error.retry`、`account.qty` 改归属、`app.toast` 退表、`state.empty` 纠正 | — | 1 |
| 09 | 门与旅程收口（`long_press`/`touch_drag`/`pinch` 三个 op、`drawings_touch.json`、device 解 `blocked`、allowlist 归零证据、文档与登记同批） | 01–08 | 1.5 |

合计 ≈ 10.5 票量 —— 比复盘时估的「5–7 票」大，原因是 43 条欠账原先被压进「手势 + 工具轨」一张票里；
拆开之后每一票都有独立可红的判据（07/08 的判据就是棘轮清零）。

**风险与已知代价**

1. **4 Hz 重绘 vs 一次拖拽**：捕获挂在 `.chart-wrap` 上是这条的唯一保险；任何「把监听挂到 `svg.chart-svg`」的改法都会
   在真机上以「拖动中突然断」的形式复现（`cdp.click_at` 的注释里记着 40/40 丢的那次）。
2. **磁吸会改变落点**：门断言的是「落点 = 准星读数」，不是「落点 = 指尖换算」。磁吸半径调到 12dp 之后，
   `indexAt` 与 `priceAt` 的原始读数不再等于提交值 —— 读数钩子必须显示**磁吸后**的值，否则门与用户看到的不是一个东西。
3. **`chart.marker` 的命中垫会重叠**：两个买卖点相距不足 48 时垫必然重叠，被盖住的那个会被探针判 `covered`。
   处置：垫宽按间距收窄；这一屏若收窄到 <48，该条继续登记在 `entries`（不许把它当成已还清）。
4. **工具条加高 4px 会吃掉主图**：平板工具条 44 → 48，主图按 0.6 让出 2.4px；764 视口最紧（296.4 → 294，下限 280）。
   这条由 sim 环四视口复核，红了就退回到「工具条 44 + 按钮盒子 48 向上溢出 2px」的备选，并在 `docs/02` §2 记一笔。
5. **20 步撤销栈 vs 长折线**：顶点超过 20 的折线最早几步不可撤，属可接受的口径（`adr/0018` 明说栈仍 20）。
6. **真机门要靠那台平板在线**：`tablet_lab.py` 与 `--mode device` 进不了 CI，只能本机跑；P2 的「真机绿」是一次性证据，
   不是每次提交的守卫。守卫是 `ui` 车道的 sim 环 + 棘轮。
7. **与 P3a 的先后**：若先做壳 APK，则 01 的手势阈值与 03 的准星偏移要在 WebView 里复核一遍（同一份代码、两套宿主行为），
   本规格的判据不变，只是多跑一次 `--mode device`。

# 21: `ui` 车道剩余两条红（尺子下标按帧换算 / 分钟成交价与收盘价精度）

**What to build:** 票 20 修掉了两处种子红之后，`--lane ui` 还剩两条红（票 13 在 `7d0685d` 上记的 5 条里有 3 条已被票 20 修掉，剩这两条）。它们都是**票 19 的帧窗口化 + 票 05 的复权精度**带来的口径错位，不是抖动。

**Touches:** `juejinshu/kernel/providers/live.py`、`juejinshu/kernel/api.py`、`docs/03`、`docs/02`、
`analysis/tests/{test_menu_ui,test_minute_marker_ui,test_snapshot_budget,test_snapshot_precision,test_kernel_server_gzip,test_pack_chart_ui,test_minute_full_ui}.py`、`analysis/reports/minute_full_live.json`（生成物重测）

**Blocked by:** 19（帧窗口）、20（精度与种子红）

**Status:** resolved

## 两处现象（在集成分支 `59ec2c5` 上复现）

1. **`test_menu_ui.py::test_wave_and_measure_rulers_draw_and_report_numbers`**
   `assert 1764 == 241`（`test_menu_ui.py:320`）：用例用 `len(chart.bars)` 算点击坐标、再用同一个数去比 `ruler["bar1"]`；
   但票 19 之后 `chart.bars` 是**这一帧的图元**（≤ `FRAME_COLUMNS`，超出按列合并），而 `ruler.bar1/bar2` 仍是**已揭示序列的真下标**。
   两者不在同一个坐标系里 → 必然对不上。

2. **`test_minute_marker_ui.py::test_a_minute_fill_marks_the_bar_the_view_cursor_is_on`**
   `默认成交价 = 该分钟那根收盘：3.0506341312481666 ≠ 3.051`：成交价是**全精度**复权价，而 `chart.bars[].c` 在载荷里被**按显示精度舍入**了（<1 元保留三位）。
   数值字段与显示文本混成了一套。

## 判据

- [x] 尺子：用例（或产品）改成**同一坐标系**——要么点击与断言都用真下标（配合 `chart.frame` 的换算），要么 `ruler` 直接给出帧下标；**选定一种，写进 `docs/03` 契约**，别两边各说一套
- [x] 精度：**数值字段一律全精度，只有文本字段按显示口径舍入**（`core/format.py` 是唯一一处）；`chart.bars[].c` 与成交价在同一口径下相等（相对误差 ≤1e-9）
- [x] 两条用例都**不许放宽**（`ruler["bars"] == i2 - i1`、`trade["price"] ≈ bar["c"]` 这两条要在新口径下继续成立）
- [x] `pytest analysis/tests/test_menu_ui.py analysis/tests/test_minute_marker_ui.py -q` 全绿
- [x] **`--lane ui` 全绿**（这一条是收口门）：跑之前清 headless Edge 与孤儿内核，`--timeout 1800`，读数写进票（passed/failed 条数与耗时）
- [x] `--lane fast` / `docs` 全绿；契约文档（`docs/03`）与界面规格（`docs/02`）里涉及「尺子数值」「小数位」的句子同步

## 线索

- 票 19 的帧契约：`chart.frame` 给换算表（`total` 真根数、`bars` 图元数、`every` 合并步长、**`base`** 段首绝对位置），`chart.bars` 只画得出来的那段；`chart_index`、画线/标注/尺子的下标都要过 `Frame.at()/real()`。
- 票 05 的口径：小数位自适应（≥1 元两位、<1 元三位）只作用于**显示**；计算用全精度。
- 票 20 已经把「价格显示取全精度」修了一轮，但它改的是 `menu.js` 的下单框与显示路径，**载荷里的 `chart.bars` 数值**这两条还没收。

## 选了哪种坐标系（写进 `docs/03` §9.1）

**对外只有一套图上下标：`chart.bars` 的图元下标**（`ruler.bar1/bar2/index1/index2`、
`annotations[].index`、`drawings[].points[].index`、`markers[].chart_index` 全是它）；
真下标只在内核内部（落盘日期、量度距离），换算只有 `Frame.at()` / `Frame.real()` 一处，
参数表是 `chart.frame = {from, every, bars, total, base}`。

为什么不是「对外一律真下标」：`test_menu_mark`（盘上存绝对下标 + 快照给图元下标）、
`test_draw_persist`、`test_kernel_draw_polyline` 早就把「对外 = 图元下标」钉住了；
改成真下标要连它们一起改，而 `ruler["bars"] == bar2 − bar1` 在新口径下照样成立（`bars` 与
`bar1/bar2` 都按真 bar 算，图元只是位置）。选这一种，改动面小、与既有四个用例同源。

## 根因（比票面写的多一处）

1. `live._ruler_payload` 的短路 `frame.every == 1 and not frame.from_index` 把「帧首 = 段首」
   当成「段首 = 第 0 根真 bar」—— 1d 的左侧上下文按 `CONTEXT_BARS` 裁掉之后 `base ≠ 0`，
   尺子于是把**真下标**（1764）当图元下标发出去。修法：删掉短路，换算只走 `at()`。
2. `live._resolve_drawings` 把「段内位置」喂给了 `at()`（它要减 `base`）→ 1d 里 `by_stamp`
   整张表换不出来，**所有画线 `index=null` / `visible=false`**（`test_draw_ui` 那条
   「图上只画出 0 条」的红，票面没记）。修法：`at(index + frame.base)`。
3. `Frame.payload()` 少了 `base`，换算表本身不完整（只增字段，补上）。
4. `kernel/api.slim()` 把 `chart.bars[].o/h/l/c/v` 按 3 位小数收敛（票 02 的传输取整）——
   柱子收盘 3.051、成交价 3.0506341312481666。修法：**柱子一律全精度**，收敛只留在
   `chart.indicators.*`（派生曲线采样点，不参与任何数值判据）。

## 精度：为什么指标还留着 3 位

量过（`test_snapshot_budget` 的夹具）：柱子全精度 + 指标也全精度 → gzip **98.6 KiB**，
400/100 的硬指标只剩 1.4 KiB 余量（真库 5 分钟档会直接顶破）。柱子全精度 + 指标 3 位 →
**38.8 KiB**。所以收敛只剩这一处，并在 `docs/03` §4 写死「不许再往价格字段上扩」。

## 交付证据

- **两条红转绿**（`HEAD=3cf0145`，全部命中判据、无一条放宽）：
  - `pytest analysis/tests/test_menu_ui.py analysis/tests/test_minute_marker_ui.py -q`
    → **12 passed**（`ruler["bar1"] == 241 == i1`、`ruler["bars"] == 40 == i2-i1`；
    `trade["price"] == 3.0506341312481666 == bars[-1].c`，相对误差 **0**）
  - 定向四文件（票面第 3 步）`test_menu_ui / test_minute_marker_ui / test_snapshot_budget / test_kernel_api`
    → **32 passed**（0 failed）
- **收口门**：`python analysis\gate.py --lane ui --timeout 1800`
  （跑前 `Get-Process msedge | Stop-Process`，`edge=0`、无孤儿内核）
  - 合并前 `HEAD=3cf0145` → **246 passed / 0 failed / 1 skipped，471.9 s，exit 0**
  - **并入集成分支之后 `HEAD=994db85`（合并提交）→ 246 passed / 0 failed / 1 skipped，454.3 s，exit 0**
- **`--lane docs,fast`**（每次提交的钩子实跑）→ `1901 passed / 0 failed / 3 skipped`，
  docs 1.9 s + fast 238.9 s，exit 0；`check_docs` **443 条**全过
- **合并后定向复跑**（票面第 3 步四文件）→ **32 passed / 0 failed**（32.3 s）
- **ui 车道在 `4ba2938` 上不只两条红**（票面按票 13 的旧账记的）：除票面两条外，同源的还有
  `test_draw_ui::test_four_kinds_undo_and_delete`（画线全 invisible）、
  `test_pack_chart_ui::test_eight_periods_draw_numbers_that_come_from_the_pack`（拿合并列的
  末根比单根）、`test_minute_full_ui::{test_full_zoom_starts_on_the_first_bar_of_the_game,
  test_a_dense_minute_chart_paints_columns_not_bars}`（把 `len(chart.bars)` 当已揭示根数）——
  全部由票 19 的帧契约引起，本票一并收口（都是「按新契约重钉判据」，没有一条放宽）。
- **体积代价**（重测）：真库 5 分钟最坏帧 raw 168.4 → **228.7 KiB**、gzip 45.9 → **49.1 KiB**；
  日线 1902 根 raw → **188.830 KB**、gzip → **63.0 KiB**（`GOLDEN_RAW_BYTES`/sha256 按实测重钉）。
  两条绝对预算（400 KiB / 100 KiB）没动。
- 提交：`780d4fd`（实现）→ `52f85a3`（`docs/03` 契约）→ `3cf0145`（分钟全量用例 + 报告重测）
  → `fa5d406`（收票 + `docs/02`）→ `994db85`（`merge: 21 …` 并把集成分支进展并入）
  → 收尾提交（`docs/03` §9.1 关于 `bars == bar2−bar1` 的准确口径 + 本条证据）。
- 已知偏差 / 留给集成的人：① `test_canvas_dpr::test_shrinking_the_viewport_follows_the_same_rule_and_repaints_once`
  的 `LayoutCount ≤3`（120 ms 窗）在本机**偶发 4**（实测 1 红 / 2 绿，与本票改动无关的计时判据，
  两次收口门都是绿）；② `analysis/reports/minute_full_live.json` 是生成物，按现状重测后一并入库
  （旧读数 23617 根是「整段未合并」时代的）；③ `kernel/api.py` 不在票面的改动面里，但
  **舍入就写在那里**（`slim()`），不碰它无法让柱子全精度。

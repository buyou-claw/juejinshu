# 21: `ui` 车道剩余两条红（尺子下标按帧换算 / 分钟成交价与收盘价精度）

**What to build:** 票 20 修掉了两处种子红之后，`--lane ui` 还剩两条红（票 13 在 `7d0685d` 上记的 5 条里有 3 条已被票 20 修掉，剩这两条）。它们都是**票 19 的帧窗口化 + 票 05 的复权精度**带来的口径错位，不是抖动。

**Blocked by:** 19（帧窗口）、20（精度与种子红）

**Status:** ready-for-agent

## 两处现象（在集成分支 `59ec2c5` 上复现）

1. **`test_menu_ui.py::test_wave_and_measure_rulers_draw_and_report_numbers`**
   `assert 1764 == 241`（`test_menu_ui.py:320`）：用例用 `len(chart.bars)` 算点击坐标、再用同一个数去比 `ruler["bar1"]`；
   但票 19 之后 `chart.bars` 是**这一帧的图元**（≤ `FRAME_COLUMNS`，超出按列合并），而 `ruler.bar1/bar2` 仍是**已揭示序列的真下标**。
   两者不在同一个坐标系里 → 必然对不上。

2. **`test_minute_marker_ui.py::test_a_minute_fill_marks_the_bar_the_view_cursor_is_on`**
   `默认成交价 = 该分钟那根收盘：3.0506341312481666 ≠ 3.051`：成交价是**全精度**复权价，而 `chart.bars[].c` 在载荷里被**按显示精度舍入**了（<1 元保留三位）。
   数值字段与显示文本混成了一套。

## 判据

- [ ] 尺子：用例（或产品）改成**同一坐标系**——要么点击与断言都用真下标（配合 `chart.frame` 的换算），要么 `ruler` 直接给出帧下标；**选定一种，写进 `docs/03` 契约**，别两边各说一套
- [ ] 精度：**数值字段一律全精度，只有文本字段按显示口径舍入**（`core/format.py` 是唯一一处）；`chart.bars[].c` 与成交价在同一口径下相等（相对误差 ≤1e-9）
- [ ] 两条用例都**不许放宽**（`ruler["bars"] == i2 - i1`、`trade["price"] ≈ bar["c"]` 这两条要在新口径下继续成立）
- [ ] `pytest analysis/tests/test_menu_ui.py analysis/tests/test_minute_marker_ui.py -q` 全绿
- [ ] **`--lane ui` 全绿**（这一条是收口门）：跑之前清 headless Edge 与孤儿内核，`--timeout 1800`，读数写进票（passed/failed 条数与耗时）
- [ ] `--lane fast` / `docs` 全绿；契约文档（`docs/03`）与界面规格（`docs/02`）里涉及「尺子数值」「小数位」的句子同步

## 线索

- 票 19 的帧契约：`chart.frame` 给换算表（`total` 真根数、`columns` 图元数、`every` 合并步长），`chart.bars` 只画得出来的那段；`chart_index`、画线/标注/尺子的下标都要过 `Frame.at()/real()`。
- 票 05 的口径：小数位自适应（≥1 元两位、<1 元三位）只作用于**显示**；计算用全精度。
- 票 20 已经把「价格显示取全精度」修了一轮，但它改的是 `menu.js` 的下单框与显示路径，**载荷里的 `chart.bars` 数值**这两条还没收。

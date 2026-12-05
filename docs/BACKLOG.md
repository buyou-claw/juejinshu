# BACKLOG

跨批次还没做完的条目。一条一行：**做什么 · 为什么 · 代码落点**。做完就删这一行，
不要在这里写"将来也许"。

> 来源：`tablet-ux-2026-12-03` 批次的评审与收口（证据见 `.audit/tablet-ux-2026-12-03.tsv`）。

## 性能

- **分钟全量快照按视口裁剪**：5 分钟档整段 23,617 根时一帧快照 ≈2.3 MB，4 Hz 下
  ≈9 MB/s；`_bar_rows` 缓存只省了重建、没省序列化。做法：快照只发 `zoom.visible`
  那一段，另给 `chart.bars_from` 保持下标绝对值（`chart.js`、`draw.js`、`markers`
  都按绝对下标读）。落点：`juejinshu/kernel/providers/live.py` 的 `_chart_section`
  与 `juejinshu/kernel/api.py` 的 `slim`。

## 体验

- **`keep_lines` 在"结算后同内核直接复盘"时恒为显示**：只有 `archive.resume` 那条路
  会读开关（线已在内存 `last` 里）。要让复盘也吃这个开关，改 `_visible_rows`。
  落点：`juejinshu/kernel/providers/live.py::_visible_rows`。
- **拖动位移钳位在 `lo > hi` 时会整条跳一格**：任一顶点价格落在可见区间外时
  `Math.max(lo, Math.min(hi, d))` 恒等于 `lo`，手指没动线先跳。落点：
  `juejinshu/ui/draw.js` 的整条拖动钳位。
- **`minute_note` 两个原因同时成立只显示一句**（预算截尾 vs 数据起点晚）。
  落点：`juejinshu/kernel/providers/live.py::_minute_note`。

## 测试与文档

- **提交钩子该跑哪几步（90 s 退档线的结构性治理）**：钩子现在跑 `--lane docs,fast`，实测
  改代码的提交 259.8 s、只改文档的提交 4.3 s（`retro-2026-12-05` 票 08 修掉
  `core.quotePath` 那个坑之后）。超线的是 `fast` 自己（2,073 条），不是票 04 加的扫描/冒烟
  （6.3 s）。真正的解法是**「改动面 → 用例」映射**：改了 `juejinshu/kernel/**` 就只跑
  `kernel` marker 那一层，改 UI 才跑 `ui`，`fast` 退成「合并门 / 收口」的事。
  为什么值得做：钩子的墙钟是人的判据，慢到 4 分钟就会把 `--no-verify` 养回来。
  落点：`analysis/gate.py` 的 `selection_from_changed()`（已有八条映射，扩展成 marker 级）
  与 `.githooks/pre-commit`。
- **`test_live_cache_switch` 是一条假绿**：`train.start` 自己会清缓存，把 `_pack()`
  的清缓存删掉用例照样绿。改成「同一局里预热 5m 缓存 → 换 `ctx.resource` → 读图断言」。
  落点：`analysis/tests/test_live_cache_switch.py`。
- **`archive.RESUME_KEYS` 没有消费方**：只有一条断言"drawings 在里面"，改实现也不会红。
  要么用它做读档键校验，要么连常量带断言一起删。落点：
  `juejinshu/domain/archive.py`、`analysis/tests/test_draw_persist.py`。
- **`docs/08-小规模双盲跑通-规格.md` 是上一批的历史规格**：仍写"分钟视图懒加载"
  "画线持久化下一轮"。历史文档不追改；要改需单独一批并说明理由。
- **`test_settle_ui::test_csv_button_exports_and_reports_the_path` 满载 flake**：
  满车道连发 `train.finish` 12 条全 `ok` 却没开出三选一；单跑 3.62 s 绿，基线同样红。
  不是本批引入，值得单独一张票找出等待条件。

## 平板设备环（2026-12-04 上平板时记的）

- **`settings.four` 在真机上红**：`settings.tab.training` 等 `aria-selected=true` 要 40 s 仍未到
  （PC 环绿）。设备环历史上一直是「38/39，`settings.four` 待收」，本批 37/39 里也有它。
  落点：`juejinshu/ui/screens.settings.js` 的 tab 切换；或先查设备环下切页签是否被慢帧吞掉。
- **`theme.persist` 偶发**：设备环报 `cache/theme.json` 没落盘（同一晚另一次跑是绿的，7.8 s）。
  先查写盘时机是不是写在了「切主题那一帧」之前。落点：`juejinshu/kernel/providers/settings.py`。

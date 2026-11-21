# 13: 右键层与工具入口

**What to build:** 图表右键出菜单：文字标注、波段尺、量度尺、止损线、指标参数、大盘对照、图表设置、导出 CSV；工具入口能开交易记录、交易日志、原版明细（只读）。平板后期把右键换成长按，菜单定义不变。

**Blocked by:** 04

**Status:** resolved

- [x] 右键菜单 8 项都能打开并关闭，不挡住后续操作
- [x] 文字标注落盘，重开图表仍在原位
- [x] 波段尺/量度尺能拖出结果并显示数值
- [x] 止损线可设、可清，买入时按设置决定是否提示
- [x] 大盘对照能叠加指数，可关闭
- [x] 工具里三个窗口都能打开，原版明细为只读

## 交付证据（2026-11-21）

- 分支 `ticket/13-context-tools`（起点票 04 tip `74f837f`），收工前合 `v0-integration`（`f54aca3`，无冲突）
- `python analysis\run_tests.py`（带 `YF_RESOURCE_LIB`）→ **483 passed, 1 skipped**，连跑两轮
  （skip 是票 02 留下的 `test_shell_ui.py::test_toast_carries_kernel_text_and_dismisses`）；
  票 13 自己 37 条：`test_menu_mark.py` 14 · `test_menu_ui.py` 10 · `test_tools_provider.py` 10 · `test_tools_window.py` 3
- 8 项菜单（真窗口右键 → 逐项点开）：`menu.annotation` 进选点态 · `menu.ruler.wave` / `.measure` 进选点态 ·
  `menu.stop` 进选点态（已有止损 → 变成「清除止损线」）· `menu.indicator.params` 提示「指标参数由 08 号票接入」·
  `menu.overlay` 开/关叠加 · `menu.chart.settings` 开图表设置（线宽 1/1.5/2 真作用到图上）·
  `menu.csv` 提示「导出功能未就绪」。ESC / 点空白收起，菜单开着时「下一根」照常只走一根
- 标注：`mark.annotation {index,text}` → `<JJS_ROOT>/annotations.json`（`{"version":1,"notes":[…]}`，原子写）；
  真窗口加标注 → 关掉内核 → 同 seed 重开 → `chart.annotations == [{"index":12,"text":"重起之后还在"}]`，图上文字还在
  （内核层实测：`index=400` 写「放量突破前高」→ 快照 `[{"index":400,"text":"放量突破前高"}]`、文件存在）
- 尺子（真数据，sz300202 @ seed 20260101，i401 → i441）：价 24.60 → 30.54、**价差 +5.94**、
  **幅度 +24.15%**、**根数 40（≈8.0 周）**；波段尺 label 以「时间」开头、量度尺以「起 …」开头；
  i440 → i441 一段：价差 +0.51 / 幅度 +1.70% / 根数 1
- 止损线：点图设价 → `account.stop_price≈设的那个价`（实测设 34.41 → 34.41；清 → None）、
  图上 `[data-role="stop"]` 一条虚线 + 图例「止损 x」；
  再点右键「清除止损线」→ null、线消失。勾了 `set_stop_on_buy` 时点「买入」→ 操作条上方出一行提示
  （`order.stop_hint`），没设止损位就不出
- 大盘对照（真 `sh000001`）：窗口取 `sh601066 @ seed 20260101`（20180620 → 20190508），
  **指数 2915.73 → 2893.76，归一化 1.0000 → 0.9925（-0.75%）**，图例给「上证指数 1.0000 → 0.9925（-0.75%）」；
  默认那局（2011-2013）落在资源库 `sh000001` 的缺口里 → `covered=false` + 「这一段的指数行情不完整」，不画平线
- 工具三窗（真窗口）：`nav.tools` 开窗默认「交易记录」；三个页签逐个开合，空态正好是
  「暂无成交记录」/「暂无交易日志」；`records/history.ini`（GBK+CRLF）→ 11 列只读表格（`B2`/`B1` 降序、
  `51200元`/`99406元`/`亏`/`-0.59%`…），窗里没有任何可点/可编辑控件
- 契约增补：`mark.ruler`（`docs/03` §5 只增不改，文档 owner 补行）+ 新增 `data-id`：
  `mark.editor` `mark.editor.panel` `mark.save` `mark.cancel` `mark.hint` `mark.hint.cancel`
  `chart.settings.panel` `chart.settings.close` `chart.settings.width.1|1.5|2`
  `order.stop_hint` `order.stop_hint.close`
- 顺手修掉一处串票 bug：`account.cash` 原来读 `ctx.settings`，设置页一改就改了正在跑的那一局的钱
  （票 12 的 `test_settings_update.py::test_settings_change_does_not_touch_the_running_session` 钉着）；
  改成读开局那份 `Session.settings`
- 未验证：平板长按分支（`capabilities.touch`）本期不写，只在 `contextmenu` 上做 PC 分支

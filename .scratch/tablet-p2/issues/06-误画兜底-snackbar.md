# 06: 误画兜底 snackbar（4 s、一次点击回滚）

**What to build:** 任何一次「新增 / 删除」画线之后，屏上出现 4 s 的 snackbar（「已画连续线段」/「已删画线」+「撤销」按钮），点一下就 `draw.undo`；同屏只留一条，新的顶掉旧的并把倒计时重置。

**Blocked by:** 04

**Status:** ready-for-agent

- [ ] `index.html` + `draw.js`：`draw.snackbar` 与 `draw.snackbar.undo`（按钮高 48、宽 ≥96），带 `data-test="draw.snackbar.text"` 读数
- [ ] 触发点：`draw.add` 成功、`draw.delete` 成功（含连续线段的整条删除）；不跟 `draw.vertex` 的每一下抖动（顶点级的回退走浮动条「撤销」）
- [ ] 4 s 自动收起；新的操作立刻顶掉旧条并重置倒计时；点撤销 = `draw.undo` 且立刻收起
- [ ] 编号登记进 `docs/03` §6.1；`accept_v0` 不受影响（PC 上也会出这条，文案与读数不许打断 39 步）
- [ ] `analysis/tests/test_tablet_draw_rail.py` 或独立用例：新增后 snackbar 可见且文案正确；点撤销 → `chart.drawings` 回到原样、`undo_depth` −1；等 4.2 s 后不可见；两次操作只留一条
- [ ] 一红一绿（改动前节点不存在 → 红）

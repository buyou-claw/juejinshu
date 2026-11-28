# 06: 误画兜底 snackbar（4 s、一次点击回滚）

**What to build:** 任何一次「新增 / 删除」画线之后，屏上出现 4 s 的 snackbar（「已画水平线」/「已删画线」+「撤销」），点一下就 `draw.undo`；同屏只留一条，新的顶掉旧的并把倒计时重置。

**Blocked by:** 04

**Status:** resolved

- [x] `draw.snackbar` + `draw.snackbar.undo`（48 高、≥96 宽）+ `data-test="draw.snackbar.text"`
- [x] 触发点：`draw.add` 成功、`draw.delete` 成功；顶点级操作不弹（那走浮动条）
- [x] 4 s 自动收起；新操作顶掉旧条并重置倒计时；点撤销 = `draw.undo` 且立刻收起
- [x] 编号登记进 `docs/03` §6.1；提示条 `pointer-events:none`（只读的一条字，不该吃掉它盖住的点击）
- [x] 测试：新增后可见且文案对；点撤销 → `chart.drawings` 回原样；等 4 s 后自己消失

## 交付证据

- 画一条水平线 → `draw.snackbar` 可见、`draw.snackbar.text` 含「水平线」；点 `draw.snackbar.undo` → `chart.drawings == []`、条收起。
- 再画一条不点撤销 → `wait_until(not visible("draw.snackbar"), 10)` 成立（4 s 到点自己消失）。
- 提交 `961395e`。

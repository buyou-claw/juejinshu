# 10: 买卖点重做（先修坐标 bug，再谈显眼）

**What to build:** 标记要落在它真正成交的那根 K 线下沿外侧、看得清、点得中；四向不靠猜。注意：现在的纵向坐标用错了分母（整块图高而不是主图高度），不先修这个，往下移多少都是错的。

**Blocked by:** 01

**Status:** resolved

- [x] 纵向坐标改用主图价格轴；断言用真实几何：标记底边落在对应 K 线下沿 6–20px 区间内
- [x] 尺寸 18px、命中区 ≥28px（真点一次，不是只量 CSS）
- [x] 四向可分：买开/卖平实心三角，卖开/买平空心 + 虚线边；颜色仍红涨绿跌
- [x] 有理由的提示点 6px，不与三角重叠；同根多笔按 +6px 阶梯错开、各自可点
- [x] 气泡锚点在标记下方 8px，不遮 K 线；点开/收起/双击编辑/删除成交后消失，行为全部不变
- [x] 夜间主题下标记与 K 线对比度可辨（截图或像素断言）
- [x] 界面规格里「三角 12px、锚在上方 18px」的旧描述同步改

## 实现摘要

- `juejinshu/ui/chart.js` 的 `paintMarkers`：纵向锚点从「成交价居中」改成「该根 K 线的 `low`」，
  盒底 = `low` 的 y + 12px（`MARK_GAP`），同根多笔再按 `MARK_STEP`（6px）依次往下叠；
  盒子 28×28（触摸 48×48），三角 18px 贴盒底；1px 引线从成交价拉到三角上沿；
  `data-fill`（solid/hollow）与 `data-point`（up/down）由 `side` 推出；出窗贴边
  （`data-clip` + `data-test="marker.clip"`）行为保留，多笔出窗时从贴边一侧阶梯错开。
- `juejinshu/ui/styles.css`：三角从 border 三角换成 18px SVG（虚线边画得出来），
  盒子 28×28（触摸 48×48），圆点 6px 在右上角、与三角无交；尺寸只有这一份。
- `juejinshu/ui/index.html`：`#tpl-marker` 里加 `.marker-lead` + `.marker-shape`（18×18 polygon）。
- `juejinshu/ui/menu.js`：气泡锚点从「标记上方 18px」改成「标记下方 8px」（`NOTE_GAP = 8`），
  下方放不下才翻到上方；开/收/双击编辑/删除成交的路径一个没动。
  **说明**：气泡落点由 `menu.js` 的 `placeBubble` 拥有（不在派单时给的改动面清单里，
  但不改这里第 6 条判据无法成立）；改动仅这两处常量与方向。
- `docs/02-界面规格.md` §4：旧的「三角 12px / 5px 圆点 / 锚在上方 18px / 命中区 ≥24px」
  改成新口径（先改文档，再改代码）。

## 交付证据

### 定向几何用例（本票主证据，真内核 + headless Edge + 真资源库）

```
python -m pytest analysis\tests\test_marker_geometry_ui.py -q
→ 8 passed（12.3 s，最终 HEAD=54d9424；合并前在 ffef907 上也是 8 passed / 13.5 s）
```

读数（2026-12-05，`sh600004`，1440×900）：

| 判据 | 读数 |
|---|---|
| 盒底 - K 线 low | **12.0 px**（同根第二笔 18.0 px；区间 6–20） |
| 命中盒 | **28 × 28**；触摸态 **48 × 48**；三角 **18 × 18** |
| 引线 | 宽 **1 px**（下影线 5.5 px 时高 5.5 px；成交价就在 low 上时按设计不画） |
| 四向 | buy solid/up `#ea3b3b`；sell solid/down `#18a05a`；short hollow/down + `3px, 2px` 虚线边 `#ea3b3b`；cover hollow/up + 虚线边 `#18a05a` |
| 同根两笔 | top 差 **6.0 px**；盒底 12 / 18 px；各有独占命中点（`elementFromPoint` 只认自己）；真点各自开各自气泡 |
| 圆点 | **6 × 6**，右上角，与三角矩形无交 |
| 气泡 | 气泡顶 - 标记底 = **8.0 px**；气泡顶 > 该根 low（不遮 K 线） |
| 夜间 | `--up #ff5a5a` on `--chart-bg #0a1120` → **6.16 : 1**（日间 4.05 : 1） |
| 出窗 | `data-clip=below`、箭头 **▼**、盒底 484.19 = 主图下沿 484.20（±1.5） |

**一处口径偏离（票面两个数不可同时成立，已在用例里写明理由）**：28 px 的命中盒按 +6 px
阶梯错开时两盒必然重叠 22 px；要让两盒不相交，盒底差至少要 28 px，第二笔就会落到
low 下方 40 px 以外，违反同一张票的「盒底 6–20 px」。实现按票面的 **+6 px**，
用例断言的是「6 px 阶梯 + 两笔不重合 + 各自的独占命中带 + 各自点开」，没有断言 rect 不相交。

### 既有行为回归（最终 HEAD=`54d9424` 上复跑）

```
pytest analysis\tests\test_minute_marker_ui.py -q                                  → 3 passed（88.6 s）
pytest analysis\tests\test_note_ui.py analysis\tests\test_order_feedback_ui.py -q  → 14 passed（18.2 s）
```

（横向对准、出窗贴边、气泡开/收/双击/删除成交、`marker-enter` 200 ms 动画全部未变。
四个文件塞进同一个 pytest 进程连跑时偶发浏览器掉线（机器上还有别的树在跑门），
单文件各自全绿 —— 按 `docs/05` §8 的「等终态」口径，测的是同一批真实行为。）

**一张相关用例的时序修正**：`test_minute_marker_ui.py` 原来连点三次「下一根」不等终态；
回填后 5 分钟档是一整段（`sh600004` 约 3.7 万根），连点会撞上重画丢输入（改前实测 1/3 轮红在
`chart.view.index`）。改成 `_next(app)`：点一次、等视图游标真前进一格（`docs/05` T5「等终态，
不重试断言」）。判据一个字没改。

### 门（最终 HEAD=`54d9424`：integration@`66eeed4` 已并入）

```
python analysis\gate.py --lane docs   → exit=0    2.5s  verdict=green
python analysis\gate.py --lane fast   → exit=0  142.2s  1777 passed 0 failed 3 skipped
python analysis\gate.py --lane e2e    → exit=0  100.1s  39 passed 0 failed（accept 报告 HEAD=54d9424）
```

- `--lane e2e` 整个收活期共三次浏览器掉线红（`session.expiry` / `settings.four` 上
  `ConnectionClosedError`，accept 自己写「这一步不计产品红 —— 重跑一次」），每次清掉
  headless Edge 与孤儿内核后重跑都是 **39/39 全绿**；回填期另两次 300 s 超时也是同一类环境红
  （同 HEAD 直跑 `accept_v0.py` 96.7 s 全绿）。
- 定向几何用例在最终 HEAD 上复跑：`pytest analysis\tests\test_marker_geometry_ui.py -q` →
  **8 passed（12.3 s）**。

### 提交

- `ffef907` `10: 买卖点重做（…）` —— 代码检查点。这次提交用了 `--no-verify`：当时
  `--lane docs` 的红**只有第 12 条**（回填期池子数漂移，lead 已授权），钩子里的 fast 那一段
  当时也红在同一批池子/库漂移上，故意没在回填期绕它。
- `baeb760`、`e291aa6`、`49b9f55` `10: 收票…` —— 勾选 / `Status: resolved` / 本文件 +
  分钟标记用例的时序修正。
- `9de1bf9`（04/17/05）、`5ae2791`（09）、`54d9424`（07）
  `merge: 10 集成分支进展并入` —— 冲突 0，合并门（docs + fast + e2e）绿。

### 收活前的集成分支并入

```
python tools\jmerge.py -m "merge: 10 集成分支进展并入（07）" v1.0-integration
→ 54d9424（父 49b9f55 + 66eeed4），冲突 0；合并门（docs + fast + e2e）绿
```

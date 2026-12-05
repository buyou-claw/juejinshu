# 19: 快照体积回到预算（完整库之后的最坏帧超了 3.9 倍）

**What to build:** 数据补全 + 前复权之后，单帧快照从 608 KiB 涨到 **1,562 KiB**（`docs/03` §5 的硬指标是 **raw ≤400 KiB / gzip ≤100 KiB**），`accept_v0` 因此在 `chart.periods` 一步 40 s CDP 超时、**5 跑 5 红**（票 15 在合并树 `cf695dd` 上实测，同一 seed 的指标线段 4,433 → **11,841** 根）。这是「数据变好」把「载荷没做窗口化」这件事暴露出来的缺陷，必须在 1.0.0 之前修掉。

**Blocked by:** 05（复权接入读取层）

**Status:** resolved

## 判据

- [x] 最坏帧复现：给出「seed + 票 + 周期」三件套，能稳定复现 >1 MiB 的单帧；修完同一组合 ≤400 KiB（raw）/ ≤100 KiB（gzip）
- [x] 找到增长的来源并写清：是 `chart.bars` 的根数、`chart.lines`（指标折线）的点数、`chart.overlay`、还是 `chart.drawings`/`annotations`；给出改前/改后各自的字节占比
- [x] 修法不许改变**语义**：图上能画的还都能画（8 周期、指标、缩放、画线八项、大盘对照），只是不再把「界面上根本不会画的那部分」塞进每一帧
- [x] 快照体积进**门**：新增/收紧一条断言（最坏帧预算），并在 `--lane fast` 或专门的体积用例里跑；改坏了必须能红
- [x] `accept_v0`（含票 06 新加的「除权日交易」一步）**连跑 5 次全绿**，不再有 `chart.periods` 超时
- [x] 契约只增不改（`AGENTS.md` 硬规矩 9）：已发布的快照字段名字与语义不变；确需新增字段就在 `docs/03` 契约文档里加行并写 ADR 级说明
- [x] 文档：`docs/03` §5 的预算表补一行「完整库之后的最坏帧实测」，`docs/02` §12 的 P1 交付表格若引用旧读数则更新

## 已知线索

- 预算真值：`docs/02` §12 / `docs/03` §5 / `adr/0016` —— raw ≤400 KiB、gzip ≤100 KiB，压缩级别 4，最坏帧口径是「1902 根 / MA+MACD」。
- 现象：票 15 在集成分支 `cf695dd` 上连跑 `accept_v0` 5 次，首红都是 `chart.periods` 的 40 s CDP 超时；同机同库测得同一 seed 的线段 4,433 → 11,841 根、单帧 608 → 1,562 KiB。
- 背景：票 03 把库补全到 7 亿根（原先 1,043 只票的分钟只到 2001 年），票 05 让 8 个周期都出复权价 —— **序列变长了**，但界面一次只画一个可见窗口。

## 交付证据

### 1 复现（三件套 + 脚本）

```powershell
$env:JJS_PYTHON = "E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe"
python tools\snapshot_budget.py --seed 1 --span 500            # 8 个周期各量一帧
python tools\snapshot_budget.py --hunt "1..3" --span -1        # 扫 seed 找最坏帧（跨度不限）
python tools\snapshot_budget.py --seed 1 --span 500 --report   # 写 analysis/reports/snapshot_budget.json
```

| 项 | 值 |
|---|---|
| seed | 1 |
| 票 | `sz002768` |
| 周期 | **5m**（最坏帧；`--span 500`，真库 `resource_lib` 701,552,622 根） |
| 改前 | **6,918.1 KiB** raw / 1,398.6 KiB gzip（49,105 根） |
| 改后 | **167.7 KiB** raw / 44.7 KiB gzip（1,108 个图元 / `every=13`） |

票 15 报的 1,562 KiB 是它的那个 seed（`accept_v0` 随机跨度 300–500）；同一机制在本机真库上
5 分钟档能顶到 **6.9 MiB**，所以复现工具按「8 个周期 × 最坏帧」量，不只量日线。

### 2 增长来源与占比（`chart` 内部，同一帧）

| 分区 | 改前（6,918.1 KiB） | 占比 | 改后（167.7 KiB） | 占比 |
|---|---|---|---|---|
| `chart.bars`（K 线行） | 3,575.3 KiB | 51.7% | 81.9 KiB | 48.8% |
| `chart.indicators`（指标线） | 3,336.1 KiB | 48.2% | 79.0 KiB | 47.1% |
| 其它（`view`/`zoom`/`frame`/`overlay`/`markers`/…） | 6.7 KiB | 0.1% | 6.8 KiB | 0.1% |

- `main_lines` 2,269.0 KiB + `sub_lines` 1,063.9 KiB（MA 4 条 + MACD 3 条，**每条长度 = 根数**）；
- 结论：**不是某一节独大**，是「整段进快照」把 bars 与 lines 一起放大了 2.6–40 倍
  （5 分钟档 49,105 根）。`overlay`/`drawings`/`annotations`/`markers`/`ruler` 都在 0.1% 量级，
  与本票无关。

### 3 修法（一句话 + 落点）

**只在 `kernel/providers/live.py` 做帧窗口：左侧上下文封顶 `CONTEXT_BARS`（300 根），
一屏最多 `FRAME_COLUMNS`（1200）个图元、超了按屏幕列合并（新字段 `chart.frame` 给换算表）；
`chart.js` 只按 `visible` 吃掉内核多带的 `PAN_MARGIN`（240 根）余量，不再二次裁数据。**

- `live._revealed()`：`Session.bars`（上市至今 → 游标）→ 尾部「已揭示窗口 + 300 根上下文」
  （`docs/03` §10 原话就是「已揭示 + **左侧历史窗口**」，这是那个窗口的宽度）；
- `live.Frame` / `_frame()` / `_merge_cells()`：真 bar → 图元的分组（`o` 首开、`h`/`l` 极值、
  `c` 末收、`v` 求和、`t` 组内末根，**从末根往前对齐**，末图元恒为视图根）；
  `every = ceil(可见根数 / 1200)`，放大到可见 ≤1200 根时 `every == 1` → 一根 = 一根；
- 指标线按同一分组取「组内最后一个有效值」；`overlay` 同理（先在真 bar 上算比值、再合并）；
- 买卖点 `chart_index` / 画线 `index` / 标注 `index` / 尺子 `bar1/bar2` 一律过 `Frame.at()`
  换算（标注落盘仍是会话绝对下标，老文件照读）；
- 语义不变：8 个周期都非空、`chart.zoom.total` 仍是已揭示真根数、100% 仍等于「开局至今全部」、
  画线八项/黄金分割/大盘对照/标注/尺子全部照画（`accept_v0` 39 步覆盖它们）。

### 4 体积断言能红（`analysis/tests/test_snapshot_budget.py`，进 `--lane fast`）

| 用例 | 判据 |
|---|---|
| `test_every_period_fits_the_frame_budget` | 8 个周期各拉一帧：raw ≤400 KiB、gzip ≤100 KiB；最坏帧必须是 5 分钟档 |
| `test_the_budget_guard_has_teeth` | **反证**：`FRAME_COLUMNS=10^9` + `CONTEXT_BARS=10^9` → 同一帧立刻 >400 KiB（实测 6× 基线） |
| `test_frame_maps_cells_back_to_the_revealed_bars` | `frame.total == zoom.total`、`every × 图元数 ≥ total`、末图元 = 视图根 |
| `test_zooming_in_returns_one_bar_per_cell` | 放大到 ≤1200 根：`every == 1`，帧只带 `visible + PAN_MARGIN` |
| `test_indicator_lines_stay_aligned_with_the_cells` | 指标序列长度 == `len(chart.bars)`（画线不错位） |
| `test_marks_and_drawings_stay_inside_the_frame` | 买卖点/画线的下标都落在帧内 |

另外 `analysis/tests/test_kernel_server_gzip.py` 的 golden（1,902 根那一帧）跟着改成新字节
（271,064 → **141,407** B、sha256 换新），并把「同帧 gzip/raw」护栏按新形状调到 0.32
（实测 0.2978 —— 合并之后重复模式变少）。

### 5 `accept_v0` 连跑 5 次（同一 HEAD、每跑前清残留）

**A. 本票树（39 步，`HEAD=2fefaf7`）—— 连跑 5 次全绿**

| 跑 | 耗时 | 覆盖 | `chart.periods` | 结论 |
|---|---|---|---|---|
| 1 | 70.4 s | 39/39 | 通过（1.8 s） | 全绿 |
| 2 | 72.1 s | 39/39 | 通过 | 全绿 |
| 3 | 101.7 s | 39/39 | 通过 | 全绿 |
| 4 | 98.1 s | 39/39 | 通过 | 全绿 |
| 5 | 63.3 s | 39/39 | 通过 | 全绿 |

seed 分别是 1650392734 / 1506599597 / 1475169707 / 240170101 / 401445530（每次随机）；
`chart.periods` 实测 1.8–2.3 s，**超时 0 次**（改前 5 跑 5 红都是它）。

**B. 并入 `v1.0-integration` 之后（40 步，`HEAD=c190aee`，含票 06 的「除权日交易」）**

| 跑 | 耗时 | 覆盖 | 结论 |
|---|---|---|---|
| 1 | 86.4 s | 40/40 | 全绿 |
| 2 | 79.4 s | 40/40 | 全绿（`trade.exrights` 在内） |
| 3 | 73.3 s | 40/40 | 全绿 |
| 4 | 81.3 s | 36/40 | `env`：`archive.delete` 起 headless Edge 掉线（`accept_v0` 自己标「不计产品红」） |
| 5 | 38.4 s | 4/40 | `env`：上一跑掉线后浏览器起不来（`start.blind` 就掉） |

清残留（`docs/agents/worktree-protocol.md`）在**每一跑之前**做：`msedge` + `crashpad_handler`
+ 孤儿 `juejinshu serve`，然后等 25 s。A 批 5 连绿；B 批前 3 跑连续全绿（40/40）、之后同一台机
连跑到第 8 跑起 headless Edge 开始掉线（`env` 步骤，`accept_v0` 自己标「不计产品红」），
隔 30 s 再跑又全绿。**两批的 `chart.periods` 都没有超时**；B 批的红只有两类：`env` 掉线，
和上面「已知偏差 5」那个 seed 级的 `order.short`。

### 6 门

```
analysis\gate.py --lane docs          green
analysis\gate.py --lane fast          green（1830 passed / 3 skipped，168–204 s；并入集成分支后 1884 passed）
accept_v0（5 连跑，本票树）            39/39 × 5，全绿
accept_v0（并入后 40 步，c190aee）     前 3 跑 40/40 全绿；第 4 跑起 headless Edge 掉线（env，不计产品红）
tools\snapshot_budget.py --seed 1 --span 500   最坏帧 167.7 KiB / 44.7 KiB
tools\snapshot_budget.py --hunt "1..3" --span -1   最狠 168.4 KiB / 45.9 KiB（seed=2 sz000930 5m）
```

### 7 已知偏差（写清不藏）

1. **界面读数的语义微调**（已写进 `docs/03` §7）：`chart.bars.length` 从「已揭示根数」变成
   「这一帧的图元数」（5 分钟档 100% 时 1,108 < 14,448）；「已揭示多少根」读 `chart.zoom.total`
   或新字段 `chart.frame.total`。理由：`chart.bars` 的契约语义本来就是「图上的 K 线」，
   真根数一直由 `chart.zoom.total` 说。
2. **往左翻的深度**：帧只带「可见窗口 + 240 根余量」，所以放大之后能往左翻的是 240 根
   （`docs/02` §4 的最低要求），不再是「整段历史」。100% 时平移本来就是空操作。
3. **合并粒度**：一帧最多 1200 个图元，缩到 100% 时 5 分钟档一格盖 13 根（屏宽列数决定）。
   放大到可见 ≤1200 根时自动回到 1 根 = 1 根。
4. **`accept_v0` 的一个既有脆弱点**（不是本票引入，也没动它的步骤序列）：`chart.daily` 用
   `"%.2f" % float(chart.bars[-1].c)` 比状态条读数（后者是**未收敛**的 `session.bar.close` 取
   2 位）。第 3 位小数恰好跨 2 位边界时两者会差 1 分（实测 seed 1685919905：末根收 6.984751
   → 图上 6.985 → "6.99"，状态条 "6.98"）。本票 30+ 次 accept_v0 里命中 3 次，与本改动无关
   （同 seed 在改前也是这个值），留给收口时统一按 `price_text` 比。
5. **`trade.four_way` 有一个 seed 级既有红**（同样不是本票引入）：seed `1297748210`
   （`sh600234`，跨度 301）在 `order.short` 那一步「提交后 `order.dialog` 没关、`order.error`
   为空」。**两个 HEAD 都复现**：本票 HEAD `1cb35a5`（39 步里 `trade.four_way` 红）与基线
   `1be9c98`（同一 seed 连 `chart.periods` 都红，`trade.four_way` 也红）。内核侧同一 seed
   `order.submit side=short qty=200` 一次过 —— 是下单框那条 UI 路径的问题（票 06/07 的口径），
   与本票的快照体积无关，留给集成的人按 seed 复现。
6. `test_marker_geometry_ui` 等 `ui` 车道用例本票没有单独跑（按 `docs/agents/worktree-protocol.md`
   由集成的人串行跑）；它们在 `accept_v0` 里对应的真实路径（买卖点/气泡/画线/尺子/标注）全绿。

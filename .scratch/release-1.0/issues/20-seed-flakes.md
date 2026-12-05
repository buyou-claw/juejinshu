# 20: 两个「随机种子下必现」的红（下单框路径 / 小数位舍入不对称）

**What to build:** 1.0.0 要「六个门全绿」，但 `accept_v0` 用**随机 seed** 跑时有两处会稳定红——它们不是环境抖动，是产品缺陷，只是平时被随机性遮住。这张票把两处都定位到根因并修掉。

**Touches:** `juejinshu/domain/trading.py`, `juejinshu/domain/session.py`, `juejinshu/kernel/providers/live.py`, `juejinshu/ui/**`, `analysis/accept_v0.py`, `analysis/tests/**`

**Blocked by:** 05（小数位口径）、10（标记与订单反馈）

**Status:** resolved

## 最小复现（先复现再动手）

### 1) `order.short` @ `--seed 1297748210`

```powershell
$env:JJS_PYTHON = "E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe"
cd E:\ai_project\juejinshu-wt\t20
& $env:JJS_PYTHON analysis\accept_v0.py --seed 1297748210
```

当时的读数（`trade.four_way` → 第 3 笔 `order.short`，31.4 s 后红）：

| 项 | 值 |
|---|---|
| 票 | `sh600234`（当期名「ST山水」，主板） |
| 窗口 | 301 根，起点 2015-04-27 |
| 那根 K | 2015-05-05：前收 16.06 → 收盘 15.12（**−5.85%**） |
| 下单框 | `side=short`、`price=15.119999885559082`（框里显示 15.12）、`qty=200` |
| 内核回 | `ORDER_REJECTED`「价格 15.12 已至跌停价 15.26，无法卖出」 |

**为什么只在某些 seed 下出现**：`stocks.json` 只有**当期**名字。它今天叫「ST山水」→ 主板
ST 档 ±5%；2015 年它不是 ST（主板当时 ±10%）。−5.85% 的 K 在 5% 档下算出跌停
`round(16.06×0.95, 2)=15.26`，收盘 15.12 在它下面 → 开空被误杀。窗口里没有
「当期名与历史档位打架」的 K 时，同一条断言恒绿——所以它看起来像「随机」。

**票面原判「内核命令一次过、缺陷在界面路径」被实测推翻**：界面发的是
`price=15.119999885559082`（`dialogs.order.price` 原值，不是框里显示的 15.12）与 `qty=200`，
与 `bridge.dispatch("order.open"/"order.submit")` 会发的**同一份**；内核在同一根上同样拒
（实测 `order.submit` 回 `ok:false`）。真正的分叉在**内核取档位的依据**（当期名 vs 那一天的
档位），不在打开/填价/提交之间的状态或坐标。

### 2) `chart.daily` @ `--seed 1685919905`

```powershell
& $env:JJS_PYTHON analysis\accept_v0.py --seed 1685919905
```

读数：

| 项 | 值 |
|---|---|
| 票 | `sz002480`，窗口 339 根，第一根 2014-06-18 |
| 末根收盘（全精度） | `6.984752` |
| `status.price` 实际 | `'6.98'` |
| 断言期望 | `'6.99'`（`fmt.price_text(round(6.984752, 3))`） |

**为什么只在某些 seed 下出现**：`api.slim()` 把 `chart.bars[].c` 收敛到 **3 位小数**
（`CHART_DECIMALS=3`，票 19 的帧预算），`6.984752` 在线上是 `6.985`；`format.py` 对全精度
`6.984752` 按两位取位是 `6.98`，对传输副本 `6.985` 是 `6.99`——**第 4 位正好压在 2 位舍入
边界**的「舍入不对称」。`<1 元` 的价格还会在 `0.9996 → 1.0` 处改变小数位数（3 位 → 2 位），
是同一形状。只有窗口里出现这种收盘才会红，所以是 seed 相关的。

## 修根因

### 下单框 / 涨跌停档位

- `trading.limit_pct_for_bar(pct, prev_close, close)`（新）：**只有 5% 这档**会因为「这根 K
  自己的涨跌幅超过 5% + 按分四舍五入的容差（`0.005/prev`）」而放宽到能装下它的**最小**档
  （10/20/30%）。板块档位（10/20/30）是代码属性，不随当期名字变；真跌停那根（−5.00% ±
  半个分位）仍按 5% 判、开空照样被拦。
- `session._limit_pct()` 把「当期名判出的档位 + 前收 + 当前收盘」递给它。
- 用例：
  - `analysis/tests/test_trading_rules.py::test_st_tier_follows_the_bar_when_the_name_is_only_a_today_label`
    （档位阶梯：真跌停留 5%、−5.85% 升 10%、−15% 升 20%、非 5% 档不参与）；
  - `analysis/tests/test_trading_session.py::test_st_limit_tier_follows_the_bar_not_only_the_todays_name`
    （窗口第 2 根真跌停被拒、第 3 根 −6% 放行）；
  - `analysis/tests/test_seed20_order_paths.py`（**界面路径 vs 内核命令路径**：同一根上点
    `order.short` + 填 200 + 提交 与 `order.open` + `order.submit` 两笔同方向/同价/同量；
    真跌停那根两条路径都拒）；
  - 夹具 `analysis/tests/seed20_lib.py`：20.00 → 19.00 → 17.86，窗口起点 122。

### 小数位

- `accept_v0.step_chart_daily`：参考值从 `chart.bars[-1].c`（**传输精度副本**）改为
  `session.bar.close`（全精度真值）；并**新增两条断言**——`session.bar.text.close` 与
  `status.price` 同串、`chart.bars[-1].c` 与真值差 ≤ 0.0005（图上那根就是状态条那根）。
  **断言没放宽，是加严**：原来那条 `status.price == fmt.price_text(close)` 一个字没改，
  只是把 `close` 换成真值。
- `selfcheck` 的「改坏」跟着改用全精度收盘；`test_live_ui.py` 同一处也改用
  `session.bar.close`（原来也在拿 3 位副本取位）。
- 价格显示收敛：
  - 内核：`dialogs.order.price_text`（新增，只增不改）；`session.bar.text` 与
    `settlement.markers[].price_text` 已有；工具窗的成交价走 UI 唯一那份 `JJS.priceText`
    （**不**扩 `trades[]` 的键集——`test_order_provider` 的契约键集原样）。
  - UI：`app.js` 新增 `JJS.priceText`（≥1 元两位、<1 元三位；`core/format.py` 的唯一镜像）；
    状态条照 `bar.text` 印；下单框/成交记录/结算行优先照内核给的串；图表价格轴/末价/止损/
    黄金分割、十字光标价签、持仓成本/浮盈行、止损提示走 `JJS.priceText`。
  - 不动：金额（`money`/`fixed` 的金额列）、涨跌/涨幅/比率、CSV（v1 冻结，硬规矩 3）、
    `api.CHART_DECIMALS=3`（传输精度，不是显示）。

### 格式化点盘点（`grep -n "toFixed(\|%\.2f\|%\.3f\|price_text" juejinshu/`）

价格显示点 **18 处：改 12 / 留 6**；另有金额、比率、坐标三类 **6 处**明确不动。

| # | 位置 | 是什么 | 处置 | 为什么 |
|---|---|---|---|---|
| 1 | `core/format.py` `price_text/price_decimals` | 价格显示口径 | **留** | 唯一口径；Python 侧所有价格串都从它出 |
| 2 | `domain/session.py` `_bar_payload().text` | 状态条 4 个价格 | 留 | 调 `fmt.price_text`（全精度） |
| 3 | `domain/trading.py` 拒单文案 | 价格/涨跌停价 | 留 | 调 `fmt.price_text`（`<1 元` 三位） |
| 4 | `kernel/providers/live.py` `_fill_text` | 成交提示「@ 价」 | 留 | 调 `fmt.price_text` |
| 5 | `kernel/providers/live.py` 尺子标签 | 起/终价 | 留 | 调 `fmt.price_text`；幅度仍 `%+.2f` |
| 6 | `domain/settlement.py` `price_text` | 结算行成交价 | 留 | 调 `fmt.price_text` |
| 7 | `kernel/providers/live.py` `_order_payload` | 下单框默认价 | **改（加 `price_text`）** | 框里不再 `toFixed(2)`；`<1 元` 的票也能看到三位 |
| 8 | `analysis/accept_v0.py` `chart.daily` | 状态条期望值 | **改参考值 + 加 2 条断言** | 不能拿 3 位传输副本取位 |
| 9 | `analysis/tests/test_live_ui.py` | 同上 | **改参考值** | 同一个坑 |
| 10 | `ui/app.js` `renderLive` 4 个价格 | 状态条 | **改** | 照 `bar.text` / `priceText`，不再 `toFixed(2)` |
| 11 | `ui/app.js` `stats.price` | 成本 / 现价 | **改** | 走 `priceText` + `bar.text.close` |
| 12 | `ui/app.js` `account.cost` | 持仓成本 | **改** | 走 `priceText` |
| 13 | `ui/app.js` `settle.marker.price` | 结算行成交价 | **改** | 走 `m.price_text`，旧快照才退回 `priceText` |
| 14 | `ui/chart.js` 价格轴 / 末价 / 止损 / 黄金分割 | 4 个价格标签 | **改** | 走 `priceLabel` → `JJS.priceText`（原来固定两位） |
| 15 | `ui/draw.js` 十字光标价签 | 价格 | **改** | 走 `JJS.priceText`（原来 `toFixed(2)`） |
| 16 | `ui/menu.js` 下单框默认价/改价判定 | 价格 | **改** | 照 `dialogs.order.price_text`，老快照才退回两位 |
| 17 | `ui/menu.js` 交易记录/交易日志价格、止损提示、`chart.stop` | 价格 | **改** | 走 `JJS.priceText` |
| 18 | `ui/screens.live.js` / `screens.settle.js` 旧快照兜底 | 价格 | **改** | 走 `JJS.priceText`，不再留第二份 `fixed(2)` |
| 19 | `domain/csvio.py` 成交价 `.2f` / 成本价 `.3f` | CSV 列 | **留** | v1 冻结格式（硬规矩 3） |
| 20 | `kernel/api.py` `CHART_DECIMALS=3` | 图形数据**传输**精度 | **留** | 不是显示；票 19 的帧预算，改它会把 `chart.bars` 撑大 |
| 21 | `app.js` `signed/pct`、胜率/盈亏比/回撤/字号、`screens.*` 的 `%` | 涨跌/百分比/比率 | 留 | 不是「元价格」；按各自口径两位/一位 |
| 22 | `chart.js` SVG 坐标 `.toFixed(1)`、`draw.js` 路径坐标 | 几何 | 留 | 像素坐标，不是价格 |
| 23 | `menu.js` 大盘对照 `toFixed(4)` | 指数比值（首/末） | 留 | 不是个股价格；比值 4 位是既有口径 |
| 24 | `domain/archive.py` / `tools.py` / `session.py` 现金检查 | 收益率/百分比/金额 | 留 | 金额与比率，不进价格口径 |

> `JJS.priceText` 是 UI 侧**唯一**的价格格式器；它存在的唯一理由是「十字光标价、旧快照兜底」
> 这类值不来自内核。凡是内核给了 `text` / `price_text` 的地方都照印，不重算。

## 种子矩阵（每行一条 `accept_v0`，40/40 绿）

命令（每条之前清 headless Edge / 孤儿内核；串行）：

```powershell
& $env:JJS_PYTHON analysis\accept_v0.py --seed <SEED> --json .tmp_t20\matrix\<SEED>.json
```

| seed | 票（窗口量级） | 窗口 | 覆盖 | 结果 | 耗时 |
|---|---|---|---|---|---|
| 2 | `sz000930`（1.73–2.97 元） | 314 | 1–10 元 / 浅窗口 | 40/40 绿 | 68 s |
| 24 | `sh600221`（1.02–2.23 元） | 482 | 1–10 元 / 长窗口 | 40/40 绿 | 91 s |
| 31 | `sz000652`（2.32–4.99 元） | 303 | 1–10 元 / 浅窗口 / 除权 1 | 40/40 绿 | 67 s |
| 248 | `sh600261`（0.32–0.61 元） | 406 | **<1 元**（全窗口） | 40/40 绿 | 81 s |
| 188 | `sh600558`（0.95–1.91 元） | 480 | **<1→1 元边界** / 长窗口 / 除权 2 | 40/40 绿 | 90 s |
| 212 | `sz000596`（182.9–281.2 元） | 401 | **100+ 元** | 40/40 绿 | 84 s |
| 5 | `sh600547`（13.5–26.8 元） | 459 | 10–100 元 / 除权 2 | 40/40 绿 | 86 s |
| 7 | `sz002247`（1.97–6.14 元） | 382 | 1–10 元 / 除权 2 | 40/40 绿 | 83 s |
| 19 | `sh600038`（12.9–34.4 元） | 473 | 10–100 元 / 长窗口 / 除权 2 | 40/40 绿 | 86 s |
| 20 | `sz300029`（3.30–7.31 元） | 485 | 创业板 20% 档 / 长窗口 | 40/40 绿 | 87 s |
| 1297748210 | `sh600234`（ST 历史 5% 档） | 301 | **原始红 #1** | 40/40 绿 | 65 s |
| 1685919905 | `sz002480`（6.98 元舍入边界） | 339 | **原始红 #2** | 40/40 绿 | 70 s |
| 53 | `sh601000`（0.70–1.15 元） | 457 | <1→1 元边界 / 除权 3 | 40/40 绿 | 83 s |
| 26 | `sh601888`（19.1–69.2 元） | 491 | 10–100 元 / 长窗口 / 除权 2 | 40/40 绿 | 89 s |
| 1876 | `sh600519`（1,227–1,974 元） | 397 | **1000+ 元**（茅台近年窗口） | 40/40 绿 | 84 s |

> **1000+ 元**：随机抽票的窗口里，库里唯一可能达到 1000+ 的个股是 `sh600519`（复权后近年
> ~1,200–2,300 元）；它要被抽中（`pool.codes` 洗牌后第一位）且起点落在最近约 15% 的历史里，
> 概率约 1/1000。预扫 30 万个 seed 命中 21 个，取 **seed 1876**（span 397、起点 4801、
> 窗口 1,227–1,974 元）补进矩阵；矩阵共 15 个固定 seed。

## 判据勾选

- [x] 两处都给出**最小复现**（seed + 步骤 + 当时的读数值），并解释为什么它只在某些 seed 下出现
- [x] 修到**不再依赖 seed**：15 个固定 seed 全绿；表见上
- [x] 断言一条都不许放宽（`order.short` 与 `chart.daily` 那两条原样；`chart.daily` 另加两条）
- [x] 小数位：全产品只有 `core/format.py` 一份口径；`grep` 出的格式化点逐个说明（见上表）
- [x] 下单框：有 `test_seed20_order_paths.py` 钉住「界面路径」与「内核命令路径」同一结果
- [x] `--lane fast` / `docs` / `teeth` 全绿；`accept_v0` 那 15 个 seed 全绿（数字见「交付证据」）

## 交付证据

```
# 两处原始红（修复后同一 seed 全绿）
& $JJS_PYTHON analysis\accept_v0.py --seed 1297748210
  → [accept_v0] 全绿｜失败 0 步｜覆盖 40/40｜64290 ms（修复前 trade.four_way 红：ORDER_REJECTED 跌停 15.26）
& $JJS_PYTHON analysis\accept_v0.py --seed 1685919905
  → [accept_v0] 全绿｜失败 0 步｜覆盖 40/40｜69727 ms（修复前 chart.daily 红：期望 6.99、实际 6.98）

# 种子矩阵：15 个固定 seed，逐条 40/40 绿（报告：.tmp_t20\matrix\<seed>.json）
# 2 24 31 248 188 212 5 7 19 20 1297748210 1685919905 53 26 1876
# 耗时 65–91 s/条；early_reads 全 0

# 门
& $JJS_PYTHON analysis\gate.py --lane docs   → green，2.2 s
& $JJS_PYTHON analysis\gate.py --lane fast   → green，1886 passed / 3 skipped / 169 s
& $JJS_PYTHON analysis\gate.py --lane teeth  → green，302 passed / 19.1 s（selfcheck 6.1 s）
& $JJS_PYTHON -m pytest analysis\tests\test_accept_run.py -q → 7 passed / 72 s（干净串行）
& $JJS_PYTHON -m pytest analysis\tests\test_seed20_order_paths.py -q → 2 passed / 5.8 s

# commit
87c6bda 20: 种子红的两处根因（历史 ST 档位 / 价格显示取全精度）
（收票提交即本条：`20: 收票（种子矩阵 + 证据）`）
```


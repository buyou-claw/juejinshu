# 08: 八个周期与 29 个指标

**What to build:** 图表工具条上的 8 个周期（5/15/30/60/120 分、日、周、月）随时切换；「指标 ▾」能换 29 个指标并调参数；默认主图 MA、副图 MACD。

**Blocked by:** 04

**Status:** resolved

- [x] 8 个周期都能切，切到 5 分钟能往左翻至少 240 根上下文
- [x] 15/30/60/120 分由 5 分钟聚合、周/月由日线聚合，与 v1 同源结果一致（抽样对比）
- [x] 29 个指标逐个能算出并画出，参数可改且即时生效
- [x] 切周期保留持仓、现金、成交记录与游标日期
- [x] 指标选择与参数落本机配置，重开仍生效

## 交付证据

### 0 落点（改了什么）

| 文件 | 内容 |
|---|---|
| `juejinshu/domain/periods.py` | `aggregate(bars, period)` = 8 周期统一入口（分钟走 5 分钟聚合、周/月走日线聚合；桩拆掉） |
| `juejinshu/domain/indicators.py` | 29 个指标实现（纯标准库，逐条照 v1 公式）+ `REG`/`compute`/`params_for`/`param_spec`/`panel_of` |
| `juejinshu/kernel/providers/live.py` | `chart.period` / `chart.indicator` 两条命令；`chart.bars` 按周期聚合（含截止重采样）；`chart.indicators` 序列 + 目录；选择落 `config.json` 的 `ui_state.chart` |
| `juejinshu/ui/chart.js` | 三块版面（主图 60% / 量窗 13% / 副图 27%）+ 主图叠加 / 副图独立轴 / 柱状（VOL·MACD） |
| `juejinshu/ui/screens.live.js` | 8 个周期按钮 → `chart.period`；「指标 ▾」/两个 chip → 29 键菜单；参数框改完即时发命令 |
| `juejinshu/ui/index.html` `ui/styles.css` | 周期按钮与指标控件接活（去掉 `disabled`）+ 指标菜单 DOM 与样式 |
| `analysis/tests/test_periods_aggregate.py` `test_periods_chart.py` `test_indicators_registry.py` `test_indicators_v1.py` `test_indicators_chart.py` `test_indicators_ui.py` `sample_bars.py` | 新增 6 个测试文件 + 1 个确定性造数模块 |
| `analysis/tests/test_domain_stubs.py` `test_shell_ui.py` | 把「桩会抛异常」「控件仍置灰」改成「已实现/已接活」 |
| `analysis/reports/t08-live-5m-kdj.png` | 真窗口截图（5 分钟 + 副图 KDJ + 指标菜单） |

### 1 `aggregate` 最终签名

```python
def aggregate(bars: Sequence[Bar], period: str) -> list[Bar]
# 分派：15m/30m/60m/120m → aggregate_minutes（输入原始 5 分钟）
#       1d/1w/1M        → aggregate_daily（输入日线，调用方已裁到游标日）
#       未知键          → KernelError("BAD_REQUEST")
```

### 2 真数据：8 周期 → 根数（`sh600000` 之外随机一局：`sz300202`，游标 2013-03-08，日线 2671 根）

```
周期  根数   首帧ms  稳定帧ms  首/末时点
5m      480     497         4  2013-02-25 09:35 -> 2013-03-08 15:00
15m     480      32         6  2013-01-21 09:45 -> 2013-03-08 15:00
30m     480      43         6  2012-12-05 10:00 -> 2013-03-08 15:00
60m     480      59         7  2012-09-05 10:30 -> 2013-03-08 15:00
120m    480      88         4  2012-03-13 11:30 -> 2013-03-08 15:00
1d      461       6         4  2011-04-15 -> 2013-03-08
1w       96       2         4  2011-04-15 -> 2013-03-08
1M       24       3         3  2011-04-29 -> 2013-03-08
```

- 分钟级的窗口预算 `MINUTE_CONTEXT_BARS = 480` 根/帧；5 分钟时左侧上下文 = 480 − 48 = **432 根 ≥ 240**。
- 首帧是冷读（整份 5 分钟文件解压 + 聚合），之后同一天内命中 `_jjs_chart_cache`，稳定帧 4~7 ms。

### 3 截止重采样（双盲泄漏点）

```
游标 20130311（上一交易日 20130308）-> 1w 末根 t=2013-03-11 c=37.16 o=36.20 h=37.30 l=36.20
日线 close=37.16；全图最大时点=2013-03-11
```

即：切到周线时最后一根只用到游标日为止的日线（`date` = 游标日、`close` = 当日日线 close），
图上没有任何游标日之后的时点。测试：`test_periods_chart.py::test_week_bar_stops_at_the_cursor_and_never_sees_the_future`
（推进一根后末根跟着走）+ `test_weekly_high_low_only_come_from_revealed_days`（高/低/开也只来自已揭示那几天）。

### 4 29 指标与 v1 对照：**29/29 通过**（容差 1e-6）

真数据（末 462 根日线，逐点全序列）：

```
MA 37.74800033569336(偏差 0)   BOLL 27.375851796445996(7.11e-15)  BBI 35.84937526782353(0)
KTN 28.974275046941145(0)      EXPMA 35.728215756588625(0)       SAR 34.22712241254883(0)
VOL 6912.4(0)                  MACD 1.742743666701967(0)         KDJ 81.76301066960743(8.53e-14)
RSI 65.84810673870084(7.82e-14) BIAS -1.4410759962157171(0)      OBV 461852.8333333333(0)
WR 26.097557174527775(0)       CCI 58.63458564433539(1.05e-12)   PSY 58.333333333333336(0)
ROC 20.336790341057785(0)      MTM 6.280000686645508(0)          DPO 5.079998016357422(0)
ATR 1.6628571919032507(0)      DMA 3.714600086212161(0)          TRIX 0.9753293332172024(0)
VR 149.4421537715256(0)        EMV 8.893855921595616e-05(0)      MFI 80.7549458424621(0)
CR 200.82847179451525(0)       MASS 26.380224483125232(0)        BRAR 140.057695933389(0)
DMI 64.39219937438975(0)       ASI 1629.1865577942801(0)
```

`synthetic` 320 根同源对照 + 8 组非默认参数对照也在 `test_indicators_v1.py`，逐条全序列 1e-6。

### 5 测试

```
python analysis\run_tests.py
658 passed, 1 skipped in 131.62s     # 合入 v0-integration 之后（基线 355 项）
```

新增用例：`test_periods_aggregate.py`(7) `test_periods_chart.py`(19) `test_indicators_registry.py`(71)
`test_indicators_v1.py`(96) `test_indicators_chart.py`(14) `test_indicators_ui.py`(6)。

### 6 本机配置落点

`cache/config.json` 的 `ui_state.chart = {period, main, sub, params:{键:{参数名:值}}}`；
15 项 `Settings` 字段名一个没动。真窗口验证：切主图 BOLL + 把 N 改成 10 → 关掉进程 →
同一个 `JJS_ROOT` 再起一局 → 快照与 chip 都还是 BOLL/10（`test_indicators_ui.py`
最后一个用例，起两次 `uiapp.App`）。

**契约洞**：`core/config.py:204` 的 `config.save()` 只写 15 项，票 12 的「保存设置」走它，
会把 `ui_state` 整段抹掉。本票在 `live.py` 里加了自愈（每 3 s 比一次盘，段没了就补写回去，
`test_indicators_chart.py::test_settings_save_cannot_lose_the_indicator_choice`）；
根治要 12 让 `config.save()` 保留未知键（或把 `ui_state` 并进同一份 raw）。

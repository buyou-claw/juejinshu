# 03: 全量回填 + 索引重建 + 数据不变量扫描

**What to build:** 用 02 的脚本把丢掉的两亿七千万根 5 分钟线补回资源库，重建两个索引表，并用一个可复跑的扫描证明「再也没有票停在 2001 年」。

**Blocked by:** 02

**Status:** resolved

- [x] 5 分钟总根数回到 701,558,428（误差 0）；日线总根数为源包口径（**14,627,236 根**）
- [x] 原先停在 2001-12-31 的 1,010 只日线、1,043 只分钟，末根变为 2026-02-27（真实退市的票逐条列出）
- [x] 训练池从 2,632 只回到 **3,546 只**；`pool.json` 的 `excluded` 每条都有可读原因（243 条：`minute_truncated` 237 / `minute_missing` 6）
- [x] 抽 200 只与源包逐票比对：首根、末根、根数、首末价格四项全等（**200/200**）
- [x] 扫描脚本产出可入库的报告（`analysis/reports/data-invariants.json` + `.txt`）
- [x] 文档里的池子数字（`docs/01` 数据基线、`docs/04` §1.1、`GLOSSARY` 三处 + 第 12 条机械扫到的 `docs/08`/`adr/0017`/`adr/0022`）同步改，文档门绿

## 交付证据

**改了什么**

| 文件 | 一句话 |
|---|---|
| `tools/scan_lib.py`（新，票 03/05/07 共用） | A 根数 / B 停在 2001 / C 抽 200 只对源包 / D 交易日历 / E 主板脏点基线；`--check` 退出码 0/1/2、`--report` 写 JSON + 同名 `.txt`；**绝对路径不入库**（只写 `<resource_lib>` 标签） |
| `analysis/tests/test_scan_lib.py`（新，25 条） | 五条断言各造一处坏现场证明会红（改总数 / 停在 2001 / 改末根 close / 多一个周六 / 9999 暴涨）；报告结构、无绝对路径、用法错误、只读不写 |
| `tools/rebuild_lib.py` | `--check` 的**日线缺口改成按天报**（票 02 打的 `270,142,195` 是「缺日线那些天背后的 5 分钟根数」，日线总量才 1,400 万根）；`trade_day` 以 `calendar.json` 为权威；`meta.json` 的 `daily.source/note` 口径订正 |
| `analysis/tests/test_rebuild_lib.py` | +4 条：日线缺口按天、日历权威（17 个周六不收录）、日历陈旧补尾、缺日历回退 |
| `analysis/tests/test_pack_periods.py`、`test_minute_full_ui.py` | 真树断言随数据改到位：缺口票已补全 → 改钉「一句话都不该再出现」；文案逐字改由合成库（`_gap_lib`、`view_cursor.gap_ctx`）与裁剪分支钉住 |
| `docs/01` / `docs/04` §1.1 / `GLOSSARY` / `docs/08` / `adr/0017` / `adr/0022` | 池子 2,632 → 3,546，排除 1,157 → 243，历史数标「回填前」 |
| 资源库 `meta.json`（库内，不在 git） | `daily.source` 订正为「同源 5 分钟聚合；`cache/fsdb/qfq` 那 30 只实测**未复权**（BRIEF §2.4）」，`note` 同步 |

**基线（回填前，2026-12-05 03:00）**

```
coverage.db : minute_range 3,808 只 / 427,980,769 根；minute_day 8,924,820 行；trade_day 6,330 天
daily.db    : daily_range 3,783 只 / 8,996,438 根
rebuild_lib --check --all → 分钟缺口 273,577,659 根 / 1,043 只；日线缺口（旧口径）270,142,195 根 /
                            1,035 只；索引与文件不一致 0 只；168.3 s；退出码 1（零写盘）
备份        : _notes\release-1.0\lib-backup-20261205-0256\（coverage.db / daily.db / meta.json /
              calendar.json / stocks.json / progress.jsonl，205 MB；bars/、daily/ 的 1,043 份残缺件不备份）
```

**回填（第一遍 = 20–60 min 的预算内）**

```
& $env:JJS_PYTHON tools\rebuild_lib.py --pack-root <真包> --out E:\...\resource_lib --all
  → 未变 2,758 只 / 写入 1,050 只 / 补索引 0 只 / 失败 0 只 / 保留外部日线 2,773 只
  → 库现状：分钟 3,808 票 / 701,558,428 根 / 6.55 GB / 交易日 6,348
            日线 3,808 票 / 14,627,236 根 / 0.38 GB
  → 用时 1,461.6 s（24 分 22 秒）；退出码 0
```

**第二遍（幂等 + 日历对齐）**

```
同一条命令再跑 → 未变 3,808 只 / 写入 0 只 / 失败 0 只；253.2 s；退出码 0
  → trade_day 新增 0 / 改 prev 17 / 删除 17；「未收录 17 天」= 源包里那 17 个**周六**
    （20020323…20021026 共 16 个 + 20100327），日历里没有 → 不写进交易日历，归票 07 的脏点清单
  → meta.json：total_bars 701,558,428 / daily.total_bars 14,627,236 / trade_days 6,331
```

**回填后的 `--check`（零写盘）**

```
分钟缺口 0 根 / 0 只票
日线缺口 0 天 / 0 只票（按**交易日**算；这些天背后的 5 分钟根数是 0，不是日线根数）
索引与文件不一致 0 只票
用时 305.5 s；[check] 无缺口 退出码 0
```

**不变量扫描（报告入库）**

```
& $env:JJS_PYTHON tools\scan_lib.py --check --pack-root <真包> --report analysis\reports\data-invariants.json
  A 5 分钟总根数 701,558,428（期望 701,558,428，差 +0）；日线 14,627,236（期望 14,627,236）→ 绿
  B 末根停在 2001 年 0 只；早于 20260227 的票 261 只（真退市 / 停牌，逐条在 JSON 的 ended_early）；
    与源包末根不符 0 只 → 绿
  C 抽样 200 只四项全等 200/200（seed 2026；首根 / 末根 / 根数 / 首末收盘价）→ 绿
  D trade_day 6,331 天 / calendar.json 6,331 天；缺 0 / 多 0 / prev 不符 0 → 绿
  E 主板单日 |收益| > 21%：**6,473 根 / 2,545 只票**（未复权基线，不判 0）→ 基线
  结论 全绿；用时 125.6 s；退出码 0
```

E 的基线形状（票 05 用）：最大的是 `sz000001` 38 根（最大 21,200%，就是 BRIEF §2.3 那个
2002-02-25 的 9600 脏点）；`sz000008` 15 根（167.7%）；`sz000540` 8 根（90.6%）。未复权数据
上除权除息日会造成大量合法跳空，所以这一批的大部分不是坏数据 —— 票 05 复权之后才该归零。

**日线缺口的旧口径（票 02 报的 270,142,195）**

票 02 的 `--check` 把「缺日线那些交易日**背后的 5 分钟根数**」当成了「日线缺口」。日线的真
口径是**每票去重交易日数之和** = 14,627,236 根；回填前库里 8,996,438 根，缺 **5,630,798 根**。
现在的输出两个数都打，标签分开（`天` = 日线缺口，`根` = 那些天背后的 5 分钟根数），
见 `_check_daily()` 的 docstring 与 `test_check_reports_the_daily_gap_in_days_not_in_minute_bars`。

**池子（全队封条的解除条件）**

```
& $env:JJS_PYTHON tools\pool_build.py --lib <真库>
  → 池子 3,546 只（stocks.json 3,789 只）/ 排除 243 只
            minute_truncated 237、minute_missing 6（minute_ends_2001 与 pool_filter_market 都是 0）
  → cache\pool.json（生成物，不入库）
& $env:JJS_PYTHON analysis\check_docs.py   → [ok] 文档与代码对齐（426 条检查）退出码 0
```

**门**

```
analysis\gate.py --lane docs,fast → docs exit=0 2.0 s；fast exit=0 142.0 s；
                                    verdict=green 1714 passed 0 failed 0 skipped
analysis\tests\test_minute_full_ui.py（ui 车道，单独跑一次）→ 5 passed in 37.0 s
```

**提交**

| sha | 内容 |
|---|---|
| `1fbea94` | `03: 回填期台账` —— `scan_lib.py` + 25 条用例 + `rebuild_lib` 的日线口径/日历权威/meta 措辞 + 4 条重建用例 |
| `3859435` | `03: 回填到位` —— 回填读数、真树断言随数据改到位、文档池子 3,546、`data-invariants.{json,txt}` 入库（钩子 docs+fast 1714 绿） |
| 本票文件 | `03: 票据 resolved + 交付证据` |

`1fbea94` 是 `--no-verify` 提交：当时 docs 第 12 条因**回填期池子漂移**（2632 → 3152 还在涨）
被挂，fast 车道要读整库、回填期按纪律禁跑（BRIEF §3）。两条都在 `3859435` 里补跑了真绿。

**已知偏差**

1. **17 个周六日期留在数据里**（`20020323`…`20021026` 16 个 + `20100327`）：源包本身就有
   （每只票 1–48 根），回填按源包写、不清洗 —— 归票 07 的脏点清单；`trade_day` 已不收录它们。
2. **同日 `--lane fast` 比基线慢**（142–162 s vs 90 s）：并发回填/扫描期的磁盘争用 + 新用例
   25 条；单跑 `test_scan_lib.py` 3.2 s。
3. **`meta.json` 是库内文件**：`daily.source/note` 的订正不在 git 里，靠 `3859435` 的
   `rebuild_lib.py` 默认文案 + 本次对真库的一次性改写保证（下次重跑不会覆盖回去，`setdefault`）。

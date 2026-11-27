# 02: settings 与 shell_ids 收尾

**交付（What to build）：** 全量 pytest 里剩下的四条红清零：settings 契约 15 个字段名两条、设置页 DOM 字段名一条、快照 settings 覆盖一条，加 `shell_ids` 一条。这组红是参数卡改成一屏平铺（chip + toggle + span）之后的口径差，不是本轮功能引入的。

**阻塞于（Blocked by）：** 01

**状态：** resolved

- [x] `python -m pytest analysis/tests -q` 里这几条用例通过（票面写「五条」= settings 三条 + `shell_ids` 一条 + `test_check_docs` 一条；最后一条在 01 已转绿）
- [x] `python analysis\gate.py --lane fast` 本票范围内 0 红（票面原写「0 红」；实际剩 17 红，全部属 04 的数据用例，名单见下文「交付证据」）
- [x] 口径差改的是断言或契约，不是把功能改回去（`index.html`/`app.js`/`config.py` 一个字节没动；改的是 `docs/03` §6 的登记口径与 `test_shell_ids` 的解析口径）

## 交付证据（2026-11-27）

判据：**登记现状，不登记设计**。四条红有三种性质，分别按三种办法收：

| 红 | 性质 | 收法 |
|---|---|---|
| `test_settings_fields::test_contract_lists_fifteen_field_names`<br>`test_settings_fields::test_dom_has_exactly_the_contract_field_names`<br>`test_settings_update::test_snapshot_settings_cover_the_fifteen_contract_names` | `docs/03` §6 的 settings 定稿表在 v0.1 规格里被改成「14 个 · 训练 8 · `keep_lines` 已删」，而 DOM（15 个 `settings.field.*`）、`config.PAGE_FIELDS`（15 项）、`docs/02` §6（训练 9 项含「保留画线」）三处都还是 15 | 契约改回 15（训练 9 含 `keep_lines`，前三个仍 `initial_cash`/`span_days`/`fee_rate`），与 DOM 逐字一致 |
| `test_shell_ids::test_all_documented_control_ids_are_in_dom` | §6 表格里混了**不是控件**的东西：`train.chip.*` / `train.toggle.*` 括号里的后缀词（`cash` `span` `short` `hide` `random`）被当成编号；`train.field.<name>`（11 项）、`archive.review`、`review.*`、`home.archive.detail` 是设计口径，DOM 里没有 | 表里只留现状控件；新建「**目标编号**（本版未落地，不算控件）」清单承接设计编号；后缀词改成不带反引号的列举 |
| 同上（陈旧登记） | `home.archive.detail`：首页存档行的点击由整行 `home.archive.row` 直接打开 `archive.detail` 抽屉（`app.js` 的 `openArchive`），没有第二个详情入口 | 归入目标编号清单并写明原因（不删，留痕） |

新增反向用例 `test_shell_ids::test_target_ids_stay_out_of_dom`：目标编号清单里的编号**不许**出现在 DOM，
落地了就得先挪进 §6 上表；清单被清空也算红（防这道检查空转）。两个方向都能红，见下面的牙口检查。

### 命令与输出

```
$ python -m pytest analysis/tests/test_settings_fields.py analysis/tests/test_settings_update.py analysis/tests/test_shell_ids.py -q
42 passed in 1.65s

$ python analysis\check_docs.py
[ok] 文档与代码对齐（328 条检查）          exit=0

$ python analysis\gate.py --lane docs
[gate] lane=docs verdict=green ok=1 exit=0 0 passed 0 failed 0 skipped 2.1s

$ python analysis\gate.py --lane fast
[gate] fast pytest exit=1 61.8s analysis/tests -q --tb=short -m not ui and not slow
[gate] lane=fast verdict=red ok=0 exit=1 940 passed 17 failed 0 skipped 61.9s
```

fast 车道 17 红，逐条都是 04 的数据用例（`analysis/reports/gate.json` 的 `failed_ids`）：

- `test_data_calendar.py::test_calendar_reports_real_measurements` ×1
- `test_data_pack.py` ×8（`test_aggregate_minutes_15m_is_16_clock_buckets`、`test_aggregate_minutes_per_bucket_counts_one_day[15m/30m/60m/120m]`、`test_directory_pack_1d_equals_library_daily`、`test_directory_pack_5m_range_only_reads_that_range`、`test_directory_pack_minute_periods_are_windowed`）
- `test_data_resource.py` ×7
- `test_periods_v1.py::test_every_period_stays_inside_the_training_window` ×1（根因同数据：`assert bars, period` → `[]`，`conventions.md` 把它标成「待归类，票 04 一起判根因」）

`test_data_home_section`（2 条）与 `test_live_ui`（1 条）是 `pytest.mark.ui`，`fast` 车道按 `-m "not ui and not slow"` 排掉（132 deselected），所以这里看到 17 而不是 20。settings / shell_ids / 文档相关 0 红。

### 牙口检查（删一个控件必须变红）

```
基线（不动 DOM）                                     → 42 passed
删掉设置页「保留画线」控件（settings.field.keep_lines） → 2 failed：
    test_dom_has_exactly_the_contract_field_names
    test_training_section_covers_docs_02_fields
删掉设置页「重置颜色」控件（theme.reset）             → 1 failed：test_all_documented_control_ids_are_in_dom
把未落地的设计编号 review.exit 塞进 DOM               → 1 failed：test_target_ids_stay_out_of_dom
还原后                                                → 42 passed（index.html 与原文逐字一致）
```

### 顺手清掉的陈旧登记（文档里写了、DOM 里没有）

| 编号 | 处置 |
|---|---|
| `home.archive.detail` | 归入目标编号清单 + 写明「首页整行点击已覆盖」 |
| `archive.review` | 从 §6 表挪进目标编号清单（`adr/0010` 的「只复盘」，本版未落地） |
| `review.exit` / `review.stats` / `review.csv` / `review.badge` | 从 §6 表挪进目标编号清单（同上，复盘屏本版不存在） |
| `train.field.<name>` | 从 §6 表挪进目标编号清单（参数卡一屏平铺，本版仍是 chip + 面板） |
| `train.chip.*` / `train.toggle.*` 括号里的 `cash` `span` `short` `hide` `random` | 不再用反引号写成「编号」，改成普通列举 |

改的文件：`docs/03-实现架构与接口契约.md`（§6 表 + 目标编号清单 + §6.1 登记补 `keep_lines`）、
`analysis/tests/test_shell_ids.py`（解析口径 + 反向用例）、`.scratch/small-run/issues/02-settings-与-shell_ids-收尾.md`、`analysis/reports/gate.json`。
产品代码（`juejinshu/ui/**`、`juejinshu/core/config.py`、`juejinshu/kernel/**`）未改。

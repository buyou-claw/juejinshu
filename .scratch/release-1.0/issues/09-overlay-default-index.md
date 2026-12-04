# 09: 大盘对照换深证成指

**What to build:** 打开「大盘对照」就真的能看到线——把默认指数从只有 705 根的上证换成 2000–2026 全覆盖的深证成指，并把口径写进 ADR。

**Blocked by:** 03

**Status:** resolved

- [x] 默认指数为深证成指；2020 年之后的窗口 `covered` 为真，`ratios` 与 `bars` 等长
- [x] 图例给出指数名与归一化读数；再点一次关掉，图上不残留对照线
- [x] 右键层仍是 8 项（不加选择器）；命令层仍保留按代码开启的能力
- [x] ADR-0025 落盘；契约文档的「默认指数」与体验文档里「上证无覆盖」的叙述同步改
- [x] 体验旅程的「300 根长训」不再依赖特定随机种子才画得出对照线
- [x] 归一化口径、10 自然日容差、快照不暴露点位与日期这三条保持不变（用例守住）

## 交付证据

**代码与文档**

- `juejinshu/ui/menu.js`：`OVERLAY_INDEX = "sz399001"`（默认指数唯一落点），注释指向 `adr/0025`。
- `juejinshu/kernel/providers/live.py`：只改注释——`OVERLAY_LABELS` 保留 `sh000001`（命令层按代码开），`OVERLAY_MAX_GAP_DAYS = 10` 与 `overlay_ratios()` 一个字节没动。
- `docs/adr/0025-大盘对照基准改深证成指.md`：换的理由（上证 705 根、止于 2019-11-29；深成指 6,330 根、2000-01-04…2026-02-27）、不联网补、口径不变、8 项右键层不加选择器。
- `docs/03` §5：`chart.overlay` 的 `index` 改成「指数代码（界面默认 `sz399001`，命令层按代码开任意指数）」。
- `docs/07` §3.1 / §10：删掉「上证无覆盖」叙述，改成「默认深成指、旅程断言真线」；`full_cycle` 步数 78 → 80、六条合计 241 → 243 步（点击仍是 430）。

**用例**

- 新增 `analysis/tests/test_overlay_default.py`（4 条，`fast` 车道）：
  - `menu.js` 的默认值是 `sz399001`、`OVERLAY_LABELS` 仍保留上证；
  - `sh600519` @ seed 42 的 **2024-01-23…2025-05-15** 窗口：`covered=true`、`ratios.length == bars.length`、起点 1.0、快照无 `date`/`close`；同一窗口里旧默认 `sh000001` 是 `covered=false` + 不画平线；
  - `OVERLAY_MAX_GAP_DAYS == 10`，第 10 天覆盖、第 11 天不画；
  - 命令层按代码开 `sh000001`（2018–2019 窗口）/ `sz399006`，关闭回 `null`，未知代码 `INDEX_MISSING`。
- `analysis/tests/test_menu_ui.py::test_overlay_draws_a_normalized_line_and_can_be_turned_off`：默认点击断言 `index == "sz399001"`、`covered is True`、`ratios` 与 `bars` 等长、图例含「深证成指」、`data-role="overlay"` 节点 1 个；关掉后 0 个。`sh000001` 的显式能力证明仍由 `test_menu_mark.py:220/261/279` 三条原样守住（未改）。

**门（本树，合并 `v1.0-integration` 后的 HEAD `328b6e0`）**

```
$env:JJS_PYTHON = E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe
python analysis\gate.py --lane docs      → verdict=green ok=1 exit=0 2.6 s（HEAD=328b6e0 dirty=0）
python analysis\gate.py --lane fast      → verdict=green ok=1 exit=0 1771 passed 0 failed 3 skipped 161.2 s
python analysis\gate.py --lane journey   → verdict=green ok=1 exit=0 6 passed 0 failed 51.1 s
```

`full_cycle`（300 根长训）现在 80 步全绿（22.5 s，337 次点击），大盘对照那一段的读数：

```
chart.overlay.index = 'sz399001'
chart.overlay.covered = True
图例 = '大盘对照 · 深证成指 1.0000 → 0.8462（-15.38%）'
svg.chart-svg [data-role="overlay"] 节点数：开 = 1 → 再点一次关 = 0
ratios.length === bars.length（同一步 expect_eval 读数为 'true'）
```

定向 UI 用例：`pytest analysis/tests/test_menu_ui.py -k overlay -q` → 1 passed（合并前后各跑一次都绿）。
右键层 8 项原样：`test_right_click_opens_eight_items...` 通过（19 项 DOM 顺序不变，原 8 项各自可开可关）。

**提交**

| sha | 内容 |
|---|---|
| `169fce7` | `09: 大盘对照默认换深证成指——menu.js 默认值 + ADR-0025 + 旅程/用例断言写实`（钩子 docs,fast 1722 绿） |
| `02cda55` | `09: 票据 resolved + 交付证据` |
| `328b6e0` | `merge: 09 集成分支进展并入`（合并门 docs,e2e,fast 过；撞进 04/05 的复权与判据改动，无冲突） |
| 本票文件 | 收票后补记 HEAD `328b6e0` 的复跑读数 |

**已知偏差**

1. `analysis/tests/test_menu_ui.py` 的另外 3 条（`annotation_from_the_menu...` / `wave_and_measure...` / `stop_line...`）在**集成分支 `00dcbbe` 上同样红**（本树复跑一次即复现；合并前整文件 7 passed / 3 failed）。原因是票 03 回填后 seed 20260101 抽到的票变了、画布最右几根的坐标↔下标/价格映射差一根/一点；与本票改动无关，留给集成/负责坐标的票处理。本票只改了 `test_overlay_...` 这一条。**合并后机器上同时有别的树在跑门时，整文件会因 CDP 超时多红几条（曾跑到 297 s / 8 failed）；单跑 `-k overlay` 仍是 1 passed** —— 这是环境红，不是产品红。
2. `analysis/ux/journeys/intraday.json` 第 41 步原来是 `chart.bars.length > 3000`（隐含「随机票至少有 188 天历史」）；回填后 seed 42 抽到 142 天历史的票，15 分档全量是 2,262 根 → lane 红。按 `adr/0020` 的真实不变量改成 `bars.length === zoom.total && zoom.total > 1000`，并把 `intraday` 跑绿（48 步）。这条属于「旅程断言写实」，与默认指数无关，记在此处以免集成时误判。

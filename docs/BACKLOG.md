# BACKLOG

跨批次还没做完的条目。一条一行：**做什么 · 为什么 · 代码落点**。做完就删这一行，
不要在这里写"将来也许"。

> 来源：`tablet-ux-2026-12-03` 批次的评审与收口（证据见 `.audit/tablet-ux-2026-12-03.tsv`）。

## 性能

- **分钟全量快照按视口裁剪**：5 分钟档整段 23,617 根时一帧快照 ≈2.3 MB，4 Hz 下
  ≈9 MB/s；`_bar_rows` 缓存只省了重建、没省序列化。做法：快照只发 `zoom.visible`
  那一段，另给 `chart.bars_from` 保持下标绝对值（`chart.js`、`draw.js`、`markers`
  都按绝对下标读）。落点：`juejinshu/kernel/providers/live.py` 的 `_chart_section`
  与 `juejinshu/kernel/api.py` 的 `slim`。

## 体验

- **`keep_lines` 在"结算后同内核直接复盘"时恒为显示**：只有 `archive.resume` 那条路
  会读开关（线已在内存 `last` 里）。要让复盘也吃这个开关，改 `_visible_rows`。
  落点：`juejinshu/kernel/providers/live.py::_visible_rows`。
- **拖动位移钳位在 `lo > hi` 时会整条跳一格**：任一顶点价格落在可见区间外时
  `Math.max(lo, Math.min(hi, d))` 恒等于 `lo`，手指没动线先跳。落点：
  `juejinshu/ui/draw.js` 的整条拖动钳位。
- **`minute_note` 两个原因同时成立只显示一句**（预算截尾 vs 数据起点晚）。
  落点：`juejinshu/kernel/providers/live.py::_minute_note`。

## 测试与文档

- **设置·数据的「资源库路径」在 APK 上印的是数据包路径**：真机上这一格显示
  `/data/user/0/com.juejinshu.shell/files/jjs-root/pack/device.jjspack · 0 B` —— 拿下包的路径当资源库路径，
  尺寸还读成 0（包在时也一样）。PC 上不出现。落点：`juejinshu/kernel/providers/settings.py` 的
  数据段（`resource_path` 那一格的数据源），2026-12-06 装数据时在 M367FC 上看到。
- **`test_canvas_dpr::test_shrinking_the_viewport_follows_the_same_rule_and_repaints_once` 约一半会红**：
  判据是 `LayoutCount` 增量 ≤3、测量窗 120 ms，失败档是增量 4。2026-12-05 收口实测：
  本批之后 4 绿 / 12 红、本批之前（`0f2d09e`）5 绿 / 6 红 —— **样本内差异不显著**（Fisher p≈0.13），
  而且 `juejinshu/**`、`analysis/cdp.py`、`analysis/uiapp.py`、`analysis/tests/conftest.py`、
  `pytest.ini` 在这一批里**零 diff**，测试自己也用写死的 `SEED = 20260101`：不是本批引入的，
  是这条判据在这台机器上本来就只有一半把握（1.0.0 收口那 5 跑 4 红里也有这一类）。
  要么把窗口放宽到能容纳一次额外的布局，要么改成「不增长」这种不数增量的判法。
  落点：`analysis/tests/test_canvas_dpr.py:353`。
- **合并门在「被合并分支已包含集成 tip」的 `--no-ff` 合并上判成「没有可判的改动」**：
  2026-12-05 合 `review/hardening-fixes` 时 `pre_merge.py` 输出「没有可判的改动（干净的 index），不跑门」，
  而那次合并实际带进 17 个文件。前七次合并没有这个现象。后果是**那一次合并没有任何门看过**。
  落点：`analysis/pre_merge.py::staged_files()`（`--cached` 在这种形状下读出空，随后退成
  `git diff --name-only HEAD`）。判据建议：合并门拿不到改动面时**不许静默放行**（退 2 并说清）。
- **`gate.py` 的步骤类型改成表驱动**：`plan()` / `_step_argv()` / `_run_step()` 三处各有一段
  `if step.kind == …` 级联（`doctor` / `docs` / `scan` / `smoke` / `pytest` / `accept` /
  `selfcheck` / `seeds` / `journey` / `tablet_journey`），**加一类步要改五处**（本批的 `seeds` /
  `smoke` / `scan` 三类各自撞过一次：漏一处就是 argv 与读数各说一套）。做法：一张
  `{kind: (argv 构造, 读数解析, 车道集合)}` 的表，加步只加一行；`test_gate_wiring.py` 按表遍历
  每类步断言形状。落点：`analysis/gate.py` 的 `plan()` / `_step_argv()` / `_run_step()`。
- **`parse_scan_findings()` 改成读扫描的 `--json` 报告**：它现在用正则吃
  `tools_scan_public.py` 的人读 stdout（`[类别] 文件:行 命中 ← 怎么处理`），而**同一批**的冒烟
  已经走 `--report` 拿结构化读数 —— 两条口径不一致，改一句人话文案就能让门读不到命中。
  做法：`scan` 步带 `--json --report cache/.gate/scan.json`，门读 JSON 的
  `errors[]`（path / line / kind / match）。落点：`analysis/gate.py::_run_step`、
  `analysis/tools_scan_public.py` 的 `--report`。
- **公开面扫描的整树 glob 豁免会把新命中默认吞掉**：`POLICY` 里 `.scratch/*`、`analysis/tests/*`、
  `android/*` 是按整棵树登记的，那三棵树里**新**出现的私人路径会默认为「已豁免」—— 读数只打
  「0 处未豁免」，看不出有几处是被吞掉的。做法二选一：收紧成逐条登记；或在读数里**恒定**打出
  「命中 / 已豁免 / 未豁免」三个分母（现在只有第一个与第三个，中间那个只在 `--show-exempt` 里）。
  落点：`analysis/tools_scan_public.py` 的 `POLICY` 与 `print_report()`。
- **提交钩子该跑哪几步（90 s 退档线的结构性治理）**：钩子现在跑 `--lane docs,fast`，实测
  改代码的提交 259.8 s、只改文档的提交 4.3 s（`retro-2026-12-05` 票 08 修掉
  `core.quotePath` 那个坑之后）。超线的是 `fast` 自己（2,073 条），不是票 04 加的扫描/冒烟
  （6.3 s）。真正的解法是**「改动面 → 用例」映射**：改了 `juejinshu/kernel/**` 就只跑
  `kernel` marker 那一层，改 UI 才跑 `ui`，`fast` 退成「合并门 / 收口」的事。
  为什么值得做：钩子的墙钟是人的判据，慢到 4 分钟就会把 `--no-verify` 养回来。
  落点：`analysis/gate.py` 的 `selection_from_changed()`（已有八条映射，扩展成 marker 级）
  与 `.githooks/pre-commit`。
- **`test_live_cache_switch` 是一条假绿**：`train.start` 自己会清缓存，把 `_pack()`
  的清缓存删掉用例照样绿。改成「同一局里预热 5m 缓存 → 换 `ctx.resource` → 读图断言」。
  落点：`analysis/tests/test_live_cache_switch.py`。
- **`archive.RESUME_KEYS` 没有消费方**：只有一条断言"drawings 在里面"，改实现也不会红。
  要么用它做读档键校验，要么连常量带断言一起删。落点：
  `juejinshu/domain/archive.py`、`analysis/tests/test_draw_persist.py`。
- **`docs/08-小规模双盲跑通-规格.md` 是上一批的历史规格**：仍写"分钟视图懒加载"
  "画线持久化下一轮"。历史文档不追改；要改需单独一批并说明理由。
- **`test_settle_ui::test_csv_button_exports_and_reports_the_path` 满载 flake**：
  满车道连发 `train.finish` 12 条全 `ok` 却没开出三选一；单跑 3.62 s 绿，基线同样红。
  不是本批引入，值得单独一张票找出等待条件。

## 平板设备环（2026-12-04 上平板时记的）

- **`settings.four` 在真机上红**：`settings.tab.training` 等 `aria-selected=true` 要 40 s 仍未到
  （PC 环绿）。设备环历史上一直是「38/39，`settings.four` 待收」，本批 37/39 里也有它。
  落点：`juejinshu/ui/screens.settings.js` 的 tab 切换；或先查设备环下切页签是否被慢帧吞掉。
- **`theme.persist` 偶发**：设备环报 `cache/theme.json` 没落盘（同一晚另一次跑是绿的，7.8 s）。
  先查写盘时机是不是写在了「切主题那一帧」之前。落点：`juejinshu/kernel/providers/settings.py`。

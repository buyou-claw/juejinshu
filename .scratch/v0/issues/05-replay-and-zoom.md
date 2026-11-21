# 05: 推进、播放与缩放

**What to build:** 一根一根往前走：N/空格下一根、A 播放/暂停、1/2/4 调速、滚轮或 ↑↓ 缩放、进度条随游标联动。

**Blocked by:** 04

**Status:** resolved

- [x] N/空格推进一根，图表多一根、进度数字 +1
- [x] 播放能暂停，速度 1×/2×/4× 实际生效
- [x] 缩放范围 30 根到全部已揭示根数，缩放不改游标、不改数据
- [x] 推进与缩放的单帧耗时 <100ms（300 根以内）
- [x] 已揭示部分与未来部分严格隔离，界面拿不到未来 K 线

## 交付证据

分支 `ticket/05-replay-zoom`（起点票 04 tip `74f837f`，收工前合入 `v0-integration`）。

### 1 推进（三条路径同一条命令）

`analysis/tests/test_replay_ui.py::test_button_n_and_space_each_advance_exactly_one_bar`：
按钮 / `N`（真 CDP 键）/ 空格（真 CDP 键）各推一根，`status.progress` 与 `chart.bars` 同步 +1，
SVG 里多画一根（`data-count` +1）。键盘走 `Input.dispatchKeyEvent`，不是 `element.click()`。

到期：`test_the_last_bar_stops_the_run_and_never_settles_itself` —— 走到终点后
`session.index == total-1`、`expired` 锁存、`phase` 仍是 `training`、`settlement == null`
（**界面不自动结算**）、徽标文案 `已到期 · 只可平仓`、`replay.next` / `replay.play` 置灰并写明原因；
再推 3 次 `chart.bars` 一根不涨（不越到未来）。

### 2 播放与速度（真窗口实测，每档两轮 × 3 s 取平均）

```
[replay] 1× 第 1 轮 3026 ms 推进 6 根 → 1.98 根/秒
[replay] 1× 第 2 轮 3031 ms 推进 6 根 → 1.98 根/秒
[replay] 2× 第 1 轮 3027 ms 推进 12 根 → 3.96 根/秒
[replay] 2× 第 2 轮 3035 ms 推进 12 根 → 3.95 根/秒
[replay] 4× 第 1 轮 3031 ms 推进 24 根 → 7.92 根/秒
[replay] 4× 第 2 轮 3038 ms 推进 24 根 → 7.90 根/秒
[replay] 2× / 1× = 2.00（平均 3.96 根/秒 vs 1.98）
[replay] 4× / 1× = 3.99（平均 7.91 根/秒 vs 1.98）
```

暂停后 1 s 内 0 增长（每条速度、每一轮都断言）。1× = 500 ms/根，节奏按**绝对时刻**排
（`loop.nextAt += period`，落后两拍以上才重新对齐），否则每次命令往返的几十毫秒会加到周期上，
把 4× 拉成 3×。播放/暂停是**用户意图**（`loop.want`），不拿快照反推：暂停要等在飞的那一发
落地再发 `replay.pause`（否则两条命令到达顺序不受控，会「暂停后又多一根」）。
播放按钮两态：`data-test="replay.play_label"` = `播放` / `暂停`，另带 `data-state` 与 `aria-pressed`。

### 3 缩放

- 边界：`test_zoom_floor_is_thirty_bars_and_the_pct_button_restores_all` —— 连点 40 次 `chart.zoom.in`
  后 `zoom.visible == 30`、标签 `{revealed/30}` 百分比、图上只画 30 根；点 `chart.zoom.pct`
  回到「全部已揭示 · 100%」。
- 公式：`test_zoom_changes_only_the_window_and_the_label` —— 标签 = `round(已揭示 / 可见 * 100)`，
  与内核返回的 `visible` 互相独立对账；缩放前后 `session.index` 与 `chart.bars.length` 不变。
- 键鼠：`test_wheel_and_arrow_keys_zoom_like_the_buttons` —— 真滚轮（`Input.dispatchMouseEvent`
  `mouseWheel`）与 `↑/↓` 都改可见根数。
- **裁剪只在一处**：内核 `chart.bars` 永远是全量已揭示，渲染层按 `chart.zoom.visible` 取尾部
  （`chart.js` 的 `opts.visible`），`chart.zoom.total == chart.bars.length` 有断言。

### 4 单帧耗时（真窗口 `performance.now()`，300 根）

```
[replay] 单帧重画 5.5 ms / 同一份数据再画 4.6 ms（300 根）；推进一帧（命令+应用+重画）41.3 ms
```

判据 < 100 ms：重画 5.5 ms、同一份数据再画 4.6 ms（`chart.js` 的 `paintKey` 缓存命中，
同一份 bars + 同一 visible 不重画）、推进一帧含 HTTP 往返 41.3 ms（三次实测 41.3 / 42.1 / 47.3 ms）。

### 5 未来隔离

`test_zoom_and_advance_never_reach_past_the_revealed_bars`：`chart.bars.length == zoom.total`、
`zoom.visible <= chart.bars.length`、全部 `t == ""`；横轴只有 `T-N`，有 `T-1` 无 `T-0`。
内核侧另有 `analysis/tests/test_replay_provider.py::test_chart_zoom_never_exposes_future_bars`。

### 6 给 08 / 13 的窗口接口

`JJS.chart.windowInfo()` → `{from, visible, total}`；`opts.visible` 是唯一裁剪点，
`opts.lines[].data` 给整段已揭示也行（按可见窗口取尾部对齐）。

### 门

```
python analysis\run_tests.py -q
478 passed, 1 skipped in 153.39s        # 合并 v0-integration 后（票 04 基线 355），连跑两次同样的尾行
```

`$env:YF_RESOURCE_LIB='E:\ai_project\trader-pratice\resource_lib'` 再跑一遍：本票 33 条全绿；
`test_settings_*` 3 条转红，但同样三条在**不含本票改动**的 `v0-integration`（`7402d5e`）上
以同一环境变量运行也红（子进程内核继承了该变量，`data.ready` 因此为真）——属票 12 的用例与环境变量
交互问题，见交付报告「偏离契约/契约洞」。

# 02: 容器与首页壳

**What to build:** 双击启动，看到「掘金鼠双盲测试」首页：品牌位、4 个统计占位、开始卡、存档占位；右上角能在日间/夜间之间切，切完重启仍是上次的选择。这一票不接真实数据，只证明"能启动、能换皮、能记住"。

**Blocked by:** None（可立即开始）

**Status:** resolved

- [x] 启动后 3 秒内出现首页，窗口最小 1280×800，居中显示
- [x] 日间/夜间切换即时生效，重启后保持上次选择
- [x] 调色面板能打开并改强调色，改完重启仍生效（8 色 + 圆角 + 字号）
- [x] 资源库不存在时不崩溃，首页显示"未就绪"占位（提示文案在下一票补）
- [x] 所有可点元素带固定控件编号（`train.start` / `theme.toggle` / `nav.settings` 等）
- [x] 状态快照与事件清单定稿并落仓库：`phase / session / chart / account / theme / capabilities` 与开局/推进/买卖/缩放/写理由/结束/切主题；后续票只使用、不改名（`adr/0006`）

## 交付证据

```
$ python analysis\run_tests.py
........................................................................ [ 31%]
........................................................................ [ 62%]
........................................................................ [ 93%]
...............                                                          [100%]
231 passed in 39.16s

$ python -m pytest analysis/tests/test_shell_ui.py -q
.................                                                        [100%]
17 passed in 14.63s
[shell] 首页可见 96 ms

$ python -m pytest analysis/tests/test_shell_ids.py -q      # 契约扫表（docs/03 §6 全表）
.......                                                                  [100%]

$ python -m pytest analysis/tests/test_shell_launcher.py -q  # 容器全链路（真起内核 + 收摊）
..........                                                               [100%]

$ python juejinshu\launcher.py --print-plan
内核可用：True
内核命令：C:\Python314\python.exe -m juejinshu serve --port 0
浏览器：C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe
窗口：1440x900 位置 (656, 126)
界面目录：...\juejinshu\ui
```

界面文件：`juejinshu/ui/{index.html,styles.css,app.js,chart.js,screens.live.js,
screens.settle.js,screens.settings.js,menu.js}`；容器：`juejinshu/launcher.py`。
截图证据在 `analysis/reports/t02-*.png`（已 gitignore）。

**留给后续票的两半**（本票只做界面层）：

1. `theme.toggle` / `theme.set` 的**内核**处理（`core/theme.py` 写盘）归 12 号票——
   现在调主题能立刻变、也能重载后保持（localStorage 兜底），但 `cache/theme.json` 不会被写；
   点切换时会出现一条 `命令 theme.toggle 尚未实现` 的提示，12 号票接上后自然消失。
2. `settings.field.*` 的可编辑交互与 `settings.update` 同样归 12 号票，本票只落 DOM 与置灰原因。

## 交付证据（2026-11-21）

- 分支 `ticket/02-container-home` → 集成分支 `0e0c28c`
- `python analysis\run_tests.py` → 231 passed（其中票 02 自己的 34 项：契约扫表 7 + 界面门 17 + 容器门 10）
- 界面 `juejinshu/ui/{index.html,styles.css,app.js,chart.js,screens.*.js,menu.js}`；PC 容器 `juejinshu/launcher.py`
- 136 个 `data-id`、39 个 `data-test`；首页可见 90 ms（判据 3000 ms；实现者自测 96 ms）
- 票面第 3 条（调色面板改强调色重启仍生效）：**界面层已生效（localStorage）+ 内核落盘归票 12**

### 合并复核（集成分支侧补的三处，都是门的脆点，不是产品行为）

1. `analysis/tests/test_shell_ids.py`：扫表原先扫 §6 整段正文，`db4b520` 在表后补了
   `settings.field` 15 个定稿名与 12 组快捷键说明，扫表把**字段名**当成控件编号 →
   改成只认 §6 的**表格行**（编号清单是表，表后散段是解释）。
2. `analysis/tests/test_shell_ui.py::test_stats_show_placeholder_when_snapshot_has_no_home`：
   四个统计位分四次读，界面每 1 s 轮询 `/api/snapshot` 会重绘，第 4 个读数已经读到内核真值 →
   改成同一句 JS 里取完四个（原子），末尾再从内核快照同步一次。
3. `analysis/tests/test_shell_launcher.py::test_no_browser_flag_serves_the_ui`：
   只 `terminate()` launcher；内核是它的子进程，于是每轮全量测试漏一个
   `python -m juejinshu serve --port 0` 孤儿（实测攒了 8 个）→ 改成 `taskkill /T /F` 收进程树。

容器冒烟（合并后真跑一次）：

```
$ python juejinshu\launcher.py --no-browser
内核就绪：http://127.0.0.1:8532/（进程 176344）

$ GET /             → 29271 字节，data-id="train.start" 命中，<title>掘金鼠双盲测试
$ GET /api/snapshot → home.stats={"sessions":0,"win_rate":0.0,"cum_return":0.0,"max_drawdown":0.0}
收摊：端口 8532 已关，无残留内核进程
```


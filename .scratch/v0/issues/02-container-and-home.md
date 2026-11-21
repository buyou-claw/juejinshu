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

# AGENTS.md

> 跨仓库起点：`E:\ai_project\home\AGENTS.md`（其它仓库路径、门禁清单、skill 落位规则都在那）。本文件只写本仓库的规矩。
>
> 产品名已定：**掘金鼠双盲测试**；仓库目录 `E:\ai_project\juejinshu`（原名 `trader-practice-v2`）。
> 更名时旧目录被一个图片查看器占着，可能残留 `E:\ai_project\trader-practice-v2` 空壳，内容以 `juejinshu` 为准。
> 文档一律用相对路径。

## 开工先读（按序）

1. `README.md` — 现状：需求与界面已对齐，代码未开始。
2. `docs/00-需求基线.md` — 做什么、不做什么、每条定义的出处、什么算「做完」。
3. `docs/01-功能对照表.md` — v1 的每个功能在 v2 的落位。**这是唯一清单**。
4. `docs/02-界面规格.md` — 四屏字段、尺寸、状态、日间/夜间 token、交互。
5. `GLOSSARY.md` — 术语。写文档或代码时用表里的词。
6. `docs/05-测试框架.md` — 车道、入口、判决口径、失败诊断包。改 `analysis/**`、动断言、加测试文件前必读。

## 硬规矩

| # | 规矩 | 违反时长什么样 |
|---|---|---|
| 1 | **文档先于代码**：要写一个功能，先在 `docs/01` 找到它的落位；找不到就先改文档 | 代码里出现 01 表没有的入口 |
| 2 | `docs/01` 是功能唯一清单：新增功能先加行，删除功能先删行并写理由 | 表与实现各说一套 |
| 3 | **口径照 v1**：交易、费用、T+1、跨度、存档字段、CSV 列一律不改；要改先写 ADR | 存档或 CSV 字段变了却没有 ADR |
| 4 | **不发明数据**：统计项、指标、文案里的数字都要有来源（v1 口径或实测） | 界面出现「连胜」这类没有来源的指标 |
| 5 | **双主题只换 token**：布局、字号、间距只有一份，日间/夜间只差颜色 | 出现两套布局代码或两套字号 |
| 6 | **买卖点理由 = 交易理由**：图上气泡、CSV、存档共用同一字段 | 出现第二份备注数据 |
| 7 | 跑过的才算数：`accept_v0` 没建之前，任何「做完了」都不成立 | 汇报有结论、仓库里没有门 |
| 8 | **阶段按 P1–P4 推进**：**P1**（尺寸基线 / DPR 上限 2 / 静止帧不重绘 / 快照体积）已交付；**P2**（触摸手势 + 工具轨 + 连续线段）已交付；**P3** 拆两半 —— **P3a** 调试壳已交付、**P3b** 内嵌 CPython 待做；**P4** = 数据包 + `accept_tablet` 真机门。P1 里不写触摸/容器/数据包的实现（`adr/0016`、`docs/02` §12）。**1.0.0 起 PC 与 APK 两端同发**，取代 `adr/0006` 的 PC-only（`adr/0024`；旧规矩「本期只写 PC / APK 一律不写」作废） | 在 P1 范围内出现平板专用实现或两套布局；或把 P3b/P4 的东西当成已做完（**壳绿 ≠ P3 完成**）；或把 APK 当成「不是本期交付」（1.0.0 起两端同发，`adr/0024`） |
| 9 | **两端契约先定稿再改**：状态快照、事件、`DataPack`、存档包、token、控件编号只增不改；改要写 ADR | 平板阶段需要改契约才能接上 |
| 10 | 不自动提交、不自动 push | `git log` 出现未经确认的提交 |

## 门

> 表里带日期 / 「实测 N 步」的读数是**那一天那一跑**的读数，不是现状；最新的看 `analysis/reports/`
> 与 `.audit/<批次>.tsv`。规则（怎么跑、红了修哪儿）不随读数过期。

| 命令 | 干什么 | 多久 |
|---|---|---|
| `python analysis\accept_v0.py` | **验收门**：39 步真点击走完一局，退出码即结论（`0` 全绿 / `1` 产品红 / `2` 环境失败：浏览器掉线或被慢机饿死） | 1–2 分钟 |
| `python analysis\accept_v0.py --selfcheck` | 证明门有牙齿：跑到 `chart.daily` 故意改坏一条断言，必须变红 | **4–5 秒**（`only_until` 只跑到第 6 步；`--lane teeth` 就是它） |
| `python analysis\gate.py --lane <车道>` | **唯一入口**：`docs` / `fast` / `pytest` / `ui` / `e2e` / `teeth` / `journey` / `full` / `soak` / `doctor`，选 → 跑 → 判 → 写 `analysis/reports/gate.json`，退出码 0/1/2 与门同口径；`--changed` 按 `docs/05` §7 自动选；`--k` 透传 `pytest -k`（造一次失败几秒；`--lane pytest --k` 只给 `not heavy` 那一步，见 `adr/0019`）；**默认迭代门是 `--lane fast`**（**1623 条**，2026-12-01 收口实跑：1623 passed / 0 failed / 1 skipped，100 s；`tablet-p3b` 把数据包的五码坏包、f32 投影等价、打包器 19 条与空态两条纯函数判据都放进了这条车道）；`ui` 车道含**平板契约** 12 条 + P2 触摸层 24 条（手势 6 / 画线 12 / 命中清账 6；`docs/05` §12–13） | docs 1.6 s / fast 60–100 s / ui 202 条 360 s（负载下）/ e2e 75–90 s |
| `python analysis\gate.py --lane pytest` | **只问「全量用例绿不绿」**（票 05）：跑全量 `analysis/tests` —— 一条不落（`-m "not heavy"` + `-m heavy` 两步合起来 = 全量，含 `slow`），不跑 `docs` / `e2e` / `journey` / `tablet780`；退出码与门同口径。`full` 的 pytest 那一段就是同一对步，两条合起来条数相等；`--timeout` 兜底在这条车道上放宽到 1800 s（600 s 会误杀 10 分钟的全量） | **10–12 min**（2026-12-01 实测：**517.6 s**，1666 passed + 2 skipped；R1 又加了 13 条判据用例，`full` 那一段同量级） |
| `python analysis\gate.py --lane doctor` | **环境体检五条**（票 02）：解释器版本 = `.python-version`、依赖写进了 `pyproject.toml`（pytest / websockets / **numpy**）、这个解释器真能 import 它们、`core.hooksPath` 指向**本仓库**的 `.githooks`（绝对路径相等：指到别的仓库也算红）、资源库四跳能找到；全过退 0，否则退 2 并**逐条**说缺什么（怎么补写在同一行里）。只在显式写 `--lane doctor` 时跑，别的车道一条都不带它 | **0.2 s**（2026-11-30 实测，五条全绿） |
| `python analysis\gate.py --lane teeth` | **证明门有牙齿**：`accept_v0 --selfcheck` —— 跑到 `chart.daily` 改坏一条断言，门必须红；把 selfcheck 的改坏动作弄失效则必须退 1（双向都实测过）；另跑 `-m "gate and not slow"` 那 **302** 条轻用例 | **17.7 s**（2026-12-01 收口实测：selfcheck 5.1 + 12.6 s pytest，302 passed） |
| `python analysis\gate.py --lane journey` | **体验旅程**：6 条真人路径（首跑闭环 / 缺库降级 / 换主题+键盘 / **300 根长训**：8 周期 + 指标 + 画图 + 大盘对照 / 画线八项 / 日内 15 分）+ 体验探针；判红只看 `high`，`medium` 记账不翻红；口径见 `docs/07`。**第七条 `drawings_touch`（P2 触摸画线）带 `requires_touch`，这一环会跳过它并打印一行提示** —— 跑它的是下面那行的 `tablet_journey.py`（工具轨在 PC 上不渲染）。P2-10 起这一步后面还跟一步**平板 780 档**（`tablet_journey --only drawings_touch --viewport 1363x780`，36 步 / ≈5 s）：909 有 16px 余量、挡住不矮视口的事故 | **54–57 s + ≈5 s**（243 步 / 409 次点击，2026-11-28 连跑七次都 `high 0`；`full_cycle` 一条 35–37 s） |
| `python analysis\gate.py --lane soak --repeat 3 --seed 42` | **稳定性**：同一 seed 连跑三次 `ui` 车道，比 passed/failed/skipped 与失败集合是否逐条相同 | 3 × 170–203 s |
| `python analysis\tablet_lab.py` | **平板真机环**（改了 `juejinshu/ui/**` 且平板在手边就跑）：ADB 拉平板 Edge + `cdp.CDP.attach`，在真机上量同一份平板契约（4 个真机视口 + 旋转 + 触摸点三下），并与 `analysis/reports/tablet-sim.json` 逐项对照；退出码 0 绿 / 1 产品红 / 2 环境不合格（没 adb、没设备、还在分屏、DPR 不是 2.5）；**平板锁屏也是 2**（`--serial` 指到锁屏机器时 `[环境] 30s 内平板上没出现 http://127.0.0.1:PORT/`）。「连点三次下一根」三次之间留 **350 ms**（背靠背会让 Edge 地址栏收起、视觉视口位移 129 px），判据读 **`session.index` 差值 = 3**。`--apk` 把同一个环放进**调试壳**（`android/`）；`--window`（六条窗口语义）与 `--container`（四条容器复核）**只在 `--apk` 下成立**，各自另落 `tablet-device-window.json` / `tablet-device-container.json`。**这一族不是门**：只在平板在手边时跑，不进任何车道（门仍以 sim 为主；陷阱 T8–T11） | Edge 环 **16 s**（2026-11-28 实测；`--no-rotate` 更快）；壳里：装 APK 四步见 `docs/05` §12.7（装完 **30 s** 内可判启动）、量（几何 + `--window`）**82.1 s**、复核（几何 + `--container`）**30.9 s**（2026-11-29 实测） |
| `python analysis\tablet_lab.py --apk --embedded` | **平板环 · 嵌入形态**（P3b 票 07）：壳自己起 CPython，启动命令 **不带 `-e url`**、不做 `adb reverse`、不要资源库 —— 同一份平板契约，报告落 `analysis/reports/tablet-device-embedded.json`。`--timing` 追加两条计时（冷启动 = 点图标 → 首页可点；开局 = 点开始训练 → 第一根 K 线；各三遍取中位，落 `embedded-timing.json`）；完整一局是 `python analysis\tablet_journey.py --mode device --apk --embedded`（同一条 `journey.run_step`）；39 步在 APK 内是 `python analysis\accept_v0.py --device`（`DeviceApp` 同接口适配器，断言一条不改，报告落 `accept_v0-embedded.json`）。`analysis\embedded_evidence.py --counter-proof/--airplane` 做「移走包 → 05 空态」与「飞行模式一局」。**这一族不是门**（证据环，平板在手边才跑） | **已跑（M367FC，2026-11-30）**：几何环 14.5 s 绿（1363×909 / DPR 2.5，与 sim 最大差 **0.00 px**）；冷启动 **953 ms**、开局 **485 ms**（三遍中位）；反证绿；`accept_v0 --device` **38/39**（`settings.four` 待收）；`first_run` 58/58·14.4 s 与 `drawings_touch` 36/36·11.6 s 各跑绿过一次，但入库报告是后来一次 CDP 点击超时的环境失败（长跑后屏幕又睡，见 `docs/05` §12.8），**按未验记**；飞行模式同样按未验记。判据与前置见 `docs/05` §12.8 |
| `python analysis\tablet_journey.py` | **平板环 · 完整一局**（体验环）：把 `analysis/ux/journeys` 的真人路径放到平板条件下真跑 —— `--mode sim`（默认，PC 钉 1363×909 + DPR 2.5）跑 `full_cycle`+`first_run`+`drawings_touch`（推 300 根 / 8 周期 / 指标 / 画图 / 大盘 / 下单 / 结算 / 存档 + P2 的工具轨/准星/连续线段/选中/兜底，**172 步 / 372 次点击**（36 + 58 + 78 步；2026-11-29 实测 4.9 + 6.5 + 40.1 s），`--mode device` 在真平板上用**触摸**跑同样三条（`right_click_menu` 自动改长按，不再 `blocked`）。`--only` 支持逗号列表，`--viewport WxH` 换档（`1363x780` 是真机标签态那一档，见 `docs/05` §14）。判据与 `journey.py` 同一套断言 + 检查点几何；口径与四个真机坑见 `docs/05` §13。`--apk` 把 `--mode device` 放进调试壳（`--only drawings,first_run`：**36/36 · 21.8 s** + **58/58 · 11.5 s**，2026-11-29 实测），同样**不是门** | sim 50 s / 真机 12–40 s |
| `python tools\probe_device.py --snapshot` | **设备探针 · 问设备一个问题**（`retro-2026-11-30` 票 07）：`--js "<表达式>"` / `--snapshot`（快照的二十来个关键路径 + DOM 的 `data-screen`）/ `--click <data-id>`（顺手报 `aria-selected`）/ `--wait "<谓词>"`（轮询到 JS 为真），四个入口**按命令行顺序**串联；缺省起平板上的**内嵌壳**（`analysis/device_app` 的 `DeviceApp`，壳自己起内核、不要资源库，**且不清设备**：`DeviceApp` 构造时恒传 `keep=True`，票 06 的「干净一跑」是三条环的语义，探针只读），跑完收摊（关壳 + 拆 `adb forward` + `am force-stop`），`--keep` 保留镜像与截图并打印路径；`--edge` 换成平板 Edge + PC 内核（那一路要 `YF_RESOURCE_LIB`）。退出码 `0` 答上了 / `1` 这一次没答上（`--wait` 超时、`--click` 点不到）/ `2` 环境不合格（没 adb、连着多台又没 `--serial`、壳起不来、链路断、`--edge` 缺库）。**不是门**：一条判据都不判，只把当时的读数打出来；要判红绿用上面那三条环 | 起壳 + 接管 2–4 s（`boot_ms≈52`），**整趟 20–40 s**（壳内 CPython 解包 + 起 WebView + 收摊）；一次问答本身 `--wait` 几秒即回 |
| `python analysis\check_docs.py` | **文档与代码对齐**（**410 条**，2026-12-01 收口实测；更早的 328/365/366/370/389/391/400 都旧）：命令/控件编号/覆盖键/存档 8 键/CSV 15 列/11 列 + 车道声明（第 7 条）+ 调真门的用例必须带 `slow`（第 11 条）+ 批次票据成对（第 13 条）+ 读数表点名的报告必须在**且已入库**（第 14 条），对不上就红并指出改哪个文件 | 1–2 秒 |
| `python analysis\run_tests.py` | 全量用例（`--fast` 已删：旧按钮已无入口，撞上来会指回 `gate.py --lane fast`） | 5–7 分钟 |
| `python tools\exp.py --check --all` | **体验自检**（不是验收门）：7 个场景各起一次内核 → `/api/snapshot` → 需要开局的再发 `train.start`，退出码 0/1/2；不开窗口 | **4 秒**（实测 4.1–4.3 s，7/7） |
| `start.cmd` / `python tools\exp.py <场景>` | **体验启动**：定位资源库（含 v1 主 clone 那一跳）+ 场景预设 + 开 Edge 应用窗；场景与排障见 `docs/06` | 起窗即用 |

**表里的数字只在收口提交里更新一次**：`fast` **1623** 条 / `ui` 202 条 / `check_docs` **410** 条 /
`teeth` **302** 条 / `drawings_touch` 36 步都是 **2026-12-01 收口那一跑**在集成分支上的读数
（`full` 两步合起来 **1873** 条＝1873 passed + 2 skipped，697.1 s）—— 平时跑门**不改文档**
（每加一条用例都要改三处，改本身就成了新的不一致源）；要判「文档旧了还是门漏了」，看这一次
实跑的尾行，别看表。**判据本身**改过的地方（两条新车道、`heavy` 拆分、钩子解释器、生成物恢复、
第 13/14 条）记在 `adr/0019` 里。

提交时 `.githooks/pre-commit` 跑 `analysis\gate.py --lane docs,fast`（docs 约 2 s + fast 约 60 s，
合计 55–90 s）；装钩子：`git config core.hooksPath .githooks`（本机已装；新 clone / 新工作树漏了
这一条 `--lane doctor` 会报）。钩子墙钟超过 90 s 就退回
`docs` 一级 —— 慢钩子的下场是 `--no-verify` 常态化，比没有钩子更糟。
**钩子里的解释器由 `.githooks/_python.sh` 解析**（票 02）：`$JJS_PYTHON` → 树内
`.venv\Scripts\python.exe` → 树内 `.venv/bin/python`；三跳都不通就打印怎么装（`uv sync`）并
**退出 2**，绝不退回 PATH 上的 `python`（本机是 3.14，仓库 pin 3.12 —— 用错了只会红得莫名其妙）。
`commit-msg` 自己也过这个解析器（它不跑 python，但三条钩子的失败口径必须一致）。
`commit-msg` 校验提交前缀（见 `docs/agents/issue-tracker.md`）。
`git merge` 造合并提交前跑 `.githooks/pre-merge-commit` → `python analysis\pre_merge.py`：按改动面
选车道（改了 `juejinshu/ui/**` 就补 `--lane e2e`，因为 `fast` 是 `-m "not ui and not slow"`，
39 步验收不在里面）。快进合并不造提交，不经过它。

评审（`code-review` 的 Standards 轴）的 brief **必须**含 `docs/agents/review-checklist.md` 这个路径：
那七条是只有人能判的（判据必须能红、证据不许说过头、数字要带分母……），机械可判的都已进钩子或门。
Standards 轴逐条对照之后，回报里要列出「查了哪几条、结论是什么」—— 没读这一页的评审不算评审
（`tablet-p3b` 的 §6 就是这么漏的）。

车道、入口、判决口径与失败诊断包见 `docs/05-测试框架.md`（第 1 步 marker 化已落：76 个文件声明层、
车道守卫、`check_docs` 第 7 条与第 11 条；`run_tests.py --fast` 已删，选车道只有 `gate.py` 一份真值）。

判据口径见 `docs/00` §6；门的步骤键与 `docs/01` 每一行的对应见 `docs/03` §14（两边必须逐个相等，
`check_docs.py` 会拦）。

## 陷阱

### T1 控制台是 GBK

本机 `python` 的 stdio 默认 cp936，脚本打印中文或 `✓/✗` 会崩在打印阶段，看起来像业务失败。
门一律在模块顶部 `sys.stdout.reconfigure(encoding="utf-8")`。
用 `pwsh` 调 native 命令（`git` / `python`）时先 `[Console]::OutputEncoding=[Text.Encoding]::UTF8`，
否则中文按 GBK 解成乱码、看起来像文件坏了（2026-11-28 读 `AGENTS.md` 就这么读错过一次）。

### T2 资源库在仓库外

`resource_lib/` 7.0 GB 只在 v1 主 clone 里。解析顺序 `$env:YF_RESOURCE_LIB` → `<data_root>\resource_lib` →
`<本仓库>\resource_lib`；只有环境变量这一跳对门禁和被测窗口同时生效。
**产品的四跳里没有 v1 主 clone**，所以 `python -m juejinshu` 直接跑的首屏是「找不到行情资源库」。
要做体验验证用 `python tools\exp.py <场景>`（第五跳自动找 `E:\ai_project\trader-pratice\resource_lib`，
`--lib` 可指别处），说明见 `docs/06`。

### T3 不要从 v1 的未合并 worktree 抄代码

v1 的 `w13` 有未合并的 I-01，`w12` 被 reset。要参考就取已提交的 `f4fe513`。

### T4 `cache/` 是运行期状态

主题、调参、存档都在 `cache/`，不入库；主题 schema 见 `docs/02` §7。

### T5 界面 4 Hz 轮询：变帧才重绘 —— 读数要原子、动作要能重试

页面每 250 ms 取一次快照（播放时 100 ms）；**快照文本与上一帧相同就只换内部状态、
一个 `render*` 都不调**（票 04，`tablet-p1`：静止帧在 2.5 倍 DPR 的屏上是纯发热）。
轮询频率没变，变的是「有没有东西要画」。所以：

- **一次 `eval_js` 拿全**要判断的值；分两次读，中间那次重绘会把状态换掉（踩过很多次）；
- 点完不生效先看是不是「坐标读到时和按下时不一样」——`analysis/cdp.py` 的 `click` 已经会按住重绘并重试；
- 等待一律 `wait_until(..., timeout=N)`，`sleep` 只用来给动画让路；
- **短路只跳 `render*`，不许吞路由**：`state.pinned` 松开之后即使快照文本没变，也要按
  `phase` 把屏摆回相位屏（2026-11-28 真门 22 步红就是这么来的）。

### T6 Windows 上写盘会被别人开着

`os.replace` 撞上「目标文件正被读」会给 `WinError 5 拒绝访问`（杀软、索引器、门的读文件都会）。
`core/store.write_json_atomic` 已经带忙等重试；自己新写落盘路径时照它的做法，别把一次共享冲突当成永久失败。

### T7 两个容器抢一个 Edge profile 会把窗口顶掉

`--app=` 启动的进程如果撞上同 `--user-data-dir` 的已有实例，会把 URL 递过去后自己秒退；
外层看到「窗口马上关了」，就会把内核收掉，剩下一个白屏窗口。产品容器用
`<JJS_ROOT>\container\edge-profile`，体验启动器特意用 `edge-profile-exp` —— 两个可以同时开，
新写容器时别复用别人的 profile。

### T8 装 APK 要亮屏（灭屏 / 锁屏时安装会被判「用户取消」）

`adb install` 在屏幕灭着或锁着时会被系统当成「用户取消」：装不上，也不给你原因。装之前先唤醒
（`adb shell input keyevent KEYCODE_WAKEUP`）并解锁，装完再起环；壳自己的错误页与 `pidof` 读数
都看不出这一层 —— 它们只会说「APK 没装」。

### T9 WebView 的调试通道比浏览器慢一个量级

同一张 3408×2190 的截图在 WebView 的 socket 上要走几 MB base64：**30 s 会超时**；带截图跑
`drawings` 一趟 **101 s**（Edge 真机 15 s、sim 6 s）。所以壳上是**证据**不是门 —— 门仍以 sim 为主，
截图只留证、失败不判红（`journey.run_step` 的 `shot`），`--lane journey` 也不跑壳。

### T10 锁屏时 WebView 不 ack 触摸

壳的 Activity 起得来、页面也加载、探针照样读得到，但平板在锁屏上时 `Input.dispatchTouchEvent`
一次都不 ack（第一下 tap 就是 30 s 超时，表象与「headless Edge 掉线」一模一样）。`tablet_lab --apk`
把这条报成退出 2 + 「先用指纹/密码解锁」；`report.device.keyguard` 留读数。

### T11 `--window` 与 `--container` 同跑会让 adb 整条卡死

窗口环密集 `uiautomator dump`（这台机器每次都打 `[writeDump] write ERROR: Broken pipe`）是诱因：
`window.error-page` 绿之后 `adb reverse --remove` 先超时，接着 `dumpsys window` 30 s 不回，整跑落到
退出 2（环境不合格）。分开跑各一条命令就都绿 —— 别为了省一次起窗把两个开关并起来。

### T12 PowerShell 的 `>` / `Out-File` 默认不是 UTF-8

`git diff -- x.py > .tmp_x\x.patch` 在 PowerShell 5.1 上写出的是 **UTF-16**：每行 CRLF，文件头
`FF FE`（本机实测 7,806 B 的补丁开头是 `ff fe 64 00`）。`git apply` 读它只回一句
`error: No valid patches in input` —— 不说编码。更坏的是它看起来「导出成功」：等要贴回时才发现，
而那时 `git checkout --` 已经把未提交的改动撤掉了（这一批三处改动只能凭上下文重贴）。

- 导出补丁**只有这两条合规写法**：`git diff --output=<f>`（git 自己写，UTF-8/LF）、
  `Out-File -Encoding utf8`（PS 5.1 会带 BOM，`git apply` 不剥 BOM；本工具的 `apply` 会剥）。
  裸 `>` 不在其中。
- **撤改动只用补丁往返**：导出 → `git checkout -- <补丁点名的文件>` → 跑红 → `git apply` 贴回。
  没有补丁就不要 `git checkout --`，那不是「撤」是「删」。
- 一条命令做完：`python tools\patch_roundtrip.py export --out <f> [--path <文件> ...]` /
  `python tools\patch_roundtrip.py apply <f>`。`apply` 在 `git apply` **之前**挡掉 UTF-16 / 非 UTF-8
  （退 2 并给两条修法），`--check-only` 只验不打；退出码 `0` 成 / `1` 没有改动可导出或补丁打不上 /
  `2` 环境或用法（不是仓库、补丁编码不能用）。

## Agent skills

### Issue tracker

票据是本仓库自己的 markdown 文件，放在 `.scratch/<feature>/issues/`；不使用 GitHub Issues。See `docs/agents/issue-tracker.md`.

### Triage labels

五个角色沿用默认标签串（`needs-triage` / `needs-info` / `ready-for-agent` / `ready-for-human` / `wontfix`）。See `docs/agents/triage-labels.md`.

### Domain docs

单上下文：根 `GLOSSARY.md` + `docs/adr/`。See `docs/agents/domain.md`.

### 验证技能（怎么把一局打完、证据放哪）

`verify-juejinshu`：驱动真实界面（PC 浏览器 + Android 平板）并出证据，冷启动先读它。
真身在 `.agents/skills/verify-juejinshu/SKILL.md`，功能地图在同目录 `features/`（首跑闭环 / 完整一局 / 画线 / 平板真机）。
本仓库的 harness 只认 `.agents/skills/` 这个根（`.cursor/skills`、`.claude/skills`、仓库内 `skills/` 都不加载）；
要在别的仓库里 `/` 出来，junction 到 `~\.agents\skills\verify-juejinshu`。

### 多棵树并行

一批票几个 agent 同时动手时（worktree/分支/生成物 `merge=ours`/`--no-verify` 的时点/清残留/收票），See `docs/agents/worktree-protocol.md`.






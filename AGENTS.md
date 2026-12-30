# AGENTS.md

> 跨仓库起点：`home` 仓库的 `AGENTS.md`（跨仓库路径、门禁清单、skill 落位规则都在那）。本文件只写本仓库的规矩。
> 产品名：**掘金鼠双盲测试**；仓库目录名 `juejinshu`（原名 `trader-practice-v2`；更名时旧目录被一个图片查看器
> 占着，可能残留一个同名空壳，内容以 `juejinshu` 为准）。文档一律用相对路径。
>
> **这一页只放「不变量 + 指针」**：一行如果过两个月会变成错的（条数、耗时、日期、阶段的交付状态），它就是
> 读数、不是规矩 —— 读数的家在 `docs/05-测试框架.md` §2（车道）与 `analysis/reports/`（报告），这一页不复述。

## 开工先读（按序）

1. `README.md` — 这个产品是什么、怎么跑起来、文档地图。
2. `docs/00-需求基线.md` — 做什么、不做什么、每条定义的出处、什么算「做完」。
3. `docs/01-功能对照表.md` — v1 的每个功能在 v2 的落位。**这是唯一清单**。
4. `docs/02-界面规格.md` — 四屏字段、尺寸、状态、日间/夜间 token、交互。
5. `GLOSSARY.md` — 术语。写文档或代码时用表里的词。
6. `docs/05-测试框架.md` — 车道、入口、判决口径、失败诊断包。改 `analysis/**`、动断言、加测试文件前必读。

## 我要跑门

只想知道「跑什么」的话这一节够用；**每条车道跑什么、判什么、红了先看哪里、今天什么读数，全在
`docs/05-测试框架.md` §2（车道表）与 §3（入口与选项）** —— 这一页不复述。

| 我在干什么 | 跑 |
|---|---|
| 只改了文档 / 票据 | `python analysis\check_docs.py`（文档门本体），或 `python analysis\gate.py --lane docs`（文档门 + 公开面扫描） |
| 改了代码，问这一批还绿吗 | `python analysis\gate.py --lane fast`（默认迭代门） |
| 只想知道全量用例绿不绿 | `python analysis\gate.py --lane pytest` |
| 动过门 / 断言 / 覆盖键 | `python analysis\gate.py --lane teeth`（故意改坏一条断言，门必须红） |
| 改过 `juejinshu/ui/**` | `python analysis\gate.py --lane ui`、`python analysis\gate.py --lane ux`（15 维定量与业务语义体验审计 + 基线棘轮 + 16 路真 DOM 金丝雀）；平板在手边再跑 `python analysis\tablet_lab.py` |
| 改过并发锁 / 主题持久化 / 导航状态机 | `python analysis\gate.py --lane formal`（TLA+/BFS 穷举状态模型 + 6 项注错必红核验） |
| 新树第一天 / 门红得莫名其妙 | `python analysis\gate.py --lane doctor`（环境体检，逐条说缺什么） |
| 收工、合进集成分支前 | `python analysis\gate.py --lane full` |

**唯一入口是 `analysis/gate.py`**，`--lane` 接车道名（`docs` / `fast` / `pytest` / `ui` / `ux` / `formal` / `e2e` /
`teeth` / `journey` / `full` / `soak` / `seeds` / `doctor`，可逗号并列；**全表与逐条读数在
`docs/05` §2**，这一页不数条数 —— 数会烂）—— 选 → 跑 → 判 → 写 `analysis/reports/gate.json`；
退出码与门同口径：`0` 绿 / `1` 产品红 / `2` 环境（或库在施工，见下）。

**判绿只有两条口径**（`docs/05` §1）：**报告即结论** —— `gate.json` 带 `git.head` / `head_after` /
`stale`，两次 HEAD 不同那份不算结论；**没跑过 = 未验证**，汇报里不许出现「应该没问题」「基本完成」
（与硬规矩 7 同源）。

**覆盖键**：`docs/03` §14 的步骤键与 `docs/01` 每一行必须逐个相等（`check_docs` 会拦）；每条判据的
口径出处见 `docs/00` §6。

**退 `2` 有两义，读法不同**：① **环境不合格** —— 重跑，或先 `--lane doctor` 让它逐条说缺什么；
② **资源库在施工** —— `analysis/build_marker.py` 的标记说另一棵树正在回填 / 清洗 / 重建 `resource_lib`，
这一趟一条用例都没跑、也不该跑：别读它的红、别改代码等它（`python analysis\build_marker.py` 逐份列出
工具 / pid / 存活 / 心跳 / 命令，过期标记打印原因并忽略；`--lane doctor` 不受这条挡）。

**seed 是钉住的**：`--seed` > `$JJS_SEED` > `accept_v0.DEFAULT_SEED`，报告里记的是真正用的那个、红了按它复现；
多局覆盖交给 `--lane seeds`（几只固定 seed、只走内核、不重跑取绿），口径在 `docs/05` §3.1。

**红了先查已知抖动项**：排障前先看 `docs/BACKLOG.md`「测试与文档」节，避免把已登记抖动当成新回归反复重跑。

### 钩子

装法 `git config core.hooksPath .githooks`；新 clone / 新工作树漏了这一条，`--lane doctor` 会报。

- `pre-commit`：只动了文档 / 票据 / 术语就跑 `--lane docs`，暂存区里还有别的路径才加跑 `--lane fast`。
- `pre-merge-commit` → `analysis\pre_merge.py`：按改动面选车道（改了 `juejinshu/ui/**` 补 `--lane e2e`，
  因为 `fast` 是 `-m "not ui and not slow"`、整局验收（`accept_v0`）不在里面）。**快进合并不造提交、
  不经过它** —— 一批票里有走快进的，收口那趟就补一条 `--lane full`。
- `commit-msg`：校验提交前缀（五种，见 `docs/agents/issue-tracker.md`）。
- 解释器由 `.githooks/_python.sh` 解析：`$JJS_PYTHON` → 树内 `.venv\Scripts\python.exe` → 树内
  `.venv/bin/python`；三跳都不通就打印怎么装（`uv sync`）并**退 2**，绝不退回 PATH 上的 `python`
  （本机是 3.14，仓库 pin 3.12 —— 用错了只会红得莫名其妙）。
- **钩子墙钟是人的判据，不是闸门**：哪次真超了退档线，由集成的人按空闲读数一次性裁决（阈值与分项读数
  记在 `docs/05` §3.2），钩子自己不降级 —— 慢钩子的下场是 `--no-verify` 常态化，比没有钩子更糟。
- **钩子红了就修，不 `--no-verify`**：例外只有两种（钩子还没装好、或你正在改钩子那条），且要在交付说明里
  写清为什么（`docs/agents/worktree-protocol.md` 的「提交真相」）。

### 评审

**评审 brief 必须含 `docs/agents/review-checklist.md` 这个路径**：那七条只有人能判（判据必须能红、
证据不许说过头、数字要带分母……），机械可判的都已进钩子或门。逐条对照之后，回报里要列出
「查了哪几条、结论是什么」—— 没读这一页的评审不算评审。

## 硬规矩

| # | 规矩 | 违反时长什么样 |
|---|---|---|
| 1 | **文档先于代码**：要写一个功能，先在 `docs/01` 找到它的落位；找不到就先改文档 | 代码里出现 `docs/01` 没有的入口 |
| 2 | `docs/01` 是功能唯一清单：新增功能先加行，删除功能先删行并写理由 | 表与实现各说一套 |
| 3 | **口径照 v1**：交易、费用、T+1、跨度、存档字段、CSV 列一律不改；要改先写 ADR | 存档或 CSV 字段变了却没有 ADR |
| 4 | **不发明数据**：统计项、指标、文案里的数字都要有来源（v1 口径或实测） | 界面出现「连胜」这类没有来源的指标 |
| 5 | **双主题只换 token**：布局、字号、间距只有一份，日间/夜间只差颜色 | 出现两套布局代码或两套字号 |
| 6 | **买卖点理由 = 交易理由**：图上气泡、CSV、存档共用同一字段 | 出现第二份备注数据 |
| 7 | **跑过的才算数**：没跑过的结论写「未验证」；为了让门变绿而放宽断言，等于没有门 | 汇报有结论、仓库里没有那一次跑；或断言被改宽之后才转绿 |
| 8 | **两端同发**：PC 与 Android APK 同时交付、界面只有一份（`adr/0024`，取代 `adr/0006` 的 PC-only）；平板阶段（P1–P4）的来历与边界在 `adr/0016` / `docs/02` §12，这一页不记它的交付状态 | 把 APK 当成「不是本期交付」；或同一处界面为两端各写一份；或把某一段证据环跑绿当成阶段完成（**壳绿 ≠ 完成**） |
| 9 | **两端契约先定稿再改**：状态快照、事件、`DataPack`、存档包、token、控件编号只增不改；改要写 ADR | 平板阶段需要改契约才能接上 |
| 10 | 不自动提交、不自动 push | `git log` 出现未经确认的提交 |

## 陷阱

| # | 陷阱 | 怎么办（可判的约束；编号被 `analysis/*`、`docs/03`、`.agents/skills` 引用，别挪） |
|---|---|---|
| T1 | 控制台是 GBK | 本机 `python` 的 stdio 默认 cp936，打印中文或 `✓/✗` 会崩在打印阶段、看起来像业务失败：门一律在模块顶部 `sys.stdout.reconfigure(encoding="utf-8")`；`pwsh` 调 native 命令（`git` / `python`）前先 `[Console]::OutputEncoding=[Text.Encoding]::UTF8`，否则中文按 GBK 解成乱码、看起来像文件坏了；PowerShell 5.1 读无 BOM UTF-8 文件（如 `step.txt`）用 `Get-Content -Encoding UTF8`，多行 Python 脚本走 `@'...'@ \| python -` 而不是 `python -c "..."` |
| T2 | 资源库在仓库外 | 解析顺序 `$env:YF_RESOURCE_LIB` → `<data_root>\resource_lib` → `<本仓库>\resource_lib`；只有环境变量这一跳对门禁与被测窗口同时生效。**产品的四跳里没有 v1 主 clone**，所以 `python -m juejinshu` 首屏是「找不到行情资源库」—— 要体验验证用 `python tools\exp.py <场景>`（第五跳自动找 v1 主 clone，用 `JJS_V1_ROOT` 指过去、`--lib` 可指别处），见 `docs/06` |
| T3 | 不从别人的 worktree 工作区抄代码 | 参考 v1 只取**已提交**的内容：未合并的 worktree 里躺着没验过的改动，抄进来就是把风险带进本仓库 |
| T4 | `cache/` 是运行期状态 | 主题、调参、存档都在 `cache/`，不入库（主题 schema 见 `docs/02` §7）；提交被挡回来时用 `git rm --cached`，别把运行期状态入库 |
| T5 | 变帧才重绘 —— 读数要原子、动作要能重试 | 快照文本与上一帧相同就只换内部状态、一个 `render*` 都不调（节拍见 `docs/02`；静止帧在高 DPR 的屏上是纯发热）。所以：一次 `eval_js` 拿全要判断的值（分两次读，中间那次重绘会把状态换掉）；点完不生效先怀疑「坐标读到时和按下时不一样」（`analysis/cdp.py` 的 `click` 已按住重绘并重试）；等待一律 `wait_until(..., timeout=N)`，`sleep` 只给动画让路；**短路只跳 `render*`，不许吞路由** —— `pinned` 松开后即使快照文本没变，也要按 `phase` 把屏摆回相位屏 |
| T6 | Windows 上写盘会被别人开着 | `os.replace` 撞上「目标文件正被读」会给 `WinError 5 拒绝访问`（杀软、索引器、门的读文件都会）；`core/store.write_json_atomic` 已经带忙等重试，自己新写落盘路径照它的做法，别把一次共享冲突当成永久失败 |
| T7 | 两个容器抢一个 Edge profile 会把窗口顶掉 | 同 `--user-data-dir` 的第二个 `--app=` 实例会把 URL 递给已有实例后自己秒退，外层看到「窗口马上关了」就把内核收掉、剩一个白屏窗口。产品容器用 `<JJS_ROOT>\container\edge-profile`、体验启动器用 `edge-profile-exp`（两个可以同时开）；新写容器别复用别人的 profile |
| T8 | 装 APK 要亮屏（灭屏 / 锁屏时安装会被判「用户取消」） | 屏幕灭着或锁着时 `adb install` 装不上、也不给原因：装之前先唤醒（`adb shell input keyevent KEYCODE_WAKEUP`）并解锁，装完再起环；壳自己的错误页与 `pidof` 读数都看不出这一层，它们只会说「APK 没装」 |
| T9 | WebView 的调试通道比浏览器慢一个量级 | 同一张截图在 WebView 的 socket 上要走几 MB base64，`Page.captureScreenshot` 会超时。所以壳上是**证据**不是门：截图只留证、失败不判红（`journey.run_step` 的 `shot`），`--lane journey` 也不跑壳 |
| T10 | 锁屏时 WebView 不 ack 触摸 | 壳的 Activity 起得来、页面也加载、探针照样读得到，但平板锁屏时 `Input.dispatchTouchEvent` 一次都不 ack（表象与「headless Edge 掉线」一模一样）。`tablet_lab --apk` 把这条报成退出 2 + 「先用指纹/密码解锁」，`report.device.keyguard` 留读数 |
| T11 | `--window` 与 `--container` 同跑会让 adb 整条卡死 | 窗口环密集 `uiautomator dump` 是诱因：一条 `adb reverse --remove` 先超时，接着 `dumpsys window` 不回，整跑落到退出 2（环境不合格）。两个开关**互斥**，分开跑各一条命令就都绿 —— 别为了省一次起窗把两个开关并起来 |
| T12 | PowerShell 的 `>` / `Out-File` 默认不是 UTF-8 | 它写出的是 UTF-16（每行 CRLF、头 `FF FE`），`git apply` 只回一句 `No valid patches in input`、不说编码，而它看起来「导出成功」。导出补丁只有两条合规写法：`git diff --output=<f>`、`Out-File -Encoding utf8`（PS 5.1 带 BOM，本工具的 `apply` 会剥），裸 `>` 不在其中；**撤改动只用补丁往返**（导出 → `git checkout -- <补丁点名的文件>` → 跑红 → `git apply` 贴回），没有补丁就不要 `git checkout --`（那是「删」不是「撤」）。一条命令做完：`python tools\patch_roundtrip.py export --out <f> [--path <文件> ...]` / `apply <f>`（`apply` 在 `git apply` 之前挡掉 UTF-16 / 非 UTF-8，`--check-only` 只验不打；退出码 `0` 成 / `1` 没有改动可导出或补丁打不上 / `2` 环境或用法） |

## Agent skills

- **Issue tracker**：票据是本仓库自己的 markdown（`.scratch/<批次>/issues/`），不用 GitHub Issues —— 生命周期、
  票格式、五种提交前缀、收尾见 `docs/agents/issue-tracker.md`；triage 五个标签见 `docs/agents/triage-labels.md`。
- **Domain docs**：单上下文 —— 根 `GLOSSARY.md` + `docs/adr/`，见 `docs/agents/domain.md`。
- **验证技能 `verify-juejinshu` 与 `verify-juejinshu-formal`**：驱动真实界面（PC 浏览器 + Android 平板 + 12 维定量体验审计）并出证据，冷启动先读它；真身在
  `.agents/skills/verify-juejinshu/SKILL.md`（功能地图在同目录 `features/`），并发与导航状态机形式化核验在 `.agents/skills/verify-juejinshu-formal/SKILL.md`（门禁接线与静态不变量守卫见 `docs/adr/0032-pstack-体验探针基线形式化与不变量门禁.md` 与 `analysis/tests/test_pstack_contracts.py`）。本仓库的 harness 只认 `.agents/skills/`
  这个根（`.cursor/skills`、`.claude/skills`、仓库内 `skills/` 都不加载）；要在别的仓库里 `/` 出来就 junction 到
  `~\.agents\skills\verify-juejinshu`。
- **多棵树并行**：worktree / 分支 / 生成物 `merge=ours` / `--no-verify` 的时点 / 清残留 / 收票 / **一批票一张
  brief**、进度行（派单只给指针），见 `docs/agents/worktree-protocol.md`。

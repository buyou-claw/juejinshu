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
| 8 | **PC 先行**：本期只写 PC；平板阶段的容器、触摸、APK、`accept_tablet` 一律不写（`adr/0006`） | 仓库里出现平板专用实现或两套布局 |
| 9 | **两端契约先定稿再改**：状态快照、事件、`DataPack`、存档包、token、控件编号只增不改；改要写 ADR | 平板阶段需要改契约才能接上 |
| 10 | 不自动提交、不自动 push | `git log` 出现未经确认的提交 |

## 门

| 命令 | 干什么 | 多久 |
|---|---|---|
| `python analysis\accept_v0.py` | **验收门**：39 步真点击走完一局，退出码即结论（`0` 全绿 / `1` 产品红 / `2` 环境失败：浏览器掉线或被慢机饿死） | 1–2 分钟 |
| `python analysis\accept_v0.py --selfcheck` | 证明门有牙齿：故意改坏一条断言，必须变红 | 约 75 秒（等于再跑一遍门） |
| `python analysis\gate.py --lane <车道>` | **车道入口**（骨架）：选 → 跑 → 判 → 写 `analysis/reports/gate.json`，退出码 0/1/2 与门同口径；`--changed` 按 `docs/05` §7 自动选车道 | docs 1 s / fast 73 s / e2e 75 s |
| `python analysis\check_docs.py` | **文档与代码对齐**：命令/控件编号/覆盖键/存档 8 键/CSV 15 列/11 列，对不上就红并指出改哪个文件 | 2 秒 |
| `python analysis\run_tests.py` | 全量用例 | 5–7 分钟 |
| `python analysis\run_tests.py --fast` | 跳过全部真起 Edge 的用例（16 个 `*_ui.py`）与门本体/selfcheck；**另有 4 个起 Edge 的文件漏网**（见 `docs/05` §4） | 实测 69 s（896 passed） |

提交时 `.githooks/pre-commit` 自动跑 `check_docs.py` + `--fast`（**现状约 70 s**；再慢就会有人
`--no-verify`）；装钩子：`git config core.hooksPath .githooks`（本机已装）。
`commit-msg` 校验提交前缀（见 `docs/agents/issue-tracker.md`）。

车道、入口、判决口径与失败诊断包见 `docs/05-测试框架.md`（`analysis/gate.py` 骨架已落：`docs` / `fast` /
`ui` / `e2e` / `teeth` / `full` / `soak` 可用；marker 化之前 `fast` / `ui` 按文件 glob 降级；
`pre-commit` 仍是 `check_docs.py` + `run_tests.py --fast`，等 2d 换成 `gate.py --lane docs,fast`）。

判据口径见 `docs/00` §6；门的步骤键与 `docs/01` 每一行的对应见 `docs/03` §14（两边必须逐个相等，
`check_docs.py` 会拦）。

## 陷阱

### T1 控制台是 GBK

本机 `python` 的 stdio 默认 cp936，脚本打印中文或 `✓/✗` 会崩在打印阶段，看起来像业务失败。
门一律在模块顶部 `sys.stdout.reconfigure(encoding="utf-8")`。

### T2 资源库在仓库外

`resource_lib/` 7.0 GB 只在 v1 主 clone 里。解析顺序 `$env:YF_RESOURCE_LIB` → `<data_root>\resource_lib` →
`<本仓库>\resource_lib`；只有环境变量这一跳对门禁和被测窗口同时生效。

### T3 不要从 v1 的未合并 worktree 抄代码

v1 的 `w13` 有未合并的 I-01，`w12` 被 reset。要参考就取已提交的 `f4fe513`。

### T4 `cache/` 是运行期状态

主题、调参、存档都在 `cache/`，不入库；主题 schema 见 `docs/02` §7。

### T5 界面 4 Hz 重绘：读数要原子、动作要能重试

页面每 250 ms 整屏重绘一次（播放时 100 ms）。所以：

- **一次 `eval_js` 拿全**要判断的值；分两次读，中间那次重绘会把状态换掉（踩过很多次）；
- 点完不生效先看是不是「坐标读到时和按下时不一样」——`analysis/cdp.py` 的 `click` 已经会按住重绘并重试；
- 等待一律 `wait_until(..., timeout=N)`，`sleep` 只用来给动画让路。

### T6 Windows 上写盘会被别人开着

`os.replace` 撞上「目标文件正被读」会给 `WinError 5 拒绝访问`（杀软、索引器、门的读文件都会）。
`core/store.write_json_atomic` 已经带忙等重试；自己新写落盘路径时照它的做法，别把一次共享冲突当成永久失败。

## Agent skills

### Issue tracker

票据是本仓库自己的 markdown 文件，放在 `.scratch/<feature>/issues/`；不使用 GitHub Issues。See `docs/agents/issue-tracker.md`.

### Triage labels

五个角色沿用默认标签串（`needs-triage` / `needs-info` / `ready-for-agent` / `ready-for-human` / `wontfix`）。See `docs/agents/triage-labels.md`.

### Domain docs

单上下文：根 `GLOSSARY.md` + `docs/adr/`。See `docs/agents/domain.md`.



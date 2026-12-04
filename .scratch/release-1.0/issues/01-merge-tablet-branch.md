# 01: 合并 v0.9-tablet 到 1.0.0 基线

**What to build:** 把工作树 `v0.9-tablet` 上已经做完的平板与 Android 能力并回 1.0.0 主线（主干不能继续停在 `v0.1-base`），并让「本期只写 PC」这条旧规矩正式作废。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] `v0.9-tablet` 的提交全部进入主线，无重复提交、无丢失提交；三个 worktree 的指针关系写进合并记录
- [x] 合并后的 HEAD 上，文档门与快速门全绿；界面车道至少跑通一次
- [x] 硬规矩表里「APK 一律不写」这一条、以及 `adr/0006`、需求基线 D21、README 的平板段落四处改写为「两端同发」
- [x] ADR-0024 落盘：1.0.0 交付 PC + APK，并说明为什么取代 `adr/0006`
- [x] 合并前后验收门的步数仍是 39 步；任何一步的键位或顺序变化都在票据里写明

## 合并记录

### 三个工作树的指针

| 工作树 | 分支 | 指向 | 提交数 |
|---|---|---|---|
| `E:\ai_project\juejinshu`（主克隆，停在旧主干） | `v0.1-base` | `d267782` | 237 |
| `E:\ai_project\juejinshu-wt\_integration`（集成分支） | `v1.0-integration` | `5ed1455` | 425 |
| `E:\ai_project\juejinshu-wt\v03`（上一批的重跑树） | `v0.3-retro` | `78318bb` | 233 |

合并发生在另一棵树：`E:\ai_project\juejinshu-wt\t01`，分支 `ticket/01-merge-tablet`，起点 `5ed1455`。
`v0.9-tablet`（`2b8d7a8`，424 提交）是这条分支的祖先，所以要并的不是它，而是**没被并进来的旧主干**。

### 提交计数（合并前后）

| 时点 | HEAD | 提交数 |
|---|---|---|
| 合并前 | `5ed1455` | **425** |
| 合并后（合并提交 `e56127c`，父 `5ed1455` + `d267782`） | `e56127c` | **430** |
| 本票的 `01:` 提交全部落库后（ADR/文档 `89d867e` + 收票提交，含门读数补记） | 见回报行 | **433** |

- 分叉面（合并前 `git rev-list --left-right --count HEAD...v0.1-base`）：**左 192 / 右 4** —— 即
  `v0.1-base` 比 `v0.9-tablet` 多 4 个提交：`cb812f3`（旧批次 `.scratch/**` 结项删除）、
  `f374ac1`（`.gitignore` 补 `.scratch/flake/`）、`3c93278` 与 `d267782`（刷新
  `analysis/reports/{gate,minute_lazy}.json` 读数）。
- 合并后 `git rev-list --count v0.9-tablet..HEAD` = 6（`5ed1455` + 那 4 个 + 合并提交）；
  `430 = 424 + 6`，`425 + 4 + 1 = 430`，两边对得上。
- 无重复提交：`git log --format=%H HEAD | Group-Object | ? Count -gt 1` 为空；四个主干提交
  在 HEAD 历史里各出现 **1 次**（`git merge-base --is-ancestor` 全 yes）。

### 两处冲突与解法

| 文件 | 冲突形态 | 解法 |
|---|---|---|
| `.gitignore` | content（两侧都改过） | **取并集**：保留 `v0.9-tablet` 的 `android/**` 两块（调试壳 Gradle 产物 + P3b 打包副本），补上主干那份的 `.scratch/flake/` 一行；相对 HEAD 只多 4 行（3 行注释 + 1 行规则） |
| `analysis/reports/minute_lazy.json` | modify/delete（HEAD 删、主干改） | **保留删除**：懒加载已在 `adr/0020` 删掉，报告随之作废（工作树里 `minute_lazy` 只剩一句注释），恢复它会复活一条死证据 |

- `.scratch/release-1.0/` **未受影响**：合并后仍是 19 个文件（`spec.md` + 18 张票）。
- `.gitattributes` 未冲突（主干没动它），保留 `v0.9-tablet` 那份：`analysis/reports/*.json merge=ours`
  一条 glob + `* text=auto eol=lf`。
- 产品代码**零冲突**：分叉早已是「文档口径落后于代码」，不是两份实现。

## 交付证据

### 门（全部真跑）

第一次（HEAD=`89d867e`，代码与收票提交只差本文件）：

```
$env:JJS_PYTHON = "E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe"
python analysis\gate.py --lane docs     → exit=0   1.8s  [gate] lane=docs verdict=green ok=1
python analysis\gate.py --lane fast     → exit=0  102.7s 1657 passed 0 failed 1 skipped
python analysis\accept_v0.py            → exit=0   77.7s  全绿｜失败 0 步｜覆盖 39/39｜seed=470236940
```

收票后在最终 HEAD（`607fe23`）上重跑一遍（三条命令都跑在同一个 HEAD 上）：

```
python analysis\gate.py --lane docs     → exit=0    2.2s  [gate] lane=docs verdict=green ok=1 HEAD=607fe23
python analysis\gate.py --lane fast     → exit=0  119.0s  1657 passed 0 failed 1 skipped  HEAD=607fe23
python analysis\accept_v0.py --keep     → exit=0   85.0s  全绿｜失败 0 步｜覆盖 39/39｜seed=1149058323  HEAD=607fe23
```

- **先说两次红（`607fe23` 的前两跑，退出 1，30 步失败 / 覆盖 9/39 / 各 338 s）**：失败面全是
  `TimeoutError` 与 `URLError [WinError 10061] 连接被拒`（内核中途退出），以及「前置步骤失败、未实测」的连带；
  9 个通过步恰好是不碰分钟覆盖的 `start.*` / `shell.route` / `flow.random_start` / `chart.daily` /
  `theme.daynight` / `ui.tablet_buttons`。同一时间窗内**票 02 的 `tools\rebuild_lib.py` 正在重写共享资源库**
  （`resource_lib\coverage.db-shm` / `daily.db-shm` 的 mtime 落在跑门窗口内，02:33 仍在写）。
  这两次属并行期抢同一个资源库的环境失败，不是产品红：紧跟着的 `--keep` 那一跑（内核没被抢）39/39 全绿。
- 合并提交那一刻的提交钩子也跑了同两条：`[gate] lane=docs,fast verdict=green ok=1 exit=0
  1657 passed 0 failed 1 skipped 103.5s HEAD=5ed1455`（钩子在 `5ed1455` 上取 HEAD，属正常）。
- `analysis/reports/*.json` 是生成物（`merge=ours`）：本票每次提交前都 `git checkout -- analysis/reports` 恢复，
  所以**入库的报告不是本票的读数**（`accept_v0.json` 里仍是 `v0.8-integration` @ `5bf2bb2`）；要文件就在 HEAD 上重跑一次。

### 39 步零变化

合并前后各从 `analysis.accept_v0.SEQUENCE` 导出一次键序清单（39 行），**两份 sha256 相同**：

```
steps=39  keys=39
sha256 = 7A170738F5FB8F828016F407C6DFEFAA3F4D0B53FB48EEF29CC3E14AD6233315   （合并前 / 合并后一致）
比对差异行数 = 0
```

键序：`start.entry / start.params / start.span / start.blind / shell.route / flow.random_start /
chart.daily / chart.periods / chart.indicators / chart.zoom / replay.play / trade.four_way /
live.position / nav.back / note.reason / menu.annotation / menu.rulers / menu.stop /
menu.indicator_params / menu.overlay / menu.chart_settings / menu.draw / tools.trade_history /
tools.journal / csv.export / session.expiry / session.finish / settle.summary / settle.full_stats /
settle.jump / tools.orig_detail / archive.list / archive.resume / archive.pack / archive.delete /
settings.four / theme.daynight / theme.persist / ui.tablet_buttons` —— **零变化**。

### 口径改写（五处文本，四张票点名的位置）

| 文件 | 改成 |
|---|---|
| `AGENTS.md` 硬规矩 8 | 「1.0.0 起 PC 与 APK 两端同发，取代 `adr/0006` 的 PC-only（`adr/0024`；旧规矩「本期只写 PC / APK 一律不写」作废）」；违规列补一条「把 APK 当成不是本期交付」 |
| `docs/adr/0006-PC先行与两端预留接口.md` | 状态行 + 决定 2 标注「已被 `adr/0024` 取代」 |
| `docs/00-需求基线.md` D21 | 两端同发，出处补 `adr/0024` |
| `docs/00-需求基线.md` §2 范围表 | 同一句「本期只交付 PC」→ 两端同发（同文件同口径，一并改，避免 D21 与 §2 自相矛盾） |
| `README.md` 平板段 | 「当前阶段」一句 + 「开发顺序（本期只看 PC）」整段 → 两端同发 + 安装包只装程序、行情走两端共用的 `.jjspack` |

新增 `docs/adr/0024-1.0.0-交付形态.md`：PC + APK 同发、安装包不带行情、`JJS_PACK` 唯一的缝、
两端同一个包，并逐条列出被它连带作废的旧陈述；格式照邻居（状态 / 相关 / 背景 / 决定 / 后果 / 替代方案）。

### 提交

- `e56127c` `merge: 01 旧主干并入 1.0.0 基线`（双父 `5ed1455` + `d267782`）
- `89d867e` `01: 交付形态改口径（AGENTS 硬规矩 8 / docs/00 D21+§2 / README 平板段 / adr-0006 状态）并落 ADR-0024`
- 收票那条 `01: …` 提交（本文件所在提交，含上面这段「两次红」的补记；sha 见回报行）

### 收活前的集成分支并入

```
python tools\jmerge.py -m "merge: 01 集成分支进展并入" v1.0-integration   → exit=0  Already up to date.
```

（`v1.0-integration` 仍在 `5ed1455`，本批次其他票当时都还没合进来，所以这一步是快进空转。)

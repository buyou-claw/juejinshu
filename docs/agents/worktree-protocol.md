# Worktree protocol：多棵树并行做同一批票

这一页写给「一批票、几个 agent 同时动手」的场合。单线程改一个文件的活儿用不上它。

## 一张票一棵树

```
E:\ai_project\juejinshu            主克隆，停在主线分支（v0.1-base）
E:\ai_project\juejinshu-wt\_integration   集成分支（v0.x-integration），所有票往这里并
E:\ai_project\juejinshu-wt\tNN     一张票一棵树，分支名同目录名
```

开树：`git worktree add E:\ai_project\juejinshu-wt\t07 -b ticket/07-<slug> v0.2-integration`。
目录名用 `t<NN>` 图短，分支名照 `issue-tracker.md` 的 `ticket/<NN>-<slug>`；两者靠这条约定对上。

**新树没有 `.venv`，钩子会拒跑**。开工第一件事把解释器指到主克隆那份（`_python.sh` 的第三跳）：

```
$env:JJS_PYTHON = "E:\ai_project\juejinshu\.venv\Scripts\python.exe"
```

**先提交，再继续**。每完成一个检查点（改完一处、跑过一轮用例）就提交一次，别攒到最后：
子代理崩掉时，仓库状态是唯一还能救回来的东西（2026-12-04：一张票的 agent 中途失败，
改动还在树里所以能接手；另一张已经提交，报告没发出来，靠 `git log` 捞回）。

开工前先对齐基线，别在落后两天的树上写代码：

```
git -C <你的树> status --porcelain              # 必须干净（脏了就说明有别人的半成品）
git -C <你的树> reset --hard v0.x-integration   # 落后就对齐，动手之前做
```

一条票做完，用 `python tools\jmerge.py -m "merge: <NN> <标题>" v0.x-integration` 把集成分支的进展
并进来（它就是「先恢复生成物、再 `git merge`」，见下面「生成物：`merge=ours`」一节）。冲突自己解，
解完重跑自己的验收。**别把冲突留给集成的人**。

**别用 `--no-edit`**：它产出 `Merge branch 'v0.x-integration' into ticket/…`，不在
`issue-tracker.md` 的五种前缀里 —— 2026-11-28 的 17 条 `Merge branch …` 就是这么来的，
`commit-msg` 钩子放行、记录却不合规。前缀表**不为 Merge 开豁免**：`merge: <NN> <标题>`
本来就是给合并提交准备的（见 `issue-tracker.md` 第 2 行），手写标题只是把它用起来。

## 别用 `git stash`：栈是全仓库共用的

`refs/stash` 属于仓库，不属于某一棵树。7 棵树并行时谁 `stash` 谁就可能 `pop` 到别人那份。
2026-11-28 实测撞过一次：票 01 与票 05 同一分钟内各 `stash push` 一次，随后互相 `pop`，
`chart.js` 的改动跑进了别人的树，两边都以为自己「改动丢了」。

要「临时撤改动、拿一红一绿的证据」，用补丁过一遍，别碰共享栈：

```
git diff -- juejinshu/ui/chart.js > .tmp_x\before.patch   # 先导出（UTF-8）
git checkout -- juejinshu/ui/chart.js                     # 撤到基线（只撤自己的文件）
pytest ... -q                                             # 拿「改动前红」
git apply .tmp_x\before.patch                             # 贴回来
```

连带两条同样是「别人的半成品」事故的源头：`git add` 一律按路径点（`git add -A` 会把
别人的改动与 `analysis/reports/*.json` 扫进你的提交）；`git checkout --` / `git restore`
只对自己这张票的文件用。

## 多棵树并行：两个上限

- **同一台机器同时最多 2 条 UI 车道**（`ui` / `e2e` / `journey` / `full`）。实现者只跑**定向**用例，
  车道由集成的人在合并后串行跑。2026-12-04 实测：5 个子代理同时跑，`--lane ui` 与 `--lane journey`
  各红一条「单跑即绿」的用例，白等两趟十几分钟。
- **同一文件不许两张票同时改**（见 `issue-tracker.md` 的 `**Touches:**`）。撞了就串行，或先把共用那段抽出来。

## 生成物：`merge=ours`

`analysis/reports/*.json` 是每跑一次门就变的生成物。多棵树同时跑门必然互相踩，
所以 `.gitattributes` 把它们标成 `merge=ours`（`git config merge.ours.driver true` 一次即可）：
合并时一律取集成分支那份，最后由收口那一趟 `--lane full` 重新生成。

`merge=ours` 只管「合并时内容取谁」，管不了「工作树脏了开工就被拒」：跑过一次门，
`analysis/reports/*.json` 就是脏的，`git merge` 在**开始之前**就退回来
（`error: Your local changes to the following files would be overwritten by merge`），
`.githooks/pre-merge-commit` 那时还没被叫到。所以合并走一条命令：

```
python tools\jmerge.py -m "merge: <NN> <标题>" v0.x-integration [--keep-dirty]
```

它做两件事：① 调 `analysis/pre_merge.py --restore-generated`，把 `analysis/reports/**` 恢复成
`HEAD` 版本（只这一组路径，别的改动一个字节不动；`--keep-dirty` 时把被覆盖的脏副本留到
`.tmp_dirty/reports-<stamp>/` 并打印路径，不留就什么都不建）；② 原样调 `git merge -m … <ref>`，
合并门照旧由 `pre-merge-commit` 跑。恢复逻辑**只有一个落点**（`analysis/pre_merge.py` 的
`restore_generated()`），钩子里不重复写 `git checkout --`。

口径偏离一句（`review-checklist.md` §4）：票上写的判据是「`git merge` 一次成功」，机制上落成
「**一条命令**一次成功」—— 钩子跑得太晚，救不了它之前就被拒的那个 merge，所以修的是合并那条
命令本身，不是钩子。

## 提交真相

- 提交前门是 `gate --lane docs,fast`（见 `.githooks/pre-commit`）。**它红了就修，不要 `--no-verify`**。
- `--no-verify` 只在两种场合：钩子本身还没装好（新 clone 第一次），或者你正在改钩子那一条。
  用了几次要能在交付说明里说清为什么。
- 提交信息前缀照 `docs/agents/issue-tracker.md` 那张表：`<NN>: ` / `merge: ` / `v0: ` / `评审 <编号>: ` / `accept_v0: `。
  写错前缀会被 `commit-msg` 钩子挡回来。

## 合并门：`pre-merge-commit` 按改动面选车道

`git merge` 造合并提交之前跑 `.githooks/pre-merge-commit` → `python analysis\pre_merge.py`：
恒跑 `--lane docs`，改了 `juejinshu/ui/**` 就补 `--lane e2e`（39 步），改 `juejinshu/{kernel,core,data}/**`
或 `analysis/**` 就补 `--lane fast`。红了就修，**不要 `--no-verify`**（那是人的显式决定，写进交付说明）。
快进合并不造提交，不经过它——那种情况本来也没有合并结果要验。
**但要记住它的后果**：快进那几张票，门只剩提交前那次 `docs,fast`，`e2e` 一次都没跑过。
一批票里只要有一张走快进，收口那趟就该补一条 `--lane full`；想让合并门当场跑，就 `git merge --no-ff`。

为什么这条不再是「记得手补」：2026-11-28 之前 `.githooks` 只有 `commit-msg` 与 `pre-commit`，
**任何 merge 都不跑门**，而 `fast` 是 `-m "not ui and not slow"`，**39 步验收不在里面**。
代价是票 04 的静止帧短路把「`pinned` 松开后切回相位屏」一起吞了：四棵树各自全绿，
合并之后 `accept_v0` 22 步红、`--lane e2e` 300 s 超时。人记不住这道门，所以让它自己跑。

## 跑门之前先清残留

并行跑 UI 门会攒 headless Edge 与孤儿内核，攒够了下一次旅程会假超时：

```
Get-Process msedge -ErrorAction SilentlyContinue | Stop-Process -Force
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'juejinshu serve' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

迭代顺序（单文件 → `fast` → `journey`/`accept` → `full`）见 `docs/05-测试框架.md` §3。

## 收票

一张票做完，按 `docs/agents/issue-tracker.md` 的「Ticket format」与「收尾」：勾选项改 `[x]`、
状态行改 `resolved`、末尾追加「交付证据」（命令 + 关键数字 + commit sha）。字段名以那份文档为准，
不要在这里另立一套。集成分支收口时再把这些证据汇总进 `.audit/`。

**改完票就提交，别留未跟踪。** `.scratch/<批次>/` 从 2026-11-30 起是「进行中入库、结项删除」
（`issue-tracker.md`「生命周期」）：票改完随**自己那条** `<NN>: …` 提交一起入库，前缀照那张表；
`git status` 里不该留未跟踪或未提交的 `.scratch/…`。没提交的票只活在你这一棵树里，合并时不会
跟着分支走 —— 收口时集成分支上没有它，等于这张票没存在过（`retro-2026-11-30` 的七张票就是这么
丢的痕迹的）。结项那一提交里再把整个 `.scratch/<批次>/` 删掉，删票与交付同一提交。

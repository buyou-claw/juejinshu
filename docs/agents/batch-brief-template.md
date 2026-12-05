# 批次 brief 模板：`_notes/<批次>/BRIEF.md`

> 用法：整份抄到仓库外 `_notes/<批次>/BRIEF.md`（位置与理由见
> [`worktree-protocol.md`](worktree-protocol.md)「一批票一张 brief」），把 `<…>` 全换成这一批的事实，一节不落。
> 它写**你不在场时别人已经查清的事**；「做什么」在 `.scratch/<批次>/spec.md` 与 `issues/<NN>-*.md`，
> 这一页不复述，冲突时以那两份为准。
>
> 三档标记：`【开工前必填】` 六节在派单之前写完 —— 缺一节，所有人就用自己的默认值开工；
> `【照抄】` 三节是规则，原样留着；`【边做边填】` 的节随事实增长，谁发现谁追加。
> 抄的时候把这一段连同标题上方的说明删掉。

---

# <批次名> · 实现者共用 brief

> 所有实现者开工前先读这一页。真值：`<你的树>/.scratch/<批次>/spec.md` 与 `issues/<NN>-*.md`；
> 仓库规矩 `<你的树>/AGENTS.md`；多树并行 `<你的树>/docs/agents/worktree-protocol.md`；票据格式
> `<你的树>/docs/agents/issue-tracker.md`。**冲突时以那四份为准**，这一页只补它们不写的运行时事实。

## 0 位置与分支 【开工前必填】

- 集成分支 `<v?-integration>`，工作树 `<仓库根>\juejinshu-wt\_integration`（起点 HEAD `<sha>`）。
- 一张票一棵树：`<仓库根>\juejinshu-wt\t<NN>`，分支 `ticket/<NN>-<slug>`；从哪条 tip 开就写哪条
  （并行期有的票要接着上一张的 `gate.py` 改）。
- 主克隆 `<仓库根>\juejinshu` 停在 `<v0.1-base>`，**不要在那里改**。
- 收活由集成的人做（`python tools\jmerge.py -m "merge: <NN> <标题>" <集成分支>`）；报完工前每个人**自己**
  把集成分支的最新 tip 合进自己那条（`git merge <集成分支>`），冲突自己解。

## 1 解释器 【开工前必填】

新树没有 `.venv`，`.githooks/_python.sh` 认 `$JJS_PYTHON`：

```powershell
$env:JJS_PYTHON = "<仓库根>\juejinshu-wt\_integration\.venv\Scripts\python.exe"
```

这就是仓库 pin 的那条版本线。**别用 PATH 上的 `python`**（本机是另一条）。
pwsh 调 native 命令前先 `[Console]::OutputEncoding=[Text.Encoding]::UTF8`（控制台是 GBK，T1）。

## 2 数据与环境在哪 【开工前必填】

| 东西 | 在哪 | 要注意什么 |
|---|---|---|
| <资源库 / 数据包 / 素材> | <路径> | <只读？多大？谁在写？> |
| <生成物> | <路径> | <进不进库？`merge=ours`？> |
| <外部工具 / SDK / 设备> | <路径 / 版本> | <怎么验它可用> |

这一批不碰数据就写一行「这一批不碰数据，`<目录>` 只读」。空着这一节，下一个人会自己去猜、猜错再重来。

## 3 已知根因（不用再证明）【开工前必填】

- <一条已经证明过的结论：在哪、为什么、边界在哪>。
- <被推翻过的旧前提，写成「按这一节为准」>。

写「暂无，见票」也要写这一节：它挡住的是重复考古 —— 同一件事被三张票各证明一遍，是这一批最贵的浪费。

## 4 门怎么跑 【开工前必填】

| 命令 | 用途 | 多久 |
|---|---|---|
| `$py analysis\gate.py --lane docs` | 文档↔代码对齐 | <n> s |
| `$py analysis\gate.py --lane fast` | 迭代门 | <n> s |
| `$py analysis\accept_v0.py` | <整局验收 / 真点击> | <n> s |

- **并行期只跑定向的**：`pytest analysis/tests/<你那条>.py -q` + `--lane docs`；`ui` / `e2e` / `journey`
  由集成的人串行跑（同机同开两条 UI 车道会互相踩，白等十几分钟）。
- 跑门之前清残留（headless Edge / 孤儿内核），手顺在 `worktree-protocol.md`「跑门之前先清残留」。
- 生成物 `<analysis/reports/*.json>` 是 `merge=ours`：不当交付、不手改。

**读数（条数、耗时）只写在报告与 `docs/05` 里，不写进这一页** —— 它会腐烂，而这一页要撑一整批。

## 5 写作用域（并行票别抢同一份文件）【开工前必填】

| 票 | 只能动的文件 |
|---|---|
| <NN> | <文件 / 目录> |
| <NN> | <文件 / 目录> |

越界就是合并冲突，冲突要人裁决。需要动别人作用域时**停下来，在回报里写清**，别动手。

## 6 反证做法 【照抄】

每张票留一次「改坏就红」：导出补丁 → 改坏 → 跑红 → `apply` 贴回 → 跑绿。

```
python tools\patch_roundtrip.py export --out <f> --path <文件>   # 先导出（UTF-8）
<改坏>                                                            # 用编辑工具
<跑，拿到红读数>
python tools\patch_roundtrip.py apply <f>                         # 贴回
```

- 裸 `>` 重定向在 PS 5.1 上是 UTF-16，`git apply` 读不了（T12）。
- **别在生产状态上做反证**：跨树共享的真状态（施工标记、生成物、共享库）要在隔离目录里做，
  做完删干净；否则并行的其他票会被你留下的假数挡住。
- 门自己改过（`analysis/gate.py`、`analysis/accept_v0.py`）就补 `--lane teeth`。

## 7 提交纪律 【照抄】

- 前缀照 `issue-tracker.md`：`<NN>: ` / `merge: ` / `v0: ` / `评审 <编号>: ` / `accept_v0: `。
- 每过一个检查点就提交（子代理崩了，仓库状态是唯一能救回来的东西）。`git add` **按路径点**，不要 `-A`。
- 不自动 push。票改完把 `[ ]` 打勾、`Status:` 改 `resolved`、末尾追加「交付证据」，**随自己那条
  `<NN>: …` 提交一起入库**。
- 钩子红了就修，不 `--no-verify`。

## 8 回报格式 【照抄】

```
票：<NN> <标题>
分支：ticket/<NN>-<slug>  HEAD=<sha>
改了什么：<文件/模块 + 一句话>
证据：<命令> → <关键数字>（退出码）
反证：<怎么改坏的> → <红的读数> → <改回后的绿读数>
已知偏差：<没有就写「无」>
```

## 附：`_notes/<批次>/progress.md` 的表头

```markdown
| 时间 | 票 | 树 / HEAD | 一句话 | 下一步 |
|---|---|---|---|---|
| 09:00 | <NN> | t<NN> @ `<sha>` | 派单开工 | 等回报 |
```

四列缺一不可（票 / HEAD / 一句话 / 下一步）；「时间」可省。写谁写、什么时候写，见
`worktree-protocol.md`「进度行」。

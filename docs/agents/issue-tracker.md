# Issue tracker: Local Markdown

票据与规格都是本仓库自己的 markdown 文件，放在 `.scratch/`；不使用 GitHub Issues / Pull Requests。
（远端 `origin` = `git@github.com:buyou-claw/juejinshu.git` 已存在，只当备份用：票据仍留在本地，
推送要人明确点头——见 `AGENTS.md` 硬规矩 10「不自动提交、不自动 push」。）

## 生命周期

- **进行中的工作**：`.scratch/<feature-slug>/issues/NN-<slug>.md`，一票一文件，编号从 `01` 起、连续不复用。
- **批次/阶段结项**：票据随交付一起删除，**不保留历史需求文档**；证据留在提交信息与门的报告里。
- **跨批次仍未完成的条目**：移到 `docs/BACKLOG.md`（M1 建），每条给代码落点。
- **规格与计划**：只在进行中写（`.scratch/<feature-slug>/spec.md` / `plan.md`），结项删除；
  决策与依据落 `docs/adr/`，不把需求文档当历史档案。
- **明确不做**：票据里写一句理由并标 `wontfix`；需要跨批次记住的进 `docs/BACKLOG.md`。

## Ticket format

- 头部三个字段：`**What to build:**` / `**Blocked by:**` / `**Status:**`，正文一组勾选项。
- `**Status:**` 取值：`ready-for-agent`（可开工）、`ready-for-human`（需要人做）、
  `resolved`（已交付且门禁转绿，唯一终态；`done` 已废——两套写法会让票在两种扫描里同时消失）。
  角色对照见 [`triage-labels.md`](triage-labels.md)；wayfinder 的 `claimed` 另算。
- 阻塞：`**Blocked by:** NN, NN`；列出的票全部 `resolved` 才算解除。
- 分支与提交：一张票一个 `ticket/<NN>-<slug>` 分支。提交信息前缀**已定稿**（v1 的
  `依据来源: <TAG>` 不再沿用），共五种，按「这次改动属于哪一类」选：
  | 前缀 | 用在 | 例 |
  |---|---|---|
  | `<NN>: <做了什么>` | 票内实现与收票 | `07: 下单框界面（menu.js 渲染/提交/Esc 取消）` |
  | `merge: <NN> <标题>` | 把票合进集成分支 | `merge: 07 下单框与交易记录` |
  | `v0: <做了什么>` | 文档、契约、跨票收尾（不属于单张票） | `v0: 契约登记（mark.ruler 等三条命令）` |
  | `评审 <编号>: <做了什么>` | 代码评审的修复（B1/N5 这类编号） | `评审 N5/N6/N7：删成交要查资金链…` |
  | `accept_v0: <做了什么>` | 门与报告本身 | `accept_v0: HEAD 上终跑（全绿 39/39）` |
  历史提交**不回填**（改写上百条提交的代价远大于收益）；新提交按上表。
- 收尾：勾选项改 `[x]`、`Status` 改 `resolved`，并在文件末尾追加「交付证据」（命令 + 关键输出）。

## When a skill says "publish to the issue tracker"

在 `.scratch/<feature-slug>/issues/` 下新建一个文件（目录不存在则创建），文件名 `<NN>-<slug>.md`，
编号从 `01` 起。不要写成一个大文件。

## When a skill says "fetch the relevant ticket"

读被引用的那个路径。若只给了编号，去 `.scratch/*/issues/` 下按前缀匹配。

## Wayfinding operations

Used by `/wayfinder`. The **map** is a file with one **child** file per ticket.

- **Map**：`.scratch/<effort>/map.md`（Notes / Decisions-so-far / Fog 正文）。
- **Child ticket**：`.scratch/<effort>/issues/NN-<slug>.md`，从 `01` 编号，问题是正文。
  `Type:` 行记票据类型（`research`/`prototype`/`grilling`/`task`）；`Status:` 行记
  `claimed`/`resolved`。
- **Blocking**：顶部 `Blocked by: NN, NN`；列出的票全 `resolved` 才解除。
- **Frontier**：扫 `.scratch/<effort>/issues/`，取未关闭、未阻塞、未认领的第一张（按编号）。
- **Claim**：动手前把 `Status:` 改 `claimed` 并保存。`**Owner:**` 可选：单人顺序作业不写。
- **Resolve**：在 `## Answer` 下写答案、`Status:` 改 `resolved`，再把一条断言（结论 + 链接）
  追加到 `map.md` 的 Decisions-so-far。

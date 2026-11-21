# Triage Labels

The skills speak in terms of five canonical triage roles. This file maps those roles to the actual
label strings used in this repo's issue tracker.

| Label in mattpocock/skills | Label in our tracker | Meaning                                  |
| -------------------------- | -------------------- | ---------------------------------------- |
| `needs-triage`             | `needs-triage`       | Maintainer needs to evaluate this issue  |
| `needs-info`               | `needs-info`         | Waiting on reporter for more information |
| `ready-for-agent`          | `ready-for-agent`    | Fully specified, ready for an AFK agent  |
| `ready-for-human`          | `ready-for-human`    | Requires human implementation            |
| `wontfix`                  | `wontfix`            | Will not be actioned                     |

When a skill mentions a role (e.g. "apply the AFK-ready triage label"), use the corresponding label
string from this table.

## 本仓库怎么落地（local markdown）

标签不是 GitHub label，而是票据文件头部的 `**Status:**` 行取值：

| 角色 | 票据里的写法 |
| --- | --- |
| `needs-triage` / `needs-info` | 暂不使用（单人作业，没有外部 reporter）；真要用就照字面写进 `**Status:**` |
| `ready-for-agent` | `**Status:** ready-for-agent` |
| `ready-for-human` | `**Status:** ready-for-human` |
| `wontfix` | `**Status:** wontfix`，并在头部写一句理由；要跨批次记住的进 `docs/BACKLOG.md` |
| 完成 | `**Status:** resolved`（唯一终态；`done` 已废弃——两套写法会让票在 `open/claimed` 与 `resolved` 两种扫描里同时消失） |

不需要执行 `gh label create` / `glab label create`：本仓库不上 GitHub issue，也没有 label 体系。
`.scratch/` 是**入 git** 的（与 v1 一致），所以票据的增删会出现在 `git status` 里——结项删票要和
交付提交一起做，别留半张票在树里。

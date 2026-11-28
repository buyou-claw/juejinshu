# 03: home AGENTS.md 加编码指针

**交付（What to build）：** 在 `E:\ai_project\home\AGENTS.md` 的「怎么工作」里加一行指针：文件用 `read`/`write`/`edit` 工具读写；PowerShell 的 `>` 写 UTF-16、`Get-Content` 按 GBK 解，中文一律不走它们。这轮四次返工都是这一条（补丁文件变 UTF-16、`git apply` 报 No valid patches、`python -c` 带中文被拆坏、`>` 写出的文件带 NUL）。

**阻塞于（Blocked by）：** None (can start immediately)

**状态：** resolved

- [x] `home\AGENTS.md` 里有这一行，措辞是「怎么做」而不是「别做什么」
- [x] 这一行同时点明替代做法（`read`/`write`/`edit` 工具；要写文件用 `write`，要读中文用 `read`）
- [x] `python tools\check-pointers\check-pointers.py` 仍然 0 处异常

## 交付证据

- home 仓库提交：`807c438`
- `AGENTS.md` 第 5 条：文件读写走 `read` / `write` / `edit`；`>` 写 UTF-16、`Get-Content` 按 GBK 解、`python -c` 带中文会被拆坏；要么用工具，要么先 `[Console]::OutputEncoding=[Text.Encoding]::UTF8`
- 顺手把 juejinshu 那条指针的口径跟上现状（钩子跑 docs+fast、docs 00–08 + ADR 15 条）
- `check-pointers.py`：`检查完成：0 处异常`（顺带清掉 `repos/dirs.md` 里已删的 `trader-pratice-wt`，那是唯一一处 MISS）

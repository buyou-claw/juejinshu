# 10: PowerShell 重定向陷阱与补丁工具

**What to build:** 「导出补丁 → 撤改动 → 证明修前红 → 贴回来」这条手顺不再靠人记得编码。这一批我用
`git diff -- x.py > .tmp\x.patch` 导出补丁，PowerShell 5.1 写的是 UTF-16，`git apply` 读不了，
三处未提交的修改被 `git checkout --` 掉、只能凭上下文重贴。这条坑在 `home/AGENTS.md` 里有，仓库自己的
陷阱表 T1–T7 里没有，而 agent 是从仓库出发的。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `AGENTS.md` 陷阱表加一条：`>` / `Out-File` 默认编码不是 UTF-8，导出补丁要么 `git diff --output=<f>`、要么 `Out-File -Encoding utf8`；撤改动只用补丁往返，不用 `git checkout --` 裸撤
- [ ] 或（更好）给一个 `tools/patch_roundtrip.py export|apply`：一条命令导出与贴回，内部保证 UTF-8 与 CRLF 口径
- [ ] 判据：用这个手顺真的做一次「红→绿」取证（导出、撤、跑出红、贴回、跑出绿），把两头尾行写进交付证据

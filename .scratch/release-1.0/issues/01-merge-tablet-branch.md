# 01: 合并 v0.9-tablet 到 1.0.0 基线

**What to build:** 把工作树 `v0.9-tablet` 上已经做完的平板与 Android 能力并回 1.0.0 主线（主干不能继续停在 `v0.1-base`），并让「本期只写 PC」这条旧规矩正式作废。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `v0.9-tablet` 的提交全部进入主线，无重复提交、无丢失提交；三个 worktree 的指针关系写进合并记录
- [ ] 合并后的 HEAD 上，文档门与快速门全绿；界面车道至少跑通一次
- [ ] 硬规矩表里「APK 一律不写」这一条、以及 `adr/0006`、需求基线 D21、README 的平板段落四处改写为「两端同发」
- [ ] ADR-0024 落盘：1.0.0 交付 PC + APK，并说明为什么取代 `adr/0006`
- [ ] 合并前后验收门的步数仍是 39 步；任何一步的键位或顺序变化都在票据里写明

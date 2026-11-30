# 05: `--lane pytest` 车道与报告隔离

**What to build:** 「只想知道全量用例绿不绿」的时候不要再连带跑另外四步。这一批为了取收口读数跑了四次
`--lane full`（≈45 分钟），其中两次红在同一类满载 flake：`test_accept_run` 内部又起一遍 39 步门、
`test_cdp_smoke` 判浏览器进程树 —— 单跑都绿；而且 `test_accept_run` 写的报告与 `e2e` 步是同一份。

**Blocked by:** 02（doctor 的门表与车道表要一起对齐）

**Status:** ready-for-agent

- [ ] `gate.py` 新增 `--lane pytest`：只跑全量 `analysis/tests`（不过滤），不跑 docs / e2e / journey / tablet780；退出码与门同口径
- [ ] 39 步门从用例里起的报告不再写到 `analysis/reports/accept_v0.json`：用例用临时路径（或由门给一个环境变量指定），与 `e2e` 步互不踩
- [ ] `full` 车道的两步嵌套浏览器用例（`test_accept_run` 的整局、`test_cdp_smoke` 的进程树）在满载下不再互相干扰：串行、或从 `full` 的并发面里摘出来单列一档并写进 `docs/05`
- [ ] `AGENTS.md` 门表与 `docs/05` §2/§3 加 `pytest` 一档，写清耗时与「什么时候用它」
- [ ] 判据：`--lane pytest` 连跑两次都绿且尾行条数与 `full` 里的 pytest 步一致；`--lane full` 仍绿

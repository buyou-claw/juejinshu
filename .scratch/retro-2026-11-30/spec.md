# 规格 · 收口之后的环境修补（`retro-2026-11-30`）

来源：`tablet-p3b` 这一批跑完之后的复盘（33 提交 / 7 票 / 一次真机取证）。这九条不是产品需求，
是**让下一次跑得更省**：少一次假红、少一次手工修、少一次白跑。

## 九条问题（按复盘时的严重度）

1. 评审子代理没读到 `docs/agents/review-checklist.md`；其中 §6「源码文本不进红绿」被我自己的
   `inspect.getsource` 判据违反，两轴评审都没抓到。
2. 新克隆 / 新工作树跑 `--lane fast` 必红（`pyproject.toml` 没有 numpy，而 `test_indicators_v1` 要它）；
   `.githooks` 调裸 `python`（本机 3.14，仓库 pin 3.12）；没有 CI，`core.hooksPath` 是机器本地配置。
3. `--lane full` 不可拆，里面两条嵌套浏览器用例在满载下必抖（`test_accept_run` 的 39 步门、
   `test_cdp_smoke` 的进程树），而它俩与 `e2e` 步抢同一份报告文件。四次 `full` ≈ 45 分钟。
4. `analysis/reports/*.json` 入库 → 每次合并撞「本地改动会被覆盖」，四个合并撞了四次。
5. `.scratch/<批次>` 票据不入库 → 每个工作树一份，收票证据回不到分支。
6. 设备环的前置条件不在失败信息里（「8 局」「SAR」两次白跑）；`--json` 默认名不带旅程名，
   画线那份报告被后来的运行覆盖，白丢一次证据。
7. 为问设备几个问题手写了四个一次性探针脚本 —— 应该有一个工具。
8. `PowerShell >` 写 UTF-16 这条坑只在 home 的 AGENTS 里；仓库内没有，被我踩了（补丁贴不回去，
   三处未提交的修改被 `git checkout --` 掉）。
9. `check_docs` 可以顺手管住「文档点名了不存在的证据」（评审抓到我把 env 失败写成三张截图）。

## 不做

- CI（`.github/workflows`）：本机钩子已覆盖日常，真要做是另一个决定（要 runners、要 secrets）。
- 把 `analysis/reports/*.json` 全 gitignore：收口报告是证据，先保留，只解决「挡合并」。
- 飞行模式采集：`tablet-p3b` 已 `wontfix`（观测通道被飞行模式自己关掉），不在这批。

## 判据口径

每条票都走 `python analysis\gate.py --lane <车道>`；能机械化的（依赖、钩子、文档指针、报告路径）
优先写成检查，写不成的才进 `docs/agents/review-checklist.md`。

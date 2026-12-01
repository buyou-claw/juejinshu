# 05: `--lane pytest` 车道与报告隔离

**What to build:** 「只想知道全量用例绿不绿」的时候不要再连带跑另外四步。这一批为了取收口读数跑了四次
`--lane full`（≈45 分钟），其中两次红在同一类满载 flake：`test_accept_run` 内部又起一遍 39 步门、
`test_cdp_smoke` 判浏览器进程树 —— 单跑都绿；而且 `test_accept_run` 写的报告与 `e2e` 步是同一份。

**Blocked by:** 02（doctor 的门表与车道表要一起对齐）

**Status:** resolved

- [x] `gate.py` 新增 `--lane pytest`：只跑全量 `analysis/tests`（不过滤），不跑 docs / e2e / journey / tablet780；退出码与门同口径
- [x] 39 步门从用例里起的报告不再写到 `analysis/reports/accept_v0.json`：用例用临时路径（或由门给一个环境变量指定），与 `e2e` 步互不踩
- [x] `full` 车道的两步嵌套浏览器用例（`test_accept_run` 的整局、`test_cdp_smoke` 的进程树）在满载下不再互相干扰：串行、或从 `full` 的并发面里摘出来单列一档并写进 `docs/05`
- [x] `AGENTS.md` 门表与 `docs/05` §2/§3 加 `pytest` 一档，写清耗时与「什么时候用它」
- [x] 判据：`--lane pytest` 连跑两次都绿且尾行条数与 `full` 里的 pytest 步一致；`--lane full` 仍绿

## 交付证据

### 1 `--lane pytest`：全量、不过滤、两步

`analysis/gate.py` 新增车道（`VALID_LANES` 里 `fast` 之后），`plan()` 里是

```
whole_suite_steps("pytest", max(timeout, PYTEST_LANE_TIMEOUT_S), k)
  = PlannedStep(pytest, "pytest", expr="not heavy") + PlannedStep(pytest, "pytest-heavy", expr="heavy")
```

- 两步合起来就是**全量**（含 `slow`），`full` 的 pytest 段用的是**同一对步**，所以两边条数能直接相加对账；
- 不跑 `docs` / `e2e` / `journey` / `tablet780`；
- `--timeout` 兜底在这条车道上放宽到 **1800 s**（默认 600 s 在满载时会掐死 10 分钟的全量：实测第一次撞在
  `600.0 s` 上，一条用例没跑完）；
- 退出码仍与门同口径。

两次连跑（2026-12-01，本机同时有别的树在跑门）：

```
[gate] lane=pytest verdict=green ok=1 exit=0 1664 passed 0 failed 2 skipped  531.8s
[gate] lane=pytest verdict=green ok=1 exit=0 1664 passed 0 failed 2 skipped  567.9s
  （第一步 not heavy：446–453 s；第二步 heavy：86–115 s，2 passed）
```

### 2 报告隔离：`JJS_ACCEPT_JSON`

`analysis/accept_v0.py` 新增 `ENV_REPORT_JSON = "JJS_ACCEPT_JSON"` 与纯函数 `report_target()`：
`--json` > `$JJS_ACCEPT_JSON` > `analysis/reports/accept_v0.json`（空串等于没设）。

- `test_accept_run.py::test_gate_report_has_every_key_and_matching_exit_code` 改成
  `monkeypatch.setenv(...)` 指到 `tmp_path`，并断言默认那份的 `mtime_ns` **没变** ——
  「用例不许踩 `e2e` 那份」从约定变成判据；
- `gate.py` 的 `accept` 步**主动把这个变量从子进程环境里摘掉**：`--lane e2e` 永远写默认那份
  （报告入库、`docs/05` §12.8 都指着它），环境变量只影响「显式设了它的那一次」；
- 落点规则本身有纯逻辑用例 `test_report_target_precedence`（4 组：都没给 / 空串 / 环境变量 / 显式 `--json`）。

### 3 满载敏感的两条单列一步：`heavy`

新 marker `heavy`（已注册进 `pytest.ini`）只给两条用例：

- `test_accept_run.py::test_gate_report_has_every_key_and_matching_exit_code`（从用例里再起一遍 39 步整局）
- `test_cdp_smoke.py::test_closing_the_browser_kills_the_whole_process_tree`（起关五轮浏览器再数进程树）

`full` 与 `--lane pytest` 的 pytest 段因此都是 `-m "not heavy"` + `-m heavy` 两步：**用例一条不少**
（`full` 仍覆盖它们、`--lane pytest` 仍是全量），只是不再和 1600 条抢 CPU —— 2026-11-30 的现场是
一趟全量里就它一条红（`1665 passed / 1 failed`），单跑那条 **21.8 s 绿**。

### 4 文档

- `AGENTS.md` 门表新增 `--lane pytest` 一行（写清 10–11 min、什么时候用它、与 `full` 的条数对账方式）；
- `docs/05` §2 车道表新增 `pytest` 一行、§3 命令块加一行 + 「什么时候用 `pytest` 那一档」一段、
  §4 marker 表从 7 个变 8 个（`heavy` 的语义与两条用例点名）、§2 `full` 行注明 pytest 段拆两步而总数不变。

### 5 门

```
[gate] lane=docs,fast verdict=green ok=1 exit=0 1461 passed 0 failed 1 skipped 83.7s HEAD=d614c72
```

（本树基于 `b40d2b2`，条数与集成分支不同；集成分支的合并门读数见 `merge: 02/05 …` 那条提交。）

**交接说明**：本票最后一次提交由集成方补做 —— 实现子代理在收尾前中断，工作树里留下了
「8 个文件被 `edit` 工具写成 CRLF」的隐患（`git diff` 显示整文件重写）。集成方把这 8 个文件归一成 LF
（`git diff --numstat` 从 +4705/−4535 行降到 +187/−17 行）后才提交，代码内容一字未改。

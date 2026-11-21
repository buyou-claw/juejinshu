# 03: 数据接入与资源库探测

**What to build:** 首页能读到真实数据源并显示"资源库已就绪：N 只证券，日线起止日期"；路径不对时给出中文提示和两种解法。数据访问走统一接口（PC 读目录，平板的包实现留空位）。

**Blocked by:** 02

**Status:** resolved

- [x] 指向 v1 资源库时显示真实证券数与日线起止日期（实测 3808 只左右）
      → `stocks.json` 实测 **3803** 条（训练池；指数不在里面）、`daily/` **3808** 个文件；
      首页数据条实测文案：`资源库就绪 · 3803 只证券 · 日线 2000-01-04 ~ 2026-02-27`
- [x] 路径缺失/损坏时显示「找不到行情资源库」+ 两种解法，程序不崩
      → `data.error = {"code":"RESOURCE_MISSING","title":"找不到行情资源库","hint":"设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁"}`；
      数据条 = `资源库未就绪 · 找不到行情资源库 · 设置 YF_RESOURCE_LIB 或把数据包放到程序目录旁`；
      探测只回 `None`/`failed`，不抛（坏 JSON、空 db、盘不存在、非法路径都有测试）
- [x] 读取耗时 <2 秒，且不在界面线程里阻塞
      → `find()` 1.7 ms + `summary()` 221 ms = **223 ms**（票面 2 s）；
      真正的读取在 `ResourceProbe` 后台线程，`/api/snapshot` 先回 `state="probing"`，
      `/api/health` 在探测完成前立刻返回（两条测试钉着）
- [x] 数据访问接口只有一处入口，后续平板实现无需改调用方
      → 唯一入口 `DataPack.bars(symbol, period, start, end)`（`data/pack.py`）；
      PC 实现 `DirectoryPack`，聚合器由 `domain/periods.wire()` 注入
      （`data` 层不许 import `domain`，`test_skeleton` 卡方向）；
      任意「只会读原始 5m/1d」的包经 `wire()` 即得 8 个周期（有测试）

## 交付证据

```
$ git merge v0-integration        # 集成分支 tip 已再合一次（1237959，票 02 收票后的门修正）
$ python analysis\run_tests.py
294 passed in 41.70s              # 全绿（含票 02 的界面门、票 01 的骨架门）

$ $env:YF_RESOURCE_LIB='E:\ai_project\trader-pratice\resource_lib'; python analysis\run_tests.py
FAILED analysis/tests/test_kernel_api.py::test_data_section_without_resource_lib_says_so
FAILED analysis/tests/test_shell_ui.py::test_resource_missing_shows_error_state_not_crash
FAILED analysis/tests/test_uiapp_smoke.py::test_host_reads_kernel_snapshot_without_page
3 failed, 291 passed in 47.27s
# 这三条都是**基线红**：它们写死在「环境里没有资源库」上（断言 data.ready is False），
# 而 YF_RESOURCE_LIB 优先级最高、指向真库。在 v0-integration tip 的干净 worktree 里
# 带同样环境变量跑，同样这三条红（已复现）。修法（不在本票可改范围）：
# 三条测试开头 monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)，
# 或门禁统一不带该变量跑（本票的真数据测试自己会去找库，见 analysis/tests/v1_golden.py）。
```

实测数字（本机 2026-11-21，只读 E:\ai_project\trader-pratice\resource_lib）：

```
[探测] find()=0.6~1.7 ms  summary()=136~221 ms  合计=137~223 ms      # 冷/暖两轮实测
[摘要] {"symbols": 3803, "daily_start": "2000-01-04", "daily_end": "2026-02-27",
        "minute_start": "2000-01-04", "minute_end": "2026-02-27",
        "resource_path": "E:\\ai_project\\trader-pratice\\resource_lib", "bytes": 7306913307}
[解码] 日线 sh600000: 6215 根 / 7~11 ms（票面 0.5 s 口径）
[解码] 5分钟 单日 20250102: 48 根 / 36~50 ms
[解码] 5分钟 整段 298172 根: 262~439 ms（v1 逐根构造 1.5 s）
[周线] 20000107 o=24.75 h=27.50 l=24.75 c=26.90 v=367713 td=4     # docs/04 §4.2 实测值
[15分钟] 16 桶 首根 945 o=10.30 c=10.32 v=95347 末根 1500 c=10.13    # 量合计 789071 = 5m 合计
[月线] 首根 20000128 o=24.75 c=25.01 td=19；周线 1313 根 / 月线 313 根
```

`data` 分区快照（真库，探测完成后）：

```json
{
  "ready": true,
  "state": "ready",
  "error": null,
  "resource_path": "E:\\ai_project\\trader-pratice\\resource_lib",
  "symbols": 3803,
  "daily_start": "2000-01-04",
  "daily_end": "2026-02-27",
  "minute_pack": {"state": "full", "path": "E:\\ai_project\\trader-pratice\\resource_lib", "years": 26}
}
```

新增测试（`analysis/tests/`）：`test_data_resource.py`（23）、`test_data_calendar.py`（7）、
`test_data_pack.py`（26）、`test_data_home_section.py`（8）、`v1_golden.py`（只读黄金对照桥）。

## 偏离与契约洞（详见提交报告）

1. **`domain/periods.py` 被本票改动**（边界写的是票 08）—— 票面第 3 条要求实现
   `aggregate_minutes/aggregate_daily`，而票 01 只建了 `aggregate()` 一个桩。本票只加了
   这两个函数 + `aggregate_bars/wire/directory_pack`，`aggregate()` 保持桩
   （`test_domain_stubs.py:52` 钉着它会抛，那条不在本票可改范围）。
2. **`DirectoryPack` 需要聚合器注入**（`docs/03` §2 的依赖方向 vs 票面「DirectoryPack 实现
   8 周期」冲突）：`data` 不许 import `domain`，所以聚合由 `domain/periods.wire()` 注入。
3. **`data.pack.Bar` 多一个默认字段 `trading_days`**（票面写 8 字段）：`docs/04` §4.2 要求
   周/月线逐根累加交易日，没有这一列就算不出跨度；默认 1，位置在最后，不动前 8 个。
4. **首页数据条文案前缀**取 `资源库就绪` / `资源库未就绪`（票面写 `资源库已就绪：…`）：
   票 02 的界面门钉着这个前缀（`test_shell_ui.py:115/264`），换字会红；内容（证券数 + 日线起止）按要求。
5. **`minute_pack.years`** 填实测跨度年数（26），不是契约示例里的常量 10；`state` 按
   `>= 10 年 → full`。
6. `DataPack` 抽象只有一个方法 `bars()`；选票要的**交易日历**与 `minute_day` 覆盖不在抽象里
   （`DirectoryPack.calendar` / `lib.minute_day_bars` 是 PC 侧能力）—— 平板包实现时需要补这两口，
   建议在票 04 里定形状（`docs/03` §7 不改）。

## 交付证据（2026-11-21）

- 分支 `ticket/03-data-source` → 集成分支 `7578d3e`（`--no-ff` 合并，无冲突）
- `python analysis\run_tests.py` → 294 passed（带/不带 YF_RESOURCE_LIB 均全绿）
- 实测：四跳探测 223 ms、sh600000 日线 6215 根 7–11 ms、5 分钟单日 48 根 36–50 ms
- `data` 分区：symbols=3803、daily 2000-01-04 ~ 2026-02-27、minute_pack=full/26 年
- 与 v1 对齐：周线 20000107 o=24.75 h=27.50 l=24.75 c=26.90 v=367713；15m 20250102 16 桶量合计 789071

收票时补的三处环境敏感基线（合入后实测复现，`YF_RESOURCE_LIB` 优先级最高盖掉「环境里没有库」的前提）：

- `test_kernel_api.py::test_data_section_without_resource_lib_says_so`：测试内 `monkeypatch.delenv`
  两处变量后再建 `KernelContext`（`ctx` fixture 是构造期解析，摘变量必须早于构造）
- `test_shell_ui.py::test_resource_missing_shows_error_state_not_crash`：进 `uiapp.App` 前摘变量
- `test_uiapp_smoke.py::test_host_reads_kernel_snapshot_without_page`：同上（子进程继承 `os.environ`）
- `analysis/reports/.gitkeep`：让 `analysis/reports/` 在 fresh checkout 里存在（`*.png` 忽略、报告 JSON 入库）


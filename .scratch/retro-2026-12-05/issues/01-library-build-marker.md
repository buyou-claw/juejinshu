# 01: 资源库「施工中」标记，门撞上就退 2 而不是跑出假红

**What to build:** 当资源库正在被重写（回填 / 清洗 / 重建索引）时，任何车道都**拒绝开跑并说清是谁在施工**，而不是跑出一条看起来像产品缺陷的红。

**Touches:** `analysis/build_marker.py`（新建）、`analysis/gate.py`、`analysis/accept_v0.py`、`tools/rebuild_lib.py`、`tools/factor_build.py`、`analysis/tests/test_build_marker.py`（新建）、`analysis/tests/test_build_marker_lanes.py`（新建）、`analysis/tests/test_build_marker_tools.py`（新建）、`docs/05-测试框架.md`

**Blocked by:** None (can start immediately)

**Status:** resolved

## 为什么

1.0.0 期间票 03 回填那一小时：票 01 的 `accept_v0` 两次 338 s 全红（`WinError 10061 内核连接被拒`）、票 15 的 39 步 5 跑 5 红。事后判定全是环境，但那两次 338 s 是真花掉的，而且三张票的合并只能 `--no-verify`。

## 判据

- [x] 回填与清洗工具在动手时写一个**施工标记**（谁、pid、命令、起始时间、目标目录），正常结束或崩溃后都能被识别为过期；标记不写在资源库的只读数据区里
- [x] 车道入口读到生效中的标记：打印「库在施工（谁 / 从几点 / 命令）」并**退出 2**（与"环境不合格"同口径），一条用例都不跑
- [x] 标记过期（进程不在了 / 超过阈值）时不再阻止，并在输出里说明"检测到过期标记，已忽略"
- [x] `accept_v0` 同样拒绝开跑（它是 UI 门，红得像产品缺陷最贵）
- [x] 反证：手工造一份生效中的标记 → `gate --lane fast` 退 2 且**没有 pytest 输出**；删掉标记 → 同一命令恢复绿
- [x] 文档：在跑门前该看的那一页（车道说明）加一句"撞到这个退出码是什么意思、怎么确认真的没人在施工"

## 设计（三句话）

1. **落点**：`%LOCALAPPDATA%\juejinshu\build\<sha1(库绝对路径)>.json`（`$JJS_BUILD_STATE` 可整段覆盖）。
   按**解析出来的库绝对路径**做 key，所以同一个库从哪棵树碰都是同一份标记；它不在库里、也不在任何一棵
   工作树里（写进去就是弄脏 7 GB 只读数据区 / 让 `git status` 变脏）。
2. **谁写**：`tools/rebuild_lib.py`（回填、`--clean-quality` 清洗）与 `tools/factor_build.py`
   （写 `<库>/adjust/factors.json`）—— 它们真会改库。`tools/scan_lib.py`（`open_db(writable=False)`）、
   `tools/pack_build.py`（读库，写的是 `--out` 的包）是只读，**不写标记**，用例钉住「它们跑完状态目录是空的」。
3. **一条判定**：`analysis/build_marker.py` 的 `ensure_idle()` 被 `gate.py` 与 `accept_v0.py` 共同调用，
   文案/退出码只有一份。三条过期判据（pid 不在 / 心跳（文件 mtime）> 10 min / 起始时间 > 12 h）任一成立
   就打印「检测到过期标记，已忽略（原因）」并放行。

**取舍（票里要求写明）**：`--lane doctor` **单独跑时不挡** —— 它是「环境不合格」的出口，施工期更需要它，
挡了人就没法自查。豁免只给「整条选择只有体检」：`--lane docs,doctor` 这种组合照挡（用例
`test_a_plan_mixing_doctor_with_another_lane_is_blocked` 钉住这一条）。

## 交付证据

实现提交 `6a5aa4f`（`01: 资源库施工中标记（build_marker + 两条车道 + 两个写库工具）`），
收票随本文件所在的那条 `01: ` 提交入库。

```
$py -m pytest analysis/tests/test_build_marker.py analysis/tests/test_build_marker_lanes.py \
        analysis/tests/test_build_marker_tools.py -q
→ 34 passed（3.4 s 级；含 5 个子进程车道读数、3 个工具写标记、5 个只读不写）

# 反证一：手工造一份生效中的标记（隔离状态目录 $env:JJS_BUILD_STATE）
$py analysis\gate.py --lane fast --json <tmp>\gate.json
→ exit=2；[gate] 库在施工：rebuild_lib（pid 19628）从 2026-12-05 15:50:44 起在改 ...\resource_lib
          命令：python tools\rebuild_lib.py --pack-root ... --all
   没有 pytest 输出（屏幕上只有那三行 + 一句「这一趟不跑用例」）；gate.json 未生成

# 反证二：删掉标记 → 同一条命令恢复绿（干净环境）
$py analysis\gate.py --lane fast
→ exit=0  verdict=green  1965 passed / 0 failed / 4 skipped  225.7 s  HEAD=6a5aa4f

# 门自己改过（gate.py / accept_v0.py）→ teeth
$py analysis\gate.py --lane teeth
→ exit=0  verdict=green  336 passed / 0 failed  28.0 s（selfcheck 5.7 s + 22.1 s）

# docs/05 改过
$py analysis\gate.py --lane docs
→ exit=0  verdict=green  2.2 s

# 改坏就红（补丁往返：先导出再撤，AGENTS T12）
$py tools\patch_roundtrip.py export --out %TEMP%\jjs-break-marker.patch --path analysis/build_marker.py
→ 720 B / sha256 d8e0006a8dc62ae1（把 ensure_idle 改成直接 return True = 门不再看标记）
改坏 → 7 failed / 19 passed（724.29 s：车道真的开跑了，所以慢）
贴回 → 26 passed（8.01 s）
```

**已知偏差**：`--lane fast` 在本机满载（三条车道并行）实测 **225.7 s**，与 `docs/05` §2 表里的
100 s 不是一回事 —— 那是并行争用的读数，不是这张票带来的量（这张票新增 3 个用例文件、`fast` 里多约 8 s）。
`docs/05` 表里的读数按 AGENTS「表里的数字只在收口提交里更新一次」留给收口那趟。

## 合并后补测（集成分支 tip 已并入，HEAD `7449d03`）

```
$py -m pytest analysis/tests/test_build_marker.py analysis/tests/test_build_marker_lanes.py \
        analysis/tests/test_build_marker_tools.py -q
→ 34 passed / 9.04 s（合并后重跑，工作树干净 dirty=0）

$py analysis\gate.py --lane teeth
→ exit=0  verdict=green  336 passed / 0 failed  24.8 s（selfcheck 5.2 s + 19.5 s）HEAD=7449d03

$py analysis\gate.py --lane docs
→ exit=0  verdict=green  2.9 s  HEAD=7449d03

# 合并门（.githooks/pre-merge-commit 按改动面选到 docs,fast）
→ docs exit=0 3.3 s；fast 1970 passed / 0 failed / 5 skipped  246.5 s（HEAD=78f21f4）
```

**没动的两处（交代清楚，免得下一次考古）**：`tools/scan_lib.py`、`tools/pack_build.py` 一行没改
—— 它们是只读的（`open_db(writable=False)`；`pack_build` 写的是 `--out` 的包），用例
`test_scan_lib_does_not_register_a_marker` / `test_pack_build_does_not_register_a_marker`
钉住「跑完之后状态目录是空的」。两个文件里**也没有**导入 `build_marker`：没有入口就没有标记。

**再并了一次集成分支**（票 02 的 `974fbd6` 落进来之后）：最终 HEAD `3831e03`，
合并门 `docs,fast` 全绿 —— docs 2.0 s；fast **1981 passed / 0 failed / 5 skipped，195.6 s**。
最终 HEAD 上复跑：本票 3 个文件 **34 passed / 6.63 s**，`--lane teeth` **347 passed / 23.0 s**（绿）。
冲突 0 处（票 02 落在 `check_docs.py` / `pool_build.py` / `docs/09` 那一侧，与本票的文件不重叠）。

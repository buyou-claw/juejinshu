# 02: 回填脚本必须幂等（这次缺陷的根因就在断点续跑）

**What to build:** 一个能从本机原版数据包重导缺失行情的构建脚本。核心不是「能导」，而是「中断之后重跑，结果与一次跑完逐字节一致」——上一次的 39% 数据缺口正是断点续跑把「已完成的票」整只剔掉造成的。

**Touches:** `tools/rebuild_lib.py`、`juejinshu/data/yifeipack.py`、`analysis/tests/{pack_lab,test_rebuild_lib,test_data_yifeipack}.py`

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 三类假源包场景都有测试：全部成功、跑到一半中断、某只票只有部分月份
- [x] 中断后重跑，最终产物与一次跑完的产物逐字节一致（含两个索引表的行）
- [x] 「已完成」的判断基于每只票的校验结果，不看「文件存在与否」；部分写入的文件必须被识别并重写
- [x] 进度账可复查：每票的起止日期、根数、校验值都留档，重跑时直接读它而不是重新猜
- [x] 重复执行两次不产生新字节（幂等），也不产生重复的索引行
- [x] 脚本自己有 `--check` 模式：只报告缺口，不写盘

## 交付证据

**改了什么**

| 文件 | 一句话 |
|---|---|
| `juejinshu/data/yifeipack.py`（新） | 原版包读取层：`.idx`/`.dat` 纯函数解析、`000001` 同号不同市**逐包**判定、`FINANCE` 股本表；不 import v1 仓库 |
| `tools/rebuild_lib.py`（新） | 幂等重建/回填：期望（全包首末/天数/逐日根数）vs 库内**实际内容**判「已完成」；截断/半写一律原子重写；日线重算但**不覆盖外部口径**；索引按票覆盖；`meta.json` 从实际状态重算；`--check` 零写盘 |
| `analysis/tests/pack_lab.py`（新） | 合成包夹具（`tmp_path` 里造 `.idx`/`.dat`，不碰真包） |
| `analysis/tests/test_rebuild_lib.py`（新，17 条） | 三类场景 + 截断重写 + 幂等 + `--check` 退出码 + 日线口径 + 索引只补行 |
| `analysis/tests/test_data_yifeipack.py`（新，10 条） | 索引/魔数/越界、同号不同市、股本表、`PackSource` 期望与记录 |
| `_notes/release-1.0/rebuild-notes.md`（库外） | 给票 03 的实测注意事项（压缩字节不可复现、`--all` 语义、`trade_day` 是脏的…） |

**命令与读数**

```
& $env:JJS_PYTHON -m pytest analysis/tests/test_rebuild_lib.py analysis/tests/test_data_yifeipack.py -q
    → 27 passed in 2.5 s

& $env:JJS_PYTHON analysis\gate.py --lane fast
    → verdict=green 1684 passed 0 failed 1 skipped（新用例 27 条在这条车道里）

& $env:JJS_PYTHON tools\rebuild_lib.py --pack-root <真包> --out E:\...\resource_lib --check --all
    → 分钟缺口 273,577,659 根 / 1,043 只票；日线缺口 270,142,195 根 / 1,035 只票；
      索引与文件不一致 0 只；232 s；退出码 1（零写盘）

& $env:JJS_PYTHON tools\rebuild_lib.py --pack-root <真包> --out <scratch_lib> --codes sz000016,sh600850,sh600601
    → 写 3 只：295,678 / 292,715 / 300,426 根（与 BRIEF §2 的读数逐只相同）；退出码 0
    → 产品读取器 `ResourceLibrary.minute_bars()/daily_bars()` 读回同样根数、`pre_close` 非 0；
      再跑 `--check --codes ...` 退 0；第三次重跑：12 个文件（含 mtime）**零变化**
```

**与集成方 ground truth 对账**（`_notes\release-1.0\expected-bars.json` /
`expected-audit.txt`）：3,808 只票的 `bars/days/first/last` **逐只相等**（0 处差异）；缺口
273,577,659 / 1,043 与对账文件逐位相同。ground truth 里多出的 2 只 `sz395001`/`sz395002`
是 `.idx` 里的**零根目录项**（`s2_len = 0`），不是缺口。

**载荷级回归**（随机 60 只没缺口的票，`random.seed(2026)`）：`bars/` 载荷 sha256 **60/60 逐字节
相同**；`daily/` **59/60**，唯一不同的 `sh600026` 是 qfq 那 30 只（外部前复权口径，工具按
「不缺天就保留」不写它）。**压缩后**的字节不同（现库那份是另一个 zlib 构建压的，我们的文件
约小 1.26%）——数据可复算、压缩码流不复算，已写进 `rebuild-notes.md` §5 供票 03 取舍。

**commit**：`07055ad`（模块 + 工具 + 三个测试文件）；本票文件与证据随下一条 `02:` 提交。

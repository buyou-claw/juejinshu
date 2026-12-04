# 14: 版本单一真值 1.0.0

**What to build:** 版本号只在一处定义、四处引用，谁都不会看到两个不同的数字；关于页、健康检查、命令行、APK 元数据全部同源。

**Blocked by:** 01

**Status:** resolved

- [x] 版本在一处定义，健康检查、快照、关于页、命令行四处引用它
- [x] 关于页的静态首帧值与运行时值一致，刷新不闪
- [x] 版本断言测试改为 1.0.0；环境钉版本文件不参与产品口径（写明边界）
- [x] 文档里所有旧版本号（2.0.0）清干净，文档门绿
- [x] 启动器与工具自己的版本号不混进产品版本（在文档里写清「哪些数字属于工具」）

## 交付证据

**落点**：真值只有 `juejinshu/__init__.py` 的 `__version__ = "1.0.0"`，唯一读取口是
`juejinshu.version()`（每次调用读模块全局，所以「改真值 → 四处一起变」可测）。四个引用都改走它：

| 出口 | 落点 |
|---|---|
| 健康检查 | `kernel/server.py`（`/api/health`；顺带把响应头 `Server:` 也改成 property 派生） |
| 快照 | `kernel/api.py`（`snapshot.version`）+ `kernel/providers/settings.py`（`settings.version`，关于页那格的数据源） |
| 关于页静态首帧 | `ui/index.html` 写 `{{version}}`，`kernel/server.py::render_index_html()` 在发出去之前替换；`ui/screens.settings.js` 去掉兜底的旧号字面量 |
| 命令行 | `__main__.py`（`--version` 走 `version()`） |

**用例**：新增 `analysis/tests/test_version_single_truth.py`（5 条：改真值四处一起变〔含 `Server`
响应头与 HTML〕/ CLI 同源 / 发出去的首帧 = 同一时刻快照值 / 磁盘 HTML 只有占位符 / 产品代码里除
`__init__.py` 外不许出现第二份产品版本字面量）；`test_skeleton.py` 的发布断言改 `1.0.0`（全仓库唯一
的产品版本字面量）；其余 10 个既有用例的版本断言改成对照 `juejinshu.__version__`（不再抄数字）。

**门**（2026-12-05，本树）：

| 命令 | 结果 |
|---|---|
| `python analysis\gate.py --lane docs` | **green**（exit 0，2.4 s） |
| `python analysis\gate.py --lane fast` | **green**：1662 passed / 0 failed / 1 skipped（exit 0，112.2 s） |
| `python analysis\check_docs.py` | **ok，423 条**（exit 0；基线 f98a726 是 422，§4.1 那张表多一条） |
| `python -m juejinshu --version` | `1.0.0` |
| `pytest analysis\tests\test_version_single_truth.py -q` | 5 passed |

**牵连的一处读数**：`test_kernel_server_gzip.py` 的 golden `GOLDEN_RAW_SHA256` 重测（`2.0.0` → `1.0.0`
同为 5 字节，总长 270991 B 不变，只换内容；文件头注释记了这次换号）。`analysis/accept_v0.py` 里
存档包那条断言改成对照 `archive.PACK_VERSION`（格式版本，不是产品版本），报告里的 `version` 改成
`juejinshu.version()`。

**文档与边界**：`docs/03` 新增 §4.1「版本口径（一处定义、四处引用）」并列出**哪些数字不是产品版本**
（`pyproject.toml` 的 `0.0.0` = 环境钉版本、`.python-version` 的 `3.12` = 解释器、`tools/**` 的 `VERSION`、
分钟数据包 `JJSDPACK`=1 与存档包 manifest=2.0.0 两个**格式**版本、`android/**` 的 `0.6-embedded`/
`versionCode 2` 归票 16）；`docs/00` D20、`docs/02` §6、`GLOSSARY`（新增「存档包格式版本」条）、`README`
「版本口径」、`spec.md` 第 9 条与 D12（D12 的旧号句改成「改动前」）逐句改。

**旧版本号残留**（`2\.0\.0`，排除 `.git`）：代码/原型 3 处，全部**不是产品版本** ——
`juejinshu/domain/archive.py` 的 `PACK_VERSION`（存档包格式版本，主版本 2，本票不改 `domain/**`）、
`design/ui-lab/index.html`（原型冻结副本，`docs/03` §2 明令不改）。另有 3 处**生成物**
（`analysis/reports/accept_v0.json`、`accept_v0-embedded.json`、`journey.json`）等 e2e / journey 车道
重跑后自更新，不手改。文档里的其余命中都是 §4.1 / GLOSSARY / README 的**边界说明句**（有意保留）。

**commit**：`694d075`（实现 + 文档）+ 本条收票提交。

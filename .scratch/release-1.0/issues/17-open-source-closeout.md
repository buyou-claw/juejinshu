# 17: 开源收口

**What to build:** 别人 clone 下来能看懂这个项目是什么、数据为什么不在这里、自己怎么建库；仓库里没有我的私人路径和运行产物。

**Blocked by:** 01

**Status:** resolved

- [x] LICENSE（Apache-2.0）与 NOTICE 落盘
- [x] README 增「数据从哪来 / 为什么不进仓库 / 怎么自己建库 / 怎么打包」四节
- [x] 全仓扫描：无行情数据、无存档、无运行期缓存、无绝对路径（未豁免 0，脚本留档）
- [x] 建库脚本与打包器随仓库开源，并写明「不承诺第三方能复现资源库」
- [x] ADR-0026 落盘：许可选择、数据边界、可复现性的承诺范围
- [x] 一个干净 clone 按 README 能跑到「没装数据」空态，不抛一堆栈

## 交付证据（2026-12-05）

### 1 许可与文档

- `LICENSE`：Apache-2.0 官方文本逐字，**11,358 B**，
  `sha256 cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30`；
  与 `https://www.apache.org/licenses/LICENSE-2.0.txt` 去 CRLF 后**逐字节相等**。
- `NOTICE`：产品名「掘金鼠双盲测试 (Juejinshu Blind Test)」、版权人 `buyou-claw`、年份 2026；
  写明行情数据不在 Apache-2.0 授权范围内，无私人路径。
- `README.md` 新增四节：**数据从哪来 / 为什么不进仓库 / 怎么自己建库 / 怎么打包**；并补「许可」段、
  干净 clone 空态、`JJSPACK1` 格式真值（160 B 头 / 112 B 索引 / 36 B 每根 / 整文件 sha256 +
  每块 CRC32，`adr/0017`）与 `tools/pack_build.py` 用法。
- `docs/adr/0026-开源自建库与数据不入库.md`：许可（Apache-2.0 带专利授权）、数据边界、
  可复现性承诺范围（建库脚本开源，**不承诺**第三方能复现资源库）、扫描口径与登记过的例外。

### 2 公开面扫描

```
python analysis\tools_scan_public.py --max-per-file 0
```

- 合并前扫描 **371** 个文件；合并 integration（票 02/03/14）后 **381** 个（已跟踪 + 未被忽略的新文件）；
- **未豁免命中 0 处**（退出码 **0**）；
- 已登记豁免 **119 处**（合并后；合并前 116），全部在 `--list-policy` 有理由：
  - `analysis/reports/*.json`：门禁生成物（`merge=ours`，`check_docs` 第 14 条要求入库），
    含当时机器的路径读数；
  - `analysis/tests/*`：测试夹具用假盘符/临时目录构造边界，不指向本机；
  - `.scratch/*`：批次票据（进行中入库、结项删除）；
  - `.audit/*`：历史审计账本；
  - `android/**`、`analysis/accept_v0.py`、`tools/pack_build.py`、`tools/exp.py`、
    `tools/pool_build.py`、`analysis/gate.py`、`analysis/tablet_lab.py`、
    `analysis/tests/v1_golden.py`：本机兜底路径（`JJS_V1_ROOT` 可覆盖）或本票禁改；
  - `docs/adr/0009/0016/0017`：ADR 是不可变记录；
  - `analysis/cdp.py`、`juejinshu/launcher.py`：Edge 的默认安装位置（公共路径）。
- `python analysis\tools_scan_public.py --self-check` → 通过（退出 0）：合成样本能抓
  数据文件 / 运行产物 / 凭据 / 私人路径，且不误报相对路径与 `http://`。
- `python analysis\tools_scan_public.py --help` → 退出 0；`python tools\pack_build.py --help` → 退出 0。
- 改写掉的私人路径：`README`、`AGENTS`、`GLOSSARY`、`docs/01`、`docs/04`、`docs/05`、`docs/06`、
  `docs/07`、`docs/agents/worktree-protocol.md`、`.agents/skills/verify-juejinshu/**`、
  `.githooks/_python.sh`、`tools/{exp,pack_build,pool_build}.py` 的 docstring、
  `analysis/{journey,uiapp,tablet_lab}.py` 的说明文字；代码里的本机兜底默认值保留
  （`JJS_V1_ROOT` 可覆盖，改默认值会破坏本机体验）。

### 3 门

- `python analysis\gate.py --lane docs` → **exit 0**（green，2 s）。
- `python analysis\check_docs.py` → **423 条**，**exit 0**。
- `python analysis\gate.py --lane fast` → **1657 passed / 0 failed / 1 skipped**，**exit 0**（123.6 s）。
- 提交钩子：`17: 开源收口（Apache-2.0 / 公开面扫描 / README 四节 / ADR-0026）` 上
  `docs,fast` 绿（1657 passed，112.7 s），未用 `--no-verify`。

### 4 干净 clone 空态（实测）

- clone：`git clone --branch ticket/17-open-source-closeout <主 clone> _notes/release-1.0/clone-test`
  → HEAD `8dab45b`；仓库里没有 `resource_lib/`、没有 `.jjspack`、没有 `cache/`。
- 命令：`python -m juejinshu --no-browser`（清空 `JJS_PACK` / `YF_RESOURCE_LIB` /
  `JJS_RESOURCE_LIB` / `JJS_V1_ROOT`，`JJS_ROOT` 指临时目录）。
- 看到：
  - 启动器：`内核就绪：http://127.0.0.1:7657/（进程 10128）`；
  - `/api/snapshot` 200：`data.ready=false`、`data.source="none"`、
    `data.error.title="还没有行情数据"`、`data.error.hint="装好行情数据后就能开始训练"`；
  - `/` 200，HTML 含同一句 `还没有行情数据`；
  - 启动器 stdout 与 kernel log 均无 `Traceback`；探针 9/9，**退出码 0**。
  - 应用进程由探针 `taskkill /T` 收摊，进程退出码 **1**（终止，不是崩溃）。
- 结论：干净 clone 起得来，缺数据时是可读的产品空态 + 可操作的下一步，不白屏、不抛栈。
- **合并后复测**（`clone-test-final`，HEAD `21f5cd2`，同一探针）：9/9，端口 13057，
  `data.error.title="还没有行情数据"` / `hint="装好行情数据后就能开始训练"`，无 `Traceback`，
  探针退出 **0**（应用进程同样由 `taskkill /T` 收摊，退出码 1）。

### 5 合并后复跑（integration `00dcbbe` → merge `9f85892`）

- 合并：`python tools\jmerge.py -m "merge: 17 集成分支进展并入" v1.0-integration`，**无冲突**
  （自动合并 `README` / `GLOSSARY` / `docs/01` / `docs/04` 四份文档）。
- pre-merge 钩子：`docs` exit 0（3.7 s）；`fast` **1718 passed / 0 failed / 1 skipped**，exit 0。
  另按改动面自动补跑 `e2e`（合并带进票 14 的 `juejinshu/ui/**`）→ **300 s 超时，exit 2（环境）**；
  按 `worktree-protocol.md`，e2e 由集成的人串行跑，本次没拿到 39 步读数，按**未验证**记。
- 合并后：`python analysis\check_docs.py` → **427 条全绿**，exit 0；
  `python analysis\tools_scan_public.py --max-per-file 0` → 扫描 **381** 个文件、**未豁免 0**、
  豁免 **119** 处（理由逐条在 `--list-policy`）。
- 合并带进来的 `tools/rebuild_lib.py` / `tools/scan_lib.py` 的 docstring 本机路径已改成 `<主克隆>`；
  `tools/scan_lib.py:149` 的 v1 兜底默认值按「工具兜底 + `JJS_V1_ROOT` 可覆盖」登记豁免。
- `analysis/reports/data-invariants.json` / `.txt`（票 03 的可入库报告）随本提交入库。

### 6 提交

- 实现提交：`8dab45b`（LICENSE / NOTICE / README / 扫描脚本 / ADR-0026 / 路径改写）。
- 收票提交：`ec6adec`；补充提交：`1529409`（README 指向 `tools/rebuild_lib.py` +
  扫描器豁免理由细化）；合并提交：`9f85892`（父 `1529409` + `00dcbbe`）。
- 合并后收口提交：HEAD（`17: 合并后收口（新脚本路径 + 文档证据）`）。
- 合并后收口提交的 `docs`/`fast` 复跑读数见第 5 节；`e2e` 按环境失败记，由集成的人串行复跑。

### 7 已知偏差

- `analysis/reports/*.json`（生成物）仍含本机读数路径：门每跑一次会重写，手改无效；
  扫描器把它们单列为登记豁免（`adr/0026` 后果第 1 条）。
- 资源库**重建**脚本在 v1 复刻仓库（`analysis/build_resource_lib.py`），本仓库只带
  `tools/rebuild_lib.py`（票 02 的幂等回填脚本）；因源数据是商业行情包，**不承诺**第三方能复现资源库。
- `android/**` 的 Gradle 本机解释器兜底路径按「本票不改动面」登记豁免；下一批再迁到环境变量。
- pre-merge 钩子自动补跑的 `e2e` 在并行期 300 s 超时（exit 2，环境）；本次没有 39 步的 e2e 读数，
  按「未验证」记，由集成的人串行复跑。

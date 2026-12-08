# 掘金鼠双盲测试

逸飞操盘训练器的第二版：**只做双盲训练**。每局隐藏日期与名称，按跨度推进、到期结算；
训练口径与数据继承 v1。离线单机、无账号。1.0.0 起 **Windows PC 与 Android APK 两端同发**
（同一份界面、同一个数据包，`docs/adr/0024`）。

许可：**Apache-2.0**（`LICENSE`，含专利授权；版权与产品名见 `NOTICE`）。仓库里只有代码、
文档与门禁证据，**没有任何行情数据**。

## 现状

| 已有 | 说明 |
|---|---|
| 需求基线 / 功能对照 / 界面规格 / 架构契约 / 测试框架 | `docs/00`–`docs/07`，口径以文档为准 |
| 产品代码 | `juejinshu/`（Python 内核 + 唯一界面 `juejinshu/ui/`） |
| 两端容器 | PC：Edge 应用窗（`juejinshu/launcher.py`）；Android：`android/`（Chaquopy + WebView） |
| 验收门 | `analysis/accept_v0.py`（39 步真点击）+ `analysis/gate.py`（车道）+ `analysis/check_docs.py`（文档↔代码） |
| 数据包 | `JJSPACK1` 单文件格式（`docs/adr/0017`）+ 打包器 `tools/pack_build.py` |
| 开源文件 | `LICENSE` / `NOTICE` / `docs/adr/0026` + 公开面扫描 `analysis/tools_scan_public.py` |

**当前阶段**：1.0.0 发布批次。数据回填（票 02）与本票并行，回填后的包**实测 7.41 GB**
（7,406,493,766 B，`adr/0022`）；数据冻结点 **2026-02-27**（沪深一致）。

## 快速开始

### 解释器

Python **3.12**（`.python-version`），依赖见 `pyproject.toml`：`pytest` / `websockets` / `numpy`。
推荐 `uv sync`；或用自己的 3.12 虚拟环境装上这三样。**不要用 PATH 上的 3.14** —— 仓库 pin 3.12。

### 没有数据也能起（这是设计好的空态）

```
python -m juejinshu
```

没有资源库、也没设 `JJS_PACK` 时：首页照常渲染，「开始训练」置灰，页面上一行固定提示
**「还没有行情数据」**；`data.error.hint` 给下一步「装好行情数据后就能开始训练」。
不抛栈、不白屏（`juejinshu/kernel/providers/home.py` 的 `RESOURCE_ERROR`）。
装上数据后**不用重启进程**：探测每 0.5 s 重试一次，`data.ready` 会自己翻成 `true`。

### 有数据时

```
set JJS_PACK=<数据包>.jjspack
python -m juejinshu
```

PC 也可以读资源库目录，四跳探测顺序：`YF_RESOURCE_LIB` → `JJS_RESOURCE_LIB` →
`<JJS_DATA_ROOT>\resource_lib` → `<仓库>\resource_lib`。Android 用系统文件选择器装包（`adr/0022`）。

### 开发 / 体验入口

```
start.cmd                            # 双击也行：菜单选场景，回车 = 首页
python tools\exp.py --check --all    # 7 个场景自检，约 4 秒
python analysis\gate.py --lane docs  # 文档门（秒级）
python analysis\gate.py --lane fast  # 迭代门（1600+ 条纯逻辑）
```

## 数据从哪来

产品要两份原始级别：**日线（1d）** 与 **5 分钟（5m）**，覆盖 2000-01-04 至 2026-02-27 的
A 股（约 3,800 只，以 `stocks.json` 为准）。它们不是从网上抓的，也不是本仓库生成的，链路是：

1. **源**：一份商业行情包（原版离线训练工具的 `stockdata` 目录：`min5/fv<年>.dat` + `.idx`、
   `day/`、`RIGHTS.DAT` / `RIGHTS.IDX`、`FINANCE.dat`）。这份源**不在仓库里，也不随发布分发**。
2. **资源库**：v1 的读取器把源包解析成资源库目录（`bars/<code>.bin.z`、`daily/<code>.bin.z`、
   `coverage.db`、`daily.db`、`stocks.json`、`calendar.json`、`meta.json`）。库内格式见
   `docs/04` §10 与 `tools/pack_build.py` 的模块 docstring。
3. **数据包**：`tools/pack_build.py` 把资源库打成单文件 `.jjspack`（四段：文件头 / 交易日历 /
   证券索引 / 数据区）。
4. **训练池**：`tools/pool_build.py` 按 `adr/0013` 的「分钟完整」判据生成 `pool.json`。

数据冻结点是 **2026-02-27**；上证指数在本机源里只到 2019-11-29，因此大盘对照默认用深证成指
（`adr/0025`），发版说明会写明。

## 为什么不进仓库

- **体积**：资源库 6.76 GiB（7,259,621,527 B），全量包**实测 7.41 GB**（7,406,493,766 B，
  `adr/0022`）；GitHub 单文件上限 2 GiB，git 历史会被
  永久撑大。数据包走 GitHub Releases 分卷（5 卷 + `sha256` 清单 + 合并说明，`adr/0022`）。
- **权利**：源数据是**商业行情包**，它的许可不随代码走。Apache-2.0 只覆盖本仓库的代码与文档，
  不覆盖行情数据；把数据塞进仓库等于替第三方再分发。
- **运行期状态**：`cache/`（主题、存档、日志）、`.tmp*`、`analysis/reports/fail/`、`.venv/`
  都是本机状态，`.gitignore` 已挡住；训练存档里有用户数据，同样不入库。
- **可复查**：`python analysis\tools_scan_public.py` 扫「会进仓库的文件」，命中数据文件、
  运行产物、凭据或私人绝对路径就非零退出。豁免逐条登记在脚本的 `POLICY` 里（`--list-policy`）。

## 怎么自己建库

**先说清楚承诺范围**：建库脚本与打包器开源，格式与判据公开；但**不承诺第三方能复现资源库** ——
源数据是商业行情包，第三方拿不到。你能做的是：用**自己合法持有的数据**走同一条链路，
得到自己的库与自己的包。

1. **准备源数据**：一份能导出成 v1 `stockdata` 目录的行情源（`min5/`、`day/`、`RIGHTS.*`、
   `FINANCE.dat`），或者直接准备一个已符合库内格式的资源库目录。
2. **建资源库**：
   - 本仓库带**幂等回填 / 重建脚本** `tools/rebuild_lib.py`（票 02）：从原版包目录重建或补齐
     资源库，`--check` 按校验报缺口；缺省读 `YF_DATA_ROOT` / `YF_RESOURCE_LIB`：
     ```
     python tools\rebuild_lib.py --pack-root <源包目录> --out <资源库> --all
     python tools\rebuild_lib.py --pack-root <源包目录> --out <资源库> --check --all
     ```
     `--codes` / `--codes-from` / `--dry-run` / `--resume` 见 `--help` 与脚本 docstring。
   - v1 复刻仓库还有一版旧的 `analysis/build_resource_lib.py`，本仓库不复制它。
   - **本仓库不包含、不下载、不提供任何行情源。**
3. **校验**：库根必须有 `coverage.db`（产品判据只看它是不是文件），`stocks.json` /
   `calendar.json` / `bars/` / `daily/` 齐全。
4. **生成训练池**：`python tools\pool_build.py --lib <资源库> --out <pool.json>`。
5. **打包**：见下一节。

库内格式（回填 / 自建要照它写）：

- `bars/<code>.bin.z` 与 `daily/<code>.bin.z` 都是 `zlib.compress(payload, 6)`；
- `payload = b"YF5M" + <HHI ver=1,rsv=0,n> + n×12B 索引 + n×20B 数据`；
- 索引 `<III`：`(date, time, data_offset)`；数据 `<5f`：`(open, high, low, close, volume)`；
- 按 `(date, time)` 升序，`time = HH*100+MM`，日线 `time` 恒 0；
- 源包每根 22 字节 `<H4fI`（mk + OHLCV，`mk>>8` 为时、`mk&0xFF` 为分）。

更完整的口径见 `docs/04` §10 与 `tools/pack_build.py` 的模块 docstring。

## 怎么打包

`.jjspack` 是 PC 与 Android 共用的唯一数据载体（`adr/0017`）。格式真值：

| 项 | 值 |
|---|---|
| 魔数 | `JJSPACK1` |
| 文件头 | **160 字节**（`> 8sIIQ8I9Q32s`） |
| 段 | 文件头 / 交易日历 / 证券索引 / 数据区（每票日线块 + 5 分钟块） |
| 索引 | 每票一条定长记录（112 B；字段表见 `adr/0017` §5） |
| K 线 | 每根 **36 B** 定长（date / time / OHLCV / pre_close / trading_days） |
| 校验 | **整文件 sha256**（头里 `file_digest`，计算时该字段按 0 参与）+ **每块 CRC32** |
| 压缩 | 块内按日边界切 chunk，各自独立 zlib 流；级别固定 |

常量只在 `juejinshu/data/filepack.py` 定义一次；`adr/0017` 只写字段与语义，不复制数值。

```
python tools\pack_build.py --lib <资源库> --out <输出>.jjspack          # 全量
python tools\pack_build.py --lib <资源库> --codes sh600000,sz000001 --out .tmp_pack\one.jjspack
python tools\pack_build.py --lib <资源库> --since 2020-01-01 --out .tmp_pack\since.jjspack
python tools\pack_build.py --out <输出>.jjspack --resume                # 中断接着写
python tools\pack_build.py --out <输出>.jjspack --check                 # 只校验不写（含逐块 CRC）
python tools\pack_split.py --pack <输出>.jjspack --parts 5              # 发版分卷 + sha256 清单 + 合并说明
python tools\pack_split.py --pack <输出>.jjspack --verify               # 真合并一遍，比整包 sha256
python tools\pack_probe.py --pack <输出>.jjspack --sample 200 --scan    # 包内即复权价 + 21% 断言
python tools\pack_resume_check.py --codes 20                            # 断点续跑幂等（真杀进程）
```

- `--codes smoke` 打小规模池的 10 只冒烟包；
- 成功时同目录落 `<out>`、`<out>.sha256`（`sha256sum -c` 认的一行）、`<out>.txt`（中文摘要）；
- 坏包按错误码说清哪一段、哪个偏移、期望多少、实际多少（`adr/0017` §4）；
- 同一版库、同一批票、同一个 `--since`，两次打包除 `built_at` 与随它变的 `file_digest` 外
  逐字节一致；
- 生成物不进 git：缺省落 `.tmp_pack\`（`.gitignore` 的 `.tmp*` 覆盖）。

发版：GitHub Releases 单文件上限 2 GiB，**7.41 GB 的包分 5 卷**（实测每卷 1.38 GiB）+
`sha256` 清单 + 合并说明（`tools/pack_split.py`；按说明合并后的 sha256 与清单一致）；首装需约
**15 GB** 空闲（`adr/0022`）。装机三步：装 APK → 下载分卷并合并 → 系统文件选择器选包。

## 版本口径

对外版本 **1.0.0**，真值只有一处：`juejinshu/__init__.py` 的 `__version__`（唯一读取口
`juejinshu.version()`）。健康检查、快照、关于页、`--version` 四处都从那里取；关于页的静态首帧
写的是 `{{version}}` 占位符，由内核发出去之前替换，所以刷新不会闪出一个旧号。

下面这些数字**不是产品版本**，别拿来对发版号（逐条边界见 `docs/03` §4.1）：

- `pyproject.toml` 的 `0.0.0`：环境钉版本（uv/pip 与 `gate.py --lane doctor` 读它）；
- `.python-version` 的 `3.12`：解释器版本；
- `tools/**` 里的 `VERSION`：工具自己的版本；
- **格式版本**：分钟数据包 `JJSPACK1`（`1`，常量在 `juejinshu/data/filepack.py`）、
  存档包 manifest（`2.0.0`，只认主版本 2）——
  1.0.0 导出的存档包写的是 `2.0.0`，下一版照样读得回来；
- `android/**` 的 `versionName 0.6-embedded` / `versionCode 2`：APK 元数据，1.0.0 的对齐归票 16。

## 文档地图

| 文件 | 回答什么 |
|---|---|
| [`docs/00-需求基线.md`](docs/00-需求基线.md) | 产品做什么、不做什么、每条定义的出处、什么算「做完」 |
| [`docs/01-功能对照表.md`](docs/01-功能对照表.md) | v1 的每个功能在 v2 落在哪（常驻/右键/工具） |
| [`docs/02-界面规格.md`](docs/02-界面规格.md) | 四屏字段、尺寸、状态、日间/夜间 token、交互 |
| [`docs/05-测试框架.md`](docs/05-测试框架.md) | 车道、入口、判决口径、失败诊断包；**读数的家**（条数与耗时只在这里更新） |
| [`docs/06-体验启动.md`](docs/06-体验启动.md) | 一条命令跑起来：场景、自检、排障 |
| [`docs/12-发布检查单.md`](docs/12-发布检查单.md) | 签名包出门前必须成立的事，以及每一条由谁机械判 |
| [`docs/adr/`](docs/adr/) | 架构决策：`0017` 数据包格式、`0022` 首装门槛、`0024` 两端同发、`0026` 开源边界 |
| [`GLOSSARY.md`](GLOSSARY.md) | 术语：双盲、跨度、到期、结算、存档、数据包、主题、买卖点理由 |
| [`AGENTS.md`](AGENTS.md) | agent 在本仓库的干活规矩 |
| `design/ui-lab/index.html` | 可点的界面实验台（不是产品代码） |

## 与 v1、样本的关系

| | v1 | 样本（爆竹） | 本仓库 |
|---|---|---|---|
| 角色 | 行为与数据基准 | 只读逆向对象 | 第二版实现 |
| 栈 | Python 3.14 + Tkinter | Tauri + Vue | Python 内核 + **同一份界面**（PC 与 APK 共用） |
| 门 | 28 项 + 23 条 + 18 步 + 227 测试 | — | `accept_v0` 39 步 + 八条车道 + 文档断言 |

## 开发顺序（1.0.0 起 PC 与 APK 两端同发）

1. **界面只有一份**：`design/ui-lab` 里确认的那份就是产品界面，PC 与平板共用；不维护两套界面。
2. **两端同发**：1.0.0 同时交付 PC 与 Android APK（`adr/0024`）；安装包只装程序，行情走两端
   共用的 `.jjspack`（`adr/0017`、`adr/0022`）。
3. **接口先留好**：状态快照、事件、数据包、存档包、主题 token、控件编号在 PC 阶段定稿，
   平板阶段只接容器与触摸。

## 硬约束

1. **离线**：不连任何外部服务，无账号。
2. **功能不丢**：v1 保留的功能在 v2 必须能找到入口，以 `docs/01` 为准。
3. **口径不改**：交易、费用、T+1、跨度、存档字段、CSV 列一律照 v1。
4. **不发明数据**：界面上的统计项必须来自 v1 既有口径（例如不造「连胜」这种没有来源的指标）。

## 许可

- **代码与文档**：Apache License 2.0，全文见 [`LICENSE`](LICENSE)（含专利授权）；
  版权人与产品名见 [`NOTICE`](NOTICE)。
- **行情数据 / `.jjspack` / 训练存档**：不在本仓库，也不在 Apache-2.0 的授权范围内；
  由使用者自行准备或安装。数据边界与可复现性的承诺范围见
  [`docs/adr/0026-开源自建库与数据不入库.md`](docs/adr/0026-开源自建库与数据不入库.md)。
- **第三方依赖**（pytest / websockets / numpy 等）各按自己的许可分发，本仓库不 vendoring。

<!-- recent:begin -->
## 最近更新

> 本块由 `home\tools\repo-front\repo_front.py` 生成：每次合并/推送前重跑一次，**别手改**（手改会被下次生成覆盖）。

| 日期 | 提交 | 变化 |
|---|---|---|
| 2026-12-06 | `c5e1377` | v0: backlog 记一条（设置·数据的「资源库路径」在 APK 上印成数据包路径 · 0 B） |
| 2026-12-06 | `ad9b857` | 24: 设置·数据新增「删除数据包」（data.remove_pack：先确认、只删本机那份、非空闲拒绝）+ APK 重出并装上平板 |
| 2026-12-05 | `7b44ab8` | v0: 收口记两条（LayoutCount 那条约一半会红的实测 / 合并门在「已含 tip」的 --no-ff 合并不跑门） |
| 2026-12-05 | `af68c0e` | 评审 R1: full 的全量那一步也吃长兜底（1800 s）—— 收口实测 600 s 掐断，用例一条没红 |
| 2026-12-05 | `98093c5` | merge: 评审 R1 修复（ADR-0027 / 钩子 fail-closed / 生成物可携带 / 排除数防空转） |
| 2026-12-05 | `b498afd` | 评审 R1: docs/05 指向 adr/0027（改判据先看那一页） |
<!-- recent:end -->

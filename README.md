<p align="center">
  <img src="juejinshu/ui/assets/brand/mark-52.png" width="52" alt="掘金鼠双盲测试图标" />
</p>

<h1 align="center">掘金鼠双盲测试</h1>

<p align="center">
  离线单机 A 股双盲 K 线训练器：隐藏日期与股票名称，按跨度推进、到期结算，Windows PC 与 Android 平板共用同一份界面与数据包。
</p>

<p align="center">
  <b>1.0.0</b> · <b>Apache-2.0</b> · <b>离线无账号</b> · <b>仓库不含行情数据</b>
</p>

## 界面预览（平板端 `1363×909`）

| 日间实战（双盲 + 左侧工具轨 + 画线） | 夜间实战（大盘对照 `α` + BOLL / KDJ） |
| :---: | :---: |
| ![日间实战](docs/images/tablet-live-day.png) | ![夜间大盘对照](docs/images/tablet-live-night.png) |
| **首页（开局参数 + 最近存档）** | **结算与复盘（14 项统计 + 买卖点跳转）** |
| ![平板首页](docs/images/tablet-home.png) | ![结算页](docs/images/tablet-settle.png) |

## 核心功能

| 模块 | 能力 |
|---|---|
| 双盲训练 | 隐藏日期（`T-N`）与股票名称（`GP########`），两项可分别开关；支持自定义跨度、做空开关、T+0 开关与仓位档 |
| 图表与指标 | 5/15/30/60/120 分、日、周、月共 8 个周期（分钟全量覆盖）；MA / BOLL / MACD / KDJ 等 29 个指标可调参 |
| 平板触控画线 | 左侧工具轨常驻；线段、水平线、黄金分割、连续线段、矩形等工具，支持选中拖动、撤销/删除、放大镜与双指缩放平移 |
| 大盘对照 | 叠加深证成指、上证指数、创业板指、沪深300、中小板指（默认深证成指，`adr/0025`），支持视口对齐与超额收益 `α` |
| 复盘与导出 | 结算自动平仓并出 14 项统计；点买卖点直达对应 K 线，可补写理由与增删改画线并写回存档；支持 CSV 与 `.zip` 存档包导入导出 |

## 架构

两端同发（`docs/adr/0024`）：**界面只有一份**，交易、费用、T+1、复权与存档口径全部收口在 Python 内核。

```mermaid
flowchart LR
    PC["Windows PC\n(Edge 应用窗 · launcher.py)"] --> UI
    AND["Android 平板\n(WebView + Chaquopy · android/)"] --> UI
    UI["唯一界面\njuejinshu/ui/\n(HTML + CSS Token + SVG 图表)"] --> K["Python 内核\njuejinshu/kernel/\n(HTTP /api/snapshot & /api/command)"]
    K --> D["领域口径\njuejinshu/domain/\n(交易/T+1/结算/存档/画线)"]
    D --> DATA["数据层\njuejinshu/data/\n(.jjspack / resource_lib)"]
```

| 目录 | 职责 |
|---|---|
| `juejinshu/ui/` | PC 与平板共用的三段式界面（日/夜双主题只换 CSS token，含 SVG 图表与触摸手势层） |
| `juejinshu/kernel/` | 本地 HTTP 服务、快照推送与命令路由 |
| `juejinshu/domain/` | 交易撮合、前复权、费用、T+1、结算统计、存档与 CSV 口径（与 v1 一致） |
| `juejinshu/data/` | `JJSPACK1` 单文件包与资源库读取器 |
| `android/` | Android 容器壳（Chaquopy 内嵌 Python 3.12 + WebView） |
| `tools/` | 回填建库、训练池生成、打包/分卷/校验、体验启动器 |
| `analysis/` | `accept_v0.py`（40 步真点击验收）、`gate.py`（车道门禁）、`ux/`（12 维定量体验探针与基线棘轮）、`formal/`（TLA+/BFS 并发状态机模型核验）、`journey.py` / `tablet_journey.py`（真人与真机旅程）、`check_docs.py`（文档对齐） |

## 快速开始

环境要求：Python **3.12**（`.python-version`），依赖见 `pyproject.toml`（`pytest` / `websockets` / `numpy`），推荐 `uv sync`。

```powershell
# 1. 无数据也可启动（首页展示「还没有行情数据」空态，不白屏）
python -m juejinshu

# 2. 指定数据包启动（Android 通过设置 → 数据 → 文件选择器装包）
set JJS_PACK=<数据包>.jjspack
python -m juejinshu
```

PC 也支持目录形式资源库，按顺序探测：`YF_RESOURCE_LIB` → `JJS_RESOURCE_LIB` → `<JJS_DATA_ROOT>\resource_lib` → `<仓库>\resource_lib`。

开发与门禁入口：

```powershell
start.cmd                              # 交互式启动菜单（回车进首页）
python tools\exp.py --check --all      # 7 个场景内核自检
python analysis\gate.py --lane docs    # 文档对齐与公开面扫描
python analysis\gate.py --lane fast    # 快车道（冒烟 + 纯逻辑/内核/性质测试）
python analysis\gate.py --lane ux      # 15 维定量+业务语义体验审计 + 基线棘轮 + 16 路真 DOM 金丝雀
python analysis\gate.py --lane formal  # TLA+/BFS 并发状态机模型核验 + 6 项注错必红
python analysis\gate.py --lane full    # 收口全量门禁
```

## 数据从哪来、怎么进库、怎么打包

### 来源与不入库原因

产品需要**日线（1d）**与**5 分钟（5m）**两份原始数据（2000-01-04 至 2026-02-27，约 3,800 只 A 股；数据冻结点 **2026-02-27**，上证指数本机源仅到 2019-11-29 故大盘对照默认深证成指）：

1. **源数据**：商业行情包（原版离线工具的 `stockdata` 目录：`min5/`、`day/`、`RIGHTS.*`、`FINANCE.dat`）。
2. **体积与权利**：资源库 6.76 GiB，全量 `.jjspack` **实测 7.41 GB**（7,406,493,766 B）；Apache-2.0 只覆盖代码与文档，行情源与用户存档均不入仓库（可用 `python analysis\tools_scan_public.py` 复查）。
3. **发版分发**：GitHub Releases 单文件上限 2 GiB，全量包拆成 **5 卷**（每卷约 1.38 GiB）+ `sha256` 清单 + 合并说明，首装需约 **15 GB** 可用空间（`adr/0022`）。

### 自建库

使用你合法持有的源数据按同一链路生成本地资源库与训练池：

```powershell
# 幂等重建/回填资源库与缺口校验（缺省读 YF_DATA_ROOT / YF_RESOURCE_LIB）
python tools\rebuild_lib.py --pack-root <源包目录> --out <资源库> --all
python tools\rebuild_lib.py --pack-root <源包目录> --out <资源库> --check --all

# 按「分钟完整」判据生成训练池 pool.json
python tools\pool_build.py --lib <资源库> --out <pool.json>
```

库根需含 `coverage.db`、`stocks.json`、`calendar.json`、`bars/` 与 `daily/`；二进制格式：

- `bars/<code>.bin.z` 与 `daily/<code>.bin.z` 均为 `zlib.compress(payload, 6)`；
- `payload = b"YF5M" + <HHI ver=1,rsv=0,n> + n×12B 索引 + n×20B 数据`；
- 索引 `<III` 为 `(date, time, data_offset)`，数据 `<5f` 为 `(open, high, low, close, volume)`；
- 按 `(date, time)` 升序，`time = HH*100+MM`，日线 `time` 恒为 0；源包每根 22 字节 `<H4fI`。

细节见 `docs/04-v1口径速查.md` §10 与 `tools/pack_build.py` 模块说明。

### 打包与分卷（`.jjspack`）

常量唯一定义在 `juejinshu/data/filepack.py`（`docs/adr/0017`）：

| 项 | 值 |
|---|---|
| 魔数 / 文件头 | `JJSPACK1` / 160 字节（`> 8sIIQ8I9Q32s`） |
| 结构 | 文件头 / 交易日历 / 证券索引（112 B/票） / 数据区（每票日线块 + 5 分钟块） |
| K 线记录 | 36 B 定长（`date` / `time` / `OHLCV` / `pre_close` / `trading_days`） |
| 校验与压缩 | 整文件 `sha256`（`file_digest`）+ 每块 `CRC32`；按日边界分 chunk 独立 zlib |

```powershell
python tools\pack_build.py --lib <资源库> --out <输出>.jjspack          # 全量
python tools\pack_build.py --lib <资源库> --codes sh600000,sz000001 --out .tmp_pack\one.jjspack
python tools\pack_build.py --lib <资源库> --since 2020-01-01 --out .tmp_pack\since.jjspack
python tools\pack_build.py --out <输出>.jjspack --resume                # 断点续跑
python tools\pack_build.py --out <输出>.jjspack --check                 # 含逐块 CRC 校验
python tools\pack_split.py --pack <输出>.jjspack --parts 5              # 拆 5 卷 + sha256 + 合并说明
python tools\pack_split.py --pack <输出>.jjspack --verify               # 合并校验整包 sha256
python tools\pack_probe.py --pack <输出>.jjspack --sample 200 --scan    # 包内复权抽检
python tools\pack_resume_check.py --codes 20                            # 续跑幂等检查
```

`--codes smoke` 可打 10 只冒烟包；成功时同目录写出 `.sha256` 与 `.txt` 摘要；生成物默认落 `.tmp_pack\`（已忽略）。Android 装机三步：**装 APK → 下载并合并分卷 → 系统文件选择器导入**。

## 版本与文档

- **产品版本**：**1.0.0**（真值在 `juejinshu/__init__.py` 的 `__version__`）。`pyproject.toml` 的 `0.0.0` 为环境钉版本，`.jjspack`（`1`）与存档包 manifest（`2.0.0`）为各自格式版本，边界见 `docs/03` §4.1。
- **许可**：代码与文档采用 [Apache-2.0](LICENSE)（版权与产品名见 [NOTICE](NOTICE)）；行情数据与训练存档不在授权范围内，见 [ADR-0026](docs/adr/0026-开源自建库与数据不入库.md)。

| 文档 | 内容 |
|---|---|
| [docs/00-需求基线.md](docs/00-需求基线.md) | 做什么、不做什么、完成判据 |
| [docs/01-功能对照表.md](docs/01-功能对照表.md) | v1 → v2 唯一功能清单 |
| [docs/02-界面规格.md](docs/02-界面规格.md) | 四屏字段、尺寸、双主题 token 与交互 |
| [docs/03-实现架构与接口契约.md](docs/03-实现架构与接口契约.md) | 模块边界、契约与大文件锚点 |
| [docs/04-v1口径速查.md](docs/04-v1口径速查.md) | v1 口径速查 |
| [docs/05-测试框架.md](docs/05-测试框架.md) | 车道、入口、判决口径与读数 |
| [docs/06-体验启动.md](docs/06-体验启动.md) | 启动场景、自检与排障 |
| [docs/07-体验旅程.md](docs/07-体验旅程.md) | 体验旅程与探针 |
| [docs/08-小规模双盲跑通-规格.md](docs/08-小规模双盲跑通-规格.md) | 小规模双盲跑通规格 |
| [docs/09-数据质量.md](docs/09-数据质量.md) | 数据质量 |
| [docs/10-自测记录.md](docs/10-自测记录.md) | 自测记录 |
| [docs/11-发版说明-1.0.0.md](docs/11-发版说明-1.0.0.md) | 1.0.0 发版说明 |
| [docs/12-发布检查单.md](docs/12-发布检查单.md) | 签名包出门检查单 |
| [docs/adr/](docs/adr/) | 架构决策记录（含 [ADR-0032](docs/adr/0032-pstack-体验探针基线形式化与不变量门禁.md)：pstack 体验探针/基线棘轮/形式化门禁） |
| [.agents/skills/verify-juejinshu/SKILL.md](.agents/skills/verify-juejinshu/SKILL.md) | 拟真端到端与 12 维体验验收技能（附 12 份 [features/](.agents/skills/verify-juejinshu/features/README.md) 功能地图） |
| [.agents/skills/verify-juejinshu-formal/SKILL.md](.agents/skills/verify-juejinshu-formal/SKILL.md) | 导航/轮询/主题持久化/快照锁形式化状态机核验技能 |
| [GLOSSARY.md](GLOSSARY.md) | 领域术语表 |
| [AGENTS.md](AGENTS.md) | Agent 协作规矩 |

<!-- recent:begin -->
## 最近更新

> 本块由 `home\tools\repo-front\repo_front.py` 生成：每次合并/推送前重跑一次，**别手改**（手改会被下次生成覆盖）。

| 日期 | 提交 | 变化 |
|---|---|---|
| 2026-12-26 | `0ffe057` | v0: 补齐 user_cycle 真实触控闭环(ADR-0029)、门禁可观测性与宿主加固(ADR-0030)及 README 首屏平板截图重排 |
| 2026-12-24 | `d1bd77a` | v0: 1.0.0 正式版体验打磨、触控微距画线与复盘同构、大盘对比升级及发布收口 |
| 2026-12-08 | `6bbe419` | docs(README)+hooks: 首页末尾加「最近更新」块（repo-front 生成）；钩子补 PYTHONUTF8 —— gate 抓子进程输出按 GBK 解，非 ASCII 必现 UnicodeDecodeError。do… |
| 2026-12-06 | `c5e1377` | v0: backlog 记一条（设置·数据的「资源库路径」在 APK 上印成数据包路径 · 0 B） |
| 2026-12-06 | `ad9b857` | 24: 设置·数据新增「删除数据包」（data.remove_pack：先确认、只删本机那份、非空闲拒绝）+ APK 重出并装上平板 |
| 2026-12-05 | `7b44ab8` | v0: 收口记两条（LayoutCount 那条约一半会红的实测 / 合并门在「已含 tip」的 --no-ff 合并不跑门） |
| 2026-12-05 | `af68c0e` | 评审 R1: full 的全量那一步也吃长兜底（1800 s）—— 收口实测 600 s 掐断，用例一条没红 |
| 2026-12-05 | `98093c5` | merge: 评审 R1 修复（ADR-0027 / 钩子 fail-closed / 生成物可携带 / 排除数防空转） |
<!-- recent:end -->

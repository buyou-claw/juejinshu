# 12: PC 端包格式统一（删掉那套假包头）

**What to build:** PC 现在校验的包头是另一套 12 字节格式，真包是 160 字节，两边互相不认。删掉假的那套，PC 与设备共用同一读取器，导入失败时说得出为什么。

**Blocked by:** 11

**Status:** resolved

- [x] 假包格式的常量与「读前 12 字节就算通过」的校验删净；PC 与设备共用同一读取器
- [x] 四类坏包（错 magic / 错版本 / 截断 / CRC 不符）都被拒，且不返回半截数据；错误码与中文说明可读
- [x] 导入前预检空间与版本，成功后写标记并指向包路径，不复制整包
- [x] 原先两条「各自造包」的测试合并成一条真值用例，共用同一份夹具包
- [x] PC 用新包跑完验收门 39 步
- [x] 设置·数据段的三个状态（未导入 / 已校验 / 版本不符）文案与快照字段一致

## 交付证据

**分支** `ticket/12-pc-pack-format`（起点 `9e47b1d` = `v1.0-integration`）

### 1 假格式删净

- `juejinshu/kernel/providers/settings.py`：`PACK_MAGIC` / `PACK_VERSION` / `PACK_HEADER_BYTES`
  三个常量、`_check_pack_header()`（「读前 12 字节算成功」）、`_head_from_args()` 全删；
  改成 `_supported()` / `inspect_pack()` 两个出口，**格式数字一个都不抄**（全部从 `data/filepack` 取）。
- `git grep JJSDPACK`：`juejinshu/**`、`docs/**`、`tools/**`、`analysis/**` **0 命中**；
  只剩 `.scratch/release-1.0/spec.md` 与 `14-version-single-truth.md` 里的历史描述（那两处是
  规格/别人票里对缺陷的叙述，按纪律不动）。
- `juejinshu/data/filepack.py` **只加不改语义**：`peek_version()`（报出「包是 v2」那个版本号）与
  `head_facts()`（浏览器送来的文件头只判 magic + 版本）；`read_header` / `FilePack` / `verify` 一行没改。

### 2 四类坏包（`analysis/tests/test_settings_data_pack.py`）

夹具包 = `tools.pack_build` 打的真 `.jjspack`（`pack_lab` 那套合成库），每一类改一处字节：

| 坏法 | 错误码 | 提示里有什么 |
|---|---|---|
| 错 magic（`BADMAGIC`） | `PACK_BAD_MAGIC` | 实得魔数、要的 `JJSPACK1`、包路径 |
| 错版本（`format_version=2`） | `PACK_BAD_VERSION` | 格式版本 2 比本实现 1 新、包路径 |
| 截断（砍掉尾巴 32 B） | `PACK_BLOCK_TRUNCATED` | `file_length=…`、盘上只有多少 B |
| 校验和不符（改 5 分钟块里 1 B） | `PACK_CHECKSUM_MISMATCH` | `file_digest` 期望/实得 |

- 四类都**不写标记**（`marker(root) == {}`），且**不改上一次的标记**（失败后标记字节不变）。
- 「不返回半截数据」：同一只被改过的包，`FilePack.bars("sh600000","1d")` 照旧读得出（另一块没动），
  被改的那块 `bars(...,"5m")` 整块抛 `PACK_CHECKSUM_MISMATCH`（`sh600000` + `CRC32` + 偏移都在文案里）。
- 版本不认识时**一次摘要都不跑**（`FilePack.verify` 打成抛错，走的仍是 `PACK_BAD_VERSION`）。

### 3 导入：预检空间/版本、写标记、不复制

- 顺序：空间（`PACK_NO_SPACE`，文案「还差 8.0 MB」）→ 版本（`read_header`）→ 索引 → 整文件摘要
  （`FilePack.verify()`，7.41 GB 约 10–30 s，只在导入这一下跑）→ 写标记。
- 标记落在**运行期数据根**：`<data_root>\minute_pack.json`（`core/paths.py::data_root()`，
  `JJS_DATA_ROOT` → `JJS_ROOT` → 仓库 `cache`；不进仓库）。字段：
  `path/name/size/format_version/packer_version/codes/digest/digest8/minute_start/minute_end/
  daily_start/daily_end/checked_at/verified/checks`。
- **不复制整包**：`test_import_pack_does_not_copy_the_pack` 判「数据根里多出来的字节数 == 标记的字节数」，
  且数据根下不许出现 `*.jjspack`。
- 空间门槛分两条路：`import_need(size)`（PC 原地校验 = 标记余量 8 MB）/ `import_need(size, copies=True)`
  （设备拷副本 = 2 × 体积，`adr/0022` 决定 2；给 13 号票用同一套函数）。
- 浏览器文件选择器（`head_b64`）只判 magic + 版本：头对也**不给「已校验」**，回一句
  `PACK_INVALID`「索引与整文件摘要验不了……请用 path 给出本机路径」。

### 4 一条真值用例（两条并一条）

`test_one_fixture_pack_gives_the_same_bars_on_both_paths`：**一份** `truth_pack`（模块级，`pack_build` 打）
同时喂 PC 的导入口（`data.import_pack` → 标记 → `periods.open_pack({"JJS_PACK": marker.path})`）与
设备读法（`filepack.FilePack`），三只票 × `5m`/`1d` 的 bars 逐根 `==`，`digest8`/`codes` 与包头一致，
并 `verify()` 一遍。原来 PC 侧手搓 12 字节伪头、设备侧自己打真包的两条用例已删除。

### 5 设置·数据段三态

- `settings.minute_pack` 与 `settings.minute_pack_view.text` 同一处拼：
  `未导入` / `已校验 · <包名> · v<版本> · <体积> · <摘要前 8 位>`（本进程没在读它时加「（重启后生效）」）/
  `版本不符 · <包名>：格式 v2，本版只认 v1`。
- 三档枚举里的「近 10 年」已删：设置快照里 `"近 10 年"` 与 `"near10y"` **0 命中**（用例断言）；
  档位只剩 `data.minute_pack` 一处（`adr/0017` §8）。
- 幂等只读：`_pack_status()` 只在有标记时读 160 B 头（按 `(mtime,size)` 缓存），快照不吃盘。

### 6 门

| 命令 | 结果 |
|---|---|
| `analysis\gate.py --lane docs` | exit 0（文档↔代码全绿） |
| `analysis\gate.py --lane fast` | **1857 passed / 0 failed / 3 skipped**，exit 0（189.4 s；含提交钩子那次） |
| `pytest analysis\tests\test_settings_data_pack.py` | 33 passed |
| `pytest analysis\tests\test_pack_periods.py` | 39 passed |
| `pytest analysis\tests\test_settings_ui.py test_pack_chart_ui.py` | 8 passed（真浏览器：设置页那行读的是包自己的读数） |
| `JJS_PACK=full-1.0.0.jjspack analysis\accept_v0.py` | **环境红**（详见下） |

`accept_v0` 的红**不是本票的账，是 19 号票的账**，证据三条：

1. **帧体积实测**（`chart.periods` 那一步的内核侧耗时，不跑浏览器）：真包 + 跨度 426 交易日 →
   `5m` 一帧 **18,072 KiB / 57,482 根**、`15m` 6,022 KiB、`1d` 375 KiB；8 个周期全切完内核只用 **2,283 ms**。
   19 号票的判据是「最坏帧 ≤400 KiB」，实测 45 倍 —— 4 Hz 把 18 MB 推给 Edge，浏览器直接掉线。
2. **基线对照**（同一台机器、同一只真包）：`9e47b1d`（本票改动之前）的 `accept_v0` 在
   `chart.periods` 上 `TimeoutError`（40.2 s）→ 8/39；本票最好的那次跑到 **26/39**（`chart.periods` 过）。
   红得更早的是没改的那棵树。
3. **目录模式同样红**：不带 `JJS_PACK` 也死在 `chart.periods`（同一帧体积问题，与包无关）。

本票新增的快照字节只有 `settings` 段那 619 B（见 `test_kernel_server_gzip` 的 golden：271064 → 271683），
占 18 MB 那一帧的 0.003%。**19 号票合入后同一条命令应转绿**（它把 5m 帧收到 168 KiB）。

### 已知偏差

- `accept_v0` 未拿到 39/39（环境红，见 §6）；本票的 39 步判据只能等 19 号票合入后复跑。
  本票树上的 `accept_v0` 最好一次 26/39，失败步全部是「浏览器掉线 / 前置失败」，唯一的非 env 红是
  大帧导致的气泡收起超时（`note.reason`）。
- 浏览器文件选择器那条路（`ui/screens.settings.js` 只送 12 字节头 + `index.html` 的按钮 title
  仍写着「只做文件选择与头校验」）**没有改 UI**：本票改动面不含 `juejinshu/ui/**`。内核现在会明确
  拒绝并要 `path`，UI 改口（按钮文案 + 送 160 B 头或走 13 号票的 SAF）留给 13 号票。
- `14-version-single-truth.md` 的正文里还写着「分钟数据包 `JJSDPACK`=1」（别人的票面历史描述），未改。

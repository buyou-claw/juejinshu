# 12: 设置、调色与数据包入口

**What to build:** 设置四段（外观/训练/数据/关于）可用：改默认参数、改主题与调色并持久化、看资源库路径、选择导入分钟数据包（PC 端只做文件选择与校验，平板包格式本期不实现）。

**Blocked by:** 04

**Status:** resolved

- [x] 设置里的默认参数下一局生效，不影响已开局
- [x] 调色 8 色 + 圆角 + 字号，日间/夜间各存一套；重置恢复默认；坏 JSON 回退不崩
- [x] 主题文件可导出/导入，导入前校验 schema
- [x] 数据段显示资源库路径与大小、存档目录、数据包状态
- [x] 数据包导入在 PC 上能选文件并校验；未支持的包格式给明确提示而非静默失败

## 交付证据（2026-11-21）

分支 `ticket/12-settings-theme`（起点 `8de5816`，收工前合并 `v0-integration`
两批：票 03 数据层 `f74865b`、票 04 开局与实战屏 `6990f87`）。
`python analysis\run_tests.py` → **444 passed, 1 skipped**（合并后全量，97.78s）。

### 命令行为表（一条一行）

| 命令 | 行为 |
|---|---|
| `settings.update {section:"training", values}` | 严格校验 15 个 v1 字段名 → `cache/config.json` 原子写 → `ctx.settings` 换新 → 快照 `settings` 与 `start` 立刻反映；坏值/坏字段/坏段一律 `BAD_SETTINGS`（中文），一个字节都不写；已在训练中也不动当前局 |
| `settings.update {section:"appearance", values}` | 只收 `theme` / `font_scale` → 写 `cache/theme.json`（走同一个 `theme.set_tokens`），其余键 `BAD_SETTINGS` |
| `settings.update {section:"data"/"about"}` | `BAD_SETTINGS`「这一段没有可改的项」（两段只有只读行） |
| `theme.toggle` | 日 ⇄ 夜，只换 `theme` 名（两套 token 各自不动），写 `cache/theme.json` |
| `theme.set {theme?, tokens?}` | 只认 8 个界面色 + `radius` + `fontScale`；给 `theme` 就顺带切过去；坏色值/超范围**只丢那一条**；`ma*` 与未登记键进 `ignored` 并记一条 `[WARN]`（`docs/02` §1 固定不可调） |
| `theme.reset` | 两套 token 回 `docs/02` §10 的内置默认并落盘 |
| `theme.export {path?}` | 写一份 schema 1 文件；不传 `path` → `<JJS_ROOT>\theme.export.json`（快照里 `settings.theme_export_default` 告诉界面往哪写） |
| `theme.import {path?\|text?}` | 先校验 `schema==1` + 键集（多一个不明键也拒）→ 通过才替换并落盘；坏 JSON / 坏色值 / 坏 schema / 找不到文件 → `INVALID_THEME` + 中文，现有主题一个字节不动 |
| `data.import_pack {path?\|head_b64?,name?,bytes?}` | 只读前 12 字节：`JJSDPACK`(8) + 版本(u16 LE) + 头长(u16 LE)；通过记 `<JJS_ROOT>\minute_pack.json`（设置页显示「已校验：文件名」），不通过 `PACK_INVALID` + 中文且提示里带「支持的只有 JJSDPACK v1」 |

### 「改设置不影响当前局」这条测试的状态

`analysis/tests/test_settings_update.py::test_settings_change_does_not_touch_the_running_session`
**现在是 skip（原因变了，是环境不是实现）**：

- 合并 **票 04 之前**：`train.start` 是 `NOT_IMPLEMENTED` → 走第一条退让；
- 合并 **票 04 之后**（本分支当前状态）：`train.start` 已经有实现，但本机没有行情资源库，
  开局报 `RESOURCE_MISSING` →
  `SKIPPED … 开局起不来（RESOURCE_MISSING: 找不到行情资源库…）：这台机器没有行情资源库，留给 accept_v0 / 有真库的机器跑；断言保持原样`

也就是说：**这条断言没删、没弱化**，在装资源库的机器（`YF_RESOURCE_LIB`）与 `accept_v0` 上会真跑。
它验的是：开局 → 改 `initial_cash` → `account.cash`/`equity`/整个 `session` 都不变、`start.cash` 变。

### 15 个 `settings.field` 名核对

`docs/03` §6 的定稿表由测试现场解析（不从实现反推），DOM 必须**逐字相等**：

```
initial_cash span_days fee_rate allow_short allow_t0 price_limit pool_filter
keep_lines set_stop_on_buy theme font_scale resource_path minute_pack records_dir version
```

✅ 15/15 对齐；票 02 留下的三个错名字已改：
`random_pool → pool_filter`、`keep_drawings → keep_lines`、`auto_stop → set_stop_on_buy`
（DOM + `app.js` 渲染表 + `screens.settings.js` 都改了，`test_shell_ids.py` 仍绿）。

### 关于页键表

`docs/03` §6 的 12 组逐组落到 `#about-keys [data-keys]`：
`B` `M` `X` `C` `H` `N·Space` `A` `1·2·4` `←·→` `Enter` `Esc` `Ctrl+S`（票 02 只落了 10 组，
缺的 `N·Space` / `←·→` / `Ctrl+S` 已补，键名按组展开写在 `<kbd>` 里）。
版本号读 `juejinshu.__version__`（走快照 `settings.version`，DOM 默认值只是占位）；
另补数据来源（照 `GLOSSARY` 的 0.4 GB / 6.1 GB）与许可免责（不写作者信息）。

### 真窗口自测（`analysis/uiapp.py`，真内核 + headless Edge）

```
① 冷启动 → phase= idle | settings.initial_cash= 100000.0 | theme= day
   数据段 → …\resource_lib · 4.0 KB | minute_pack= 未导入 | records_dir= …\run\records
② 改设置 + 切主题 + 调色 → settings.initial_cash= 50000.0 | start.cash= 50000.0
   | theme= night | night.accent= #22cc88
   body[data-theme]= night | --accent= #22cc88
③ 坏数据包 → PACK_INVALID | 不认识的数据包格式；支持的只有 JJSDPACK v1（文件头 12 字节）
   落盘 → cache/config.json= 50000.0 | cache/theme.json= #22cc88
④ 内核已关（浏览器 profile 是新的）→ 重起同一 JJS_ROOT …
   重起后 → body[data-theme]= night | --accent= #22cc88 | settings.initial_cash= 50000.0 | theme= night
```

第 ④ 步是关键：新 profile 的 localStorage 是空的，主题与调色能回来只可能来自
`cache/theme.json`（`analysis/tests/test_settings_ui.py::test_theme_and_accent_survive_kernel_restart`
把这条钉成断言）。

### 新增/改动的测试

| 文件 | 盯什么 |
|---|---|
| `analysis/tests/test_settings_fields.py` | 15 个定稿名（DOM == 文档）、三个错名字消失、训练段 9 个中文标签在、关于页 12 组键 |
| `analysis/tests/test_settings_update.py` | 落盘/重启/坏值不写/全成或全不成/坏 config.json 逐字段回退 + 日志/不动当前局（skip） |
| `analysis/tests/test_theme_commands.py` | 五条命令 + `ma*` 改不动（有日志）+ 两主题各一套 + 坏 theme.json 回退 + 导入坏文件不动现有主题 |
| `analysis/tests/test_settings_data_pack.py` | 三个数（路径/体积/包状态）与 `data` 分区一致、体积缓存、头校验两条路、错误码与文案、导出能力位 |
| `analysis/tests/test_settings_ui.py` | 真窗口：显示真值、改设置重起仍在、主题+调色重起仍在、导入主题生效、坏包不静默、导出置灰有原因 |

```
$ python analysis\run_tests.py
444 passed, 1 skipped in 97.78s          # 合并票 03 + 票 04 之后的全量

$ python analysis\run_tests.py analysis/tests/test_settings_fields.py analysis/tests/test_settings_update.py \
    analysis/tests/test_theme_commands.py analysis/tests/test_settings_data_pack.py -q
82 passed, 1 skipped in 1.19s           # 域层快测（不起浏览器）

$ python analysis\run_tests.py analysis/tests/test_settings_ui.py -q
7 passed in 18.57s                      # 真窗口
```

### 偏离契约 / 契约洞（逐条）

1. **错误码：票面写 `THEME_INVALID`，实现用 `INVALID_THEME`。** 票 01 的 `core/errors.py`
   `DEFAULT_TEXTS` 与 `test_core_theme.py` 都已经把 `INVALID_THEME` 钉住，且这两个文件
   不在本票可改范围 → 按现有码走，票面的写法按笔误处理。**要统一请票 14/文档改口径。**
2. **`theme.json` 里没有均线色，`theme.set` 的"不生效"靠忽略 + 日志兜底。** 契约只列了
   8 色 + `radius` + `fontScale`，所以 `ma5/ma10/ma20` 根本没有落点；`theme.set` 收到这些键
   不报错、不落盘，只在 `app.log` 记一条 `[WARN] theme.set 忽略不可调的键：ma5`。
   红涨绿跌同理：`up`/`down` 的**色值**可调（`docs/02` §10 就在 token 里），**语义**固定。
3. **`theme.set` 的坏值取舍：单条丢弃、不整段失败。** 调色面板是一条条滑杆/取色器，
   一条坏值不该把另外七条也废掉；`settings.update` 相反（全成或全不成）。两处口径不同，
   写在这里免得后来人以为是 bug。
4. **`theme.import` / `data.import_pack` 多接一个 `text` / `head_b64` 入参。** 浏览器里的
   `<input type=file>` 拿不到本机路径，所以界面上传的是**内容**（主题 JSON 全文 / 前 12 字节
   base64）；`path` 仍然照契约保留给门与命令行。命令清单（`docs/03` §5）没变，只是 args 多一个可选键
   —— 属于「字段只增不改」。
5. **`settings` 分区扩了只读键（§7 的 `/* 15 项 + 分段元数据 */` 之外）**：
   `font_scale_label`、`resource_bytes`、`resource_size`、`minute_pack_view`、
   `pack_export {available,reason}`、`pack_import {formats,header_bytes}`、
   `theme_export_default`。界面靠它们渲染数据段与置灰原因；不加这些就得让界面自己算口径。
6. **provider 跨分区读 `data`。** 设置页要显示资源库路径/包状态，而 `data` 分区归票 03；
   本票在 `providers/settings.py` 里 `from . import home` 调它的 `build(ctx)["data"]`（只读、
   带 try/except 兜底）。`api.py`（票 01 的）没有「把已拼好的分区交给后面的 provider」的口子
   —— 这是契约洞，**建议下一版给 provider 传 `snapshot-so-far`**，别让每票都去 import 别人的 build。
7. **`data.import_pack` 的落地物是 `cache/minute_pack.json` 而不是真的换数据源。**
   票面写明「PC 只做文件选择 + 头校验」，包格式与替换归平板阶段（`adr/0004`）；
   所以校验通过只记一笔账 + 设置页显示「已校验：文件名」，不改 `data.minute_pack`（那是票 03 的地盘）。
8. **`analysis/tests/test_kernel_bridge.py` 动了 7 行（本票可改范围之外）。** 它断言「清单里
   每条命令都还没人接」；票 12 一挂 `bridge.register()` 就必然变红（票 04/09/11 落地时同样会红）。
   改成：**已经有人接的命令跳过**，没人接的仍旧断言 `NOT_IMPLEMENTED` —— 语义不变，门不再假红。
9. **`settings.field.theme` / `settings.field.font_scale` 走 `theme.toggle` / `theme.set`，
   不走 `settings.update {section:"appearance"}`。** 这两个控件是票 02 接的顶栏同款行为，
   留一条路更省事；外观段的 `settings.update` 仍然可用并有测试覆盖（两条路最后都落到
   `theme.json` 的同一份 schema）。

### 提交

```
12: 设置读写与主题五命令的内核侧     （config / theme / providers.settings / test_kernel_bridge）
12: 设置屏四段与数据包入口（界面侧） （index.html / screens.settings.js / app.js / styles.css）
12: 票 12 的测试（设置 / 主题 / 数据包，域层快测 + 真窗口）
12: 票面勾选与交付证据               （本文件）
Merge branch 'v0-integration'        （票 04 开局与实战屏；冲突只在 test_kernel_bridge，
                                     取集成分支那版「有人接就 return」——与本票的 skip 同义且更干净）
12: 交付证据按合并后的实测数字更新    （444 passed / 1 skipped）
```

**没 push**（`docs/03` §12：推送要人点头）。

## 收票（2026-11-21，合入 `v0-integration`）

- 分支 `ticket/12-settings-theme`（`0f6c997`）→ 集成分支 **`7402d5e`**
  （`merge: 12 设置、调色与数据包入口（theme 五命令 / settings.update / 包导入校验）`，**零冲突**）
- `python analysis\run_tests.py` → **444 passed, 1 skipped**（skip 理由：本机无资源库 → `RESOURCE_MISSING`；`accept_v0` 上真跑）
- theme.toggle/set/reset/export/import + settings.update + data.import_pack 六条命令行为见票面表
- 真窗口：改 initial_cash=50000 / 夜间 / 强调色 #22cc88 → 重起内核后仍保持
- 15 个 settings.field 名逐字对齐 `docs/03` §6；12 组键表补齐

### 带真库（`YF_RESOURCE_LIB`）的实测 —— 合入时**不是**全绿

| 轮次 | 尾行 | 结论 |
|---|---|---|
| ① 无资源库（合入后原样） | `444 passed, 1 skipped in 82.12s` | 绿 |
| ② 带真库（合入后原样） | `3 failed, 441 passed, 1 skipped in 120.94s` | 2 条假红 + 1 条真缺陷 |
| ③ 带真库（隔离补丁后） | `1 failed, 443 passed, 1 skipped in 108.66s` | 只剩下面第 3 条 |
| ④ 无资源库（隔离补丁后） | `444 passed, 1 skipped in 89.46s` | 基线没被补丁改动 |

三条的定性（逐条）：

1. **假红**：`test_settings_data_pack.py::test_data_section_without_resource_lib_shows_dashes_not_crash`
   —— 用例要验「没有资源库」，但 `YF_RESOURCE_LIB` 是解析顺序**第一跳**（`data/resource.py`、AGENTS T2），
   本机有真库就拿到真库，`data.ready` 变真 → 断言翻红。已按仓库既有写法
   （`test_data_layer.py` / `test_kernel_api.py` / `test_shell_ui.py` 同款）补
   `monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)`。
2. **假红**：`test_settings_ui.py::test_settings_screen_shows_kernel_values`
   —— `uiapp` 传的夹具库被 `YF_RESOURCE_LIB` 盖掉，数据段显示真库的 `全量` 而不是夹具的 `未导入`。
   同款补 `monkeypatch.delenv`。
3. **真缺陷，不在本票**：`test_settings_update.py::test_settings_change_does_not_touch_the_running_session`
   —— `assert 50000.0 == 100000.0`「改设置动了当前局的钱」。根因在
   `kernel/providers/live.py::_account_section`（票 04，`73f2895`）：它读 `ctx.settings`，
   而 `settings.update` 会整份换掉 `ctx.settings`；开局时 `session.open(_merged_settings(ctx, args), …)`
   已经把 `cash` 冻在会话里（`session.snapshot()` 读 `self.settings`，所以 `session` 分区不串味，
   只有 `account.cash` / `account.equity` 跟着设置走）。判据：训练中取会话冻结值，idle 取 `ctx.settings`
   （否则设置页的「下一局」预览会陈旧）。§7 写明账户归票 06，**本票没动这行**，留 04 补丁或并进 06。

### 运行期备忘（给 `accept_v0`）

- `analysis/uiapp.py` 收尾不保证杀掉它起的 `python -m juejinshu serve`：本轮四次跑合计见到 **5 个残留内核**
  （1 + 3 + 1），已逐个按 PID 清掉、收尾复查 0。门禁脚本开跑前与收尾后各扫一次：
  `Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? { $_.CommandLine -match 'juejinshu.*serve' }`
  —— 上一轮就是 18 个孤儿把整套测试拖成假红。

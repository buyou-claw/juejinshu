# 05: 发布不变量从「注释」变成「断言」

**What to build:** 两句只能靠人读代码才守得住的发布纪律，变成会自己红的检查：签名包不许开 WebView 调试口；包格式真值只许有一个魔数。

**Touches:** `analysis/tests/test_release_invariants.py`（新建）、`docs/12-发布检查单.md`（新建）

**Blocked by:** None (can start immediately)

**Status:** resolved

## 为什么

- 壳里那句"只在 debug 壳里开调试口"旁边挂着一个常量 `true`，跨过 16 张票、最后靠出签名包时顺手发现（票 22 才关）；
- PC 侧那套 12 字节假包头与真包头并存了一个发布周期，两边各写各的测试、各造各的包，直到第 12 张票才删干净。

两条都是**一句话就能写错的发布不变量**，而注释不会变红。

## 判据

- [x] 断言 A：release 产物里不存在 WebView 调试监听（有产物时真验；没有产物时退化成对构建配置与源码的静态检查，二者至少一条生效），debug 产物仍允许（设备环靠它）
- [x] 断言 B：全仓只有一个包魔数常量；出现第二个（含字符串字面量）就红，并在文案里指出两处位置
- [x] 两条都进快速车道（静态检查，秒级）
- [x] 反证各自留一次：把调试口改回常量 `true` → 红；再添一个假魔数常量 → 红；改回 → 绿
- [x] 文档：把这两条写进发布检查单（它们属于"签名包出门前必须成立"的那一类）→ `docs/12-发布检查单.md`

## 交付证据

### 判据的落点

新文件 `analysis/tests/test_release_invariants.py`（6 条用例，模块级 `pytestmark = pytest.mark.domain`，
不带 `ui`、不带 `slow`，不起内核、不起浏览器、不读资源库）。断言 A 被三处夹住：

| 用例 | 断言 | 它管的那一半 |
|---|---|---|
| `test_the_debug_port_is_gated_by_build_config` | `android/**` 里 `setWebContentsDebuggingEnabled` 有且只有一个调用点，实参**逐字**是 `BuildConfig.DEBUG` | 源码 |
| `test_the_release_build_type_stays_undeuggable` | release 不许 `isDebuggable = true`、必须写明 `isDebuggable = false`；`buildFeatures { buildConfig = true }` 必须开着 | 构建配置 |
| `test_a_release_apk_has_no_webview_debugging_listener` | 真 APK 的 `classes*.dex`：那条调用点的实参是常量 `false`（或 `BuildConfig.DEBUG` 且包里的 `BuildConfig.DEBUG` 静态值是 `false`）；**没有产物时 skip 并打印两条指法** | 产物（真验） |
| `test_the_dex_reader_tells_constants_apart` | `const/4 vX,#1` → true、`#0` → false、读变量 → 「判不了」，三条都是红的入口 | 产物那半边的牙齿 |
| `test_the_pack_magic_has_exactly_one_source` | 全仓代码里魔数字面量只有 `juejinshu/data/filepack.py:34` 一处赋值；第二处就红并**点名两处** | 断言 B |
| `test_the_magic_scan_catches_a_second_source` | 纯函数牙齿：第二处常量 / 非 Python 字面量必被抓；注释、docstring、`filepack.MAGIC` 引用必不被抓 | 断言 B 的牙齿 |

### 现状摸查（断言 B 要求的「先摸清现状」）

`JJSPACK1` 在全仓的出现分三类，**没有挪常量**（产品与工具侧本来就只有一处定义，`tools/pack_build.py`
与 `kernel/providers/settings.py` 都是 `import filepack` 后用 `filepack.MAGIC`，没有第二份字节）：

- **真源 1 处**：`juejinshu/data/filepack.py:34` `MAGIC = b"JJSPACK1"`；
- **测试夹具与文案断言 5 处**（`test_pack_file.py:286`、`test_settings_data_pack.py:228`、
  `test_settings_data_pack.py:282`、`test_settings_ui.py:290`、`test_settings_ui.py:293`）——
  写进判据的 `KNOWN_FIXTURES`，**只许缩短**（数不到了判据也红）；这 5 处不改：它们不决定格式，
  而且挪真值时自己会红（断言里写的就是真格式名）；
- **文档与注释**（`README.md`、`docs/03`、`docs/11`、`adr/0024`、`test_kernel_server_gzip.py` 的一行注释）
  —— 不在扫描范围：文档描述格式、不决定格式。

判据自己那份魔数（`MAGIC_TEXT`，从 `docs/adr/0017` 的格式表抄来）**从扫描里排除自己**：拿被测代码里的
值去搜被测代码是自证，搜不出来的代价比多一处字面量大。

### 命令与读数

```
$env:JJS_PYTHON = "E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe"

# ① 只跑这条判据（无产物：产物那半边按设计 skip，不制造假红）
pytest analysis\tests\test_release_invariants.py -q
 → 5 passed, 1 skipped in 2.58s   （skip 文案打印缺省路径与 JJS_RELEASE_APK 两条指法）

# ② 产物真验（1.0.0 证据包在仓库外，用环境变量指过去）
$env:JJS_RELEASE_APK = "…\_notes\release-1.0\evidence\18\app-release-1.0.0-minsdk31.apk"
pytest analysis\tests\test_release_invariants.py -q
 → 6 passed in 2.31s
   读数：APK 23,088,606 B；classes.dex 65,664 B；BuildConfig{DEBUG=False, BUILD_TYPE="release"}；
   调用点 1 处 —— MainActivity.onCreate 第 7 条码元，实参 const/4 v4,#0（常量 false）

# ③ 进不进快车道
python analysis\gate.py --lane fast
 → 1936 passed / 0 failed / 5 skipped / 202.8 s（其中本文件 2.3 s；5 skipped 里有 1 条是产物那半边）
python analysis\gate.py --lane fast --k release_invariants   # 只留本文件，证明它收在 fast 的选择器里
 → 6 passed / 0 failed / 0 skipped / 4.8 s（`-m not ui and not slow` 与 `-k` 都放行）
python analysis\gate.py --lane docs   → green 2.0–2.4 s（check_docs 445 条全绿）
```

### 提交

| sha | 内容 |
|---|---|
| `bf9f3f0` | `05: 发布不变量断言化（调试口门控 + 包魔数单源）+ docs/12 发布检查单` |
| `400131b` | `05: 票收口（判据逐条打勾 + 交付证据）` |
| `3603aa6` | `05: 自查清理（去掉未用的 import 与 _u16、字段计数改用 _ 前缀）` |
| 本条提交 | `05: 交付证据补 commit sha 与本条读数` |

三次提交的 `pre-commit`（`--lane docs,fast`）全绿：`1936 passed / 0 failed / 5 skipped`（202.8 s / 208.0 s /
267.2 s，同机三条车道并行，读数会抖）。集成分支 `v1.0-integration` 的 tip（`0f2d09e`）已在本分支的祖先里
（`git merge v1.0-integration` → `Already up to date.`），无需解冲突。

### 反证（各一次，都是「改坏 → 红 → 改回 → 绿」）

```
# A 调试口改回常量 true
android/app/src/main/java/com/juejinshu/shell/MainActivity.java:104
  WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG) → (true)
 → 1 failed, 4 passed, 1 skipped in 2.69s
   AssertionError: android/app/src/main/java/com/juejinshu/shell/MainActivity.java:104 把调试口写死了 `true`…
   补丁留档 .tmp_probe05\break-a-debugport-true.patch（`git checkout --` 撤回）
 → 5 passed, 1 skipped in 3.10s

# B 再添一个假魔数常量（在真源旁边加个别名，最强的那种「第二处」）
juejinshu/data/filepack.py:35  MAGIC_ALIAS = b"JJSPACK1"
 → 1 failed, 4 passed, 1 skipped in 3.42s
   AssertionError: 包魔数被绑给了 2 个名字 —— 只许一个真源（juejinshu/data/filepack.py）：
     juejinshu/data/filepack.py:34 MAGIC = b"JJSPACK1"
     juejinshu/data/filepack.py:35 MAGIC_ALIAS = b"JJSPACK1"
   补丁留档 .tmp_probe05\break-b-second-magic.patch（477 B，`git checkout --` 撤回）
 → 5 passed, 1 skipped in 2.87s
```

### 文档

`docs/12-发布检查单.md`（新建）：§2.1 调试口（源码 / 构建配置 / 产物三处判据，debug 仍允许的理由，
写死 `true`／写死 `false`／换表达式三种错法各自怎么红）、§2.2 包魔数（唯一真源、例外名单只许缩短、
红了怎么修）、§3 这页判据不保证什么（判不了 ≠ 通过、产物缺席是「没验」）、§4 出门顺序。
没写池子口径句、没点名任何门报告路径 —— 文档门第 12 / 14 条扫的是 `docs/` 整目录。

### 已知偏差

1. `README.md` 的文档索引里没有 `docs/12` 这一行：README 不在本票写作用域（票面写作用域只有
   `analysis/tests/test_release_invariants.py`、`docs/12-发布检查单.md`、`juejinshu/data/filepack.py`）。
2. 已知的 5 处夹具字面量没有改（`analysis/tests/` 三个文件）：判据按 `KNOWN_FIXTURES` 认账，
   且只许缩短；要彻底清零得动别人作用域的测试文件。
3. 产物那半边在门机上会 skip（构建产物不进 git）：`--lane fast` 的 `5 skipped` 里有它一条。
   要它常跑，得让产物落到构建输出目录（或每次带 `JJS_RELEASE_APK`）。
4. `--lane fast` 这一跑 202.8 s，比 `docs/05` 表里的 60–100 s 慢：同机三条车道并行，读数会抖；
   本文件自己 2.3 s，不是它拖的。

# 16: APK 品牌、版本与签名包

**What to build:** 手机上那个图标就是这只鼠；版本显示 1.0.0；能装、能开、签名正确，不是调试包。

**Blocked by:** 13, 14, 15

**Status:** resolved

- [x] 自适应图标（前景 / 背景 / 单色兜底）与 PC 顶栏、关于页同一套视觉
- [x] `versionName` 1.0.0、`versionCode` 10000，与应用内版本同源（不手写第二份）
- [x] 出 release 签名包；keystore 与口令不进仓库、不进文档
- [x] 用包工具核对：包名、版本、图标、ABI 四项正确
- [x] 装机后：图标、应用名、关于页版本三处一致
- [x] 签名包冒烟：装得上 → 装数据 → 打一局 → 导出 CSV

## 怎么落的

### 1 自适应图标（三层，素材只有一份）

- 生成器 `android/tools/make_launcher_icons.py`：读界面同一张素材（默认 `juejinshu/ui/assets/brand/app-256.png`，
  给 `--src` 传 1254 原图更清晰），只做「按 alpha 求内容 bbox → 量不透明像素**最外沿**离中心的最远距离
  → 解出落在 **66dp 安全圆**（Android `AdaptiveIconDrawable` 的官方安全区）里的比例 → 居中贴到 108dp 画布」。
  **不重绘、不抠图**；解码 / 面积重采样 / PNG 编码复用 `tools/brand_icons.py`（标准库，仓库 pin 的解释器直接跑）。
- 落盘 10 个 PNG：`mipmap-{mdpi,hdpi,xhdpi,xxhdpi,xxxhdpi}/ic_launcher_{foreground,monochrome}.png`，
  边长 108 / 162 / 216 / 324 / 432。
- **背景是一个色值资源**：`res/values/colors.xml` 的 `ic_launcher_background = #0B1B3A`
  —— 全工程只有这一处写这个十六进制，`ic_launcher.xml` 与 `ic_launcher_round.xml` 都写
  `@color/ic_launcher_background`。取值 = 界面 token `hero-a`（日间「开始卡」那片深蓝），
  用例拿 CSS 与它**对账**，改一边另一边就红。
- **单色层**是同一只鼠的 alpha 剪影（RGB 全 0，Android 13+ 主题图标由系统整体染色）。
- 清单：`android:icon="@mipmap/ic_launcher"` + `android:roundIcon="@mipmap/ic_launcher_round"`，
  从前那行是系统占位图标 `@android:drawable/sym_def_app_icon`。

### 2 版本同源

- gradle **读** `juejinshu/__init__.py` 的 `__version__`（票 14 的单一真值），
  `versionName = productVersion`、`versionCode = productVersionCode`，gradle 里没有第二个数字
  （用例连「代码里出现 `1.0.0`」都判红，注释里举例不算）。
- 推导规则 **`versionCode = major*10000 + minor*100 + patch`**（1.0.0 → **10000**）：三段各两位十进制，
  看 code 就能反推名字；某段 ≥100 会静默串位，所以 `versionCodeOf()` 直接抛错，宁可构建红。
  规则同时写在 `android/app/build.gradle.kts` 的 KDoc 与 `docs/05` §12.7。
- `gradle -q :app:printVersionInfo` 一条命令给出「版本从哪读的 + 签不签得动」。

### 3 release 签名（材料只在环境变量里）

- 四个环境变量：`JJS_KEYSTORE` / `JJS_KEYSTORE_PASS` / `JJS_KEY_ALIAS` / `JJS_KEY_PASS`。
  缺任何一项 → **不配 `signingConfig`**：照常出包但是**未签名**，并打印缺了哪几项；不硬编码路径、
  不把口令写进任何文件、不拿 debug 证书冒充 release。`release { isDebuggable = false }`。
- 踩过的坑记进了注释：`create("release") { storePassword = storePassword }` 右边的那个会被
  SigningConfig 自己的属性遮住，恒为 null，构建到 `packageRelease` 才报
  `Signing configuration "release" is missing required property "storePassword"` ——
  变量名因此叫 `keystoreStorePass` / `keystoreKeyPass`。

## 交付证据

起点 `32a8929`，分支 `ticket/16-apk-release`。截图与原始读数在
`_notes\release-1.0\evidence\16\`（不在仓库里）。

```
# 图标（10 个 PNG 与重算逐字节一致）
$ py android\tools\make_launcher_icons.py --src <1254 原图>
[launcher] 写成 10 个文件 → android/app/src/main/res        exit=0  16 s
$ py android\tools\make_launcher_icons.py --check
[launcher] 比对：10 个文件与重算逐字节一致（退出 0）

# 版本从哪读的
$ gradle -q --console=plain :app:printVersionInfo
versionName   = 1.0.0
versionCode   = 10000（major*10000 + minor*100 + patch）
真值          = juejinshu/__init__.py 的 __version__
release 签名  = 就绪（keystore 来自环境变量，别名 juejinshu）

# 签名包 + 五项核对（产物 23,087,542 B）
$ gradle --console=plain :app:assembleRelease        BUILD SUCCESSFUL（Signed，validateSigningRelease 过）
$ apksigner verify --print-certs app-release.apk     exit=0
  Signer #1 certificate DN: CN=Juejinshu Double-Blind Trainer, OU=Release, O=Juejinshu, C=CN
  Signer #1 certificate SHA-256 digest: 24cf58a00b4241bde3c54f84d2fc8d1aa601a358fb9962428ffc754438454b34
                    ← 与 keystore 指纹 24:CF:58:A0:…:4B:34 同一条
$ aapt dump badging app-release.apk
  package: name='com.juejinshu.shell' versionCode='10000' versionName='1.0.0'
  sdkVersion:'31'
  application: label='掘金鼠双盲测试' icon='res/BW.xml'      ← BW.xml = mipmap-anydpi-v26/ic_launcher.xml
  native-code: 'arm64-v8a'
  （没有 application-debuggable 那一行 = 不是调试包）
$ aapt dump --values resources  → color/ic_launcher_background: d=0xff0b1b3a（就是那个色值）

# 装机核对（三处一致）
$ dumpsys package com.juejinshu.shell
  versionCode=10000 versionName=1.0.0 primaryCpuAbi=arm64-v8a
$ run-as com.juejinshu.shell ls files
  run-as: package not debuggable: com.juejinshu.shell          ← 不是调试包的硬证据
应用信息页：图标=金色鼠（深蓝底）/ 名称=掘金鼠双盲测试 / 版本: 1.0.0   （03 / 07 号截图）
关于页：版本 1.0.0；CDP 读 settings.field.version='1.0.0' == 同一时刻快照 version='1.0.0'（08 号截图）

# 冒烟：装机 → 装数据 → 一局 → CSV（K20 Pro / 192.168.31.130:5555 / Android 11）
$ pm install -r app-release-1.0.0-evidence-minsdk30.apk        Success
$ boot.json  port 37877 / pack device.jjspack / python 3.12.15 / boot_ms 3
$ shell.log  [pack] 空间预检：19.5 MB（要源+副本 39.1 MB，剩 269.9 GB，够用）→ 副本落盘 19539000 B
             → 页面已收到副本（第 2 次投递，late 重试生效）→ 重启内核 → 数据包=device.jjspack
$ minute_pack.json  codes 10 / digest8 38db55a2 / verified true / checks 五项
$ tablet_journey --mode device --apk --embedded --only first_run
  步 58/58 · 点 23 次 · 21.1 s（pass=58 fail=0）
   唯一红项是几何：392×851 下 home 屏自己滚了 25 px（基线是平板 ≥1300×880，这台是手机）
$ CSV  files/jjs-root/exports/交易记录-20261205-113337.csv   383 B
  UTF-8 BOM(EF BB BF) + CRLF；表头 1 + 数据 2 行；15 列
  1,20210517,买开仓,sz002967,广电计量,33.47,…,100,3347.41,10.04,…
  2,20210517,卖平仓,sz002967,广电计量,33.47,…,-20.08,-0.60%,100,…,结束训练强平

# 门
$ py analysis\gate.py --lane docs           exit=0（2.6 s）
$ py analysis\gate.py --lane fast           exit=0（1930 passed / 0 failed / 3 skipped，289 s）
$ py analysis\tools_scan_public.py          未豁免命中 15 处，与集成分支**同一张清单**（0 新增；
                                            没有 keystore / 口令 / local.properties 命中）
$ py -m pytest analysis\tests\test_apk_brand_version_signing.py -q   30 passed / 1 skipped
```

## 已知偏差

1. **冒烟机是 Android 11，正式包是 `minSdk 31`。** 实测正式包在这台机上：
   `INSTALL_FAILED_OLDER_SDK: … Requires newer sdk version #31 (current version is #30)`
   （`adb install` 那一步被 MIUI 报成 `INSTALL_FAILED_USER_RESTRICTED: Invalid apk`，与票 13 同）。
   所以冒烟用的是一份**临时把 `minSdk` 改 30 打的证据包**（同一套 release 签名），跑完已还原：
   `android/app/build.gradle.kts` 前后 SHA-256 一致（`5D6B37A7…9B9A9`），证据包与 APK 都不进 git。
   **发布产物仍是 minSdk 31 —— 1.0.0 支持 Android 12 及以上**（`docs/00` §5、`docs/05` §12.7 已写清）。
2. **设备环依赖的 `run-as` 在 release 包上用不了**（`run-as: package not debuggable`）——
   这既是「不是调试包」的证据，也让 `tablet_journey --embedded` 的清场 / `boot.json` / 镜像读取三段走不通。
   这一趟用一次性驱动（`_notes\release-1.0\evidence\16\drive_release_journey.py`，**不进仓库**）把「读」
   换成 `su -c`（boot.json / 目录列举 / `cat`），**步骤与断言仍走仓库里的 `tablet_journey` + `journey`**，
   一行没改。报告里 `clean=unreadable(...)` 如实记着：这一趟的「第一局」由
   「11:24 全新安装 + 步骤 4 `home.stat.sessions = '0 局'`」支撑，不是由清场脚本回读支撑。
3. **包名两套口径**：APK 的 `applicationId` 是 `com.juejinshu.shell`（设备环、`analysis/tablet_lab.py`、
   票 13 的读数全按这个名字），而 `docs/00` D01 写的产品标识是 `com.juejinshu.blind`
   （`juejinshu.PACKAGE_ID`，代码里没有消费方）。本票**不改包名**（改了会拆掉整条设备环），
   口径差异留在这里，交收口票决定是改文档还是改 id。
4. **release 包里 WebView 调试开关是开着的**：`MainActivity:98` 无条件
   `setWebContentsDebuggingEnabled(true)`（注释写着「只在 debug 壳里」）。本票没动它——动了就用不了
   CDP 读数；但它等于 release 包对 adb 敞着一个调试口，建议收口票按 `BuildConfig.DEBUG` 门控。
5. 这一趟没跑 `--lane ui` / `e2e` / `journey`（同机票 20 占着 UI 车道），界面证据用真机读数。

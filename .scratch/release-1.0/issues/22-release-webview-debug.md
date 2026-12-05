# 22: release 包关掉 WebView 调试口（1.0.0 装出来的包不该带后门）

**What to build:** 票 16 出签名包时发现：`android/app/src/main/java/com/juejinshu/shell/MainActivity.java:98` 在 **release 包里也开着** `WebView.setWebContentsDebuggingEnabled(true)`（旁边注释写着「只在 debug 壳里」——代码没照注释做）。这等于给所有 release 用户开了一个「任何 adb 可达的人都能调试/注入本应用 WebView」的口子。1.0.0 的包必须关掉它，并且**重新出签名包**（旧产物作废）。

**Blocked by:** 16

**Status:** resolved

## 判据

- [x] 调试口按 `BuildConfig.DEBUG` 门控（debug 壳仍要能跑设备环，release 一律关）
- [x] **重新出 release 签名包**，`apksigner verify` 通过、签名者指纹与 keystore 一致（SHA-256 `24cf:58a0…4b34`）
- [x] 反证：在 release 包上确认调试口**关着**——`adb shell cat /proc/net/unix | grep webview_devtools` 之类没有监听，或用 `chrome://inspect` 侧无法附加；同时说明 debug 包上它仍开着（否则设备环会坏）
- [x] `aapt dump badging` 五项仍对：包名 `com.juejinshu.shell` / `versionCode=10000` / `versionName=1.0.0` / 图标 / ABI `arm64-v8a`；`sdkVersion:'31'`
- [x] **装机冒烟**：装得上 → 装数据（`_shared/device.jjspack`）→ 打一局 → 导出 CSV（读数写进票）
- [x] 新包体积与 sha256 记进票；旧产物（`23,087,542 B` 那一份）标注作废
- [x] `--lane fast` / `docs` 全绿

## 怎么落的

### 1 门控：一行判断 + 一个 Gradle 开关

`MainActivity.onCreate` 里那一发改成按构建类型：

```java
WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);
```

注释里写清了「为什么是 `BuildConfig.DEBUG` 而不是常量 `true`」：release 包里这个字段**恒 false**
（`application-debuggable` 不开），于是连 `webview_devtools_remote_<pid>` 这条本地抽象 socket 都不挂。

AGP 8 起 `buildFeatures.buildConfig` 的缺省值是 **false**（不生成 `BuildConfig` 类，引用它编译就红），
所以 `android/app/build.gradle.kts` 里显式开了这一个开关。它不引出任何 `buildConfigField`，
也不往包里塞版本字面量 —— 版本号仍只有 `juejinshu/__init__.py` 一处真值（票 14 的用例照旧绿）。

### 2 重出签名包

`assembleRelease`（四项环境变量来自仓库外的 keystore），产物 23,088,606 B。四项核对见下面「交付证据」。

### 3 反证怎么取的（release 无 / debug 有）

不看截图，看**进程自己挂了什么 socket**：

- release：`cat /proc/net/unix | grep -i webview` 只有 2 行 `@com.android.internal.os.WebViewZygoteInit/…`
  （WebView 的 zygote 通道，和调试无关），`webview_devtools_remote_*` **0 行**；
  再 `adb forward tcp:41999 localabstract:webview_devtools_remote_<pid>` + `GET /json/list`
  → `连接被意外关闭`（另一头没有监听）。同一时刻 `run-as` 被系统拒（`package not debuggable`），
  壳自己的 `shell.log` 写着内核就绪、数据包已装 —— 页面是真的在跑，只是没人能从 adb 侧接进去。
- debug：同一条命令得到 `@webview_devtools_remote_29825`，`GET /json/list` **200** 且回的是本页 target。

### 4 冒烟：一个**没有 CDP** 的包，怎么证明「一局真的能走完」

这是本票最容易想歪的地方：调试口关掉之后，`analysis/device_app.py` 那条「CDP 接管 + run-as 读文件」
在签名包上整条不存在（`run-as` 也一并被拒）。所以冒烟改用**系统级输入**，和真人同一个注入层：

- 驱动 = `adb shell input keyevent / tap / swipe`（键位是产品自己的快捷键：Enter 开始·结算、N 下一根、B 买入）；
- 读数 = 内核 HTTP API（`boot.json` 的端口 → `adb forward` → `GET /api/snapshot`），只读、不驱动；
- 文件 = `su`（K20 Pro 有 root；release 包没有 `run-as`）。

一局的形状：首页 Enter → 推进 2 根 → B 开买单（默认最大可买）→ Enter 成交 → 推进 3 根 →
Enter 结束并结算 → 点「结算」→ 结算屏横滑调出「导出 CSV」→ 点它。

三件驱动侧的事实（都不是产品缺陷，写下来免得下一个人重踩）：

1. **冷启动后第一发键盘不落地**：WebView 还没拿到焦点。驱动先点一下首页空白处，再发 Enter。
2. **`input keyevent` 的键位是真的能用**：`N` / `B` / 下单框里的 `Enter` 都生效（日志里 index 1→2、成交 5400 股都是键位的结果）。
3. **结算屏的「导出 CSV」在 392 宽的竖屏里溢出到右侧**（产品按 ≥1300 宽的平板设计，`docs/05` §13.1 的基线）。
   冒烟按用户的动作先横滑再点；`settle.csv` 的落盘证据是壳自己的 toast 与 `exports/` 目录。
4. release 包读文件走 `su -c base64`：Magisk 的 `su -c` 给 stdout 挂 pty，ONLCR 会把 `\n` 翻成 `\r\n`
   （384 B 的盘上文件被读成 387 B、3 行读成 6 行，2026-12-05 实测）——base64 去掉空白才是逐字节那一份。

## 交付证据

起点 `6cdf8b3`（`v1.0-integration`），分支 `ticket/22-release-webview-debug`。
原始读数在 `_notes\release-1.0\evidence\22\`（不在仓库里）：`assembleRelease*.log`、`aapt-badging.txt`、
`tap-map*.json`、`drive-round.json`、`shot-home|settle|csv.png`、`tablet-journey-embedded-debug-first_run.json`
与两个一次性驱动 `measure_taps.py` / `calibrate_csv.py` / `drive_round.py`。

```
# 改动面（两处）
$ git diff --stat
 android/app/build.gradle.kts                     |  7 +++++++
 android/app/src/main/java/com/juejinshu/shell/MainActivity.java | 6 ++++-
$ grep -n setWebContentsDebuggingEnabled android/app/src/main/java/com/juejinshu/shell/MainActivity.java
 104:  WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);

# 签名包（发布产物，minSdk 31）
$ gradle --console=plain :app:assembleRelease          BUILD SUCCESSFUL
  app-release.apk  23,088,606 B
  sha256 a463f878697d776f86e230034282c689305e5187ea07e49a2f1de8790901ba10   ← 旧 23,087,542 B 那一份**作废**
$ apksigner verify --print-certs app-release.apk       exit=0
  Signer #1 certificate SHA-256 digest: 24cf58a00b4241bde3c54f84d2fc8d1aa601a358fb9962428ffc754438454b34
                    ← 与 keystore 指纹 24:CF:58:A0:…:4B:34 同一条
$ aapt dump badging app-release.apk
  package: name='com.juejinshu.shell' versionCode='10000' versionName='1.0.0'
  sdkVersion:'31'  targetSdkVersion:'36'
  application: label='掘金鼠双盲测试' icon='res/BW.xml'      ← 自适应图标
  native-code: 'arm64-v8a'
  （没有 application-debuggable 那一行）

# 反证（K20 Pro / 192.168.31.130:5555 / Android 11，minSdk 30 证据包 = 同一 buildType、同一签名）
$ adb shell pidof com.juejinshu.shell                28905
$ adb shell "cat /proc/net/unix | grep -i webview"   → 2 行，都是 @…WebViewZygoteInit/…
$ … | grep webview_devtools_remote                   → 0 行
$ adb forward tcp:41999 localabstract:webview_devtools_remote_28905
$ GET http://127.0.0.1:41999/json/list               → 基础连接已经关闭: 连接被意外关闭
$ adb shell run-as com.juejinshu.shell id 2>&1       → run-as: package not debuggable: com.juejinshu.shell
# 同一台机、同一个壳换成 debug 包：
$ adb shell "cat /proc/net/unix | grep webview_devtools_remote"
  @webview_devtools_remote_29825                     ← 有
$ GET http://127.0.0.1:41998/json/list               → 200，target = {"attached":true,…,"width":1080,"height":2340}

# 装机冒烟（签名的 release 证据包，全新安装）
$ pm uninstall com.juejinshu.shell → pm install -r app-release-1.0.0-evidence-minsdk30.apk   Success
$ am start -n com.juejinshu.shell/.MainActivity -e import /data/local/tmp/device.jjspack
  [pack] 空间预检：19.5 MB（要源+副本 39.1 MB，剩 269.9 GB，够用）→ 副本落盘 19,539,000 B
  → 页面已收到副本（第 2 次投递）→ 重启内核 → 数据包=device.jjspack
$ 系统级输入打一局（drive_round.py）：
  home(0 局) → Enter 开局 → N×2（index 2）→ B 开买单（qty 5400 @18.35）→ Enter 成交（trades 1）
  → N×3（index 5）→ Enter 结束并结算 → 点「结算」→ phase=reviewing（sz002858）
  → 横滑 + 点「导出 CSV」→ settlement.csv_path 有值
$ su -c ls -l …/files/jjs-root/exports
  -rw------- u0_a286 390  交易记录-20261205-123038.csv
$ CSV 390 B / 3 行（UTF-8 BOM + CRLF，表头 15 列 + 2 行）
  1,20230328,买开仓,sz002858,力盛赛车,18.35,18.405,,,5400,99090.00,297.27,18.405,1,
  2,20230331,卖平仓,sz002858,力盛赛车,19.57,18.405,5973.69,6.01%,5400,105678.00,317.03,18.405,2,结束训练强平
  壳的 toast：已导出：/data/user/0/com.juejinshu.shell/files/jjs-root/exports/交易记录-20261205-123038.csv

# debug 壳的设备环没有被这刀切坏（同一台机，debug 证据包）
$ python analysis\tablet_journey.py --mode device --apk --embedded --only first_run
  first_run 步 58/58 · 点 23 次 · 17.4 s（pass=58 fail=0）
  唯一红项是几何：392×851 上 home 屏自己滚了 25 px（基线要求 ≥1300×880，这台是手机；票 16 同一条读数）

# 门
$ python analysis\gate.py --lane docs     exit=0（2.4 s）
$ python analysis\gate.py --lane fast     exit=0（1931 passed / 0 failed / 4 skipped，250 s）
$ python analysis\tools_scan_public.py    未豁免命中 15 处，与集成分支 v1.0-integration 同一张清单
                                          （逐条 Compare-Object：added 0 / removed 0；没有 keystore / 口令 / local.properties / APK）
```

## 已知偏差

1. **冒烟与反证用的是 minSdk 30 的「证据包」**：K20 Pro 是 Android 11，装不了 minSdk 31 的正式包
   （MIUI 把真因报成 `INSTALL_FAILED_USER_RESTRICTED`，票 13/16 同）。证据包与发布产物是**同一个
   buildType、同一把签名、同一份代码**，只差 `minSdk`；`android/app/build.gradle.kts` 改前改后
   SHA-256 一致（`6CD9CAF2…AB833`），证据包与 APK 都不进 git。**发布产物仍是 minSdk 31。**
2. **`chrome://inspect` 那一侧的 GUI 没截**：反证用的是同一件事的机器读数（socket 不存在 +
   forward 后 `/json/list` 连不上）。要人眼那一眼时，用桌面 Chrome 打开 `chrome://inspect`
   会看到本机**没有任何** WebView 目标（同一台设备上的 debug 包会立刻出现）。
3. **没跑 `--lane ui` / `e2e` / `journey`**：票 21 正占着 UI 车道，真机证据用
   `tablet_journey --embedded` / 系统级输入那条证据环取（判据要求的是「调试口开/关」与「能跑一局」）。
4. **release 包的设备环读取必须换通道**：`run-as` 被拒（这本身就是「不是调试包」的证据），
   所以读 `boot.json` / CSV 走 `su`，且要 `base64` 绕开 Magisk `su` 的 pty ONLCR；这些都只写在
   仓库外的一次性驱动里，**没有**往仓库脚本里塞「release 专用分支」。
5. **单局只在竖屏 392×851 打过**（手机）：结算屏的按钮落在右侧、要横滑才够得着，是手机档的已知几何
   （产品基线是平板）。平板上的同一局由票 21/收口那趟 UI 车道证明，不在本票范围。

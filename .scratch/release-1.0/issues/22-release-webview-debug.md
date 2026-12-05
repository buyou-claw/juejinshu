# 22: release 包关掉 WebView 调试口（1.0.0 装出来的包不该带后门）

**What to build:** 票 16 出签名包时发现：`android/app/src/main/java/com/juejinshu/shell/MainActivity.java:98` 在 **release 包里也开着** `WebView.setWebContentsDebuggingEnabled(true)`（旁边注释写着「只在 debug 壳里」——代码没照注释做）。这等于给所有 release 用户开了一个「任何 adb 可达的人都能调试/注入本应用 WebView」的口子。1.0.0 的包必须关掉它，并且**重新出签名包**（旧产物作废）。

**Blocked by:** 16

**Status:** ready-for-agent

## 判据

- [ ] 调试口按 `BuildConfig.DEBUG` 门控（debug 壳仍要能跑设备环，release 一律关）
- [ ] **重新出 release 签名包**，`apksigner verify` 通过、签名者指纹与 keystore 一致（SHA-256 `24cf:58a0…4b34`）
- [ ] 反证：在 release 包上确认调试口**关着**——`adb shell cat /proc/net/unix | grep webview_devtools` 之类没有监听，或用 `chrome://inspect` 侧无法附加；同时说明 debug 包上它仍开着（否则设备环会坏）
- [ ] `aapt dump badging` 五项仍对：包名 `com.juejinshu.shell` / `versionCode=10000` / `versionName=1.0.0` / 图标 / ABI `arm64-v8a`；`sdkVersion:'31'`
- [ ] **装机冒烟**：装得上 → 装数据（`_shared/device.jjspack`）→ 打一局 → 导出 CSV（读数写进票）
- [ ] 新包体积与 sha256 记进票；旧产物（`23,087,542 B` 那一份）标注作废
- [ ] `--lane fast` / `docs` 全绿

## 环境注意

- 冒烟机当前是 `192.168.31.130:5555` = **Redmi K20 Pro（Android 11 / SDK 30）**，装不了 `minSdk 31` 的正式包；照票 13/16 的做法：**临时**把 minSdk 改 30 出证据包（跑完还原、证据包不进 git、用完删），**发布产物仍必须 minSdk 31**。
- 装之前 `adb shell input keyevent KEYCODE_WAKEUP` 并解锁（陷阱 T8）。
- 设备环 `run-as` 在 release 包上不可用（票 16 遇到过），要读文件就用 `su` 或 `-e facts`，别把 `run-as` 写进仓库脚本。
- **不要跑 `--lane ui` / `e2e` / `journey`**：票 21 正在跑 UI 车道（收口时由集成侧串行跑）。

## 纪律

- 改动面：`MainActivity.java`（一处门控）、必要时 `build.gradle.kts`、票文件；**不许**把 keystore / 口令 / `local.properties` / APK 提交进仓库。
- 提交前缀 `22: ` / `v0: `；不 `--no-verify`；不 push；不 `git tag`。
- 票改完：勾选 `[x]`、`Status: resolved`、末尾「交付证据」，随自己那条 `22: …` 提交入库。
- 收活前 `python tools\jmerge.py -m "merge: 22 集成分支进展并入" v1.0-integration`。

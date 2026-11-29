// 调试壳（P3a）+ 内嵌内核（P3b 票 06）。
//
// 两个插件：
//   * AGP 8.10.1 —— **不用降**（`_probe-chaquopy` 实测：8.10.1 + Chaquopy 17.2.0 + JDK 21 直接通）；
//   * Chaquopy 17.2.0 —— 把 CPython 打进 APK（`adr/0016` 决定 1 的交付终点）。
plugins {
    id("com.android.application") version "8.10.1" apply false
    id("com.chaquo.python") version "17.2.0" apply false
}

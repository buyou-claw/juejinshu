// 调试壳（P3a）：只装一个 WebView，把界面指向**已经在跑**的内核。
// 交付终点是「APK 自足（内嵌 CPython + 本地数据包）」，这个壳只是把容器那一层先验证掉
// （全屏沉浸、自由旋转、触摸、CDP 接管），`adr/0016` 决定 1 写明「浏览器打开 PC 内核」只算开发形态。
plugins {
    id("com.android.application") version "8.10.1" apply false
}

plugins {
    id("com.android.application")
}

android {
    namespace = "com.juejinshu.shell"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.juejinshu.shell"
        minSdk = 31              // `adr/0016` 决定 3：系统下限 Android 12+
        targetSdk = 36
        versionCode = 1
        versionName = "0.5-shell"
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
            // 固定包名：设备环靠 `am start -n com.juejinshu.shell/.MainActivity` 起窗口
            applicationIdSuffix = ""
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // 壳里没有 kotlin/资源依赖，测试也一并在 Gradle 之外跑（门在 analysis/ 那套）
    testOptions {
        unitTests.all { it.enabled = false }
    }
}

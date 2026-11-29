import java.security.MessageDigest

// 调试壳（P3a）+ 内嵌 CPython（P3b 票 06）。
//
// 这个模块干两件事，跟两个 Gradle 阶段一一对应：
//   1. **打包时**把仓库里的 `juejinshu/**/*.py` 与 `juejinshu/ui/**` 拷进 `src/main/python` /
//      `src/main/assets`（生成物，`.gitignore` 挡着，不进 git）；
//   2. **运行时**（`MainActivity`）把内核起在本进程里、把界面首启解到 `filesDir/ui`。
plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

val repoRoot: File = rootProject.projectDir.parentFile
val kernelSrc: File = repoRoot.resolve("juejinshu")
val uiSrc: File = repoRoot.resolve("juejinshu/ui")

android {
    namespace = "com.juejinshu.shell"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.juejinshu.shell"
        minSdk = 31              // `adr/0016` 决定 3：系统下限 Android 12+
        targetSdk = 36
        versionCode = 2          // P3b：从「空壳」变成「自带内核」，装过的机器要能覆盖升级
        versionName = "0.6-embedded"
        // CPython 只打 arm64（平板是 arm64；x86 模拟器那条路本批不做，省一半体积）
        ndk { abiFilters += listOf("arm64-v8a") }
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

    // 壳里的门在 `analysis/`（Python 那套），Gradle 单元测试一直关着
    testOptions {
        unitTests.all { it.enabled = false }
    }
}

/**
 * 构建机上的 CPython 3.12（Chaquopy 在 Windows 上要用它跑 pip / 打包）。
 *
 * 产品内核只用标准库（`pip {}` 是空的），但插件仍然需要一台本机的 Python 当构建器。
 * 换机器就设 `JJS_BUILD_PYTHON` 指过去（`docs/05` §12.7「嵌入形态」）；缺了它 Chaquopy
 * 会自己去找系统 `python`，找错版本时的报错比这一行难读得多。
 */
val buildPythonExe: String = System.getenv("JJS_BUILD_PYTHON")
    ?: "C:/Users/Administrator/AppData/Roaming/uv/python/cpython-3.12.14-windows-x86_64-none/python.exe"

chaquopy {
    defaultConfig {
        version = "3.12"
        buildPython(buildPythonExe)
        // 内核只用标准库：requirements 空着（连 sqlite3 / ssl 都是 Chaquopy 自带的 .so）
        pip { }
    }
}

// ---------------------------------------------------------------- 打包前把代码与界面搬进来
//
// 注意：Kotlin 的块注释**可以嵌套**，而 `juejinshu` 的 glob 里天然带 `/*` 序列 ——
// 写进 `/** … */` 会多吃掉后面半页脚本（2026-11-30 实测：任务一个都没注册、构建却「成功」）。
// 所以这一段一律用 `//` 行注释，别改成块注释。

val pythonTargetDir = layout.projectDirectory.dir("src/main/python/juejinshu")
val uiTargetDir = layout.projectDirectory.dir("src/main/assets/ui")
val uiStampFile = layout.projectDirectory.file("src/main/assets/ui-stamp.txt")

// 仓库里的 `juejinshu/**/*.py` → `src/main/python/juejinshu/**`（Chaquopy 的源码集）
val syncKernelPython = tasks.register<Sync>("syncKernelPython") {
    group = "build"
    description = "把仓库里的 juejinshu 下的 .py 拷进 APK 的 Python 源码集（生成物，不进 git）"
    from(kernelSrc) { include("**/*.py") }
    into(pythonTargetDir)
}

// 仓库里的 `juejinshu/ui/**` → `assets/ui/**`（运行时首启解出到 filesDir/ui）
val syncKernelUi = tasks.register<Sync>("syncKernelUi") {
    group = "build"
    description = "把仓库里的 juejinshu/ui 拷进 assets/ui（生成物，不进 git）"
    from(uiSrc)
    into(uiTargetDir)
}

// 界面树的 sha256 → `assets/ui-stamp.txt`。
//
// 这是首启解出的**版本标记**：`UiBundle.ensure()` 只比较 APK 里这份与 `filesDir/ui-stamp.txt`
// 那份，相等就不重解。用内容哈希而不是版本号，是因为「界面改了一个像素」也该重解，
// 而「只改了 Java」不该白抄一遍 390 KB。
val stampKernelUi = tasks.register("stampKernelUi") {
    group = "build"
    description = "给界面树算 sha256 写进 assets/ui-stamp.txt（首启解出的版本标记）"
    dependsOn(syncKernelUi)
    doLast {
        val dir = uiTargetDir.asFile
        val digest = MessageDigest.getInstance("SHA-256")
        val files = dir.walkTopDown().filter { it.isFile }
            .sortedBy { it.relativeTo(dir).invariantSeparatorsPath }
            .toList()
        for (file in files) {
            digest.update(file.relativeTo(dir).invariantSeparatorsPath.toByteArray(Charsets.UTF_8))
            digest.update(0.toByte())
            digest.update(file.readBytes())
        }
        val stamp = digest.digest().joinToString("") { "%02x".format(it) }
        uiStampFile.asFile.apply { parentFile.mkdirs() }.writeText(stamp)
        logger.lifecycle("界面版本标记 ${stamp.take(12)}…（${files.size} 个文件）")
    }
}

// `preBuild` 是所有构建任务的根；再给两个具体的合并任务各挂一次，免得 AGP 以后把
// preBuild 的依赖顺序挪走（挂重了只是多一次 dependsOn，不会重复执行）。
tasks.named("preBuild").configure { dependsOn(syncKernelPython, stampKernelUi) }
tasks.matching { it.name == "mergeDebugPythonSources" || it.name == "mergeReleasePythonSources" }
    .configureEach { dependsOn(syncKernelPython) }
tasks.matching { it.name == "mergeDebugAssets" || it.name == "mergeReleaseAssets" }
    .configureEach { dependsOn(stampKernelUi) }

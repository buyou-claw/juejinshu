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

// ---------------------------------------------------------------- 版本号：只有一个真值
//
// 真值是 `juejinshu/__init__.py` 的 `__version__`（票 14 定的单一真值，`docs/03` §4.1）：
// 界面关于页、`/api/health`、快照、`--version` 四处都经 `juejinshu.version()` 取它。
// **Gradle 也不例外** —— 这里读文件，不在 gradle 里写第二个 `1.0.0`。
// 改版本号只改 `juejinshu/__init__.py` 一行，`assembleRelease` 出来的包就跟着变；
// `analysis/tests/test_apk_brand_version_signing.py` 会把这条（含「gradle 里没有版本字面量」）验一遍。
val versionSource: File = kernelSrc.resolve("__init__.py")
val productVersion: String = Regex("""(?m)^__version__\s*=\s*["']([^"']+)["']""")
    .find(versionSource.readText(Charsets.UTF_8))
    ?.groupValues?.get(1)
    ?: throw GradleException(
        "读不出产品版本：${versionSource.path} 里没有 `__version__ = \"x.y.z\"`。" +
            "版本号的唯一真值在那里（票 14），别在 gradle 里另写一份。")

/**
 * 语义化版本 → Android 的 `versionCode`：**`major*10000 + minor*100 + patch`**（1.0.0 → **10000**）。
 *
 * 为什么是这个式子：三段各占两位十进制，看 code 就能反推出名字（`10102` = 1.1.2），
 * 而 Android 只认单调递增的整数。前提是每段都 < 100 —— 超了会静默串位（`1.0.100` 与 `1.1.0`
 * 撞成同一个数），所以这里直接抛错，宁可构建红，也不出一个 code 错了的包。
 * 规则同时写在 `docs/05` §12.7（发布清单）与票 16。
 */
fun versionCodeOf(version: String): Int {
    val parts = version.split("-", "+").first().split(".")
    if (parts.size < 3) {
        throw GradleException("版本号 `$version` 不是 x.y.z 三段（真值在 juejinshu/__init__.py）")
    }
    val numbers = parts.take(3).map {
        it.toIntOrNull() ?: throw GradleException("版本号 `$version` 的第 `$it` 段不是整数")
    }
    val (major, minor, patch) = numbers
    for ((name, value) in listOf("major" to major, "minor" to minor, "patch" to patch)) {
        if (value !in 0..99) {
            throw GradleException(
                "版本号 `$version` 的 $name = $value 超出 0–99：`major*10000 + minor*100 + patch` " +
                    "这个推法每段只有两位十进制，超了会与别的版本撞成同一个 versionCode。")
        }
    }
    return major * 10000 + minor * 100 + patch
}

val productVersionCode: Int = versionCodeOf(productVersion)

// ---------------------------------------------------------------- release 签名（票 16）
//
// **材料不在仓库里**（keystore / 口令 / 它们的路径都不许进 git，`analysis/tools_scan_public.py`
// 会抓 `*.jks` 与盘符绝对路径）。所以这里只认环境变量：
//
//   JJS_KEYSTORE        keystore 文件路径（PKCS12）
//   JJS_KEYSTORE_PASS   storePassword
//   JJS_KEY_ALIAS       keyAlias
//   JJS_KEY_PASS        keyPassword
//
// 四项缺任何一项 → **不配 signingConfig**：`assembleRelease` 照常出一个**未签名**的包并打印一行
// 可读提示（谁在哪一步缺了什么），不硬编码路径、不把口令写进任何文件、也不拿 debug 证书冒充 release。
fun env(name: String): String? = System.getenv(name)?.takeIf { it.isNotBlank() }

// 变量名刻意叫 `keystoreStorePass` / `keystoreKeyPass`，**不叫** `storePassword` / `keyPassword`：
// `create("release") { storePassword = storePassword }` 里右边的那个会被左边那个（SigningConfig
// 自己的属性）遮住 —— 读到的永远是 null，构建到 `packageRelease` 才报
// `SigningConfig "release" is missing required property "storePassword"`（2026-12-05 踩过）。
val keystorePath: String? = env("JJS_KEYSTORE")
val keystoreStorePass: String? = env("JJS_KEYSTORE_PASS")
val keyAliasName: String? = env("JJS_KEY_ALIAS")
val keystoreKeyPass: String? = env("JJS_KEY_PASS")
val signingMissing: List<String> = listOfNotNull(
    "JJS_KEYSTORE".takeIf { keystorePath == null },
    "JJS_KEYSTORE_PASS".takeIf { keystoreStorePass == null },
    "JJS_KEY_ALIAS".takeIf { keyAliasName == null },
    "JJS_KEY_PASS".takeIf { keystoreKeyPass == null },
)
val releaseSigningReady: Boolean = signingMissing.isEmpty()

android {
    namespace = "com.juejinshu.shell"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.juejinshu.shell"
        minSdk = 31              // `adr/0016` 决定 3：系统下限 Android 12+（1.0.0 支持 Android 12 及以上）
        targetSdk = 36
        // 版本号从 `juejinshu/__init__.py` 读（上面那段），这里**不写字面量**。
        // 1.0.0 → versionName 1.0.0 / versionCode 10000（major*10000 + minor*100 + patch）。
        versionCode = productVersionCode
        versionName = productVersion
        // CPython 只打 arm64（平板是 arm64；x86 模拟器那条路本批不做，省一半体积）
        ndk { abiFilters += listOf("arm64-v8a") }
    }

    signingConfigs {
        // 只有四项环境变量齐了才建这个配置；缺了就压根不存在（见文件上方那段说明）。
        if (releaseSigningReady) {
            create("release") {
                storeFile = file(keystorePath!!)
                storePassword = keystoreStorePass
                keyAlias = keyAliasName
                keyPassword = keystoreKeyPass
            }
        }
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
            // 固定包名：设备环靠 `am start -n com.juejinshu.shell/.MainActivity` 起窗口
            applicationIdSuffix = ""
        }
        release {
            // 1.0.0 的交付包：**必须**是签名包（票 16）。`isDebuggable` 保持 false（AGP 默认），
            // 于是 `aapt dump badging` 里不会出现 `application-debuggable`。
            isMinifyEnabled = false
            isDebuggable = false
            signingConfig = if (releaseSigningReady) signingConfigs.getByName("release") else null
        }
    }

    // 票 22：`MainActivity` 的 WebView 调试口按 `BuildConfig.DEBUG` 门控，而 AGP 8 起
    // `buildFeatures.buildConfig` 的缺省值是 **false**（不生成 `BuildConfig`，引用它就编译不过）。
    // 这一个开关就是为了那一个字段；它不引出任何 `buildConfigField`，也不往包里塞版本字面量。
    buildFeatures {
        buildConfig = true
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

// ---------------------------------------------------------------- 版本身份与签名状态（票 16）
//
// `gradle -q :app:printVersionInfo` 一条命令给出「这次构建用的版本号是从哪读的、签不签得动」，
// 票里的读数就是它 + `apksigner` + `aapt`。它不是门，只是把人肉抄数字的环节去掉。
tasks.register("printVersionInfo") {
    group = "help"
    description = "打印本次构建的 versionName / versionCode、真值来源与 release 签名是否就绪"
    doLast {
        println("versionName   = $productVersion")
        println("versionCode   = $productVersionCode（major*10000 + minor*100 + patch）")
        println("真值          = ${versionSource.relativeTo(repoRoot).invariantSeparatorsPath} 的 __version__")
        println("release 签名  = " + if (releaseSigningReady) {
            "就绪（keystore 来自环境变量，别名 ${keyAliasName}）"
        } else {
            "缺 ${signingMissing.joinToString(" / ")} → assembleRelease 出未签名包"
        })
    }
}

// 要出 release 包但材料不全时，把「缺什么」说在人眼前，别让人对着一个 unsigned.apk 猜。
tasks.matching { it.name == "assembleRelease" || it.name == "bundleRelease" }.configureEach {
    doFirst {
        if (!releaseSigningReady) {
            logger.warn(
                "[juejinshu] release 签名未配置：缺 ${signingMissing.joinToString("、")}。" +
                    "这一次的产物**没有签名**（不是可发布的包）。" +
                    "四项都设上再跑一次即可：JJS_KEYSTORE / JJS_KEYSTORE_PASS / JJS_KEY_ALIAS / JJS_KEY_PASS。")
        }
    }
}


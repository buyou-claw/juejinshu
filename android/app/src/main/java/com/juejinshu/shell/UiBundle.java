package com.juejinshu.shell;

import android.content.Context;
import android.content.res.AssetManager;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

/**
 * 界面资源：随 APK 走（{@code assets/ui/**}），**首启解出**到应用私有目录（`filesDir/ui`）。
 *
 * <p>为什么要解出而不是直接 {@code file:///android_asset}：内核用 `Path.read_bytes()` 服务静态
 * 文件（{@code juejinshu/kernel/server.py} 的 `_serve_static`），它只认磁盘上的目录；
 * 而且 `/api/snapshot` 里那些路径要能落在私有目录里（覆盖安装不清）。
 *
 * <p><b>版本标记</b>：Gradle 把界面树的 sha256 写进 {@code assets/ui-stamp.txt}（见
 * {@code app/build.gradle.kts} 的 `stampKernelUi`）。解出成功之后同样一份写到
 * {@code filesDir/ui-stamp.txt}；下次开 APP 只比较这两个字符串 —— 相等就不动手
 * （每次启动重写 390 KB 是没必要的 IO），不等就整棵重解。**标记只在解完之后写**，
 * 所以「解到一半被杀」不会被误判成「已解出」。
 */
final class UiBundle {

    /** APK 里的界面根（`assets/ui`）。 */
    static final String ASSET_ROOT = "ui";
    /** 版本标记：APK 里那份（Gradle 写）与私有目录里那份（解出成功后写）。 */
    static final String STAMP_ASSET = "ui-stamp.txt";
    static final String STAMP_FILE = "ui-stamp.txt";
    /** 内核按目录服务静态文件，`/` 就是它（缺了这个文件等于白屏）。 */
    static final String ENTRY = "index.html";

    private UiBundle() {
    }

    /**
     * 保证 {@code filesDir/ui} 是「这一版 APK 的那份界面」，返回它。
     *
     * @throws IOException 解不出来（磁盘满、资产缺失、建不出目录）—— 调用方拿一句话上错误页
     */
    static File ensure(Context context) throws IOException {
        File filesDir = context.getFilesDir();
        File ui = new File(filesDir, "ui");
        File stampFile = new File(filesDir, STAMP_FILE);
        AssetManager assets = context.getAssets();
        String assetStamp = readAssetText(assets, STAMP_ASSET);

        if (ui.isDirectory()
                && new File(ui, ENTRY).isFile()
                && assetStamp != null
                && stampFile.isFile()
                && assetStamp.equals(readText(stampFile).trim())) {
            ShellLog.info("ui", "界面已解出（stamp=" + assetStamp + "），直接用 " + ui);
            return ui;
        }

        // 半截目录比没有更糟：先整棵删掉再解（旧版残留的文件会在新内核上 404）
        deleteTree(ui);
        if (!ui.isDirectory() && !ui.mkdirs()) {
            throw new IOException("建不出界面目录：" + ui);
        }
        int count = copyTree(assets, ASSET_ROOT, ui);
        if (!new File(ui, ENTRY).isFile()) {
            throw new IOException("assets/" + ASSET_ROOT + " 里没有 " + ENTRY + "（APK 打坏了？）");
        }
        if (assetStamp != null) {
            writeText(stampFile, assetStamp);
        }
        ShellLog.info("ui", "解出 " + count + " 个文件 → " + ui + "（stamp=" + assetStamp + "）");
        return ui;
    }

    // ---------------------------------------------------------------- 资产

    private static int copyTree(AssetManager assets, String rel, File dest) throws IOException {
        String[] children = assets.list(rel);
        if (children == null || children.length == 0) {
            return 0;
        }
        int count = 0;
        for (String name : children) {
            String childRel = rel + "/" + name;
            File childDest = new File(dest, name);
            String[] grand = assets.list(childRel);
            if (grand != null && grand.length > 0) {
                if (!childDest.isDirectory() && !childDest.mkdirs()) {
                    throw new IOException("建不出目录：" + childDest);
                }
                count += copyTree(assets, childRel, childDest);
                continue;
            }
            if (!childDest.getParentFile().isDirectory() && !childDest.getParentFile().mkdirs()) {
                throw new IOException("建不出目录：" + childDest.getParentFile());
            }
            try (InputStream in = assets.open(childRel)) {
                try (FileOutputStream out = new FileOutputStream(childDest)) {
                    byte[] buffer = new byte[16 * 1024];
                    int read;
                    while ((read = in.read(buffer)) > 0) {
                        out.write(buffer, 0, read);
                    }
                }
            } catch (java.io.FileNotFoundException emptyDir) {
                // `AssetManager.list()` 对「文件」和「空目录」都回空数组，只能靠 `open()` 失败来区分。
                // 空目录不该把启动判死：建出来继续（今天 `ui/` 是平的，但目录结构迟早会长）。
                //noinspection ResultOfMethodCallIgnored
                childDest.mkdirs();
                continue;
            }
            count++;
        }
        return count;
    }

    private static String readAssetText(AssetManager assets, String name) {
        try (InputStream in = assets.open(name)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[1024];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
            }
            return out.toString(StandardCharsets.UTF_8.name()).trim();
        } catch (IOException missing) {
            return null;                          // 老 APK 没有标记：一律重解
        }
    }

    // ---------------------------------------------------------------- 文件

    private static String readText(File file) throws IOException {
        try (FileInputStream in = new FileInputStream(file)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[1024];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
            }
            return out.toString(StandardCharsets.UTF_8.name());
        }
    }

    private static void writeText(File file, String text) throws IOException {
        try (FileOutputStream out = new FileOutputStream(file, false)) {
            out.write(text.getBytes(StandardCharsets.UTF_8));
        }
    }

    private static void deleteTree(File target) {
        File[] children = target.listFiles();
        if (children != null) {
            for (File child : children) {
                deleteTree(child);
            }
        }
        //noinspection ResultOfMethodCallIgnored
        target.delete();
    }
}

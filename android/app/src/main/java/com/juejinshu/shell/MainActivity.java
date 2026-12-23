package com.juejinshu.shell;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.res.Configuration;
import android.database.Cursor;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.window.OnBackInvokedDispatcher;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;


/**
 * 调试壳（P3a）+ **内嵌内核**（P3b 票 06）。
 *
 * <p>P3a 的四件事一件不少（`adr/0016` 决定 1、`docs/02` §12）：
 * 全屏沉浸（系统栏可临时唤出，2 秒自己缩回去）、跟随用户旋转、返回键语义、
 * 以及 `setWebContentsDebuggingEnabled` —— 设备环的 CDP 从
 * {@code localabstract:webview_devtools_remote_<pid>} 接管，和 Edge 那条路同一个驱动。
 *
 * <p>P3b 只把**地址从哪来**换了：以前是 PC 上那个内核（`adb reverse` + `-e url`），
 * 现在是**本进程里的 CPython**（`jjsboot.start(...)` 返回端口 → `http://127.0.0.1:<port>/`）。
 * 地址的两条来源按这个顺序判：
 *
 * <ol>
 *   <li>`am start -n com.juejinshu.shell/.MainActivity -e url http://127.0.0.1:PORT/`
 *       —— P3a 的开发回路与设备环（`tablet_lab --apk` / `tablet_journey --apk`）走这条，
 *       内核在 PC 上，一行没变；
 *   <li>没有 `-e url` —— 内嵌形态：解界面 → 找包 → 起内核 → 载本机地址。飞行模式下一局走这条。
 * </ol>
 *
 * <p>启动在后台线程里跑（Python 解释器冷启动有几百毫秒，主线程不许等它）；
 * 期间显示一页「正在启动内核…」，失败显示**一句话 + 怎么办**的错误页，并且写
 * {@code files/logs/crash.log} —— 白屏是这里最不能接受的结果。
 */
public class MainActivity extends Activity {

    /** P3a 那条调试回路的缺省地址（`-e url` 不给端口时 `adb reverse` 用的那个）。 */
    static final String DEFAULT_URL = "http://127.0.0.1:9866/";

    private static final String EXTRA_URL = "url";
    /** 设备环（票 13）：`-e import <设备上的路径>` 跑一遍装上数据的全流程（跳过系统选择器）。 */
    private static final String EXTRA_IMPORT = "import";
    /** 设备环（票 13）：`-e facts <包路径>` 把「票数 / 年份区间 / 8 周期根数」写进 `pack-facts.json`。 */
    private static final String EXTRA_FACTS = "facts";
    /** 系统文件选择器（`ACTION_OPEN_DOCUMENT`）的请求码。 */
    private static final int REQ_PICK_PACK = 4101;
    /** 错误页上「重试」用的伪协议：WebView 拦下来重走一次启动，不需要 JS 桥。 */
    private static final String RETRY_URL = "jjs://retry";
    /** 超过这个时间还没确定（成功或失败）就换错误页：不许无限「正在启动」。 */
    private static final long BOOT_TIMEOUT_MS = 25_000L;

    private WebView web;
    private final Handler ui = new Handler(Looper.getMainLooper());
    /** 正在启动（防抖：`onNewIntent` 与「重试」可能同时来）。 */
    private volatile boolean booting;
    /** 这一轮启动已经有结论（成功载入 / 失败页 / 超时页）。 */
    private volatile boolean bootSettled;
    /** 当前形态：内嵌（错误页文案要分两种，别让平板用户去 PC 上起内核）。 */
    private boolean embedded = true;
    /** 设备环留下的「进来就装这个包」（`-e import`）；跑完清空。 */
    private String pendingImport;
    /** 竖屏提示只说一次（`strings.xml` 的 `portrait_hint`；不引第二套布局，硬规矩 5）。 */
    private boolean portraitHinted;
    /** 等着投递给页面的「副本已就绪」（`{"path":…,"name":…,"bytes":…}`；`null` = 没有）。 */
    private String pendingPack;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        ShellLog.init(this);                            // 未捕获异常先落文件，再做别的
        // 调试口只在 debug 壳里开（票 22）：`BuildConfig.DEBUG` 在 release 包里**恒 false**
        // （AGP 不开 `application-debuggable`），于是签名包连 `webview_devtools_remote_<pid>`
        // 这条本地抽象 socket 都不挂 —— `chrome://inspect` 与任何 adb 可达的人都接不上。
        // debug 壳（设备环 / `tablet_lab --apk` / `tablet_journey --embedded`）照旧从这条
        // socket 接管，`probe_device.py` 也照旧（`docs/05` §12.7 的「两条读数」）。
        // 别改成常量 `true`：那正是票 22 修的那个口子。
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);

        web = new WebView(this);
        web.setBackgroundColor(Color.BLACK);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);
        web.setWebViewClient(new Client());
        // 票 13：页面 → 容器的三个动作（开系统选择器 / 重启内核 / 删没验过的副本）。
        // 为什么用 JS 接口而不是再开两个伪协议：`location.href = "jjs://…"` 走的是
        // 「未知 scheme 的导航失败」那条路，WebView 可能同时回调 onReceivedError ——
        // 那会把用户踹到「内核没连上」页上。接口是同步的，也不掺网络错误。
        web.addJavascriptInterface(new Bridge(), "JJSBridge");
        setContentView(web);
        // 沉浸必须在 setContentView 之后：`getInsetsController()` 要 DecorView，之前在 onCreate 里
        // 直接 NPE（2026-11-29 平板实测：壳启动即崩、`pidof` 空、devtools socket 不出现）
        hideSystemBars();
        registerBack();

        String external = urlFrom(getIntent());
        if (external != null) {
            embedded = false;
            ShellLog.info("boot", "调试回路：载入外部内核 " + external);
            load(external);
            return;
        }
        // 设备环的两个入口（都不进产品 API）：装这个包 / 量这份包的读数。
        pendingImport = stringExtra(getIntent(), EXTRA_IMPORT);
        bootEmbedded();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        // 开发循环：换个端口重开一次 `am start` 就换地址，不用重装
        String external = urlFrom(intent);
        if (external != null) {
            embedded = false;
            ShellLog.info("boot", "调试回路：换地址 " + external);
            load(external);
        }
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        // 临时唤出的系统栏缩回去之后要把沉浸态再挂一次
        if (hasFocus) hideSystemBars();
    }

    @Override
    protected void onDestroy() {
        web_destroy();
        super.onDestroy();
    }

    private void web_destroy() {
        ui.removeCallbacksAndMessages(null);
        // 内核收摊可能等几百毫秒（HTTP 线程 join）：不在主线程上做
        new Thread(() -> {
            try {
                if (Python.isStarted()) {
                    Python.getInstance().getModule("jjsboot").callAttr("stop");
                }
            } catch (Throwable error) {           // 收摊失败不影响退出
                ShellLog.info("boot", "收内核时出错：" + oneLine(error));
            }
        }, "jjs-stop").start();
        if (web != null) {
            web.destroy();
        }
    }

    // ---------------------------------------------------------------- 内嵌内核

    /**
     * 进程内起内核：界面解出 → 找数据包 → CPython 起 HTTP 内核 → 载 `127.0.0.1:<port>`。
     *
     * <p>四件事都在后台线程里做，任何一步失败都变成**一句话**上错误页（并落 `crash.log`）。
     */
    private void bootEmbedded() {
        if (booting) return;
        booting = true;
        bootSettled = false;
        embedded = true;
        web.loadDataWithBaseURL(null, bootingPage(), "text/html", "utf-8", null);
        ui.postDelayed(() -> {
            if (!bootSettled) {
                showBootError("内核启动超过 " + (BOOT_TIMEOUT_MS / 1000) + " 秒还没就绪。"
                        + "先看 files/logs/ 里的 crash.log / shell.log。");
            }
        }, BOOT_TIMEOUT_MS);
        new Thread(this::doBoot, "jjs-boot").start();
    }

    private void doBoot() {
        try {
            File files = getFilesDir();
            File root = new File(files, "jjs-root");
            if (!root.isDirectory() && !root.mkdirs()) {
                throw new java.io.IOException("建不出根目录：" + root);
            }
            File uiDir = UiBundle.ensure(this);
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(getApplicationContext()));
            }
            // 包放哪、启动读哪个：**只有** `jjsimport`（内核 `settings.pack_home/find_pack`）
            // 一处说了算 —— `.part` 永不认，所以断电之后不会拿半个包去开局。
            runFactsExtra(root);                        // `-e facts`（设备环取证据）
            File pack = firstPack(root);
            PyObject boot = Python.getInstance().getModule("jjsboot");
            int port = boot.callAttr("start",
                    root.getAbsolutePath(),
                    uiDir.getAbsolutePath(),
                    pack == null ? null : pack.getAbsolutePath(),
                    0,
                    (double) getResources().getDisplayMetrics().density).toInt();
            final String url = "http://127.0.0.1:" + port + "/";
            ShellLog.info("boot", "内嵌内核就绪：" + url
                    + "；界面=" + uiDir
                    + "；数据包=" + (pack == null ? "没有（走没数据的空态）" : pack.getName()));
            ui.post(() -> {
                if (isFinishing()) return;
                bootSettled = true;
                load(url);
                schedulePortraitHint(0);
                startPendingImport();
            });
        } catch (Throwable error) {
            ShellLog.crash("内嵌内核没起来", error);
            final String why = oneLine(error);
            ui.post(() -> {
                if (!isFinishing()) showBootError(why);
            });
        } finally {
            booting = false;
        }
    }

    /** `<root>/pack` 里那一个 `.jjspack`（没有就 `null`）；判定归 `jjsimport.first_pack()`。 */
    private File firstPack(File root) {
        PyObject raw = Python.getInstance().getModule("jjsimport")
                .callAttr("first_pack", root.getAbsolutePath());
        String path = raw == null ? "" : raw.toString();
        return path.isEmpty() ? null : new File(path);
    }

    /** 异常 → 错误页上那一行（`BootError` 是 Python 侧给的中文，别的退化成类名 + 消息）。 */
    private static String oneLine(Throwable error) {
        String text = error.getMessage();
        if (text == null || text.trim().isEmpty()) {
            text = error.getClass().getName();
        }
        text = text.trim();
        int cut = text.indexOf('\n');
        if (cut > 0) text = text.substring(0, cut);
        return text.length() > 400 ? text.substring(0, 400) + "…" : text;
    }

    // ---------------------------------------------------------------- 装数据（票 13）
    //
    // 一次导入的四步，与 `adr/0022` 决定 2 / 6 和 `adr/0017` §10 第 1/3/4 条逐条对上：
    //
    //   1. `ACTION_OPEN_DOCUMENT` 选包（系统文件选择器，不自造目录协议）；
    //   2. **动手之前**问空间：`jjsimport.space_plan()` 用内核那一个函数（2 × 体积、
    //      差额现算），不够就当场拒绝并写出「还差 N GB」—— 一个字节都不拷；
    //   3. 拷到 `<root>/pack/<名字>.part`（**不是** `.jjspack`：断电之后它就不算包）；
    //   4. 页面送 `path` 给内核（`JJS.onPackCopied` → `data.import_pack {adopt:true}`）：
    //      验整包 → 原子换位 → 删旧包 → 写导入记录，然后**重启内核**（`adr/0017` §6 第 4 条）。
    //
    // 拷贝放后台线程（7.41 GB 走几十秒），进度与失败都回主线程说一句话。

    private static final int COPY_BUFFER = 256 * 1024;

    /** 页面 → 容器的三个动作（`window.JJSBridge`）。方法都在主线程上落地。 */
    private final class Bridge {
        @JavascriptInterface
        public void pickPack() {
            ui.post(MainActivity.this::openPackPicker);
        }

        @JavascriptInterface
        public void restartKernel() {
            ui.post(MainActivity.this::restartKernel);
        }

        @JavascriptInterface
        public void removeStaged(String path) {
            if (path == null || path.trim().isEmpty()) return;
            File staged = new File(path.trim());
            if (staged.getName().endsWith(".part") && staged.delete()) {
                ShellLog.info("pack", "删掉没验过的副本：" + staged.getName());
            }
        }
    }

    /** 系统文件选择器：`ACTION_OPEN_DOCUMENT`（`adr/0017` §10 第 1 条，不自造目录协议）。 */
    private void openPackPicker() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        // 打开就落在「下载」：用户拿到的 `.jjspack` 几乎都在那儿（发版说明也这么写）。
        // 只给初始目录，不加任何过滤器 —— 选错文件由内核的 `inspect_pack` 说清坏在哪。
        try {
            intent.putExtra(android.provider.DocumentsContract.EXTRA_INITIAL_URI,
                    android.provider.DocumentsContract.buildDocumentUri(
                            "com.android.externalstorage.documents", "primary:Download"));
        } catch (Throwable error) {                   // 有的 ROM 没有这个 provider：退回默认目录
            ShellLog.info("pack", "选择器初始目录没设上：" + oneLine(error));
        }
        try {
            startActivityForResult(intent, REQ_PICK_PACK);
        } catch (Throwable error) {                    // 没有 DocumentsUI（极端 ROM）
            ShellLog.info("pack", "开不了系统文件选择器：" + oneLine(error));
            dialog(getString(R.string.pack_pick_title),
                    "这台设备没有可用的文件选择器：" + oneLine(error));
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != REQ_PICK_PACK) return;
        Uri uri = data == null ? null : data.getData();
        if (result != RESULT_OK || uri == null) {
            ShellLog.info("pack", "用户取消了选择（result=" + result + "）");
            return;
        }
        new Thread(() -> importFromUri(uri), "jjs-pack").start();
    }

    /** `content://` → 名字与大小 → 空间预检 → 拷副本（都在后台线程）。 */
    private void importFromUri(Uri uri) {
        String name = displayName(uri);
        long size = declaredSize(uri);
        InputStream in = null;
        try {
            in = getContentResolver().openInputStream(uri);
            if (in == null) throw new IOException("打不开这个文件：" + uri);
            copyAndInstall(in, name, size);
        } catch (Throwable error) {
            ShellLog.crash("装数据失败（content）", error);
            dialogLater(getString(R.string.pack_failed_title), oneLine(error));
        } finally {
            closeQuietly(in);
        }
    }

    /** 设备环入口：`-e import <设备上的路径>`（跳过系统选择器，走同一段拷贝与校验）。 */
    private void startPendingImport() {
        final String path = pendingImport;
        if (path == null || path.trim().isEmpty()) return;
        pendingImport = null;
        new Thread(() -> {
            File source = new File(path.trim());
            try (InputStream in = new FileInputStream(source)) {
                copyAndInstall(in, source.getName(), source.length());
            } catch (Throwable error) {
                ShellLog.crash("装数据失败（-e import）", error);
                dialogLater(getString(R.string.pack_failed_title), oneLine(error));
            }
        }, "jjs-pack").start();
    }

    /**
     * 拷一份进 `<root>/pack/<名字>.part` —— **先问空间，再动手**。
     *
     * 文件名带 `.part`：`find_pack()` 不认它，于是「拷到一半断电」在下次启动时就是
     * 「还没有装数据」（空态 + 装数据入口），不是「半个已安装」。
     */
    private void copyAndInstall(InputStream in, String rawName, long size) throws IOException {
        File root = new File(getFilesDir(), "jjs-root");
        PyObject module = Python.getInstance().getModule("jjsimport");
        File home = new File(module.callAttr("pack_home", root.getAbsolutePath()).toString());
        if (!home.isDirectory() && !home.mkdirs()) {
            throw new IOException("建不出包目录：" + home);
        }
        // ① 动手之前问空间（内核那一个函数算的差额，不是壳里再写一套）。
        // 注意：Chaquopy 的 `PyObject.toJava(Map.class)` 不认 Python dict（真机上当场
        // `ClassCastException: Cannot convert dict object to java.util.Map`，2026-12-05 实测），
        // 所以按 key 取值，不整只转换。
        PyObject plan = module.callAttr("space_plan", root.getAbsolutePath(), size);
        PyObject okObj = plan == null ? null : plan.callAttr("get", "ok");
        PyObject textObj = plan == null ? null : plan.callAttr("get", "text");
        boolean fits = okObj != null && okObj.toBoolean();
        String text = textObj == null ? "" : textObj.toString();
        ShellLog.info("pack", "空间预检：" + text);
        if (!fits) {
            dialogLater(getString(R.string.pack_space_title),
                    text.isEmpty() ? "空间不够" : text);
            return;
        }
        // ② 拷副本（进度只写日志：7.41 GB 的进度条会挡住整屏，用户能从系统通知看到 IO）
        File part = new File(home, safeName(rawName) + ".part");
        if (!part.delete() && part.exists()) throw new IOException("删不掉上次的副本：" + part);
        long copied = 0;
        long started = System.currentTimeMillis();
        try (FileOutputStream out = new FileOutputStream(part)) {
            byte[] buffer = new byte[COPY_BUFFER];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
                copied += read;
            }
            out.flush();
            out.getFD().sync();                        // 把字节交给盘：断电也别只落一半
        } catch (IOException error) {
            part.delete();
            throw error;
        }
        if (size > 0 && copied != size) {
            part.delete();
            throw new IOException("只拷到 " + copied + " / " + size + " 字节，文件没读完");
        }
        long seconds = Math.max(1L, (System.currentTimeMillis() - started) / 1000L);
        ShellLog.info("pack", "副本落盘：" + part.getName() + "（" + copied + " B / "
                + seconds + " s）→ 交给内核验");
        // ③ 交给页面送 path（票 12 留的口子：只送 12 字节头验不了索引与摘要）。
        // **页面可能还没就绪**：内核刚起、`load(url)` 刚发出去的那一刻 `window.JJS` 还不存在
        // （2026-12-05 真机实测：`evaluateJavascript` 照样回 'ok' —— `&&` 短路骗了自己，
        // 结果副本躺在 `pack/` 里、内核一条命令都没收到）。所以按「'late' 就重试」投递。
        final String json = "{\"path\":" + quote(part.getAbsolutePath())
                + ",\"name\":" + quote(part.getName()) + ",\"bytes\":" + copied + "}";
        pendingPack = json;
        ui.post(() -> deliverPack(0));
    }

    /** 把「副本已就绪」这件事交给页面（重试到 `JJS.onPackCopied` 真的接住为止）。 */
    private void deliverPack(int attempt) {
        final String json = pendingPack;
        if (json == null || attempt > 50) return;                 // 50 × 400 ms ≈ 20 s
        String js = "(function(){if(!window.JJS||typeof JJS.onPackCopied!=='function') return 'late';"
                + "try{JJS.onPackCopied(" + json + ");return 'ok';}catch(e){return String(e);}})()";
        web.evaluateJavascript(js, value -> {
            if ("\"ok\"".equals(value)) {
                pendingPack = null;
                ShellLog.info("pack", "页面已收到副本（第 " + (attempt + 1) + " 次投递）");
            } else {
                ui.postDelayed(() -> deliverPack(attempt + 1), 400);
            }
        });
    }

    /** 换包 = 重启内核（`adr/0017` §6 第 4 条：`JJS_PACK` 只在进程启动时读一次）。 */
    private void restartKernel() {
        ShellLog.info("pack", "重启内核（装完数据，让新包进 JJS_PACK）");
        new Thread(() -> {
            try {
                if (Python.isStarted()) {
                    Python.getInstance().getModule("jjsboot").callAttr("stop");
                }
            } catch (Throwable error) {
                ShellLog.info("pack", "收旧内核时出错：" + oneLine(error));
            }
            ui.post(this::bootEmbedded);
        }, "jjs-restart").start();
    }

    /** 竖屏提示只说一次：用产品自己的提示条（`JJS.toast`），不摆第二套布局。 */
    private void schedulePortraitHint(int attempt) {
        if (portraitHinted || attempt > 20) return;
        if (getResources().getConfiguration().orientation != Configuration.ORIENTATION_PORTRAIT) return;
        web.evaluateJavascript(
                "(function(){if(window.JJS&&JJS.toast){JJS.toast(" + quote(getString(R.string.portrait_hint))
                        + ");return 'ok';}return 'late';})()",
                value -> {
                    if ("\"ok\"".equals(value)) {
                        portraitHinted = true;
                        ShellLog.info("ui", "竖屏提示已说一次");
                    } else {
                        ui.postDelayed(() -> schedulePortraitHint(attempt + 1), 500);
                    }
                });
    }

    @Override
    public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        schedulePortraitHint(0);
    }

    // ---------------------------------------------------------------- 设备环的两个入口

    /** `-e facts <包路径>`：把三组读数写进 `<root>/pack-facts.json`（证据环，不进产品 API）。 */
    private void runFactsExtra(File root) {
        String path = stringExtra(getIntent(), EXTRA_FACTS);
        if (path == null) return;
        File out = new File(root, "pack-facts.json");
        PyObject module = Python.getInstance().getModule("jjsimport");
        PyObject got = module.callAttr("facts", path.trim(), out.getAbsolutePath());
        ShellLog.info("facts", "写入 " + out.getAbsolutePath() + "：" + got);
    }

    // ---------------------------------------------------------------- 小工具：对话框 / 名字

    private void dialog(String title, String message) {
        AlertDialog.Builder builder = new AlertDialog.Builder(this).setTitle(title).setMessage(message);
        builder.setPositiveButton(android.R.string.ok, null).show();
    }

    /** 后台线程说话 → 主线程弹框（不弹框就等于让用户对着首页猜）。 */
    private void dialogLater(String title, String message) {
        ui.post(() -> {
            if (!isFinishing()) dialog(title, message);
        });
    }

    private String displayName(Uri uri) {
        String name = null;
        try (Cursor cursor = getContentResolver().query(uri, null, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (index >= 0 && !cursor.isNull(index)) name = cursor.getString(index);
            }
        } catch (Throwable error) {
            ShellLog.info("pack", "读不出文件名：" + oneLine(error));
        }
        if (name == null || name.trim().isEmpty()) name = "pack-" + System.currentTimeMillis() + ".jjspack";
        return name;
    }

    /** 系统选择器给的大小；读不到 → -1（内核那边按 0 算，不挡人也不编数）。 */
    private long declaredSize(Uri uri) {
        try (Cursor cursor = getContentResolver().query(uri, null, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(OpenableColumns.SIZE);
                if (index >= 0 && !cursor.isNull(index)) return cursor.getLong(index);
            }
        } catch (Throwable error) {
            ShellLog.info("pack", "读不出文件大小：" + oneLine(error));
        }
        return -1L;
    }

    /** 落到私有目录的名字：只留安全字符，`.jjspack` 由内核落位时补（`_adopt_final`）。 */
    private static String safeName(String raw) {
        String name = raw == null ? "" : raw.trim();
        int slash = Math.max(name.lastIndexOf('/'), name.lastIndexOf('\\'));
        if (slash >= 0) name = name.substring(slash + 1);
        name = name.replaceAll("[^A-Za-z0-9._~-]", "_");
        if (name.isEmpty()) name = "pack.jjspack";
        if (name.endsWith(".jjspack")) name = name.substring(0, name.length() - ".jjspack".length());
        return name;
    }

    /** JSON 字符串字面量（路径里的反斜杠与引号不能把 `evaluateJavascript` 打穿）。 */
    private static String quote(String text) {
        StringBuilder out = new StringBuilder("\"");
        for (char ch : String.valueOf(text).toCharArray()) {
            switch (ch) {
                case '\\': out.append("\\\\"); break;
                case '"': out.append("\\\""); break;
                case '\n': out.append("\\n"); break;
                case '\r': out.append("\\r"); break;
                case '\t': out.append("\\t"); break;
                default:
                    if (ch < 0x20) out.append(String.format("\\u%04x", (int) ch));
                    else out.append(ch);
            }
        }
        return out.append('"').toString();
    }

    private static void closeQuietly(InputStream stream) {
        if (stream == null) return;
        try {
            stream.close();
        } catch (IOException ignored) {           // 关不掉不影响已经拷完的字节
        }
    }

    /** `-e <名字>` 取一个非空字符串（没给 / 空白 → `null`）。 */
    private static String stringExtra(Intent intent, String key) {
        if (intent == null) return null;
        String value = intent.getStringExtra(key);
        if (value == null) return null;
        value = value.trim();
        return value.isEmpty() ? null : value;
    }

    // ---------------------------------------------------------------- 返回键

    /**
     * 返回键语义的唯一实现（产品决定 Q4-a）：训练中先问一句，别处直接退出。
     *
     * <p>为什么不是「重写 `onBackPressed()` 就完事」：`targetSdk = 36`（`adr/0016` 决定 3），
     * Android 13（API 33）起**预测性返回默认开启**，系统不再回调 `onBackPressed()`，改走
     * `OnBackInvokedDispatcher`；没人注册回调时执行默认行为 = **直接 finish 掉 Activity**。
     * 2026-11-29 真机实测就是这样：训练中按一下返回，`pidof` 当场变空、设备环那边看到的是
     * 「CDP 连接断了」，而「这一局还在进行」对话框一次都没出现。所以两条通路都接到这里，
     * 判断只留一份 —— 票里「返回键行为只有一处实现」这句话靠这个结构兑现。
     */
    private void handleBack() {
        web.evaluateJavascript(
                "(function(){var s=(window.JJS&&JJS.state&&JJS.state.snap)||{};"
                        + "return (s.phase||'')+'|'+(s.screen||'');})()",
                value -> {
                    String raw = value == null ? "" : value.replace("\"", "");
                    if (raw.startsWith("training|")) {
                        askFinish();
                    } else {
                        // 别处一律退出（产品决定 Q4-a「别处 → 退出」）。
                        // 原来这里还有一条 `web.canGoBack()` → `goBack()`：壳里那个历史栈**永远非空**
                        // —— 错误页是 `loadDataWithBaseURL` 写进去的，自己就占一格（2026-11-29 实测：
                        // 错误页上连按两次返回，进程与焦点都不动），于是「别处按返回」什么也不发生。
                        // 壳只加载一个地址，没有「上一页」这个概念，退出就是退出。
                        finish();
                    }
                });
    }

    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() {
        handleBack();                       // API < 33（minSdk 31）走这条
    }

    /** API 33+ 的返回键通路（预测性返回）。不注册 ≈「按返回就是直接退出」。 */
    private void registerBack() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::handleBack);
        }
    }

    /** 训练中按返回：一局的数据只有「结束并结算」才落存档，所以先问一句（产品决定 Q4-a）。 */
    private void askFinish() {
        new AlertDialog.Builder(this)
                .setTitle(R.string.back_busy)
                .setMessage("按「结束并结算」会把这一局存档；按「继续训练」接着这一局。")
                .setPositiveButton(R.string.back_finish, (d, w) -> clickOnPage("session.finish"))
                .setNegativeButton(R.string.back_keep, null)
                .show();
    }

    private void clickOnPage(String dataId) {
        web.evaluateJavascript(
                "(function(){var b=document.querySelector('[data-id=\"" + dataId + "\"]');"
                        + "if(!b) return 'missing';b.click();return 'ok';})()", null);
    }

    // ---------------------------------------------------------------- 地址

    private void load(String url) {
        web.loadUrl(url);
    }

    /** `-e url` 给了才返回它；没给返回 `null`（= 走内嵌内核，不是走 9866）。 */
    private static String urlFrom(Intent intent) {
        if (intent == null) return null;
        String url = intent.getStringExtra(EXTRA_URL);
        if (url == null) return null;
        url = url.trim();
        return url.isEmpty() ? null : url;
    }

    private void hideSystemBars() {
        Window window = getWindow();
        window.setDecorFitsSystemWindows(false);
        WindowInsetsController c = window.getInsetsController();
        if (c != null) {
            c.hide(WindowInsets.Type.systemBars());
            // 手指从边缘下滑仍能临时唤出（2 秒自动缩回）：沉浸是默认，不是牢笼
            c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        }
    }

    // ---------------------------------------------------------------- 错误页

    /** 启动期间的过渡页：黑屏会让人以为崩了（冷启动 1–2 秒也是两秒）。 */
    private String bootingPage() {
        return "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                + "<body style='margin:0;height:100vh;display:flex;align-items:center;"
                + "justify-content:center;background:#111;color:#ddd;"
                + "font:20px/1.6 system-ui,sans-serif'>"
                + "<div style='text-align:center'>"
                + "<h2 style='margin:0 0 12px;font-weight:600'>正在启动内核…</h2>"
                + "<p style='margin:0;color:#888'>第一次会慢一点（界面要解出来）</p>"
                + "</div></body>";
    }

    /** 启动失败：一句话 + 到哪里找日志 + 一个能点的「重试」（不许白屏，也不许只有栈）。 */
    private void showBootError(String why) {
        bootSettled = true;
        String body = "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                + "<body style='margin:0;padding:48px 32px;background:#111;color:#eee;"
                + "font:20px/1.6 system-ui,sans-serif'>"
                + "<h2 style='margin:0 0 16px'>内核没起来</h2>"
                + "<p style='color:#f66'>" + escape(why) + "</p>"
                + "<p style='color:#aaa'>界面目录 <code>files/ui</code>、根目录 "
                + "<code>files/jjs-root</code>；日志在 <code>files/logs/</code>"
                + "（crash.log / shell.log）。</p>"
                + "<p style='color:#aaa'>数据包放 <code>files/jjs-root/pack/*.jjspack</code> 之后重开 APP。</p>"
                + "<p><a href='" + RETRY_URL + "' style='color:#f33;font-size:22px'>重试</a></p>"
                + "</body>";
        web.loadDataWithBaseURL(null, body, "text/html", "utf-8", null);
    }

    private static String escape(String text) {
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }

    /** 内核没连上不许白屏：一张能看懂、能重试的错误页（T9）。 */
    private final class Client extends WebViewClient {
        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request != null && !request.isForMainFrame()) return;
            String url = view.getUrl() == null ? loadUrlOf(view) : view.getUrl();
            String why = error == null ? "" : String.valueOf(error.getDescription());
            ShellLog.info("web", "页面加载失败 " + url + "：" + why);
            view.loadDataWithBaseURL(null, errorPage(url, why), "text/html", "utf-8", null);
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request == null ? null : request.getUrl();
            if (uri != null && "jjs".equals(uri.getScheme())) {
                bootEmbedded();                       // 错误页上的「重试」
                return true;
            }
            return false;
        }

        private String loadUrlOf(WebView view) {
            return view.getOriginalUrl() == null ? DEFAULT_URL : view.getOriginalUrl();
        }

        private String errorPage(String url, CharSequence why) {
            String howto = embedded
                    ? "内嵌内核没连上：先看 <code>files/logs/crash.log</code>；"
                      + "数据包缺失不影响启动（首页会说「还没有行情数据」）。"
                    : "PC 上起内核：<code>python tools\\exp.py</code>；"
                      + "再确认 <code>adb reverse tcp:PORT tcp:PORT</code> 没掉。";
            return "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                    + "<body style='margin:0;padding:48px 32px;background:#111;color:#eee;"
                    + "font:20px/1.6 system-ui,sans-serif'>"
                    + "<h2 style='margin:0 0 16px'>内核没连上</h2>"
                    + "<p style='color:#aaa'>" + escape(url) + "</p>"
                    + "<p style='color:#aaa'>" + escape(String.valueOf(why)) + "</p>"
                    + "<p>" + howto + "</p>"
                    + "<p><a href='" + url + "' style='color:#f33;font-size:22px'>重试</a></p>"
                    + "</body>";
        }
    }
}

package com.juejinshu.shell;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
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
import java.util.Arrays;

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

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        ShellLog.init(this);                            // 未捕获异常先落文件，再做别的
        WebView.setWebContentsDebuggingEnabled(true);   // 设备环接管的前提（只在 debug 壳里）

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
            File pack = firstPack(new File(files, "pack"));
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(getApplicationContext()));
            }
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

    /** `files/pack/` 里第一个 `*.jjspack`（按名字排序：推进去几个也只用一个，选择可复现）。 */
    private static File firstPack(File dir) {
        File[] packs = dir.listFiles((d, name) -> name.endsWith(".jjspack"));
        if (packs == null || packs.length == 0) return null;
        Arrays.sort(packs);
        return packs[0];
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
                + "<p style='color:#aaa'>数据包放 <code>files/pack/*.jjspack</code> 之后重开 APP。</p>"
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

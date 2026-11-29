package com.juejinshu.shell;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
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

/**
 * 调试壳（P3a）：一个 WebView，加载**已经在跑**的内核地址。
 *
 * <p>这里做的四件事就是 P3 里「容器负责窗口」的全部内容：
 * 全屏沉浸（系统栏可临时唤出，2 秒自己缩回去）、跟随用户旋转、返回键语义、
 * 以及 `setWebContentsDebuggingEnabled` —— 设备环的 CDP 从
 * {@code localabstract:webview_devtools_remote_<pid>} 接管，和 Edge 那条路同一个驱动。
 *
 * <p>地址来源：`am start -n com.juejinshu.shell/.MainActivity -e url http://127.0.0.1:PORT/`，
 * 缺省 {@value #DEFAULT_URL}（`adb reverse` 固定端口时用）。
 */
public class MainActivity extends Activity {

    static final String DEFAULT_URL = "http://127.0.0.1:9866/";
    private WebView web;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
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
        load(urlFrom(getIntent()));
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        // 开发循环：换个端口重开一次 `am start` 就换地址，不用重装
        if (intent != null) load(urlFrom(intent));
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        // 临时唤出的系统栏缩回去之后要把沉浸态再挂一次
        if (hasFocus) hideSystemBars();
    }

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

    private void load(String url) {
        web.loadUrl(url);
    }

    private static String urlFrom(Intent intent) {
        String url = intent == null ? null : intent.getStringExtra("url");
        if (url == null || url.isEmpty()) return DEFAULT_URL;
        return url;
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

    /** 内核没连上不许白屏：一张能看懂、能重试的错误页（T9）。 */
    private final class Client extends WebViewClient {
        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request != null && !request.isForMainFrame()) return;
            String url = view.getUrl() == null ? loadUrlOf(view) : view.getUrl();
            view.loadDataWithBaseURL(null, errorPage(url, error == null ? "" : error.getDescription()),
                    "text/html", "utf-8", null);
        }

        private String loadUrlOf(WebView view) {
            return view.getOriginalUrl() == null ? DEFAULT_URL : view.getOriginalUrl();
        }

        private String errorPage(String url, CharSequence why) {
            return "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                    + "<body style='margin:0;padding:48px 32px;background:#111;color:#eee;"
                    + "font:20px/1.6 system-ui,sans-serif'>"
                    + "<h2 style='margin:0 0 16px'>内核没连上</h2>"
                    + "<p style='color:#aaa'>" + url + "</p>"
                    + "<p style='color:#aaa'>" + why + "</p>"
                    + "<p>PC 上起内核：<code>python tools\\exp.py</code>；"
                    + "再确认 <code>adb reverse tcp:PORT tcp:PORT</code> 没掉。</p>"
                    + "<p><a href='" + url + "' style='color:#f33;font-size:22px'>重试</a></p>"
                    + "</body>";
        }
    }
}

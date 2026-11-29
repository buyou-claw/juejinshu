package com.juejinshu.shell;

import android.content.Context;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * 壳自己的日志：全在 {@code files/logs/}（P3b 票 06 的「崩溃与内核错误落文件」）。
 *
 * <p>两份文件，分工不同：
 *
 * <ul>
 *   <li>{@code shell.log} —— 启动流水（解出几步、包叫什么、内核在哪个端口、解出失败的原因）；
 *   <li>{@code crash.log} —— **未捕获异常**。闪退之后只剩「闪退」是最难查的那种现场：
 *       Android 的默认行为是把栈打到 logcat 然后杀进程，而用户手上没有 logcat。
 *       这里先落文件、再交给原来的处理器（进程该杀还是杀，不留下半死不活的 APP）。
 * </ul>
 *
 * <p>取出来（debug 包 {@code run-as} 可用）：
 *
 * <pre>
 * adb shell run-as com.juejinshu.shell cat files/logs/crash.log
 * adb shell run-as com.juejinshu.shell ls -l files/logs/
 * </pre>
 *
 * <p>超过 {@value #MAX_BYTES} 字节就滚一份 {@code .1} 再重头写：日志不该把私有目录吃满。
 */
final class ShellLog {

    /** 单个文件的上限（滚一份 `.1`）。 */
    private static final long MAX_BYTES = 256 * 1024;
    /** 启动流水；壳里所有「这一步做了什么」都往这里写。 */
    static final String SHELL = "shell.log";
    /** 未捕获异常。 */
    static final String CRASH = "crash.log";

    private static File dir;
    /** 钩子只挂一次（Activity 重建会再进 `init`，不设防会套娃：一次崩溃写 N 遍）。 */
    private static boolean hooked;
    private static final SimpleDateFormat STAMP =
            new SimpleDateFormat("yyyy-MM-dd HH:mm:ss.SSS", Locale.US);

    private ShellLog() {
    }

    /** 定好目录并把未捕获异常的处理器挂上（{@code onCreate} 里第一件事）。 */
    static synchronized void init(Context context) {
        dir = new File(context.getFilesDir(), "logs");
        //noinspection ResultOfMethodCallIgnored
        dir.mkdirs();
        if (hooked) return;
        hooked = true;
        final Thread.UncaughtExceptionHandler previous = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            crash("未捕获异常（线程 " + (thread == null ? "?" : thread.getName()) + "）", error);
            if (previous != null) previous.uncaughtException(thread, error);   // 原处理器照叫：该杀就杀
        });
    }

    /** 目录（{@code init} 之前是 null）。 */
    static synchronized File dir() {
        return dir;
    }

    static void info(String tag, String message) {
        write(SHELL, tag, message);
    }

    /** 记一次崩溃：一句话 + 完整栈。 */
    static void crash(String where, Throwable error) {
        write(CRASH, where, error == null ? "（没有异常对象）" : stack(error));
    }

    private static void write(String file, String tag, String message) {
        File target;
        synchronized (ShellLog.class) {
            if (dir == null) return;                     // 还没 init：宁可丢一行，不许崩
            target = new File(dir, file);
        }
        String line = STAMP.format(new Date()) + " [" + tag + "] " + message + "\n";
        try (Writer out = new OutputStreamWriter(
                new FileOutputStream(target, true), StandardCharsets.UTF_8)) {
            out.write(line);
        } catch (IOException ignored) {
            // 日志写不进去不是产品故障：真正的失败会由错误页说
        }
        rotate(target);
    }

    private static void rotate(File target) {
        if (target.length() <= MAX_BYTES) return;
        File old = new File(target.getParentFile(), target.getName() + ".1");
        //noinspection ResultOfMethodCallIgnored
        old.delete();
        //noinspection ResultOfMethodCallIgnored
        target.renameTo(old);
    }

    /** 栈 → 文本（{@code crash.log} 里那一份）。 */
    static String stack(Throwable error) {
        StringBuilder text = new StringBuilder();
        text.append(error.getClass().getName()).append(": ").append(error.getMessage()).append('\n');
        for (StackTraceElement frame : error.getStackTrace()) {
            text.append("    at ").append(frame).append('\n');
        }
        Throwable cause = error.getCause();
        if (cause != null && cause != error) {
            text.append("由 ").append(cause.getClass().getName()).append(" 引起: ")
                    .append(cause.getMessage()).append('\n');
        }
        return text.toString();
    }
}

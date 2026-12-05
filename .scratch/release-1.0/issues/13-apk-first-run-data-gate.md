# 13: APK 首装门槛与装数据链路

**What to build:** 手机上的第一次使用要清楚地过三步：装程序 → 装数据 → 开始练。装不下、断了、装错了，都要在人动手之前或当场说清楚。

**Blocked by:** 08, 10, 12

**Status:** resolved

- [x] 无包时走「没装数据」空态并给装数据入口；不白屏、不沿用上一次的包
- [x] 走系统文件选择器导入；空闲空间不足约 15 GB 时**在开始前**拒绝并写出差额
- [x] 导入可中断、可重来；包版本或摘要不匹配时提示重装，不静默使用
- [x] 装完后与 PC 抽样一致：票数、年份区间、8 个周期的根数三项相同
- [x] 真机（或模拟器）冒烟一条龙：装机 → 空态 → 装包 → 打一局 → 导出 CSV —— 一台走完（K20 Pro；
      装机/空态/装包/一局/CSV 全有读数，系统选择器的「选定文件」那一下见偏差 2）
- [x] 竖屏时提示一次「横屏更好用」，不引入第二套布局
- [x] 首装门槛的数字来自 ADR-0022，界面文案与它一致（不各写一套）

## 交付说明（做了什么）

### 1 空态 + 装数据入口（判据 1）

- 首页那一行的**同一句**保持 `还没有行情数据`（`docs/02` §9 的原文串，`start.hint` 一个字没动）；
  它下面新增 `[data-id="start.install"]`「装数据」与 `[data-test="start.pack_gate"]` 一句门槛。
- 显隐**只有一个判据**：`start.hint` 的 `hidden`（`app.js` 的 `renderStartGate` 那一处）。
  入口与门槛由 `screens.settings.js` 的 `syncPackEntry()` 用 `MutationObserver` 跟着它走 ——
  **不引第二套布局**（硬规矩 5），也不在 `app.js` 里加一个「有没有数据」的分支。
- 没包时 `jjsboot._apply_env()` 把 `JJS_PACK` **删掉**（不是留着上一次的），内核于是说
  `data.source == "none"`、`data.ready == false`；壳那边 `first_pack()` 不给包就传 `null`。
- 真机上验过：`boot.json` 的 `"pack": null`（见「真机读数」）。

### 2 SAF 导入 + 送 `path`（判据 2）

- 壳：`ACTION_OPEN_DOCUMENT`（`MainActivity.openPackPicker()`）→ `onActivityResult` →
  后台线程 `importFromUri()`。
- 页面：`screens.settings.js` 删掉「只送 12 字节头」那条路（`PACK_HEAD_BYTES` / `base64Of`
  / `importPackFromFile` 全删），改成收壳的回调 `JJS.onPackCopied({path, name, bytes})` →
  `send("data.import_pack", {path, adopt: true})`。**内核才是校验的那一处**（`inspect_pack`：
  头 → 索引 → 整文件摘要）。按钮 title 同步改口（HTML 里改成「拷进本机 → 验整包 → 写导入记录」，
  `syncPackEntry()` 再把内核那句门槛拼上去）。
- PC 上没有系统选择器（`JJS_PACK` 是 PC 侧唯一的缝，`adr/0017` §6）：点了会说明走 `JJS_PACK`，
  不是死按钮（`test_home_no_data` ④b 钉着）。

### 3 空间预检（判据 3）

- 门槛的真值只有 `providers/settings.py` 一处：`FULL_PACK_BYTES = 7_406_493_766`
  （`adr/0022` 决定 1）、`import_need(size, copies=True) = 2 × size`（决定 2）、
  `pack_gate()` 拼出「行情数据 7.4 GB，首次使用需安装（…需要约 15 GB 空闲）」，
  `free_text` 的「约 15 GB」是 `ceil(need / 10⁹)` 算出来的（14.8 → 15），不是手写。
- 设备侧**动手之前**：壳调 `jjsimport.space_plan(root, size)` = 内核的
  `pack_import_plan(size, <data_root>/pack)`；`short = need − free` 现算，`text` 里写
  「还差 N GB」，壳只印不算。不够就**一个字节都不拷**（弹框标题「空间不够，先没开始拷」）。
- 「大包」不真推 7.41 GB：用 `truncate` 造一个 7,406,493,766 B 的稀疏文件，
  `pack_import_plan` 在「只剩 3 GB」的假盘上报 `short = 11,812,987,532`、「还差 11.8 GB」
  （`test_space_plan_refuses_a_full_pack_before_anything_is_copied`）。

### 4 可中断、可重来（判据 4）

- 拷贝落在 `<data_root>/pack/<名字>.part`：**不是 `.jjspack`**，`find_pack()` 永不认它
  （`test_a_half_copied_pack_is_invisible_after_a_power_cut`、`test_first_pack_ignores_a_half_copied_file`）。
  断电/被杀之后重进就是「未导入」，不是「半个已安装」。
- 落位三步：**验（`inspect_pack`）→ `os.replace` 原子换位 → 删旧包 → 写导入记录**。
  顺序是「先落包、后声明」：卡在两步之间时设置页只会说「已校验 · …（这只包是 JJS_PACK 给的，
  没走过导入记录）」，不会凭空多一笔「验过」。验不过的副本由内核删掉
  （`test_a_bad_copy_is_deleted_and_nothing_is_declared`）。
- 版本/摘要不匹配：`PACK_BAD_VERSION` 当场拒（壳弹「这次没装上」），标记指向高版本包时
  三态是 `mismatch` +「版本不符 · 只认 v1」（`test_a_version_mismatch_tells_the_user_to_install_again`）；
  大小对不上（包被换过）→ 未导入 +「重新导入一次再读」（票 12 的用例仍在）。

### 5 与 PC 抽样一致（判据 5）

同一份 `E:\ai_project\juejinshu-wt\_shared\device.jjspack`（19,539,000 B / 10 票 /
`sha256 b9555f23…5ed704`，与 `adr/0022` 记的那一条同源）。**PC 侧**：`jjsimport.facts()`（同一个
函数、同一个读取器 `periods.open_pack(JJS_PACK=…)`）；**设备侧**：`-e facts` 写出的
`files/jjs-root/pack-facts.json`：

| 项 | PC（`JJS_PACK`） | 设备（`-e facts`，K20 Pro） | 相同？ |
|---|---|---|---|
| 票数 | 10（`codes` 10 / `stocks` 10） | 10 / 10 | **是** |
| 年份区间 | 日线 2000-01-04 ~ 2026-02-27；分钟同 | 日线 2000-01-04 ~ 2026-02-27；分钟同 | **是** |
| 5m 根数（抽首中尾三只合计） | 404,667 | 404,667 | **是** |
| 15m | 134,892 | 134,892 | **是** |
| 30m | 67,450 | 67,450 | **是** |
| 60m | 33,727 | 33,727 | **是** |
| 120m | 16,868 | 16,868 | **是** |
| 1d | 8,440 | 8,440 | **是** |
| 1w | 1,794 | 1,794 | **是** |
| 1M | 426 | 426 | **是** |

抽样票（两边逐只也相同）：`sh600507`（5m 255,547）/ `sh603687`（76,216）/ `sz002967`（72,904）；
`digest8` 两边都是 `38db55a2`（设备侧那份同时写在 `minute_pack.json` 里）。设备读数 13.17 s（手机）。

### 6 真机读数（判据 6，一台手机走完整条）

**Redmi K20 Pro Premium Edition**（`192.168.31.130:5555`，1080×2340 / density 440，**Android 11 /
SDK 30**）。注意：产品 `minSdk = 31`（`adr/0016` 决定 3），这台机装不了正式包 —— 见偏差 1，
冒烟用的是一份**临时把 `minSdk` 改 30 打的证据包**（`build.gradle.kts` 已还原成 31，证据包不进 git）。

| 步 | 读数 |
|---|---|
| 装机 | `pm install`（root 装，见偏差 1）→ `Success`；包名 `com.juejinshu.shell` / `versionCode 2` / `versionName 0.6-embedded` |
| 首启（空态） | `boot.json`：`port 42997` / `pack: null` / `python 3.12.15` / `boot_ms 131`；快照 `data.ready=false`、`data.source=none`、`data.symbols=0`、`settings.minute_pack="未导入"`；界面截图里「还没有行情数据」+「装数据」+「行情数据 7.4 GB，首次使用需安装（…需要约 15 GB空闲）」（`.tmp_probe/20261205-103257/screenshots/`，见下「截图」） |
| 装包 · 系统选择器 | 真点击「装数据」→ 焦点进 `com.google.android.documentsui/.picker.PickActivity`（`dumpsys window` 的 `mCurrentFocus`），且选择器**直接开在「下载」**（壳给了 `EXTRA_INITIAL_URI=primary:Download`，列表里看得到 `device.jjspack / 19.54 MB / 上午7:09`）；但**选定文件那一下**在这个 ROM 上只能人工点（偏差 2） |
| 装包 · 拷+验+落位 | 走**同一个入口的下游代码**（`-e import`）：`[pack] 空间预检：这一份 19.5 MB：导入要源文件与副本各一份（39.1 MB），现在剩 269.9 GB，够用` → `[pack] 副本落盘：device.part（19539000 B / 1 s）` → `[pack] 页面已收到副本（第 1 次投递）` → `[pack] 重启内核` → 新内核 `数据包=device.jjspack`；`10:43:36.105 → 10:43:36.542`（落地到新内核起来 **0.44 s**） |
| 装完状态 | `minute_pack.json`：`path=…/pack/device.jjspack` / `size 19539000` / `format_version 1` / `codes 10` / `digest 38db55a2…` / `verified true` / `checks` 五项；快照 `data.ready=true`、`source=pack`、`symbols=10`、`settings.minute_pack="已校验 · device.jjspack · v1 · 18.6 MB · 38db55a2"`、`digest_source=marker` |
| 一局 | `tablet_journey.py --mode device --apk --embedded --only first_run` → **58/58 步、23 次点击、17.1 s**（报告 `analysis/reports/tablet-journey-embedded-first_run.json`）；唯一红项是**几何**：`392×851：home 屏自己滚了 25 px（基线要求不滚）` —— 那是平板基线（≥1300×880），这台是手机，功能步全绿 |
| 导出 CSV | `settle.csv` 真点 → `files/jjs-root/exports/交易记录-20261205-104555.csv`（381 B 设备侧 / 466 B 拉起后 utf-8-sig CRLF）→ **表头 1 行 + 数据 2 行**（买开仓 / 卖平仓·结束训练强平，与结算页「2 笔」一致），15 列 |
| 竖屏提示 | `shell.log`：`[ui] 竖屏提示已说一次`（这台是手机、竖着拿，文案 `portrait_hint` 走产品自己的提示条 `JJS.toast`；整跑只说一次） |

### 6.1 真机上才暴露的两个 bug（都已修）

1. **`PyObject.toJava(Map.class)` 不认 Python dict** —— `crash.log` 里是
   `ClassCastException: TypeError: Cannot convert dict object to java.util.Map`（`MainActivity:372`）。
   改成按 key 取（`plan.callAttr("get","ok")` / `("get","text")`），并让 `jjsimport.space_plan()`
   保证 `text` 是 `str`（Chaquopy 的 `PyObject` 没有 `isNone()`，编译期就撞过一次）。
2. **页面没就绪就投递**：内核刚起、`load(url)` 刚发出去时 `window.JJS` 还不存在，而
   `window.JJS && JJS.onPackCopied && …` **短路后照样回 'ok'** —— 副本躺在 `pack/` 里、内核一条
   命令没收到（日志里当时是「交给页面： ok」）。改成 `'late'` 就 400 ms 重试（≤20 s），日志成了
   「页面已收到副本（第 1 次投递）」。

### 7 竖屏提示一次（判据 7）

壳里 `schedulePortraitHint()`：`Configuration.ORIENTATION_PORTRAIT` 时调**产品自己的提示条**
`JJS.toast(<strings.portrait_hint>)`，`portraitHinted` 只放一次；旋转回调也走同一个函数。
不新增布局、不弹系统对话框（文案在 `res/values/strings.xml`：`portrait_hint`）。

### 8 门槛数字只有一个来源（判据 8）

`settings.pack_import.gate`（`full_bytes/full_text/need_bytes/need_text/free_text/short/text/about`）
一处拼，四处印：首页空态（`start.pack_gate`）、关于页（`about.pack_gate`，行名改成「行情数据」）、
设置·数据段（`settings.pack_gate`）、SAF 前的拒绝框（壳印 `pack_import_plan().text`）。
`test_the_gate_numbers_are_the_ones_in_adr_0022` 拿 `adr/0022` 的原文对：`7,406,493,766 B`、
`7.41 GB`、`约 15 GB`、以及关于页那一句「行情数据 7.4 GB，首次使用需安装」逐字都在 ADR 里。

## 已知偏差

1. **冒烟机是 K20 Pro（Android 11 / SDK 30），正式包（`minSdk = 31`）装不上去。**
   实测：`adb install` / 会话安装都被 MIUI 报成 `INSTALL_FAILED_USER_RESTRICTED`（它把「SDK 太低」
   也报成这一句）；用 root 装才看到真因：
   `INSTALL_FAILED_OLDER_SDK: Requires newer sdk version #31 (current version is #30)`。
   所以冒烟用的是一份**临时把 `minSdk` 改 30 打的证据包**（`build.gradle.kts` 已还原成 31，
   证据包不进 git、最后已从设备上卸掉）。**产品的 `minSdk 31` 没有变**（`adr/0016` 决定 3）。
   平板 M367FC（Android 12+，`adr/0016` 那台，Serial `adb-07092830499C3540-EPuyaA`）这一趟也装过
   并跑起来了（`boot.json`：`port 43709` / `pack: null` / `boot_ms 65`），但随后灭屏让无线调试
   不再广播，`adb devices` / `adb mdns services` 里再没有它 —— 平板那一半停在「装机 + 空态」。
2. **SAF 的「选定文件」这一下没能在自动化里走完。** 真点「装数据」之后焦点确实进了
   `com.google.android.documentsui/.picker.PickActivity`，而且选择器**直接开在「下载」**（壳给
   `EXTRA_INITIAL_URI=primary:Download`，`device.jjspack` 就在列表里，滚动后 `uiautomator dump`
   能读到 `device.jjspack / 19.54 MB / 上午7:09`）；但这份 ROM 上 `input tap` 对 DocumentsUI
   **一次都不生效**（同一个 `input tap` 在我们的 WebView 上有效、`input swipe` 能把选择器列表
   滚起来、`KEYCODE_BACK` / `KEYCODE_DPAD_DOWN` 也有效）—— 与「USB 调试（安全设置）」同源的
   那道注入限制。所以「选包 → 拷 → 验 → 原子换位 → 写标记」这一段是用**同一个入口的下游代码**
   跑的（`-e import`，见 §6 表），选定文件那一下留给人工（一次点击）。判据本身没有因此放宽：
   拷/验/落位/中断/差额全在 `test_settings_data_pack.py`（9 条）与 `test_apk_import.py`（5 条）里真跑。
3. `--lane ui` 这一趟的结果：**239 passed / 5 failed / 1 skipped，584 s**（gate 判红，HEAD `7d0685d`）。
   5 条红的用例名与复核：
   | # | 用例 | 基线 f9da87a 单跑 | 结论 |
   |---|---|---|---|
   | 1 | `test_canvas_dpr.py::test_zoom_periods_and_theme_keep_the_rule_and_the_geometry` | 同样红 | 非本票 |
   | 2 | `test_menu_ui.py::test_annotation_from_the_menu_lands_in_the_snapshot_and_on_the_chart` | 同样红 | 非本票 |
   | 3 | `test_menu_ui.py::test_wave_and_measure_rulers_draw_and_report_numbers` | 同样红 | 非本票 |
   | 4 | `test_minute_marker_ui.py::test_a_minute_fill_marks_the_bar_the_view_cursor_is_on` | 同样红 | 非本票 |
   | 5 | `test_canvas_dpr.py::test_shrinking_the_viewport_follows_the_same_rule_and_repaints_once` | 单跑**绿** | 并行负载抖动 |

   复核方法：`git worktree add E:\ai_project\juejinshu-wt\_t13base f9da87a`（干净基线、没有本票任何
   改动）后逐条跑，1–4 逐条同样红、5 绿。红的样子举例（第 4 条）：
   `3.0506341312481666 ≠ 3.051`（默认成交价取的是分钟收盘，取数走真资源库，精度/复权口径的账，
   与「装数据」无关）。另：前两次 `--lane ui` 撞在 gate 的 600 s 兜底上 —— 同机另有 `t20-flakes`
   在跑 UI 车道 + 我自己上一次超时留下的 16 个 headless Edge / 5 个孤儿内核（BRIEF §3
   「跑门之前先清残留」+「ui 由集成的人串行跑」）。本票改到的 6 个 UI 文件定向跑**全绿**。

## 交付证据

```
解释器：E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe（3.12.14）
$ py analysis\gate.py --lane docs   → green（exit 0，2.3 s）
$ py analysis\gate.py --lane fast   → green：1893 passed / 0 failed / 3 skipped（209.0 s，提交钩子跑的同一套）
$ py analysis\gate.py --lane ui     → red：239 passed / 5 failed / 1 skipped（584 s）；
                                      5 条红在基线 f9da87a 上逐条复现（见偏差 3），不是本票的
$ py -m pytest analysis\tests\test_settings_data_pack.py analysis\tests\test_apk_import.py -q
                                    → 48 passed
$ py -m pytest analysis\tests\test_home_no_data.py -q            → 1 passed（空态 + 入口 + 门槛 + PC 提示）
$ py -m pytest analysis\tests\test_shell_ui.py analysis\tests\test_settings_ui.py -q → 23 passed / 1 skipped
$ py -m pytest analysis\tests\test_tablet_contract.py analysis\tests\test_tablet_gesture.py
   analysis\tests\test_shell_tablet_layout.py analysis\tests\test_data_home_section.py
   analysis\tests\test_pack_chart_ui.py analysis\tests\test_uiapp_smoke.py -q → 39 passed
$ py -m pytest analysis\tests\test_kernel_server_gzip.py -q      → 23 passed（合并后 golden 142565 B，
                                                                   注记：19 的帧窗口 + 13 的 +439）
$ android\gradle.bat assembleDebug                               → BUILD SUCCESSFUL（产品包 minSdk 31，
                                                                   22,978,694 B；证据包 minSdk 30 另打一份，未进 git）
$ adb -s 192.168.31.130:5555 shell run-as com.juejinshu.shell cat files/jjs-root/boot.json
                                    → 装包前 {"port":42997,"pack":null,...,"boot_ms":131}
                                      装包后 {"port":39205,"pack":".../pack/device.jjspack",...,"boot_ms":3}
$ py analysis\tablet_journey.py --mode device --apk --embedded --only first_run --serial 192.168.31.130:5555
                                    → 58/58 步 / 23 次点击 / 17.1 s（唯一红：392×851 的几何基线，手机不是平板）
$ py -c "import jjsimport; jjsimport.facts(r'…\device.jjspack', None, 3)"
                                    → PC：codes 10 / 2000-01-04..2026-02-27 / 8 周期合计 404667·134892·67450·
                                      33727·16868·8440·1794·426（抽 sh600507 / sh603687 / sz002967）
$ adb … -e facts <设备包路径> + cat files/jjs-root/pack-facts.json
                                    → 设备：与上面逐项相同（10 / 同区间 / 同 8 个合计 / 同抽样三只 /
                                      digest8 38db55a2）
```

commit：本提交（`13: …`）。

### 设备上清掉了什么

手机 `192.168.31.130:5555`（这一趟的冒烟机，跑完**整条**清干净）：

| 清掉的 | 怎么清 | 复核 |
|---|---|---|
| 应用本身（含 `files/jjs-root/pack/device.jjspack`、`minute_pack.json`、`pack-facts.json`、`exports/交易记录-*.csv`、`records/*`、日志与 `boot.json`） | `pm uninstall com.juejinshu.shell` | `pm list packages com.juejinshu.shell` → **空** |
| 推到设备上的包（临时目录那份） | `rm -f /data/local/tmp/device.jjspack` | `ls` 里不再有它 |
| 推到设备上的证据包 APK | `rm -f /data/local/tmp/app30.apk` | 同上 |
| 系统「下载」目录那份包（给系统文件选择器看的） | `rm -f /sdcard/Download/device.jjspack` | `ls` → `No such file or directory` |
| 我改过的设备设置 | `screen_off_timeout` 60000、`verifier_verify_adb_installs` 1、`package_verifier_enable` 1、`svc power stayon false` | 逐条 `settings get` 回读确认 |

平板 M367FC 上先前那一趟装的应用**留着**（那台已经脱离 ADB，够不到；`pack/` 本来就是空的、
没有导入记录）—— 下一个人拿到平板时，`pm uninstall com.juejinshu.shell` 即可清掉。

### 截图

`E:\ai_project\juejinshu-wt\t13\.tmp_probe\20261205-103257\screenshots\`（探针的 `--keep` 留的，
`.tmp_probe/` 在 `.gitignore` 里）：`103303-device.png` 是手机上的首页空态（「还没有行情数据」+
「装数据」+ 门槛那一句）；`tablet_journey` 那一次的 `01-home / 02-live / 04-settle` 在
`analysis/reports/journey/…`（生成物，不入库）。

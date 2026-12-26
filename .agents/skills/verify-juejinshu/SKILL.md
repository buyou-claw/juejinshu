---
name: verify-juejinshu
description: 驱动掘金鼠双盲训练器的真实界面并出证据——PC 浏览器（headless Edge + CDP）与 Android 平板（ADB + 同一条 CDP）两条路，最小到「一局真的能打完」。改动 juejinshu/ui/**、做平板阶段（P1–P4）、或要交一份「体验过」的证据时用它。
---

# verify-juejinshu

这个仓库的验证不是「跑一下测试」，是**像用户一样把一局打完**，再拿内核与界面同时给出的数字说话。
本 skill 只写「怎么驱动、证据放哪、收尾收什么」。判据与阈值在仓库文档里，别在这儿抄第二份。

**用之前先确认你要的是哪一种**：

| 你要证明 | 走哪条 |
|---|---|
| 39 个功能入口一条没坏 | `python analysis\accept_v0.py`（39 步真点击走完一局，退出码即结论） |
| 一局在 PC 上真的打得完（含切周期、指标、画线、大盘、结算、存档） | `python analysis\tablet_journey.py --mode sim` |
| 一局在**平板上**真的打得完（触摸） | `python analysis\tablet_journey.py --mode device --only first_run` |
| 平板上的排布/触控命中有没有退化 | `python analysis\tablet_lab.py`（四视口 + 旋转 + 与 PC 模拟对照） |
| 提交前的地板 | `python analysis\gate.py --lane docs,fast` |

## Launch

**别自己手起进程**：下面所有入口都会用 `analysis/uiapp.App` 起一份**独立**内核（`JJS_ROOT` 临时根、
`JJS_PORT=0`）并读 `ready.json` 等就绪，收尾自己收掉。只有在排查「起不来」时才手起：

```powershell
$py = "<主克隆>\.venv\Scripts\python.exe"   # 主 clone 的 venv，worktree 共用；换机只改这一行
$env:JJS_ROOT = "$env:TEMP\jjs-manual"; $env:JJS_PORT = "0"
$env:JJS_READY_FILE = "$env:JJS_ROOT\ready.json"
$env:JJS_RESOURCE_LIB = "<资源库目录>"   # 或设 YF_RESOURCE_LIB
& $py -m juejinshu serve          # 就绪行：[juejinshu] kernel on http://127.0.0.1:<port>/
```

要一个能看的窗口给人眼：`start.cmd` 或 `python tools\exp.py <场景>`（场景见 `docs/06`）。
**解释器**：`.python-version` 是 3.12；PATH 上的 `python` 可能是 3.14 且缺 `websockets`，先换解释器再查代码。

## Doctor

开跑前问一句「这台机器现在值不值得驱动」。两档，都是只读：

```powershell
python tools\exp.py --check --all              # 应用侧：7 个场景各起一次内核 → 快照 → 需要开局的发 train.start（约 4 s，退出 0/1/2）
python analysis\tablet_lab.py --doctor         # 真机侧：解释器/资源库/Edge/websockets/adb/设备/平板是否分屏（退出 0 可驱动 / 2 先修）
```

`--doctor` 红在任何一条（缺资源库、adb 没连、平板还在分屏）都是**环境**问题，别当成产品红。
真机环还需要两个环境变量：`set ADB=<adb.exe>`、`set ADB_SERIAL=<ip:port>`
（adb 用 `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe` 或 `set ADB=` 指定；两台设备时 `--serial` 必须给）。

## Drive

三条已存在的驱动层，都按 `data-id` 点元素中心（**不是** `element.click()`，也没人用坐标硬编码）：

- `analysis/accept_v0.py` —— 39 步验收。`--selfcheck` 会故意改坏一条断言，用来证明门有牙齿（`--lane teeth`）。
- `analysis/journey.py` —— 真人路径引擎，数据在 `analysis/ux/journeys/*.json`（含 PC 六条与需触控的 `drawings_touch` / `user_cycle`）；`--only <name>`、`--list`。
- `analysis/tablet_journey.py` —— 同一批 journey 放到平板条件下：`--mode sim`（钉 1363×909 + DPR 2.5 + 假 touch）、
  `--mode device`（真平板，点击派发成触摸）。默认跑 `full_cycle` + `first_run`，`--all` 跑全套，含 `user_cycle`。
- `analysis/tablet_lab.py` —— 平板几何契约（四视口 / 旋转 / 逐项对照 PC 模拟），不玩局，只量。
- 内核侧只读探针：`expect_snapshot` 读 `/api/snapshot` 的一个值；**它不驱动任何东西**。

真机链路的四个坑（照抄会撞）：

1. 开页必须 `am start --windowingMode 1`，否则分屏里量到的是 1222×764，不是基线；
2. `adb forward tcp:<P> localabstract:chrome_devtools_remote` 拿到的是平板 Edge 的 DevTools，
   `cdp.CDP.attach(ws)` 直接接管，`touch_mode=True` 让点击变成触摸；
3. 触摸屏**没有右键**：带 `right_click_menu` 的旅程（`full_cycle` / `drawings`）在真机上会停在第一步记
   `blocked`，那是 P2 工具轨的范围，不是红；
4. 真机内核根**每轮新建**（固定目录会让第二轮第一步红在「0 局 vs 1 局」）。

## Evidence

报告都落 `analysis/reports/`，判红只看数字与命中层，截图只留证：

| 文件 | 谁写 |
|---|---|
| `gate.json` | `gate.py --lane …`（含每条车道的 passed/failed/耗时） |
| `accept_v0.json` | 39 步 |
| `journey.json` | 六条旅程 |
| `tablet-sim.json` | 平板几何 sim 环（`--lane ui` 里的 `test_tablet_contract.py`） |
| `tablet-device.json` | 平板几何 device 环 + 与 sim 的逐项对照 |
| `tablet-journey-sim.json` / `-device.json` | 体验环：一局的逐步记录 + 检查点几何 |

失败现场（诊断包）：`analysis/reports/journey/<stamp>/<journey>/`，含 `dom.json`（每个 data-id 的盒子）、
`snapshot.json`（内核快照全文）、`state.sent`（界面发出去的每条命令与结果）、`shot-fail-step-N.png`。
**读 `state.sent` 是最快的一条**：它直接告诉你「界面到底发了什么」，比看截图快。

证据标准（照做，别降级）：

- 走真实用户路径，不调内部 setter、不走测试专用端点；
- 一局的收尾要有内核数字，例如 `settle.summary = '跨度 313 天 · 持仓 1 天 · 2 笔'`、
  回首页 `home.stat.sessions = '1 局'`；只说「界面看着对」不算；
- 动作与结果都要留，别只截最后一张屏；
- 退出码 0/1/2 分别是绿 / 产品红 / 环境不合格，报告里也写这三档。

## Cleanup

所有入口自己收：内核（`terminate` → 超时 `taskkill /T /F`）、`adb reverse/forward`、平板上那个标签、
临时 `JJS_ROOT`。**不要按进程名杀**（`python -m juejinshu serve` 是别人也可能在跑的），只收自己起的。

手工排查留下的东西要自己收：`adb reverse --remove tcp:<port>`、`adb forward --remove tcp:<1> `、
`adb shell am force-stop com.microsoft.emmx`（只在你自己开的那次）。
**清理不许动证据**：`analysis/reports/**` 与诊断包是交付物，收尾之后还要能指着它们说话。

## Helpers

脚本都在 `analysis/`，没有隐藏入口，全部 `--help` 可读：

```powershell
& $py analysis\tablet_lab.py --doctor
& $py analysis\tablet_journey.py --mode sim --only first_run        # 一局，约 7 s
& $py analysis\tablet_journey.py --all                             # 六条，约 60 s
& $py analysis\tablet_lab.py --shots .tmp_tablet                   # 真机几何 + 留图
& $py analysis\gate.py --lane ui                                   # 含平板几何 sim 环（12 条）
```

## 隔离

每个 `App` 自带 `JJS_ROOT` 与随机端口，两套可以并存（并行跑批就是这么做的）。
真平板**只有一台**：两个真机环（`tablet_lab` / `tablet_journey --mode device`）别同时跑，
第二个会把第一个的标签顶掉。多 agent 并行时，平板相关的那条由一个人跑。

## 已知坑（2026-11-28 实测，都在代码里修了，别再犯）

- `data-screen` 的值是**小写** `live`；`test_shell_tablet_layout.py` 里的 `"LIVE"` 是模板占位符，照抄成字面量会得到假红。
- 几何只在旅程声明的检查点上量；点开下单框/气泡的那一刻，操作条被浮层挡住是**正常**的。
- `fill()` 在 Android 上不能靠 `Ctrl+A` 清空（`modifiers` 被忽略，值会变成 `2900100`），
  现在先验选区、不成就按真实退格删；打完字还会 `blur()` 收软键盘，否则触摸坐标按可视视口解释会偏 54 px。
- 结算屏在 780 高下允许滚 42 px（内容型屏）；「整屏不滚」是训练屏与首页的口径。

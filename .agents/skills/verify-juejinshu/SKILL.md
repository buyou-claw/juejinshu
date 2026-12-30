---
name: verify-juejinshu
description: 驱动掘金鼠双盲训练器的真实界面并出证据——PC 浏览器（headless Edge + CDP）、12 维定量体验审计与基线棘轮、形式化状态机核验、以及 Android 平板（ADB + 同一条 CDP），最小到「一局真的能打完」。改动 juejinshu/ui/**、内核并发/主题落盘、或要交一份「体验过」的证据时用它。
---

# verify-juejinshu

这个仓库的验证不是「跑一下测试」，是**像用户一样把一局打完**，再拿内核数字、12 维定量体验探针与形式化不变量同时说话。
本 skill 只写「怎么驱动、证据放哪、收尾收什么」。判据与阈值在仓库文档里，别在这儿抄第二份。

**用之前先确认你要的是哪一种**：

| 你要证明 | 走哪条 |
|---|---|
| 40 个功能入口一条没坏 | `python analysis\accept_v0.py`（40 步真点击走完一局，退出码即结论） |
| 12 维定量体验（对比度/重叠/遮挡/SVG/减动效/窄屏 + 12 金丝雀） | `python analysis\gate.py --lane ux`（或 `python analysis\ux\audit.py --canaries`） |
| 并发与状态机不变量（TLA+ BFS 穷举 + 6 项注错） | `python analysis\gate.py --lane formal`（详见 `verify-juejinshu-formal`） |
| 一局在 PC 上真的打得完（8 条旅程含切周期、指标、画线、大盘、结算、存档） | `python analysis\journey.py` 或 `python analysis\tablet_journey.py --mode sim` |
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
$env:YF_RESOURCE_LIB = "<资源库目录>"       # 或设 JJS_RESOURCE_LIB
& $py -m juejinshu serve          # 就绪行：[juejinshu] kernel on http://127.0.0.1:<port>/
```

要一个能看的窗口给人眼：`start.cmd` 或 `python tools\exp.py <场景>`（场景见 `docs/06`）。
**解释器**：`.python-version` 是 3.12；PATH 上的 `python` 可能是 3.14 且缺 `websockets`，先换解释器再查代码。

## Doctor

开跑前问一句「这台机器现在值不值得驱动」。三档，都是只读：

```powershell
python analysis\gate.py --lane doctor          # 5 条环境体检（解释器/依赖/hooksPath/资源库四跳，约 0.2 s）
python tools\exp.py --check --all              # 应用侧：7 个场景各起一次内核 → 快照 → 需要开局的发 train.start（约 4 s，退出 0/1/2）
python analysis\tablet_lab.py --doctor         # 真机侧：解释器/资源库/Edge/websockets/adb/设备/平板是否分屏（退出 0 可驱动 / 2 先修）
```

`--doctor` 红在任何一条（缺资源库、未设 `$env:YF_RESOURCE_LIB`、adb 没连、平板还在分屏）都是**环境**问题，别当成产品红。
真机环还需要两个环境变量：`set ADB=<adb.exe>`、`set ADB_SERIAL=<ip:port>`
（adb 用 `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe` 或 `set ADB=` 指定；两台设备时 `--serial` 必须给）。

## Drive

五条已存在的驱动与审计层，都按 `data-id` 点元素中心（**不是** `element.click()`，也没人用坐标硬编码）：

- `analysis/accept_v0.py` —— 40 步验收。`--selfcheck` 会故意改坏一条断言，用来证明门有牙齿（`--lane teeth`）。
- `analysis/journey.py` —— 真人路径引擎，数据在 `analysis/ux/journeys/*.json`（共 **8 条**：PC 六条 `empty_state` / `first_run` / `full_cycle` / `drawings` / `intraday` / `theme_keys`，加触控两条 `drawings_touch` / `user_cycle`）；`--only <name>`、`--list`。
- `analysis/ux/audit.py` —— 12 维定量体验审计（`1440×900` 桌面 + `1363×780` 平板 + `392×851` 窄屏 × `day`/`night` 双主题 + `prefers-reduced-motion`），配合 `analysis/ux/baseline.py` 棘轮（`NEW`/`STILL`/`FIXED`）与 `--canaries` 12 条实时 DOM 变异金丝雀。
- `analysis/tablet_journey.py` —— 同一批 journey 放到平板条件下：`--mode sim`（钉 1363×909 + DPR 2.5 + 假 touch）、`--mode device`（真平板，点击派发成触摸）。默认跑 `full_cycle` + `first_run`，`--all` 跑全套，含 `user_cycle`。
- `analysis/tablet_lab.py` —— 平板几何契约（四视口 / 旋转 / 逐项对照 PC 模拟），不玩局，只量。
- `analysis/formal/verify_formal.py` —— 状态机与并发协议形式化核验（`UiPhasePinAndPoll` + `ThemePersistAndSnapshotLock`，详见 `.agents/skills/verify-juejinshu-formal/SKILL.md`）。

真机链路的四个坑（照抄会撞）：

1. 开页必须 `am start --windowingMode 1`，否则分屏里量到的是 1222×764，不是基线；
2. `adb forward tcp:<P> localabstract:chrome_devtools_remote` 拿到的是平板 Edge 的 DevTools，`cdp.CDP.attach(ws)` 直接接管，`touch_mode=True` 让点击变成触摸；
3. 触摸屏**没有右键**：带 `right_click_menu` 的旅程在真机上默认走长按（600 ms）；显式指定鼠标右键的测试仅用于 PC；
4. 真机内核根**每轮新建**（固定目录会让第二轮第一步红在「0 局 vs 1 局」）。

## Evidence

报告落 `analysis/reports/`（入库证据）或 `cache/.gate/`（运行期读数，不污工作树），判红只看数字、命中层与基线棘轮，截图留证：

| 文件 | 谁写 |
|---|---|
| `analysis/reports/gate.json` | `gate.py --lane …`（含每条车道的 passed/failed/耗时；支持 `--json <path>` 改落点） |
| `analysis/reports/accept_v0.json` | 40 步验收 |
| `analysis/reports/journey.json` | 8 条旅程 |
| `cache/.gate/ux-audit.json` | `gate.py --lane ux` / `analysis/ux/audit.py`（12 维定量体验 + 棘轮 + 12 金丝雀） |
| `cache/.gate/formal.json` | `gate.py --lane formal` / `analysis/formal/verify_formal.py`（BFS 穷举 + 6 项注错） |
| `analysis/ux/baselines/audit.json` | 定量体验基线棘轮（`NEW` 判红，`FIXED` 提醒销账） |
| `analysis/reports/tablet-sim.json` / `tablet-device.json` | 平板几何 sim / device 环 |
| `analysis/reports/tablet-journey-sim.json` / `-device.json` | 平板体验环 |

失败现场（诊断包）：`analysis/reports/journey/<stamp>/<journey>/`，含 `dom.json`、`snapshot.json`、`state.sent`、`shot-fail-step-N.png`。
**读 `state.sent` 是最快的一条**：它直接告诉你「界面到底发了什么」，比看截图快。

证据标准（照做，别降级）：

- 走真实用户路径，不调内部 setter、不走测试专用端点；
- 一局的收尾要有内核数字，例如 `settle.summary` 与 `home.stat.sessions = '1 局'`；只说「界面看着对」不算；
- 定量体验每条探针必须报 `measured > 0`（量不到是探针失明，不是体验好），且新回归一律被基线棘轮判红；
- 退出码 0/1/2 分别是绿 / 产品红 / 环境不合格，报告里也写这三档。

## Cleanup

所有入口自己收：内核（`terminate` → 超时 `taskkill /T /F`）、`adb reverse/forward`、平板上那个标签、临时 `JJS_ROOT`。**不要按进程名杀**，只收自己起的。
**清理不许动证据**：`analysis/reports/**` 与诊断包是交付物，收尾之后还要能指着它们说话。

## Helpers

脚本都在 `analysis/`，没有隐藏入口，全部 `--help` 可读：

```powershell
& $py analysis\gate.py --lane doctor
& $py analysis\gate.py --lane ux --json cache\.gate\gate-ux.json
& $py analysis\gate.py --lane formal --json cache\.gate\gate-formal.json
& $py analysis\ux\audit.py --canaries --shots cache\.gate\ux-shots
& $py analysis\tablet_journey.py --mode sim --only first_run        # 一局，约 7 s
& $py analysis\tablet_journey.py --all                             # 全套触控旅程
& $py analysis\gate.py --lane ui                                   # 含平板几何 sim 环与金丝雀
```

## 隔离

每个 `App` 自带 `JJS_ROOT` 与随机端口，两套可以并存。
真平板**只有一台**：两个真机环（`tablet_lab` / `tablet_journey --mode device`）别同时跑。

## 已知坑（实测固化，别再犯）

- `data-screen` 的值是**小写** `live`；照抄大写字面量会得到假红。
- 几何只在旅程声明的检查点上量；点开下单框/气泡的那一刻，操作条被浮层挡住是**正常**的。
- `fill()` 在 Android 上不能靠 `Ctrl+A` 清空，现走选区校验 + 真实退格 + `blur()` 收软键盘。
- 结算屏在 780 高下允许滚 42 px（内容型屏）；「整屏不滚」是训练屏与首页的口径。
- 跑 `gate.py --lane docs` 时公开面扫描会拦截跟踪文件里的本机私人绝对路径，文档与脚本一律使用相对路径或环境变量占位符。

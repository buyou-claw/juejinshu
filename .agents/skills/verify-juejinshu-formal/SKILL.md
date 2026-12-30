---
name: verify-juejinshu-formal
description: 对掘金鼠状态机路由（phase/pinned/navStack/holdRender 4Hz 乱序轮询）与并发主题落盘/HTTP 快照锁运行 TLA+ 形式化模型穷举与 6 项注错自证。改动 juejinshu/ui/app.js 路由/轮询/主题写队列或 juejinshu/kernel/{server,bridge,providers/settings}.py 时必跑。
---

# verify-juejinshu-formal

对掘金鼠最容易产生偶发竞态的两条协议链做**穷举状态空间核验**，不靠运气抓偶发红。

## Scope

1. **模型 1：`UiPhasePinAndPoll`**（`analysis/formal/UiPhasePinAndPoll.{tla,cfg}`）
   - 覆盖 `{idle, training, reviewing}` × `screen ∈ {home, live, settle, settings}` × `pinned` × `navStack` × `holdRender/pendingSnap` × 4 Hz 乱序轮询。
   - 核心不变量：
     - `NoIdleLiveScreen`：`idle` 空闲态绝不因残留 `navStack` 通过 `nav.back` 落入无会话 `live` 屏；
     - `NoStalePendingOverwrite`：`holdRender > 0` 期间晚到的旧序轮询绝不覆写更新的 `pendingSnap`；
     - `PhaseSyncedWhenIdle`：空闲且未钉屏时屏幕必对齐 `home`。
2. **模型 2：`ThemePersistAndSnapshotLock`**（`analysis/formal/ThemePersistAndSnapshotLock.{tla,cfg}`）
   - 覆盖客户端 `theme.set`（180 ms 防抖）/`theme.toggle`/`theme.reset` 串行写队列与服务端 `ThreadingHTTPServer` 读 `/api/snapshot` vs `POST /api/command` 并发锁。
   - 核心不变量：
     - `NoTornSnapshot`：并发 `GET /api/snapshot` 持 `bridge._LOCK`，绝不读到半更新撕裂态；
     - `NoResetResurrection`：`theme.reset` 之后绝不被在途旧 `theme.set` 复活旧颜色；
     - `NoToggleClobber`：改日间色后切夜间，两项落盘均保留且不会被旧 `theme.set` 翻回日间。

## Run

```powershell
# 通过统一门禁跑形式化车道（运行期报告落 cache/.gate/formal.json）
& $py analysis\gate.py --lane formal --json cache\.gate\gate-formal.json

# 直接运行穷举校验器 + 6 项故障注入 + 输出 Mermaid 状态图
& $py analysis\formal\verify_formal.py --report cache\.gate\formal.json

# 真代码并发与浏览器竞态回归
& $py -m pytest analysis/tests/test_formal_invariants.py analysis/tests/test_theme_and_nav_races_ui.py -q
```

## Fault-Injection Proof（6/6 必抓）

`verify_formal.py` 在全状态空间通过后，自动注入 6 类真实缺陷变体（去掉 `navStack` 复位、允许旧 `pendingSnap` 覆盖、允许 `idle` 跳回 `live`、去掉快照锁、允许重置后复活、允许旧 `theme.set` 覆盖激活主题），每项必须给出最短反例路径，证明模型检验器具备真实检错牙齿。

## Statecharts

`analysis/formal/verify_formal.py` 运行后会同步核验并打印两套模型的 Mermaid `stateDiagram-v2` 状态迁移图，便于评审与文档对齐。

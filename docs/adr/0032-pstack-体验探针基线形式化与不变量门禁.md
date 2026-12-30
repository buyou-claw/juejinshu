# ADR-0032：pstack 15 维定量与语义体验探针、基线棘轮、形式化核验与双车道接入

- **状态**：已采纳（2026-12-30）
- **来源**：重点项目 `pstack` 拟真自动化测试与体验验收框架体系升级（遵循 `docs/agents/review-checklist.md` §7）
- **约束**：不改动交易/费用/T+1/存档/CSV 既有契约（`AGENTS.md` 硬规矩 3/9），不删减 40 键覆盖，不改既有 11 条车道步骤清单，不放宽任何既有断言；所有新增运行期报告落 `cache/.gate/`，绝不污染工作树。

## 背景

`juejinshu` 已有完备的功能门（`accept_v0` 40 键）、8 条真人旅程（`journey.py` / `tablet_journey.py`）与 11 条 `gate.py` 车道，但与全栈拟真体验验收标准对照仍有四处关键空白：

1. **体验探针维度与基线棘轮不足**：`analysis/ux/probe.py` 仅有 5 类基础探针（JS 错误、溢出、最小可点边、单测文字裁切、置灰开发文案），缺少按钮重叠（`hit.overlap`）、跨层遮挡（`ui.occluded`）、文字重叠（`text.overlap`）、小字号（`font.too_small`）、WCAG AA 双主题对比度（`color.contrast`）、A 股红涨绿跌语义色（`color.semantic`）、无标签图标控件（`ui.unlabeled_control`）、K 线 SVG 文字裁切/重叠（`svg.text_outside` / `svg.text_overlap`）与减动效守卫（`motion.reduced`）；同时缺少 `NEW / STILL / FIXED` 基线棘轮（`analysis/ux/baseline.py`）与注入坏 DOM 必红的金丝雀自证。
2. **多视口与窄屏盲区**：现有主跑仅覆盖 `1440×900` 与平板 `1363×909/780`，缺少 `392×851` 窄屏与日/夜双主题全屏扫描。
3. **跨线程与异步状态机竞态未形式化核验**：
   - `juejinshu/kernel/server.py`（`ThreadingHTTPServer`）下 `GET /api/snapshot` 未持 `bridge._LOCK`，且 `POST /api/command` 在释放锁后才读 `snapshot_payload(ctx)`，并发轮询可能读到半更新撕裂态；
   - `juejinshu/ui/app.js` 在 `holdRender > 0` 时无条件覆盖 `state.pendingSnap`（乱序旧轮询可吞掉新快照）；
   - 相位切回 `idle` 时未清空 `navStack`，按返回键可能落入无会话的空 `live` 屏；
   - `theme.set` / `theme.toggle` / `theme.reset` / `cycleFontScale` 未统一串行排队，180 ms 防抖内的日夜切换或重置可造成调色丢失、重置后复活或反向覆盖激活主题。
4. **验证技能文档漂移与性质测试缺位**：`.agents/skills/verify-juejinshu/` 仍写旧读数（39 键 / 6 条旅程）且缺 7 份功能地图；交易账本守恒、T+1 冻结与前复权连续性缺少多百次确定性随机性质测试。

## 决定

1. **升级 `analysis/ux/probe.py`（5 → 15 维定量与语义防假绿探针）并新增 `analysis/ux/baseline.py` 与 `analysis/ux/audit.py`**：
   - 保持现有 `Probes.screen()` 供 `journey.py` 100% 向后兼容；新增 `Probes.audit_all()` 一次性采集全部 15 维指标（含 `semantic.placeholder_text` / `semantic.error_hygiene` / `semantic.domain_integrity`）。
   - `analysis/ux/baseline.py` 实现指纹去数字稳定化与 `NEW / STILL / FIXED` 棘轮（`expect.` / `feedback.` 建议类不触发假红），基线文件落 `analysis/ux/baselines/`。
   - `analysis/ux/audit.py` 驱动真实内核 + headless Edge 遍历桌面（`1440×900`）、平板（`1363×780`）、窄屏（`392×851`）与日/夜双主题 + `prefers-reduced-motion`，并支持 `--canaries` 跑 16 条实时 DOM 变异金丝雀自证。
2. **新增形式化核验套件 `analysis/formal/` 与 `.agents/skills/verify-juejinshu-formal/`**：
   - 为 `UiPhasePinAndPoll` 与 `ThemePersistAndSnapshotLock` 建立 TLA+ 规约（`.tla/.cfg`）、Mermaid 状态图、内置穷举 BFS 状态空间校验器与 6 项故障注入自证（`analysis/formal/verify_formal.py`）。
   - 修复上述 4 处真实并发/状态机缺陷（`server.py` / `bridge.py` 读快照持锁、`app.js` `pendingSnap` 序号单调与 `navStack` 复位、客户端主题写队列与 `settings.py` 可选 `activate=False` 后台落盘不翻主题），并用内核并发与真浏览器单测逐项回归。
3. **新增确定性随机性质测试（`analysis/tests/test_trading_properties.py`）与 `/correct` 契约守卫（`analysis/tests/test_pstack_contracts.py`）**：
   - 零外部依赖（固定种子 `random.Random`）验证多百轮随机多空开平账本守恒、`max_open_qty` / `position_plan` / T+1 冻结与涨跌停历史档位、以及 `rights.py` 前复权跨除权日连续性。
4. **`analysis/gate.py` 新增两条独立车道 `ux` 与 `formal`**：
   - 既有 11 条车道与 `full` 步骤表保持原样，不破坏现有单测与钩子耗时；
   - `--lane ux` 跑 `analysis/ux/audit.py --canaries --report cache/.gate/ux-audit.json`；
   - `--lane formal` 跑 `analysis/formal/verify_formal.py --report cache/.gate/formal.json`。
5. **维护 `.agents/skills/verify-juejinshu/`**：更新 40 键 / 8 条旅程与新入口，补齐 7 份功能地图（共 12 份）。

# verify-juejinshu · 功能地图

一个用户能碰到的功能，一项一个文件。每一份回答四件事：它包含什么子功能、用户怎么走到它、
用本仓库的驱动层怎么跑、以及有什么坑。**地图是维护用的真源**：只驱动了顺手的那一个入口，
不算验证过。

| # | 功能 | 文件 | 谁驱动 | 能证明什么 |
|---|---|---|---|---|
| 1 | 首跑闭环（首页 → 下一笔 → 结算 → 存档 → 回首页） | [first-run.md](first-run.md) | `tablet_journey.py --only first_run`、`accept_v0.py` | 一局能打完、存档真的落盘、回首页状态对 |
| 2 | 完整一局（300 根 / 8 周期 / 指标 / 画图 / 大盘 / 下单 / 结算） | [full-cycle.md](full-cycle.md) | `journey.py --only full_cycle`、`tablet_journey.py` | 长训与多周期下界面不吃亏、画图与对照可用 |
| 3 | 画线八项（画 → 撤 → 删） | [drawings.md](drawings.md) | `journey.py --only drawings`、`tablet_journey.py --only drawings_touch` | 右键菜单/工具轨、删除、撤销在真实点击下都对 |
| 4 | 平板真机（几何 + 旋转 + 触摸一局） | [tablet-device.md](tablet-device.md) | `tablet_lab.py`、`tablet_journey.py --mode device` | 平板上的排布、命中、旋转与一局的可玩性 |
| 5 | 全流程真实触控闭环（5 大模块 297 步） | [user-cycle.md](user-cycle.md) | `tablet_journey.py --only user_cycle` | 零捷径走完设置/实战/画线/大盘/复盘读档 |
| 6 | 缺库空态与首装门槛（无行情数据引导） | [06-empty-state.md](06-empty-state.md) | `journey.py --only empty_state`、`exp.py --check empty` | 四跳全空时首屏不崩、禁开局、不泄开发术语 |
| 7 | 日内分钟线与跨周期聚合（5/15/30/60/120 分 + 缩放平移） | [07-intraday-minutes.md](07-intraday-minutes.md) | `journey.py --only intraday`、`accept_v0.py` | 分钟线切换、缩放与游标隔离不泄未来 K 线 |
| 8 | 双主题调色、持久化与 12 键位表 | [08-theme-and-keys.md](08-theme-and-keys.md) | `journey.py --only theme_keys`、`test_theme_and_nav_races_ui.py` | 日夜切换/调色/重置并发串行落盘不丢不复活 |
| 9 | 复盘只读回看与存档 11 列管理 | [09-review-and-archive.md](09-review-and-archive.md) | `accept_v0.py`、`test_draw_persist.py`、`test_archive_*` | 复盘只读禁下单、买卖点跳转、11 列导/删/续 |
| 10 | 设置四段参数与 `.jjspack` 数据包导入/删除 | [10-settings-and-data-pack.md](10-settings-and-data-pack.md) | `test_settings_*`、`test_pack_*`、`accept_v0.py` | 下一局参数落盘、包格式/摘要校验与安全删包 |
| 11 | 大盘对照（深证成指）与 CSV 成交导出 | [11-benchmark-compare-and-csv.md](11-benchmark-compare-and-csv.md) | `journey.py --only full_cycle`、`test_csv_ui.py`、`test_overlay_*` | 五指数对照对齐、超额收益与 15 列 CSV 落盘 |
| 12 | 12 维定量体验审计、基线棘轮与形式化不变量 | [12-ux-audit-and-formal.md](12-ux-audit-and-formal.md) | `gate.py --lane ux,formal`、`ux/audit.py`、`formal/verify_formal.py` | 双主题/三视口/减动效/12 金丝雀 + TLA+ 并发无竞态 |

加新功能时：照其中一份的四段写，把「怎么走到它」写成用户的动作序列（不是函数名），
并在上表加一行。判据别写死数字，指回 `docs/02` 或 `analysis/tablet_contract.py`。

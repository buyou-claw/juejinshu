# verify-juejinshu · 功能地图

一个用户能碰到的功能，一项一个文件。每一份回答四件事：它包含什么子功能、用户怎么走到它、
用本仓库的驱动层怎么跑、以及有什么坑。**地图是维护用的真源**：只驱动了顺手的那一个入口，
不算验证过。

| # | 功能 | 文件 | 谁驱动 | 能证明什么 |
|---|---|---|---|---|
| 1 | 首跑闭环（首页 → 下一笔 → 结算 → 存档 → 回首页） | [first-run.md](first-run.md) | `tablet_journey.py --only first_run`、`accept_v0.py` | 一局能打完、存档真的落盘、回首页状态对 |
| 2 | 完整一局（300 根 / 8 周期 / 指标 / 画图 / 大盘 / 下单 / 结算） | [full-cycle.md](full-cycle.md) | `journey.py --only full_cycle`、`tablet_journey.py` | 长训与多周期下界面不吃亏、画图与对照可用 |
| 3 | 画线八项（画 → 撤 → 删） | [drawings.md](drawings.md) | `journey.py --only drawings` | 右键菜单、删除、撤销在真实点击下都对 |
| 4 | 平板真机（几何 + 旋转 + 触摸一局） | [tablet-device.md](tablet-device.md) | `tablet_lab.py`、`tablet_journey.py --mode device` | 平板上的排布、命中、旋转与一局的可玩性 |
| 5 | 全流程真实触控闭环（5 大模块 297 步） | [user-cycle.md](user-cycle.md) | `tablet_journey.py --only user_cycle` | 零捷径走完设置/实战/画线/大盘/复盘读档 |

加新功能时：照其中一份的四段写，把「怎么走到它」写成用户的动作序列（不是函数名），
并在上表加一行。判据别写死数字，指回 `docs/02` 或 `analysis/tablet_contract.py`。

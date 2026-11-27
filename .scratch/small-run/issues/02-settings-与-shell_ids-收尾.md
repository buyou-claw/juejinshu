# 02: settings 与 shell_ids 收尾

**交付（What to build）：** 全量 pytest 里剩下的四条红清零：settings 契约 15 个字段名两条、设置页 DOM 字段名一条、快照 settings 覆盖一条，加 `shell_ids` 一条。这组红是参数卡改成平铺之后的口径差，不是本轮功能引入的。

**阻塞于（Blocked by）：** 01

**状态：** ready-for-agent

- [ ] `python -m pytest analysis/tests -q` 里这五条用例通过
- [ ] `python analysis\gate.py --lane fast` 0 红
- [ ] 口径差改的是断言或契约，不是把功能改回去

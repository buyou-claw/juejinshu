# 02: 提交钩子补成 docs,fast

**交付（What to build）：** `.githooks/pre-commit` 末尾还留着「未启用」的待办：fast 车道转绿之后把 `--lane docs` 换成 `--lane docs,fast`。fast 现在是 `1149 passed 0 failed 55 s`，条件满足，按它自己写的换掉，并用三次真提交证明钩子不误红、总时长可接受。

**阻塞于（Blocked by）：** 01

**状态：** resolved

- [x] 钩子跑 `docs,fast`，一次真提交的墙钟 ≤ 90 s
- [x] 故意让一条 fast 用例红（临时改坏再还原），提交必须被挡
- [x] 连续三次真提交（不带 `--no-verify`）都过
- [x] 钩子文件里的「2d-2 未启用」注释同步改成现状，不留过期待办

## 交付证据

- 提交：`612f56f`
- 实测：`docs 1.2 s + fast 56–64 s`，五次真提交（`e90fbeb` / `612f56f` / `42234b4` / `f622760` / `0cb623b`）全部走钩子，一次未红
- 牙齿：临时加一条 `assert False` 的用例并暂存，`git commit` 被挡（`verdict=red`、点名 `test_zz_teeth`、HEAD 不动），随后删除
- 钩子注释里写死上限「总时长超过 90 s 就退回 docs」，并记下这次升级的三个前提
- 顺带修掉一个被这次升级暴露出来的真问题：`test_gate_plan.py` 在 tmp 仓库里跑 `git` 时继承了钩子导出的 `GIT_*`，把外层已暂存的改动卷进一个 `init` 提交（真踩过）。现在清掉 `GIT_*` 环境变量再跑

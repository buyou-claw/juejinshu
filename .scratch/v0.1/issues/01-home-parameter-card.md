# 01: 首页参数卡平铺

**What to build:** 打开首页，「这一局怎么练」是一张卡，11 个开局参数一次全部看得见、点一次就改，改完立刻记住；原来那 5 个要「点开再选、选完再收起」的 chip 和「高级设置」折叠都不再存在。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 首页 11 项一次全部可见，没有任何展开/收起动作；改任一项 = 一次点击
- [x] 常用 6 项（初始资金 / 跨度 / 允许做空 / 隐藏日期 / 隐藏名称 / 随机选股）与规则 5 项
      （交易费率 / 允许 T+0 / 涨跌停限制 / 随机选股池 / 买入设止损）分成两段，段间有小标题
- [x] 每项标签下面都有一句话解释，用大白话，不出现字段名（原文见 `docs/02` §3 的表）
- [x] 跨度的「313 / 自定义 300–500 / 不限」三种都能选；自定义输入 300 与 500 都生效，输入 299 或 501 被拒并说明范围
- [x] 改「初始资金」→ 刷新页面 → 值还在；设置页「训练」段显示同一个值（同一份数据，不是两份）
- [x] 「保留画线」这个参数在全仓消失（设置、首页、config 都不再有它），读旧配置时忽略该键、不报错
- [x] 首页存档行整行可以点（进入复盘，复盘本身归票 02–04）；行尾有一个「详情」按钮开原来的 11 列抽屉
- [x] 抽屉里不再有「继续训练」按钮（最终由票 05 完成删除，本票先把入口从首页摘掉）
- [x] `docs` 与代码的对齐检查里，`train.chip.*` / `train.toggle.*` / `train.advanced` / `train.span.313` 这几类差异归零
- [x] `accept_v0` 的开局段仍然全绿：门在点「开始训练」之前不再需要点任何 chip

## 判据的写法要求

每条都要能在改动前后一个绿一个红；「看起来对」不算。改值持久化那条要在**刷新页面之后**读，不能只读内存里的状态。

## 交付证据

- 实现：`juejinshu/ui/screens.home.js`（新，11 项的画值 / 提交 / 失败回画）、`ui/index.html` 参数卡（两段 11 项、无 chip / 无高级设置）、`ui/styles.css`（`repeat(2,minmax(0,1fr))` / 行高 46 / 列间距 32）、`core/config.py` 删 `keep_lines`（`RETIRED_KEYS`：读忽略、写回清死键）、`core/ids.py` 换族 `train.field.*` + `home.archive.detail`。
- 门：开局三段改成点 `train.field.*`（步骤键不变）；`accept_v0` **39/39 全绿 73.8 s（HEAD=ef73132）**。
- 测试：`pytest analysis/tests/test_home_fields.py analysis/tests/test_home_card_ui.py -q` → **25 passed**（含「刷新后值还在」「11 条解释与 docs/02 §3 逐字相等」「299/501 被拒并说明范围」「DOM 里查不到 train.chip*/train.advanced/train.span.313」）。
- 对齐：`python analysis/check_docs.py` 从 16 条降到 **5 条**（`train.*` 全部归零，余下 5 条是票 05 的范围）。

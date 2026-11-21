# 10: 买卖点理由与 CSV 导出

**What to build:** 图上的买卖点标记带小圆点表示有理由；点开是气泡，长按/双击可编辑，写完折叠；理由就是那笔成交的「交易理由」，导出 CSV 时该列有值。

**Blocked by:** 09

**Status:** resolved

- [x] 折叠/展开/编辑三态正确，点空白收起，空理由显示「添加理由」
- [x] 理由写入成交记录，交易记录与 CSV 同步可见
- [x] 删除一笔成交后，它的理由不再出现在任何地方
- [x] CSV 13 个字段与原版一致（含「交易理由」列），编码与分隔符与原版兼容
- [x] 结算页导出的 CSV 与交易记录页导出的内容一致

## 交付证据（2026-11-21）

### 合同落点

| 项 | 落点 |
|---|---|
| 四态 | `dialogs.note = {seq, text, editing}`；`note.open {seq[, editing]}` / `note.close` / `note.save {seq, text}` |
| 单源（`adr/0005`） | `Session.set_reason()` 只写 `trades[].reason`；`chart.markers` / `tools.journal` / `settlement.markers` / CSV 都读它 |
| 删除成交 | `trade.delete {seq}`（`docs/03` §5 已登记）：账本按 `trading.apply_fill` 重放；银行/持仓/统计自动回退 |
| CSV 15 列 | `domain/csvio.py`：`序号` + `docs/04` §9 的 13 列 + `交易理由`；`utf-8-sig`、逗号、CRLF |
| 两条导出 | `settle.csv` 与 `menu.csv` 都发 `csv.export`；落盘 `<JJS_ROOT>\exports\交易记录-<YYYYMMDD-HHMMSS>.csv` |
| 界面编号 | `chart.marker`（`data-side`/`data-seq`/`data-has-reason`/`data-collapsed`）、`note.bubble`/`note.editor`/`note.save`/`note.cancel`、`trade.delete`（行上删按钮）、`data-test="note.reason"` / `settle.csv_path` |

### 命令与结果

> 2026-11-22 评审 N3：`t10-real-check.py` / `t10-note-trace.py` 两份一次性脚本已删
> （路径写死在不存在的 worktree，跑不起来），下面的命令与结果留着当证据。

```bash
python analysis\run_tests.py -q      # 973 passed, 1 skipped（新增 47 条：见下）
python .scratch\t10-real-check.py    # 真资源库实测（YF_RESOURCE_LIB，result 见下）
python .scratch\t10-note-trace.py    # 四态实测（真窗口，逐态打印 dialogs.note）
```

新增测试 47 条：`test_csv_format.py` 9 / `test_csv_command.py` 9 / `test_note_reason.py` 15 /
`test_note_ui.py` 11 / `test_csv_ui.py` 3。

### 四态实测（真窗口，100 股 @当前收盘）

```
① 默认折叠      dialogs.note = null
                 chart.marker = {"collapsed": "1", "has_reason": "0", "dot": false, "size": 24}
② 单击展开      dialogs.note = {"seq": 1, "text": "", "editing": false}
                 bubble       = {"hidden": false, "editing": "0", "text": "添加理由", "input": false, "width": 188}
                 chart.marker = {"collapsed": "0", "has_reason": "0", "dot": false, "size": 24}
③ 点空白收起    dialogs.note = null            bubble.hidden = true
④ 双击进编辑    dialogs.note = {"seq": 1, "text": "", "editing": true}
                 bubble       = {"hidden": false, "editing": "1", "text": "添加理由", "input": true, "width": 188}
⑤ 保存后        dialogs.note = null            trades[0].reason = "缩量回踩 20 日线"
                 chart.marker = {"collapsed": "1", "has_reason": "1", "dot": true, "size": 24}
```

### 真数据（`YF_RESOURCE_LIB=E:\ai_project\trader-pratice\resource_lib`，seed=20261121）

sz300477 合纵科技，2019-09-30 买开 1000 股 @7.04、10-08 卖平 @7.01。

```
=== 训练中导出（双盲）===
序号,交易日期,操 作,股票代码,股票名称,成交价,成本价,盈亏情况,盈亏比率,成交数量,成交金额,手续费,参考成本,交易序号,交易理由
1,日期已隐藏,买开仓,隐藏,GP70835640,7.04,7.061,,,1000,7040.00,21.12,7.061,1,回踩 20 日线且量能萎缩
2,日期已隐藏,卖平仓,隐藏,GP70835640,7.01,7.061,-72.15,-1.02%,1000,7010.00,21.03,7.061,2,跌破 5 日线，先出来

=== 结算后导出（解禁）===
1,20190930,买开仓,sz300477,合纵科技,7.04,7.061,,,1000,7040.00,21.12,7.061,1,回踩 20 日线且量能萎缩
2,20191008,卖平仓,sz300477,合纵科技,7.01,7.061,-72.15,-1.02%,1000,7010.00,21.03,7.061,2,跌破 5 日线，先出来
```

* 文件：UTF-8 BOM 开头、`\r\n` × 3、无裸 `\n`；表头 15 列逐字。
* 四处同源：`trades[0].reason` / `chart.markers[0].reason` / `settlement.markers[0].reason` /
  `tools.journal[0].reason` 四值都是 `回踩 20 日线且量能萎缩`；
  `chart.markers[0].index=3`（窗口相对）、`chart_index=942`（`chart.bars` 数组下标，
  start_index=939，即 `chart_index = index + start_index`）。
* 两条导出：结算后连导两次 → `交易记录-20261121-225902.csv` 与 `…225903.csv` 逐字节相同；
  显式 `path` 导出与默认路径也逐字节相同。
* 删除：`trade.delete {2}` 后 `trades/chart.markers/settlement.markers` 只剩 seq=1，
  理由不再出现在任何一处；现金 `92938.88`、持仓回到 1000 股（这一笔卖平没发生过），
  `summary.trades 2 → 1`、`return_pct -0.0721% → -0.0511%`。

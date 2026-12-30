# 复盘只读回看与存档 11 列管理

训练结算后与从首页存档抽屉打开历史局时，进入严格只读复盘态：支持查看全部买卖点、写/改交易理由与标注、画线留档、导出/导入/删除存档，严禁下单或推进 K 线。

## Sub-features

- 结算屏回看：`settle.replay` 钉住进入实战屏（`phase=reviewing`），底部交易按钮整条移除，主按钮变为「返回」
- 买卖点跳转：结算屏点任意 `settle.marker.row` 定位游标到对应 K 线并高亮理由气泡
- 存档详情抽屉：`home.archive.row` / `nav.archive` 展示兼容原版 `history.ini` 的 11 列指标
- 存档四操作：查看/回看、二次确认删除（`archive.delete`）、导出包与导入文件（`archive.import`）

## How to get to it (user POV)

1. 结束一局训练进入结算屏，展开「完整统计（14 项）」核对收益与回撤
2. 点击「回看 K 线」或某笔成交行，确认底部无买/卖/开空/平空按钮且按 `Enter` 返回结算屏而非重复结算
3. 回到首页点击最近存档行，打开抽屉查看 11 列数据，演练导出与二次确认删除

## Driving it with verify-juejinshu

```powershell
& $py analysis\accept_v0.py
& $py -m pytest analysis/tests/test_draw_persist.py analysis/tests/test_settle_ui.py -q
```

核对 `accept_v0.json` 中复盘与存档相关覆盖键全部通过，且无成交遗漏或旧相位串屏。

## Gotchas

- `phase` 切回 `idle` 后必须清空 `navStack`：否则在首页切到设置页再点「返回」会弹出上一局残留的 `live` 路径，落入无会话的空实战屏。
- 复盘只读判据同时读取 `snap.phase === 'reviewing'` 与 `snap.session.finished`，避免静止帧短路导致按钮状态滞后。

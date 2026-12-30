# 设置四段参数与 `.jjspack` 数据包管理

「设置」屏分外观、训练、数据、关于四段：训练段参数只影响下一局（不惊动在途训练），数据段负责离线 `.jjspack` 数据包的校验导入、版本核对与二次确认删包。

## Sub-features

- 外观段：日/夜主题、字号三档（小/中/大）、调色面板、主题导出/导入与重置
- 训练段：初始资金、跨度、费率、做空、T+0、涨跌停、选股池、保留画线、买入设止损
- 数据段：资源库路径、分钟数据包三态（未导入 / 已校验 / 版本不符）、导入与删包（`data.remove_pack`）
- 关于段：单一真值版本号（`{{version}}` 注入）、首装空间门槛说明与 12 组键位表

## How to get to it (user POV)

1. 顶栏点「设置」，依次切换「外观 / 训练 / 数据 / 关于」四个页签
2. 在「训练」段修改初始资金或做空开关，回到首页确认下一局默认参数更新
3. 在「数据」段核对资源库路径与分钟数据包状态，演练坏包拒绝与合法包校验

## Driving it with verify-juejinshu

```powershell
& $py -m pytest analysis/tests/test_settings_provider.py analysis/tests/test_settings_ui.py analysis/tests/test_filepack.py -q
& $py analysis\accept_v0.py
```

验证 `cache/config.json` 与 `cache/theme.json` 原子落盘，且坏包按 `PACK_BAD_MAGIC` / `PACK_BAD_VERSION` / `PACK_CHECKSUM_MISMATCH` 明确拒收。

## Gotchas

- `settings.update` 绝不得修改正在进行的训练会话参数（`docs/02` §6）。
- `data.remove_pack` 仅在 `phase === 'idle'` 允许执行并强制二次确认；非空闲态必须拒绝。
- 真机上首装空间门槛为 2 倍包体积（源 + 副本），文案统一由内核 `pack_gate()` 给出，界面不硬编码数字。

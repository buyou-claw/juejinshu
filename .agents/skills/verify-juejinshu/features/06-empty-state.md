# 缺库空态与首装门槛

未配置本地行情库或未导入 `.jjspack` 时的首次进入体验：首页正常渲染、清晰告知缺失原因与装包入口、严禁崩溃或泄露环境变量名。

## Sub-features

- `data.summary`：缺库时隐藏技术态数据条，不把开发期变量名打到界面
- `train.start`：缺库时保持 `disabled`，且按 `Enter` 不可绕过开局
- `start.hint` / `start.install` / `start.pack_gate`：展示设备中性的缺失提示与全量包体量/空间门槛
- `state.empty`：无历史存档时显示友好引导语，不与缺库错误叠层打架

## How to get to it (user POV)

1. 在没有任何行情库与数据包的干净数据根启动应用
2. 观察首页：确认「开始训练」置灰、下方出现「还没有行情数据」及装数据提示
3. 按键盘 `Enter` 确认不会弹出报错框或进入空白实战屏
4. 切到「设置 → 数据」查看数据包状态为「未导入」并保留导入入口

## Driving it with verify-juejinshu

```powershell
& $py analysis\journey.py --only empty_state
& $py tools\exp.py --check empty
```

读 `analysis/reports/journey.json` 中 `empty_state` 的步骤与探针读数，确认 `ok=true`、`high=0`。

## Gotchas

- 宿主机若设了 `$env:YF_RESOURCE_LIB`，必须通过 `journey.no_lib_env()` 同时清空 `YF_RESOURCE_LIB`、`JJS_RESOURCE_LIB` 并重定向 `JJS_DATA_ROOT`，否则首页仍会读到活库导致空态提示不出现。
- `data.ready === false` 不是全屏错误层（`state.error` 仅用于内核断连），否则会把首页导航与设置入口一并遮死。

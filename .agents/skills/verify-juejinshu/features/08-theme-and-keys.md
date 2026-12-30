# 双主题调色、持久化与 12 键位表

日间/夜间双主题共享唯一一套布局（仅换 CSS token），两套自定义调色互不覆盖，与重启持久化及 12 组键盘快捷键联动。

## Sub-features

- 主题切换：`theme.toggle`（顶栏）与 `settings.field.theme`（设置页外观段）
- 调色面板：`theme.tweaks` 内的 8 个界面色、`theme.radius`、`theme.fontScale` 与 `theme.reset`
- 主题文件：`theme.export` / `theme.import`（严格校验 schema 1 与键集，均线色与红涨绿跌不可篡改）
- 12 组快捷键：`B/M/X/C/H/N/Space/A/1/2/4/←/→/Enter/Esc/Ctrl+S` 与输入框聚焦防误触

## How to get to it (user POV)

1. 在首页点顶栏「夜间」，确认整屏切到深色 token 且文字清晰可读
2. 进入「设置 → 外观」打开调色面板，修改强调色或圆角，再切换回日间或重置颜色
3. 进入实战屏，依次用快捷键推 K 线（`N`/`Space`）、开下单框（`B`）、按 `Esc` 取消
4. 关闭并重启应用，核对 `cache/theme.json` 与界面实际主题/token 一致

## Driving it with verify-juejinshu

```powershell
& $py analysis\journey.py --only theme_keys
& $py -m pytest analysis/tests/test_core_theme.py analysis/tests/test_theme_and_nav_races_ui.py -q
& $py analysis\gate.py --lane formal
```

检查 `theme.json` 持久化、双主题 WCAG AA 对比度及并发写队列零竞态。

## Gotchas

- `juejinshu/ui/styles.css` 严守双主题单一布局纪律：所有颜色字面量只能落在 `--*:` token 声明行。
- 调色防抖（180 ms）内立刻点日夜切换或重置必须走同一条客户端串行队列，否则先发的 `theme.set` 会在服务端后到导致切回旧主题或重置后复活旧色。
- 在 `<input>` / `<textarea>` 中打字时按 `B/N/Space` 不得触发交易快捷键；按 `Esc` 仅失焦。

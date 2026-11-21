# 掘金鼠双盲测试 · UI 实验台（不是产品代码）

**一套设计，两套主题**：日间（默认）/ 夜间。结构、字号、间距、布局完全一致，只换颜色。
用来选方向和调色，不是最终界面；产品实现是 Tkinter，这里的 HTML/SVG 只把"长什么样"说清楚。

## 打开

```
design\ui-lab\index.html          # 双击即可，无依赖、不联网
```

顶部「日间 A / 夜间 B」切换主题；产品界面右上角也有「夜间 / 日间」按钮（模拟真实入口），
选择记在 `localStorage`，刷新不丢。

链接参数（截图与分享用）：

| 参数 | 取值 | 作用 |
|---|---|---|
| `theme` | `day` / `night` | 日间（默认）/ 夜间 |
| `layout` | `three` / `two` / `legacy` | 三段式 / 两栏 / 原版骨架 |
| `device` | `tablet` | 按平板放大触控目标（按钮 ≥68px） |
| `only` | `live` / `compare` | 只保留实战屏 / 只保留布局对比 |
| `menu` | `1` | 打开图表右键菜单 |
| `compare` | `1` | 打开布局对比 |
| `tweaks` | `1` | 打开调色面板 |
| `snap` | `1` | 关动效、藏调色胶囊（截图用） |

例：`index.html?theme=night&layout=three&device=tablet`

## 缩放

PC：鼠标滚轮，或 ↑ / ↓；平板：双指捏合。工具条上的 − / + 也能点。缩放只改可见根数（30 根到全部），不改变数据。


## 调色面板

右下角「调色」→ 改底色 / 面板 / 文字 / 强调 / 涨 / 跌 / 圆角 / 字号，全站实时生效。
「导出 tokens」把当前值打成 JSON（同时尝试写剪贴板），这就是将来抄进 `theme.py` 的那组常量。

主题 token 定义在 `index.html` 顶部 `body[data-theme="day"|"night"]`，以及 `tokens.json`。
改这两处等于改默认值。

## 截图

| 文件 | 内容 |
|---|---|
| `day.png` | 日间 · 首页 + 实战 + 结算 + 设置 |
| `night.png` | 夜间 · 同上 |
| `day-menu.png` | 图表右键层（画线/标注/大盘对照/导出） |
| `themes.png` | 日夜对照（实战屏） |
| `layouts.png` | 三段式 / 两栏 / 原版骨架 |
| `day-live.png` `night-live.png` | 只有实战屏（拼对照图用） |
| `tablet-day.png` | 平板尺寸（按钮放大到 68px） |
| `tweaks-night.png` | 调色面板（夜间态） |

由 headless Edge 生成（`--window-size` + `--screenshot`），1500px 宽。

## 明确不做的事

- 不在这里写产品逻辑（买卖、统计、存档都在 v1 里，已经跑熟）。
- 不追像素级复刻原版（v2 的第一条就是"不复刻外观"）。
- 图里的数字都是示例，不是真实训练结果。




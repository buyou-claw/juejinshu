# 05: canvas 按设备像素比放大（上限 2）

**What to build:** 图表 canvas 的 backing store = CSS 尺寸 × `min(devicePixelRatio, 2)`，绘制坐标仍按 CSS 像素写；换屏、旋转、地址栏收起时按同一条规则重设并重绘一次。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `canvas.width === Math.round(cssWidth * min(dpr, 2))`，`canvas.height` 同理（训练屏与复盘屏都成立）
- [ ] DPR 2.5 的真机/模拟环境里，K 线边缘不发虚（人工目视一次，附截图路径），且绘制代码里没有硬编码的像素比例
- [ ] DPR 1（PC 现有窗口）：backing store 与改动前一致，`accept_v0` 39 步全绿、截图无差异（允许亚像素差）
- [ ] 窗口从 1363×909 拉到 1363×780：canvas 尺寸随之变化，且只重绘一次（`LayoutCount` 增量 ≤3）
- [ ] 缩放到最小/最大两档、切 8 个周期、切日夜主题：都不出现「线宽变粗/坐标错位」
- [ ] `devicePixelRatio` 上限常量集中一处（换到 3 倍屏只改一个数字）

## 判据的写法要求

尺寸那条直接读 DOM 属性，不读截图；清晰度那条只作为人工证据，不进门的红绿。

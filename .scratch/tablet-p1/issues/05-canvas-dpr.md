# 05: canvas 按设备像素比放大（上限 2）

**What to build:** 图表 canvas 的 backing store = CSS 尺寸 × `min(devicePixelRatio, 2)`，绘制坐标仍按 CSS 像素写；换屏、旋转、地址栏收起时按同一条规则重设并重绘一次。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] `canvas.width === Math.round(cssWidth * min(dpr, 2))`，`canvas.height` 同理（训练屏与复盘屏都成立）——**按实测改成 `svg.chart-svg` 的对应物**：仓库里没有 canvas（见「交付结果与偏离」），落成 `data-render-scale = min(dpr, 2)` + 表面属性 = CSS 尺寸 + 绘制坐标不含比例；2.5 倍屏读数 2、1 倍屏读数 1、3 倍屏被按在 2
- [x] DPR 2.5 的真机/模拟环境里，K 线边缘不发虚（人工目视一次，附截图路径），且绘制代码里没有硬编码的像素比例 —— 目视 + 逐像素剖面：`[255×11, 172, 91, 91, 255×11]`（2 实心 + 1 半覆盖 = 2.47 设备像素 ≈ 1 CSS px × 2.5，正常抗锯齿，不是放大后的位图）；`window.devicePixelRatio` 在 `juejinshu/ui/**` 只读两处（算比例、挂换屏监听），静态用例钉住
- [x] DPR 1（PC 现有窗口）：backing store 与改动前一致，`accept_v0` 39 步全绿、截图无差异（允许亚像素差）—— 1 倍屏表面 = `1363×707` = 改动前的取值（本票没改这个数字），`--lane e2e` 39/39 绿，几何与首条 `<path>` 的 `d` 在 1 倍 / 2.5 倍屏逐字节相同
- [x] 窗口从 1363×909 拉到 1363×780：canvas 尺寸随之变化，且只重绘一次（`LayoutCount` 增量 ≤3）—— 6 次实测 `paints=1`（6/6），按住 4 Hz 轮询后的 `LayoutCount` 增量 **2**（对照：空操作覆盖 0）
- [x] 缩放到最小/最大两档、切 8 个周期、切日夜主题：都不出现「线宽变粗/坐标错位」—— 15 次检查（缩放两档 + 8 周期 + 主题来回）表面读数、`viewBox`、CSS 盒子（±1 px）全不变，几何只在缩放该变的地方变（`step` 变大）
- [x] `devicePixelRatio` 上限常量集中一处（换到 3 倍屏只改一个数字）——`var MAX_DPR = 2` 在 `chart.js` 只出现一次，`Math.min` 只在一处用量，其它 ui 文件 0 处提到它

## 判据的写法要求

尺寸那条直接读 DOM 属性，不读截图；清晰度那条只作为人工证据，不进门的红绿。

## 交付结果与偏离

### 偏离 1（事先约定，允许）：DPR 断言单独成文件

规格写「并入 `test_shell_tablet_layout.py`」，而那张文件由票 01 在同一批次另建 —— 为避免两分支 add/add 冲突，DPR 断言单独成 `analysis/tests/test_canvas_dpr.py`（`pytestmark = pytest.mark.ui`）。marker、缝（`analysis/uiapp.App`）、判据条数都不减。

### 偏离 2（实测推翻规格假设）：渲染器是 SVG，没有 canvas backing store

**（a）证据**

- `chart.canvas` 是宿主 **`div.chart-wrap`** 的 `data-id`（`ui/index.html:231`），里面画的是 **`svg.chart-svg`**（`ui/index.html:232`）；`juejinshu/**` 里 `<canvas>` / `getContext` / `devicePixelRatio` 出现 **0 次**。
- SVG 的 `width/height` 属性**就是布局尺寸**：把它设成 2 倍后实测 `attrW 2726 / cssW 2726 / viewBox "0 0 1363 707" / 宿主 1363×707` —— 盒子当场变 2.7 倍、溢出宿主。**同一个数不可能既是 backing store 又是布局尺寸**，所以「CSS 尺寸 × 2 当 backing store」在这个渲染器上无法成立。
- 没有 transform 缩放：`getScreenCTM().a/d` 在 dpr 1、2.5、3 下都恰好 **1.0**；`rect 1363×707` = `attr 1363×707` = `viewBox "0 0 1363 707"` = 宿主。
- 光栅按**真实**设备比例做：整页截图 dpr 1 → `1363×909`，dpr 2.5 → `3408×2273`（2.5×）；220×120 CSS 的小窗裁图 → `550×300` 设备像素。

**（b）「线条发虚」的真实成因：不存在，三条候选都否掉了**

| 候选成因 | 判据 | 实测 |
|---|---|---|
| CSS 把矢量缩放了 | `getBoundingClientRect()` vs `width/height` 属性 vs `viewBox` | 三者相等（dpr 2.5 也是 `1363×707` / `1363×707` / `0 0 1363 707`）→ 没有缩放 |
| `viewBox` 与 CSS 尺寸不一致 | 同上 + `getScreenCTM()` | `CTM = 1.0` → 1 用户单位 = 1 CSS px，不存在重采样 |
| `stroke` 被 transform 缩放 | `CTM` 的 a/d | 1.0 / 1.0 → 线宽就是 1 CSS px |
| 真的是低分辨率位图放大 | 1 CSS px 影线的逐设备像素剖面 | dpr 2.5：`[255×11, 172, 91, 91, 255×11]` = **2 个实心 + 1 个 47% 过渡 = 2.47 设备像素**（1 CSS px × 2.5）；dpr 1：`[…, 253, 92, …]` = 1 个实心 |

也就是说 2.5 倍屏上的线是**按 2.5 倍真实光栅化**的矢量（实心核 2 像素 + 边缘 1 个抗锯齿列，正常），不是「1 倍位图放大 2.5 倍」（那会出现成对的相同像素、没有实心核）。反过来说：规格里的「上限 2」如果真做成「2 倍表面再拉到 2.5 倍」，**只会更糊**。

**（c）判据落成了什么，以及 P2 怎么继续成立**

1. **唯一真值**：`chart.js` 的 `renderScale()` = `min(devicePixelRatio, MAX_DPR)`，`MAX_DPR = 2` 只定义一次；读数挂在宿主 `data-render-scale` 上（依赖 `window.devicePixelRatio` 只有两处：算比例 + 挂换屏监听）。
2. **比例进重画判据**：`paintKey` 与 `ResizeObserver` 都带上比例 →
   - 只改 DPR（换屏/系统缩放，CSS 尺寸一点不动）在**静止页面**上没有浏览器事件可听：实测
     `matchMedia('(resolution)')` 的 change、`ResizeObserver` 的 `device-pixel-content-box`、
     `window.resize` **三个都不响**（Chromium 只在重算样式/布局时顺带通知，票 04 之后静止帧不重算）。
     所以主信号是 **1 Hz 看门狗**（一次数值比较，跨档才重画），`matchMedia` 当快路径：
     **重设一次**（实测 paints=1，改动前是 0）；
   - 2.5 → 3 比例被上限按住 → **一次都不重画**（paints=0）——这是「成本封顶」唯一可观察到的后果；
   - 视口变化仍走 `ResizeObserver`，同一个尺寸只重画一次（paints=1，6/6）。
3. **坐标不含比例**：1 倍与 2.5 倍屏下 `JJS.chart.geometry()` 与首条 `<path>` 的 `d` 逐字节相同（用例 4 钉住）。
4. **P2 的 canvas 覆盖层/工具轨**：读同一份 `JJS.chart.renderScale()` / `MAX_DPR`，
   `canvas.width = round(clientWidth * renderScale())`、`ctx.setTransform(scale,0,0,scale,0,0)` 一次设定、
   绘制仍写 CSS 像素；换屏沿用同一条 `matchMedia` 监听。这条契约写进了 `docs/03` **§6.2 图表渲染表面与设备像素比**。

### 交付证据

```
# 1) 改动前一红（只回退 chart.js，缝与用例不动）
E:\ai_project\juejinshu\.venv\Scripts\python.exe -m pytest analysis/tests/test_canvas_dpr.py -q
→ 7 failed in 60.68s（读数实得 scale=None / apiScale=None / cap=None；DPR 1→2.5 重画 0 次）
  抽三条的原文：「2.5 倍屏上的表面（读数应为 '2'）：实得 {… 'scale': None, 'apiScale': None, 'cap': None}」
  复跑一次同形（4 failed / 3 deselected，同一条倍屏读数红）——两次都是同一条根因。

# 2) 改动后全绿（多次）
python -m pytest analysis/tests/test_canvas_dpr.py -q      # PATH python 3.14
→ 7 passed in 17.49s / 16.03s / 15.27s / 16.45s（四次）

# 3) 关键实测（PATH python 3.14；图在 .tmp_t05/shots/，按 .gitignore 不入库）
dpr 1  : data-render-scale=1  CTM 1.0  rect=attr=viewBox=wrap=1363×707  整页 PNG 1363×909
dpr 2.5: data-render-scale=2  CTM 1.0  rect=attr=viewBox=wrap=1363×707  整页 PNG 3408×2273（2.5×）
dpr 3  : data-render-scale=2（上限）  2.5→3 重画 0 次
影线剖面 dpr1  : [255,255,255,255,253,92,255,255,255,255]         → 1 实心
影线剖面 dpr2.5: [255×11,172,91,91,255×11]                       → 2 实心 + 1×47% 过渡
resize 909→780 : paints=1（6/6），LayoutCount 增量 2（空操作对照 0）
只换 DPR       : paints=1（改动前 0），几何与 path 不变

# 4) 1 Hz 看门狗的代价（静止 5 s × 3 轮，页面里的 MutationObserver + Performance.getMetrics）
round 0: layout 0  recalc 0  script 11.0ms/5s  task 71.4ms/5s  DOM 变更 0
round 1: layout 0  recalc 0  script  9.0ms/5s  task 58.4ms/5s  DOM 变更 0
round 2: layout 0  recalc 0  script  8.4ms/5s  task 57.3ms/5s  DOM 变更 0
→ 每拍只有两次读数（document.hidden、window.devicePixelRatio）+ 一次数值比较，**不碰 DOM**；
  跨档才调 render()。票 04 的静止帧判据没有被顶红：
  python -m pytest analysis/tests/test_ui_idle_redraw.py -q → 8 passed in 42.83s

# 5) 门（PATH python 3.14，与本机钩子同一套解释器）
python analysis\gate.py --lane fast   → 1167 passed 0 failed 1 skipped  61.0 / 68.1 / 73.2s  exit 0
python analysis\gate.py --lane e2e    → accept 39/39  92.0s（合并 01/02/04 之前）/ 84.7s  exit 0
python analysis\gate.py --lane ui     → 148 passed 0 failed 1 skipped 319.5s（.venv 3.12 跑）exit 0
```

**人工目视（不进门的红绿）**：`.tmp_t05/shots/dpr10-full.png`（1363×909）、
`.tmp_t05/shots/dpr25-full.png`（3408×2273）、`.tmp_t05/shots/wick-dpr10.png` /
`wick-dpr25.png`（各 10×3 CSS 的小窗，按设备像素出图）、
`dpr10-clip.png` / `dpr25-clip.png`（220×120 CSS 画布区域）。
结论：2.5 倍屏上 K 线/影线边缘是**实心核 + 单列抗锯齿**，不发虚、不毛边；与 1 倍屏相比只是每 CSS 像素多了 1.5 个设备像素的采样，没有重采样痕迹。

**证据可复验性（评审 N6）**：`.tmp_t05/` 已随 `.tmp*` 清理消失 —— 目录不在树里、被
`.gitignore` 忽略，**截图已不可复验**。可复验的那一半是上面「交付证据 3)」抄下来的**剖面数值
文本**（`[255×11,172,91,91,255×11]` 等）与 `test_canvas_dpr.py` 的读数断言；要再拿一次目视图
就跑 `App.shot()` 重拍（`analysis/uiapp.py`），别把 `.tmp*/` 当证据路径写进票里。

### 合并后状态（2026-11-28，集成分支含 01 + 02 + 04）

- `chart.js` 与票 01 **自动合并、无冲突**：01 的三级下限（`PRICE_MIN/SUB_MIN/VOL_MIN`，行 312–334）
  与 `rect[data-pane]`（行 365–371）、`axisY = Math.min(…, h - 6)`（行 591）都在；我的
  `MAX_DPR/renderScale/surfaceSize`（行 74–83）、`data-render-scale`、`paintKey(…, surface)`、
  `watchRatio` 也在。`paintKey` 的签名变了（多一个 `surface` 参数），调用点只有 `render()` 一处，
  01 没有改它；01 改的是 `render()` 里的版面量与 `axisY`，两块相邻但不相交。
- 合并后同时跑绿：`test_canvas_dpr.py` 7 passed（16.45s）、`test_shell_tablet_layout.py` 7 passed（11.23s）、
  `test_ui_idle_redraw.py` 8 passed（42.83s）、`--lane fast` 1167 passed。
- **`accept_v0` 在合并后 22 步红，根因不在本票**：`nav.back` 报「解钉之后没回实战屏（screen='settings'）」，
  后面 21 步全是被它连坐。原因是票 04 的快照短路（`app.js:1040-1047`，commit `d20fe7d`）
  在无新数据时提前 `return`，把后面的 `if (changed) state.pinned = null;
  if (!state.pinned) setScreen(screenForPhase(phase), …)`（`app.js:1060-1061`，2026-11-21 的旧码）
  一起跳过了 —— 而「解钉」是界面本地状态、不改变快照文本。已在回报里点给 lead，归票 04。
  本票的 39/39 证据取合并前的两次（92.0s / 84.7s），合并后由 04 修完再复跑。


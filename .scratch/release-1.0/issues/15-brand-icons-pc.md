# 15: 品牌落位（PC 侧六处）

**What to build:** 金色鼠出现在该出现的地方：窗口图标、顶栏、首页空态、关于页、桌面快捷方式；布局与字号一个不动，只换图与描边。

**Touches:** `juejinshu/ui/index.html`, `juejinshu/ui/styles.css`, `juejinshu/ui/assets/brand/**`, `tools/brand_icons.py`, `tools/make_shortcut.py`, `docs/02-界面规格.md`, `analysis/tests/test_brand_assets.py`

**Blocked by:** 01

**Status:** resolved

- [x] 窗口图标（32 / 180）与顶栏 26px 位就位；顶栏不再是方块里写一个字
- [x] 首页空态与关于页各放一版（尺寸按版面定，不撑破现有卡片）
- [x] Windows 快捷方式换成多尺寸 ico（16/32/48/256），任务栏与资源管理器都清楚
- [x] 素材直接用现成的透明 PNG，安全区留白正确；不重绘、不抠图、不加特效
- [x] 夜间主题下图标有一圈浅描边，不糊进深色背景
- [x] 布局、字号、间距零改动（硬规矩：双主题只换 token）；界面规格与截图留证

## 交付证据

**素材怎么来的（源图不进仓库）**

```
python tools\brand_icons.py --src <素材 PNG>          # 标准库实现：解码 → bbox 居中补 8% 安全区 → 面积平均
[brand] favicon-32.png        2230 B    mark-26.png   1575 B
[brand] favicon-180.png      37668 B    mark-52.png   4839 B
[brand] empty-128.png        21515 B    about-144.png 26078 B
[brand] app-256.png          67143 B    juejinshu.ico 82245 B
[brand] 写成 8 个文件 → juejinshu/ui/assets/brand
python tools\brand_icons.py --src <素材 PNG> --check
[brand] 比对：8 个文件与重算逐字节一致（退出 0）
```

- 安全区：源图内容 bbox 偏右下（`(53,28)-(1254,1223)`），裁出来后放进四周等距的方画布（每边 8%），各档同一构图；
  实测四边留白 6.2%–9.8%，四角 alpha=0、中心 alpha=253。
- 「用 Pillow 读实际像素」这条路也验过：本机 pin 的 `.venv` 里没有 Pillow（`pyproject.toml` 只有
  pytest / websockets / numpy），用例先试 `import PIL`、没有再走生成脚本自己的解码器（后者读的是全量像素，
  不是文件头）。拿本机另一个带 Pillow 12.1.1 的解释器对同一批文件读了一遍，读数逐项相同
  （`32/180/26/52/128/144/256` 全部一致，四角 0、中心 253）—— 两条路等价。
- ICO：16/32/48 存 32 位 BMP（含 AND 掩码），256 存 PNG（Vista 起的常规配方）；
  `System.Windows.Media.Imaging.BitmapDecoder`（WIC，资源管理器同一条栈）读到 **4 帧：16/32/48/256**。

**落位（PC 侧五处；第六处是 APK，16 号票）**

| 处 | 落点 | 读数（真跑，headless Edge + 真内核） |
|---|---|---|
| 窗口 favicon | `ui/index.html`：`rel=icon` 32/180 + `apple-touch-icon` 180 | `/ui/assets/brand/favicon-*.png` → `image/png` 200 |
| 顶栏 | `img.brand-mark`（26px 位，`srcset` 1x/2x） | `26×26`，`naturalWidth 26`，实际取 `mark-26.png` |
| 首页空态 | `img.state-logo`（只落在 `archive` slot） | `64×64`，natural `128×128`，`slot=archive` |
| 关于页 | `img.about-logo`（`关于` 卡第一行下） | `72×72`，natural `144×144` |
| 快捷方式 | `tools\make_shortcut.py` → 桌面「掘金鼠双盲测试.lnk」 | 目标 `start.cmd`、工作目录仓库根、图标 `juejinshu.ico`；`--check` 三项一致（退出 0）；从 .lnk 提取的图标就是那只鼠 |
| （APK） | 不在本票 | 16 号票 |

**描边走 token**：`.brand-mark` 的 `filter` 四向 `drop-shadow(1px … var(--brand-ring))`；
`--brand-ring` 日间 `transparent` / 夜间 `rgba(233,238,247,.42)`。夜间实测 `filter` 解析成
`drop-shadow(rgba(233, 238, 247, 0.42) …) ×4`，日间 `rgba(0, 0, 0, 0)`。
用 `drop-shadow` 而不是 `box-shadow`：它跟着 PNG 的 alpha 走 —— 方的盒子套圆的脑袋，
方框会把这颗脑袋框起来（`--r-mark` 现值 0px，见「已知偏差」）。

**门**

```
python analysis\gate.py --lane docs                     → exit=0（2.1s）
python analysis\gate.py --lane fast                     → exit=0  1805 passed / 0 failed / 3 skipped（150.3s）
python -m pytest analysis\tests\test_brand_assets.py -q → 28 passed（含真实像素、ICO 四档、夜间描边、布局属性 diff）
python analysis\tools_scan_public.py                    → 未豁免命中 13 处：11 处与起点 667c259 逐条相同
                                                          （本票新增 0），另 2 处来自并入的 05（tools/scan_adjust.py:4/115）
python analysis\accept_v0.py --json .tmp_brand\accept.json
   → 全绿｜失败 0 步｜覆盖 39/39｜76400 ms｜seed=947002957｜HEAD=0ead00c（退出码 0）
```

（第一次跑 accept_v0 时机器上同时有别人 `--lane docs,fast` 两条车道 + `pack_build` 在打包 7.5 GB，
另有车道中途被别人的「跑门之前先清残留」杀掉内核：`analysis/reports/accept_v0.json` 那一版是
那次环境失败的记录，不是产品红；报告是生成物、`merge=ours`，我把它恢复成 HEAD 版本、不随本票入库。）

**并入集成分支之后（要集成的人看一眼）**

`merge: 15` 把 05 的取数层并进来（`cf695dd`）。在那之后同一台机器上，39 步验收 5 跑 5 红，
而**本票自己的提交 `0ead00c` 连跑 3 次全绿**（76.5 s / 86.1 s / 76.5 s，其中一次就紧接在某次红之后）：

| 树 | accept_v0 | 首个红步 |
|---|---|---|
| `0ead00c`（本票，未并 05） | 39/39 全绿 ×3（76–86 s） | — |
| `cf695dd`（并入 05 之后） | 30–31 步红 / 13 步红（156–330 s）×5 | `chart.periods` 40 s CDP 超时（一次是浏览器掉线） |

不是本票的改动面：直接量内核（同一份资源库、同一个 seed 20260101、同一个 `/api/command`）：

```
树 0ead00c：换到 15m 232 ms，快照 608.8 KiB，根数 4433
树 cf695dd：换到 15m 561 ms，快照 1561.8 KiB，根数 11841   ← 2.6 倍，超了 P1 的 400 KiB 预算
```

也就是说 05 的读路径把同一 seed 的线段拉长了 2.7 倍、单帧快照 1.5 MiB，4 Hz 轮询下 headless Edge
跟不上 → `chart.periods` 超时 → 后面 30 步全成「前置步骤失败」。**这一条不在本票改动面**
（本票只动图片与一条 CSS 规则），要不要在收口前压回 400 KiB 由集成的人定。

**布局零改动怎么验的**：`test_brand_assets.py::test_layout_font_and_spacing_are_untouched_against_the_baseline`
把 `styles.css` 与**起点提交 667c259** 各解析成 `{选择器: {属性: 值}}`（452 条共有选择器），
只比布局/字号/间距那一族属性（宽高、margin/padding、gap、flex/grid、font-size/line-height…），
逐条相等才算过；`.brand-mark` 另外有一条不依赖历史的硬断言：`width:26px` / `height:26px` /
`flex: 0 0 26px` / `border-radius: var(--r-mark)` 一字不差、且没有 margin/padding。
**牙齿**：把 `width` 改成 28px → 2 条用例红；把夜间 `--brand-ring` 改成深色 → 1 条红；改回即绿。

**截图怎么看**（不入库，`.gitignore` 里的 `design/ui-audit/shots/`）：

```
design/ui-audit/shots/brand-day-home.png     日间：顶栏 26px + 首页空态 64px
design/ui-audit/shots/brand-day-about.png    日间：关于页 72px（版本 1.0.0 / 数据来源同卡）
design/ui-audit/shots/brand-night-home.png   夜间：同一处，图标外一圈浅描边
design/ui-audit/shots/brand-night-about.png  夜间：关于页
```

重拍（门用的同一套 `analysis/uiapp.py` + headless Edge；`Page.captureScreenshot` 要 `fromSurface:true`，
本机 headless 下发 `fromSurface:false` 回来是空白帧 —— `analysis/cdp.py` 的 `screenshot()` 正是后者，
`journey` 的截图在本机同样是空白，这一条不在本票改动面）：

```python
import base64
from analysis.uiapp import App           # 仓库根、仓库 pin 的解释器
def grab(app, name):
    data = app.cdp._send("Page.captureScreenshot", {"format": "png", "fromSurface": True})
    open(name + ".png", "wb").write(base64.b64decode(data["data"]))
with App() as app:
    grab(app, "brand-day-home")          # 顶栏 + 首页空态
    app.click("theme.toggle")
    app.wait_until(lambda: app.eval_js("document.body.dataset.theme === 'night'"))
    grab(app, "brand-night-home")
```

**已知偏差**

- 无功能偏差。两处**与本票无关但看见了的**：
  1. `--r-mark` / `--r-ctl` 在 `:root` 里用 `calc(var(--r-card) …)`，而 `--r-card` 只在主题块（`body`）上
     定义 —— 计算值是 0，所以全站的控件圆角一直是 0px（`.brand-mark`、`.ghost`、`.cta` 实测都是 `0px`）。
     改它等于一次全站外观改动，不在本票改动面；本票的描边因此不用 `box-shadow`（见上）。
  2. 本机 headless Edge 的 `fromSurface:false` 截图为空白帧（见上「重拍」）。

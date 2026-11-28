# 平板真机（几何 + 旋转 + 触摸一局）

同一份界面放到 Android 平板上：排布是否站得住、控件点不点得中、转屏后还对不对、一局打得完打不完。

## Sub-features

- **四个视口**（全部真机实测）：1363×909 全屏、1363×780 浏览器标签、1222×764 分屏、909×1234 竖屏
- **三段式下限**：主图 280 / 量窗 44 / 副图 96（阈值只在 `styles.css` 的 `--chart-*-min`，别抄第二份）
- **触控命中 ≥48px** 与 **操作按钮 104×68**（`docs/02` §2）：存量欠账在 `analysis/tablet_allowlist.json`
- **旋转**：横 → 竖 → 横，两次横向的每个面板差 ≤1px
- **光栅比例**：`data-render-scale == min(dpr, 2)`，2.5 倍屏只按 2 倍画
- **与 PC 模拟对照**：同一视口下真机与 sim 的面板高度必须接近（>12px 判红）
- **触摸一局**：`first_run` 全程触摸，走完结算与存档

## How to get to it (user POV)

平板上用浏览器打开应用地址（或等 P3 的 APK 容器），横屏看一眼三段式，
转成竖屏再转回来，然后把一局点完。

## Driving it with verify-juejinshu

```powershell
set ADB=E:\ai_project\redmik20\tools\scrcpy-win64-v5.0.1\adb.exe
set ADB_SERIAL=192.168.31.244:5555
& $py analysis\tablet_lab.py --doctor                      # 值得驱动吗（0/2）
& $py analysis\tablet_lab.py --shots .tmp_tablet           # 几何 + 旋转 + 与 sim 对照（约 16 s）
& $py analysis\tablet_journey.py --mode device --only first_run   # 触摸一局（约 12 s）
& $py analysis\tablet_journey.py --mode sim                # PC 上先跑同一批（约 45 s）
```

读数：`analysis/reports/tablet-device.json`（几何）、`tablet-journey-device.json`（一局）、
`tablet-sim.json` / `tablet-journey-sim.json`（PC 侧对照）。

## Gotchas

- 开页要 `am start --windowingMode 1`，否则分屏下的窗口是 1222 宽，量到的不是基线。
- CDP 端点来自平板 Edge 的抽象 socket（`localabstract:chrome_devtools_remote`），
  不是另起浏览器；`cdp.CDP.attach()` 接管，`touch_mode=True` 让点击变成触摸。
- 环境不合格（没 adb、没设备、还在分屏、DPR 不是 2.5）走退出码 2，与产品红分开。
- 竖屏下有 3 个速度键够不着（`deferred`，票 `small-run#18`），这是登记的欠账不是新红；
  但**新**冒出来的够不着照样红。
- 触控命中 <48px 是**棘轮**：登记过的只报告，新控件小就红；清掉一项就从
  `analysis/tablet_allowlist.json` 删掉一条，机制会提示「这一屏见不到，可以删」。

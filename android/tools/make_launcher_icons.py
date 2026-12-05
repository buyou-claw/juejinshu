# -*- coding: utf-8 -*-
"""启动图标：一份金色鼠素材 → Android 自适应图标的三层（前景 / 背景 / 单色）（票 16）。

素材**只有一份**，就是界面与 Windows 用的那张（`juejinshu/ui/assets/brand/app-256.png`，
真源是票 15 的 1254×1254 透明 PNG）。这里只做「裁内容 → 按安全区缩放 → 居中贴到 108dp 画布」，
**不重绘、不抠图、不加特效**。解码 / 面积重采样 / PNG 编码全部复用 `tools/brand_icons.py`
（标准库实现，仓库 pin 的解释器直接能跑，不引 Pillow）。

Android 自适应图标的三条规矩（写在这里，免得下一届靠记忆）：

| 项 | 值 | 出处 |
|---|---|---|
| 画布 | 每层 **108×108 dp**，遮罩只露出中间 **72×72 dp** | Android `AdaptiveIconDrawable` |
| 安全区 | 中心 **66 dp 直径的圆**：落在这里面的内容**任何遮罩都不会裁**（圆 / 方 / 水滴 / 松鼠形） | 同上 |
| 三层 | `foreground`（透明图）/ `background`（纯色）/ `monochrome`（单色，Android 13+ 主题图标） | 同上 |

所以缩放不是手调的：先量出**不透明像素离画布中心的最远距离**，再解出「让这个距离等于安全圆半径」
的那个比例。安全区再乘 `SAFETY`（0.94）当余量 —— 方角 / 圆角遮罩的边缘因此不会蹭到鼠耳朵。

输出（默认落到 `android/app/src/main/res/`，全部入库 —— 它们是**交付资源**，不是中间产物）：

```
mipmap-mdpi/ic_launcher_foreground.png      108 px        mipmap-mdpi/ic_launcher_monochrome.png
mipmap-hdpi/…                               162 px
mipmap-xhdpi/…                              216 px
mipmap-xxhdpi/…                             324 px
mipmap-xxxhdpi/…                            432 px
```

**背景不是 PNG**：它是 `@color/ic_launcher_background`（`res/values/colors.xml` 里那一个色值），
三份 XML 都引它、谁都不写第二遍十六进制 —— 「一个色值来源」这条就是这样落地的。

用法
----
```
python android\\tools\\make_launcher_icons.py                 # 用仓库里的 app-256.png 生成
python android\\tools\\make_launcher_icons.py --src <原图>     # 用 1254×1254 的原图生成（更清晰）
python android\\tools\\make_launcher_icons.py --check          # 只比对磁盘与重算是否一致
```

退出码：`0` 写成 / 一致；`1` `--check` 不一致；`2` 用法或环境（源图不在、PNG 读不了、写不动）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 本脚本在 `<root>/android/tools/`，仓库根是上两级。
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import brand_icons as icons  # noqa: E402

#: 仓库里的 108dp 资源根（`aapt` / AGP 认的就是这里）。
RES_DIR = ROOT / "android" / "app" / "src" / "main" / "res"

#: 默认素材：界面与 Windows 用的同一份（票 15 的 `app-256.png`）。
DEFAULT_SRC = icons.ASSET_DIR / "app-256.png"

#: 画布边长（dp）：自适应图标的每一层都是 108。
CANVAS_DP = 108.0

#: 安全区直径（dp）：中心 66dp 的圆，内容全在里面就任何遮罩都不会裁。
SAFE_DP = 66.0

#: 安全区余量：再留 6%，方形 / 圆角遮罩的边缘不蹭到图形。
SAFETY = 0.94

#: 密度档：`(资源目录后缀, 1dp 对应几个像素)`。
DENSITIES: tuple[tuple[str, float], ...] = (
    ("mdpi", 1.0),
    ("hdpi", 1.5),
    ("xhdpi", 2.0),
    ("xxhdpi", 3.0),
    ("xxxhdpi", 4.0),
)

#: 前景层文件名（透明，彩色的那一只鼠）。
FOREGROUND = "ic_launcher_foreground.png"
#: 单色层文件名（Android 13+ 主题图标：系统会把它整体染成一个色）。
MONOCHROME = "ic_launcher_monochrome.png"
#: 本清单：测试读它，别在用例里抄第二份尺寸。
FILES: tuple[str, ...] = (FOREGROUND, MONOCHROME)

#: 判「不透明」的 alpha 门槛（0 = 透明，1 起都算有像素）。
ALPHA_MIN = 1


def square(img: icons.Image) -> icons.Image:
    """把图补成正方形（四周等距加透明），中心不动 —— 后面才能按「离中心的距离」解缩放。"""
    side = max(img.w, img.h)
    out = icons.Image(side, side, bytearray(side * side * 4))
    left = (side - img.w) // 2
    top = (side - img.h) // 2
    for y in range(img.h):
        src = y * img.w * 4
        dst = ((top + y) * side + left) * 4
        out.data[dst:dst + img.w * 4] = img.data[src:src + img.w * 4]
    return out


def max_radius(img: icons.Image, alpha_min: int = ALPHA_MIN) -> float:
    """不透明像素**最外沿**离画布中心的距离（像素）—— 安全区要卡的就是这个数。

    量的是像素**方框的远角**，不是像素中心：中心量法对小图会低估半个像素，放大 10 倍之后
    就是整整一格（实测：9×9 的合成图按中心量，比例解出来偏大 11 px，贴上去才发现出圈）。
    """
    cx, cy = img.w / 2.0, img.h / 2.0
    farthest = 0.0
    for y in range(img.h):
        base = y * img.w * 4
        row = img.data[base:base + img.w * 4]
        for x in range(img.w):
            if row[x * 4 + 3] < alpha_min:
                continue
            dx = max(abs(x - cx), abs(x + 1 - cx))
            dy = max(abs(y - cy), abs(y + 1 - cy))
            distance = dx * dx + dy * dy
            if distance > farthest:
                farthest = distance
    return farthest ** 0.5


def safe_radius_px(canvas_px: int) -> float:
    """这张画布上「安全圆」的半径（像素）：66dp 的一半，乘余量。"""
    return (SAFE_DP / 2.0) * SAFETY * (canvas_px / CANVAS_DP)


def paste_center(canvas: icons.Image, art: icons.Image) -> None:
    """把 `art` 居中贴到 `canvas` 上（越界部分直接丢弃，不缩放）。"""
    left = (canvas.w - art.w) // 2
    top = (canvas.h - art.h) // 2
    for y in range(art.h):
        cy = top + y
        if not 0 <= cy < canvas.h:
            continue
        for x in range(art.w):
            cx = left + x
            if not 0 <= cx < canvas.w:
                continue
            src = (y * art.w + x) * 4
            dst = (cy * canvas.w + cx) * 4
            canvas.data[dst:dst + 4] = art.data[src:src + 4]


def prepare(source: icons.Image) -> tuple[icons.Image, float]:
    """源图 → `(正方形的内容图, 最远不透明像素的半径)`。两种层、五个密度共用这一份。"""
    content = square(icons.crop(source, icons.content_bbox(source)))
    radius = max_radius(content)
    if radius <= 0.0:
        raise ValueError("源图没有不透明像素（整张全透明）")
    return content, radius


def layer(content: icons.Image, radius: float, canvas_px: int, *, mono: bool) -> icons.Image:
    """一张 108dp 画布的一层：内容按安全区缩放后居中。`mono` 时只留 alpha，RGB 全 0。

    比例是一次解出来的（`安全圆半径 / 最远点半径`），但**面积重采样会把 alpha 往外抹半个像素**，
    小图上这点扩散可能刚好把最外一圈推出圆外。所以贴完再验一次，出界就缩 1 px 重来 ——
    判据是「贴完以后真的一像素都不出圈」，不是「我算过所以应该出不了圈」。
    """
    limit = safe_radius_px(canvas_px)
    side = max(1, int(round(content.w * limit / radius)))
    for _attempt in range(10):
        scaled = icons.resample(content, side)
        if mono:
            # 主题图标只认 alpha：系统的染色器会把整层换成一个色。RGB 写 0 是规范要求（不是黑底）。
            scaled = icons.Image(scaled.w, scaled.h, bytearray(scaled.data))
            for i in range(0, len(scaled.data), 4):
                scaled.data[i] = scaled.data[i + 1] = scaled.data[i + 2] = 0
        canvas = icons.Image(canvas_px, canvas_px, bytearray(canvas_px * canvas_px * 4))
        paste_center(canvas, scaled)
        if max_radius(canvas) <= limit + 0.5:
            return canvas
        if side <= 1:
            break
        side -= 1
    raise ValueError("缩到 %d px 仍出安全圆（%d dp 档的画布放不下这张图）" % (side, canvas_px))


def render(source: icons.Image) -> dict[str, bytes]:
    """源图 → `{相对 res 的路径: 字节}`。纯函数，不碰磁盘（`--check` 与写盘走同一条路）。"""
    content, radius = prepare(source)
    blobs: dict[str, bytes] = {}
    for suffix, factor in DENSITIES:
        canvas_px = int(round(CANVAS_DP * factor))
        for name in FILES:
            canvas = layer(content, radius, canvas_px, mono=(name == MONOCHROME))
            blobs["mipmap-%s/%s" % (suffix, name)] = icons.write_png(canvas)
    return blobs


def write(blobs: dict[str, bytes], res_dir: Path = RES_DIR) -> list[Path]:
    written = []
    for rel, blob in blobs.items():
        target = res_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
        written.append(target)
    return written


def check(blobs: dict[str, bytes], res_dir: Path = RES_DIR) -> list[str]:
    problems = []
    for rel, blob in blobs.items():
        target = res_dir / rel
        if not target.is_file():
            problems.append("缺文件：%s" % rel)
        elif target.read_bytes() != blob:
            problems.append("内容不一致：%s（磁盘 %d B，重算 %d B）"
                            % (rel, target.stat().st_size, len(blob)))
    for suffix, _factor in DENSITIES:
        here = res_dir / ("mipmap-" + suffix)
        if not here.is_dir():
            continue
        for extra in sorted(p.name for p in here.iterdir()
                            if p.is_file() and p.name not in FILES):
            problems.append("多出来的文件：mipmap-%s/%s（清单里没有）" % (suffix, extra))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="make_launcher_icons",
        description="金色鼠 → Android 自适应图标的前景 / 单色两层（背景是一个色值资源）。"
                    "退出码 0=写成/一致、1=--check 不一致、2=用法或环境。",
    )
    parser.add_argument("--src", default=str(DEFAULT_SRC),
                        help="源 PNG（透明背景；默认仓库里的 app-256.png）")
    parser.add_argument("--res", default=str(RES_DIR), help="输出 res 目录")
    parser.add_argument("--check", action="store_true", help="只比对磁盘与重算结果，不写盘")
    args = parser.parse_args(argv)

    source_path = Path(args.src)
    if not source_path.is_file():
        print("[launcher] 源图不在：%s" % source_path, file=sys.stderr)
        return 2
    try:
        source = icons.read_png(source_path)
    except (OSError, ValueError) as exc:
        print("[launcher] 源图读不了：%s" % exc, file=sys.stderr)
        return 2

    try:
        blobs = render(source)
    except ValueError as exc:
        print("[launcher] 生成失败：%s" % exc, file=sys.stderr)
        return 2

    res_dir = Path(args.res)
    if args.check:
        problems = check(blobs, res_dir)
        if problems:
            for line in problems:
                print("[launcher] " + line)
            print("[launcher] 比对：%d 处不一致（退出 1）" % len(problems))
            return 1
        print("[launcher] 比对：%d 个文件与重算逐字节一致（退出 0）" % len(blobs))
        return 0

    try:
        written = write(blobs, res_dir)
    except OSError as exc:
        print("[launcher] 写不动（%s）：%s" % (res_dir, exc), file=sys.stderr)
        return 2
    for path in written:
        rel = path.relative_to(res_dir).as_posix()
        print("[launcher] %-40s %7d B" % (rel, path.stat().st_size))
    print("[launcher] 写成 %d 个文件 → %s" % (len(written), res_dir))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # T1：控制台是 GBK
    raise SystemExit(main())

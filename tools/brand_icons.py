# -*- coding: utf-8 -*-
"""品牌图标：一张透明 PNG → 界面与 Windows 要用的全部尺寸（票 15、`docs/02` §2/§3/§6）。

只做「按尺寸重采样 + 补安全区」，**不重绘、不抠图、不加特效**：源图的每个像素都是
面积平均下来的，没有任何一处是画出来的。输出：

| 文件 | 尺寸 | 用在哪 |
|---|---|---|
| `favicon-32.png` | 32 | `<link rel="icon" sizes="32x32">`（窗口 / 标签页） |
| `favicon-180.png` | 180 | `<link rel="icon" sizes="180x180">` + `apple-touch-icon` |
| `mark-26.png` / `mark-52.png` | 26 / 52 | 顶栏 26px 品牌位（1x / 2x，`srcset`） |
| `empty-128.png` | 128 | 首页空态（CSS 64） |
| `about-144.png` | 144 | 关于页（CSS 72） |
| `app-256.png` | 256 | 大图标源（文档 / 发版物料引用） |
| `juejinshu.ico` | 16/32/48/256 | Windows 快捷方式、任务栏与资源管理器 |

**安全区**：源图内容 bbox 不是居中的（右下沉），这里先按 alpha 求 bbox、裁出来，
再放到一个四周等距的正方形画布上（默认每边留 **8%**），然后才缩到各档。所以每一档
的留白比例相同，16px 与 256px 是同一个构图。

**为什么不用 Pillow**：仓库 pin 的解释器里没有它（`pyproject.toml` 只有 pytest /
websockets / numpy），而这张票的生成脚本要能在这个解释器上直接复跑。解码、面积重采样、
PNG 编码、ICO 打包都在这里用标准库（`zlib` / `struct`）实现，`--check` 因此也不引入依赖。

用法
----
```
python tools\\brand_icons.py --src <透明 PNG>                  # 生成到 juejinshu/ui/assets/brand/
python tools\\brand_icons.py --src <透明 PNG> --check          # 只比对：磁盘上的与重算的一致吗
python tools\\brand_icons.py --src <透明 PNG> --pad 0.08 --out <目录>
```

退出码：`0` 写成 / 比对一致；`1` 比对不一致（`--check` 时磁盘与重算不同）；`2` 用法或环境
（源文件不在、不是 8 位 PNG、颜色类型不支持、写不动）。

**中间产物不入库**：这里只在内存里算，落盘的只有上表那 8 个文件（源图不进仓库）。
"""
from __future__ import annotations

import argparse
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

#: 仓库根：本文件在 `<root>/tools/brand_icons.py`。
ROOT = Path(__file__).resolve().parents[1]

#: 资源目录（`index.html` 里写的是 `ui/assets/brand/…`，由内核的 `/ui/*` 路由发出去）。
ASSET_DIR = ROOT / "juejinshu" / "ui" / "assets" / "brand"

#: PNG 落盘清单：`(文件名, 边长)`。测试读这张表，别在用例里抄第二份尺寸。
ASSETS: tuple[tuple[str, int], ...] = (
    ("favicon-32.png", 32),
    ("favicon-180.png", 180),
    ("mark-26.png", 26),
    ("mark-52.png", 52),
    ("empty-128.png", 128),
    ("about-144.png", 144),
    ("app-256.png", 256),
)

#: ICO 里的档位（16/32/48 存 32 位 BMP + AND 掩码，256 存 PNG —— Windows 的常规配方）。
ICO_NAME = "juejinshu.ico"
ICO_SIZES: tuple[int, ...] = (16, 32, 48, 256)
ICO_BMP_MAX = 48

#: 安全区：每边留边 = 边长 × DEFAULT_PAD。
DEFAULT_PAD = 0.08

#: 面积重采样的定点权重位数（2**14：一列最多 1400 个源像素，累加不会溢出）。
WEIGHT_BITS = 14
WEIGHT_ONE = 1 << WEIGHT_BITS
#: 「通道 × alpha × 权重」的分母与四舍五入项（横向那一趟用）。
PREMUL_ONE = WEIGHT_ONE * 255
PREMUL_HALF = PREMUL_ONE // 2

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------- PNG 解码


@dataclass
class Image:
    """8 位 RGBA 位图（`data` 是 `w*h*4` 个字节，行优先，不带 padding）。"""

    w: int
    h: int
    data: bytearray

    def offset(self, x: int, y: int) -> int:
        return (y * self.w + x) * 4


def _iter_chunks(raw: bytes):
    if raw[:8] != PNG_SIGNATURE:
        raise ValueError("不是 PNG（文件头不对）")
    offset = 8
    while offset + 8 <= len(raw):
        (length,) = struct.unpack(">I", raw[offset:offset + 4])
        kind = raw[offset + 4:offset + 8]
        body = raw[offset + 8:offset + 8 + length]
        if len(body) != length:
            raise ValueError("PNG 块被截断：%r" % (kind,))
        yield kind, body
        offset += 12 + length


def _unfilter(raw: bytes, width: int, height: int, bpp: int) -> bytearray:
    """按 PNG 的 5 种行滤波还原（规范 §9）。`bpp` = 每像素字节数。"""
    stride = width * bpp
    out = bytearray(stride * height)
    pos = 0
    for y in range(height):
        if pos >= len(raw):
            raise ValueError("IDAT 不够长（第 %d 行就没了）" % y)
        kind = raw[pos]
        pos += 1
        row = raw[pos:pos + stride]
        if len(row) != stride:
            raise ValueError("IDAT 行被截断（第 %d 行）" % y)
        pos += stride
        base = y * stride
        prev = base - stride
        if kind == 0:
            out[base:base + stride] = row
        elif kind == 1:  # Sub
            for i in range(stride):
                left = out[base + i - bpp] if i >= bpp else 0
                out[base + i] = (row[i] + left) & 0xFF
        elif kind == 2:  # Up
            for i in range(stride):
                up = out[prev + i] if y else 0
                out[base + i] = (row[i] + up) & 0xFF
        elif kind == 3:  # Average
            for i in range(stride):
                left = out[base + i - bpp] if i >= bpp else 0
                up = out[prev + i] if y else 0
                out[base + i] = (row[i] + ((left + up) >> 1)) & 0xFF
        elif kind == 4:  # Paeth
            for i in range(stride):
                left = out[base + i - bpp] if i >= bpp else 0
                up = out[prev + i] if y else 0
                upleft = out[prev + i - bpp] if (y and i >= bpp) else 0
                p = left + up - upleft
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upleft)
                pred = left if (pa <= pb and pa <= pc) else (up if pb <= pc else upleft)
                out[base + i] = (row[i] + pred) & 0xFF
        else:
            raise ValueError("未知的 PNG 行滤波：%d（第 %d 行）" % (kind, y))
    return out


def read_png(path: Path) -> Image:
    """读 8 位 PNG（灰度 / RGB / RGBA，非隔行）成 RGBA。别的形态直接说清楚哪一条不支持。"""
    raw = path.read_bytes()
    ihdr = None
    idat = bytearray()
    for kind, body in _iter_chunks(raw):
        if kind == b"IHDR":
            ihdr = body
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
    if ihdr is None or len(ihdr) < 13:
        raise ValueError("PNG 没有 IHDR")
    width, height, depth, color, _comp, _filt, interlace = struct.unpack(">IIBBBBB", ihdr[:13])
    if depth != 8:
        raise ValueError("只支持 8 位通道（这张是 %d 位）" % depth)
    if interlace:
        raise ValueError("不支持隔行 PNG（请先导出成非隔行）")
    if color not in (0, 2, 6):
        raise ValueError("只支持灰度 / RGB / RGBA（这张的颜色类型是 %d）" % color)
    channels = {0: 1, 2: 3, 6: 4}[color]
    if not idat:
        raise ValueError("PNG 里没有 IDAT（没有像素数据）")
    pixels = _unfilter(zlib.decompress(bytes(idat)), width, height, channels)

    if channels == 4:
        return Image(width, height, bytearray(pixels))
    out = bytearray(width * height * 4)
    if channels == 3:
        for i in range(width * height):
            out[i * 4:i * 4 + 3] = pixels[i * 3:i * 3 + 3]
            out[i * 4 + 3] = 255
    else:
        for i in range(width * height):
            value = pixels[i]
            out[i * 4:i * 4 + 3] = bytes((value, value, value))
            out[i * 4 + 3] = 255
    return Image(width, height, out)


# ---------------------------------------------------------------- PNG 编码


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)


def _filter_row(kind: int, row: bytes, prev: bytes, bpp: int) -> bytes:
    out = bytearray(len(row))
    for i, value in enumerate(row):
        left = row[i - bpp] if i >= bpp else 0
        up = prev[i] if prev else 0
        upleft = prev[i - bpp] if (prev and i >= bpp) else 0
        if kind == 0:
            pred = 0
        elif kind == 1:
            pred = left
        elif kind == 2:
            pred = up
        elif kind == 3:
            pred = (left + up) >> 1
        else:
            pred = _paeth(left, up, upleft)
        out[i] = (value - pred) & 0xFF
    return bytes(out)


def _filter_score(row: bytes) -> int:
    """PNG 规范推荐的启发式：把字节当有符号数，绝对值之和越小越好。"""
    return sum(value if value < 128 else 256 - value for value in row)


def write_png(img: Image) -> bytes:
    """编码成 PNG（每行挑最优滤波，zlib 级别 9）。同一输入逐字节可复现。"""
    stride = img.w * 4
    rows = []
    prev = b""
    for y in range(img.h):
        row = bytes(img.data[y * stride:(y + 1) * stride])
        best_kind, best_row, best_score = 0, None, None
        for kind in range(5):
            candidate = _filter_row(kind, row, prev, 4)
            score = _filter_score(candidate)
            if best_score is None or score < best_score:
                best_kind, best_row, best_score = kind, candidate, score
        rows.append(bytes((best_kind,)) + best_row)
        prev = row
    compressed = zlib.compress(b"".join(rows), 9)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", img.w, img.h, 8, 6, 0, 0, 0)
    return PNG_SIGNATURE + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")


# ---------------------------------------------------------------- 切削与重采样


def content_bbox(img: Image, alpha_min: int = 1) -> tuple[int, int, int, int]:
    """内容 bbox（`x0, y0, x1, y1`，`x1/y1` 是开区间）：alpha ≥ `alpha_min` 的最小矩形。"""
    x0, y0, x1, y1 = img.w, img.h, 0, 0
    for y in range(img.h):
        base = y * img.w * 4
        row = img.data[base:base + img.w * 4]
        for x in range(img.w):
            if row[x * 4 + 3] >= alpha_min:
                if x < x0:
                    x0 = x
                if x > x1:
                    x1 = x
                if y < y0:
                    y0 = y
                if y > y1:
                    y1 = y
    if x1 < x0:
        return 0, 0, img.w, img.h   # 全透明：按整张处理，别把输出变成 0×0
    return x0, y0, x1 + 1, y1 + 1


def crop(img: Image, box: tuple[int, int, int, int]) -> Image:
    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    out = bytearray(width * height * 4)
    for y in range(height):
        src = ((y0 + y) * img.w + x0) * 4
        out[y * width * 4:(y + 1) * width * 4] = img.data[src:src + width * 4]
    return Image(width, height, out)


def pad_square(img: Image, pad: float = DEFAULT_PAD) -> Image:
    """把内容放进四周等距的正方形画布（每边 `pad × 边长`）。"""
    if not 0.0 <= pad < 0.5:
        raise ValueError("--pad 要在 [0, 0.5) 之间")
    side = max(1, int(round(max(img.w, img.h) / (1.0 - 2.0 * pad))))
    out = Image(side, side, bytearray(side * side * 4))
    left = (side - img.w) // 2
    top = (side - img.h) // 2
    for y in range(img.h):
        src = y * img.w * 4
        dst = ((top + y) * side + left) * 4
        out.data[dst:dst + img.w * 4] = img.data[src:src + img.w * 4]
    return out


def _weights(dst: int, src: int) -> list[list[tuple[int, int]]]:
    """每个目标位置覆盖哪些源位置、各占多少（定点整数，列内和 = 2**WEIGHT_BITS）。"""
    scale = src / dst
    table: list[list[tuple[int, int]]] = []
    for i in range(dst):
        start = i * scale
        end = start + scale
        first = int(start)
        last = min(src, int(end) + 1)
        raw = []
        for j in range(first, last):
            overlap = min(end, j + 1.0) - max(start, float(j))
            if overlap > 0:
                raw.append((j, overlap / scale))
        total = sum(w for _, w in raw)
        ints = [(j, int(round(w / total * WEIGHT_ONE))) for j, w in raw]
        diff = WEIGHT_ONE - sum(w for _, w in ints)
        if ints:
            j, w = ints[-1]
            ints[-1] = (j, w + diff)
        table.append(ints)
    return table


def resample(img: Image, size: int) -> Image:
    """面积平均（alpha 预乘）缩到 `size × size`：缩小时不出现深色描边、不留锯齿边。"""
    if img.w == size and img.h == size:
        return Image(size, size, bytearray(img.data))
    wx = _weights(size, img.w)
    wy = _weights(size, img.h)

    # 横向：每行源像素 → size 个目标像素（存预乘后的值，8 位）
    mid = bytearray(img.h * size * 4)
    src = img.data
    for y in range(img.h):
        row = y * img.w * 4
        dst_row = y * size * 4
        for x in range(size):
            r = g = b = a = 0
            for j, weight in wx[x]:
                p = row + j * 4
                alpha = src[p + 3]
                r += src[p] * alpha * weight
                g += src[p + 1] * alpha * weight
                b += src[p + 2] * alpha * weight
                a += alpha * weight
            o = dst_row + x * 4
            # 累加的是 `通道 × alpha × 权重`，所以分母是 2**WEIGHT_BITS × 255：
            # 除完得到「预乘 alpha」的 8 位值（0…255），不是 0…65025。
            mid[o] = min(255, (r + PREMUL_HALF) // PREMUL_ONE)
            mid[o + 1] = min(255, (g + PREMUL_HALF) // PREMUL_ONE)
            mid[o + 2] = min(255, (b + PREMUL_HALF) // PREMUL_ONE)
            mid[o + 3] = min(255, (a + WEIGHT_ONE // 2) >> WEIGHT_BITS)

    # 纵向：size 行；预乘值除回 alpha
    out = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            r = g = b = a = 0
            for j, weight in wy[y]:
                p = (j * size + x) * 4
                r += mid[p] * weight
                g += mid[p + 1] * weight
                b += mid[p + 2] * weight
                a += mid[p + 3] * weight
            alpha = min(255, (a + WEIGHT_ONE // 2) >> WEIGHT_BITS)
            o = (y * size + x) * 4
            if alpha <= 0:
                out[o:o + 4] = b"\x00\x00\x00\x00"
                continue
            out[o] = min(255, ((r + WEIGHT_ONE // 2) >> WEIGHT_BITS) * 255 // alpha)
            out[o + 1] = min(255, ((g + WEIGHT_ONE // 2) >> WEIGHT_BITS) * 255 // alpha)
            out[o + 2] = min(255, ((b + WEIGHT_ONE // 2) >> WEIGHT_BITS) * 255 // alpha)
            out[o + 3] = alpha
    return Image(size, size, out)


# ---------------------------------------------------------------- ICO


def _bmp_entry(img: Image) -> bytes:
    """32 位 BMP 条目：BITMAPINFOHEADER（高度写两倍）+ 自下而上的 BGRA + 1 位 AND 掩码。"""
    width = height = img.w
    header = struct.pack("<IiiHHIIiiII", 40, width, height * 2, 1, 32, 0,
                         width * height * 4, 0, 0, 0, 0)
    pixels = bytearray(width * height * 4)
    for y in range(height):
        src = (height - 1 - y) * width * 4
        dst = y * width * 4
        for x in range(width):
            p = src + x * 4
            q = dst + x * 4
            pixels[q] = img.data[p + 2]
            pixels[q + 1] = img.data[p + 1]
            pixels[q + 2] = img.data[p]
            pixels[q + 3] = img.data[p + 3]
    mask_stride = ((width + 31) // 32) * 4
    mask = bytearray(mask_stride * height)
    for y in range(height):
        src = (height - 1 - y) * width * 4
        for x in range(width):
            if img.data[src + x * 4 + 3] == 0:
                mask[y * mask_stride + x // 8] |= 0x80 >> (x % 8)
    return header + bytes(pixels) + bytes(mask)


def build_ico(images: dict[int, Image]) -> bytes:
    """多尺寸 ICO：≤48 存 32 位 BMP，256 存 PNG（Vista 起的常规配方）。"""
    entries = []
    for size in sorted(images):
        entries.append((size, _bmp_entry(images[size]) if size <= ICO_BMP_MAX
                        else write_png(images[size])))
    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    directory = bytearray()
    blobs = bytearray()
    for size, blob in entries:
        directory += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size, 0 if size >= 256 else size,
            0, 0, 1, 32, len(blob), offset + len(blobs))
        blobs += blob
    return header + bytes(directory) + bytes(blobs)


def read_ico_sizes(raw: bytes) -> list[int]:
    """读 ICO 目录里的档位（`0` 记 256）—— 用例与 `--check` 用它看真实落盘的尺寸。"""
    if len(raw) < 6:
        raise ValueError("ICO 太短")
    reserved, kind, count = struct.unpack("<HHH", raw[:6])
    if reserved != 0 or kind != 1:
        raise ValueError("不是 ICO（reserved=%d type=%d）" % (reserved, kind))
    sizes = []
    for i in range(count):
        base = 6 + 16 * i
        if base + 16 > len(raw):
            raise ValueError("ICO 目录被截断")
        width, height = raw[base], raw[base + 1]
        sizes.append(256 if (width == 0 or height == 0) else width)
    return sizes


# ---------------------------------------------------------------- 主流程


def render(source: Image, pad: float = DEFAULT_PAD) -> dict[str, bytes]:
    """源图 → `{文件名: 字节}`。纯函数，不碰磁盘（`--check` 与写盘走同一条路）。"""
    master = pad_square(crop(source, content_bbox(source)), pad)
    out: dict[str, bytes] = {}
    for name, size in ASSETS:
        out[name] = write_png(resample(master, size))
    out[ICO_NAME] = build_ico({size: resample(master, size) for size in ICO_SIZES})
    return out


def write_assets(blobs: dict[str, bytes], out_dir: Path = ASSET_DIR) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, blob in blobs.items():
        target = out_dir / name
        target.write_bytes(blob)
        written.append(target)
    return written


def check_assets(blobs: dict[str, bytes], out_dir: Path = ASSET_DIR) -> list[str]:
    """比对磁盘与重算结果；返回不一致的说明（一致返回空表）。"""
    problems = []
    for name, blob in blobs.items():
        target = out_dir / name
        if not target.is_file():
            problems.append("缺文件：%s" % name)
            continue
        on_disk = target.read_bytes()
        if on_disk != blob:
            problems.append("内容不一致：%s（磁盘 %d B，重算 %d B）"
                            % (name, len(on_disk), len(blob)))
    known = {name for name, _ in ASSETS} | {ICO_NAME}
    if out_dir.is_dir():
        for extra in sorted(p.name for p in out_dir.iterdir() if p.is_file()):
            if extra not in known:
                problems.append("多出来的文件：%s（清单里没有，别把中间产物入库）" % extra)
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="brand_icons",
        description="从一张透明 PNG 生成品牌图标（PNG 各档 + 多尺寸 ICO）。"
                    "退出码 0=写成/一致、1=--check 不一致、2=用法或环境。",
    )
    parser.add_argument("--src", help="源 PNG（透明背景，非隔行 8 位）")
    parser.add_argument("--out", default=str(ASSET_DIR), help="输出目录（默认 juejinshu/ui/assets/brand）")
    parser.add_argument("--pad", type=float, default=DEFAULT_PAD, help="每边留白占边长的比例（默认 0.08）")
    parser.add_argument("--check", action="store_true", help="只比对磁盘与重算结果，不写盘")
    args = parser.parse_args(argv)

    if not args.src:
        print("[brand] 缺 --src：给一张透明 PNG 的路径", file=sys.stderr)
        return 2
    source_path = Path(args.src)
    if not source_path.is_file():
        print("[brand] 源文件不在：%s" % source_path, file=sys.stderr)
        return 2
    try:
        source = read_png(source_path)
    except (OSError, ValueError, zlib.error) as exc:
        print("[brand] 源图读不了：%s" % exc, file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    blobs = render(source, args.pad)

    if args.check:
        problems = check_assets(blobs, out_dir)
        if problems:
            for line in problems:
                print("[brand] " + line)
            print("[brand] 比对：%d 处不一致（退出 1）" % len(problems))
            return 1
        print("[brand] 比对：%d 个文件与重算逐字节一致（退出 0）" % len(blobs))
        return 0

    try:
        written = write_assets(blobs, out_dir)
    except OSError as exc:
        print("[brand] 写不动（%s）：%s" % (out_dir, exc), file=sys.stderr)
        return 2
    for path in written:
        print("[brand] %-18s %7d B" % (path.name, path.stat().st_size))
    print("[brand] 写成 %d 个文件 → %s" % (len(written), out_dir))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # T1：控制台是 GBK
    raise SystemExit(main())

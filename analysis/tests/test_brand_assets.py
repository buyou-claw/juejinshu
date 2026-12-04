# -*- coding: utf-8 -*-
"""票 15 · 品牌落位（PC 侧五处）的静态门（不起浏览器）。

断言对象是「用户能看见的那几处」与「硬规矩 5 那条线」，不是实现细节：

1. **资源与真实像素**：`juejinshu/ui/assets/brand/` 里的每一档都在、边长对、四角透明、中心不透明；
   有 Pillow 就用 Pillow 解码（`.venv` 里有它时走这条路），没有就用生成脚本的解码器 —— 两条路
   读的都是**全量像素**，不是只看文件头。
2. **ICO 四档**：目录里就是 16/32/48/256；每帧的 DIB/PNG 头报的尺寸与目录一致；256 那帧是 PNG。
3. **安全区**：内容 bbox 在四边都留了 ≥5% 的透明边（源图 bbox 偏右下，生成时补的就是这块）。
4. **引用的是我们那份**：`index.html` 的 `rel=icon`（32/180）、`apple-touch-icon`、顶栏 26px 位、
   首页空态、关于页，五处 `src` / `href` 都指向 `ui/assets/brand/…`，且顶栏不再是方块里写「掘」。
5. **夜间有描边且走 token**：`.brand-mark` 的 `box-shadow` 吃 `--brand-ring`；日间透明、夜间浅色。
6. **布局与字号零改动**：对票的起点提交 `667c259` 的 `styles.css` 做**属性级** diff —— 两边都有的
   选择器，布局/字号/间距属性逐条相等；品牌位那几条关键声明再加一条「一字不差」的断言（不依赖历史）。

期望值一律从 `tools/brand_icons.py` 的清单与文档里的口径来，不在用例里抄第二份尺寸。
"""
from __future__ import annotations

import re
import struct
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import brand_icons as icons  # noqa: E402
from tools import make_shortcut as shortcut  # noqa: E402

HTML = ROOT / "juejinshu" / "ui" / "index.html"
CSS = ROOT / "juejinshu" / "ui" / "styles.css"
DOC02 = ROOT / "docs" / "02-界面规格.md"

#: 这张票的起点（`ticket/15-brand-icons-pc` 从 `v1.0-integration` 的 667c259 开出来）。
#: 用固定 sha 而不是 `HEAD`：`HEAD` 会随本票的提交一起变，diff 就成了自证。
BASELINE_SHA = "667c259"

#: 布局 / 字号 / 间距：这几族属性改一条就算破「双主题只换 token」（AGENTS 硬规矩 5）。
LAYOUT_PROPS = frozenset({
    "display", "position", "top", "right", "bottom", "left", "inset",
    "width", "height", "min-width", "min-height", "max-width", "max-height",
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
    "gap", "row-gap", "column-gap",
    "flex", "flex-basis", "flex-grow", "flex-shrink", "flex-wrap", "flex-direction",
    "grid-template-columns", "grid-template-rows", "grid-template-areas",
    "grid-column", "grid-row", "grid-area", "grid-auto-flow",
    "font", "font-size", "font-weight", "line-height", "letter-spacing",
    "text-align", "white-space", "vertical-align",
    "align-items", "align-self", "justify-content", "justify-self", "place-items",
    "overflow", "overflow-x", "overflow-y", "border-radius", "box-sizing",
})


# ---------------------------------------------------------------- 工具：读像素


def _load_rgba(path: Path) -> tuple[int, int, bytes]:
    """读成 RGBA。有 Pillow 就让它读（仓库 `.venv` 里装了的话），没有就走生成脚本的解码器。"""
    try:
        from PIL import Image  # noqa: F401  (Pillow 不在 pin 里，缺了不算错)
    except Exception:
        img = icons.read_png(path)
        return img.w, img.h, bytes(img.data)
    from PIL import Image
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
        return rgba.width, rgba.height, rgba.tobytes()


def _alpha(data: bytes, width: int, x: int, y: int) -> int:
    return data[(y * width + x) * 4 + 3]


# ---------------------------------------------------------------- 1. 资源与像素


@pytest.mark.parametrize("name,size", icons.ASSETS)
def test_each_png_exists_and_decodes_to_the_declared_size(name, size):
    path = icons.ASSET_DIR / name
    assert path.is_file(), "缺图标资源：%s（跑 tools\\brand_icons.py 生成）" % path
    width, height, data = _load_rgba(path)
    assert (width, height) == (size, size), "%s 的实际像素是 %d×%d，应为 %d×%d" % (
        name, width, height, size, size)
    assert len(data) == size * size * 4, "%s 的像素数据长度对不上（%d）" % (name, len(data))

    # 四角必须透明（圆角外观靠留白 + CSS 的 border-radius，不靠画一张白底）
    for x, y in ((0, 0), (size - 1, 0), (0, size - 1), (size - 1, size - 1)):
        assert _alpha(data, size, x, y) == 0, "%s 的角 (%d,%d) 不透明：会把深色底透成一块方角" % (
            name, x, y)
    # 中心不能是空的：中间那格得是鼠脸，不是一片透明
    assert _alpha(data, size, size // 2, size // 2) > 200, "%s 中心几乎全透明（图标是空的？）" % name
    assert max(data[3::4]) > 200, "%s 没有一像素是实的" % name


def test_no_stray_files_in_the_asset_dir():
    """清单外的文件一律算「中间产物入库」：生成脚本只落 `ASSETS` + ICO。"""
    known = {name for name, _ in icons.ASSETS} | {icons.ICO_NAME}
    extras = sorted(p.name for p in icons.ASSET_DIR.iterdir() if p.is_file() and p.name not in known)
    assert not extras, "资源目录里多出来这些：%r（中间产物别入库）" % (extras,)


@pytest.mark.parametrize("name,size", [item for item in icons.ASSETS if item[1] >= 26])
def test_content_keeps_a_safe_area_on_every_side(name, size):
    """安全区：内容 bbox 四边都留 ≥5% 的透明边（源图偏右下，生成时补的就是这块）。"""
    img = icons.read_png(icons.ASSET_DIR / name)
    x0, y0, x1, y1 = icons.content_bbox(img)
    margins = (x0, y0, size - x1, size - y1)
    floor = max(1, int(size * 0.05))
    assert min(margins) >= floor, "%s 的内容贴到边上了（四边留白 %r，至少要 %d px）" % (
        name, margins, floor)
    assert max(margins) <= int(size * 0.13), "%s 四边留白过大（%r），图形会被缩得太小" % (name, margins)


# ---------------------------------------------------------------- 2. ICO


def test_ico_carries_the_four_sizes_and_each_frame_matches_it():
    path = icons.ASSET_DIR / icons.ICO_NAME
    assert path.is_file(), "缺 Windows 图标：%s" % path
    raw = path.read_bytes()
    assert icons.read_ico_sizes(raw) == list(icons.ICO_SIZES), (
        "ICO 的档位不是 %r：%r" % (icons.ICO_SIZES, icons.read_ico_sizes(raw)))

    count = 4
    for index in range(count):
        base = 6 + 16 * index
        width = raw[base]
        _colors, _rsv, _planes, bits, length, offset = struct.unpack("<BBHHII", raw[base + 2:base + 16])
        size = 256 if width == 0 else width
        assert bits == 32, "ICO 第 %d 帧不是 32 位" % index
        assert offset + length <= len(raw), "ICO 第 %d 帧越界" % index
        frame = raw[offset:offset + length]
        if size > icons.ICO_BMP_MAX:
            assert frame.startswith(icons.PNG_SIGNATURE), "256 那帧应当是 PNG"
            w, h = struct.unpack(">II", frame[16:24])
            assert (w, h) == (size, size), "256 那帧的 PNG 头是 %d×%d" % (w, h)
        else:
            dib_w, dib_h = struct.unpack("<ii", frame[4:12])
            assert (dib_w, dib_h) == (size, size * 2), (
                "第 %d 帧的 DIB 头是 %d×%d（高度应写两倍）" % (index, dib_w, dib_h))


# ---------------------------------------------------------------- 3. HTML 引用


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str], str]] = []
        self._open: str | None = None

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {k: (v or "") for k, v in attrs}, ""))
        if tag == "img":
            self._open = tag

    def handle_data(self, data):
        if self._open and data.strip():
            tag, attrs, text = self.tags[-1]
            self.tags[-1] = (tag, attrs, text + data.strip())

    def handle_endtag(self, tag):
        if tag == "img":
            self._open = None


def _tags() -> list[tuple[str, dict[str, str], str]]:
    parser = _Tags()
    parser.feed(HTML.read_text(encoding="utf-8"))
    return parser.tags


def _attr(tags, tag: str, **want) -> dict[str, str] | None:
    for name, attrs, _text in tags:
        if name != tag:
            continue
        if all(attrs.get(key) == value for key, value in want.items()):
            return attrs
    return None


def _asset_file(href: str) -> Path:
    """`ui/assets/brand/x.png`（页面上写的）→ 仓库里的 `juejinshu/ui/assets/brand/x.png`。"""
    assert href.startswith("ui/"), "图标路径应当相对界面的 URL 根写：%r" % href
    return ROOT / "juejinshu" / href


def test_window_icon_links_point_at_our_assets():
    tags = _tags()
    icon32 = _attr(tags, "link", rel="icon", sizes="32x32")
    icon180 = _attr(tags, "link", rel="icon", sizes="180x180")
    apple = _attr(tags, "link", rel="apple-touch-icon")
    assert icon32 and icon32["href"] == "ui/assets/brand/favicon-32.png", "32 的窗口图标没接上"
    assert icon180 and icon180["href"] == "ui/assets/brand/favicon-180.png", "180 的窗口图标没接上"
    assert apple and apple.get("sizes") == "180x180" and apple["href"] == "ui/assets/brand/favicon-180.png", (
        "apple-touch-icon 没接上 180 那一份")
    for href in (icon32["href"], icon180["href"]):
        assert _asset_file(href).is_file(), "页面引用了不存在的文件：%s" % href


def test_topbar_slot_is_the_image_not_the_old_square():
    tags = _tags()
    mark = _attr(tags, "img", **{"class": "brand-mark"})
    assert mark is not None, "顶栏品牌位不是 <img>（还是方块里写「掘」？）"
    assert mark["src"] == "ui/assets/brand/mark-26.png", "顶栏引用的不是我们那份 26px 图标"
    assert mark.get("srcset", "").find("mark-52.png 2x") >= 0, "顶栏缺 2x（DPR 2 会糊）"
    assert (mark.get("width"), mark.get("height")) == ("26", "26"), "顶栏图标的内联尺寸不是 26×26"
    assert _asset_file(mark["src"]).is_file()

    spans = [attrs for name, attrs, text in tags
             if name == "span" and attrs.get("class") == "brand-mark" and text]
    assert not spans, "顶栏还留着一个写字的 .brand-mark：%r" % (spans,)


def test_home_empty_state_and_about_page_have_their_own_copies():
    tags = _tags()
    empty = _attr(tags, "img", **{"class": "state-logo"})
    assert empty is not None, "首页空态没有品牌图"
    assert empty["src"] == "ui/assets/brand/empty-128.png"
    assert (empty.get("width"), empty.get("height")) == ("64", "64"), "空态的版面尺寸应是 64"

    about = _attr(tags, "img", **{"class": "about-logo"})
    assert about is not None, "关于页没有品牌图"
    assert about["src"] == "ui/assets/brand/about-144.png"
    assert (about.get("width"), about.get("height")) == ("72", "72"), "关于页的版面尺寸应是 72"

    for attrs in (empty, about):
        assert _asset_file(attrs["src"]).is_file()


# ---------------------------------------------------------------- 4. 主题：夜间描边


def _blocks(css: str, selector: str) -> list[str]:
    return [m.group(1) for m in re.finditer(rf"{selector}\s*\{{(.*?)\}}", css, re.S)]


def _decls(block: str) -> dict[str, str]:
    out = {}
    for item in block.split(";"):
        key, _, value = item.partition(":")
        if key.strip().startswith("--"):
            out[key.strip()] = value.strip()
    return out


def _luminance(value: str) -> float:
    """从 `#rrggbb` / `rgb()` / `rgba()` 里算相对亮度（0…1）；认不出来就断言失败。"""
    text = value.strip()
    if text in {"transparent", "none"}:
        return 0.0
    match = re.search(r"#([0-9a-fA-F]{6})", text)
    if match:
        r, g, b = (int(match.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    else:
        match = re.search(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)", text)
        assert match, "认不出这个颜色：%r" % value
        r, g, b = (float(match.group(i)) for i in (1, 2, 3))
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def _ring_tokens() -> dict[str, str]:
    css = CSS.read_text(encoding="utf-8")
    out = {}
    for theme in ("day", "night"):
        blocks = _blocks(css, rf'body\[data-theme="{theme}"\]')
        assert blocks, "styles.css 缺 %s 主题块" % theme
        decls = _decls(blocks[0])
        assert "--brand-ring" in decls, "%s 主题没有 --brand-ring（描边没走 token）" % theme
        out[theme] = decls["--brand-ring"]
    return out


def test_night_theme_has_a_light_ring_through_a_token():
    ring = _ring_tokens()
    assert _luminance(ring["day"]) == 0.0, "日间不该有描边（浅底上那圈反而脏）：%r" % ring["day"]
    assert _luminance(ring["night"]) >= 0.7, "夜间描边不够浅（%r）：深色底上会糊" % ring["night"]
    alpha = re.search(r"rgba\(\s*[\d.]+\s*,\s*[\d.]+\s*,\s*[\d.]+\s*,\s*([\d.]+)\s*\)", ring["night"])
    assert alpha and float(alpha.group(1)) >= 0.2, "夜间描边太淡，看不见：%r" % ring["night"]


def test_brand_mark_rule_uses_the_token():
    css = CSS.read_text(encoding="utf-8")
    blocks = [b for b in _blocks(css, r"\.brand-mark") if "filter" in b or "width" in b]
    assert blocks, "styles.css 里找不到 .brand-mark 的规则"
    rule = " ".join(" ".join(blocks).split())
    assert "drop-shadow(1px 0 0 var(--brand-ring))" in rule, (
        ".brand-mark 的描边没吃 --brand-ring（写死了颜色？）")
    assert rule.count("var(--brand-ring)") >= 4, "描边没铺满四个方向（只有一面会像投影）"
    assert "background: linear-gradient" not in rule, "原来的渐变方块没撤掉，会从透明像素里透出来"
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", rule), "描边里写死了颜色"


# ---------------------------------------------------------------- 5. 布局零改动


def _parse_css(text: str) -> dict[str, dict[str, str]]:
    """够用的 CSS 解析：返回 `{选择器（@media 带前缀）: {属性: 值}}`；`@keyframes` 整块跳过。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    rules: dict[str, dict[str, str]] = {}

    def read_block(pos: int, context: str) -> int:
        buffer: list[str] = []
        while pos < len(text):
            char = text[pos]
            if char == "{":
                prelude = "".join(buffer).strip()
                buffer = []
                lowered = prelude.lower()
                if lowered.startswith("@keyframes") or lowered.startswith("@font-face"):
                    depth, pos = 1, pos + 1
                    while pos < len(text) and depth:
                        depth += (text[pos] == "{") - (text[pos] == "}")
                        pos += 1
                    continue
                if prelude.startswith("@"):
                    pos = read_block(pos + 1, (context + " " + prelude).strip())
                    continue
                selectors = [s.strip() for s in prelude.split(",") if s.strip()]
                pos = read_decls(pos + 1, selectors, context)
                continue
            if char == "}":
                return pos + 1
            buffer.append(char)
            pos += 1
        return pos

    def read_decls(pos: int, selectors: list[str], context: str) -> int:
        buffer: list[str] = []
        depth = 0
        while pos < len(text):
            char = text[pos]
            if char == "{" and depth == 0:
                # 规则里套规则（本文件只在 @media 里出现）：交给外层继续读
                return read_block(pos, context)
            if char == "}" and depth == 0:
                body = "".join(buffer)
                decls = {}
                for item in body.split(";"):
                    key, sep, value = item.partition(":")
                    if sep and key.strip():
                        decls[key.strip().lower()] = " ".join(value.split())
                for selector in selectors:
                    key = f"{context} >> {selector}".strip(" >")
                    rules.setdefault(key, {}).update(decls)
                return pos + 1
            buffer.append(char)
            pos += 1
        return pos

    read_block(0, "")
    return rules


def _baseline_css() -> str:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "show", "%s:juejinshu/ui/styles.css" % BASELINE_SHA],
        capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.returncode != 0:
        pytest.skip("拿不到起点提交 %s 的 styles.css（浅克隆？）：%s"
                    % (BASELINE_SHA, (proc.stderr or "").strip()[:120]))
    return proc.stdout


def test_layout_font_and_spacing_are_untouched_against_the_baseline():
    """两边都有的选择器：布局/字号/间距属性逐条相等（不新增、不修改、不删除）。"""
    before = _parse_css(_baseline_css())
    after = _parse_css(CSS.read_text(encoding="utf-8"))
    assert before, "基线 styles.css 没解析出任何规则（解析器坏了，这条会空转）"
    assert after, "当前 styles.css 没解析出任何规则"
    legacy = [name for name in (".topbar", ".brand", ".brand-mark", ".stat", ".set-card", ".state")]
    missing = [name for name in legacy if name not in before or name not in after]
    assert not missing, "这几条基线规则没解析到，diff 会漏掉它们：%r" % (missing,)
    shared = set(before) & set(after)
    assert len(shared) >= 400, "两边共有的选择器只有 %d 条（解析器坏了？diff 会空转）" % len(shared)

    problems = []
    for selector, old in before.items():
        new = after.get(selector)
        if new is None:
            continue   # 整条规则被删掉不是这张票的事（删规则会让别人红）
        old_layout = {k: v for k, v in old.items() if k in LAYOUT_PROPS}
        new_layout = {k: v for k, v in new.items() if k in LAYOUT_PROPS}
        for key in sorted(set(old_layout) | set(new_layout)):
            if old_layout.get(key) != new_layout.get(key):
                problems.append("%s · %s：%r → %r" % (
                    selector, key, old_layout.get(key), new_layout.get(key)))
    assert not problems, "布局 / 字号 / 间距动了 %d 处：\n  %s" % (
        len(problems), "\n  ".join(problems[:12]))


def test_brand_mark_keeps_its_exact_26px_box():
    """不依赖历史的硬断言：品牌位就是 26×26、圆角走 `--r-mark`、内边距为零。"""
    css = CSS.read_text(encoding="utf-8")
    rules = [b for b in _blocks(css, r"\.brand-mark") if "width" in b]
    assert rules, "找不到 .brand-mark 的尺寸声明"
    body = " ".join(" ".join(rules[0].split()).split())
    for want in ("width: 26px", "height: 26px", "flex: 0 0 26px", "border-radius: var(--r-mark)"):
        assert want in body, "品牌位的布局声明少了 %r（字号与布局一个不动的判据）" % want
    for prop in ("margin", "padding"):
        assert prop + ":" not in body, "品牌位新增了 %s（只换图与描边，不动间距）" % prop


def test_new_icon_slots_only_set_their_own_size():
    """新加的图标位只许写自己的尺寸与显隐，不新增字号/间距。"""
    css = CSS.read_text(encoding="utf-8")
    for selector, class_name in ((".about-logo", "关于页"), (r"\.state-logo", "空态")):
        blocks = _blocks(css, selector)
        assert blocks, "找不到 %s 的规则" % class_name
        for block in blocks:
            decls = {}
            for item in block.split(";"):
                key, _, value = item.partition(":")
                if key.strip():
                    decls[key.strip().lower()] = " ".join(value.split())
            assert set(decls) <= {"display", "width", "height"}, (
                "%s 的规则里出现了尺寸/显隐以外的东西：%r" % (class_name, sorted(decls)))


# ---------------------------------------------------------------- 6. 生成脚本与快捷方式


def test_generator_is_pure_and_round_trips(tmp_path):
    """2×2 → 1×1 就是四个像素的平均；写出来的 PNG 读回来还是它；ICO 目录读得回来。"""
    square = icons.Image(2, 2, bytearray([
        10, 20, 30, 255, 30, 40, 50, 255,
        50, 60, 70, 255, 70, 80, 90, 255,
    ]))
    one = icons.resample(square, 1)
    assert (one.w, one.h) == (1, 1)
    assert list(one.data) == [40, 50, 60, 255], "面积平均算错了：%r" % (list(one.data),)

    png = tmp_path / "one.png"
    png.write_bytes(icons.write_png(square))
    back = icons.read_png(png)
    assert (back.w, back.h) == (2, 2) and bytes(back.data) == bytes(square.data), "PNG 往返不一致"

    ico = icons.build_ico({16: icons.pad_square(square, 0.1), 256: icons.resample(square, 256)})
    assert icons.read_ico_sizes(ico) == [16, 256]


def test_padding_puts_the_content_in_the_middle_of_a_square():
    """偏右下的内容会被裁出来居中：裁完 bbox 贴着左上角，补完四边留白相等。"""
    img = icons.Image(6, 4, bytearray(6 * 4 * 4))
    for x in range(3, 6):
        for y in range(1, 4):
            offset = (y * 6 + x) * 4
            img.data[offset:offset + 4] = bytes((255, 0, 0, 255))
    cropped = icons.crop(img, icons.content_bbox(img))
    assert (cropped.w, cropped.h) == (3, 3), "bbox 裁出来的不是 3×3：%r" % ((cropped.w, cropped.h),)
    padded = icons.pad_square(cropped, 0.25)
    assert padded.w == padded.h == 6, "补边后的边长不对：%d" % padded.w
    x0, y0, x1, y1 = icons.content_bbox(padded)
    assert (x0, y0, padded.w - x1, padded.h - y1) == (1, 1, 2, 2), (
        "留白不是等距的：%r" % ((x0, y0, padded.w - x1, padded.h - y1),))


def test_shortcut_tool_targets_the_repo_and_carries_no_absolute_path():
    assert shortcut.ICO_PATH == icons.ASSET_DIR / icons.ICO_NAME, "快捷方式用的不是那份多尺寸 ico"
    assert shortcut.TARGET_PATH == ROOT / "start.cmd", "快捷方式没指向启动器"
    assert shortcut.LINK_NAME.endswith(".lnk")

    source = (ROOT / "tools" / "make_shortcut.py").read_text(encoding="utf-8")
    assert not re.search(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]", source), (
        "工具里写了盘符绝对路径（公开面扫描会抓）")

    script = shortcut.create_script(Path("桌面") / shortcut.LINK_NAME)
    assert "juejinshu.ico,0" in script, "拼出来的脚本没设图标"
    assert "start.cmd" in script, "拼出来的脚本没指向 start.cmd"
    assert script.count("'") % 2 == 0, "单引号没成对，PowerShell 会语法错"
    assert shortcut.ps_quote("a'b") == "'a''b'", "单引号没转义"


def test_docs02_lists_the_icons_and_the_shortcut():
    """硬规矩 1：界面上有图标位的地方，`docs/02` 里得先写清尺寸与落点。"""
    text = DOC02.read_text(encoding="utf-8")
    for token in ("brandRing", "mark-26.png", "empty-128.png", "about-144.png",
                  "juejinshu.ico", "make_shortcut.py", "26px", "64px", "72px"):
        assert token in text, "docs/02 少了图标位的这一条：%s" % token

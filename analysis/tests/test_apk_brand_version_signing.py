# -*- coding: utf-8 -*-
"""票 16 · APK 的品牌、版本与签名包：能装、能开、**是签名包不是调试包**。

三件事在这里各有一组判据，全部**静态可判**（不起 Gradle、不连设备）：真起构建与装机是票里的
证据（`docs/05` §12.7），用例只把「改了会静默走偏」的那几条钉住。

1. **自适应图标**（`android/app/src/main/res/`）
   - 三层资源都真在、边长就是 108dp × 密度档（读 PNG 头，不猜）；
   - 内容全部落在中心 **66dp 的安全圆**里 —— 圆 / 方 / 水滴任何遮罩都裁不到鼠耳朵；
   - 单色层是**纯 alpha 剪影**（RGB 全 0），且与彩色层是同一只鼠；
   - 两份 adaptive-icon XML 只引 `@color/ic_launcher_background` 与两个 `@mipmap/…`，**不写十六进制**。
2. **背景色一个来源**
   - `res/values/colors.xml` 里 `ic_launcher_background` 只定义一次；
   - 它的值等于界面的 `hero-a`（`juejinshu/ui/styles.css` 日间主题）—— PC 顶栏 / 关于页与手机上
     那个图标同一个色系，改任何一边都会红。
3. **版本同源**（`docs/03` §4.1、票 14）
   - `app/build.gradle.kts` 里**没有** `versionName = "x.y.z"` / `versionCode = <数字>` 字面量；
   - 它读的是 `juejinshu/__init__.py` 的 `__version__`，`versionCode` 按
     `major*10000 + minor*100 + patch` 推（1.0.0 → 10000），每段超 99 当场抛错；
   - 本机有构建产物时用 `aapt` 反读，versionName / versionCode 必须与真值一致（没有产物就跳过）。
4. **签名材料不进仓库**
   - 跟踪清单里没有任何 `.jks` / `.keystore` / `.pem`，`local.properties` 也没被跟踪；
   - gradle 里四项材料全部从**环境变量**读，没有口令字面量、没有盘符路径；
   - 材料不齐时**不签名**（`signingConfig` 为 null），不拿 debug 证书冒充 release。
5. **文档口径**：`docs/00` / `docs/02` / `docs/05` 写清系统下限、自适应图标三层、
   `versionCode` 推导规则与 release 签名四件环境变量。
"""
from __future__ import annotations

import importlib.util
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import juejinshu  # noqa: E402
from tools import brand_icons as icons  # noqa: E402

ANDROID = ROOT / "android"
RES = ANDROID / "app" / "src" / "main" / "res"
GRADLE = ANDROID / "app" / "build.gradle.kts"
MANIFEST = ANDROID / "app" / "src" / "main" / "AndroidManifest.xml"
COLORS = RES / "values" / "colors.xml"
CSS = ROOT / "juejinshu" / "ui" / "styles.css"
DOC00 = ROOT / "docs" / "00-需求基线.md"
DOC02 = ROOT / "docs" / "02-界面规格.md"
DOC05 = ROOT / "docs" / "05-测试框架.md"


def _launcher_module():
    """按路径加载 `android/tools/make_launcher_icons.py`（`android/` 不是 Python 包，别为它加 `__init__`）。"""
    path = ANDROID / "tools" / "make_launcher_icons.py"
    assert path.is_file(), "缺生成器：%s（图标资源的真源）" % path.relative_to(ROOT).as_posix()
    spec = importlib.util.spec_from_file_location("jjs_make_launcher_icons", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


launcher = _launcher_module()

#: Android 官方安全区：中心 66dp 直径的圆（`AdaptiveIconDrawable`）。
SAFE_RADIUS_DP = launcher.SAFE_DP / 2.0

#: 「构建产物」/「本机缓存」两种目录：扫签名材料时跳过（里面的东西本来就不入库）。
_SKIP_DIRS = frozenset({"build", ".gradle", "__pycache__"})


# ---------------------------------------------------------------- 工具


def _png_size(path: Path) -> tuple[int, int]:
    """只读 PNG 头（IHDR）：解码整张太慢，尺寸这一条不值得解像素。"""
    raw = path.read_bytes()
    assert raw[:8] == icons.PNG_SIGNATURE, "%s 不是 PNG" % path.name
    return struct.unpack(">II", raw[16:24])


def _size_of_bytes(blob: bytes) -> tuple[int, int]:
    assert blob[:8] == icons.PNG_SIGNATURE
    return struct.unpack(">II", blob[16:24])


def _opaque_pixels(img: icons.Image, alpha_min: int = 1):
    """逐像素产出 `(x, y, r, g, b, a)`（只给不透明的）。"""
    for y in range(img.h):
        base = y * img.w * 4
        row = img.data[base:base + img.w * 4]
        for x in range(img.w):
            offset = x * 4
            if row[offset + 3] >= alpha_min:
                yield x, y, row[offset], row[offset + 1], row[offset + 2], row[offset + 3]


def _css_hero_a() -> str:
    """界面日间主题的 `hero-a`（十六进制小写、不带 `#`）。"""
    css = CSS.read_text(encoding="utf-8")
    block = re.search(r'body\[data-theme="day"\]\s*\{(.*?)\}', css, re.S)
    assert block, "styles.css 里找不到日间主题块"
    token = re.search(r"--hero-a\s*:\s*#([0-9a-fA-F]{6})", block.group(1))
    assert token, "日间主题里没有 hero-a（图标底色要对账的那一个 token）"
    return token.group(1).lower()


def _tracked_files() -> list[str] | None:
    proc = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=False)
    if proc.returncode != 0:
        return None
    return [p.decode("utf-8", "surrogateescape") for p in proc.stdout.split(b"\x00") if p]


def _aapt() -> Path | None:
    """本机 `aapt`（`$ANDROID_HOME/build-tools/<版本>/aapt.exe`，取最高版本）。"""
    home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if not home:
        return None
    build_tools = Path(home) / "build-tools"
    if not build_tools.is_dir():
        return None
    for folder in sorted(build_tools.iterdir(), reverse=True):
        for exe in ("aapt.exe", "aapt"):
            if (folder / exe).is_file():
                return folder / exe
    return None


# ---------------------------------------------------------------- 1. 三层资源真在


@pytest.mark.parametrize("suffix,factor", launcher.DENSITIES)
@pytest.mark.parametrize("name", launcher.FILES)
def test_each_layer_exists_at_108dp_for_its_density(name, suffix, factor):
    path = RES / ("mipmap-" + suffix) / name
    assert path.is_file(), "缺图标资源：%s（跑 android\\tools\\make_launcher_icons.py 生成）" % (
        path.relative_to(ROOT).as_posix())
    expected = int(round(launcher.CANVAS_DP * factor))
    assert _png_size(path) == (expected, expected), (
        "%s 的像素尺寸不是 %d×%d（108dp × %s）" % (path.name, expected, expected, suffix))


@pytest.mark.parametrize("suffix", ["mdpi", "xxxhdpi"])
def test_content_stays_inside_the_66dp_safe_circle(suffix):
    """安全区：**所有**不透明像素都在中心 66dp 的圆里 —— 任何遮罩都裁不到内容。"""
    factor = dict(launcher.DENSITIES)[suffix]
    path = RES / ("mipmap-" + suffix) / launcher.FOREGROUND
    img = icons.read_png(path)
    limit = SAFE_RADIUS_DP * factor
    cx, cy = img.w / 2.0, img.h / 2.0
    worst, where = 0.0, (0, 0)
    for x, y, *_rest in _opaque_pixels(img):
        distance = ((x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2) ** 0.5
        if distance > worst:
            worst, where = distance, (x, y)
    assert worst > 0, "%s 一个不透明像素都没有（图标是空的？）" % path.name
    assert worst <= limit + 0.5, (
        "%s 的内容越出安全圆：最远点 %.1f px @%r，上限 %.1f px（66dp 的一半）"
        % (path.name, worst, where, limit))


def test_foreground_keeps_the_corners_transparent():
    """四角透明：方块遮罩下不该出现「深色方角里又套一层方底」。"""
    img = icons.read_png(RES / "mipmap-mdpi" / launcher.FOREGROUND)
    for x, y in ((0, 0), (img.w - 1, 0), (0, img.h - 1), (img.w - 1, img.h - 1)):
        assert img.data[(y * img.w + x) * 4 + 3] == 0, "(%d,%d) 不透明" % (x, y)


def test_monochrome_layer_is_a_pure_alpha_silhouette():
    """单色层只留 alpha：RGB 必须全 0（系统染色器会把它整体换成一个色）。"""
    img = icons.read_png(RES / "mipmap-mdpi" / launcher.MONOCHROME)
    alphas = set()
    for x, y, r, g, b, a in _opaque_pixels(img):
        assert (r, g, b) == (0, 0, 0), "(%d,%d) 的 RGB 是 (%d,%d,%d)，不是纯剪影" % (x, y, r, g, b)
        alphas.add(a)
    assert len(alphas) > 1, "单色层的 alpha 只有一个值（不是从素材裁出来的剪影）"


def test_monochrome_matches_the_foreground_silhouette():
    """同一档的彩色层与单色层是**同一只鼠**：不透明像素集合几乎逐个相等。"""
    fg = icons.read_png(RES / "mipmap-mdpi" / launcher.FOREGROUND)
    mono = icons.read_png(RES / "mipmap-mdpi" / launcher.MONOCHROME)
    fg_mask = {(x, y) for x, y, *_ in _opaque_pixels(fg)}
    mono_mask = {(x, y) for x, y, *_ in _opaque_pixels(mono)}
    assert fg_mask, "前景层是空的"
    diff = len(fg_mask ^ mono_mask)
    assert diff <= max(4, len(fg_mask) // 200), (
        "单色层与前景层的剪影差 %d 个像素（应当只有抗锯齿的零头）" % diff)


def test_generator_is_pure_and_keeps_every_density_on_the_canvas():
    """纯函数：同输入两次渲染逐字节相同；五档边长都对，且最外沿都在安全圆里。

    这里直接调 `layer()`（不进 PNG 编码）：编码那条路由 `test_brand_assets` 负责，
    这条要证明的是**几何与纯度**，而 432² 的编码会把快车道白白拖慢几秒。
    """
    art = icons.Image(9, 9, bytearray(9 * 9 * 4))
    for y in range(1, 8):
        for x in range(1, 8):
            offset = (y * 9 + x) * 4
            art.data[offset:offset + 4] = bytes((200, 160, 40, 255))

    content = launcher.square(icons.crop(art, icons.content_bbox(art)))
    radius = launcher.max_radius(content)
    assert radius > 0, "合成图的不透明像素没量到"

    for suffix, factor in launcher.DENSITIES:
        canvas_px = int(round(launcher.CANVAS_DP * factor))
        first = launcher.layer(content, radius, canvas_px, mono=False)
        second = launcher.layer(content, radius, canvas_px, mono=False)
        assert (first.w, first.h) == (canvas_px, canvas_px), (
            "%s 档的画布不是 %d×%d" % (suffix, canvas_px, canvas_px))
        assert bytes(first.data) == bytes(second.data), "%s 档同一输入渲染了两次，像素不同" % suffix
        assert launcher.max_radius(first) <= launcher.safe_radius_px(canvas_px) + 0.5, (
            "%s 档的最外沿出了安全圆" % suffix)

        mono = launcher.layer(content, radius, canvas_px, mono=True)
        assert bytes(mono.data[3::4]) == bytes(first.data[3::4]), (
            "%s 档的单色层与彩色层不是同一个剪影" % suffix)
        assert set(mono.data[0::4]) == {0}, "%s 档的单色层 RGB 不是全 0" % suffix


# ---------------------------------------------------------------- 2. 三份 XML 与一个色值


def _adaptive(name: str) -> dict[str, str]:
    """读一份 adaptive-icon XML：返回 `{层名: drawable 引用}`。"""
    path = RES / "mipmap-anydpi-v26" / name
    assert path.is_file(), "缺自适应图标：%s" % path.relative_to(ROOT).as_posix()
    text = path.read_text(encoding="utf-8")
    assert "<adaptive-icon" in text, "%s 不是 adaptive-icon" % name
    layers = {}
    for layer in ("background", "foreground", "monochrome"):
        found = re.search(r"<%s\s+android:drawable=\"([^\"]+)\"" % layer, text)
        assert found, "%s 缺 <%s> 层（三层缺一不可：前景 / 背景 / 单色）" % (name, layer)
        layers[layer] = found.group(1)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", text), (
        "%s 里写死了颜色（背景只能引 @color/ic_launcher_background）" % name)
    return layers


@pytest.mark.parametrize("xml", ["ic_launcher.xml", "ic_launcher_round.xml"])
def test_adaptive_icon_has_three_layers_by_reference(xml):
    layers = _adaptive(xml)
    assert layers["background"] == "@color/ic_launcher_background", (
        "%s 的背景不是那个色值资源：%r" % (xml, layers["background"]))
    assert layers["foreground"] == "@mipmap/ic_launcher_foreground"
    assert layers["monochrome"] == "@mipmap/ic_launcher_monochrome"


def test_background_colour_is_defined_once_and_matches_the_pc_token():
    """一个色值来源：`colors.xml` 定义一次，且等于界面的 `hero-a`。"""
    text = COLORS.read_text(encoding="utf-8")
    values = re.findall(r'<color\s+name="ic_launcher_background">\s*#([0-9a-fA-F]{6})\s*</color>', text)
    assert len(values) == 1, "ic_launcher_background 定义了 %d 次（应当正好 1 次）" % len(values)

    referrers = [p for p in RES.rglob("*.xml")
                 if p != COLORS and "ic_launcher_background" in p.read_text(encoding="utf-8")]
    assert referrers, "没有一份 XML 引 ic_launcher_background（背景没接上）"
    for path in referrers:
        assert "@color/ic_launcher_background" in path.read_text(encoding="utf-8")

    assert values[0].lower() == _css_hero_a(), (
        "图标底色 #%s 与界面 hero-a #%s 不一致（PC 顶栏 / 关于页与手机图标要同一个色系）"
        % (values[0], _css_hero_a()))


def test_manifest_points_at_the_adaptive_icon():
    text = MANIFEST.read_text(encoding="utf-8")
    assert 'android:icon="@mipmap/ic_launcher"' in text, "清单的图标不是那只鼠（@mipmap/ic_launcher）"
    assert 'android:roundIcon="@mipmap/ic_launcher_round"' in text, "清单没配圆形遮罩那一份"
    assert "sym_def_app_icon" not in text, "清单还挂着系统占位图标（sym_def_app_icon）"
    assert 'android:label="@string/app_name"' in text, "应用名不是 strings 里那一个"


# ---------------------------------------------------------------- 3. 版本同源


def _gradle_code() -> str:
    """`build.gradle.kts` 去掉注释后的正文 —— 「第二份真值」只判代码，不判注释里举的例子。

    只剥「行首 `/*` 起的块注释」与 `//` 行尾注释：`include("**/*.py")` 里也有 `/*`，
    所以不能把整份文本丢给一个非贪婪的块注释正则。
    """
    out: list[str] = []
    in_block = False
    for line in GRADLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if in_block:
            if stripped.endswith("*/"):
                in_block = False
            continue
        if stripped.startswith("/*"):
            in_block = not stripped.endswith("*/")
            continue
        marker = line.find("//")
        out.append(line if marker < 0 else line[:marker])
    return "\n".join(out)


def test_gradle_reads_the_version_instead_of_writing_one():
    text = GRADLE.read_text(encoding="utf-8")
    assert "__version__" in text and "__init__.py" in text, (
        "gradle 里没有读 `juejinshu/__init__.py` 的 `__version__`（版本同源的那一跳断了）")
    assert "versionName = productVersion" in text, "versionName 不是从真值来的"
    assert "versionCode = productVersionCode" in text, "versionCode 不是从真值推的"

    code = _gradle_code()
    for pattern, label in (
        (r'versionName\s*=\s*"[^"]*"', "versionName 写了字面量"),
        (r"versionName\s*=\s*'[^']*'", "versionName 写了字面量"),
        (r"versionCode\s*=\s*\d", "versionCode 写了字面量"),
    ):
        found = re.search(pattern, code)
        assert not found, "gradle 的代码里出现了第二份版本真值：%r（%s）" % (
            found.group(0) if found else "", label)

    # 三段版本号（1.0.0 这种）在**代码**里也不许出现（注释里举例说明不算）。
    assert not re.search(r"\b%s\b" % re.escape(juejinshu.__version__), code), (
        "gradle 的代码里出现了产品版本字面量 %r（应只经 juejinshu/__init__.py）" % juejinshu.__version__)


def test_version_code_rule_is_documented_where_it_is_computed():
    """`major*10000 + minor*100 + patch` 这条式子得同时出现在代码与文档里。"""
    compact = "major * 10000 + minor * 100 + patch"
    gradle = GRADLE.read_text(encoding="utf-8")
    assert compact in gradle, "gradle 里没有把推导式写出来（下一届看不出 10000 是哪来的）"
    doc = DOC05.read_text(encoding="utf-8")
    assert "major*10000 + minor*100 + patch" in doc or compact in doc, (
        "docs/05 没写 versionCode 的推导规则（1.0.0 → 10000 没有出处）")


def test_the_current_version_follows_the_rule():
    """1.0.0 → 10000：真值与式子对得上（改真值忘了改文档时，这条会先红）。"""
    major, minor, patch = (int(part) for part in juejinshu.__version__.split("-")[0].split(".")[:3])
    assert (major * 10000 + minor * 100 + patch) == 10000, (
        "按 major*10000+minor*100+patch 算出来的 versionCode 不是 10000（%r）" % juejinshu.__version__)


def test_release_apk_if_present_reports_the_same_version():
    """本机有构建产物时用 `aapt` 反读：versionName / versionCode 与真值一致（没有产物就跳过）。"""
    apk = ANDROID / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"
    if not apk.is_file():
        pytest.skip("没有 release 产物（构建产物不进 git）")
    aapt = _aapt()
    if aapt is None:
        pytest.skip("找不到 aapt（ANDROID_HOME 没设、也没装 build-tools）")
    proc = subprocess.run([str(aapt), "dump", "badging", str(apk)],
                          capture_output=True, text=True, encoding="utf-8", check=False)
    assert proc.returncode == 0, "aapt dump badging 失败：%s" % (proc.stderr or "").strip()[:200]
    name = re.search(r"versionName='([^']*)'", proc.stdout)
    code = re.search(r"versionCode='(\d+)'", proc.stdout)
    assert name and name.group(1) == juejinshu.__version__, (
        "包里的 versionName 与真值不一致：%r" % (name.group(1) if name else None))
    major, minor, patch = (int(p) for p in juejinshu.__version__.split("-")[0].split(".")[:3])
    assert code and int(code.group(1)) == major * 10000 + minor * 100 + patch, (
        "包里的 versionCode 与推导式不一致：%r" % (code.group(1) if code else None))


# ---------------------------------------------------------------- 4. 签名材料不进仓库


def test_no_signing_material_is_tracked():
    """仓库跟踪清单里没有一个签名材料；`local.properties` 也没被跟踪。"""
    forbidden = (".jks", ".keystore", ".p12", ".pfx", ".pem", ".key")
    paths = _tracked_files()
    if paths is None:
        pytest.skip("不是 git 仓库（浅拷贝 / 导出目录）：跳过「跟踪文件」这一条")
    assert not [p for p in paths if p.lower().endswith(forbidden)], (
        "仓库里跟踪了签名材料：%r" % ([p for p in paths if p.lower().endswith(forbidden)],))
    assert "android/local.properties" not in paths, "local.properties（本机 SDK 路径）被跟踪了"


def test_no_signing_material_lies_inside_the_android_project():
    """`android/` 目录下（除构建产物）不许躺 keystore —— 那是「差点提交」的前一步。"""
    forbidden = (".jks", ".keystore", ".p12", ".pfx", ".pem", ".key")
    hits = []
    for path in ANDROID.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in forbidden:
            continue
        if _SKIP_DIRS & set(path.relative_to(ANDROID).parts):
            continue
        hits.append(path.relative_to(ROOT).as_posix())
    assert not hits, "android/ 下有签名材料：%r（keystore 只能放在仓库外）" % (hits,)


def test_gradle_reads_signing_material_from_the_environment_only():
    text = GRADLE.read_text(encoding="utf-8")
    assert "System.getenv(" in text, "gradle 没从环境变量取值（System.getenv 不在）"
    for name in ("JJS_KEYSTORE", "JJS_KEYSTORE_PASS", "JJS_KEY_ALIAS", "JJS_KEY_PASS"):
        assert 'env("%s")' % name in text, "gradle 没从环境变量读 %s" % name

    assert not re.search(r'storePassword\s*=\s*"', text), "gradle 里出现了 storePassword 字面量"
    assert not re.search(r'keyPassword\s*=\s*"', text), "gradle 里出现了 keyPassword 字面量"
    # 签名那一段不许写本机路径。只切这一段：`buildPythonExe` 那条兜底是既有的、另一件事。
    start = text.index("release 签名（票 16）")
    signing = text[start:text.index("android {", start)]
    assert not re.search(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]", signing), (
        "签名那段里写了盘符绝对路径（keystore 的位置只能来自环境变量）")
    assert "signingConfig = if (releaseSigningReady)" in text, (
        "材料不齐时没有跳过签名的分支（会拿 debug 证书冒充 release？）")
    assert "isDebuggable = false" in text, "release 没声明不可调试（aapt 会报 application-debuggable）"


def test_missing_material_means_no_signing_and_a_readable_hint():
    """四项缺一 → 不建 signingConfig；提示里要说清缺哪几项。"""
    text = GRADLE.read_text(encoding="utf-8")
    assert "val releaseSigningReady: Boolean = signingMissing.isEmpty()" in text, (
        "「四项齐了才算就绪」这条判定不在")
    for name in ("JJS_KEYSTORE", "JJS_KEYSTORE_PASS", "JJS_KEY_ALIAS", "JJS_KEY_PASS"):
        assert '"%s".takeIf' % name in text, "%s 没进「缺哪一项」的清单（提示会说不清缺什么）" % name
    assert "doFirst" in text and "logger.warn" in text, "assembleRelease 上没有那句可读提示"


# ---------------------------------------------------------------- 5. 文档口径


def test_docs_state_the_android_floor():
    """「1.0.0 支持 Android 12+」得写在文档里，不然装不上的人只能看到 MIUI 的假报错。"""
    for doc, where in ((DOC00, "docs/00"), (DOC05, "docs/05")):
        text = doc.read_text(encoding="utf-8")
        assert "Android 12" in text, "%s 没写系统下限 Android 12+" % where
        assert "minSdk 31" in text or "minSdk = 31" in text, "%s 没写 minSdk 31" % where


def test_docs02_describes_the_apk_adaptive_icon():
    text = DOC02.read_text(encoding="utf-8")
    for token in ("自适应", "前景", "背景", "单色", "66dp", "ic_launcher_background",
                  "make_launcher_icons.py"):
        assert token in text, "docs/02 的图标段少了：%s" % token


def test_docs05_documents_release_signing_and_version_code():
    text = DOC05.read_text(encoding="utf-8")
    for token in ("JJS_KEYSTORE", "JJS_KEYSTORE_PASS", "JJS_KEY_ALIAS", "JJS_KEY_PASS",
                  "apksigner", "assembleRelease", "versionCode"):
        assert token in text, "docs/05 §12.7 少了发布环节的这一条：%s" % token

# -*- coding: utf-8 -*-
"""发布不变量：两句靠人读注释守不住的纪律，做成会自己红的断言（票 05，`retro-2026-12-05`）。

两条都是**一句话就能写错**的发布不变量，而注释不会变红：

* **断言 A（调试口）**：签名包出门时**不许**挂 WebView 调试监听。壳里那句
  `WebView.setWebContentsDebuggingEnabled(...)` 旁边写着「只在 debug 壳里开」，
  实际却是常量 `true`，跨过 16 张票、靠出签名包时顺手发现才关掉（票 22 改成
  `BuildConfig.DEBUG` 门控）。注释保证了 16 张票，断言保证 0 张。
* **断言 B（包魔数）**：全仓只有一个包魔数真源（`juejinshu/data/filepack.py` 的
  `MAGIC = b"JJSPACK1"`，8 字节、160 B 头）。1.0.0 之前 PC 侧那套 12 字节假包头与真包头
  并存了一个发布周期：两边各写各的测试、各造各的包，直到第 12 张票才删干净。

本文件只有**静态**判据（毫秒级，进 `fast` 车道 —— `fast` 是 `-m "not ui and not slow"`，
所以这里不带 `ui`、不带 `slow`，也不起内核、不读资源库）：

1. `test_the_debug_port_is_gated_by_build_config`：`android/**` 里
   `setWebContentsDebuggingEnabled` 只有一个调用点，实参逐字是 `BuildConfig.DEBUG`。
   判据不是「这行在不在」，而是「它有没有被 `BuildConfig.DEBUG` 门控住」——
   写常量 `true` 红（签名包把调试口打开），写常量 `false` 也红（debug 壳的调试通道一起关掉，
   `tablet_lab --apk` / `tablet_journey --embedded` 的接管读数就没了）。
2. `test_the_release_build_type_stays_undeuggable`：构建配置那半边 —— release 不许
   `isDebuggable = true`，`buildFeatures.buildConfig` 必须开着（门控引用了 `BuildConfig`，
   AGP 8 的缺省是关，票 22 就是这么被绊了一下）。
3. `test_a_release_apk_has_no_webview_debugging_listener`：本机有 release 产物时**真验**——
   解 `classes*.dex`，找到 `WebView.setWebContentsDebuggingEnabled` 的调用点，实参必须是
   常量 `false`（或 `BuildConfig.DEBUG` 且包里的 `BuildConfig.DEBUG` 静态值是 `false`）。
   产物缺席**跳过并打印原因**（构建产物不进 git，换台机器就没有），不许红。
4. `test_the_pack_magic_has_exactly_one_source`：全仓的魔数字面量只有
   `filepack.py` 里那一个；出现第二处（常量也好、字符串字面量也好）就红并**点名两处**。
   引用同一个常量（`filepack.MAGIC`、`MAGIC.decode()`）不算 —— 那不是真源。

**它不是行为证明**，两层分工写在 `docs/12-发布检查单.md` 的 §2：

* 这里的第 1/2 条看的是**源码与构建脚本**，看的是「门控在不在」；门控在、但 `BuildConfig.DEBUG`
  被谁在别处翻成 true，这一层看不出来 —— 那一半由第 3 条（真产物）与出包时的签名环兜住。
* 第 3 条只在本机有产物时跑。**产物不在 = 验不了，不是验过了**：跳过会打印一行原因，
  谁要判「这一版到底干不干净」，就得把产物指出来（`JJS_RELEASE_APK`）或直接构建一次。
* 第 4 条查的是**代码**里的第二处，不是文档。文档描述格式、不决定格式（`docs/**` 与
  `README.md` 不在扫描范围），文档漂移由文档门与评审管。
"""
from __future__ import annotations

import ast
import os
import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Mapping, Sequence

import pytest

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]
ANDROID = ROOT / "android"
GRADLE = ANDROID / "app" / "build.gradle.kts"

#: 壳里那个调试口（`android/webkit/WebView` 的静态方法，`adr/0016` 决定 1 的第 4 条）
DEBUG_CALL = "setWebContentsDebuggingEnabled"
WEBVIEW_OWNER = "Landroid/webkit/WebView;"

#: 判据自己的那份魔数（从 `docs/adr/0017` 的格式表抄来的 8 个字节，**不从被测代码取**）
MAGIC_TEXT = "JJSPACK1"
#: 真源所在（`docs/adr/0017` §1.3「格式常量只在数据层定义一次」）
TRUTH = "juejinshu/data/filepack.py"

#: 扫源码时跳过的目录名：构建产物 / 运行期状态 / 字节码 / 别人的草稿区 / 文档
SKIP_DIRS = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__", "cache",
                       "build", ".gradle", ".scratch", "docs"})
#: 代码文件的后缀。`.md` 不在其中：文档不是格式的真源（见模块 docstring 最后一段）。
CODE_SUFFIXES = (".py", ".java", ".kt", ".kts", ".js", ".mjs", ".ps1", ".sh", ".cmd", ".bat")

#: 打包时从仓库拷进 APK 的**生成物**（`.gitignore` 挡着）：它们是真源的副本，
#: 扫进来只会把「一个真源」判成两个。
GENERATED_PREFIXES = ("android/app/src/main/python/", "android/app/src/main/assets/")

#: 产物缺席时打印的那两条路（一条缺省、一条显式）
APK_OUTPUT_DIR = ANDROID / "app" / "build" / "outputs" / "apk" / "release"

#: 已知的「不是真源」的字面量：**夹具与错误文案断言**。它们不决定格式，而且挪真值时自己会红
#: （断言里写的就是真格式名），所以不逼着改；但只许缩短 —— 数不到了这条检查也红，
#: 名单不许烂成永久豁免。
KNOWN_FIXTURES = {
    # 「魔数不对」那条用例断言错误文案里写着真格式名
    "analysis/tests/test_pack_file.py": 1,
    # 错误码用例表 + 版本号用例表的 12 B 头夹具（浏览器只送得上来文件头那条路）
    "analysis/tests/test_settings_data_pack.py": 2,
    # 提示条文案 + `head_b64` 夹具
    "analysis/tests/test_settings_ui.py": 2,
}


# --------------------------------------------------------------------------- 源码：调试口

def _skip(path: Path) -> bool:
    """按目录名与生成物前缀筛掉不该扫的路径（见 `SKIP_DIRS` / `GENERATED_PREFIXES`）。"""
    rel = path.relative_to(ROOT).as_posix()
    if rel.startswith(GENERATED_PREFIXES):
        return True
    return bool(set(path.relative_to(ROOT).parts[:-1]) & SKIP_DIRS)


def _sources(root: Path, suffixes: Sequence[str]) -> dict[str, str]:
    """`root` 下这些后缀的**全部**源码，键是相对仓库根的 posix 路径（读不了的用替换字符兜住）。"""
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in suffixes or _skip(path):
            continue
        rel = path.relative_to(ROOT).as_posix()
        try:
            # `utf-8-sig`：仓库里有几个文件带 BOM（`test_apk_boot.py` 就是），
            # 带着 BOM 喂 `ast.parse` 会 `SyntaxError: invalid non-printable character U+FEFF`
            out[rel] = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:                                  # pragma: no cover - 读不了就不判它
            continue
    return out


def _comment_line(text: str, offset: int) -> bool:
    """`offset` 那一行是不是**整行注释**（`*` / `//` / `/*` 开头）—— 注释里的引用不算调用点。"""
    start = text.rfind("\n", 0, offset) + 1
    head = text[start:offset].strip()
    return head.startswith(("*", "//", "/*", "#"))


def _call_arguments(text: str, needle: str) -> Iterator[tuple[int, str]]:
    """源码里每一次 `needle(` 的 `(行号, 实参原文)`；括号配平，跨行实参也能取全。

    注释行（`*` / `//` 起头）跳过：`MainActivity` 的类注释里就有这个方法名，
    把它算成调用点会让这条检查永远红 —— 一条天天红的检查最后一定被关掉（`docs/05` §4 同一条理由）。
    """
    for match in re.finditer(re.escape(needle) + r"\s*\(", text):
        if _comment_line(text, match.start()):
            continue
        index = match.end()
        depth = 1
        while index < len(text) and depth:
            if text[index] == "(":
                depth += 1
            elif text[index] == ")":
                depth -= 1
            index += 1
        if depth:                                        # 括号没配平：源码坏了，交给别人报
            continue
        yield text.count("\n", 0, match.start()) + 1, text[match.end():index - 1]


def test_the_debug_port_is_gated_by_build_config():
    """调试口只有一个调用点，实参逐字是 `BuildConfig.DEBUG`（票 22 的那个口子）。

    三种写错法各自红在不同的话上：
    * `true` —— 签名包也挂 `webview_devtools_remote_<pid>`，谁 adb 连得上谁就能接管界面；
    * `false` —— 调试口在 debug 壳里也没了，设备环（`tablet_lab --apk`）接管不上；
    * 别的表达式（`isDebug()`、`BuildConfig.DEBUG && x`）—— 判据不认：门控只留一种写法，
      换写法的人会先撞上这条，而不是等到出签名包那天。
    """
    sources = _sources(ANDROID, (".java", ".kt"))
    assert sources, "`android/**` 下没扫到 Java/Kotlin 源码（路径变了？壳搬走了？）"

    calls = [(rel, line, " ".join(argument.split()))
             for rel, text in sources.items()
             for line, argument in _call_arguments(text, DEBUG_CALL)]
    assert calls, (
        "`android/**` 里找不到 `%s(...)` 这个调用点。它有两个用处，删之前先想清楚：\n"
        "  ① 设备环（`tablet_lab --apk` / `tablet_journey --embedded` / `probe_device.py`）\n"
        "     靠它从 `localabstract:webview_devtools_remote_<pid>` 接管界面；\n"
        "  ② 这条判据本身就是「release 不许开、debug 照旧开」的落点。\n"
        "真要彻底去掉它，就连本条判据与 `docs/12-发布检查单.md` 那一条一起删掉，别留个空壳。"
        % DEBUG_CALL)
    assert len(calls) == 1, (
        "调试口只许有**一个**调用点，扫到 %d 个：%s\n"
        "多个开关 = 改一处漏一处：第二个调用点只要写死 `true`，签名包的调试口就开了。"
        % (len(calls), "、".join("%s:%d" % (rel, line) for rel, line, _ in calls)))

    rel, line, argument = calls[0]
    if argument == "true":
        raise AssertionError(
            "%s:%d 把调试口写死成 `true` 了 —— 这正是票 22 修的那个口子：签名包里\n"
            "`webview_devtools_remote_<pid>` 会挂上，`chrome://inspect` 与任何 adb 可达的人都能接管界面。\n"
            "改成 `%s(%s.DEBUG)`：release 里 `BuildConfig.DEBUG` 恒 false，debug 壳照旧。"
            % (rel, line, DEBUG_CALL, "BuildConfig"))
    if argument == "false":
        raise AssertionError(
            "%s:%d 把调试口写死成 `false` 了 —— 签名包是干净了，但 debug 壳的调试通道一起没了：\n"
            "设备环（`tablet_lab --apk` / `tablet_journey --embedded`）与 `probe_device.py` 都接管不上。\n"
            "debug 产物**仍允许**开调试口（`docs/12-发布检查单.md` §2.1），所以这里要的是门控，不是关死。"
            % (rel, line))
    assert argument == "BuildConfig.DEBUG", (
        "%s:%d 的实参是 `%s`，不是 `BuildConfig.DEBUG`。\n"
        "调试口只留一种写法：`%s(BuildConfig.DEBUG)`。\n"
        "换表达式（`isDebug()`、`FLAG && x`、读系统属性……）之前先想清楚 —— 判据不认它，\n"
        "而它要保证的是一条**发布**不变量：签名包出门时这个调用点必须得到 false。"
        % (rel, line, argument, DEBUG_CALL))


# --------------------------------------------------------------------------- 构建配置：release 不许可调试

def _block(text: str, header: str) -> str | None:
    """Kotlin DSL 里 `header {` 起的那对花括号内的原文（花括号配平）；没有就是 `None`。

    `signingConfigs` 里那句 `create("release") {` 不是行首，所以不会被当成 `release {` 块。
    """
    match = re.search(r"\n[ \t]*%s\s*\{" % re.escape(header), text)
    if match is None:
        return None
    index = match.end()
    depth = 1
    while index < len(text) and depth:
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
        index += 1
    return text[match.end():index - 1]


def test_the_release_build_type_stays_undeuggable():
    """构建配置那半边：release 不可调试，且 `BuildConfig` 真的会被生成。

    `android.UiAutomation` 与 WebView 的调试通道都认 `application-debuggable`；
    release 一旦可调试，`BuildConfig.DEBUG` 的取值与调试通道的可见性就成了两件事 ——
    门控还在，包却已经能被调试器挂上。顺带把 `buildConfig` 这个开关钉住：AGP 8 起它的缺省是
    **关**，关着的时候引用 `BuildConfig` 编译不过（票 22 踩过），而「编译不过」只会以
    "清理一下再试" 的形式被人记住。
    """
    text = GRADLE.read_text(encoding="utf-8")
    release = _block(text, "release")
    debug = _block(text, "debug")
    assert release is not None, "%s 里找不到 `release { ... }` 块（构建类型改名了？）" % GRADLE.name
    assert debug is not None, (
        "%s 里找不到 `debug { ... }` 块：debug 产物是设备环的落点（`docs/12` §2.1），"
        "删掉它等于把平板上那几条接管读数一起删掉" % GRADLE.name)

    for name, body in (("release", release), ("debug", debug)):
        assert not re.search(r"isDebuggable\s*=\s*true", body), (
            "%s 构建类型把 `isDebuggable` 设成 true 了：那一档产物挂得上调试器。\n"
            "release 必须不可调试（AGP 的缺省就是 false，`isDebuggable = false` 只是把它写明）；"
            "debug 档本来就由 `debuggable` 标出来，别手写这一行。" % name)

    assert re.search(r"isDebuggable\s*=\s*false", release), (
        "release 块里没有 `isDebuggable = false`：这条是「签名包不可调试」的显式声明，"
        "票 16 的发布口径写在它上面（`android/app/build.gradle.kts` 的 release 一段）")

    assert re.search(r"buildFeatures\s*\{[^}]*buildConfig\s*=\s*true", text, re.S), (
        "`buildFeatures { buildConfig = true }` 不在了：AGP 8 起 `BuildConfig` 的缺省是**不生成**，\n"
        "关着的时候 `MainActivity` 引用 `BuildConfig.DEBUG` 编译不过 —— 于是有人会把门控改回常量，\n"
        "这正是这条判据要防的那一步。开着它只为那一个字段，不引出任何版本字面量。")


# --------------------------------------------------------------------------- 产物：读 classes*.dex
#
# 判据要回答的是一个字节级问题：release 包里 `setWebContentsDebuggingEnabled` 的实参是什么。
# 这台机器上没有 `apktool` / `dexdump` 可以依赖（换台机器更没有），所以这里只读 **dex 的那几段**：
# 字符串表 / 类型表 / 方法表 / 类定义 / 指令流。不反编译、不做数据流分析 ——
# 只判「调用点前一条指令给实参寄存器装的是不是常量」。


class DexError(ValueError):
    """这份 dex 解析不下去（不是 dex / 指令流没走完 / 需要的段读不到）。"""


#: 所有指令的宽度（16 位码元数）。表按官方 format 分类，`0x00` 的三种**载荷**
#: （`packed-switch` / `sparse-switch` / `fill-array-data`）另算：它们的长度写在载荷头部。
_WIDE_TWO = frozenset({0x02, 0x05, 0x08, 0x13, 0x15, 0x16, 0x19, 0x1a, 0x1c, 0x1f, 0x20,
                       0x22, 0x23, 0x29, 0xfe, 0xff})
_WIDE_THREE = frozenset({0x03, 0x06, 0x09, 0x14, 0x17, 0x1b, 0x24, 0x25, 0x26, 0x2a, 0x2b,
                         0x2c, 0xfc, 0xfd})
_WIDE_FOUR = frozenset({0xfa, 0xfb})
_WIDE_FIVE = frozenset({0x18})


def _instruction_width(units: Sequence[int], at: int) -> int:
    """`at` 那条指令占几个 16 位码元。越界（截断的指令流）→ `DexError`。"""
    unit = units[at]
    op = unit & 0xFF
    if unit == 0x0100:                                   # packed-switch 载荷
        return 4 + units[at + 1] * 2
    if unit == 0x0200:                                   # sparse-switch 载荷
        return 2 + units[at + 1] * 4
    if unit == 0x0300:                                   # fill-array-data 载荷
        return 4 + (units[at + 1] * (units[at + 2] | (units[at + 3] << 16)) + 1) // 2
    if op in _WIDE_FIVE:
        return 5
    if op in _WIDE_FOUR:
        return 4
    if op in _WIDE_THREE or 0x6E <= op <= 0x72 or 0x74 <= op <= 0x78:
        return 3
    if (op in _WIDE_TWO or 0x2D <= op <= 0x3D or 0x44 <= op <= 0x6D
            or 0x90 <= op <= 0xAF or 0xD0 <= op <= 0xE2):
        return 2
    return 1                                             # 0x01…0x12 / 0x1D / 0x21 / 0x27 / 0x28 / 0x7B–0x8F …


def _argument_value(units: Sequence[int], at: int, register: int,
                    debug_field: int | None) -> tuple[str, int | None]:
    """`at` 那条指令给 `register` 装的是什么 → `("false"|"true"|"number"|"buildconfig"|"unknown", 值)`。

    `"unknown"` 是**判不了**，不是「通过」：实参由别的路径算出来（方法调用、字段读取、
    另一个寄存器）时，静态读不出它到底是 true 还是 false。
    """
    unit = units[at]
    op = unit & 0xFF
    value: int | None = None
    if op == 0x12:                                       # const/4
        if (unit >> 8) & 0xF != register:
            return "unknown", None
        literal = (unit >> 12) & 0xF
        value = literal - 0x10 if literal >= 0x8 else literal
    elif op == 0x13:                                     # const/16
        if (unit >> 8) & 0xFF != register:
            return "unknown", None
        raw = units[at + 1]
        value = raw - 0x10000 if raw >= 0x8000 else raw
    elif op == 0x14:                                     # const
        if (unit >> 8) & 0xFF != register:
            return "unknown", None
        raw = units[at + 1] | (units[at + 2] << 16)
        value = raw - 0x100000000 if raw >= 0x80000000 else raw
    elif op == 0x15:                                     # const/high16
        if (unit >> 8) & 0xFF != register:
            return "unknown", None
        raw = units[at + 1]
        value = ((raw - 0x10000 if raw >= 0x8000 else raw) << 16)
    elif op == 0x61:                                     # sget-boolean
        if (unit >> 8) & 0xFF != register:
            return "unknown", None
        if debug_field is not None and units[at + 1] == debug_field:
            return "buildconfig", None
        return "unknown", None
    else:
        return "unknown", None

    if value == 0:
        return "false", 0
    if value == 1:
        return "true", 1
    return "number", value


@dataclass(frozen=True)
class DebugCall:
    """产物里的一次 `WebView.setWebContentsDebuggingEnabled(...)` 调用点。"""

    klass: str
    method: str
    unit: int                     # 指令在 `code_item` 里的码元下标（红了要能指出位置）
    argument: str                 # "false" / "true" / "number" / "buildconfig" / "unknown"
    value: int | None


class Dex:
    """够用的 dex 只读视图：字符串 / 类型 / 方法 / 类定义 / 指令流。

    只为一件事存在：找出「谁调了 `setWebContentsDebuggingEnabled`、实参是什么」。
    每个方法的指令流必须**走到最后一个码元**，否则 `DexError` —— 那是本文件的宽度表
    与这份 dex 对不上，等于「判不了」；把它当通过，这条判据就成了绿灯装饰。
    """

    def __init__(self, blob: bytes) -> None:
        if len(blob) < 0x70 or not blob.startswith(b"dex\n"):
            raise DexError("不是 dex（文件头不是 `dex\\n`）")
        self.blob = blob
        (self._string_ids_size, self._string_ids_off, _type_ids_size, self._type_ids_off,
         self._proto_ids_size, self._proto_ids_off, self._field_ids_size, self._field_ids_off,
         self._method_ids_size, self._method_ids_off, self._class_defs_size,
         self._class_defs_off, _data_size, _data_off) = struct.unpack_from("<14I", blob, 0x38)
        self._strings: dict[int, str] = {}
        self._debug_field: int | None = self._find_debug_field()

    # -- 基础读 ------------------------------------------------------
    def _u16(self, offset: int) -> int:
        return struct.unpack_from("<H", self.blob, offset)[0]

    def _u32(self, offset: int) -> int:
        return struct.unpack_from("<I", self.blob, offset)[0]

    def _uleb(self, offset: int) -> tuple[int, int]:
        result = shift = 0
        while True:
            byte = self.blob[offset]
            offset += 1
            result |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return result, offset
            shift += 7

    def string(self, index: int) -> str:
        if index not in self._strings:
            cursor = self._u32(self._string_ids_off + 4 * index)
            _size, cursor = self._uleb(cursor)            # utf16 长度，不校验
            end = self.blob.index(b"\x00", cursor)
            self._strings[index] = self.blob[cursor:end].decode("utf-8", "replace")
        return self._strings[index]

    def type_desc(self, index: int) -> str:
        return self.string(self._u32(self._type_ids_off + 4 * index))

    def method_ref(self, index: int) -> tuple[str, str, str]:
        """`method_id` → `(类描述符, 方法名, 返回类型描述符)`。"""
        class_idx, proto_idx, name_idx = struct.unpack_from(
            "<HHI", self.blob, self._method_ids_off + 8 * index)
        return (self.type_desc(class_idx), self.string(name_idx),
                self.type_desc(self._u32(self._proto_ids_off + 12 * proto_idx + 4)))

    def _field_ref(self, index: int) -> tuple[str, str, str]:
        class_idx, type_idx, name_idx = struct.unpack_from(
            "<HHI", self.blob, self._field_ids_off + 8 * index)
        return self.type_desc(class_idx), self.string(name_idx), self.type_desc(type_idx)

    # -- BuildConfig：这个包到底是哪一档构建 ---------------------------------
    def build_config(self) -> dict[str, object] | None:
        """`…/BuildConfig` 的静态字段初值（`DEBUG` / `BUILD_TYPE`）；包里有多个取第一个。

        这几个值是 **d8 写进 `static_values` 的常量**，不是运行时算的：`DEBUG` 是 boolean、
        `BUILD_TYPE` 是字符串。读得到它们，才能把「实参是 `BuildConfig.DEBUG`」这条路
        判完（门控在，且这一档的 `DEBUG` 是 false）。
        """
        for index in range(self._class_defs_size):
            base = self._class_defs_off + 32 * index
            desc_idx = self._u32(base)
            class_data_off = self._u32(base + 24)
            static_values_off = self._u32(base + 28)
            if not self.type_desc(desc_idx).endswith("/BuildConfig;"):
                continue
            names = self._static_field_names(class_data_off)
            values = self._static_values(static_values_off)
            pairs = dict(zip(names, values))
            return {name: pairs.get(name) for name in ("DEBUG", "BUILD_TYPE")}
        return None

    def _static_field_names(self, class_data_off: int) -> list[str]:
        """静态字段名（按 `field_idx` 升序 —— 与 `static_values` 的下标一一对应）。"""
        if not class_data_off:
            return []
        cursor = class_data_off
        static_count, cursor = self._uleb(cursor)
        instance_count, cursor = self._uleb(cursor)
        _direct, cursor = self._uleb(cursor)
        _virtual, cursor = self._uleb(cursor)
        names: list[str] = []
        field_index = 0
        # 只读静态那一段：`class_data_item` 里静态字段排在实例字段前面，
        # 且**两张表各自的 `field_idx_diff` 都从 0 起算**（不是一条连续的游标）。
        for _ in range(static_count):
            diff, cursor = self._uleb(cursor)
            _flags, cursor = self._uleb(cursor)
            field_index += diff
            names.append(self._field_ref(field_index)[1])
        del instance_count                       # 读到这里已经够了，剩下的不解析
        return names

    def _static_values(self, offset: int) -> list[object]:
        """`encoded_array` → Python 值（本文件只用得到 boolean / 整数 / 字符串）。"""
        if not offset:
            return []
        size, cursor = self._uleb(offset)
        values: list[object] = []
        for _ in range(size):
            head = self.blob[cursor]
            cursor += 1
            arg = (head >> 5) & 0x7
            kind = head & 0x1F
            if kind == 0x1F:                              # VALUE_BOOLEAN：值就在 arg 里
                values.append(bool(arg))
                continue
            if kind == 0x1E:                              # VALUE_NULL：没有 payload
                values.append(None)
                continue
            raw = int.from_bytes(self.blob[cursor:cursor + arg + 1], "little")
            cursor += arg + 1
            if kind == 0x17:                              # VALUE_STRING
                values.append(self.string(raw))
            else:                                         # VALUE_INT / SHORT / BYTE / LONG …
                values.append(raw)
        return values

    def _find_debug_field(self) -> int | None:
        """`BuildConfig.DEBUG` 的 field_id 下标（判 `sget-boolean` 读的是不是它）。"""
        for index in range(self._field_ids_size):
            owner, name, _type = self._field_ref(index)
            if name == "DEBUG" and owner.endswith("/BuildConfig;"):
                return index
        return None

    # -- 指令流：调用点与实参 ------------------------------------------
    def has_method(self, owner: str, name: str) -> bool:
        return any(self.method_ref(index)[:2] == (owner, name)
                   for index in range(self._method_ids_size))

    def method_calls(self, owner: str, name: str) -> list[DebugCall]:
        """所有对 `owner->name` 的 `invoke-static`，带实参的性质（常量 false/true/读变量）。"""
        targets = {index for index in range(self._method_ids_size)
                   if self.method_ref(index)[:2] == (owner, name)}
        calls: list[DebugCall] = []
        if not targets:
            return calls
        for index in range(self._class_defs_size):
            base = self._class_defs_off + 32 * index
            klass = self.type_desc(self._u32(base))
            class_data_off = self._u32(base + 24)
            for method, code_off in self._methods(class_data_off):
                if not code_off:
                    continue
                self._scan_code(code_off, klass, method, targets, calls)
        return calls

    def _methods(self, class_data_off: int) -> Iterator[tuple[str, int]]:
        """`(方法名, code_off)`。直接方法与虚方法**两张表各自从 0 起算** `method_idx_diff`。"""
        if not class_data_off:
            return
        cursor = class_data_off
        static_count, cursor = self._uleb(cursor)
        instance_count, cursor = self._uleb(cursor)
        direct_count, cursor = self._uleb(cursor)
        virtual_count, cursor = self._uleb(cursor)
        for _ in range(static_count + instance_count):     # 跳过字段表
            _diff, cursor = self._uleb(cursor)
            _flags, cursor = self._uleb(cursor)
        for count in (direct_count, virtual_count):
            method_index = 0
            for _ in range(count):
                diff, cursor = self._uleb(cursor)
                _flags, cursor = self._uleb(cursor)
                code_off, cursor = self._uleb(cursor)
                method_index += diff
                yield self.method_ref(method_index)[1], code_off

    def _scan_code(self, code_off: int, klass: str, method: str,
                   targets: set[int], calls: list[DebugCall]) -> None:
        _registers, _ins, _outs, _tries, _debug_info, size = struct.unpack_from(
            "<HHHHII", self.blob, code_off)
        start = code_off + 16
        units = list(struct.unpack_from("<%dH" % size, self.blob, start))
        index = 0
        previous: int | None = None
        while index < size:
            unit = units[index]
            op = unit & 0xFF
            if op in (0x71, 0x77) and units[index + 1] in targets:
                # 35c 的第一个实参寄存器在第三个码元的低半字节；3rc 是起始寄存器
                register = units[index + 2] & 0xF if op == 0x71 else units[index + 2]
                argument, value = ("unknown", None) if previous is None else _argument_value(
                    units, previous, register, self._debug_field)
                calls.append(DebugCall(klass, method, index, argument, value))
            width = _instruction_width(units, index)
            previous = index
            index += width
        if index != size:
            raise DexError("%s.%s 的指令流走了 %d 个码元，声明有 %d 个：宽度表对不上这份 dex"
                           % (klass, method, index, size))


def _release_apk() -> Path | None:
    """本机的 release 产物：`JJS_RELEASE_APK`（文件或目录）→ 构建输出目录里的第一个 `.apk`。"""
    explicit = os.environ.get("JJS_RELEASE_APK", "").strip()
    if explicit:
        path = Path(explicit)
        if path.is_dir():
            found = sorted(path.rglob("app-release*.apk"))
            return found[0] if found else None
        return path if path.is_file() else None
    found = sorted(APK_OUTPUT_DIR.glob("app-release*.apk"))
    return found[0] if found else None


def _classes_dex(apk: Path) -> dict[str, bytes]:
    """APK 里的 `classes*.dex`（多 dex 也要全扫：`MainActivity` 可能在第二份里）。"""
    with zipfile.ZipFile(apk) as archive:
        names = sorted(name for name in archive.namelist()
                       if re.fullmatch(r"classes\d*\.dex", name))
        assert names, "%s 里没有 classes*.dex（不是 APK？）" % apk.name
        return {name: archive.read(name) for name in names}


def test_a_release_apk_has_no_webview_debugging_listener():
    """release 产物里 `setWebContentsDebuggingEnabled` 的实参是常量 `false`（有产物时真验）。

    这是断言 A 的**产物那半边**：源码与构建脚本可以各自都对，出包那一刻仍可能被人改掉
    （票 22 之前就是这么过的 16 张票 —— 注释写着「只在 debug 壳」，值是 `true`）。
    产物缺席**跳过并打印原因**：构建产物不进 git，换台机器就没有；这一条缺席时，
    上一条（源码门控）与构建配置那一条仍然生效。

    判据只认三种实参，别的都算**判不了**并当场红：常量 `false`（关着）、
    `BuildConfig.DEBUG` 且包里的静态值是 `false`（门控生效）。常量 `true` 是那个事故本身。
    """
    apk = _release_apk()
    if apk is None:
        pytest.skip(
            "没有 release 产物 —— 断言 A 的产物那半边**没跑**（不制造假红，也不假装验过）。\n"
            "  缺省位置：%s\n"
            "  产物在别处（比如发布证据目录）时：$env:JJS_RELEASE_APK = <那个 .apk 或它的目录>\n"
            "  或者就地构建一次：cd android && ./gradlew assembleRelease"
            % APK_OUTPUT_DIR)
    assert apk.is_file(), "`JJS_RELEASE_APK` 指向的不是文件：%s" % apk

    problems: list[str] = []
    scanned = 0
    for name, blob in _classes_dex(apk).items():
        dex = Dex(blob)
        scanned += 1
        config = dex.build_config()
        if not dex.has_method(WEBVIEW_OWNER, DEBUG_CALL):
            problems.append(
                "%s 里连 `WebView.%s(Z)V` 的方法引用都没有：这份产物不是这份源码的构建"
                "（或者壳换了实现）—— 判不了，别当通过" % (name, DEBUG_CALL))
            continue
        calls = dex.method_calls(WEBVIEW_OWNER, DEBUG_CALL)
        for call in calls:
            if call.argument == "false":
                continue
            if call.argument == "buildconfig" and config and config.get("DEBUG") is False:
                continue
            problems.append(
                "%s：%s.%s 的第 %d 条码元把实参设成 %s（%s）"
                % (name, call.klass, call.method, call.unit,
                   {"true": "常量 true —— 签名包也挂调试口", "number": "常量 %r" % call.value,
                    "buildconfig": "BuildConfig.DEBUG，但这份 dex 的 BUILD_TYPE=%r / DEBUG=%r"
                                   % (config.get("BUILD_TYPE") if config else None,
                                      config.get("DEBUG") if config else None),
                    "unknown": "读不出来的变量 —— 静态判不了"}[call.argument], call.argument))

    assert scanned, "APK 里一个 dex 都没读到"
    assert not problems, (
        "release 产物里 `WebView.%s` 的实参不是「关」：\n  %s\n"
        "产物：%s（%d 个 dex；判据见 %s 的注释）\n"
        "修法：把壳里的调用点改回 `%s(BuildConfig.DEBUG)`，重新出包 —— 别在包里改，"
        "那只是把下一次发布前的发现推后一轮。"
        % (DEBUG_CALL, "\n  ".join(problems), apk, scanned,
           Path(__file__).name, DEBUG_CALL))


# --------------------------------------------------------------------------- 包魔数：只有一个真源

@dataclass(frozen=True)
class MagicHit:
    """源码里的一处魔数字面量。`kind == "definition"` 表示它被绑给了一个名字。"""

    path: str
    line: int
    text: str
    kind: str


def _blank_comments(text: str) -> str:
    """把注释换成等长空白（保留换行），行号因此不变。

    为什么不用「删掉注释」：删了之后行号整体前移，红了指的就不是那一行了。
    """
    pattern = re.compile(r"/\*.*?\*/|//[^\n]*|#[^\n]*", re.S)
    return pattern.sub(lambda match: "".join("\n" if char == "\n" else " " for char in match.group(0)),
                       text)


def _docstring_nodes(tree: ast.Module) -> set[int]:
    """模块 / 类 / 函数顶部那段字符串（`ast.Expr(Constant(str))`）的节点 id。"""
    return {id(node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)}


def _assigned_nodes(tree: ast.Module) -> set[int]:
    """赋值语句右值那一侧的节点 id（`MAGIC = b"…"` 的 `b"…"`）。"""
    assigned: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            assigned.add(id(node.value))
    return assigned


def magic_hits(sources: Mapping[str, str], magic: str = MAGIC_TEXT) -> list[MagicHit]:
    """源码树 → 魔数的**每一处**字面量（注释与 docstring 不算，`filepack.MAGIC` 这种引用不算）。

    `.py` 走 AST（注释天然不在里面、docstring 显式剔掉）；别的语言按「去掉注释后还剩
    `"<魔数>"` 」判 —— 那些文件里没有更好的语法树可用，但格式常量本来也只会在 Python 里定义。
    """
    hits: list[MagicHit] = []
    for path, text in sorted(sources.items()):
        if path.endswith(".py"):
            tree = ast.parse(text)
            skip = _docstring_nodes(tree)
            assigned = _assigned_nodes(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or id(node) in skip:
                    continue
                value = node.value
                literal = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
                if literal != magic:
                    continue
                hits.append(MagicHit(path, node.lineno, _line_of(text, node.lineno),
                                     "definition" if id(node) in assigned else "literal"))
            continue
        blanked = _blank_comments(text)
        for match in re.finditer(r"b?[\"']%s[\"']" % re.escape(magic), blanked):
            line = blanked.count("\n", 0, match.start()) + 1
            hits.append(MagicHit(path, line, _line_of(text, line), "literal"))
    return hits


def _line_of(text: str, line: int) -> str:
    lines = text.splitlines()
    body = lines[line - 1].strip() if 0 < line <= len(lines) else ""
    return body[:120] + ("…" if len(body) > 120 else "")


def _code_sources() -> dict[str, str]:
    """全仓的代码文件（`docs/**`、生成物与本文件不在其中，见模块 docstring）。

    为什么把自己也排除：本文件带着一份**从 `docs/adr/0017` 抄来的**魔数（`MAGIC_TEXT`），
    那是判据的独立真值 —— 拿被测代码里的值去搜被测代码是自证（`tdd` 的 tautological），
    搜不出来的坏处比多一处字面量大得多。它不算第二真源，判据也不审自己。
    """
    sources = _sources(ROOT, CODE_SUFFIXES)
    sources.pop(Path(__file__).resolve().relative_to(ROOT).as_posix(), None)
    return sources


def test_the_pack_magic_has_exactly_one_source():
    """全仓只有一个包魔数真源；第二处（常量或字面量）就红，并点名**两处**位置。

    为什么这条值得一条断言：1.0.0 之前 PC 侧那套 12 字节假包头与真包头并存过一个发布周期，
    两边各写各的测试、各造各的包，直到第 12 张票才删干净。魔数一旦有第二处，
    「读的包」与「造的包」就可以是两种格式，而两边各自的测试都是绿的。

    口径：
    * **真源**只许是 `juejinshu/data/filepack.py` 里那个绑给名字的常量；
    * 引用同一个常量（`filepack.MAGIC`、`MAGIC.decode()`、`import`）不算 —— 那不是真源；
    * `analysis/tests/` 里的**夹具与文案断言**（`KNOWN_FIXTURES`）是已知的例外，
      它们挪真值时自己会红；名单只许缩短，数不到了这条也红。
    """
    hits = magic_hits(_code_sources())
    definitions = [hit for hit in hits if hit.kind == "definition"]
    assert definitions, (
        "全仓找不到把 `%s` 绑给名字的常量（`MAGIC = b\"%s\"`）：真源跑了？\n"
        "真源在 `%s`（`docs/adr/0017` §1.3：格式常量只在数据层定义一次）。" % (MAGIC_TEXT, MAGIC_TEXT, TRUTH))
    assert len(definitions) == 1, (
        "包魔数被绑给了 %d 个名字 —— 只许一个真源（%s）：\n  %s\n"
        "第二处就是「读的包」与「造的包」可以不同的起点。引用请用 `filepack.MAGIC`。"
        % (len(definitions), TRUTH,
           "\n  ".join("%s:%d %s" % (hit.path, hit.line, hit.text) for hit in definitions)))

    truth = definitions[0]
    assert truth.path == TRUTH, (
        "魔数真源在 `%s`，不在 `%s`（`docs/adr/0017` §1.3：常量只在数据层那一处）"
        % (truth.path, TRUTH))

    strays = [hit for hit in hits if hit.kind != "definition"]
    unexpected = [hit for hit in strays if hit.path not in KNOWN_FIXTURES]
    assert not unexpected, (
        "包魔数（`%s`）有两个真源了：\n"
        "  第一处（真源）：`%s:%d`\n"
        "  第二处：`%s:%d` —— `%s`\n"
        "%s"
        "要读写魔数请 `from juejinshu.data import filepack` 用 `filepack.MAGIC`；\n"
        "要造夹具就从一个地方来（`filepack.MAGIC.decode()` / `struct.pack` 拼），别把 8 个字节抄第二遍。"
        % (MAGIC_TEXT, truth.path, truth.line, unexpected[0].path, unexpected[0].line,
           unexpected[0].text,
           "".join("  另外还有：`%s:%d`\n" % (hit.path, hit.line) for hit in unexpected[1:])))

    counts = {path: 0 for path in KNOWN_FIXTURES}
    for hit in strays:
        counts[hit.path] = counts.get(hit.path, 0) + 1
    shrunk = ["`%s` 应 %d 处、实得 %d 处" % (path, expected, counts.get(path, 0))
              for path, expected in KNOWN_FIXTURES.items() if counts.get(path, 0) < expected]
    assert not shrunk, (
        "`KNOWN_FIXTURES` 里有条目已经数不到了（%s）：\n"
        "夹具改用 `filepack.MAGIC` 了？（好事）—— 那就把这条豁免从 `KNOWN_FIXTURES` 里删掉。\n"
        "名单只许缩短：留着就是一份永久豁免，下一个人抄它的时候没人会多看一眼。" % "；".join(shrunk))


def test_the_magic_scan_catches_a_second_source():
    """牙齿：换个真的第二处，扫描必须报出来 —— 而且是**两处**都报。

    这条不碰仓库（`magic_hits()` 是纯函数，喂它两份源码就行）：判据的牙齿不该靠
    「现场改坏一次产品文件」来维持，那件事是一次性的反证（票里的证据），不是每次提交都做。
    """
    sources = {
        "juejinshu/data/filepack.py": "MAGIC = b\"%s\"\n" % MAGIC_TEXT,
        "tools/pack_build.py": "ALSO = b\"%s\"\n" % MAGIC_TEXT,
    }
    hits = magic_hits(sources)
    assert [(hit.path, hit.kind) for hit in hits] == [
        ("juejinshu/data/filepack.py", "definition"),
        ("tools/pack_build.py", "definition"),
    ], "第二处常量没被判成真源：%r" % (hits,)

    # 注释 / docstring / 引用同一个常量 —— 都不算（否则这条检查会天天红，然后被关掉）
    quiet = magic_hits({
        "juejinshu/data/filepack.py": "MAGIC = b\"%s\"\n" % MAGIC_TEXT,
        "juejinshu/kernel/providers/settings.py": (
            "\"\"\"格式名从 filepack 来（%s）。\"\"\"\n"
            "FMT = filepack.MAGIC.decode()\n"
            "# 以前这里自己写过 MAGIC = b\"%s\"\n" % (MAGIC_TEXT, MAGIC_TEXT)),
    })
    assert [(hit.path, hit.kind) for hit in quiet] == [
        ("juejinshu/data/filepack.py", "definition"),
    ], "引用/注释被误判成第二处：%r" % (quiet,)

    # 非 Python 文件里的字面量也算（壳或脚本自己拼包时最容易漏掉这一处）
    java = magic_hits({"android/app/src/main/java/com/juejinshu/shell/Packs.java":
                       'static final byte[] MAGIC = "%s".getBytes();  // 包里这么写就红了\n'
                       % MAGIC_TEXT})
    assert [(hit.path, hit.kind) for hit in java] == [
        ("android/app/src/main/java/com/juejinshu/shell/Packs.java", "literal"),
    ], "非 Python 的字面量漏了：%r" % (java,)


def test_the_dex_reader_tells_constants_apart():
    """牙齿：产物解析那半边的判据 —— `const/4 vX,#1` 是 true、`#0` 是 false、读变量是「判不了」。

    这三条是断言 A 产物那半边的全部判断力所在：真的 APK 只能证一次「现在是 false」，
    而「写死 true 会不会被抓到」只能靠这一条。
    """
    # `const/4 v4, #1` + `invoke-static {v4}, …`（码元 2 的实参寄存器 = 低半字节 4）
    assert _argument_value([0x1412, 0x1071, 0x0000, 0x0004], 0, 4, None) == ("true", 1)
    assert _argument_value([0x0412, 0x1071, 0x0000, 0x0004], 0, 4, None) == ("false", 0)
    assert _argument_value([0x0000, 0x1071, 0x0000, 0x0004], 0, 4, None)[0] == "unknown"
    # 实参寄存器不是那条 const 写的 → 判不了（别把 `const/4 v0,#1` 当成 `v4` 的值）
    assert _argument_value([0x1412, 0x1071, 0x0000, 0x0004], 0, 5, None)[0] == "unknown"
    # `sget-boolean v4, BuildConfig->DEBUG` → 门控；别的静态字段 → 判不了
    assert _argument_value([0x0461, 0x0300], 0, 4, 0x0300)[0] == "buildconfig"
    assert _argument_value([0x0461, 0x0301], 0, 4, 0x0300)[0] == "unknown"

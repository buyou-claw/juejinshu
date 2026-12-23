# -*- coding: utf-8 -*-
"""票 12 · 数据段与分钟数据包导入（判据 2/3/4/5/6）。

数据段只回答三个问题（`docs/02` §6 数据段）：

- 资源库在哪、多大（`data.resource_path` + 字节数换算成 GB）；
- 分钟数据包到了哪一态（**未导入 / 已校验 / 版本不符**）；
- 存档目录在哪。

**格式真值只有一个**：`juejinshu/data/filepack.py`（`adr/0017`）。票 12 之前这里另造过一套
12 字节伪头、并且「读前 12 字节就算通过」（于是真包 160 B 永远判「不认识的数据包格式」）——
那条路连同常量一起删了。现在 PC 的导入口与设备读包**同一份夹具包、同一个读取器**：
本文件末尾那条真值用例（`test_one_fixture_pack_...`）就是原来「各造各包」两条用例的合并。

判据：

1. 导入 = 文件头 → 证券索引 → 整文件摘要（`settings.inspect_pack`），坏包按 `filepack`
   的五个错误码拒，**不写标记、不返回半截数据**；
2. 空间与版本在**动手之前**预检：空间不足报差额（`PACK_NO_SPACE`）；
3. 标记写在运行期数据根（`paths.data_root()`），**只记路径，不复制整包**；
4. 三态的文案由快照字段拼出来（`settings.minute_pack == minute_pack_view.text`）；
5. 同一份夹具包：PC 的导入路径与设备读取路径给出**相同的 bars**。
"""
from __future__ import annotations

import base64
import collections
import json
import os
import shutil
import struct
import sys
from pathlib import Path

import pytest

from juejinshu.core import paths
from juejinshu.core.errors import KernelError
from juejinshu.data import filepack
from juejinshu.data.resource import ResourceLibrary
from juejinshu.domain import periods
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import settings as provider
from tools import pack_build

from test_pack_file import DAILY, MINUTE, FakeLib as PackFixtureLib

pytestmark = pytest.mark.kernel


# ---------------------------------------------------------------- 夹具：一份真包
@pytest.fixture(scope="module")
def truth_pack(tmp_path_factory) -> Path:
    """**一份**夹具包（`tools.pack_build` 打的真 `.jjspack`，不是手搓的头）。

    模块级：导入口、四类坏包、三态、真值用例共用它 —— 各造各包是票 12 要消灭的毛病。
    形状见 `test_pack_file` 的 `DAILY` / `MINUTE`：三只票，其中 `sh600004` 只有日线。
    """
    out = tmp_path_factory.mktemp("truth-pack") / "truth.jjspack"
    fake = PackFixtureLib()                       # 默认就是 DAILY / MINUTE 那份合成库
    pack_build.build_pack(fake, fake.codes(), out, chunk_size=2)
    return out


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("JJS_DATA_ROOT", raising=False)
    monkeypatch.delenv("JJS_PACK", raising=False)
    base = tmp_path / "root"
    base.mkdir(parents=True, exist_ok=True)
    return base


@pytest.fixture()
def lib(root):
    path = root / "resource_lib"
    path.mkdir()
    (path / "coverage.db").write_bytes(b"\0" * 4096)
    (path / "stocks.json").write_text("[]", encoding="utf-8")
    return path


def make_ctx(root: Path, lib_path: Path | None = None) -> api.KernelContext:
    return api.KernelContext(root=root,
                             resource_lib=ResourceLibrary(lib_path) if lib_path else None)


def marker_file(root: Path) -> Path:
    """导入记录的位置：`paths.data_root()`（`JJS_ROOT` 已由夹具指到 `root`）。"""
    return paths.data_root() / provider.PACK_MARKER


def marker(root: Path) -> dict:
    path = marker_file(root)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _bad_pack(kind: str, source: Path, out: Path) -> Path:
    """按票面的四类坏法改一处字节，写到 `out`。"""
    raw = bytearray(source.read_bytes())
    if kind == "magic":                                   # 错 magic（拷了别的文件）
        raw[0:8] = b"BADMAGIC"
    elif kind == "version":                               # 错版本（比本实现新）
        struct.pack_into(">I", raw, 8, filepack.FORMAT_VERSION + 1)
    elif kind == "truncated":                             # 截断（比头里声明的短）
        del raw[len(raw) - 32:]
    elif kind == "checksum":                              # 字节被改（块 CRC 覆盖的字节）
        entry = {row.code: row for row in filepack.read_index(source)}["sh600000"]
        at = entry.minute_offset + entry.minute_length - 1
        raw[at] ^= 0xFF
    else:                                                 # pragma: no cover - 拼错 kind
        raise AssertionError(f"没有这种坏法：{kind}")
    out.write_bytes(bytes(raw))
    return out


# ---------------------------------------------------------------- 三个数
def test_data_section_shows_path_size_and_records_dir(root, lib):
    free = root / "resource_lib" / "minute" / "5m"
    free.mkdir(parents=True)
    (free / "600000.bin").write_bytes(b"\0" * 2048)
    expected = sum(p.stat().st_size for p in lib.rglob("*") if p.is_file())

    snap = api.snapshot(make_ctx(root, lib))
    settings = snap["settings"]
    assert settings["resource_path"] == snap["data"]["resource_path"] == str(lib)
    assert settings["resource_bytes"] == expected
    assert settings["resource_size"] == "%.1f KB" % (expected / 1024)
    assert settings["records_dir"] == str(root / "records")
    assert settings["minute_pack"] == "未导入"
    assert settings["minute_pack_view"]["state"] == "none"


def test_data_section_without_resource_lib_shows_dashes_not_crash(root, monkeypatch):
    # `YF_RESOURCE_LIB` 是解析顺序第一跳（AGENTS T2 / `data/resource.py`），会盖掉
    # `make_ctx(root)` 不传库的意图：本机有真库时先摘掉，否则这条「没有资源库」的用例
    # 会拿到真库而假红。
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    snap = api.snapshot(make_ctx(root))
    assert snap["data"]["ready"] is False
    assert snap["settings"]["resource_path"] is None
    assert snap["settings"]["resource_bytes"] is None
    assert snap["settings"]["resource_size"] is None
    assert snap["settings"]["records_dir"].endswith("records")


@pytest.mark.parametrize("num,text", [
    (0, "0 B"),
    (512, "512 B"),
    (2048, "2.0 KB"),
    (5 * 1024 ** 2, "5.0 MB"),
    (7 * 1024 ** 3, "7.0 GB"),
    (int(7.5 * 1024 ** 3), "7.5 GB"),
])
def test_size_formatting(num, text):
    """资源库是 GB 级（`docs/00`：7.6 GB / 7,708 个文件），小库要退到 MB/KB。"""
    assert provider._fmt_size(num) == text


def test_size_is_cached_per_directory_mtime(root, lib, monkeypatch):
    """快照 4 Hz 轮询：7 GB / 7708 个文件的目录不许每拍重算一遍。

    断言的是**行为**，不是内部结构（评审 N2）：把「逐个文件取大小」那一步打成抛错，
    第二次调用仍然返回同一个数 —— 说明它没再去走目录，而不是恰好又算出同一个数。
    """
    first = provider.dir_bytes(lib)
    assert first and first > 0

    def boom(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("第二次 dir_bytes 还在逐个文件统计（缓存没生效）")

    monkeypatch.setattr(os.path, "getsize", boom)
    assert provider.dir_bytes(lib) == first


# ---------------------------------------------------------------- 导入：成功那条路
def test_import_pack_by_path_writes_the_marker_from_the_reader(root, truth_pack):
    """导入的读数**全部来自 `filepack`**：头 / 索引 / 摘要说多少，标记与快照就写多少。"""
    header = filepack.read_header(truth_pack)
    bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(truth_pack)})

    saved = marker(root)
    assert saved["name"] == truth_pack.name
    assert saved["size"] == truth_pack.stat().st_size == header.file_length
    assert saved["format_version"] == header.format_version == filepack.FORMAT_VERSION
    assert saved["codes"] == header.code_count
    assert saved["digest"] == header.file_digest.hex()
    assert saved["digest8"] == header.file_digest.hex()[:8]
    assert saved["checks"] == ["magic", "version", "header", "index", "digest"]
    assert saved["verified"] is True and saved["checked_at"]

    view = api.snapshot(make_ctx(root))["settings"]["minute_pack_view"]
    assert view["state"] == "verified"
    assert view["digest_source"] == "marker"
    assert view["path"] == str(truth_pack)


def test_import_pack_does_not_copy_the_pack(root, truth_pack, monkeypatch):
    """**不复制整包**（7.41 GB 拷一份不可接受）：数据根下只多一个标记，没有包的第二份。

    判据是「数据根里的字节数」，不是「代码里没写 copy」：包 900 多字节也要按同一条口径判。
    """
    before = sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and p.suffix != ".log")
    bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(truth_pack)})
    after = sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and p.suffix != ".log")

    assert marker_file(root).is_file(), "标记没落在运行期数据根"
    assert after - before == marker_file(root).stat().st_size, (
        "数据根多出来的字节数比标记还多 —— 包被复制进来了")
    assert not [p for p in root.rglob("*.jjspack")], "仓库/数据根里出现了包的副本"


def test_import_pack_leaves_the_previous_marker_alone_on_failure(root, tmp_path, truth_pack):
    """坏包被拒时**一个字节都不写**：上一次的「已校验」记录还在（不然界面会翻成未导入）。"""
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "data.import_pack", {"path": str(truth_pack)})
    good = marker_file(root).read_bytes()

    bad = _bad_pack("checksum", truth_pack, tmp_path / "bad.jjspack")
    with pytest.raises(KernelError):
        bridge.dispatch(ctx, "data.import_pack", {"path": str(bad)})
    assert marker_file(root).read_bytes() == good


# ---------------------------------------------------------------- 导入：四类坏包
@pytest.mark.parametrize("kind,code,needle", [
    ("magic", filepack.PACK_BAD_MAGIC, "JJSPACK1"),
    ("version", filepack.PACK_BAD_VERSION, "格式版本"),
    ("truncated", filepack.PACK_BLOCK_TRUNCATED, "file_length"),
    ("checksum", filepack.PACK_CHECKSUM_MISMATCH, "file_digest"),
])
def test_import_pack_rejects_the_four_bad_pack_classes(root, tmp_path, truth_pack,
                                                       kind, code, needle):
    """四类坏包**都被拒**、错误码是 `filepack` 那五个之一、提示说得出坏在哪（中文）。"""
    bad = _bad_pack(kind, truth_pack, tmp_path / f"bad-{kind}.jjspack")
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(bad)})
    assert exc.value.code == code, "错误码没照 filepack 报：%s" % exc.value.code
    assert needle in exc.value.text, "提示里没写坏在哪一段：%r" % exc.value.text
    assert str(bad) in exc.value.text, "提示里没说是哪个文件：%r" % exc.value.text
    assert not marker(root), "坏包还落了一笔「已校验」"


def test_import_pack_rejects_the_four_bad_pack_classes_without_half_data(root, tmp_path,
                                                                        truth_pack):
    """「不返回半截数据」：坏包在读取路径上同样是**抛**，不吞成空列表。

    CRC 那一类最能说明问题：同一只票的另一块还没被动过 —— 读得出来；被动过的那一块
    整块拒（`PACK_CHECKSUM_MISMATCH`），而不是解出一半根数当结果。
    """
    bad = _bad_pack("checksum", truth_pack, tmp_path / "crc.jjspack")
    packed = filepack.FilePack(bad)
    assert packed.bars("sh600000", "1d")            # 日线块没被动：照旧读得出来
    with pytest.raises(KernelError) as exc:
        packed.bars("sh600000", "5m")
    assert exc.value.code == filepack.PACK_CHECKSUM_MISMATCH
    assert "sh600000" in exc.value.text and "CRC32" in exc.value.text


def test_import_pack_from_the_browser_header_says_what_it_cannot_check(root, truth_pack):
    """浏览器只送得上来文件头：magic 与版本判得过，**但不许记「已校验」**（摘要没验）。

    UI（`ui/screens.settings.js`）走的就是这条路：内核要把「验不了的部分」说清，
    并指一条真能验完的路（`path`），而不是把头通过当成包通过。
    """
    head = truth_pack.read_bytes()[:filepack.HEADER_LEN]
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack", {
            "name": truth_pack.name,
            "head_b64": base64.b64encode(head).decode("ascii"),
            "bytes": truth_pack.stat().st_size,
        })
    assert exc.value.code == "PACK_INVALID"
    assert "path" in exc.value.text and "摘要" in exc.value.text
    assert filepack.MAGIC.decode() in exc.value.text      # 头是对的，说清楚
    assert not marker(root), "只验了文件头，却写了一笔「已校验」"


@pytest.mark.parametrize("head,code", [
    (b"NOTAPACK" + b"\0" * 8, filepack.PACK_BAD_MAGIC),
    (b"JJSPACK1" + struct.pack(">I", filepack.FORMAT_VERSION + 1), filepack.PACK_BAD_VERSION),
    (b"JJS", filepack.PACK_BLOCK_TRUNCATED),
])
def test_browser_head_probe_uses_the_reader_error_codes(root, head, code):
    """头预检也照 `filepack` 的错误码说话（界面照它弹提示，不自己发明措辞）。"""
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack",
                        {"head_b64": base64.b64encode(head).decode("ascii")})
    assert exc.value.code == code


def test_import_pack_reports_missing_file(root, tmp_path):
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack",
                        {"path": str(tmp_path / "nope.jjspack")})
    assert exc.value.code == "PACK_INVALID"
    assert "找不到" in exc.value.text


def test_import_pack_without_any_source_says_so(root):
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack", {})
    assert exc.value.code == "PACK_INVALID"


def test_import_pack_rejects_broken_base64(root):
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack", {"head_b64": "不是base64"})
    assert exc.value.code == "PACK_INVALID"


# ---------------------------------------------------------------- 导入前预检：空间与版本
def test_import_pack_refuses_up_front_when_the_disk_is_short(root, truth_pack, monkeypatch):
    """空间不够**在动手之前**就拒，并写出还差多少（票面判据 3；`adr/0022` 决定 2）。"""
    reserve = provider.IMPORT_RESERVE_BYTES
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: usage(10 ** 12, 10 ** 12, 1024))
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(truth_pack)})
    assert exc.value.code == "PACK_NO_SPACE"
    assert "还差" in exc.value.text
    assert provider._fmt_size(reserve - 1024) in exc.value.text
    assert not marker(root)


def test_import_space_need_is_two_copies_only_when_the_pack_is_copied():
    """PC 不复制包 → 门槛是标记余量；设备拷副本 → 2 × 体积（同一套函数，两套口径）。"""
    assert provider.import_need(0) == provider.IMPORT_RESERVE_BYTES
    assert provider.import_need(7_406_493_766) == provider.IMPORT_RESERVE_BYTES
    assert provider.import_need(7_406_493_766, copies=True) == 2 * 7_406_493_766


def test_version_precheck_happens_before_the_digest(root, tmp_path, truth_pack, monkeypatch):
    """版本不认识就**不必**读完 7 GB（`adr/0017` §2 决定 5）：摘要那一遍一次都不该跑。"""
    seen: list[str] = []

    def spy(self, *args, **kwargs):
        seen.append("verify")
        raise AssertionError("版本不认识却还在算整文件摘要（`adr/0017` §2 决定 5 白写了）")

    bad = _bad_pack("version", truth_pack, tmp_path / "v2.jjspack")
    monkeypatch.setattr(filepack.FilePack, "verify", spy)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(bad)})
    assert exc.value.code == filepack.PACK_BAD_VERSION
    assert seen == []


# ---------------------------------------------------------------- 三个状态
def test_the_three_states_are_built_from_the_snapshot_fields(root, tmp_path, truth_pack):
    """未导入 → 已校验 → 版本不符：`settings.minute_pack` 与 `minute_pack_view` 逐字一致。

    「近 10 年」这一档从设置里删掉了（`adr/0017` §8 决定只有全量一档）：这个快照里
    不许再出现那四个字，也不许出现 `near10y` 这个取值。
    """
    ctx = make_ctx(root)

    snap = api.snapshot(ctx)
    assert snap["settings"]["minute_pack"] == "未导入"
    assert snap["settings"]["minute_pack_view"]["state"] == "none"
    assert snap["data"]["minute_pack"]["state"] == "none"      # data 分区照旧报档位（只增不改）

    bridge.dispatch(ctx, "data.import_pack", {"path": str(truth_pack)})
    snap = api.snapshot(ctx)
    view = snap["settings"]["minute_pack_view"]
    assert view["state"] == "verified"
    assert snap["settings"]["minute_pack"] == view["text"]
    for piece in (truth_pack.name, "v%d" % filepack.FORMAT_VERSION,
                  view["size_text"], view["digest8"]):
        assert piece and piece in view["text"], "「已校验」那一行少了 %r：%r" % (piece, view["text"])
    assert "（重启后生效）" in view["text"], "本进程没在读这只包，却没说重启才生效"

    # 版本不符：标记指向一个格式版本更高的包（模拟「装了新版的包、程序还是旧版」）
    v2 = _bad_pack("version", truth_pack, tmp_path / "v2.jjspack")
    saved = marker(root)
    saved.update({"path": str(v2), "name": v2.name})
    marker_file(root).write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    snap = api.snapshot(make_ctx(root))
    view = snap["settings"]["minute_pack_view"]
    assert view["state"] == "mismatch"
    assert snap["settings"]["minute_pack"] == view["text"]
    assert "版本不符" in view["text"]
    assert "v%d" % (filepack.FORMAT_VERSION + 1) in view["text"]
    assert "v%d" % filepack.FORMAT_VERSION in view["text"]
    blob = json.dumps(snap["settings"], ensure_ascii=False)
    assert "近 10 年" not in blob and "near10y" not in blob


def test_a_replaced_pack_is_not_reported_as_verified(root, tmp_path, truth_pack):
    """标记与盘上那份对不上（大小变了 = 包被换过）时不报「已校验」：摘要不能照抄老包的。"""
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "data.import_pack", {"path": str(truth_pack)})
    saved = marker(root)
    other = tmp_path / "other.jjspack"
    other.write_bytes(truth_pack.read_bytes() + b"\0" * 64)      # 同一只包 + 一截尾巴
    saved.update({"path": str(other), "name": other.name})
    marker_file(root).write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    view = api.snapshot(make_ctx(root))["settings"]["minute_pack_view"]
    assert view["state"] == "none"
    assert "重新导入" in view["hint"]


def test_a_missing_pack_falls_back_to_none_with_a_reason(root, tmp_path, truth_pack):
    """标记指向的包不见了 → 未导入，并在 `hint` 里说清是哪个路径（不是静默当没事）。"""
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "data.import_pack", {"path": str(truth_pack)})
    saved = marker(root)
    gone = tmp_path / "gone.jjspack"
    saved.update({"path": str(gone), "name": gone.name})
    marker_file(root).write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    view = api.snapshot(make_ctx(root))["settings"]["minute_pack_view"]
    assert view["state"] == "none"
    assert str(gone) in view["hint"]


def test_pack_formats_are_advertised_for_the_hint(root):
    """界面要能告诉用户「支持什么格式」：能力位里的数字全部来自 `filepack`。"""
    info = api.snapshot(make_ctx(root))["settings"]["pack_import"]
    assert info["magic"] == filepack.MAGIC.decode()
    assert info["format_version"] == filepack.FORMAT_VERSION
    assert info["header_bytes"] == filepack.HEADER_LEN
    assert info["copies"] is False                    # PC 不复制整包
    assert info["checks"] == ["magic", "version", "header", "index", "digest"]
    assert any(filepack.MAGIC.decode() in fmt for fmt in info["formats"])
    assert info["marker"] == str(marker_file(root))


# ---------------------------------------------------------------- 真值用例（两条并一条）
def test_one_fixture_pack_gives_the_same_bars_on_both_paths(root, truth_pack):
    """票 12 的主判据：**一份夹具包 + 一个读取器**，PC 的导入路径与设备读法逐根相同。

    以前是两条用例各造各包：PC 那条手搓 12 字节伪头、设备那条用 `pack_build` 打真包 ——
    于是「PC 那个包永远是坏的」这件事在用例里根本看不出来，两条都绿。现在共用
    `truth_pack`：PC 走 `data.import_pack`（头 → 索引 → 摘要）与快照三态，设备走
    `filepack.FilePack`（嵌入式内核的那条路），两边给出的读数与 bars 必须一致。
    """
    # PC：导入口 + 设置页三态（读数来自 filepack）
    bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(truth_pack)})
    saved = marker(root)
    header = filepack.read_header(truth_pack)
    view = api.snapshot(make_ctx(root))["settings"]["minute_pack_view"]
    assert view["digest8"] == header.file_digest.hex()[:8]
    assert view["codes"] == header.code_count == len(filepack.read_index(truth_pack))

    # 读包那条缝（`adr/0017` §6）：PC 与设备都是这一条，路径来自标记 / JJS_PACK
    pc_pack = periods.open_pack(env={"JJS_PACK": saved["path"]})
    device_pack = filepack.FilePack(truth_pack)            # 嵌入式内核读到的就是它

    assert Path(pc_pack.lib.path) == Path(device_pack.path) == truth_pack
    assert [row["code"] for row in pc_pack.lib.stocks()] == \
        [row["code"] for row in device_pack.catalog.stocks()]
    for code in sorted({*MINUTE, *DAILY}):
        for period in ("5m", "1d"):
            mine = list(pc_pack.bars(code, period))
            theirs = list(device_pack.bars(code, period))
            assert mine == theirs, "%s %s：PC 与设备两条路给出的 bars 不同" % (code, period)
            if period == "1d" or code in MINUTE:
                assert mine, "%s %s 一根都没有（夹具包里本来有）" % (code, period)

    # 摘要那一遍也在读取路径上验过：包没被动过
    device_pack.verify()


# ---------------------------------------------------------------- 存档包导出
def test_pack_export_capability_matches_the_real_export_entry(root, lib):
    """设置页的能力位必须与「真的去导出一次」的结果一致（运行时判据）。

    判据不看源码文本（`docs/agents/review-checklist.md` §6：源码文本不进红绿）：
    这里真走一遍界面点「导出存档包」时走的那条命令 `archive.export`，用它的**错误码**
    回答「导出到底落地了没有」。空 `records/` 上两条路的错误码不同：

    * 已实现 → `ARCHIVE_FAILED`（找不到这条存档）；
    * 还是票 01 留的桩 → `NOT_IMPLEMENTED`（`domain/__init__.py::not_implemented`）。

    红的样子：把 `archive.export_pack` 换回 `raise not_implemented(...)`，能力位仍是「可用」；
    或者反过来，桩还在却报可用 —— 两边都靠同一次真调用的错误码对齐，不靠字面。

    导出本身的内容判据（11 列 / 明细 / 理由 / 版本号）在 `test_archive_delete_pack.py`，
    这里只管「能力位说得出真话」。
    """
    ctx = make_ctx(root, lib)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.export", {"id": "B1"})
    ready = exc.value.code != "NOT_IMPLEMENTED"

    cap = api.snapshot(ctx)["settings"]["pack_export"]
    assert cap["available"] is ready, (
        "能力位与真去导出一次的结果不一致：available=%r，导出错误码=%s"
        % (cap["available"], exc.value.code))
    if ready:
        assert cap["reason"] == "", "可用了却还留着置灰原因：%r" % (cap["reason"],)
    else:
        assert cap["reason"].strip(), "置灰必须给原因（docs/03 §11）"
        assert "11" in cap["reason"]


# ---------------------------------------------------------------- 票 13：首装门槛与设备落位
ROOT = Path(__file__).resolve().parents[2]
ADR_0022 = ROOT / "docs" / "adr" / "0022-首装数据门槛与装数据链路.md"


def test_the_gate_numbers_are_the_ones_in_adr_0022():
    """门槛的每一个数都来自 `adr/0022`，而且界面那一句**逐字**能在 ADR 里找到。

    判据方向是「文档 → 代码」：ADR 写 7,406,493,766 B、7.41 GB、约 15 GB、以及关于页那句
    「行情数据 7.4 GB，首次使用需安装」；这里钉的是代码里那一个常量、那几句文案与它一致。
    谁在界面里另写一个「7.5 GB」或「需要 8 GB」，这条不会红 —— 但 `test_home_no_data`
    的「界面上的门槛 == 快照里的 gate.text」会红，两条一起把「各写一套」堵死。
    """
    doc = ADR_0022.read_text(encoding="utf-8")
    gate = provider.pack_gate()
    assert provider.FULL_PACK_BYTES == 7_406_493_766
    assert "7,406,493,766 B" in doc and "7.41 GB" in doc, "ADR 里的包体积口径变了？"
    assert gate["full_text"] == "7.4 GB" and gate["full_text"] in doc
    assert gate["need_bytes"] == 2 * provider.FULL_PACK_BYTES, "门槛必须是 2 × 体积（adr/0022 决定 2）"
    assert gate["need_text"] == "14.8 GB"
    assert gate["free_text"] == "约 15 GB" and "约 15 GB" in doc
    assert gate["short"] == "行情数据 7.4 GB，首次使用需安装"
    assert gate["short"] in doc, "关于页那句不是 ADR 里那一句：%r" % (gate["short"],)
    assert gate["full_text"] in gate["text"] and gate["free_text"] in gate["text"]


def test_the_snapshot_carries_the_gate_once(root):
    """设置·数据段与首页空态读的是**同一个** `settings.pack_import.gate`（不是各拼一句）。"""
    cap = api.snapshot(make_ctx(root))["settings"]["pack_import"]
    assert cap["gate"] == provider.pack_gate()
    assert cap["home"] == str(provider.pack_home(provider._data_root(make_ctx(root))))


def test_space_plan_refuses_a_full_pack_before_anything_is_copied(root, tmp_path, monkeypatch):
    """7.41 GB 的包 + 只剩 3 GB：**动手之前**拒，差额真算（不是写死的一句话）。

    大包不真造：用 `truncate` 造一个 7,406,493,766 B 的稀疏文件（秒级），再按 `adr/0022`
    的 2 倍口径算一次 —— 这条要证明的是「门槛数学」，不是「能不能拷贝 7 GB」。
    """
    full = tmp_path / "full.jjspack"
    with open(full, "wb") as handle:
        handle.truncate(provider.FULL_PACK_BYTES)
    home = provider.pack_home(root / "jjs-root")
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: usage(10 ** 12, 10 ** 12, 3 * 10 ** 9))

    plan = provider.pack_import_plan(full.stat().st_size, home)
    assert plan["ok"] is False
    assert plan["need"] == 14_812_987_532
    assert plan["short"] == plan["need"] - 3 * 10 ** 9
    assert "还差 11.8 GB" in plan["text"], plan["text"]
    assert "约 15 GB" in plan["text"], "拒绝的理由里没写 ADR 的口径：%r" % (plan["text"],)
    # 一个字节都没拷：包目录里连 `.part` 都没有
    assert not list(home.glob("*")), "空间不够却已经开始拷副本"


def test_space_plan_says_how_much_is_short_for_the_smoke_pack(root, monkeypatch):
    """小包也要真算：19.5 MB 的冒烟包在只剩 1 MB 的盘上「还差 38.1 MB」。"""
    home = provider.pack_home(root)
    home.mkdir(parents=True, exist_ok=True)
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: usage(10 ** 12, 10 ** 12, 10 ** 6))
    plan = provider.pack_import_plan(19_539_000, home)
    assert plan["need"] == 39_078_000 and plan["ok"] is False
    assert plan["short"] == 39_078_000 - 10 ** 6
    assert "还差 38.1 MB" in plan["text"], plan["text"]


def test_when_space_cannot_be_measured_the_import_is_not_blocked(root, monkeypatch):
    """读不到剩余空间 → 不挡人，也不编一个数（`short` 是 `None`，不是 0）。"""
    def boom(_p):
        raise OSError("no such disk")

    monkeypatch.setattr(shutil, "disk_usage", boom)
    plan = provider.pack_import_plan(1024, provider.pack_home(root))
    assert plan["ok"] is True and plan["free"] is None and plan["short"] is None
    assert "读不到剩余空间" in plan["text"]


def _stage(root: Path, source: Path, name: str) -> Path:
    """把一份包摆成「壳已经拷进来的副本」：`<root>/pack/<name>.part`。"""
    home = provider.pack_home(root)
    home.mkdir(parents=True, exist_ok=True)
    part = home / (name + ".part")
    part.write_bytes(source.read_bytes())
    return part


def test_adopt_moves_the_copy_into_place_and_deletes_the_old_pack(root, tmp_path, truth_pack):
    """设备侧落位（票 13 判据 4）：验 → 原子换位 → 删旧包 → 写标记，`.part` 不留。"""
    home = provider.pack_home(root)
    home.mkdir(parents=True, exist_ok=True)
    old = home / "old.jjspack"
    old.write_bytes(truth_pack.read_bytes())              # 上一版装着的包
    part = _stage(root, truth_pack, "device")

    bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(part), "adopt": True})

    final = home / "device.jjspack"
    assert final.is_file() and final.stat().st_size == truth_pack.stat().st_size
    assert not part.exists(), "落位之后副本还在（`.part` 会一直堆着）"
    assert not old.exists(), "旧包没删（adr/0017 §10 第 3 条：不留两份 4 GB）"
    assert provider.find_pack(root) == final
    saved = marker(root)
    assert saved["path"] == str(final) and saved["verified"] is True
    assert saved["digest"] == filepack.read_header(truth_pack).file_digest.hex()
    # 内核读的就是它：同一份包、同一个读取器
    pack = periods.open_pack(env={"JJS_PACK": str(final)})
    assert [row["code"] for row in pack.lib.stocks()]


def test_adopt_only_takes_copies_from_the_pack_home(root, truth_pack, tmp_path):
    """`adopt` 不搬用户目录里的文件（那是 PC 的口径：给 path 只记录、不移动）。"""
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack",
                        {"path": str(truth_pack), "adopt": True})
    assert exc.value.code == "PACK_INVALID"
    assert "pack" in exc.value.text
    assert truth_pack.is_file(), "被 adopt 的路径上的原文件不见了"
    assert not marker(root)


def test_a_half_copied_pack_is_invisible_after_a_power_cut(root, truth_pack):
    """拷到一半断电：盘上只有 `.part`，重进必须是「未导入」，不是「半个已安装」。"""
    part = _stage(root, truth_pack, "half")
    with open(part, "ab") as handle:                      # 只写了一半的字节
        handle.write(b"\0" * 64)
    assert provider.find_pack(root) is None, "`find_pack` 把 `.part` 当成包了"
    view = api.snapshot(make_ctx(root))["settings"]["minute_pack_view"]
    assert view["state"] == "none" and api.snapshot(make_ctx(root))["settings"]["minute_pack"] == "未导入"
    # 重来一次（同一个文件名的完整副本）就装上了 —— 可重来
    part.write_bytes(truth_pack.read_bytes())
    bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(part), "adopt": True})
    assert api.snapshot(make_ctx(root))["settings"]["minute_pack_view"]["state"] == "verified"


def test_a_bad_copy_is_deleted_and_nothing_is_declared(root, tmp_path, truth_pack):
    """验不过的副本：内核删掉它、不写标记、不留 `*.jjspack`（重装是唯一出路）。"""
    bad = _bad_pack("magic", truth_pack, tmp_path / "bad.jjspack")
    part = _stage(root, bad, "bad")
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(part), "adopt": True})
    assert exc.value.code == filepack.PACK_BAD_MAGIC
    assert not part.exists(), "验不过的副本还留在盘上（下次启动会被 find_pack 捡走吗？）"
    assert not list(provider.pack_home(root).glob("*.jjspack"))
    assert not marker(root)


def test_a_version_mismatch_tells_the_user_to_install_again(root, tmp_path, truth_pack):
    """包版本比本实现新：三态说「版本不符 · 只认 v1」，不静默使用（票 12 的态 + 票 13 的入口）。"""
    newer = _bad_pack("version", truth_pack, tmp_path / "v9.jjspack")
    part = _stage(root, newer, "v9")
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(make_ctx(root), "data.import_pack", {"path": str(part), "adopt": True})
    assert exc.value.code == filepack.PACK_BAD_VERSION
    assert not part.exists() and not marker(root)
    # 把一份「装着的旧版记录」摆出来：界面要说版本不符，并提示换包
    saved = {"path": str(provider.pack_home(root) / "v9.jjspack"), "name": "v9.jjspack",
             "size": newer.stat().st_size, "digest": "0" * 64, "format_version": 1}
    (provider.pack_home(root) / "v9.jjspack").write_bytes(newer.read_bytes())
    marker_file(root).write_text(json.dumps(saved), encoding="utf-8")
    view = api.snapshot(make_ctx(root))["settings"]["minute_pack_view"]
    assert view["state"] == "mismatch" and "版本不符" in view["text"]


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))
# ---------------------------------------------------------------- data.remove_pack（票 24）

def _install(root: Path, truth_pack: Path) -> api.KernelContext:
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "data.import_pack", {"path": str(truth_pack)})
    return ctx


def _force_phase(ctx: api.KernelContext, phase: str) -> None:
    """把相位硬拨到 `phase`（不跑 `train.start`：这一条只判「非空闲就拒」）。"""
    state = ctx.state
    for name in ("_phase", "phase"):
        if hasattr(state, name):
            setattr(state, name, phase)
            return
    raise AssertionError("`State` 的相位字段改过名：更新这条夹具")


def test_remove_without_a_pack_is_an_error(root):
    with pytest.raises(KernelError) as caught:
        bridge.dispatch(make_ctx(root), "data.remove_pack")
    assert "数据包" in str(caught.value), caught.value


def test_remove_asks_first_and_deletes_nothing(root, truth_pack):
    """不带 `confirm` 只挂确认框：**一个字节都不删**（与 `archive.delete` 同一条口径）。"""
    ctx = _install(root, truth_pack)
    bridge.dispatch(ctx, "data.remove_pack")
    confirm = api.snapshot(ctx)["dialogs"]["confirm"]
    assert confirm and confirm["kind"] == provider.DELETE_KIND, confirm
    assert "删" in confirm["text"] and confirm["title"] == "删除数据包"
    assert marker(root) and truth_pack.is_file(), "挂确认框那一下动了盘"


def test_remove_cancel_clears_the_dialog_and_keeps_everything(root, truth_pack):
    ctx = _install(root, truth_pack)
    bridge.dispatch(ctx, "data.remove_pack")
    bridge.dispatch(ctx, "data.remove_pack", {"confirm": False})
    assert not api.snapshot(ctx)["dialogs"]["confirm"]
    assert marker(root) and truth_pack.is_file()


def test_remove_clears_the_marker_but_keeps_a_file_outside_pack_home(root, truth_pack):
    """PC 口径：标记记的是**用户自己的**文件（`adr/0017` §3 不复制整包）——只清标记，不动文件。"""
    ctx = _install(root, truth_pack)
    bridge.dispatch(ctx, "data.remove_pack", {"confirm": True})
    assert not marker(root), "导入记录该被清掉"
    assert truth_pack.is_file(), "PC 上删用户自己的包 = 越权删文件"
    assert not api.snapshot(ctx)["dialogs"]["confirm"]


def test_remove_deletes_the_copy_inside_pack_home(root, truth_pack):
    """设备口径：包在 `<data_root>/pack` 里，确认过就连文件一起删（下一帧就是「未导入」）。"""
    home = provider.pack_home(paths.data_root())
    home.mkdir(parents=True, exist_ok=True)
    copy = home / "device.jjspack"
    shutil.copy2(truth_pack, copy)
    ctx = make_ctx(root)
    bridge.dispatch(ctx, "data.import_pack", {"path": str(copy)})
    assert copy.is_file() and marker(root)
    bridge.dispatch(ctx, "data.remove_pack", {"confirm": True})
    assert not copy.is_file(), "本机 pack 目录里的那份该删掉"
    assert not marker(root)


def test_remove_is_refused_while_a_round_is_running(root, truth_pack):
    """一局在跑时删包 = 把这一局弄坏：拒，盘上一个字节都不动。"""
    ctx = _install(root, truth_pack)
    _force_phase(ctx, "training")
    with pytest.raises(KernelError) as caught:
        bridge.dispatch(ctx, "data.remove_pack", {"confirm": True})
    assert "空闲" in str(caught.value), caught.value
    assert marker(root) and truth_pack.is_file()


def test_dir_bytes_supports_regular_jjspack_file(truth_pack):
    """`resource_path` 是 `.jjspack` 单文件时（APK 形态），返回文件真实字节而非 0（`adr/0028`）。"""
    size = provider.dir_bytes(truth_pack)
    assert size == truth_pack.stat().st_size and size > 0


def test_is_stub_falls_back_to_code_object_when_source_stripped(monkeypatch):
    """Chaquopy 剥离源码导致 `inspect.getsource` 抛 `OSError` 时，真函数不应被误判成桩（`adr/0028`）。"""
    from juejinshu.domain import archive, not_implemented

    def real_fn():
        return 42

    def stub_fn():
        raise not_implemented("test")

    def boom(_fn):
        raise OSError("could not get source code")

    monkeypatch.setattr(provider.inspect, "getsource", boom)
    assert provider._is_stub(real_fn) is False
    assert provider._is_stub(archive.export_pack) is False
    assert provider._is_stub(stub_fn) is True

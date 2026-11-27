# -*- coding: utf-8 -*-
"""票 12 · 数据段与分钟数据包入口（判据 4/5）。

数据段只回答三个问题（`docs/02` §6 数据段）：

- 资源库在哪、多大（`data.resource_path` + 字节数换算成 GB）；
- 分钟数据包到了哪一档（`data.minute_pack` 的 `state`）；
- 存档目录在哪。

数据包导入在 PC 上**只做文件选择 + 头校验**（`adr/0004`：包 = 文件头 + 索引 + 每只一块），
不认识的格式必须给明确的中文错误，而不是静默失败。
"""
from __future__ import annotations

import base64
import inspect
import json
import os
import struct
import sys
from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data.resource import ResourceLibrary
from juejinshu.domain import archive
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import settings as provider

pytestmark = pytest.mark.kernel

MAGIC = b"JJSDPACK"


def make_pack(path: Path, version: int = 1, header_bytes: int = 12,
              body: bytes = b"\0" * 64) -> Path:
    """按 `adr/0004` 造一个头合法的最小包（12 字节头 + 占位正文）。"""
    path.write_bytes(MAGIC + struct.pack("<HH", version, header_bytes) + body)
    return path


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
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


def marker(root: Path) -> dict:
    path = root / "minute_pack.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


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
    assert settings["minute_pack_view"]["state"] == snap["data"]["minute_pack"]["state"]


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


# ---------------------------------------------------------------- 包导入


def test_import_pack_by_path_accepts_known_header(root, tmp_path, lib):
    pack = make_pack(tmp_path / "minute.pack")
    ctx = make_ctx(root, lib)
    bridge.dispatch(ctx, "data.import_pack", {"path": str(pack)})
    saved = marker(root)
    assert saved["name"] == "minute.pack"
    assert saved["version"] == 1
    assert saved["size"] == pack.stat().st_size
    snap = api.snapshot(ctx)
    assert "已校验" in snap["settings"]["minute_pack"]
    assert "minute.pack" in snap["settings"]["minute_pack"]


def test_import_pack_by_header_from_file_picker(root, lib):
    """界面用 `<input type=file>` 只读前 12 字节送上来（浏览器拿不到本机路径）。"""
    head = MAGIC + struct.pack("<HH", 1, 12)
    ctx = make_ctx(root, lib)
    bridge.dispatch(ctx, "data.import_pack", {
        "name": "minute-10y.pack",
        "head_b64": base64.b64encode(head).decode("ascii"),
        "bytes": 12345678,
    })
    assert marker(root)["name"] == "minute-10y.pack"
    assert marker(root)["size"] == 12345678


@pytest.mark.parametrize("make", [
    lambda p: p.write_bytes(b"NOTAPACK" + b"\0" * 32),          # 魔数不对
    lambda p: p.write_bytes(b"JJS"),                             # 太短
    lambda p: p.write_bytes(MAGIC + struct.pack("<HH", 9, 12)),  # 版本不认识
    lambda p: p.write_bytes(MAGIC + struct.pack("<HH", 1, 4)),   # 头长度不对
    lambda p: p.write_bytes(b""),                                # 空文件
])
def test_import_pack_rejects_unknown_format_with_chinese_error(root, tmp_path, lib, make):
    pack = tmp_path / "weird.pack"
    make(pack)
    ctx = make_ctx(root, lib)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "data.import_pack", {"path": str(pack)})
    assert exc.value.code == "PACK_INVALID"
    assert provider.PACK_MAGIC.decode() in exc.value.text, "提示里要写清楚支持什么格式"
    assert not marker(root), "校验没过还落了一笔账"


def test_import_pack_reports_missing_file(root, tmp_path, lib):
    ctx = make_ctx(root, lib)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "data.import_pack", {"path": str(tmp_path / "nope.pack")})
    assert exc.value.code == "PACK_INVALID"
    assert "找不到" in exc.value.text


def test_import_pack_without_any_source_says_so(root, lib):
    ctx = make_ctx(root, lib)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "data.import_pack", {})
    assert exc.value.code == "PACK_INVALID"


def test_import_pack_rejects_broken_base64(root, lib):
    ctx = make_ctx(root, lib)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "data.import_pack", {"head_b64": "不是base64"})
    assert exc.value.code == "PACK_INVALID"


def test_pack_formats_are_advertised_for_the_hint(root, lib):
    """界面要能告诉用户「支持什么格式」：能力位里带格式名与头长度。"""
    info = api.snapshot(make_ctx(root, lib))["settings"]["pack_import"]
    assert info["header_bytes"] == 12
    assert any("JJSDPACK" in fmt for fmt in info["formats"])


# ---------------------------------------------------------------- 存档包导出


def test_pack_export_capability_matches_domain_stub(root, lib):
    """导出归票 11：它没落地就置灰 + 写明原因；落地后这里自动变成可用。"""
    ready = "not_implemented(" not in inspect.getsource(archive.export_pack)
    cap = api.snapshot(make_ctx(root, lib))["settings"]["pack_export"]
    assert cap["available"] is ready
    if not ready:
        assert cap["reason"].strip(), "置灰必须给原因（docs/03 §11）"
        assert "11" in cap["reason"]


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))

# -*- coding: utf-8 -*-
"""票 11 · 删除单条（二次确认）与跨设备存档包（导出 / 导入）。

判据（票面 3、4 条）：
* `archive.delete` 先弹 `confirm.dialog` 的 `confirm.yes/no`，**确认过才删**；
* 删完列表与 4 项统计同步变（首页统计条跟着动）；
* `archive.export` 出一个 `.zip`（11 列 + 明细 + 理由 + **存档包格式版本** `archive.PACK_VERSION`，
  主版本 2；与产品版本 1.0.0 不是一回事，见 `docs/03` §4.1）；
* `archive.import` 先校验版本号再落盘；**导出 → 删 → 导入**之后列表与统计回到导出前。
"""
from __future__ import annotations

import base64
import json
import sys
import zipfile
from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import archive
from juejinshu.kernel import bridge
from juejinshu.kernel.providers import home

import archive_lab as lab

pytestmark = pytest.mark.kernel


def two_archives(tmp_path) -> "lab.KernelContext":
    """造两条存档：B1（亏一点点）与 B2（另一局）。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 3)
    lab.session_of(ctx).submit_order("buy", 100, None, reason="放量突破")
    lab.advance(ctx, 2)
    lab.session_of(ctx).submit_order("sell", 100, None, reason="破位走人")
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    lab.start_session(ctx, span_days=200, hide_name=False)
    lab.advance(ctx, 4)
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    return ctx


# ---------------------------------------------------------------- 删除

def test_delete_asks_first_and_deletes_nothing_until_confirmed(tmp_path):
    ctx = two_archives(tmp_path)
    assert [item["id"] for item in lab.snapshot(ctx)["home"]["archives"]] == ["B2", "B1"]

    bridge.dispatch(ctx, "archive.delete", {"id": "B1"})
    confirm = lab.snapshot(ctx)["dialogs"]["confirm"]
    assert confirm["kind"] == home.DELETE_KIND
    assert confirm["id"] == "B1"
    assert confirm["choices"] == []                     # 二元框，不是三选一
    assert "B1" in confirm["text"]
    # 还没删：列表与统计都不动
    assert [item["id"] for item in lab.snapshot(ctx)["home"]["archives"]] == ["B2", "B1"]
    assert lab.snapshot(ctx)["home"]["stats"]["sessions"] == 2


def test_confirm_yes_deletes_and_updates_the_stats(tmp_path):
    ctx = two_archives(tmp_path)
    before = lab.snapshot(ctx)["home"]["stats"]
    bridge.dispatch(ctx, "archive.delete", {"id": "B1"})
    bridge.dispatch(ctx, "archive.delete", {"id": "B1", "confirm": True})

    snap = lab.snapshot(ctx)
    assert [item["id"] for item in snap["home"]["archives"]] == ["B2"]
    assert snap["home"]["stats"]["sessions"] == before["sessions"] - 1
    assert snap["dialogs"]["confirm"] is None            # 弹框收起
    assert not (lab.records_dir_of(ctx) / "jyRec1.json").exists()
    assert "B1" not in (lab.records_dir_of(ctx) / "history.ini").read_text(encoding="gbk")


def test_confirm_no_cancels_and_keeps_the_archive(tmp_path):
    ctx = two_archives(tmp_path)
    bridge.dispatch(ctx, "archive.delete", {"id": "B1"})
    bridge.dispatch(ctx, "archive.delete", {"id": "B1", "confirm": False})
    assert lab.snapshot(ctx)["dialogs"]["confirm"] is None
    assert [item["id"] for item in lab.snapshot(ctx)["home"]["archives"]] == ["B2", "B1"]


def test_confirm_for_another_id_is_refused(tmp_path):
    ctx = two_archives(tmp_path)
    bridge.dispatch(ctx, "archive.delete", {"id": "B1"})
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.delete", {"id": "B2", "confirm": True})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert [item["id"] for item in lab.snapshot(ctx)["home"]["archives"]] == ["B2", "B1"]


def test_delete_of_a_missing_archive_says_so(tmp_path):
    ctx = lab.make_ctx(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.delete", {"id": "B7"})
    assert exc.value.code == "ARCHIVE_FAILED"


# ---------------------------------------------------------------- 导出

def test_export_writes_a_zip_with_the_eleven_columns_detail_and_reasons(tmp_path):
    ctx = two_archives(tmp_path)
    target = lab.records_dir_of(ctx) / "拿去另一台.zip"
    bridge.dispatch(ctx, "archive.export", {"id": "B1", "path": str(target)})
    assert target.is_file()

    with zipfile.ZipFile(target) as bundle:
        names = set(bundle.namelist())
        assert names == {"manifest.json", "detail.json", "reasons.json"}
        manifest = json.loads(bundle.read("manifest.json"))
        detail = json.loads(bundle.read("detail.json"))
        reasons = json.loads(bundle.read("reasons.json"))

    assert manifest["version"] == archive.PACK_VERSION   # 存档包格式版本，不是产品版本
    assert manifest["kind"] == archive.PACK_KIND
    assert manifest["number"] == 1
    assert len(manifest["columns"]) == 11
    assert manifest["columns"][0] == "B1"
    assert manifest["record"]["FileName"] == "jyRec1.ini"
    # 明细：v1 的键都在
    assert detail["cursor"] >= 0 and isinstance(detail["trades"], list)
    # 理由：开仓与平仓那两笔（`adr/0005`：理由与 CSV 同源）
    assert [row["reason"] for row in reasons] == ["放量突破", "破位走人"]


def test_export_without_a_path_lands_next_to_the_archives(tmp_path):
    ctx = two_archives(tmp_path)
    bridge.dispatch(ctx, "archive.export", {"id": "B2"})
    target = lab.records_dir_of(ctx) / "B2.zip"
    assert target.is_file()
    toast = lab.snapshot(ctx)["ui"]["toast"]
    assert "B2.zip" in toast["text"]


# ---------------------------------------------------------------- 导入

def test_export_delete_import_restores_the_list_and_the_stats(tmp_path):
    """票面判据 4 的正面用例：导出 → 删 → 导入 → 列表与统计回到导出前。"""
    ctx = two_archives(tmp_path)
    before = lab.snapshot(ctx)
    target = lab.records_dir_of(ctx) / "B1.zip"
    bridge.dispatch(ctx, "archive.export", {"id": "B1", "path": str(target)})

    bridge.dispatch(ctx, "archive.delete", {"id": "B1"})              # 先问
    bridge.dispatch(ctx, "archive.delete", {"id": "B1", "confirm": True})
    after_delete = lab.snapshot(ctx)
    assert [item["id"] for item in after_delete["home"]["archives"]] == ["B2"]
    assert after_delete["home"]["stats"]["sessions"] == 1

    bridge.dispatch(ctx, "archive.import", {"path": str(target)})
    restored = lab.snapshot(ctx)
    assert [item["id"] for item in restored["home"]["archives"]] == ["B2", "B1"]
    assert restored["home"]["stats"] == before["home"]["stats"]
    assert [item["columns"] for item in restored["home"]["archives"]] == \
           [item["columns"] for item in before["home"]["archives"]]


def test_import_into_another_directory_is_the_cross_device_case(tmp_path):
    """换一台机器 = 换一个 `JJS_ROOT`：把两条包拷过去导入，局数与统计一致。"""
    source = two_archives(tmp_path / "pc-a")
    stats_a = lab.snapshot(source)["home"]["stats"]
    packages = {}
    for ident in ("B1", "B2"):
        target = lab.records_dir_of(source) / f"{ident}.zip"
        bridge.dispatch(source, "archive.export", {"id": ident, "path": str(target)})
        packages[ident] = target

    other = lab.make_ctx(tmp_path / "pc-b")            # 另一台机器：空的 records/
    assert lab.snapshot(other)["home"]["stats"]["sessions"] == 0
    for ident, package in packages.items():
        copy = Path(tmp_path) / "pc-b" / "records" / f"{ident}.zip"
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(package.read_bytes())
        bridge.dispatch(other, "archive.import", {"path": str(copy)})

    snap = lab.snapshot(other)
    assert snap["home"]["stats"] == stats_a
    assert [item["id"] for item in snap["home"]["archives"]] == ["B2", "B1"]


def test_import_accepts_a_base64_payload_from_the_file_picker(tmp_path):
    ctx = two_archives(tmp_path)
    package = lab.records_dir_of(ctx) / "B2.zip"
    bridge.dispatch(ctx, "archive.export", {"id": "B2", "path": str(package)})
    blob = base64.b64encode(package.read_bytes()).decode("ascii")

    other = lab.make_ctx(tmp_path / "elsewhere")
    bridge.dispatch(other, "archive.import", {"b64": blob, "name": "B2.zip"})
    assert [item["id"] for item in lab.snapshot(other)["home"]["archives"]] == ["B2"]


def test_import_picks_the_newest_zip_when_no_path_is_given(tmp_path):
    ctx = two_archives(tmp_path)
    bridge.dispatch(ctx, "archive.export", {"id": "B2"})
    other = lab.make_ctx(tmp_path / "elsewhere")
    drop = lab.records_dir_of(other) / "B2.zip"
    drop.parent.mkdir(parents=True, exist_ok=True)
    drop.write_bytes((lab.records_dir_of(ctx) / "B2.zip").read_bytes())
    bridge.dispatch(other, "archive.import", {})
    assert [item["id"] for item in lab.snapshot(other)["home"]["archives"]] == ["B2"]


def test_import_refuses_a_wrong_version(tmp_path):
    ctx = two_archives(tmp_path)
    package = lab.records_dir_of(ctx) / "B1.zip"
    bridge.dispatch(ctx, "archive.export", {"id": "B1", "path": str(package)})

    broken = lab.records_dir_of(ctx) / "别的格式.zip"
    with zipfile.ZipFile(package) as src, zipfile.ZipFile(broken, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "manifest.json":
                manifest = json.loads(data)
                # 主版本不同的包（格式版本是 2.x；1.x 是上一代格式，产品版本 1.0.0 说不上话）
                manifest["version"] = "0.9.0"
                data = json.dumps(manifest).encode("utf-8")
            dst.writestr(name, data)
    other = lab.make_ctx(tmp_path / "elsewhere")
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(other, "archive.import", {"path": str(broken)})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert archive.PACK_VERSION in exc.value.text and "0.9.0" in exc.value.text
    assert lab.snapshot(other)["home"]["archives"] == []


def test_import_refuses_a_file_that_is_not_a_package(tmp_path):
    junk = Path(tmp_path) / "不是包.zip"
    junk.parent.mkdir(parents=True, exist_ok=True)
    junk.write_bytes(b"not a zip at all")
    ctx = lab.make_ctx(tmp_path / "elsewhere")
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.import", {"path": str(junk)})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert "zip" in exc.value.text


def test_import_into_a_taken_number_gets_the_next_one(tmp_path):
    """同一个编号已经被别的存档占着 → 往后排，绝不覆盖别人的档。"""
    ctx = two_archives(tmp_path)
    package = lab.records_dir_of(ctx) / "B1.zip"
    bridge.dispatch(ctx, "archive.export", {"id": "B1", "path": str(package)})
    bridge.dispatch(ctx, "archive.import", {"path": str(package)})     # B1 还在 → 变成 B3
    ids = [item["id"] for item in lab.snapshot(ctx)["home"]["archives"]]
    assert ids == ["B3", "B2", "B1"]
    records, record_num = archive.load_index(lab.records_dir_of(ctx))
    assert record_num == 3


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

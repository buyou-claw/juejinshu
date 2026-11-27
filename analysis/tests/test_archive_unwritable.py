# -*- coding: utf-8 -*-
"""票 11 · 存档目录不可写：明确中文提示 + **不丢当前局**。

判据（票面第 5 条）：写不下去的时候
* 错误码是 `ARCHIVE_FAILED`（`docs/03` §11 的登记码），文案是中文、说清「怎么办」；
* `phase` 不变、会话仍在内存里（游标 / 持仓 / 现金 / 成交一笔不少，还能继续推）；
* 盘上那条索引也不许被改坏（写盘是原子的）。

做法：让 `domain/archive._write_bytes` 抛 `OSError`（票面允许 monkeypatch）——
比 `chmod` 可靠：Windows 上「只读目录」对属主并不生效，用它测出来的绿是假的。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import archive
from juejinshu.kernel import bridge

import archive_lab as lab

pytestmark = pytest.mark.kernel


def freeze(monkeypatch) -> list[str]:
    """把「写盘」这一步钉死成 `OSError`（目录只读 / 权限不足 / 盘满 都是同一个形状）。"""
    calls: list[str] = []

    def boom(path, payload):                       # noqa: ARG001 — 只要签名对得上
        calls.append(str(path))
        raise OSError(13, "拒绝访问")

    monkeypatch.setattr(archive, "_write_bytes", boom)
    return calls


def test_save_into_an_unwritable_directory_keeps_the_session(tmp_path, monkeypatch):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, hide_name=False)
    lab.advance(ctx, 6)
    lab.session_of(ctx).submit_order("buy", 100, None, reason="突破买入")
    lab.advance(ctx, 2)
    session = lab.session_of(ctx)
    before = (session.cursor, session.long.qty, session.cash, len(session.trades))
    phase_before = lab.snapshot(ctx)["phase"]

    calls = freeze(monkeypatch)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.save", {})

    assert exc.value.code == "ARCHIVE_FAILED"
    text = exc.value.text
    assert "存档" in text and "这一局还在" in text       # 中文 + 说清「没丢局」
    assert calls, "应当至少尝试写一次"
    assert not (lab.records_dir_of(ctx) / "history.ini").exists()

    # 当前局一点没动：还在训练中，游标/持仓/现金/成交全在
    assert lab.snapshot(ctx)["phase"] == phase_before == "training"
    assert lab.session_of(ctx).opened is True
    after = (session.cursor, session.long.qty, session.cash, len(session.trades))
    assert after == before
    # 还能继续推（不是「卡死在一个半成品状态」）
    lab.advance(ctx, 1)
    assert lab.session_of(ctx).cursor == before[0] + 1


def test_a_failed_save_does_not_corrupt_the_older_archives(tmp_path, monkeypatch):
    """写失败不该把已有存档读坏：盘上那份还是原来的内容。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    lab.advance(ctx, 2)
    before = lab.snapshot(ctx)["home"]["archives"]
    ini_before = (lab.records_dir_of(ctx) / "history.ini").read_bytes()

    freeze(monkeypatch)
    with pytest.raises(KernelError):
        bridge.dispatch(ctx, "archive.save", {})

    assert lab.snapshot(ctx)["home"]["archives"] == before
    assert (lab.records_dir_of(ctx) / "history.ini").read_bytes() == ini_before


def test_delete_into_an_unwritable_directory_keeps_the_archive(tmp_path, monkeypatch):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    assert [item["id"] for item in lab.snapshot(ctx)["home"]["archives"]] == ["B1"]

    bridge.dispatch(ctx, "archive.delete", {"id": "B1"})
    freeze(monkeypatch)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.delete", {"id": "B1", "confirm": True})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert "文件还在" in exc.value.text
    assert [item["id"] for item in lab.snapshot(ctx)["home"]["archives"]] == ["B1"]


def test_export_into_an_unwritable_target_says_so(tmp_path, monkeypatch):
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    bridge.dispatch(ctx, "archive.save", {})
    freeze(monkeypatch)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.export", {"id": "B1"})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert "导出" in exc.value.text


def test_a_real_read_only_directory_is_also_handled(tmp_path):
    """真·只读场景（records 路径上摆了一个同名**文件**）：同一个 `OSError` 出口。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx)
    records = lab.records_dir_of(ctx)
    records.parent.mkdir(parents=True, exist_ok=True)
    records.write_text("我不是目录", encoding="utf-8")
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "archive.save", {})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert "这一局还在" in exc.value.text
    assert lab.snapshot(ctx)["phase"] == "training"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

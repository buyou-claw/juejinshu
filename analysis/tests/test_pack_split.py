# -*- coding: utf-8 -*-
"""数据包分卷（`tools/pack_split.py`，票 11）：切片 / 清单 / 合并说明 / **真的合并验一次**。

判据落在外部可观察的东西上：

* 片段按顺序拼接**逐字节等于原包**（切片只是按字节切，不带头不加尾）；
* 三份清单里的每卷摘要与整包摘要都对得上，且 `.parts.sha256` 是 `sha256sum` 认的格式；
* `--verify` **真的合并一遍**再比 sha256（不是只写文档）；坏一卷就红；
* 单卷超过 GitHub 的 2 GiB 上限时**切片之前**就拒（别等写到一半）；
* 同一份包切两次，三份清单逐字节相同（清单里不写时间戳）。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from tools import pack_split

pytestmark = pytest.mark.domain

GIB = 1024 ** 3


def _fake_pack(tmp_path: Path, size: int = 40_003) -> Path:
    """造一个「包」：内容是确定的字节流 + 一个 `sha256sum` 兼容的侧车（分卷不解析包）。"""
    path = tmp_path / "demo.jjspack"
    payload = bytes((index * 37 + 11) & 0xFF for index in range(size))
    path.write_bytes(payload)
    path.with_name(path.name + ".sha256").write_text(
        "%s  %s\n" % (hashlib.sha256(payload).hexdigest(), path.name), encoding="utf-8")
    return path


def _parts(pack: Path) -> list[Path]:
    return sorted(pack.parent.glob(pack.name + ".[0-9][0-9][0-9]"))


# ---------------------------------------------------------------- 切

def test_split_cuts_the_pack_into_equal_parts(tmp_path):
    """5 份 ≈ 等长（前几份各多 1 B），拼起来的字节等于原包。"""
    pack = _fake_pack(tmp_path)
    assert pack_split.main(["--pack", str(pack)]) == 0
    parts = _parts(pack)
    assert len(parts) == pack_split.DEFAULT_PARTS
    sizes = [part.stat().st_size for part in parts]
    assert sum(sizes) == pack.stat().st_size
    assert max(sizes) - min(sizes) <= 1
    assert b"".join(part.read_bytes() for part in parts) == pack.read_bytes()


def test_manifest_has_every_digest_and_sha256sum_lines(tmp_path):
    """清单三件：JSON（每卷 + 整包）、`.sha256`（每卷一行）、`.txt`（合并说明）。"""
    pack = _fake_pack(tmp_path)
    assert pack_split.main(["--pack", str(pack), "--parts", "3"]) == 0
    manifest = json.loads((tmp_path / (pack.name + ".parts.json")).read_text(encoding="utf-8"))
    assert manifest["schema"] == pack_split.SCHEMA
    assert manifest["bytes"] == pack.stat().st_size
    assert manifest["sha256"] == hashlib.sha256(pack.read_bytes()).hexdigest()
    assert manifest["sidecar_sha256"] == manifest["sha256"]
    assert [part["name"] for part in manifest["parts"]] == [p.name for p in _parts(pack)]

    lines = (tmp_path / (pack.name + ".parts.sha256")).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    for line, part in zip(lines, manifest["parts"]):
        digest, name = line.split("  ")
        assert digest == part["sha256"] and name == part["name"]
        assert hashlib.sha256((tmp_path / name).read_bytes()).hexdigest() == digest

    text = (tmp_path / (pack.name + ".parts.txt")).read_text(encoding="utf-8")
    assert "copy /b" in text and "cat " in text and manifest["sha256"] in text


def test_split_is_deterministic(tmp_path):
    """同一份包切两次（两个目录），三份清单逐字节相同 —— 清单里没有时间戳。"""
    pack = _fake_pack(tmp_path)
    first, second = tmp_path / "a", tmp_path / "b"
    assert pack_split.main(["--pack", str(pack), "--out-dir", str(first)]) == 0
    assert pack_split.main(["--pack", str(pack), "--out-dir", str(second)]) == 0
    for suffix in (".parts.json", ".parts.sha256", ".parts.txt"):
        assert (first / (pack.name + suffix)).read_bytes() == \
            (second / (pack.name + suffix)).read_bytes()


def test_split_refuses_a_part_over_the_github_limit(tmp_path):
    """单卷 > 2 GiB 时在**切片之前**就拒（GitHub Releases 收不下）；显式 `--allow-large` 才放。"""
    pack = tmp_path / "big.jjspack"
    with open(pack, "wb") as handle:
        handle.truncate(3 * GIB)                          # 稀疏文件，不真占 3 GiB
    assert pack_split.main(["--pack", str(pack), "--parts", "1"]) == pack_split.EXIT_USAGE
    assert not _parts(pack), "拒了却已经把片段写出来了"


def test_plan_parts_rounds_the_last_part(tmp_path):
    assert pack_split.plan_parts(10, 3, None) == [4, 3, 3]
    assert pack_split.plan_parts(9, 3, None) == [3, 3, 3]
    assert pack_split.plan_parts(10, None, 4) == [4, 4, 2]
    assert pack_split.parse_size("1.5GiB") == int(1.5 * GIB)
    assert pack_split.parse_size("1536MiB") == 1536 * 1024 ** 2
    with pytest.raises(ValueError):
        pack_split.parse_size("三兆")


# ---------------------------------------------------------------- 合

def test_verify_really_merges_and_matches(tmp_path, capsys):
    """`--split --verify`：切完把片段真拼一遍，整包 sha256 与清单、与侧车同一条链。"""
    pack = _fake_pack(tmp_path)
    capsys.readouterr()
    assert pack_split.main(["--pack", str(pack), "--split", "--verify"]) == 0
    text = capsys.readouterr().out
    assert "一致" in text and "合并验证" in text
    assert not (tmp_path / (pack.name + ".mergecheck")).exists(), "验证的临时文件没删"


def test_verify_catches_one_corrupted_part(tmp_path, capsys):
    """切好之后改坏第二卷一个字节：`--verify` 只看盘上那份，逐卷摘要红、退出码 1。"""
    pack = _fake_pack(tmp_path)
    assert pack_split.main(["--pack", str(pack)]) == 0
    victim = _parts(pack)[1]
    raw = bytearray(victim.read_bytes())
    raw[7] ^= 0xFF
    victim.write_bytes(bytes(raw))
    capsys.readouterr()
    assert pack_split.main(["--pack", str(pack), "--verify"]) == pack_split.EXIT_MISMATCH
    assert "不一致" in capsys.readouterr().out


def test_merge_rebuilds_the_pack_in_place(tmp_path):
    """`--merge`：按清单顺序拼回原包（逐字节相等），摘要是清单里那一个。"""
    pack = _fake_pack(tmp_path)
    before = pack.read_bytes()
    assert pack_split.main(["--pack", str(pack), "--parts", "4"]) == 0
    assert pack_split.main(["--merge", "--pack", str(pack), "--out", str(pack)]) == 0
    assert pack.read_bytes() == before


def test_merge_works_when_only_the_parts_and_manifest_exist(tmp_path):
    """发版场景：用户手上只有 5 卷 + 清单（没有包本体），`--merge` 要能把包拼出来。"""
    import shutil

    pack = _fake_pack(tmp_path)
    original = pack.read_bytes()
    assert pack_split.main(["--pack", str(pack), "--parts", "5"]) == 0
    deliver = tmp_path / "deliver"
    deliver.mkdir()
    for item in tmp_path.glob(pack.name + ".*"):
        shutil.copy2(item, deliver / item.name)
    pack.unlink()                                     # 只留片段与清单
    pack.with_name(pack.name + ".sha256").unlink()
    assert pack_split.main(["--merge", "--pack", str(deliver / pack.name),
                            "--out", str(deliver / pack.name)]) == 0
    assert (deliver / pack.name).read_bytes() == original


def test_merge_refuses_a_manifest_that_is_not_ours(tmp_path):
    pack = _fake_pack(tmp_path)
    (tmp_path / (pack.name + ".parts.json")).write_text("{\"schema\": \"other\"}",
                                                        encoding="utf-8")
    assert pack_split.main(["--merge", "--pack", str(pack), "--out",
                            str(tmp_path / "out.jjspack")]) == pack_split.EXIT_USAGE


def test_verify_flags_a_sidecar_that_disagrees_with_the_manifest(tmp_path, capsys):
    """侧车 `<pack>.sha256` 与清单的整包摘要不符：这条链断了就要红（不是只看片段）。"""
    pack = _fake_pack(tmp_path)
    assert pack_split.main(["--pack", str(pack)]) == 0
    capsys.readouterr()
    assert pack_split.main(["--pack", str(pack), "--verify"]) == 0
    pack.with_name(pack.name + ".sha256").write_text("%s  %s\n" % ("0" * 64, pack.name),
                                                     encoding="utf-8")
    capsys.readouterr()
    assert pack_split.main(["--pack", str(pack), "--verify"]) == pack_split.EXIT_MISMATCH
    assert "侧车" in capsys.readouterr().out


if __name__ == "__main__":                                # pragma: no cover - 手工单跑
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))

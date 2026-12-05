# -*- coding: utf-8 -*-
"""文档里的池子数字必须与生成物一致（`docs/05` §1「口径只有一个真值」）。

2026-11-28 那天 `2641` 从票 03 一路写进 `docs/08`，真实是 `2632`；ADR 的校正表又留着
`1041 / 135`（真实 `1025 / 126`）。三处互相矛盾，最后靠评审逐份读文档才发现 —— 数字有
唯一真值（`pool.json` 或现算的 `pool.codes()`），就该机械查。

这条判据只认「当前口径」的说法（`训练池 N 只` / `当前 N 只`）；历史粗测要标
「作废 / 粗测 / 校正 / →」才跳过，否则一样算错。
"""
from __future__ import annotations

import json

import pytest

from analysis import check_docs

pytestmark = pytest.mark.gate


def _docs(root, text: str, name: str = "08-规格.md") -> None:
    docs = root / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / name).write_text(text, encoding="utf-8")


def test_a_current_pool_claim_is_read(tmp_path):
    _docs(tmp_path, "| S1 | 训练池按分钟完整性过滤，2632 只 |\n")
    assert check_docs.pool_claims(tmp_path) == [("docs/08-规格.md", 1, 2632)]


def test_a_wrong_number_is_a_finding(tmp_path):
    _docs(tmp_path, "训练池 2641 只；\n")
    assert check_docs.pool_findings(tmp_path, 2632) == [("docs/08-规格.md", 1, 2641)]


def test_a_right_number_is_not_a_finding(tmp_path):
    _docs(tmp_path, "训练池 2632 只；\n")
    assert check_docs.pool_findings(tmp_path, 2632) == []


@pytest.mark.parametrize("marker", ["作废", "粗测", "校正", "对不上", "→"])
def test_a_line_marked_as_historical_is_skipped(tmp_path, marker):
    _docs(tmp_path, "训练池 2641 只 %s\n" % marker)
    assert check_docs.pool_findings(tmp_path, 2632) == []


def _artifact(root, pool: int, excluded: int) -> None:
    """造一份入库生成物（`analysis/pool-counts.json`）—— 第 12 条的真值只认这一份。"""
    path = root / "analysis"
    path.mkdir(parents=True, exist_ok=True)
    items = {"sh%06d" % (600000 + index): "minute_truncated" for index in range(excluded)}
    (path / "pool-counts.json").write_text(
        json.dumps({"pool": {"count": pool},
                    "excluded": {"count": excluded, "items": items}},
                   ensure_ascii=False), encoding="utf-8")


def test_current_pool_size_is_read_from_the_generated_file(tmp_path):
    """只数只认入库生成物：运行期 `cache/pool.json` 不是真值（票 02）。"""
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "pool.json").write_text(
        json.dumps({"codes": [{"code": "sh600004"}, {"code": "sz000001"}]}, ensure_ascii=False),
        encoding="utf-8")
    assert check_docs.pool_size(tmp_path) is None, "读不到生成物就是 None（由第 12 条报红指路）"
    _artifact(tmp_path, pool=3546, excluded=243)
    assert check_docs.pool_size(tmp_path) == 3546


def test_the_real_tree_agrees_with_the_real_pool():
    """真树上：所有「当前口径」的池子说法都等于真实池子数（算不出来时跳过）。"""
    expected = check_docs.pool_size(check_docs.ROOT)
    if expected is None:
        pytest.skip("这台机器上没有资源库，算不出真实池子数")
    assert check_docs.pool_findings(check_docs.ROOT, expected) == []


def test_a_wrong_excluded_number_is_a_finding(tmp_path):
    """「排除 N 只」对着生成物的 `excluded.count` 查（活库算不出这个数，只认生成物）。"""
    _artifact(tmp_path, pool=3546, excluded=2)
    _docs(tmp_path, "被排除的 1147 只不是坏了，是分钟不全；\n")
    assert check_docs.pool_excluded(tmp_path) == 2
    assert check_docs.pool_excluded_claims(tmp_path) == [("docs/08-规格.md", 1, 1147)]


def test_excluded_claims_skip_a_historical_line(tmp_path):
    _docs(tmp_path, "被排除的 1147 只（粗测，作废）\n")
    assert check_docs.pool_excluded_claims(tmp_path) == []

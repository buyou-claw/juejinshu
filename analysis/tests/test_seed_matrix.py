# -*- coding: utf-8 -*-
"""票 03：种子矩阵车道的判据（纯逻辑，`--lane fast` 与 `--lane teeth` 都跑）。

钉五件事：

1. **固定清单自己先要覆盖票面那几档**（<1 元 / 1–10 元 / 100+ / 1000+、含除权票、
   浅窗口与长窗口）—— 缺一档就是表坏了，不该等内核跑完才发现；
2. **一个 seed 一个判定**：内核抽到的假名/窗口根数必须就是清单里那一行 → 不一致就红，
   且**点名 seed**（随机 seed 撞红时说得出「复现跑哪个数」）；
3. **库/池变了与 seed 没被尊重是两件事**：前者是域的抽签变了，后者是内核没听 `JJS_SEED`；
4. **不许「重跑一次看看」**：每个 seed 只调用一次，红就是红（用假 runner 数调用次数）；
5. 缺资源库 → 跳过并说明，不制造假红。
"""
from __future__ import annotations

import pytest

from analysis import seed_matrix

pytestmark = pytest.mark.gate


def _case(**over) -> seed_matrix.SeedCase:
    base = dict(seed=1876, band="ge1000", window="long", span_days=313,
                symbol="sh600519", label="GP31801846", window_days=313, exrights=2,
                note="1000 元以上（茅台）")
    base.update(over)
    return seed_matrix.SeedCase(**base)


def _kernel(**over) -> dict:
    base = {"label": "GP31801846", "total": 313, "span_days": 313, "phase": "training",
            "index": 0}
    base.update(over)
    return base


def _domain(**over) -> dict:
    base = {"symbol": "sh600519", "label": "GP31801846", "window_days": 313,
            "price": 1655.28, "band": "ge1000", "exrights": 2}
    base.update(over)
    return base


# --------------------------------------------------------------------------- 固定清单的覆盖

def test_the_shipped_table_covers_every_band_window_and_ex_dividend():
    """票面那几档必须都在表里：四档价位 + 浅/长两档窗口 + 窗口内跨除权的票。"""
    assert seed_matrix.coverage_gaps(seed_matrix.CASES) == ()
    bands = {case.band for case in seed_matrix.CASES}
    assert bands >= {"lt1", "b1_10", "b100_1000", "ge1000"}
    assert any(case.window == "shallow" for case in seed_matrix.CASES)
    assert any(case.window == "long" for case in seed_matrix.CASES)
    assert any(case.exrights > 0 for case in seed_matrix.CASES), "一只跨除权的票都没有"
    assert len({case.seed for case in seed_matrix.CASES}) == len(seed_matrix.CASES), (
        "同一个 seed 在表里出现两次：矩阵的「N 个 seed」就是假的")
    assert len(seed_matrix.CASES) <= 12, "单跑要几分钟内：内核起一次约 0.7 s，别把矩阵堆成车道"


@pytest.mark.parametrize("drop,expect_word", [
    ("lt1", "lt1"),
    ("ge1000", "ge1000"),
])
def test_a_missing_price_band_is_named(drop, expect_word):
    cases = tuple(case for case in seed_matrix.CASES if case.band != drop)
    gaps = seed_matrix.coverage_gaps(cases)
    assert gaps, "少了一档却没报缺口"
    assert any(expect_word in gap for gap in gaps), gaps


def test_a_table_without_a_shallow_window_or_an_ex_dividend_name_is_named():
    shallow_only = tuple(case for case in seed_matrix.CASES if case.window != "long")
    assert any("long" in gap for gap in seed_matrix.coverage_gaps(shallow_only))
    no_ex = tuple(seed_matrix.SeedCase(**{**case.__dict__, "exrights": 0})
                  for case in seed_matrix.CASES)
    assert any("除权" in gap for gap in seed_matrix.coverage_gaps(no_ex))


# --------------------------------------------------------------------------- 一个 seed 一个判定

def test_a_seed_that_matches_the_table_is_green():
    ok, detail = seed_matrix.judge(_case(), kernel=_kernel(), domain=_domain())
    assert ok is True, detail
    assert "seed=1876" in detail, "绿的那一行也要说清是哪个 seed（报告是给人读的）"


def test_a_kernel_that_ignores_jjs_seed_is_red_and_names_the_seed():
    """2026-12-05 之前的现场：`JJS_SEED` 塞进了 env，门自己不读 → 每一跑都是另一局。"""
    ok, detail = seed_matrix.judge(_case(), kernel=_kernel(label="GP00000000"),
                                   domain=_domain())
    assert ok is False
    assert "seed=1876" in detail and "JJS_SEED" in detail, detail


def test_a_different_window_length_is_red_and_names_the_seed():
    ok, detail = seed_matrix.judge(_case(), kernel=_kernel(total=300), domain=_domain())
    assert ok is False and "seed=1876" in detail
    assert "313" in detail and "300" in detail, detail


def test_a_drifted_draw_is_reported_as_library_drift_not_as_a_broken_kernel():
    """库/池变了：域层自己抽到的就不是清单里那只票 —— 与「内核不听 seed」分开说。"""
    ok, detail = seed_matrix.judge(_case(), kernel=_kernel(label="GP99999999"),
                                   domain=_domain(symbol="sz000001", label="GP99999999",
                                                  band="b1_10"))
    assert ok is False
    assert "seed=1876" in detail
    assert "库" in detail and "sz000001" in detail, detail


def test_a_band_that_no_longer_holds_is_red_and_names_the_band():
    """反证用这一条：把某一行声明的价位档改坏，车道必须红并点名 seed（票面判据 4）。"""
    ok, detail = seed_matrix.judge(_case(band="lt1"), kernel=_kernel(), domain=_domain())
    assert ok is False and "seed=1876" in detail
    assert "lt1" in detail and "ge1000" in detail, detail


def test_a_kernel_that_never_came_up_is_red_and_names_the_seed():
    ok, detail = seed_matrix.judge(_case(), error="内核 30s 内没起来")
    assert ok is False and "seed=1876" in detail and "没起来" in detail


# --------------------------------------------------------------------------- 不许重跑

class _Counter:
    def __init__(self, red: set[int]):
        self.red = red
        self.calls: list[int] = []

    def __call__(self, case, **_kwargs):
        self.calls.append(case.seed)
        if case.seed in self.red:
            return {"error": "内核起不来（假现场）", "ms": 1}
        return {"kernel": _kernel(label=case.label, total=case.window_days,
                                  span_days=case.span_days),
                "domain": _domain(symbol=case.symbol, label=case.label,
                                  window_days=case.window_days, band=case.band,
                                  exrights=case.exrights),
                "ms": 1}


def test_each_seed_is_run_exactly_once_even_when_one_is_red():
    """「任一种子红就是真红，不许重跑一次看看」——这条用调用次数钉住，不是靠注释。"""
    counter = _Counter(red={seed_matrix.CASES[1].seed})
    report = seed_matrix.run_cases(seed_matrix.CASES, runner=counter, quiet=True)

    assert counter.calls == [case.seed for case in seed_matrix.CASES], (
        "每个 seed 只许跑一次、且按表里的顺序：%r" % (counter.calls,))
    assert report["ok"] is False and report["exit"] == 1
    assert report["summary"]["failed"] == 1
    assert report["summary"]["passed"] == len(seed_matrix.CASES) - 1
    red = [row for row in report["cases"] if not row["ok"]]
    assert len(red) == 1 and red[0]["seed"] == seed_matrix.CASES[1].seed
    assert "不许「重跑一次看看」" in report["policy"], report["policy"]


def test_the_report_shape_carries_the_seed_table(tmp_path):
    counter = _Counter(red=set())
    report = seed_matrix.run_cases(seed_matrix.CASES, runner=counter, quiet=True)
    row = report["cases"][0]
    for field in ("seed", "band", "window", "span_days", "expect", "kernel", "domain",
                  "ok", "detail", "ms"):
        assert field in row, "报告缺字段 %s" % field
    assert row["expect"]["label"] == seed_matrix.CASES[0].label
    assert row["kernel"]["label"] == seed_matrix.CASES[0].label
    assert report["summary"]["bands"] == sorted({case.band for case in seed_matrix.CASES})


# --------------------------------------------------------------------------- 缺库

def test_a_missing_library_skips_with_a_reason_and_does_not_fake_a_red(monkeypatch):
    """四跳都找不到库 → 跳过（票面 §4 口径）：说明 + 退 0，`cases` 空，不制造假红。"""
    monkeypatch.setattr(seed_matrix, "resolve_library",
                        lambda _explicit=None: (None, "四跳都没找到资源库"))
    report = seed_matrix.run(seed_matrix.CASES, lib=None, json_path=None, quiet=True)
    assert report["ok"] is True and report["exit"] == 0
    assert report["skipped"] is True and report["verdict"] == "skipped"
    assert "资源库" in report["reason"]
    assert report["cases"] == [], "跳过的跑不许留下半份 cases（那会被读成「跑过且绿」）"


def test_an_unusable_explicit_lib_is_an_environment_error_not_a_skip(tmp_path):
    """`--lib` 指错了地方是**人打错了**（退 2），不许静默变成一条绿（票面 §4 只放过「机器上没有库」）。"""
    report = seed_matrix.run(seed_matrix.CASES, lib=tmp_path / "没有这个库",
                             json_path=None, quiet=True)
    assert report["exit"] == 2 and report["verdict"] == "env"
    assert report["skipped"] is False
    assert "--lib" in report["reason"] and report["cases"] == []

# -*- coding: utf-8 -*-
"""票 03：一条真内核跑一次固定 seed，证明 `JJS_SEED` 真的钉住了那一局（L2，不碰浏览器）。

为什么要有这一条：种子矩阵车道是 N 个 seed × 一次内核（单跑几十秒），但「内核到底
听不听 `JJS_SEED`」一条用例就问得出来 —— 同一个 seed 起一次内核，比对域层算出来的
假名与窗口根数；换一个 seed 再起一次，证明**变的是 seed**、不是别的什么。

标 `kernel` + `requires_lib`：没有资源库的机器上跳过（缺库不是产品红）。
"""
from __future__ import annotations

import random

import pytest

from analysis import seed_matrix
from juejinshu.data.resource import ResourceLibrary
from juejinshu.domain import blind

from v1_golden import LIB_PATH, requires_lib

pytestmark = [requires_lib, pytest.mark.kernel]

#: 抓两只明显不同的局（不用矩阵里的 seed：矩阵那一行会因为换库而要重落基线，
#: 这条用例只问「内核听不听 seed」，不该跟着表一起漂）。
SEED_A, SEED_B, SPAN = 42, 43, 60


def _expected(seed: int, span: int = SPAN) -> tuple[str, int]:
    """域层算出来的那一局（假名 + 窗口根数）。"""
    pick = blind.pick(ResourceLibrary(LIB_PATH), span, random.Random(seed))
    return pick.label, pick.stop_index - pick.start_index + 1


def test_the_kernel_opens_the_window_the_seed_names():
    label, total = _expected(SEED_A)
    got = seed_matrix.open_kernel_session(seed=SEED_A, span_days=SPAN, lib=LIB_PATH)
    assert got["snapshot"]["phase"] == "training", got["snapshot"].get("phase")
    session = got["session"]
    assert session["symbol_label"] == label, (
        "内核抽到的假名与 seed=%d 算出来的那一局不同：`JJS_SEED` 没被传进去/没被读" % SEED_A)
    assert session["total"] == total
    assert session["span_days"] == SPAN


def test_another_seed_opens_another_window():
    label_a, _ = _expected(SEED_A)
    label_b, _ = _expected(SEED_B)
    assert label_a != label_b, "这两只 seed 抽到同一局了，用例就证明不了什么（换一只）"
    got = seed_matrix.open_kernel_session(seed=SEED_B, span_days=SPAN, lib=LIB_PATH)
    assert got["session"]["symbol_label"] == label_b

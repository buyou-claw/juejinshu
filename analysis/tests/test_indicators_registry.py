# -*- coding: utf-8 -*-
"""票 08 · 29 个指标的注册表与输出形状（`docs/04` §5、`docs/02` §1）。

判据：

* 29 个键、顺序、主图 6 / 副图 23（= UI 菜单顺序）；
* 每个指标 `compute()` 给 `{panel, series}`，**每条线长度 = 输入长度**；
* 前导 null 的个数 = 该参数需要的预热根数（抽样钉几个）；
* 参数可改且生效、越界值被夹回 v1 的 `(min,max)`；
* 均线色固定（`docs/02` §1：MA5/MA10/MA20 不随主题变），其余线条由界面配色。

逐指标的**数值**与 v1 现算对照在 `test_indicators_v1.py`。
"""
from __future__ import annotations

import math

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import indicators

from sample_bars import daily

pytestmark = pytest.mark.domain


# v1 `indicators.py:241-827` 的线条名（逐字），独立的规格表：算错/改名这里就红
LINES = {
    "MA": ("MA", "MA2", "MA3", "MA4", "MA5", "MA6"),
    "BOLL": ("MID", "UPPER", "LOWER"),
    "BBI": ("BBI",),
    "KTN": ("MID", "UP", "DN"),
    "EXPMA": ("EMA1", "EMA2"),
    "SAR": ("SAR",),
    "VOL": ("VOL", "MA1", "MA2", "MA3"),
    "MACD": ("DIF", "DEA", "MACD"),
    "KDJ": ("K", "D", "J"),
    "RSI": ("RSI1", "RSI2", "RSI3"),
    "BIAS": ("BIAS1", "BIAS2", "BIAS3"),
    "OBV": ("OBV", "MAOBV"),
    "WR": ("WR",),
    "CCI": ("CCI",),
    "PSY": ("PSY", "PSYMA"),
    "ROC": ("ROC", "ROCMA"),
    "MTM": ("MTM", "MTMMA"),
    "DPO": ("DPO", "DPOMA"),
    "ATR": ("TR", "ATR", "ATRMA"),
    "DMA": ("DDD", "AMA"),
    "TRIX": ("TRIX", "TRMA"),
    "VR": ("VR",),
    "EMV": ("EMV", "MAEMV"),
    "MFI": ("MFI",),
    "CR": ("CR",),
    "MASS": ("MASS",),
    "BRAR": ("BR", "AR"),
    "DMI": ("PDI", "MDI", "ADX", "ADXR"),
    "ASI": ("ASI", "ASIT"),
}

BARS = daily(320)


# ---------------------------------------------------------------- 注册表

def test_registry_has_the_29_keys_in_menu_order():
    assert indicators.ALL_KEYS == (
        "MA", "BOLL", "BBI", "KTN", "EXPMA", "SAR",
        "VOL", "MACD", "KDJ", "RSI", "BIAS", "OBV", "WR", "CCI", "PSY", "ROC", "MTM",
        "DPO", "ATR", "DMA", "TRIX", "VR", "EMV", "MFI", "CR", "MASS", "BRAR", "DMI", "ASI",
    )
    assert indicators.names() == list(indicators.ALL_KEYS)
    assert set(indicators.REG) == set(indicators.ALL_KEYS)
    assert set(LINES) == set(indicators.ALL_KEYS)


def test_panels_are_six_main_and_twenty_three_sub():
    assert len(indicators.MAIN_KEYS) == 6
    assert len(indicators.SUB_KEYS) == 23
    for key in indicators.MAIN_KEYS:
        assert indicators.panel_of(key) == "main", key
    for key in indicators.SUB_KEYS:
        assert indicators.panel_of(key) == "sub", key
    assert indicators.DEFAULT_MAIN == "MA" and indicators.DEFAULT_SUB == "MACD"


def test_default_params_come_from_the_docs_table():
    # docs/04 §5 逐字：MA(5,10,20,60,120,250) MACD(12,26,9) BBI 无参数 …
    assert indicators.defaults("MA") == {"N": 5, "N2": 10, "N3": 20, "N4": 60,
                                         "N5": 120, "N6": 250}
    assert indicators.defaults("MACD") == {"SHORT": 12, "LONG": 26, "M": 9}
    assert indicators.defaults("BBI") == {}
    assert indicators.defaults("SAR") == {"N": 4, "STEP": 2, "MAX": 20}
    for key in indicators.ALL_KEYS:
        assert indicators.defaults(key) or key == "BBI"


def test_unknown_key_is_a_bad_request():
    with pytest.raises(KernelError) as exc:
        indicators.compute("NOPE", BARS)
    assert exc.value.code == "BAD_REQUEST"


# ---------------------------------------------------------------- 每个指标的形状

@pytest.mark.parametrize("key", list(indicators.ALL_KEYS))
def test_every_indicator_returns_one_series_per_line_of_input_length(key):
    got = indicators.compute(key, BARS)
    assert got["panel"] == indicators.panel_of(key)
    series = got["series"]
    assert tuple(series) == LINES[key], key
    for name, values in series.items():
        assert len(values) == len(BARS), (key, name)
        assert all(v is None or (isinstance(v, float) and math.isfinite(v))
                   for v in values), (key, name)


@pytest.mark.parametrize("key", list(indicators.ALL_KEYS))
def test_every_indicator_produces_finite_values_on_a_long_series(key):
    """320 根够 6 条均线里最长的那条（250）预热：副图指标末值必须算得出来。"""
    got = indicators.compute(key, BARS)
    if key == "MA":
        # MA250 需要 250 根预热；末根一定在
        assert got["series"]["MA6"][-1] is not None
        assert got["series"]["MA6"][-251] is None
        return
    assert got["series"][LINES[key][0]][-1] is not None, key


def test_leading_nulls_follow_the_warmup_of_each_param():
    got = indicators.compute("MA", BARS, {"N": 5})
    assert got["series"]["MA"][:4] == [None] * 4
    assert got["series"]["MA"][4] is not None
    wr = indicators.compute("WR", BARS, {"N": 10})["series"]["WR"]
    assert wr[:9] == [None] * 9 and wr[9] is not None
    # MACD 的 EMA 从首根起算，没有前导 null
    macd = indicators.compute("MACD", BARS)["series"]
    assert macd["DIF"][0] is not None and macd["DEA"][0] is not None


def test_ma_plots_only_the_slots_with_a_positive_period():
    """v1：周期为 0 的槽位整条不画（6 个槽位 5/10/20/60/120/250 默认全开）。"""
    got = indicators.compute("MA", BARS, {"N": 5, "N2": 0, "N3": 20,
                                          "N4": 0, "N5": 0, "N6": 0})
    assert got["series"]["MA"][-1] is not None
    assert got["series"]["MA2"] == [None] * len(BARS)
    assert got["series"]["MA3"][-1] is not None


# ---------------------------------------------------------------- 参数

def test_params_are_clamped_to_the_v1_ranges():
    """`docs/04` §5 只给默认值；范围照 v1 的 `(key, default, min, max)`，越界夹回。"""
    got = indicators.compute("MA", BARS, {"N": 1})["series"]["MA"]
    assert got[0] is not None, "N 夹到 1：第一根就有值"
    got = indicators.compute("MA", BARS, {"N": 9999})["series"]["MA"]
    assert all(v is None for v in got), "N 夹到 500：320 根全不够"
    # j 型参数（STEP/MAX/M/P）按整数收：0 / 负数 → 夹到下界
    sar = indicators.compute("SAR", BARS, {"STEP": 0})
    assert sar["series"]["SAR"][-1] is not None


def test_changing_a_param_changes_the_output():
    base = indicators.compute("MA", BARS)["series"]["MA"]
    wider = indicators.compute("MA", BARS, {"N": 10})["series"]["MA"]
    assert base != wider
    macd = indicators.compute("MACD", BARS)["series"]["DIF"]
    faster = indicators.compute("MACD", BARS, {"SHORT": 6})["series"]["DIF"]
    assert macd != faster


def test_bad_param_name_is_ignored_not_fatal():
    got = indicators.compute("MACD", BARS, {"NOPE": 3, "M": 9})
    assert tuple(got["series"]) == LINES["MACD"]


def test_params_for_merges_overrides_and_drops_junk():
    got = indicators.params_for("KDJ", {"N": 5, "junk": 1})
    assert got == {"N": 5, "M1": 3, "M2": 3}
    assert indicators.params_for("KDJ", None) == indicators.defaults("KDJ")
    assert indicators.params_for("BBI", {"N": 3}) == {}


# ---------------------------------------------------------------- 颜色与副图

def test_ma_colors_are_the_three_fixed_ones_from_the_ui_spec():
    """`docs/02` §1：MA5 #f0b429 / MA10 #9b8cff / MA20 #4aa8ff，不随主题变。"""
    lines = indicators.REG["MA"]["lines"]
    assert [key for key, _color, _kind in lines][:3] == ["MA", "MA2", "MA3"]
    assert [color for _key, color, _kind in lines][:3] == ["#f0b429", "#9b8cff", "#4aa8ff"]
    assert all(color is None for _key, color, _kind in lines[3:])


def test_volume_and_macd_histogram_are_marked_as_bars_for_the_renderer():
    kinds = {key: {name: kind for name, _c, kind in spec["lines"]}
             for key, spec in indicators.REG.items()}
    assert kinds["VOL"]["VOL"] == "bar"
    assert kinds["MACD"]["MACD"] == "bar"
    assert kinds["MACD"]["DIF"] == "line"


def test_empty_input_gives_empty_series_not_an_error():
    got = indicators.compute("MACD", [])
    assert got["series"]["DIF"] == [] and got["panel"] == "sub"

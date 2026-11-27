"""控件编号常量（docs/02 §12 = docs/03 §6）：门与界面的共同契约。"""
from __future__ import annotations

import re

import pytest

from juejinshu.core import ids

pytestmark = pytest.mark.domain


def test_representative_ids_match_contract():
    assert ids.NAV_HOME == "nav.home"
    assert ids.NAV_BACK == "nav.back"
    assert ids.TRAIN_START == "train.start"
    assert ids.ORDER_BUY == "order.buy"
    assert ids.ORDER_COVER == "order.cover"
    assert ids.REPLAY_NEXT == "replay.next"
    assert ids.CHART_PERIOD_1M == "chart.period.1M"
    assert ids.CHART_PERIOD_5M == "chart.period.5m"
    assert ids.SETTLE_AGAIN == "settle.again"
    assert ids.CONFIRM_YES == "confirm.yes"
    assert ids.STATE_ERROR_RETRY == "state.error.retry"
    assert ids.THEME_COLOR_UP == "theme.color.up"
    assert ids.SETTINGS_FIELD_PREFIX == "settings.field."


def test_all_ids_are_dotted_and_unique():
    # §6 的「全小写点分」规则被表内自己的条目打破：`tools.trade_history`（下划线）、
    # `theme.fontScale`（驼峰）、`chart.period.1M`（大写 M）都是定稿编号，照抄。
    bad = [x for x in ids.ALL_IDS if not re.fullmatch(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+", x)]
    assert bad == []
    assert len(set(ids.ALL_IDS)) == len(ids.ALL_IDS)


def test_data_test_keys_present():
    assert ids.DATA_TEST_STATUS_PRICE == "status.price"
    assert ids.DATA_TEST_ACCOUNT_CASH == "account.cash"
    assert ids.DATA_TEST_SETTLE_RETURN == "settle.return"
    assert ids.DATA_TEST_HOME_WINRATE == "home.stat.winrate"
    assert "chart.bars" in ids.ALL_DATA_TEST


def test_chart_drawings_is_a_data_test_not_a_data_id():
    """`chart.drawings` 是**可读值钩子**（`data-test`），不是控件编号（评审 A10）。

    它以前被登记进 `docs/03` §6.1 的 `data-id` 表 —— 于是 `check_docs` 第 2 条
    （只比对 HTML 的 `data-id`）永远看不到这条登记，等于一段**不会被验的契约文本**；
    下一个人按 §6.1 去 DOM 里找 `[data-id="chart.drawings"]` 会找不到。
    """
    assert ids.DATA_TEST_CHART_DRAWINGS == "chart.drawings"
    assert "chart.drawings" in ids.ALL_DATA_TEST
    assert "chart.drawings" not in ids.ALL_IDS

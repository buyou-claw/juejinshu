"""`config.save()` 不许抹掉别人的段（票 08 的 `ui_state` 曾因此丢失）。

根因回归：`save()` 原本整文件覆盖，只写 Settings 的 15 项，把 `ui_state`（指标选择与参数）
一起删掉，表现为「改一次设置，重开内核指标回到默认」。
"""
from __future__ import annotations

import json
import sys

import pytest

sys.stdout.reconfigure(encoding="utf-8")

from juejinshu.core import config as core_config  # noqa: E402

pytestmark = pytest.mark.domain


def test_save_preserves_unknown_sections(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "schema": 1,
                "initial_cash": 123456.0,
                "ui_state": {"chart": {"main": "KDJ", "sub": "MACD", "params": {"MA": {"5": 9}}}},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    settings = core_config.load(path)
    assert settings.initial_cash == 123456.0

    settings = core_config.update(settings, {"initial_cash": 50000})
    core_config.save(settings, path)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["initial_cash"] == 50000
    assert data["ui_state"]["chart"]["main"] == "KDJ", "保存设置抹掉了界面状态段"
    assert data["ui_state"]["chart"]["params"]["MA"]["5"] == 9


def test_save_creates_file_when_missing(tmp_path):
    path = tmp_path / "config.json"
    core_config.save(core_config.Settings(), path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["initial_cash"] == 100000.0

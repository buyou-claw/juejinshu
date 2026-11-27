"""状态机：idle → training → reviewing → idle，训练中返回主界面要三选一二次确认。"""
from __future__ import annotations

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.core.state import IDLE, REVIEWING, TRAINING, StateMachine

pytestmark = pytest.mark.domain


def test_starts_idle():
    assert StateMachine().phase == IDLE


def test_start_then_finish_then_home():
    sm = StateMachine()
    assert sm.start() == TRAINING
    assert sm.phase == TRAINING
    assert sm.finish() == REVIEWING
    assert sm.phase == REVIEWING
    assert sm.back_home()["phase"] == IDLE
    assert sm.phase == IDLE


def test_start_rejected_when_not_idle():
    sm = StateMachine()
    sm.start()
    with pytest.raises(KernelError) as exc:
        sm.start()
    assert exc.value.code == "BAD_PHASE"
    assert exc.value.text  # 中文提示，界面直接显示


def test_leaving_training_needs_second_confirmation_with_three_choices():
    sm = StateMachine()
    sm.start()
    req = sm.back_home()
    assert req["need_confirm"] is True
    assert req["choices"] == ["settle", "abandon", "continue"]
    assert req["text"]
    # 只问不动：状态没被这次请求改掉
    assert sm.phase == TRAINING


@pytest.mark.parametrize(
    "choice,expected",
    [("settle", REVIEWING), ("abandon", IDLE), ("continue", TRAINING)],
)
def test_confirm_three_choices(choice, expected):
    sm = StateMachine()
    sm.start()
    sm.back_home()
    assert sm.confirm(choice) == expected
    assert sm.phase == expected


def test_unknown_choice_is_kernel_error():
    sm = StateMachine()
    sm.start()
    with pytest.raises(KernelError) as exc:
        sm.confirm("maybe")
    assert exc.value.code == "BAD_CHOICE"
    assert sm.phase == TRAINING


def test_confirm_outside_training_is_bad_phase():
    with pytest.raises(KernelError) as exc:
        StateMachine().confirm("continue")
    assert exc.value.code == "BAD_PHASE"


def test_phase_is_read_only():
    sm = StateMachine()
    with pytest.raises(AttributeError):
        sm.phase = TRAINING  # type: ignore[misc]

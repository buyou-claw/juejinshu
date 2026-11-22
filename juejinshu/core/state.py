"""状态机：`idle → training → reviewing → idle`（`docs/03` §2）。

训练中回主界面要**二次确认**，三选一：结算 / 放弃 / 继续（票 04 的命令接它）。
状态机只表示「在哪一屏」，不碰交易与统计。
"""
from __future__ import annotations

from .errors import KernelError

IDLE = "idle"
TRAINING = "training"
REVIEWING = "reviewing"
PHASES = (IDLE, TRAINING, REVIEWING)

# 训练中请求回主界面时给界面的三个选项（顺序即界面顺序）
CONFIRM_CHOICES = ("settle", "abandon", "continue")
CONFIRM_TEXT = "这一局还没结束：结算 / 放弃 / 继续训练？"


class StateMachine:
    """三相状态机。`phase` 只读；流转一律走方法，失败抛 `KernelError`。"""

    def __init__(self, phase: str = IDLE) -> None:
        if phase not in PHASES:
            raise KernelError("BAD_PHASE", f"未知状态：{phase}")
        self._phase = phase

    @property
    def phase(self) -> str:
        return self._phase

    # -- 流转 -------------------------------------------------------
    def start(self) -> str:
        """开局：只在 idle 可用。"""
        if self._phase != IDLE:
            raise KernelError("BAD_PHASE", "已经在一局里了，先结束或放弃这一局")
        self._phase = TRAINING
        return self._phase

    def finish(self) -> str:
        """结束训练：training → reviewing（结算写存档在票 09）。"""
        if self._phase != TRAINING:
            raise KernelError("BAD_PHASE", "当前没有在训练")
        self._phase = REVIEWING
        return self._phase

    def review(self) -> str:
        """读档进复盘（票 02）：`idle → reviewing`。

        复盘态**可以从存档重新进入**，不再只属于「刚结算的那一局」（`adr/0011`）：
        已经在 `reviewing` 时再读一条档（同一条或另一条）保持不变，所以连开两次是幂等的。
        训练中不走这条路（先结束或放弃），`training → reviewing` 只有 `finish()` 一条。
        """
        if self._phase == TRAINING:
            raise KernelError("BAD_PHASE", "正在训练中；先结束或放弃这一局，再看存档")
        self._phase = REVIEWING
        return self._phase

    def back_home(self) -> dict:
        """请求回主界面。

        训练中**只问不动**：返回三选一让界面弹确认框；复盘态与空闲态直接回 idle。
        """
        if self._phase == TRAINING:
            return {
                "need_confirm": True,
                "choices": list(CONFIRM_CHOICES),
                "text": CONFIRM_TEXT,
                "phase": self._phase,
            }
        self._phase = IDLE
        return {"need_confirm": False, "choices": [], "text": "", "phase": self._phase}

    def confirm(self, choice: str) -> str:
        """确认二次选择：`settle` → 复盘，`abandon` → 空闲，`continue` → 训练中。"""
        if self._phase != TRAINING:
            raise KernelError("BAD_PHASE", "没有等待确认的操作")
        if choice not in CONFIRM_CHOICES:
            raise KernelError("BAD_CHOICE", f"无效的选择：{choice}")
        if choice == "settle":
            self._phase = REVIEWING
        elif choice == "abandon":
            self._phase = IDLE
        # continue：留在 training
        return self._phase

    def reset(self) -> str:
        """回到空闲（存档导出/导入这类不改变训练的操作后由票 11 用）。"""
        self._phase = IDLE
        return self._phase

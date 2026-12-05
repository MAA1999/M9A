"""均衡刷材料任务结束时清除跨任务存活的顺延状态。"""

from __future__ import annotations

import sys
from typing import Any

from maa.agent.agent_server import AgentServer
from maa.event_sink import NotificationType
from maa.tasker import Tasker, TaskerEventSink
from utils import logger

# 均衡刷材料任务的 entry 名（tasks/BalancedFarming.json）
BALANCED_FARMING_ENTRY = "BalancedFarming"


def _planner() -> Any:
    """优先取任一已加载模块中的 planner，避免重复注册动作。"""
    for name in ("custom.action.balanced_fallback", "agent.custom.action.balanced_fallback"):
        module = sys.modules.get(name)
        if module is not None:
            return module.planner()
    from custom.action.balanced_fallback import planner as _p

    return _p()


@AgentServer.tasker_sink()
class BalancedStateCleanup(TaskerEventSink):
    """均衡刷材料任务结束（成功或失败）时，清掉模块级顺延状态。"""

    def on_tasker_task(
        self,
        tasker: Tasker,
        noti_type: NotificationType,
        detail: TaskerEventSink.TaskerTaskDetail,
    ):
        if detail.entry != BALANCED_FARMING_ENTRY:
            return
        if noti_type not in (NotificationType.Succeeded, NotificationType.Failed):
            return

        state = _planner()
        # planner 停用时也要清除本次任务的 UID。
        state.account_id = ""
        if not state.active:
            return

        state.active = False
        state.current_stage = ""
        state.lookup_started_at = 0.0
        state.swipe_count = 0
        logger.debug(f"均衡刷材料任务结束（{noti_type.name}），已清理顺延状态")


__all__ = ["BalancedStateCleanup"]

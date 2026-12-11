"""均衡刷材料入口：确认游戏内 UID、检查停用，并为本任务启用顺延识别。

账号 UID 由主页 `RecordId` 节点读取并缓存（见 `general.json` 的 `NavigateHome`），
本模块不再自己采样。
"""

from __future__ import annotations

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils import logger
from utils.balanced_state import STAGE_TEXT_ROI, is_task_skipped

from .record_id import RecordID

# pipeline 节点名
ENTRY_NODE = "BF_Entry"
SKIPPED_NODE = "BF_Skipped"
PLAN_NODE = "BF_Plan"

# 统一的回主界面链（general.json），末尾会跑 `RecordId` 并把 UID 写进缓存。
HOME_ENTRY = "NavigateHome"

# 原版共享的两个扫描尾节点（`combat.json`）：它们的 `on_error` 只在均衡任务里
# 指向 `StageLookupTimeout`，其它作战任务保持原版行为。
SCAN_TAIL_LEFT_NODE = "SwipeLeftForStageList"
SCAN_TAIL_RIGHT_NODE = "SwipeRightForStageList"


def current_uid() -> str:
    """当前缓存的游戏内 UID（`RecordId` 未跑过时为空）。"""
    return RecordID.current_account_id()


@AgentServer.custom_action("BalancedTaskEntry")
class BalancedTaskEntry(CustomAction):
    """确认游戏内 UID 后检查停用记录，再进入收尾或规划。"""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        # 仅本任务启用自定义识别和扫描失败出口。目标、最左与落盘前复核共用 ROI。
        context.override_pipeline(
            {
                "StageLookupBudget": {"enabled": True},
                "StageLookupFarLeft": {"enabled": True},
                "TargetStageName_OCR": {"recognition": {"param": {"roi": list(STAGE_TEXT_ROI)}}},
                SCAN_TAIL_LEFT_NODE: {"on_error": ["StageLookupTimeout"]},
                SCAN_TAIL_RIGHT_NODE: {"on_error": ["StageLookupTimeout"]},
            }
        )

        uid = current_uid()
        if not uid:
            # 缓存在非主页画面也可能为空；回主页一次让 `RecordId` 读取并缓存。
            detail = context.run_task(HOME_ENTRY)
            if detail is None or detail.status.failed:
                logger.warning("读取游戏内 UID 前未能回到主界面，按账号未知处理")
            uid = current_uid()

        from .balanced_fallback import planner

        state = planner()
        if not uid:
            logger.warning(
                "未能读取游戏内 UID，本次按「没有任何历史记录」处理：照常刷取并自动顺延，"
                "但本次产生的关卡记录与停用标记不会保存，且不启用「库存保持」"
            )
            state.account_id = ""
            context.override_pipeline(
                {"BF_Plan": {"action": {"param": {"custom_action_param": {"depot_disabled": True}}}}}
            )
            context.override_next(ENTRY_NODE, [PLAN_NODE])
            return CustomAction.RunResult(success=True)

        state.account_id = uid
        if is_task_skipped(uid):
            logger.warning(
                f"账号 {uid} 此前所有参与材料的候选关卡都不可用，本次跳过均衡刷材料任务。"
                f"若主线进度已推进，请在 GUI 勾选「重置记录」后重跑一次以解除"
            )
            context.override_next(ENTRY_NODE, [SKIPPED_NODE])
            return CustomAction.RunResult(success=True)

        context.override_next(ENTRY_NODE, [PLAN_NODE])
        return CustomAction.RunResult(success=True)

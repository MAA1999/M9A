"""先处理显式重置，再采样主页 UID 并检查停用。见 docs/zh_cn/develop/balanced-farming.md。"""

from __future__ import annotations

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils import logger
from utils.balanced_state import (
    STAGE_TEXT_ROI,
    clear_all,
    current_uid,
    is_task_skipped,
    set_task_skipped,
)
from utils.debug_screenshot import save_debug_screenshot
from utils.params import parse_params
from utils.uid_sampler import sample_uid

# pipeline 节点名
ENTRY_NODE = "BF_Entry"
RESET_NODE = "BF_ResetRecords"
SKIPPED_NODE = "BF_Skipped"
PLAN_NODE = "BF_Plan"

# 原版共享的两个扫描尾节点（`combat.json`）：它们的 `on_error` 只在均衡任务里
# 指向 `StageLookupTimeout`，其它作战任务保持原版行为。
SCAN_TAIL_LEFT_NODE = "SwipeLeftForStageList"
SCAN_TAIL_RIGHT_NODE = "SwipeRightForStageList"


def _bool_param(value: object, default: bool = False) -> bool:
    """把 GUI 传下来的开关值解析成布尔（true/false/"true"/"1" 都认）。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on")


@AgentServer.custom_action("BalancedResetRecords")
class BalancedResetRecords(CustomAction):
    """`reset_stage_records` 为真时，清空所有账号的关卡不可用记录与停用标记。"""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        params = parse_params(argv.custom_action_param)
        if not _bool_param(params.get("reset_stage_records")):
            logger.debug("未勾选「重置全部记录」，保留已有的关卡记录与停用标记")
            context.override_next(RESET_NODE, [ENTRY_NODE])
            return CustomAction.RunResult(success=True)

        if clear_all():
            logger.info("已清空所有逻辑账号的关卡不可用记录与均衡停用标记")
        else:
            logger.error("清空关卡记录失败（文件不可写），记录与停用标记保持原样")
            return CustomAction.RunResult(success=False)
        context.override_next(RESET_NODE, [ENTRY_NODE])
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("BalancedTaskEntry")
class BalancedTaskEntry(CustomAction):
    """确认主页 UID 后检查停用记录，再进入收尾或规划。"""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        parse_params(argv.custom_action_param)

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

        # 即使缓存已有值，也先回主页，再由连续采样确认本次任务的账号。
        _ensure_uid(context)

        uid = sample_uid(context)
        if uid:
            _remember_uid(uid)
        else:
            # 清除可能来自单次 OCR 的未确认缓存。
            _remember_uid("")

        from .balanced_fallback import planner

        state = planner()

        # 未确认 UID 时，禁用库存保持以防下游重新绑定账号，保留任务内顺延。
        if not uid:
            logger.warning(
                "未能读取游戏内 UID，本次按「没有任何历史记录」处理：照常刷取并自动顺延，"
                "但本次产生的记录不会保存，且不启用「库存保持」"
            )
            save_debug_screenshot(context, "no_uid")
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


def _remember_uid(uid: str) -> None:
    """更新或清空已加载的 `RecordID` 缓存，避免重复注册自定义动作。"""
    import sys

    for name in ("agent.custom.action.record_id", "custom.action.record_id"):
        module = sys.modules.get(name)
        if module is None:
            continue
        record_id = getattr(module, "RecordID", None)
        if record_id is None:
            continue
        record_id.global_id = uid
        if uid:
            logger.debug(f"采样得到的 UID 已写入 RecordID 缓存: {uid}")
        else:
            logger.debug("采样未确认 UID，已清空 RecordID 缓存")
        return


def _ensure_uid(context: Context) -> None:
    """先尝试回主页，再检查 `RecordId`。账号归属由调用方采样确认。"""
    # 延迟导入以避免与库存保持动作循环依赖。
    from .depot_maintain import HOME_ENTRY, ensure_account_id

    detail = context.run_task(HOME_ENTRY)
    if detail is None or detail.status.failed:
        logger.warning("采样 UID 前未能回到主界面，采样可能读到空画面")

    if ensure_account_id(context) and current_uid():
        logger.info(f"已通过主页 OCR 读到游戏内 UID: {current_uid()}")
    else:
        logger.warning(
            "未能读到游戏内 UID（回主页 + RecordId 都没拿到）。"
            "如果你在多账号间切换，建议确认主页能正常显示账号信息后再跑"
        )


@AgentServer.custom_action("BalancedTaskUnskip")
class BalancedTaskUnskip(CustomAction):
    """仅清除当前 UID 的停用标记，保留该账号的关卡记录。"""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        parse_params(argv.custom_action_param)
        account_id = current_uid()
        if not account_id:
            logger.error("未读到游戏内 UID，无法确定要清除哪个账号的停用标记")
            return CustomAction.RunResult(success=False)
        if set_task_skipped(account_id, False):
            logger.info(f"已清除逻辑账号 {account_id} 的「跳过均衡刷材料任务」标记")
        else:
            logger.error("清除停用标记失败（文件不可写），标记保持原样")
            return CustomAction.RunResult(success=False)
        context.override_next(ENTRY_NODE, [PLAN_NODE])
        return CustomAction.RunResult(success=True)

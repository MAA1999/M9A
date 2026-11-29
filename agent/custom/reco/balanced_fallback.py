"""均衡选关的预算与最左识别。见 docs/zh_cn/develop/balanced-farming.md。"""

from __future__ import annotations

from typing import Any

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition
from maa.define import RectType
from utils.balanced_state import STAGE_TEXT_ROI
from utils.logger import logger


def _planner() -> Any:
    """按两个导入名复用已加载的 planner，避免状态分叉和重复注册。"""
    import sys

    for name in (
        "custom.action.balanced_fallback",
        "agent.custom.action.balanced_fallback",
    ):
        module = sys.modules.get(name)
        if module is not None:
            return module.planner()

    from custom.action.balanced_fallback import planner as _p

    return _p()


@AgentServer.custom_recognition("StageLookupBudget")
class StageLookupBudget(CustomRecognition):
    """仅在均衡顺延激活且单关总预算耗尽时命中。"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | RectType | None:
        state = _planner()
        if not state.active:
            return None

        # 扫描尾节点每次检查预算时计数，供超时日志使用。
        state.note_swipe()

        if not state.budget_exceeded():
            return None

        logger.warning(
            f"寻找关卡 {state.current_stage} 超过 {state.lookup_budget_ms // 1000} 秒预算，"
            f"判定为找不到（已滑动 {state.swipe_count} 次）"
        )
        return CustomRecognition.AnalyzeResult(
            box=[0, 0, 0, 0],
            detail={
                "node": "StageLookupBudget",
                "stage": state.current_stage,
                "swipes": state.swipe_count,
            },
        )


@AgentServer.custom_recognition("StageLookupFarLeft")
class StageLookupFarLeft(CustomRecognition):
    """确认本次扫描找到了本章第一关，供超时处理复核。"""

    # 与入口的 TargetStageName_OCR 共用范围，以免漏掉同屏目标后误记关卡不可用。
    _ROI = STAGE_TEXT_ROI

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | RectType | None:
        state = _planner()
        if not state.active:
            return None

        box = self._find_first_stage(context, argv)
        if box is None:
            return None

        state.note_reached_far_left()
        logger.debug(f"扫描已到本章第一关（关卡 {state.current_stage} 未找到）")
        return CustomRecognition.AnalyzeResult(box=box, detail={"node": "StageLookupFarLeft"})

    def _find_first_stage(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> RectType | None:
        """复用目标识别的颜色过滤及 `TheFarLeftOfStageList` 的 `^01` 判定。"""
        from .general import filter_by_color

        processed = filter_by_color(argv.image)

        try:
            node = "TheFarLeftOfStageList"
            detail = context.run_recognition(
                node,
                processed,
                {node: {"recognition": {"param": {"roi": self._ROI}}}},
            )
        except (AttributeError, TypeError) as exc:
            # 接口错误需要抛出，避免误当成未命中。
            logger.exception(f"StageLookupFarLeft 无法调用识别接口（这是程序错误，不是识别失败）: {exc}")
            raise
        except Exception as exc:  # noqa: BLE001 - 单帧识别失败只表示「没到最左」
            logger.warning(f"StageLookupFarLeft 识别失败（本次跳过）: {exc}")
            return None

        return detail.box if detail and detail.hit else None

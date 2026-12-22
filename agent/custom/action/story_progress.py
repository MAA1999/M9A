"""读取名片详情页「你在哪一幕？」主线进度的自定义动作。"""

from __future__ import annotations

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from maa.define import RecognitionDetail
from utils.logger import logger
from utils.maa_types import iter_details, ocr_text
from utils.story_progress import parse_story_progress, set_current_progress

PROGRESS_VALUE_NODE = "BF_StoryProgressValue"


def _extract_progress_text(detail: RecognitionDetail | None) -> str:
    """从 And 组合识别或单 OCR 识别结果中取出进度文本。"""
    if detail is None or not detail.hit:
        return ""
    for part in iter_details(detail):
        if part.name == PROGRESS_VALUE_NODE:
            text = ocr_text(part).strip()
            if text:
                return text
    return ocr_text(detail).strip()


@AgentServer.custom_action("RecordStoryProgress")
class RecordStoryProgress(CustomAction):
    """解析并缓存当前账号的主线进度；解析失败时仅告警并放行，避免阻塞刷取。"""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        text = _extract_progress_text(argv.reco_detail)
        progress = parse_story_progress(text)
        if progress is None:
            logger.warning(f"未能从名片详情页解析主线进度（识别文本: {text!r}），本次沿用推荐关卡")
            return CustomAction.RunResult(success=True)

        set_current_progress(progress)
        logger.info(f"当前主线进度: {progress[0]}-{progress[1]}（原文: {text}）")
        return CustomAction.RunResult(success=True)

import re

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition
from utils.logger import logger
from utils.maa_types import is_hit, ocr_text
from utils.params import parse_params

_STREAK_PATTERN = re.compile(r"当前胜场记录为\s*(\d+)")
_STREAK_ROI = (700, 400, 260, 70)


@AgentServer.custom_recognition("CCQStreakJudge")
class CCQStreakJudge(CustomRecognition):
    """判读第二结算页的「当前胜场记录为 N」并决定是否停止。

    参数格式：
    {
        "target_enabled": false,
        "target_streak": 0,
        "max_battles": 1
    }

    - target_enabled 为真且 N == target_streak → 停止，日志「已停止在 N 连胜」
    - target_enabled 为真且 N > target_streak → 停止，日志「暂停到目标连胜失败」
    - 未触发目标时，本次胜场数 >= max_battles（>0 才判定） → 停止，日志「已完成 N 连胜」
    每局都会先打一条：「当前连胜 N，本次连胜 M」。

    返回 AnalyzeResult（命中）表示要停止，调用方 next 为点击「暂时离开」；返回 None 表示继续战斗。
    """

    _task_id: int | None = None
    _wins: int = 0

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | None:
        try:
            params = parse_params(argv.custom_recognition_param)
        except ValueError as e:
            logger.error(f"CCQStreakJudge: {e}")
            return None

        target_enabled = bool(params.get("target_enabled", False))
        target_streak = self._to_int(params.get("target_streak", 0))
        max_battles = self._to_int(params.get("max_battles", 1))

        ocr_detail = context.run_recognition(
            "OCR",
            argv.image,
            {
                "OCR": {
                    "recognition": "OCR",
                    "roi": list(_STREAK_ROI),
                    "expected": [r"当前胜场记录为\s*\d+"],
                    "only_rec": True,
                }
            },
        )
        if not is_hit(ocr_detail):
            logger.warning("CCQStreakJudge: OCR 未识别到当前胜场文本")
            return None
        text = ocr_text(ocr_detail)
        match = _STREAK_PATTERN.search(text)
        if not match:
            logger.warning(f"CCQStreakJudge: 未能从 OCR 文本中解析胜场: {text!r}")
            return None

        streak = int(match.group(1))

        if argv.task_detail.task_id != CCQStreakJudge._task_id:
            CCQStreakJudge._task_id = argv.task_detail.task_id
            CCQStreakJudge._wins = 0
        CCQStreakJudge._wins += 1
        this_run = CCQStreakJudge._wins

        logger.info(f"当前连胜 {streak}，本次连胜 {this_run}")

        if target_enabled and target_streak > 0:
            if streak == target_streak:
                logger.info(f"已停止在 {streak} 连胜")
                return CustomRecognition.AnalyzeResult(
                    box=ocr_detail.box,
                    detail={"streak": streak, "this_run": this_run},
                )
            if streak > target_streak:
                logger.info(
                    f"暂停到目标连胜失败（当前 {streak} 连胜，目标 {target_streak}）"
                )
                return CustomRecognition.AnalyzeResult(
                    box=ocr_detail.box,
                    detail={"streak": streak, "this_run": this_run},
                )

        if max_battles > 0 and this_run >= max_battles:
            logger.info(f"已完成 {streak} 连胜")
            return CustomRecognition.AnalyzeResult(
                box=ocr_detail.box,
                detail={"streak": streak, "this_run": this_run},
            )

        return None

    @staticmethod
    def _to_int(value: object) -> int:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str):
            try:
                return int(value)
            except ValueError:
                return 0
        return 0

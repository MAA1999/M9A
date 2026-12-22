import re
import time

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition
from utils.logger import logger
from utils.maa_types import is_hit, ocr_text
from utils.params import parse_params

# 结算页原文为「当前胜场记录为 N!」；OCR 偶发把结尾的「！」读成 1（101! → 1011）。
# 非贪婪 + 可选尾巴（[!！] 或误读的 1）先裁掉它，_parse_streak 再结合上一局值兜底。
_STREAK_PATTERN = re.compile(r"当前胜场记录为\s*(\d+?)(?:[!！]|1)?\s*$")
_STREAK_FULL_PATTERN = re.compile(r"当前胜场记录为\s*(\d+)")
_STREAK_ROI = (700, 400, 260, 70)
_OCR_RETRY_ATTEMPTS = 3
_OCR_RETRY_INTERVAL = 0.5

# maafw 以 result.box is not None 判定命中；闸门/判定节点本身不点击，
# 命中时返回占位矩形即可（这些节点的 next 由 OCR 节点自行定位按钮）。
_PLACEHOLDER_BOX = (0, 0, 1, 1)


class CCQRunState:
    """同一次任务的运行状态，供识别器与计数动作共享。

    - battles：本次已开始的连战场数（含胜场与败场），由 CCQCountBattle 在每场战斗开始时 +1
    - wins / last_streak：本次胜场数与最近一次读到的连胜值，由 CCQStreakJudge 按连胜值去重后更新
    """

    task_id: int | None = None
    battles: int = 0
    wins: int = 0
    last_streak: int | None = None

    @classmethod
    def ensure_task(cls, task_id: int) -> None:
        if cls.task_id != task_id:
            cls.task_id = task_id
            cls.battles = 0
            cls.wins = 0
            cls.last_streak = None


@AgentServer.custom_recognition("CCQStreakJudge")
class CCQStreakJudge(CustomRecognition):
    """目标连胜判定：读取「当前胜场记录为 N」，与目标连胜比较，决定是否停止。

    参数格式：
    {
        "target_enabled": false,
        "target_streak": 0
    }

    - target_enabled 为真且 N == target_streak → 停止，日志「已停止在 N 连胜」
    - target_enabled 为真且 N > target_streak → 停止，日志「暂停到目标连胜失败」
    - OCR 重试后仍读不到 N → 无法判定，命中并走「暂时离开」安全收工，绝不落入「继续战斗」

    每局（按连胜值去重）输出日志：「当前连胜 N，本次连胜 M」。
    返回 AnalyzeResult（命中）表示要停止，调用方 next 为「暂时离开」；返回 None 表示继续战斗。
    """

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
        target_streak = _to_int(params.get("target_streak", 0))

        state = CCQRunState
        state.ensure_task(argv.task_detail.task_id)

        streak = _read_streak(context, state.last_streak)
        if streak is None:
            logger.warning("胜场读取失败，已暂时离开")
            return CustomRecognition.AnalyzeResult(
                box=_PLACEHOLDER_BOX,
                detail={"reason": "streak unreadable"},
            )

        if streak != state.last_streak:
            state.wins += 1
            state.last_streak = streak
        logger.info(f"当前连胜 {streak}，本次连胜 {state.wins}")

        if target_enabled and target_streak > 0:
            if streak == target_streak:
                logger.info(f"已停止在 {streak} 连胜")
                return CustomRecognition.AnalyzeResult(
                    box=_PLACEHOLDER_BOX,
                    detail={"streak": streak, "wins": state.wins},
                )
            if streak > target_streak:
                logger.info(f"暂停到目标连胜失败（当前 {streak} 连胜，目标 {target_streak}）")
                return CustomRecognition.AnalyzeResult(
                    box=_PLACEHOLDER_BOX,
                    detail={"streak": streak, "wins": state.wins},
                )

        return None


@AgentServer.custom_recognition("CCQMaxGate")
class CCQMaxGate(CustomRecognition):
    """本次最高连战场数闸门：只读共享计数，不做 OCR，无副作用（可安全重试轮询）。

    参数格式：
    {
        "max_battles": 1,
        "log_style": "win"
    }

    - log_style "win"：胜利结算路径，达上限时日志「已完成 N 连胜」
    - log_style "fail"：失败结算路径，达上限时日志「已达本次最高连战场数（X 场）」
    - max_battles <= 0 表示未启用上限，永远不命中
    """

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | None:
        try:
            params = parse_params(argv.custom_recognition_param)
        except ValueError as e:
            logger.error(f"CCQMaxGate: {e}")
            return None

        max_battles = _to_int(params.get("max_battles", 1))
        log_style = params.get("log_style", "win")
        if max_battles <= 0:
            return None

        state = CCQRunState
        state.ensure_task(argv.task_detail.task_id)
        if state.battles < max_battles:
            return None

        if log_style == "fail":
            logger.info(f"已达本次最高连战场数（{state.battles} 场）")
        else:
            streak = state.last_streak if state.last_streak is not None else state.battles
            logger.info(f"已完成 {streak} 连胜")
        return CustomRecognition.AnalyzeResult(
            box=_PLACEHOLDER_BOX,
            detail={"battles": state.battles, "max_battles": max_battles},
        )


def _parse_streak(text: str, last_streak: int | None = None) -> int | None:
    """从 OCR 文本解析胜场数字；容忍结尾「！」被误读成 1。"""
    cleaned = text.strip()
    match = _STREAK_PATTERN.search(cleaned)
    if not match:
        return None
    value = int(match.group(1))
    # 非贪婪已裁掉尾随的「！」/误读 1；再用上一局值兜底，防止 4 位数被切错。
    if last_streak is not None and value != last_streak + 1:
        full = _STREAK_FULL_PATTERN.search(cleaned)
        if full and int(full.group(1)) == last_streak + 1:
            return last_streak + 1
    return value


def _read_streak(context: Context, last_streak: int | None = None) -> int | None:
    """重新截图并读取「当前胜场记录为 N」；重试若干次，仍失败返回 None。

    每次尝试都重新截图：结算页数字可能有入场延迟，旧帧里没有的内容重试旧图也读不到。
    """
    for attempt in range(_OCR_RETRY_ATTEMPTS):
        capture = context.tasker.controller.post_screencap().wait()
        image = capture.get() if capture.succeeded else None
        if image is not None:
            ocr_detail = context.run_recognition(
                "OCR",
                image,
                {
                    "OCR": {
                        "recognition": "OCR",
                        "roi": list(_STREAK_ROI),
                        "expected": [r"当前胜场记录为\s*\d+"],
                        "only_rec": True,
                    }
                },
            )
            if is_hit(ocr_detail):
                text = ocr_text(ocr_detail)
                value = _parse_streak(text, last_streak)
                if value is not None:
                    return value
                logger.warning(f"CCQStreakJudge: 未能从 OCR 文本中解析胜场: {text!r}")
        if attempt + 1 < _OCR_RETRY_ATTEMPTS:
            time.sleep(_OCR_RETRY_INTERVAL)
    return None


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

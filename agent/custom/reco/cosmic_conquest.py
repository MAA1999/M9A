"""重返未来：1999 v4.2 活动「群星征服战 (Cosmic Conquest)」共享状态与自定义识别模块。"""

import re
import time
from typing import NamedTuple

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition
from maa.pipeline import JOCR, JRecognitionType
from utils.logger import logger
from utils.maa_types import is_hit, ocr_text
from utils.params import parse_params

AR = CustomRecognition.AnalyzeResult
DEFAULT_MANAGER, _BOX = "库珀花环", (0, 0, 1, 1)
_STREAK_RE = re.compile(r"当前胜场记录为\s*(\d+?)(?:[!！]|1)?\s*$")
_STREAK_RAW_RE = re.compile(r"当前胜场记录为\s*(\d+)[!！]?\s*$")


class UnitPiece(NamedTuple):
    unit: str
    level: int


class CQState:
    task_id: int | None = None
    last_streak: int | None = None
    completed_runs = battles = wins = accumulated_cdr = last_wave = prep_steps_this_wave = wave1_train_done = 0
    active_manager, last_total_waves, last_hp, run_started_at = DEFAULT_MANAGER, 12, 10, 0.0
    board: list[list[UnitPiece | None]] = [[None] * 5 for _ in range(5)]
    bench: list[UnitPiece | None] = [None] * 4

    @classmethod
    def reset_match(cls) -> None:
        cls.board, cls.bench = [[None] * 5 for _ in range(5)], [None] * 4
        cls.accumulated_cdr = cls.last_wave = cls.prep_steps_this_wave = cls.wave1_train_done = 0
        cls.last_hp, cls.last_total_waves, cls.run_started_at = 10, 12, time.monotonic()

    @classmethod
    def reset_task(cls, task_id: int | None = None) -> None:
        cls.task_id, cls.last_streak, cls.active_manager = task_id, None, DEFAULT_MANAGER
        cls.completed_runs = cls.battles = cls.wins = 0
        cls.reset_match()

    @classmethod
    def ensure_task(cls, task_id: int) -> bool:
        return False if cls.task_id == task_id else (cls.reset_task(task_id) or True)


def parse_streak(text: str, last: int | None = None) -> int | None:
    if not (m := _STREAK_RE.search(text)):
        return None
    if last is not None and (rm := _STREAK_RAW_RE.search(text)) and (r := int(rm.group(1))) in (last, last + 1):
        return r
    return int(m.group(1))


def _i(v: object) -> int:
    return int(v) if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().lstrip("+-").isdigit()) else 0


class _CQReco(CustomRecognition):
    def _go(self, ctx: Context, p: dict[str, object]) -> AR | None: ...

    def analyze(self, context: Context, argv: CustomRecognition.AnalyzeArg) -> AR | None:
        CQState.ensure_task(argv.task_detail.task_id)
        try:
            return self._go(context, parse_params(argv.custom_recognition_param))
        except ValueError as exc:
            return logger.error(f"{type(self).__name__}: {exc}")


@AgentServer.custom_recognition("CQRunLimitReached")
class CQRunLimitReached(_CQReco):
    def _go(self, ctx: Context, p: dict[str, object]) -> AR | None:
        mr, c = p.get("max_runs", 0), CQState.completed_runs
        if set(p) - {"max_runs"} or isinstance(mr, bool) or not isinstance(mr, int) or mr < 0:
            return logger.error(f"CQRunLimitReached: 参数非法 {p!r}")
        if mr <= 0 or c < mr:
            return None
        return logger.info(f"[CQ] 已完成 {c}/{mr} 局，触发停机门控") or AR(_BOX, {"completed_runs": c, "max_runs": mr})


@AgentServer.custom_recognition("CCQStreakJudge")
class CCQStreakJudge(_CQReco):
    def _go(self, ctx: Context, p: dict[str, object]) -> AR | None:
        ocr, s = JOCR(roi=(700, 400, 260, 70), expected=[r"当前胜场记录为\s*\d+"], only_rec=True), None
        for i in range(3):
            if ctx.tasker.stopping:
                break
            if i:
                time.sleep(0.5)
            cap = ctx.tasker.controller.post_screencap().wait()
            if cap.succeeded and is_hit(d := ctx.run_recognition_direct(JRecognitionType.OCR, ocr, cap.get())):
                if (s := parse_streak(txt := ocr_text(d), CQState.last_streak)) is not None:
                    break
                logger.warning(f"CCQStreakJudge: 未能解析胜场: {txt!r}")
        if s is None:
            return logger.warning("胜场读取失败，已暂时离开") or AR(_BOX, {"reason": "streak unreadable"})
        CQState.wins, CQState.last_streak = CQState.wins + (s != CQState.last_streak), s
        logger.info(f"当前连胜 {s}，本次连胜 {CQState.wins}")
        if not (0 < (tgt := _i(p.get("target_streak", 0))) <= s):
            return None
        msg = f"已停止在 {s} 连胜" if s == tgt else f"暂停到目标连胜失败（当前 {s} 连胜，目标 {tgt}）"
        return logger.info(msg) or AR(_BOX, {"streak": s, "wins": CQState.wins})


@AgentServer.custom_recognition("CCQMaxGate")
class CCQMaxGate(_CQReco):
    def _go(self, ctx: Context, p: dict[str, object]) -> AR | None:
        if (mb := _i(p.get("max_battles", 1))) <= 0 or CQState.battles < mb:
            return None
        b, st = CQState.battles, CQState.last_streak if CQState.last_streak is not None else CQState.battles
        msg = f"已达本次最高连战场数（{b} 场）" if p.get("log_style", "win") == "fail" else f"已完成 {st} 连胜"
        return logger.info(msg) or AR(_BOX, {"battles": b, "max_battles": mb})

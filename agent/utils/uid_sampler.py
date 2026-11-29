"""从主页的新截图采样游戏内 UID。

采样和降级规则见 docs/zh_cn/develop/balanced-farming.md。
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

from utils.logger import logger

if TYPE_CHECKING:
    from maa.context import Context

ROUND_SIZE = 3
MAX_ROUNDS = 2
SAMPLE_INTERVAL_SEC = 1.0

# 主页采样区域必须同时覆盖 `ID:` 标签和数字（1280x720 基准）。
_ID_ROI: tuple[int, int, int, int] = (20, 110, 140, 24)

# 旧常量名与采样使用同一区域。
_FALLBACK_ID_ROI: tuple[int, int, int, int] = _ID_ROI

UID_MIN_LEN = 6
UID_MAX_LEN = 12


def sample_uid(context: Context) -> str:
    """连续采样游戏内 UID，返回可信值；读不到返回空串。

    第一轮 3 次全一致就提前返回；否则读满 6 次，要求全部一致。
    """
    samples: list[str] = []

    for round_no in range(MAX_ROUNDS):
        for index in range(ROUND_SIZE):
            if round_no > 0 or index > 0:
                time.sleep(SAMPLE_INTERVAL_SEC)
            samples.append(_read_once(context))

        if round_no == 0:
            if _all_same(samples):
                logger.info(f"UID 采样一致（第 1 轮 {ROUND_SIZE} 次）: {samples[0]}")
                return samples[0]
            logger.debug(f"UID 第 1 轮不一致，继续采样: {samples}")

    if _all_same(samples):
        logger.info(f"UID 采样一致（{len(samples)} 次）: {samples[0]}")
        return samples[0]

    logger.warning(f"UID 采样不一致，判为读不到（共 {len(samples)} 次）: {samples}")
    return ""


def _all_same(samples: list[str]) -> bool:
    """是否全部一致，且不是空串。"""
    if not samples:
        return False
    first = samples[0]
    if not first:
        return False
    return all(value == first for value in samples)


def _id_roi() -> tuple[int, int, int, int]:
    return _ID_ROI


def extract_digits(text: str) -> str:
    """只接受 `ID:` 标签后完整的 ASCII 数字段，否则返回空串。"""
    match = re.search(r"ID\s*[:：]\s*", text, re.IGNORECASE)
    if match is None:
        return ""

    tail = text[match.end() :].strip()
    if not tail or not tail.isascii() or not tail.isdigit():
        return ""
    return tail


def _looks_like_uid(value: str) -> bool:
    """长度在合理区间且全是数字。"""
    return value.isascii() and value.isdigit() and UID_MIN_LEN <= len(value) <= UID_MAX_LEN


def _read_once(context: Context) -> str:
    """取新帧读取 UID，偶发失败返回空串，接口错误向上抛出。

    截图失败也不读缓存，以免重复采信旧画面。
    """
    from maa.pipeline import JOCR, JRecognitionType
    from utils.maa_types import ocr_text

    try:
        image = context.tasker.controller.post_screencap().wait().get()
    except (AttributeError, TypeError) as exc:
        logger.exception(f"UID 采样无法调用截图接口（这是程序错误，不是截图失败）: {exc}")
        raise
    except Exception as exc:  # noqa: BLE001 - 截图偶发失败，本次算没读到
        logger.warning(f"UID 采样取帧失败（本次跳过）: {exc}")
        return ""

    try:
        detail = context.run_recognition_direct(
            JRecognitionType.OCR,
            JOCR(roi=_id_roi(), only_rec=True),
            image,
        )
    except (AttributeError, TypeError) as exc:
        logger.exception(f"UID 采样无法调用识别接口（这是程序错误，不是识别失败）: {exc}")
        raise
    except Exception as exc:  # noqa: BLE001 - 识别偶发失败，本次算没读到
        logger.warning(f"UID 采样识别失败（本次跳过）: {exc}")
        return ""

    raw = ocr_text(detail).strip()

    digits = extract_digits(raw)
    if not _looks_like_uid(digits):
        if raw:
            logger.debug(f"UID 区域读到非 UID 文本（已忽略）: {raw!r} → 数字 {digits!r}")
        return ""
    return digits


__all__ = [
    "SAMPLE_INTERVAL_SEC",
    "UID_MAX_LEN",
    "UID_MIN_LEN",
    "extract_digits",
    "sample_uid",
]

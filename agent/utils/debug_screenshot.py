"""保存均衡刷材料读取 UID 失败时的现场截图。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from utils.logger import logger

if TYPE_CHECKING:
    from maa.context import Context

DEBUG_DIR = Path("debug")


def save_debug_screenshot(context: Context, tag: str) -> str | None:
    """保存新截图并返回路径，留证失败返回 `None` 以便任务继续。"""
    try:
        image = context.tasker.controller.post_screencap().wait().get()
    except Exception as exc:  # noqa: BLE001 - 取帧失败只表示这次没留成证据
        logger.warning(f"保存现场截图失败（取帧出错）: {exc}")
        return None

    path = DEBUG_DIR / f"balanced_{tag}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_png(path, image)
    except Exception as exc:  # noqa: BLE001 - 写盘失败同上
        logger.warning(f"保存现场截图失败（写盘出错）: {exc}")
        return None

    logger.warning(f"已保存现场截图: {path}")
    return str(path)


def _write_png(path: Path, image: object) -> None:
    """将框架截图从 BGR 转为 RGB 后保存为 PNG。"""
    import numpy as np
    from PIL import Image

    array = np.asarray(image)
    if array.ndim == 3 and array.shape[2] >= 3:
        array = array[:, :, ::-1]
    Image.fromarray(array).save(path)


__all__ = ["DEBUG_DIR", "save_debug_screenshot"]

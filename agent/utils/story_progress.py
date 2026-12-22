"""账号主线进度解析、进程内缓存与按进度选关。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from .runtime_paths import get_runtime_paths

DROP_INDEX_REL_PATH = "data/combat/drop_index.json"

# 难度后缀：E=厄险（对应 level=Hard），G=故事（对应 level=Story）
LEVEL_SUFFIX: Mapping[str, str] = {"Hard": "E", "Story": "G", "None": ""}

# 匹配名片详情页「你在哪一幕？」下的关卡编号，如《12TH-1河岸静悄悄》《1ST-3》《3-15》
_STORY_PROGRESS_RE = re.compile(r"(\d+)\s*(?:ST|ND|RD|TH)?\s*[-–—－]\s*(\d+)", re.IGNORECASE)

StoryProgress = tuple[int, int]

# 仅在单次 BalancedFarming 任务内有效的临时主线进度（入口清空、开头读一次）
_current_progress: StoryProgress | None = None


def parse_story_progress(text: str) -> StoryProgress | None:
    """从 OCR 文本中提取主线进度 `(chapter, stage)`，无法解析时返回 None。"""
    match = _STORY_PROGRESS_RE.search(text)
    if match is None:
        return None
    chapter = int(match.group(1))
    stage = int(match.group(2))
    if chapter <= 0 or stage <= 0:
        return None
    return (chapter, stage)


def parse_main_stage(stage: str) -> StoryProgress | None:
    """解析主线关卡代码（如 `13-10` → `(13, 10)`）；资源关（如 `MA-06`）返回 None。"""
    chapter, sep, raw_no = stage.strip().partition("-")
    if not sep or not chapter.isdigit() or not raw_no.isdigit():
        return None
    return (int(chapter), int(raw_no))


def set_current_progress(progress: StoryProgress) -> None:
    """记录本次任务读到的主线进度。"""
    global _current_progress
    _current_progress = progress


def get_current_progress() -> StoryProgress | None:
    """读取本次任务记录的主线进度。"""
    return _current_progress


def clear_current_progress() -> None:
    """清空本次任务记录的主线进度。"""
    global _current_progress
    _current_progress = None


def load_drop_index(path: Path | None = None) -> dict[str, list[int]]:
    """读取掉落索引（关卡代码→材料 id 列表）；文件缺失或损坏时返回空表。"""
    target = path if path is not None else get_runtime_paths().resolve(DROP_INDEX_REL_PATH)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    index: dict[str, list[int]] = {}
    for key, items in raw.items():
        if not isinstance(items, list):
            continue
        ids: list[int] = []
        for item in items:
            if isinstance(item, bool):
                continue
            if isinstance(item, int):
                ids.append(item)
            elif isinstance(item, str) and item.isdigit():
                ids.append(int(item))
        index[str(key)] = ids
    return index


def resolve_stage_for_progress(
    item_id: str,
    registered_stage: str,
    level: str,
    progress: StoryProgress | None,
    *,
    drop_index: Mapping[str, Sequence[int]] | None = None,
) -> str | None:
    """根据当前主线进度决定实际刷取关卡。

    - 未读到进度（`progress is None`）：保留原推荐关卡，避免阻断流程；
    - 非主线关卡（资源族 `MA`/`LP`/`ME` 等）：保留原推荐关卡；
    - 主线推荐关卡 `<= progress`：保留原推荐关卡；
    - 主线推荐关卡 `> progress`：从掉落索引中选取同难度且 `<= progress` 的最高主线关卡；
      无可用关卡时返回 None。
    """
    if progress is None:
        return registered_stage
    registered_order = parse_main_stage(registered_stage)
    if registered_order is None or registered_order <= progress:
        return registered_stage
    if not item_id.isdigit():
        return None

    target_id = int(item_id)
    suffix = LEVEL_SUFFIX.get(level, "")
    index = drop_index if drop_index is not None else load_drop_index()

    best_order: StoryProgress | None = None
    best_stage: str | None = None
    for key, items in index.items():
        if target_id not in items:
            continue
        if suffix and not key.endswith(suffix):
            continue
        if level == "None" and key.endswith(("E", "G")):
            continue
        stage = key[: -len(suffix)] if suffix else key
        order = parse_main_stage(stage)
        if order is None or order > progress:
            continue
        if best_order is None or order > best_order:
            best_order = order
            best_stage = stage
    return best_stage

"""均衡刷材料的关卡候选：从掉落索引反查同一材料的其他关卡。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from utils.account_store import load_json_object
from utils.runtime_paths import get_runtime_paths

DROP_INDEX_REL_PATH = "data/combat/drop_index.json"

# 难度后缀：E=厄险（对应 level=Hard），G=故事（对应 level=Story）
LEVEL_SUFFIX = {"Hard": "E", "Story": "G", "None": ""}

_RESOURCE_CHAPTER = 9999


@dataclass(frozen=True)
class StageCandidate:
    """一个可掉落某材料的关卡候选。"""

    stage: str
    level: str
    order: tuple[int, int]

    def __str__(self) -> str:
        return f"{self.stage} {self.level}"


def parse_stage_order(stage: str) -> tuple[int, int]:
    """解析关卡的数字顺序键；资源族关卡用固定章节号。"""
    parts = stage.split("-")
    if len(parts) < 2:
        return (_RESOURCE_CHAPTER, 0)
    chapter, raw_no = parts[0], parts[1]
    if not chapter.isdigit():
        return (_RESOURCE_CHAPTER, int(raw_no) if raw_no.isdigit() else 0)
    return (int(chapter), int(raw_no) if raw_no.isdigit() else 0)


def load_drop_index(path: Path | None = None) -> dict[str, list[int]]:
    """读取掉落索引（关卡→材料 id 列表）；文件缺失/损坏时返回空表。"""
    raw = load_json_object(path or get_runtime_paths().resolve(DROP_INDEX_REL_PATH), {})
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


def candidate_stages_for_item(
    item_id: str,
    *,
    level: str,
    drop_index: dict[str, list[int]] | None = None,
) -> list[StageCandidate]:
    """从掉落索引反查同难度的主线关卡，按数字（章节号, 关卡号）降序。"""
    index = drop_index if drop_index is not None else load_drop_index()
    suffix = LEVEL_SUFFIX.get(level, "")
    num = int(item_id)
    candidates: dict[str, StageCandidate] = {}
    for key, items in index.items():
        if num not in items:
            continue
        if suffix and not key.endswith(suffix):
            continue
        if level == "None" and key.endswith(("E", "G")):
            continue
        stage = key[: -len(suffix)] if suffix else key
        if "-" not in stage:
            continue
        chapter, _, raw_no = stage.partition("-")
        if not chapter.isdigit():
            continue
        candidates[stage] = StageCandidate(
            stage=stage,
            level=level,
            order=(int(chapter), int(raw_no) if raw_no.isdigit() else 0),
        )
    return sorted(candidates.values(), key=lambda c: c.order, reverse=True)


def candidates_for_material(
    item_id: str,
    *,
    level: str,
    registered_stage: str,
    drop_index: dict[str, list[int]] | None = None,
) -> list[StageCandidate]:
    """始终先返回登记关卡，再返回按数字编号降序的备选关卡。"""
    candidates = candidate_stages_for_item(item_id, level=level, drop_index=drop_index)
    head = [c for c in candidates if c.stage == registered_stage]
    rest = [c for c in candidates if c.stage != registered_stage]
    if not head:
        head = [StageCandidate(stage=registered_stage, level=level, order=parse_stage_order(registered_stage))]
    return head + rest


def is_stage_unavailable(failed: set[str], stage: str) -> bool:
    """同一章节里已确认不可用的关卡，连同编号更大的关卡一起跳过；资源族只按代码精确匹配。"""
    parts = stage.split("-")
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return stage in failed

    chapter = int(parts[0])
    stage_no = int(parts[1])
    for recorded in failed:
        rec_parts = str(recorded).split("-")
        if len(rec_parts) < 2 or not rec_parts[0].isdigit() or not rec_parts[1].isdigit():
            if recorded == stage:
                return True
            continue
        rec_chapter = int(rec_parts[0])
        rec_no = int(rec_parts[1])
        if chapter > rec_chapter or (chapter == rec_chapter and stage_no >= rec_no):
            return True
    return False

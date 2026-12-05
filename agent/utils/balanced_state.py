"""均衡刷材料的关卡候选与按 UID 分桶的持久状态。

候选顺序、不可用判定和状态格式见 docs/zh_cn/develop/balanced-farming.md。
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from utils.account_store import (
    DEFAULT_ACCOUNT_KEY,
    get_account_bucket,
    load_json_object,
    normalize_account_id,
)
from utils.logger import logger

# 均衡刷材料的状态文件（与仓库快照同目录）
BALANCED_STATE_PATH = Path("config/balanced_state.json")
# 账号桶在文件里的键名
STATE_KEY = "accounts"
# 时间戳格式（与 warehouse_snapshot.SNAPSHOT_TS_FORMAT 保持一致）
TS_FORMAT = "%Y-%m-%d %H:%M:%S"

# 掉落索引（关卡→材料），反查「材料→关卡」用
DROP_INDEX_PATH = Path("data/combat/drop_index.json")

# 难度后缀：E=厄险（对应材料的 level=Hard），G=故事（对应 level=Story）
LEVEL_SUFFIX = {"Hard": "E", "Story": "G", "None": ""}

# 找目标、判断最左和复核目标可见性共用扫描范围（1280x720 基准）。
STAGE_TEXT_ROI: tuple[int, int, int, int] = (0, 520, 1280, 108)

_RESOURCE_CHAPTER = 9999


@dataclass(frozen=True)
class StageCandidate:
    """一个可掉落某材料的关卡候选。"""

    stage: str
    """关卡代码，形如 `7-26`（主线）或 `MA-06`（资源族）。"""

    level: str
    """难度：`Hard` / `Story` / `None`。"""

    order: tuple[int, int]
    """数字顺序键（章节号, 关卡号）。"""

    def __str__(self) -> str:
        return f"{self.stage} {self.level}"


def parse_stage_order(stage: str) -> tuple[int, int]:
    """解析关卡的数字顺序键，资源族关卡用固定值代替章节号。"""
    parts = stage.split("-")
    if len(parts) < 2:
        return (_RESOURCE_CHAPTER, 0)
    chapter, raw_no = parts[0], parts[1]
    if not chapter.isdigit():
        return (_RESOURCE_CHAPTER, int(raw_no) if raw_no.isdigit() else 0)
    return (int(chapter), int(raw_no) if raw_no.isdigit() else 0)


def load_drop_index(path: Path = DROP_INDEX_PATH) -> dict[str, list[int]]:
    """读取掉落索引（关卡→材料 id 列表）；文件缺失/损坏时返回空表。"""
    raw = load_json_object(path, {})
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


def is_stage_unavailable(unavailable: Iterable[str], stage: str) -> bool:
    """主线记录覆盖同关及数字顺序更晚的主线关卡，资源族只按代码精确匹配。"""
    parts = stage.split("-")
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return stage in set(unavailable)

    chapter = int(parts[0])
    stage_no = int(parts[1])
    recorded_set = set(unavailable)

    for recorded in recorded_set:
        rec_parts = str(recorded).split("-")
        if len(rec_parts) < 2 or not rec_parts[0].isdigit() or not rec_parts[1].isdigit():
            if recorded == stage:
                return True
            continue
        rec_chapter = int(rec_parts[0])
        rec_no = int(rec_parts[1])
        if chapter > rec_chapter:
            return True
        if chapter == rec_chapter and stage_no >= rec_no:
            return True
    return False


def _path(path: Path | None = None) -> Path:
    """调用时读取当前模块的默认路径，允许调用方或测试覆盖。"""
    return path if path is not None else BALANCED_STATE_PATH


def load_state(path: Path | None = None) -> dict[str, Any]:
    """读取整个状态文件；文件缺失/损坏时返回空对象。"""
    return load_json_object(_path(path), {})


def save_state(data: dict[str, Any], path: Path | None = None) -> bool:
    """经同目录临时文件原子替换，返回是否成功落盘。"""
    target = _path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(".json.tmp")
        try:
            tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
            os.replace(tmp_path, target)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
    except OSError:
        return False
    return True


def account_bucket(data: dict[str, Any], account_id: str | None = None) -> dict[str, Any]:
    """复用仓库快照的账号分桶逻辑，必要时就地建桶。"""
    key = normalize_account_id(account_id) or DEFAULT_ACCOUNT_KEY
    if STATE_KEY not in data:
        # 旧格式的根级记录无 UID 归属，直接丢弃。
        data.clear()
        data[STATE_KEY] = {}
    return get_account_bucket(data, STATE_KEY, key)


def current_uid() -> str:
    """读取 `RecordID` 缓存中的 UID，缓存为空时返回空串。"""
    # 通过任一已加载的模块名取缓存，避免重复注册动作。
    for name in (
        "agent.custom.action.record_id",
        "custom.action.record_id",
    ):
        module = sys.modules.get(name)
        if module is None:
            continue
        record_id = getattr(module, "RecordID", None)
        if record_id is None:
            continue
        uid = str(record_id.current_account_id() or "").strip()
        if uid:
            return uid
    return ""


def unavailable_stages(account_id: str | None = None, path: Path | None = None) -> set[str]:
    """查询账号已记录的不可用关卡，UID 为空时返回空集。"""
    if not normalize_account_id(account_id):
        return set()
    bucket = account_bucket(load_state(_path(path)), account_id)
    raw = bucket.get("unavailable")
    if not isinstance(raw, dict):
        return set()
    return {str(key) for key in raw}


def record_unavailable(
    account_id: str | None,
    stage: str,
    path: Path | None = None,
    *,
    now: str | None = None,
) -> bool:
    """记录不可用关卡并返回是否成功落盘，UID 为空时仅由调用方在内存记录。"""
    if not normalize_account_id(account_id):
        logger.debug(f"账号未知，不写入关卡记录 {stage}（只记在本次运行内存）")
        return False
    target = _path(path)

    data = load_state(target)
    bucket = account_bucket(data, account_id)
    raw = bucket.get("unavailable")
    if not isinstance(raw, dict):
        raw = {}
        bucket["unavailable"] = raw
    stamp = now or _now_str()
    raw[str(stage)] = stamp
    bucket["updated_at"] = stamp
    return save_state(data, target)


def is_task_skipped(account_id: str | None = None, path: Path | None = None) -> bool:
    """查询账号的跳过标记，UID 为空时返回 `False`。"""
    if not normalize_account_id(account_id):
        return False
    bucket = account_bucket(load_state(_path(path)), account_id)
    return bool(bucket.get("skip_balanced"))


def set_task_skipped(
    account_id: str | None,
    value: bool,
    path: Path | None = None,
    *,
    now: str | None = None,
) -> bool:
    """设置账号的跳过标记并返回是否成功落盘，UID 为空时返回 `False`。"""
    if not normalize_account_id(account_id):
        logger.debug("账号未知，不写入停用标记")
        return False
    target = _path(path)

    data = load_state(target)
    bucket = account_bucket(data, account_id)
    stamp = now or _now_str()
    bucket["skip_balanced"] = bool(value)
    bucket["updated_at"] = stamp
    return save_state(data, target)


def clear_all(path: Path | None = None) -> bool:
    """清除所有账号的不可用记录与跳过标记，返回是否成功落盘。"""
    target = _path(path)
    data = load_state(target)
    data[STATE_KEY] = {}
    return save_state(data, target)


def format_unavailable_summary(stages: Iterable[str]) -> str:
    """把不可用关卡格式化成一行日志。"""
    items = sorted(stages)
    if not items:
        return "（尚无记录）"
    return "、".join(items)


def _now_str() -> str:
    from datetime import datetime

    return datetime.now().strftime(TS_FORMAT)

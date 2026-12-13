"""档期层 / 内容层拆分与原扁平格式的等价性验收。

迁移工具 tools/activity_data/migrate_split.py 的产出必须满足：

1. 合成结果（档期层时间窗 + content 引用的内容层板块）与扁平原文
   逐服务器、逐版本、逐板块深度相等 —— 迁移零失真；
2. 内容层板块不含时间窗字段、没有空内容块；
3. 档期层的 content 引用可解析、仅在偏离默认版本键时出现；
4. 内容层无孤儿键（每个 (键, 板块) 至少被一个档期引用）。

删除扁平文件（运行时切换）时本测试随之退役，由分层格式的一致性
测试（tests/test_activity_data.py 改写）接替。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

ACTIVITY_DIR = Path(__file__).resolve().parent.parent / "data" / "activity"
SERVERS = ("cn", "en", "jp", "tw")
SECTIONS = ("combat", "anecdote", "re-release")
VERSION_LEVEL_FIELDS = ("version_name", "start_time", "end_time")
TIME_FIELDS = ("start_time", "end_time")


def _load(path: Path) -> dict[str, Any]:
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return cast("dict[str, Any]", data)


def _flat(server: str) -> dict[str, Any]:
    return _load(ACTIVITY_DIR / f"{server}.json")


def _schedule(server: str) -> dict[str, Any]:
    return _load(ACTIVITY_DIR / "servers" / f"{server}.json")


def _versions() -> dict[str, Any]:
    return _load(ACTIVITY_DIR / "versions.json")


def test_split_composition_equals_flat() -> None:
    versions = _versions()
    for server in SERVERS:
        flat = _flat(server)
        schedule = _schedule(server)
        assert set(flat) == set(schedule), f"{server}: 版本集合不一致"
        for version, info in flat.items():
            sched = schedule[version]
            assert isinstance(sched, dict), f"{server} {version}: 档期块应为对象"
            for field in VERSION_LEVEL_FIELDS:
                assert sched.get(field) == info.get(field), f"{server} {version}: {field} 不一致"
            flat_activity = info.get("activity")
            assert isinstance(flat_activity, dict), f"{server} {version}: activity 应为对象"
            sched_sections = {key for key in sched if key in SECTIONS}
            assert sched_sections == set(flat_activity), f"{server} {version}: 板块集合不一致"
            for section, block in flat_activity.items():
                assert isinstance(block, dict)
                entry = sched[section]
                assert isinstance(entry, dict), f"{server} {version} {section}: 档期板块应为对象"
                ref = entry.get("content", version)
                assert isinstance(ref, str), f"{server} {version} {section}: content 引用应为字符串"
                version_info = versions.get(ref, {})
                assert isinstance(version_info, dict)
                activity = version_info.get("activity", {})
                assert isinstance(activity, dict)
                content = activity.get(section, {})
                assert isinstance(content, dict)
                composed = {key: value for key, value in entry.items() if key != "content"} | content
                assert composed == block, f"{server} {version} {section}: 合成结果与扁平原文不一致"


def test_split_content_blocks_have_no_time_fields() -> None:
    for key, info in _versions().items():
        activity = info.get("activity")
        assert isinstance(activity, dict) and activity, f"{key}: 内容层版本块没有 activity"
        for section, content in activity.items():
            assert isinstance(content, dict) and content, f"{key} {section}: 空内容块"
            leaked = set(content) & set(TIME_FIELDS)
            assert not leaked, f"{key} {section}: 内容层混入时间窗字段 {sorted(leaked)}"


def test_split_content_refs_resolve_and_no_orphans() -> None:
    versions = _versions()
    referenced: set[tuple[str, str]] = set()
    for server in SERVERS:
        for version, sched in _schedule(server).items():
            assert isinstance(sched, dict)
            for section in SECTIONS:
                if section not in sched:
                    continue
                entry = sched[section]
                assert isinstance(entry, dict)
                if "content" in entry:
                    assert entry["content"] != version, f"{server} {version} {section}: 冗余 content 引用"
                ref = entry.get("content", version)
                assert isinstance(ref, str)
                assert ref in versions, f"{server} {version} {section}: content 引用 {ref} 不存在"
                referenced.add((ref, section))
    for key, info in versions.items():
        activity = info.get("activity")
        assert isinstance(activity, dict)
        for section in activity:
            assert (key, section) in referenced, f"内容层孤儿键 {key} {section}"

"""data/activity 分层格式的一致性校验。

数据拆为两层（协议见 docs/*/protocol/activity.md）：

- 档期层 data/activity/servers/{cn,en,jp,tw}.json —— 各服 version_name
  与时间窗。loader（agent/custom/action/activity.py）倒序全量扫描、不依赖
  版本顺序；档期按时间序存放是编辑约定；
- 内容层 data/activity/versions.json —— 各服共享的 event_type / name /
  override。追进度期的内容差异以 ``<版本>@<组>`` 变体键存放，
  档期条目用 ``content`` 字段指向。

扁平格式时代的跨服规则（同名 override 节点一致、复刻 override 镜像提醒）
随单一内容源自然消解；这里守住的是分层结构的语义不变量。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

ACTIVITY_DIR = Path(__file__).resolve().parent.parent / "data" / "activity"
SERVERS = ("cn", "en", "jp", "tw")
SECTIONS = ("combat", "anecdote", "re-release")
TIME_FIELDS = ("start_time", "end_time")
VERSION_KEY = re.compile(r"^(?:\d+\.\d+|sp\d+)$")
CONTENT_KEY = re.compile(r"^(?:\d+\.\d+|sp\d+)(?:@[\w,]+)?$")
EVENT_TYPES = frozenset({"MainStory", "SideStory"})
SCHEDULE_VERSION_FIELDS = frozenset({"version_name", "start_time", "end_time", *SECTIONS})
SCHEDULE_SECTION_FIELDS = frozenset({"start_time", "end_time", "content"})


def _load(path: Path) -> dict[str, Any]:
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return cast("dict[str, Any]", data)


def _schedule(server: str) -> dict[str, Any]:
    return _load(ACTIVITY_DIR / "servers" / f"{server}.json")


def _resolve_content(versions: dict[str, Any], version: str, entry: dict[str, Any], section: str) -> dict[str, Any]:
    """与 loader 相同的内容解析语义，供测试复用。"""
    ref = entry.get("content", version)
    if not isinstance(ref, str) or not ref.strip():
        ref = version
    info = versions.get(ref)
    activity = info.get("activity") if isinstance(info, dict) else None
    block = activity.get(section) if isinstance(activity, dict) else None
    return block if isinstance(block, dict) else {}


def test_schedule_schema_windows_and_order() -> None:
    for server in SERVERS:
        schedule = _schedule(server)
        assert schedule, f"{server}: 档期文件为空"
        previous_start = -1
        previous_end = -1
        for version, entry in schedule.items():
            assert VERSION_KEY.match(version), f"{server} {version}: 档期版本键不合规"
            unknown = set(entry) - SCHEDULE_VERSION_FIELDS
            assert not unknown, f"{server} {version}: 未知档期字段 {sorted(unknown)}"
            name = entry.get("version_name")
            assert isinstance(name, str) and name.strip(), f"{server} {version}: version_name 缺失"
            start, end = entry.get("start_time"), entry.get("end_time")
            assert isinstance(start, int) and isinstance(end, int), f"{server} {version}: 版本级时间窗缺失"
            assert start < end, f"{server} {version}: 版本级时间窗倒置"
            # 档期时间序为数据卫生约定（loader 全量扫描、不依赖顺序；时间序便于人工审阅与 diff）
            assert start >= previous_start, f"{server} {version}: 档期顺序破坏时间单调性"
            assert end >= previous_end, f"{server} {version}: 版本结束时间逆序"
            previous_start, previous_end = start, end
            for section in SECTIONS:
                if section not in entry:
                    continue
                block = entry[section]
                assert isinstance(block, dict), f"{server} {version} {section}: 档期板块应为对象"
                unknown = set(block) - SCHEDULE_SECTION_FIELDS
                assert not unknown, f"{server} {version} {section}: 未知档期板块字段 {sorted(unknown)}"
                section_start, section_end = block.get("start_time"), block.get("end_time")
                assert isinstance(section_start, int), f"{server} {version} {section}: start_time 缺失或非数值"
                assert isinstance(section_end, int), f"{server} {version} {section}: end_time 缺失或非数值"
                assert section_start < section_end, f"{server} {version} {section}: 时间窗倒置"
                if "content" in block:
                    ref = block["content"]
                    assert isinstance(ref, str) and ref != version, f"{server} {version} {section}: 冗余 content 引用"


def test_schedule_section_windows_do_not_overlap() -> None:
    """同一板块的窗口若重叠，倒序扫描的命中取决于文件顺序——当前数据不应出现。"""
    for server in SERVERS:
        schedule = _schedule(server)
        for section in SECTIONS:
            windows = [
                (version, entry[section]["start_time"], entry[section]["end_time"])
                for version, entry in schedule.items()
                if section in entry
            ]
            for index, (version, _, end) in enumerate(windows):
                for next_version, next_start, _ in windows[index + 1 :]:
                    assert end <= next_start, f"{server} {section}: {version} 与 {next_version} 窗口重叠"


def test_content_schema() -> None:
    versions = _load(ACTIVITY_DIR / "versions.json")
    assert versions, "内容层文件为空"
    for key, info in versions.items():
        assert CONTENT_KEY.match(key), f"{key}: 内容层键不合规"
        activity = info.get("activity")
        assert isinstance(activity, dict) and activity, f"{key}: 内容层版本块没有 activity"
        for section, content in activity.items():
            assert section in SECTIONS, f"{key}: 未知板块 {section}"
            assert isinstance(content, dict) and content, f"{key} {section}: 空内容块"
            leaked = set(content) & set(TIME_FIELDS)
            assert not leaked, f"{key} {section}: 内容层混入时间窗字段 {sorted(leaked)}"
        combat = activity.get("combat")
        if isinstance(combat, dict):
            assert combat.get("event_type") in EVENT_TYPES, f"{key}: combat 缺少合法 event_type"


def _is_nonempty_text_or_candidates(value: Any) -> bool:
    """匹配文案可为字符串或多语言候选数组（全空视为缺失）。"""
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return bool(value) and all(isinstance(item, str) and item.strip() for item in value)
    return False


def test_re_release_content_has_name_for_every_window() -> None:
    """每个复刻档期窗口引用的内容必须有非空 name（字符串或多语言数组）。

    自动更新只写档期：窗口落地而内容未补时，DuringRe_release 将拒绝匹配
    并直接走 ActivityRe_releaseChapterError，本测试在发布前拦下。
    """
    versions = _load(ACTIVITY_DIR / "versions.json")
    for server in SERVERS:
        for version, entry in _schedule(server).items():
            if "re-release" not in entry:
                continue
            content = _resolve_content(versions, version, entry["re-release"], "re-release")
            assert _is_nonempty_text_or_candidates(content.get("name")), (
                f"{server} {version} re-release: 内容层缺 name —— "
                "DuringRe_release 将拒绝匹配并走 ActivityRe_releaseChapterError"
            )


def test_content_refs_resolve_and_no_orphans() -> None:
    versions = _load(ACTIVITY_DIR / "versions.json")
    referenced: set[tuple[str, str]] = set()
    for server in SERVERS:
        for version, entry in _schedule(server).items():
            for section in SECTIONS:
                if section not in entry:
                    continue
                ref = entry[section].get("content", version)
                assert isinstance(ref, str), f"{server} {version} {section}: content 引用应为字符串"
                assert ref in versions, f"{server} {version} {section}: content 引用 {ref} 不存在"
                if section != "anecdote":
                    # 轶闻通常只有档期时间窗，无内容层条目属正常；作战与复刻引用的 section 必须存在，
                    # 否则 _section_content 返回 {}，DuringAct 会静默跳过整个开窗
                    content = versions[ref].get("activity", {}).get(section)
                    assert isinstance(content, dict) and content, (
                        f"{server} {version} {section}: content 引用 {ref} 的 activity 缺该板块内容"
                    )
                referenced.add((ref, section))
    for key, info in versions.items():
        activity = info.get("activity")
        assert isinstance(activity, dict)
        for section in activity:
            assert (key, section) in referenced, f"内容层孤儿键 {key} {section}"

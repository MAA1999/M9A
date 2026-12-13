"""一次性迁移：扁平活动数据 → 档期层 / 内容层。

读取 data/activity/{cn,en,jp,tw}.json（扁平格式），生成：

- ``data/activity/versions.json`` —— 内容层：按版本键存放 event_type /
  name / alias / override 等与服务器无关的内容。某版本某板块在各服的
  实际内容不一致时，以 CN 为基准，其余生成 ``<版本>@<组>`` 变体键
  （追进度期遗留：3.0 复刻内容错位、3.4 外服多关卡屏节点、3.9 外服
  档期未随附 override）。
- ``data/activity/servers/{cn,en,jp,tw}.json`` —— 档期层：version_name
  与版本级 / 板块级时间窗；板块内容与默认版本键不一致时，用 ``content``
  字段指向内容层的变体键。

板块内容 = 板块去掉时间窗字段；空内容（纯时间板块，如 anecdote）不进
内容层。幂等：重复运行产出相同文件。合成结果与扁平原文的逐字段等价性
由 tests/test_activity_split.py 验收。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SERVERS = ("cn", "en", "jp", "tw")
SECTIONS = ("combat", "anecdote", "re-release")
TIME_FIELDS = ("start_time", "end_time")
VERSION_LEVEL_FIELDS = ("version_name", "start_time", "end_time")


def _load_json(path: Path) -> dict[str, Any]:
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"{path}: 顶层应为对象")
    return cast("dict[str, Any]", data)


def _dump_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, ensure_ascii=False, indent=4)
        file.write("\n")


def _version_activity(versions: dict[str, Any], key: str) -> dict[str, Any]:
    info = versions.setdefault(key, {})
    return cast("dict[str, Any]", info.setdefault("activity", {}))


def _content_of(block: dict[str, Any]) -> dict[str, Any]:
    return {field: value for field, value in block.items() if field not in TIME_FIELDS}


def _content_id(content: dict[str, Any]) -> str:
    return json.dumps(content, sort_keys=True, ensure_ascii=False)


def migrate(root: Path) -> None:
    flat = {server: _load_json(root / "data" / "activity" / f"{server}.json") for server in SERVERS}

    ordered_versions: list[str] = []
    for server in SERVERS:
        for version in flat[server]:
            if version not in ordered_versions:
                ordered_versions.append(version)

    versions: dict[str, Any] = {}
    schedules: dict[str, Any] = {server: {} for server in SERVERS}
    variants: list[str] = []

    for version in ordered_versions:
        blocks: dict[str, dict[str, dict[str, Any]]] = {}
        for server in SERVERS:
            info = flat[server].get(version)
            if not isinstance(info, dict):
                continue
            schedule: dict[str, Any] = {field: info[field] for field in VERSION_LEVEL_FIELDS if field in info}
            activity = info.get("activity")
            if isinstance(activity, dict):
                for section, block in activity.items():
                    if isinstance(block, dict):
                        schedule[section] = {field: block[field] for field in TIME_FIELDS if field in block}
                        blocks.setdefault(server, {})[section] = block
            schedules[server][version] = schedule

        for section in SECTIONS:
            contents = {
                server: _content_of(sections[section]) for server, sections in blocks.items() if section in sections
            }
            if not contents:
                continue
            groups: dict[str, list[str]] = {}
            for server in SERVERS:
                if server in contents:
                    groups.setdefault(_content_id(contents[server]), []).append(server)
            base_servers = next(
                (servers for servers in groups.values() if "cn" in servers),
                next(iter(groups.values())),
            )
            base_id = _content_id(contents[base_servers[0]])
            if contents[base_servers[0]]:
                _version_activity(versions, version)[section] = contents[base_servers[0]]
            holders = [server for server in SERVERS if server in contents]
            for content_id, servers in groups.items():
                if content_id == base_id:
                    continue
                non_cn_holders = [server for server in holders if server != "cn"]
                label = "os" if servers == non_cn_holders else ",".join(servers)
                variant = f"{version}@{label}"
                variants.append(f"{version} {section} -> {variant} ({label})")
                _version_activity(versions, variant)[section] = contents[servers[0]]
                for server in servers:
                    schedules[server][version][section]["content"] = variant

    for server in SERVERS:
        # 档期按该服扁平原文的顺序落盘：_active_section 倒序扫描依赖时间序，
        # cn 首见的全局顺序会把该服独有的旧版本（如 en/jp 的 2.4/2.5）排到尾部
        ordered_schedule = {version: schedules[server][version] for version in flat[server]}
        _dump_json(root / "data" / "activity" / "servers" / f"{server}.json", ordered_schedule)
    _dump_json(root / "data" / "activity" / "versions.json", versions)

    print(f"内容层版本键: {len(versions)}（含变体）")
    for line in variants:
        print(f"  变体: {line}")


if __name__ == "__main__":
    migrate(PROJECT_ROOT)

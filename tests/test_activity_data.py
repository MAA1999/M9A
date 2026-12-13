"""data/activity 四服活动数据一致性校验。

守住扁平格式（data/activity/{cn,en,jp,tw}.json，随包发布只读）的四条不变量；
切换 versions/servers 分层 schema 后，由分层格式的等价性测试接替：

1. re-release 必须有非空 name/alias —— DuringRe_release 拿不到别名会拒绝匹配
   并直接走 ActivityRe_releaseChapterError（agent/custom/action/activity.py）；
2. 同版本同板块的同名 override 节点跨服必须一致 —— 外服 override 自 CN 镜像
   而来，自动更新只追加时间窗，同名节点漂移即人工抄写错误；
3. CN 已定义 re-release override 而外服窗口已开/已关却未镜像时报警 ——
   日服 3.8 曾因缺镜像卡死在 ActivityMainChapter 默认找「剧情/步」；
   未来窗口不报（按惯例在外服窗口内实测适配）；
4. 键名与时间窗规范 —— 拦住 "start_time:" 这类带冒号的键名 typo。
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

ACTIVITY_DIR = Path(__file__).resolve().parent.parent / "data" / "activity"
SERVERS = ("cn", "en", "jp", "tw")
SECTIONS = ("combat", "anecdote", "re-release")
VERSION_KEY = re.compile(r"^(?:\d+\.\d+|sp\d+)$")
VERSION_FIELDS = frozenset({"version_name", "start_time", "end_time", "activity"})
SECTION_FIELDS = frozenset({"event_type", "start_time", "end_time", "name", "alias", "override"})
# CN re-release override 有意不镜像到外服的版本（追进度期内容错位 /
# 适配已提升进 base pipeline，见 0a2486cf）
OVERRIDE_MIRROR_ALLOWLIST = frozenset({("3.0", "re-release"), ("3.9", "re-release")})


def _load(server: str) -> dict[str, dict[str, Any]]:
    data: Any = json.loads((ACTIVITY_DIR / f"{server}.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return cast("dict[str, dict[str, Any]]", data)


def _sections(data: dict[str, dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    sections: dict[tuple[str, str], dict[str, Any]] = {}
    for version, info in data.items():
        activity = info.get("activity")
        if not isinstance(activity, dict):
            continue
        for section, block in activity.items():
            if isinstance(block, dict):
                sections[(version, section)] = block
    return sections


def _override(block: dict[str, Any] | None) -> dict[str, Any] | None:
    if block is None:
        return None
    override = block.get("override")
    return override if isinstance(override, dict) else None


def _window_state(block: dict[str, Any] | None) -> str:
    """板块时间窗相对当前时刻的状态：future / open / closed。"""
    if block is None:
        return "absent"
    start = block.get("start_time")
    end = block.get("end_time")
    if not isinstance(start, int) or not isinstance(end, int):
        return "absent"
    now = datetime.now(tz=UTC).timestamp() * 1000
    if now < start:
        return "future"
    return "open" if now < end else "closed"


def test_activity_data_schema_and_windows() -> None:
    for server in SERVERS:
        for version, info in _load(server).items():
            assert VERSION_KEY.match(version), f"{server} {version}: 版本键不合规"
            unknown = set(info) - VERSION_FIELDS
            assert not unknown, f"{server} {version}: 未知版本级字段 {sorted(unknown)}"
            activity = info["activity"]
            assert isinstance(activity, dict), f"{server} {version}: activity 应为对象"
            for section, block in activity.items():
                assert section in SECTIONS, f"{server} {version}: 未知板块 {section}"
                assert isinstance(block, dict), f"{server} {version} {section}: 板块应为对象"
                unknown = set(block) - SECTION_FIELDS
                assert not unknown, f"{server} {version} {section}: 未知字段 {sorted(unknown)}"
                start = block.get("start_time")
                end = block.get("end_time")
                assert isinstance(start, int), f"{server} {version} {section}: start_time 缺失或非数值"
                assert isinstance(end, int), f"{server} {version} {section}: end_time 缺失或非数值"
                assert start < end, f"{server} {version} {section}: 时间窗倒置"
            version_start = info.get("start_time")
            version_end = info.get("end_time")
            assert isinstance(version_start, int), f"{server} {version}: 版本级 start_time 缺失或非数值"
            assert isinstance(version_end, int), f"{server} {version}: 版本级 end_time 缺失或非数值"
            assert version_start < version_end, f"{server} {version}: 版本级时间窗倒置"


def test_activity_data_re_release_alias_present() -> None:
    for server in SERVERS:
        for (version, section), block in _sections(_load(server)).items():
            if section != "re-release":
                continue
            for field in ("name", "alias"):
                value = block.get(field)
                assert isinstance(value, str) and value.strip(), (
                    f"{server} {version} re-release: {field} 缺失 —— "
                    "DuringRe_release 将拒绝匹配并走 ActivityRe_releaseChapterError"
                )


def test_activity_data_override_consistent_across_servers() -> None:
    datasets = {server: _sections(_load(server)) for server in SERVERS}
    pairs = sorted({pair for data in datasets.values() for pair in data})
    for version, section in pairs:
        specs: dict[str, dict[str, Any]] = {}
        for server, data in datasets.items():
            override = _override(data.get((version, section)))
            if override is not None:
                specs[server] = override
        for server, override in specs.items():
            for node, spec in override.items():
                for other, other_override in specs.items():
                    if other == server or node not in other_override:
                        continue
                    assert spec == other_override[node], (
                        f"{version} {section} {node}: {server} 与 {other} 的同名 override 节点不一致"
                    )


def test_activity_data_re_release_override_mirrored_from_cn() -> None:
    """外服已开/已关的复刻窗口必须镜像 CN 同期 override（未来窗口不查）。"""
    datasets = {server: _sections(_load(server)) for server in SERVERS}
    pairs = sorted({pair for data in datasets.values() for pair in data})
    for version, section in pairs:
        if section != "re-release" or (version, section) in OVERRIDE_MIRROR_ALLOWLIST:
            continue
        cn_block = datasets["cn"].get((version, section))
        cn_override = _override(cn_block)
        if cn_override is None:
            continue
        for server, data in datasets.items():
            if server == "cn":
                continue
            block = data.get((version, section))
            state = _window_state(block)
            if state in ("absent", "future"):
                continue
            override = _override(block)
            missing = set(cn_override) - (set(override) if override else set())
            assert not missing, (
                f"{version} re-release: CN override 节点 {sorted(missing)} 未镜像到 {server}"
                f"（窗口已{('关闭' if state == 'closed' else '开放')}）——"
                "外服复刻将退回 base 默认链路（日服 3.8 曾因此卡死在 ActivityMainChapter）"
            )

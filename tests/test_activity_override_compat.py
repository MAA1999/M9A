"""开放 / 未来窗口的 override 与当前 pipeline 的兼容性校验。

override 是「对着当时的 pipeline 写的补丁」：流水线改版（节点改名、字段
重构、模板清理）后，存量 override 可能引用不存在的节点或模板。已关闭
窗口的 override 属历史存档（当时的 pipeline 已不可考，如 sp01/sp02 的
模板已被后续清理、3.1 轶闻流程已整体移除），不做校验；任何服务器上
开放中或将开放的窗口，其 override 必须与当前 pipeline 完全可解析——
节点存在（或由 override 自带完整定义）、next / on_error 目标可达、
模板文件在位。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ACTIVITY_DIR = PROJECT_ROOT / "data" / "activity"
PIPELINE_DIR = PROJECT_ROOT / "resource" / "base" / "pipeline"
IMAGE_DIR = PROJECT_ROOT / "resource" / "base" / "image"
SERVERS = ("cn", "en", "jp", "tw")
SECTIONS = ("combat", "anecdote", "re-release")
# 固定参考时间（2026-12-14 00:00 UTC）：避免墙钟漂移让 open/future 判定静默退化成空检查
REFERENCE_NOW = 1_797_206_400_000


def _strip_comments(text: str) -> str:
    """去掉 JSON 字符串外（pipeline 允许 // 与 /* */ 注释）的注释。"""
    out: list[str] = []
    in_string = False
    escaped = False
    i = 0
    while i < len(text):
        char = text[i]
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            i += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            i += 1
        elif char == "/" and text[i + 1 : i + 2] == "/":
            while i < len(text) and text[i] != "\n":
                i += 1
        elif char == "/" and text[i : i + 2] == "/*":
            i += 2
            while i + 1 < len(text) and text[i : i + 2] != "*/":
                i += 1
            i += 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


def test_strip_comments_handles_block_comment() -> None:
    assert _strip_comments('{"a": /* c */ 1}') == '{"a":  1}'


def _pipeline_universe() -> dict[str, Any]:
    """拼 resource/base 的 pipeline 节点宇宙。

    只查 base，不叠加 global_*/tw 等服务器覆盖层——当前 override 无服务器
    独有引用；若将来外服 override 引用服务器覆盖层节点/模板，需按 server 扩展。
    """
    universe: dict[str, Any] = {}
    for path in sorted(PIPELINE_DIR.rglob("*.json")):
        data: Any = json.loads(_strip_comments(path.read_text(encoding="utf-8")))
        assert isinstance(data, dict), f"{path}: pipeline 顶层应为对象"
        for name, node in data.items():
            universe[name] = node
    assert universe, "pipeline 节点宇宙为空"
    return universe


def _iter_templates(spec: Any) -> list[str]:
    found: list[str] = []
    if isinstance(spec, str):
        if spec.endswith(".png"):
            found.append(spec)
    elif isinstance(spec, list):
        for item in spec:
            found.extend(_iter_templates(item))
    elif isinstance(spec, dict):
        for item in spec.values():
            found.extend(_iter_templates(item))
    return found


def _load(path: Path) -> dict[str, Any]:
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return cast("dict[str, Any]", data)


def _window_states(content_key: str, section: str, now: int) -> list[str]:
    """所有指向 (content_key, section) 的档期窗口相对 now 的状态。"""
    states: list[str] = []
    for server in SERVERS:
        schedule = _load(ACTIVITY_DIR / "servers" / f"{server}.json")
        for version, entry in schedule.items():
            if not isinstance(entry, dict) or section not in entry:
                continue
            block = entry[section]
            if not isinstance(block, dict):
                continue
            ref = block.get("content", version)
            if ref != content_key:
                continue
            start, end = block.get("start_time"), block.get("end_time")
            if not isinstance(start, int) or not isinstance(end, int):
                continue
            states.append("open" if start < now < end else "future" if now < start else "closed")
    return states


def test_open_and_future_overrides_resolve_against_current_pipeline() -> None:
    universe = _pipeline_universe()
    versions = _load(ACTIVITY_DIR / "versions.json")
    now = REFERENCE_NOW

    for content_key, info in versions.items():
        activity = info.get("activity")
        assert isinstance(activity, dict)
        for section, content in activity.items():
            override = content.get("override") if isinstance(content, dict) else None
            if not isinstance(override, dict):
                continue
            states = _window_states(content_key, section, now)
            if not any(state in ("open", "future") for state in states):
                continue  # 已关闭的历史存档：当时的 pipeline 已不可考，不校验
            for node, spec in override.items():
                assert isinstance(spec, dict)
                label = f"{content_key} {section} {node}"
                current = universe.get(node)
                if current is None:
                    recognition = spec.get("recognition")
                    self_defined = isinstance(recognition, dict) and "type" in recognition
                    assert self_defined, (
                        f"{label}: 当前 pipeline 无此节点且 override 未自带完整定义 —— "
                        "开放/未来窗口的 override 必须可解析"
                    )
                for part in ("next", "on_error"):
                    targets = spec.get(part)
                    if not isinstance(targets, list):
                        continue
                    for target in targets:
                        if not isinstance(target, str):
                            continue
                        base = target.removeprefix("[JumpBack]")
                        assert base in universe or base in override, (
                            f"{label}: {part} 目标 {target} 在当前 pipeline 与本 override 中均不存在"
                        )
                for template in _iter_templates(spec):
                    assert (IMAGE_DIR / template).exists(), f"{label}: 模板 {template} 不在 resource/base/image 下"

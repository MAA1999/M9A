"""override 与当前 pipeline 的兼容性校验。

override 是「对着当时的 pipeline 写的补丁」：流水线改版（节点改名、字段
重构、模板清理）后，存量 override 可能引用不存在的节点或模板。
versions.json 的每个 override 都必须与当前 pipeline 完全可解析——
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


def test_overrides_resolve_against_current_pipeline() -> None:
    universe = _pipeline_universe()
    versions = _load(ACTIVITY_DIR / "versions.json")
    checked = 0

    for content_key, info in versions.items():
        activity = info.get("activity")
        assert isinstance(activity, dict)
        for section, content in activity.items():
            override = content.get("override") if isinstance(content, dict) else None
            if not isinstance(override, dict) or not override:
                continue
            checked += 1
            for node, spec in override.items():
                assert isinstance(spec, dict)
                label = f"{content_key} {section} {node}"
                current = universe.get(node)
                if current is None:
                    recognition = spec.get("recognition")
                    self_defined = isinstance(recognition, dict) and "type" in recognition
                    assert self_defined, (
                        f"{label}: 当前 pipeline 无此节点且 override 未自带完整定义 —— override 必须可解析"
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

    assert checked > 0, "没有任何 override 被校验，测试已成空检查"

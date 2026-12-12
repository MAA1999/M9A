"""检查 StageNotFound 的接入位置与默认开关。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
PIPELINE_DIR = ROOT / "resource" / "base" / "pipeline"
COMBAT = PIPELINE_DIR / "combat.json"
FALLBACK = PIPELINE_DIR / "balanced_fallback.json"
TASK = ROOT / "tasks" / "BalancedFarming.json"


def _load(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    return json.loads(_strip_comments(text))


def _strip_comments(text: str) -> str:
    """去掉 JSONC 的 `//` 行注释（跳过字符串字面量里的 `//`）。"""
    out: list[str] = []
    index = 0
    length = len(text)
    in_string = False
    while index < length:
        char = text[index]
        if in_string:
            out.append(char)
            if char == "\\" and index + 1 < length:
                out.append(text[index + 1])
                index += 2
                continue
            if char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "/":
            while index < length and text[index] != "\n":
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


@pytest.fixture(scope="module")
def combat() -> dict[str, Any]:
    return _load(COMBAT)


@pytest.fixture(scope="module")
def fallback() -> dict[str, Any]:
    return _load(FALLBACK)


@pytest.fixture(scope="module")
def task() -> dict[str, Any]:
    return _load(TASK)


def test_scan_list_has_no_global_on_error(combat: dict[str, Any]) -> None:
    for name in ("SwipeLeftForStageList", "SwipeRightForStageList"):
        assert "on_error" not in combat[name]
        assert "Node.PipelineNode.Failed" in (combat[name].get("focus") or {})


def test_stage_not_found_follows_scan_head(combat: dict[str, Any]) -> None:
    assert combat["SwipeLeftForStageList"]["next"] == ["SwipeLeftAndFindStage", "StageNotFound"]
    assert combat["SwipeRightForStageList"]["next"] == ["SwipeRightAndFindStage", "StageNotFound"]


def test_stage_not_found_is_custom_action_with_failure_focus(fallback: dict[str, Any]) -> None:
    node = fallback["StageNotFound"]
    assert node["action"]["type"] == "Custom"
    assert node["action"]["param"]["custom_action"] == "StageNotFound"
    focus = node.get("focus") or {}
    assert focus["Node.PipelineNode.Failed"] == "$Focus.Combat.StageNotFound"


def test_stage_not_found_disabled_by_default(fallback: dict[str, Any]) -> None:
    assert fallback["StageNotFound"]["enabled"] is False


def test_balanced_task_enables_stage_not_found(task: dict[str, Any]) -> None:
    task_body = task["task"][0]
    assert task_body["pipeline_override"]["StageNotFound"]["enabled"] is True

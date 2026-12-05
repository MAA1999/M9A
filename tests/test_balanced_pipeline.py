"""检查均衡任务新增节点、原版扫描链的接入顺序和入口分支。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
PIPELINE_DIR = ROOT / "resource" / "base" / "pipeline"
COMBAT = PIPELINE_DIR / "combat.json"
BALANCED = PIPELINE_DIR / "balanced_farming.json"
FALLBACK = PIPELINE_DIR / "balanced_fallback.json"


def _load(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    stripped = _strip_comments(text)
    return json.loads(stripped)


def _strip_comments(text: str) -> str:
    """去掉 JSONC 的 `//` 行注释（正确跳过字符串字面量里的 `//`）。"""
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
def balanced() -> dict[str, Any]:
    return _load(BALANCED)


@pytest.fixture(scope="module")
def fallback() -> dict[str, Any]:
    return _load(FALLBACK)


def test_no_new_fixed_coordinate_click_in_new_nodes(fallback: dict[str, Any]) -> None:
    for name, body in fallback.items():
        action = body.get("action")
        if not isinstance(action, dict):
            continue
        assert action.get("type") == "Custom", f"{name} 应是自定义动作，不该是固定坐标点击"
        param = action.get("param", {})
        assert "custom_action" in param, f"{name} 缺少 custom_action"


def test_scan_list_has_no_global_on_error(combat: dict[str, Any]) -> None:
    for name in ("SwipeLeftForStageList", "SwipeRightForStageList"):
        assert "on_error" not in combat[name], f"{name} 是原版共享节点，on_error 只能在均衡任务里 override"
        assert "Node.PipelineNode.Failed" in (combat[name].get("focus") or {})


def test_stage_lookup_timeout_keeps_failure_focus(fallback: dict[str, Any]) -> None:
    focus = fallback["StageLookupTimeout"].get("focus") or {}
    assert "Node.PipelineNode.Failed" in focus
    assert focus["Node.PipelineNode.Failed"] == "$Focus.Combat.StageNotFound"


def test_scan_list_next_keeps_original_order(combat: dict[str, Any]) -> None:
    assert combat["SwipeLeftForStageList"]["next"] == ["StageLookupBudget", "SwipeLeftAndFindStage"]
    assert combat["SwipeRightForStageList"]["next"] == ["StageLookupBudget", "SwipeRightAndFindStage"]


def test_budget_node_is_recognition_not_action(fallback: dict[str, Any]) -> None:
    # 无识别条件的节点会直接命中，打断扫描。
    node = fallback["StageLookupBudget"]
    assert node["recognition"]["type"] == "Custom"
    assert node["recognition"]["param"]["custom_recognition"] == "StageLookupBudget"
    assert "action" not in node, "预算检查不应带动作"
    assert node["next"] == ["StageLookupTimeout"], "预算超限后必须导向顺延处理"


def test_timeout_node_is_action(fallback: dict[str, Any]) -> None:
    node = fallback["StageLookupTimeout"]
    assert node["action"]["type"] == "Custom"
    assert node["action"]["param"]["custom_action"] == "StageLookupTimeout"


def test_entry_order_reset_before_skip(balanced: dict[str, Any]) -> None:
    assert balanced["BalancedFarming"]["next"][0] == "BF_ResetRecords"
    assert balanced["BF_ResetRecords"]["next"] == ["BF_Entry"]
    assert balanced["BF_Entry"]["action"]["param"]["custom_action"] == "BalancedTaskEntry"
    assert balanced["BF_ResetRecords"]["action"]["param"]["custom_action"] == "BalancedResetRecords"


def test_skip_node_does_not_navigate(balanced: dict[str, Any]) -> None:
    node = balanced["BF_Skipped"]
    assert node["action"]["type"] == "Custom"
    assert node["action"]["param"]["custom_action"] == "BalancedTaskSkip"
    assert node.get("next") == [], "跳过后不应再往下走"


def test_reset_option_label_exists() -> None:
    for locale in ("zh_cn.json", "en_us.json"):
        text = (ROOT / "locales" / locale).read_text(encoding="utf-8")
        assert "Option.BalancedFarming.ResetStageRecords" in text, f"{locale} 缺少重置选项的文案"


def test_far_left_node_wired_before_original(combat: dict[str, Any]) -> None:
    nxt = combat["SwipeLeftAndFindStage"]["next"]
    assert "StageLookupFarLeft" in nxt
    assert "TheFarLeftOfStageList" in nxt
    assert nxt.index("StageLookupFarLeft") < nxt.index("TheFarLeftOfStageList")


def test_far_left_node_disabled_by_default(fallback: dict[str, Any]) -> None:
    assert fallback["StageLookupBudget"]["enabled"] is False
    assert fallback["StageLookupFarLeft"]["enabled"] is False

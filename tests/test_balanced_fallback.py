"""均衡刷材料顺延的离线测试。"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest
import utils.balanced_state as _plain_balanced_state  # noqa: E402
from maa.custom_action import CustomAction

from agent.custom.action import balanced_entry, balanced_fallback
from agent.custom.action.balanced_fallback import (
    BalancedFallback,
    MaterialCandidate,
    planner,
    reset_planner,
)

# 复用这些导入，避免通过 custom.reco 再次注册同名识别。
from agent.utils import balanced_state
from agent.utils.balanced_state import (
    StageCandidate,
    candidates_for_material,
    is_stage_unavailable,
    is_task_skipped,
    record_unavailable,
    set_task_skipped,
    unavailable_stages,
)
from agent.utils.material_catalog import MaterialEntry, parse_stage_code

TEST_UID = "100000001"

_FAKE_ARGV = CustomAction.RunArg(None, "", "", "", None, None)  # pyright: ignore[reportArgumentType]


def _argv(param: str) -> CustomAction.RunArg:
    return CustomAction.RunArg(None, "", "", param, None, None)  # pyright: ignore[reportArgumentType]


class _FakeController:
    cached_image = "IMG"

    def post_screencap(self) -> Any:
        return types.SimpleNamespace(wait=lambda: types.SimpleNamespace(succeeded=True, get=lambda: "IMG"))


class _FakeTasker:
    def __init__(self, stopping: bool = False) -> None:
        self.stopping = stopping
        self.controller = _FakeController()


class _FakeContext:
    def __init__(
        self,
        *,
        stopping: bool = False,
        home_ok: bool = True,
    ) -> None:
        self.next_overrides: list[tuple[str, list[str]]] = []
        self.pipeline_overrides: list[dict[str, Any]] = []
        self.run_tasks: list[str] = []
        self.home_ok = home_ok
        self.tasker = _FakeTasker(stopping=stopping)

    def override_next(self, node_name: str, next_list: list[str]) -> None:
        self.next_overrides.append((node_name, next_list))

    def override_pipeline(self, pipeline: dict[str, Any]) -> None:
        self.pipeline_overrides.append(pipeline)

    def run_recognition_direct(self, *args: Any, **kwargs: Any) -> Any:
        return types.SimpleNamespace(hit=True, all_results=[_TextResult("98")], best_result=None)

    def run_task(self, entry: str, *args: Any, **kwargs: Any) -> Any:
        self.run_tasks.append(entry)
        failed = not self.home_ok if entry == balanced_fallback.HOME_ENTRY else False
        return types.SimpleNamespace(status=types.SimpleNamespace(failed=failed, succeeded=not failed))

    def get_node_object(self, name: str) -> Any:
        return types.SimpleNamespace(attach={})

    def get_node_data(self, name: str) -> Any:
        return {}


def _entry(item_id: str, name: str, stage: str, level: str = "Hard", per_run: int | None = None) -> MaterialEntry:
    return MaterialEntry(
        item_id=item_id,
        name=name,
        stage=parse_stage_code(stage),
        level=level,
        per_run=per_run,
    )


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """隔离状态文件和跨用例共享的运行状态。"""
    path = tmp_path / "balanced_state.json"
    # 两种导入路径会加载不同模块实例，两份状态路径都需要替换。
    for module in (balanced_state, _plain_balanced_state):
        monkeypatch.setattr(module, "BALANCED_STATE_REL_PATH", str(path))
    reset_planner()
    yield
    _reset_record_id()
    reset_planner()


def _reset_record_id() -> None:
    for name in ("agent.custom.action.record_id", "custom.action.record_id"):
        module = sys.modules.get(name)
        if module is None:
            continue
        record_id = getattr(module, "RecordID", None)
        if record_id is None:
            continue
        record_id.global_id = ""
        record_id.global_user_name = ""

def test_candidates_put_registered_stage_first(tmp_path: Path) -> None:
    drop_index = {
        "13-4E": [110103],
        "12-10E": [110103],
        "9-8E": [110103],
        "8-7E": [110103],
        "7-26E": [110103],
    }
    candidates = candidates_for_material(
        "110103",
        level="Hard",
        registered_stage="7-26",
        drop_index=drop_index,
    )
    stages = [c.stage for c in candidates]
    assert stages[0] == "7-26", "原登记关卡必须排最前"
    assert stages[1:] == ["13-4", "12-10", "9-8", "8-7"]

def test_candidates_numeric_order_not_string_order(tmp_path: Path) -> None:
    drop_index = {"13-4E": [110103], "12-10E": [110103], "9-8E": [110103]}
    candidates = candidates_for_material("110103", level="Hard", registered_stage="13-4", drop_index=drop_index)
    assert [c.stage for c in candidates] == ["13-4", "12-10", "9-8"]

def test_main_story_unavailable_covers_larger_numbers(tmp_path: Path) -> None:
    known = {"7-26"}
    assert is_stage_unavailable(known, "7-26") is True
    assert is_stage_unavailable(known, "8-1") is True
    assert is_stage_unavailable(known, "13-4") is True
    assert is_stage_unavailable(known, "7-25") is False
    assert is_stage_unavailable(known, "6-30") is False

def _material(item_id: str, count: int, stages: list[str]) -> MaterialCandidate:
    entry = _entry(item_id, f"材料{item_id}", stages[0])
    from agent.utils.balanced_state import parse_stage_order

    candidates = [StageCandidate(stage=stage, level="Hard", order=parse_stage_order(stage)) for stage in stages]
    return MaterialCandidate(entry=entry, count=count, candidates=candidates)

def test_fallback_moves_to_next_candidate_of_same_material(tmp_path: Path) -> None:
    state = BalancedFallback()
    state.begin([_material("110103", 1, ["7-26", "6-6", "5-19"])])
    state.account_id = TEST_UID
    first = state.next_candidate()
    assert first is not None and first.stage == "7-26"
    state.mark_unavailable("7-26")
    second = state.next_candidate()
    assert second is not None and second.stage == "6-6"

def test_fallback_moves_to_second_and_third_least_material(tmp_path: Path) -> None:
    # 后续材料用编号更小的关卡，避免被前一条不可用记录一起覆盖。
    materials = [
        _material("110103", 1, ["7-26"]),
        _material("110203", 2, ["3-13"]),
        _material("110303", 3, ["2-8"]),
    ]
    state = BalancedFallback()
    state.begin(materials)
    state.account_id = TEST_UID

    candidate = state.next_candidate()
    assert candidate is not None and candidate.stage == "7-26"
    state.mark_unavailable("7-26")
    assert state.next_candidate() is None
    state.finish_material()
    candidate = state.next_candidate()
    assert candidate is not None and candidate.stage == "3-13", "应顺延到第二少的材料"
    state.mark_unavailable("3-13")
    assert state.next_candidate() is None
    state.finish_material()
    candidate = state.next_candidate()
    assert candidate is not None and candidate.stage == "2-8", "应顺延到第三少的材料"

def test_all_materials_unavailable_only_after_every_candidate(tmp_path: Path) -> None:
    state = BalancedFallback()
    state.begin([_material("110103", 1, ["7-26"]), _material("110203", 2, ["3-13"])])
    state.account_id = TEST_UID
    state.next_candidate()
    state.mark_unavailable("7-26")
    assert state.next_candidate() is None
    state.finish_material()
    state.next_candidate()
    state.mark_unavailable("3-13")
    assert state.next_candidate() is None
    state.finish_material()
    assert state.all_materials_unavailable() is True

def _planner_with(materials: list[MaterialCandidate]) -> BalancedFallback:
    state = planner()
    state.begin(materials)
    state.account_id = TEST_UID
    state.account_id = TEST_UID
    return state

def _scanned(state: BalancedFallback, stage: str, swipes: int = 30) -> None:
    """模拟已扫描到本章第一关。"""
    state.begin_stage_lookup(stage)
    for _ in range(swipes):
        state.note_swipe()
    state.note_reached_far_left()

def test_timeout_action_advances_to_next_candidate(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26", "6-6"])])
    _scanned(state, "7-26")
    context = _FakeContext()

    result = balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)

    assert result.success is True
    assert "7-26" in unavailable_stages(state.account_id)
    assert context.pipeline_overrides, "应覆写选关节点"
    override = context.pipeline_overrides[-1]
    assert override["SelectCombatStage"]["action"]["param"]["custom_action_param"]["stage"] == "6-6"
    assert override["SelectCombatStage"]["attach"]["level"] == "Hard"
    assert context.next_overrides[-1][1] == ["Combat"]
    assert balanced_fallback.HOME_ENTRY in context.run_tasks

def test_timeout_action_ignores_scan_when_far_left_not_reached(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26", "6-6"])])
    # 滑动动作失败也会进入 on_error，此时尚未确认第一关。
    state.begin_stage_lookup("7-26")
    for _ in range(5):
        state.note_swipe()
    context = _FakeContext()

    result = balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)

    assert result.success is False, "扫描异常应按原版语义失败，不是静默顺延"
    assert "7-26" not in unavailable_stages(state.account_id), "不能记录关卡不可用"
    assert not context.pipeline_overrides, "不应覆写选关节点"

def test_reset_clears_account_records(tmp_path: Path) -> None:
    from agent.utils.balanced_state import clear_all

    record_unavailable("A", "7-26")
    set_task_skipped("A", True)

    assert clear_all() is True
    assert unavailable_stages("A") == set(), "记录与停用标记应被清空"
    assert is_task_skipped("A") is False

def test_finish_planner_clears_active_state(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26"])])
    _scanned(state, "7-26")
    assert state.active is True

    balanced_fallback.finish_planner()

    assert state.active is False, "收尾后 active 必须为 False，否则其它任务的预算识别会介入"
    assert state.current_stage == ""
    assert state.swipe_count == 0
    assert state.budget_exceeded() is False

def test_entry_skips_when_cached_uid_is_marked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_task_skipped(TEST_UID, True)

    context = _FakeContext()
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: TEST_UID)

    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)

    assert result.success is True
    assert context.next_overrides[-1][1] == ["BF_Skipped"]
    assert context.run_tasks == [], "缓存已有 UID 时不应额外回主页"

def test_entry_navigates_once_to_read_uid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = [""]
    tasks: list[str] = []

    context = _FakeContext()

    def fake_uid() -> str:
        return cache[0]

    def fake_run_task(entry: str, *args: Any, **kwargs: Any) -> Any:
        tasks.append(entry)
        cache[0] = TEST_UID
        return types.SimpleNamespace(status=types.SimpleNamespace(failed=False, succeeded=True))

    context.run_task = fake_run_task  # type: ignore[method-assign]
    monkeypatch.setattr(balanced_entry, "current_uid", fake_uid)

    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)

    assert result.success is True
    assert tasks == ["NavigateHome"], "UID 未知时必须回主页读取一次"
    assert context.next_overrides[-1][1] == ["BF_Plan"]

def test_entry_proceeds_when_not_marked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: TEST_UID)
    context = _FakeContext()
    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)
    assert result.success is True
    assert context.next_overrides[-1][1] == ["BF_Plan"]

def test_reset_clears_records_and_skip_flag(tmp_path: Path) -> None:
    account = TEST_UID
    record_unavailable(account, "7-26")
    set_task_skipped(account, True)

    context = _FakeContext()
    result = balanced_entry.BalancedResetRecords().run(context, _argv(json.dumps({"reset_stage_records": True})))
    assert result.success is True
    assert unavailable_stages(account) == set(), "关卡不可用记录应被清空"
    assert is_task_skipped(account) is False, "停用标记应被清空"
    assert context.next_overrides[-1][1] == ["BF_Entry"]

def test_entry_disables_depot_maintain_when_uid_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _FakeContext()
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: "")

    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)

    assert result.success is True
    assert context.next_overrides[-1][1] == ["BF_Plan"], "仍要进规划（顺延照常）"

    merged = {}
    for payload in context.pipeline_overrides:
        for node, patch in payload.items():
            merged.setdefault(node, {}).update(patch)
    plan = merged.get("BF_Plan") or {}
    params = ((plan.get("action") or {}).get("param") or {}).get("custom_action_param") or {}
    assert params.get("depot_disabled") is True, "UID 未知时必须关掉库存保持"

def test_entry_keeps_depot_maintain_when_uid_confirmed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _FakeContext()
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: TEST_UID)

    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)

    assert result.success is True
    merged = {}
    for payload in context.pipeline_overrides:
        for node, patch in payload.items():
            merged.setdefault(node, {}).update(patch)
    plan = merged.get("BF_Plan") or {}
    params = ((plan.get("action") or {}).get("param") or {}).get("custom_action_param") or {}
    assert "depot_disabled" not in params, "UID 正常时不该动库存保持开关"
    for tail in ("SwipeLeftForStageList", "SwipeRightForStageList"):
        assert merged[tail]["on_error"] == ["StageLookupTimeout"]

def test_timeout_clears_planner_when_home_fails(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26"])])
    _scanned(state, "7-26")
    assert state.active is True

    context = _FakeContext(home_ok=False)

    result = balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)

    assert result.success is False, "回不了主页就该按失败结束"
    assert planner().active is False, "异常退出前必须清掉 planner 状态"
    assert not is_task_skipped(TEST_UID), "回主页失败不能给账号写入停用标记"

class _TextResult:
    def __init__(self, text: str) -> None:
        self.text = text
        self.box = [10, 300, 40, 20]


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
    build_depot_material_candidates,
    build_material_candidates,
    planner,
    reset_planner,
)

# 复用这些导入，避免通过 custom.reco 再次注册同名识别。
from agent.custom.reco import balanced_fallback as reco_balanced_fallback
from agent.custom.reco import general as reco_general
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
        monkeypatch.setattr(module, "BALANCED_STATE_PATH", path)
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


# 候选关卡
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


def test_no_difficulty_excludes_story_and_hard() -> None:
    index = {"7-26E": [110103], "7-26G": [110103], "7-12": [110103]}
    candidates = candidates_for_material("110103", level="None", registered_stage="ME-02", drop_index=index)
    assert [c.stage for c in candidates] == ["ME-02", "7-12"]


def test_candidates_sixth_is_reachable(tmp_path: Path) -> None:
    drop_index = {f"{c}-1E": [110103] for c in ("1", "2", "3", "4", "5", "6", "7")}
    candidates = candidates_for_material("110103", level="Hard", registered_stage="7-1", drop_index=drop_index)
    assert len(candidates) == 7
    assert candidates[5].stage == "2-1", "第六个候选必须可达"


def test_candidates_always_include_registered_stage(tmp_path: Path) -> None:
    drop_index = {"13-4E": [110103], "12-10E": [110103]}
    candidates = candidates_for_material("110103", level="Hard", registered_stage="7-26", drop_index=drop_index)
    stages = [c.stage for c in candidates]
    assert stages[0] == "7-26", "登记关卡必须仍在首位（索引缺项时补回来）"
    assert stages[1:] == ["13-4", "12-10"]


def test_resource_family_stage_only_exact_match(tmp_path: Path) -> None:
    assert is_stage_unavailable({"MA-06"}, "MA-06") is True
    assert is_stage_unavailable({"MA-06"}, "MA-07") is False
    assert is_stage_unavailable({"MA-06"}, "LP-06") is False


def test_main_story_unavailable_covers_larger_numbers(tmp_path: Path) -> None:
    known = {"7-26"}
    assert is_stage_unavailable(known, "7-26") is True
    assert is_stage_unavailable(known, "8-1") is True
    assert is_stage_unavailable(known, "13-4") is True
    assert is_stage_unavailable(known, "7-25") is False
    assert is_stage_unavailable(known, "6-30") is False


# 顺延状态机
def _material(item_id: str, count: int, stages: list[str]) -> MaterialCandidate:
    entry = _entry(item_id, f"材料{item_id}", stages[0])
    from agent.utils.balanced_state import StageCandidate, parse_stage_order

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


def test_fallback_skips_already_recorded_candidates(tmp_path: Path) -> None:
    record_unavailable(TEST_UID, "7-26")
    state = BalancedFallback()
    state.begin([_material("110103", 1, ["7-26", "6-6"])])
    state.account_id = TEST_UID
    candidate = state.next_candidate()
    assert candidate is not None and candidate.stage == "6-6"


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


def test_fallback_does_not_retry_failed_material_in_same_round(tmp_path: Path) -> None:
    materials = [
        _material("110103", 1, ["7-26"]),
        _material("110203", 2, ["3-13"]),
    ]
    state = BalancedFallback()
    state.begin(materials)
    state.account_id = TEST_UID
    state.next_candidate()
    state.mark_unavailable("7-26")
    assert state.next_candidate() is None
    state.finish_material()
    state.next_candidate()
    assert state.all_materials_unavailable() is False, "还有第二种材料没试完"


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


def test_next_available_candidate_skips_exhausted_first_material(tmp_path: Path) -> None:
    record_unavailable(TEST_UID, "7-26")

    state = BalancedFallback()
    state.begin(
        [
            _material("110103", 1, ["7-26"]),
            _material("110203", 2, ["3-13"]),
            _material("110303", 3, ["2-8"]),
        ]
    )
    state.account_id = TEST_UID

    candidate = state.next_available_candidate()

    assert candidate is not None, "第一种材料用尽时不应直接判定全部不可用"
    assert candidate.stage == "3-13", "应自动顺延到第二少的材料"
    assert state.current_material() is not None
    assert state.current_material().entry.item_id == "110203"


def test_next_available_candidate_returns_none_only_when_all_exhausted(tmp_path: Path) -> None:
    account = TEST_UID
    record_unavailable(account, "7-26")
    record_unavailable(account, "3-13")

    state = BalancedFallback()
    state.begin(
        [
            _material("110103", 1, ["7-26"]),
            _material("110203", 2, ["3-13"]),
        ]
    )
    state.account_id = TEST_UID

    assert state.next_available_candidate() is None
    assert state.all_materials_unavailable() is True


def test_next_available_candidate_does_not_retry_failed_material(tmp_path: Path) -> None:
    state = BalancedFallback()
    state.begin(
        [
            _material("110103", 1, ["7-26"]),
            _material("110203", 2, ["3-13"]),
        ]
    )
    state.account_id = TEST_UID

    first = state.next_available_candidate()
    assert first is not None and first.stage == "7-26"
    state.mark_unavailable("7-26")

    second = state.next_available_candidate()
    assert second is not None and second.stage == "3-13"
    assert "110103" in state.failed_materials, "第一种材料应记为本轮失败"


# 选关超时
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


def test_timeout_action_records_in_memory_when_persist_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _planner_with([_material("110103", 1, ["7-26", "6-6"])])
    _scanned(state, "7-26")
    monkeypatch.setattr(balanced_fallback, "record_unavailable", lambda *a, **k: False)
    context = _FakeContext()

    balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)

    assert "7-26" in state.failed_stages, "落盘失败也必须记进本次运行内存"
    assert "7-26" not in unavailable_stages(state.account_id), "确实没落盘"


def test_begin_keeps_failed_stages_across_planning_rounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _planner_with([_material("110103", 1, ["7-26", "6-6"])])
    _scanned(state, "7-26")
    monkeypatch.setattr(balanced_fallback, "record_unavailable", lambda *a, **k: False)
    balanced_fallback.StageLookupTimeout().run(_FakeContext(), _FAKE_ARGV)
    assert "7-26" in state.failed_stages

    state.begin([_material("110103", 1, ["7-26", "6-6"])])
    state.account_id = TEST_UID

    assert "7-26" in state.failed_stages, "begin() 不能清空本轮未落盘的失败关卡"
    picked = state.next_candidate()
    assert picked is not None and picked.stage != "7-26", "已失败的关卡不该被重新选中"

    state.reset()
    assert state.failed_stages == set(), "reset()（任务入口）应清空"


def test_reset_clears_account_records(tmp_path: Path) -> None:
    from agent.utils.balanced_state import clear_all, load_state

    record_unavailable("A", "7-26")
    set_task_skipped("A", True)

    assert clear_all(balanced_state.BALANCED_STATE_PATH) is True

    data = load_state(balanced_state.BALANCED_STATE_PATH)
    assert data.get("accounts") == {}, "记录与停用标记应被清空"


def test_failed_reset_preserves_saved_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "state.json"
    assert record_unavailable(TEST_UID, "7-26", path=path)
    before = path.read_bytes()

    def fail_replace(src: Path, dst: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(balanced_state.os, "replace", fail_replace)
    assert balanced_state.clear_all(path) is False
    assert path.read_bytes() == before


def test_timeout_action_continues_past_second_material(tmp_path: Path) -> None:
    account = TEST_UID
    record_unavailable(account, "7-26")
    record_unavailable(account, "3-13")

    state = _planner_with(
        [
            _material("110103", 1, ["7-26"]),
            _material("110203", 2, ["3-13"]),
            _material("110303", 3, ["2-8"]),
        ]
    )
    _scanned(state, "7-26")
    context = _FakeContext()

    result = balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)

    assert result.success is True
    assert is_task_skipped(state.account_id) is False, "还有可用材料，不该停用任务"
    override = context.pipeline_overrides[-1]
    assert override["SelectCombatStage"]["action"]["param"]["custom_action_param"]["stage"] == "2-8"
    assert context.next_overrides[-1][1] == ["Combat"]


def test_finish_planner_clears_active_state(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26"])])
    _scanned(state, "7-26")
    assert state.active is True

    balanced_fallback.finish_planner()

    assert state.active is False, "收尾后 active 必须为 False，否则其它任务的预算识别会介入"
    assert state.current_stage == ""
    assert state.swipe_count == 0
    assert state.budget_exceeded() is False


def test_balanced_task_skip_clears_state(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26"])])
    _scanned(state, "7-26")
    assert state.active is True

    balanced_fallback.BalancedTaskSkip().run(_FakeContext(), _FAKE_ARGV)

    assert state.active is False


def test_task_end_sink_clears_state_for_default_flow(tmp_path: Path) -> None:
    """默认均衡分支依赖任务结束事件清理状态。"""
    from maa.event_sink import NotificationType

    from agent.custom.sink.balanced_cleanup import BalancedStateCleanup

    state = _planner_with([_material("110103", 1, ["7-26"])])
    _scanned(state, "7-26")
    assert state.active is True

    sink = BalancedStateCleanup()
    sink.on_tasker_task(
        types.SimpleNamespace(),  # pyright: ignore[reportArgumentType]
        NotificationType.Succeeded,
        types.SimpleNamespace(entry="BalancedFarming"),  # pyright: ignore[reportArgumentType]
    )

    assert state.active is False, "任务结束后必须清理，否则后续任务的预算识别会误命中"
    assert state.budget_exceeded() is False


def test_task_end_sink_ignores_other_tasks(tmp_path: Path) -> None:
    from maa.event_sink import NotificationType

    from agent.custom.sink.balanced_cleanup import BalancedStateCleanup

    state = _planner_with([_material("110103", 1, ["7-26"])])
    _scanned(state, "7-26")

    sink = BalancedStateCleanup()
    sink.on_tasker_task(
        types.SimpleNamespace(),  # pyright: ignore[reportArgumentType]
        NotificationType.Succeeded,
        types.SimpleNamespace(entry="Combat"),  # pyright: ignore[reportArgumentType]
    )

    assert state.active is True, "非均衡任务不应清理"


def test_task_end_sink_clears_on_failure(tmp_path: Path) -> None:
    from maa.event_sink import NotificationType

    from agent.custom.sink.balanced_cleanup import BalancedStateCleanup

    state = _planner_with([_material("110103", 1, ["7-26"])])
    _scanned(state, "7-26")

    sink = BalancedStateCleanup()
    sink.on_tasker_task(
        types.SimpleNamespace(),  # pyright: ignore[reportArgumentType]
        NotificationType.Failed,
        types.SimpleNamespace(entry="BalancedFarming"),  # pyright: ignore[reportArgumentType]
    )

    assert state.active is False


def test_exhausted_branch_returns_home_before_skip(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26"])])
    _scanned(state, "7-26")
    context = _FakeContext()

    result = balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)

    assert result.success is True
    assert is_task_skipped(state.account_id) is True
    assert balanced_fallback.HOME_ENTRY in context.run_tasks, "跳过前应先回主界面"
    assert context.next_overrides[-1][1] == ["BF_Skipped"]


def test_timeout_action_does_not_record_when_user_stopping(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26", "6-6"])])
    _scanned(state, "7-26")
    context = _FakeContext(stopping=True)

    result = balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)

    assert result.success is False
    assert unavailable_stages(state.account_id) == set()


def test_timeout_action_inactive_fails_like_original(tmp_path: Path) -> None:
    reset_planner()
    context = _FakeContext()
    result = balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)
    assert result.success is False


def test_swipe_count_resets_per_lookup(tmp_path: Path) -> None:
    state = _planner_with([_material("110103", 1, ["7-26", "6-6"])])
    _scanned(state, "7-26", swipes=10)
    assert state.swipe_count == 10
    _scanned(state, "6-6", swipes=3)
    assert state.swipe_count == 3, "新一轮寻找应从 0 开始数"


# 入口、停用与库存切换
def test_retarget_material_returns_tristate(tmp_path: Path) -> None:
    from agent.custom.action import depot_maintain

    depot_maintain._state.item_id = None
    assert depot_maintain.retarget_material(_FakeContext(), "110103", "7-26", "Hard") is None

    depot_maintain._state.item_id = "999999"
    try:
        result = depot_maintain.retarget_material(_FakeContext(), "nonexistent-id", "7-26", "Hard")
        assert result is False, "库存保持模式下切换失败必须返回 False"
    finally:
        depot_maintain._state.item_id = None


@pytest.mark.parametrize("new_reportable", [False, True])
def test_retarget_material_syncs_battle_params(new_reportable: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent.custom.action import depot_maintain

    old_id, new_id = "110103", "110203"

    # 给两个材料不同参数，便于捕获切换后沿用旧值的情况。
    state = depot_maintain._PlanState()
    monkeypatch.setattr(depot_maintain, "_state", state)
    state.item_id = old_id
    state.candy_caps = {old_id: 3, new_id: 7}
    state.runs = 5
    state.targets = {old_id: 100, new_id: 20}
    catalog = {new_id: _entry(new_id, "B", "3-13", per_run=2)}
    monkeypatch.setattr(depot_maintain, "load_catalog", lambda: catalog)
    monkeypatch.setattr(
        depot_maintain,
        "read_snapshot",
        lambda path=None: {"counts": {old_id: 10, new_id: 0}},
    )
    monkeypatch.setattr(depot_maintain, "_confirmed_account_id", lambda: "")

    ctx = _FakeContext()
    stage_reports = {("7-26", "Hard"): not new_reportable, ("3-13", "Hard"): new_reportable}
    monkeypatch.setattr(depot_maintain, "report_enabled", lambda _ctx, stage, level: stage_reports[stage, level])
    result = depot_maintain.retarget_material(ctx, new_id, "3-13", "Hard")

    assert result is True
    assert state.item_id == new_id, "目标材料必须真的换成新材料"

    merged: dict[str, Any] = {}
    for pipeline in ctx.pipeline_overrides:
        for node, val in pipeline.items():
            merged[node] = val

    allin = merged.get("AllIn") or {}
    target_count = allin["action"]["param"]["custom_action_param"]["target_count"]
    assert target_count == state.runs == 10, "新材料缺 20 个，每局 2 个，应刷 10 局"

    candy_start = merged.get("EatCandyStart") or {}
    assert candy_start.get("max_hit") == 7, f"吃糖上限应换成新材料 B 的 7，实际 {candy_start}"

    drop = merged.get(depot_maintain.DROP_REPORT_NODE) or {}
    assert drop["enabled"] is new_reportable


def test_entry_skips_only_after_uid_is_confirmed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale = "STALE-CACHED-UID"
    set_task_skipped(stale, True)

    context = _FakeContext()
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: stale)
    monkeypatch.setattr(balanced_entry, "sample_uid", lambda ctx: TEST_UID)

    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)

    assert result.success is True
    assert context.next_overrides[-1][1] == ["BF_Plan"], (
        "必须按采样确认的 UID 判断停用标记，不能采信缓存里的单次 OCR 值"
    )


def test_entry_skips_when_sampled_uid_is_marked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_task_skipped(TEST_UID, True)

    context = _FakeContext()
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: TEST_UID)
    monkeypatch.setattr(balanced_entry, "sample_uid", lambda ctx: TEST_UID)
    shots: list[str] = []
    monkeypatch.setattr(balanced_entry, "save_debug_screenshot", lambda ctx, tag: shots.append(tag))

    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)

    assert result.success is True
    assert context.next_overrides[-1][1] == ["BF_Skipped"]
    assert shots == [], "停用跳过是稳态路径，不该每次都存截图"
    assert "ResetReturnMain" in context.run_tasks, "即使缓存了 UID，采样前也应先回主页"


def test_entry_navigates_once_to_read_uid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(balanced_entry, "sample_uid", lambda ctx: TEST_UID)
    calls: list[str] = []
    cache: list[str] = [""]

    context = _FakeContext()

    def fake_ensure_uid(ctx: object) -> None:
        calls.append("nav")
        cache[0] = TEST_UID

    monkeypatch.setattr(balanced_entry, "current_uid", lambda: cache[0])
    monkeypatch.setattr(balanced_entry, "_ensure_uid", fake_ensure_uid)

    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)

    assert result.success is True
    assert calls == ["nav"], "UID 未知时必须触发一次读取"


def test_entry_proceeds_when_not_marked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(balanced_entry, "sample_uid", lambda ctx: TEST_UID)
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: "100000001")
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


def test_reset_without_option_keeps_records(tmp_path: Path) -> None:
    account = TEST_UID
    record_unavailable(account, "7-26")
    set_task_skipped(account, True)

    context = _FakeContext()
    balanced_entry.BalancedResetRecords().run(context, _argv(json.dumps({})))
    assert "7-26" in unavailable_stages(account)
    assert is_task_skipped(account) is True


def test_reset_then_entry_order_allows_reset_while_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(balanced_entry, "sample_uid", lambda ctx: TEST_UID)
    account = TEST_UID
    set_task_skipped(account, True)

    reset_ctx = _FakeContext()
    balanced_entry.BalancedResetRecords().run(reset_ctx, _argv(json.dumps({"reset_stage_records": True})))
    assert reset_ctx.next_overrides[-1][1] == ["BF_Entry"]

    monkeypatch.setattr(balanced_entry, "current_uid", lambda: account)
    entry_ctx = _FakeContext()
    balanced_entry.BalancedTaskEntry().run(entry_ctx, _FAKE_ARGV)
    assert entry_ctx.next_overrides[-1][1] == ["BF_Plan"], "重置后应恢复执行"


def test_current_uid_empty_when_record_unloaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "agent.custom.action.record_id", raising=False)
    monkeypatch.delitem(sys.modules, "custom.action.record_id", raising=False)
    assert balanced_state.current_uid() == ""


# 材料候选与选关
def test_depot_candidates_exclude_reached_targets(tmp_path: Path) -> None:
    catalog = {
        "110103": _entry("110103", "甲", "7-26"),
        "110203": _entry("110203", "乙", "3-13"),
    }
    inventory = {"110103": 10, "110203": 5}
    targets = {"110103": 10, "110203": 20}
    candidates = build_depot_material_candidates(catalog, inventory, targets)
    ids = [c.entry.item_id for c in candidates]
    assert "110103" not in ids, "已达标的材料不该参与"
    assert ids[0] == "110203", "缺口最大的先刷"


def test_depot_candidates_ordered_by_inventory_after_first(tmp_path: Path) -> None:
    catalog = {
        "110103": _entry("110103", "甲", "7-26"),
        "110203": _entry("110203", "乙", "3-13"),
        "110303": _entry("110303", "丙", "7-7"),
    }
    inventory = {"110103": 1, "110203": 2, "110303": 3}
    targets = {"110103": 5, "110203": 100, "110303": 200}
    candidates = build_depot_material_candidates(catalog, inventory, targets)
    ids = [c.entry.item_id for c in candidates]
    # 丙按最大缺口排第一，其余材料按库存数量排序。
    assert ids == ["110303", "110103", "110203"]


def test_build_material_candidates_sorted_by_count(tmp_path: Path) -> None:
    catalog = {
        "110103": _entry("110103", "甲", "7-26"),
        "110203": _entry("110203", "乙", "3-13"),
    }
    counts = {"110103": 5, "110203": 1}
    candidates = build_material_candidates(catalog, counts)
    assert [c.entry.item_id for c in candidates] == ["110203", "110103"]


def test_resolve_available_stage_returns_none_when_all_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent.custom.action import depot_maintain
    from agent.custom.action.depot_maintain import _resolve_available_stage

    record_unavailable(TEST_UID, "7-26")
    state = planner()
    state.begin([_material("110103", 1, ["7-26"])])
    state.account_id = TEST_UID

    # 固定唯一候选，确保掉落索引变化时仍能测到候选穷尽。
    monkeypatch.setattr(
        depot_maintain,
        "candidates_for_material",
        lambda *args, **kwargs: [
            StageCandidate(stage="7-26", level="Hard", order=(7, 26)),
        ],
    )
    stage, _level = _resolve_available_stage(_FakeContext(), state.current_material().entry, {})
    assert stage is None, "候选全不可用时应返回 None"


def test_entry_disables_depot_maintain_when_uid_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _FakeContext()
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: "")
    monkeypatch.setattr(balanced_entry, "_ensure_uid", lambda ctx: None)
    monkeypatch.setattr(balanced_entry, "sample_uid", lambda ctx: "")
    monkeypatch.setattr(balanced_entry, "save_debug_screenshot", lambda ctx, tag: None)

    result = balanced_entry.BalancedTaskEntry().run(context, _FAKE_ARGV)

    assert result.success is True
    assert context.next_overrides[-1][1] == ["BF_Plan"], "仍要进规划（顺延照常）"

    merged = {}
    for payload in context.pipeline_overrides:
        for node, patch in payload.items():
            merged.setdefault(node, {}).update(patch)
    plan = merged.get("BF_Plan") or {}
    params = ((plan.get("action") or {}).get("param") or {}).get("custom_action_param") or {}
    assert params.get("depot_disabled") is True, "采样失败时必须关掉库存保持"


def test_entry_keeps_depot_maintain_when_uid_confirmed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _FakeContext()
    monkeypatch.setattr(balanced_entry, "current_uid", lambda: TEST_UID)
    monkeypatch.setattr(balanced_entry, "_ensure_uid", lambda ctx: None)
    monkeypatch.setattr(balanced_entry, "sample_uid", lambda ctx: TEST_UID)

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


# 预算与最左侧识别
class _BudgetArg:
    def __init__(self, image: Any = None) -> None:
        self.image = image
        self.custom_recognition_param = None


class _BudgetReco:
    def __init__(self, results: list[str]) -> None:
        self.results = results
        self.calls: list[Any] = []

    def run_recognition(self, node: str, image: Any, override: dict[str, Any]) -> Any:
        assert node == "TheFarLeftOfStageList"
        assert override == {node: {"recognition": {"param": {"roi": reco_balanced_fallback.StageLookupFarLeft._ROI}}}}
        self.calls.append(node)
        hit = any(text.startswith("01") for text in self.results)
        return types.SimpleNamespace(hit=hit, box=[10, 300, 40, 20] if hit else None)

    def run_recognition_direct(self, reco_type: Any, param: Any, image: Any = None) -> Any:
        self.calls.append((reco_type, param, image))

        class _Detail:
            pass

        detail = _Detail()
        detail.all_results = [_TextResult(t) for t in self.results]
        return detail


class _TextResult:
    def __init__(self, text: str) -> None:
        self.text = text
        self.box = [10, 300, 40, 20]


def test_budget_returns_none_when_planner_inactive() -> None:
    mod = reco_balanced_fallback

    reset_planner()
    assert mod.StageLookupBudget().analyze(_FakeContext(), _BudgetArg()) is None


def test_budget_returns_none_before_deadline() -> None:
    mod = reco_balanced_fallback

    state = planner()
    state.begin([_material("110103", 1, ["7-26"])])
    state.begin_stage_lookup("7-26")

    result = mod.StageLookupBudget().analyze(_FakeContext(), _BudgetArg())

    assert result is None
    assert state.swipe_count == 1, "每次被问都要记一次滑动"


def test_budget_hits_after_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = reco_balanced_fallback

    state = planner()
    state.begin([_material("110103", 1, ["7-26"])])
    state.begin_stage_lookup("7-26")
    _force_budget(state, monkeypatch)

    result = mod.StageLookupBudget().analyze(_FakeContext(), _BudgetArg())

    assert result is not None, "预算超了必须命中，否则永远不会顺延"
    assert result.detail["node"] == "StageLookupBudget"
    assert result.detail["stage"] == "7-26"


class _FakeClock:
    """预算检查用非正起点表示尚未开始，因此假时钟从正数起步。"""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _force_budget(state: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _FakeClock()
    monkeypatch.setattr(balanced_fallback.time, "monotonic", clock.monotonic)
    state.begin_stage_lookup(state.current_stage or "7-26")
    budget_s = getattr(state, "lookup_budget_ms", 120_000) / 1000.0
    clock.advance(budget_s + 1.0)


def _patch_far_left_context(monkeypatch: pytest.MonkeyPatch, texts: list[str]) -> _BudgetReco:
    general = reco_general

    monkeypatch.setattr(general, "filter_by_color", lambda img, *a, **k: img)
    return _BudgetReco(texts)


def test_far_left_sets_flag_and_returns_box(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = reco_balanced_fallback

    state = planner()
    state.begin([_material("110103", 1, ["7-26"])])
    state.begin_stage_lookup("7-26")
    assert state.reached_far_left is False

    context = _patch_far_left_context(monkeypatch, ["010203"])
    result = mod.StageLookupFarLeft().analyze(context, _BudgetArg(image="img"))

    assert result is not None, "看到 01 必须命中"
    assert state.reached_far_left is True, "analyze() 必须自己置位，不能靠测试代劳"
    assert result.detail["node"] == "StageLookupFarLeft"


def test_far_left_ignores_non_01_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = reco_balanced_fallback

    state = planner()
    state.begin([_material("110103", 1, ["7-26"])])
    state.begin_stage_lookup("7-26")

    context = _patch_far_left_context(monkeypatch, ["201", "13-10"])
    result = mod.StageLookupFarLeft().analyze(context, _BudgetArg(image="img"))

    assert result is None
    assert state.reached_far_left is False


def test_far_left_returns_none_when_planner_inactive(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = reco_balanced_fallback

    reset_planner()
    context = _patch_far_left_context(monkeypatch, ["01"])
    result = mod.StageLookupFarLeft().analyze(context, _BudgetArg(image="img"))

    assert result is None
    assert context.calls == [], "未激活时不该跑识别"


def test_far_left_reraises_interface_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = reco_balanced_fallback

    state = planner()
    state.begin([_material("110103", 1, ["7-26"])])
    state.begin_stage_lookup("7-26")

    class _BrokenContext:
        def run_recognition(self, *a: Any, **k: Any) -> Any:
            raise TypeError("signature mismatch")

    general = reco_general

    monkeypatch.setattr(general, "filter_by_color", lambda img, *a, **k: img)

    with pytest.raises(TypeError):
        mod.StageLookupFarLeft().analyze(_BrokenContext(), _BudgetArg(image="img"))


# 目标关卡复核
class _RecheckContext(_FakeContext):
    def __init__(self, *, target_visible: bool, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.target_visible = target_visible
        self.recheck_calls = 0
        self.tasker = types.SimpleNamespace(
            stopping=False,
            controller=types.SimpleNamespace(cached_image=object()),
        )

    def run_recognition_direct(self, reco_type: Any, param: Any, image: Any = None) -> Any:
        self.recheck_calls += 1

        class _Detail:
            pass

        detail = _Detail()
        if self.target_visible:
            box = [10, 400, 60, 20]
            detail.all_results = [
                types.SimpleNamespace(text=f"{self.recheck_stage} Hard", box=box),
            ]
            detail.best_result = types.SimpleNamespace(text=f"{self.recheck_stage} Hard", box=box, score=0.9)
        else:
            detail.all_results = []
            detail.best_result = None
        return detail


def _scanned_and_at_far_left(state: Any, stage: str = "13-10") -> None:
    state.begin([_material("110103", 1, [stage])])
    state.begin_stage_lookup(stage)
    state.note_swipe()
    state.note_reached_far_left()


def test_timeout_does_not_record_when_target_still_visible(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _planner_with([_material("110103", 1, ["13-10"])])
    _scanned_and_at_far_left(state)

    context = _RecheckContext(target_visible=True)
    context.recheck_stage = "13-10"  # type: ignore[attr-defined]
    monkeypatch.setattr(balanced_fallback, "_target_visible_on_screen", lambda c, s: True)

    result = balanced_fallback.StageLookupTimeout().run(context, _FAKE_ARGV)

    assert result.success is False, "复核发现目标就在屏幕上 → 本次不记录、按失败结束"
    assert "13-10" not in state.failed_stages, "不能把这个关卡记成不可用"
    assert not state.failed_stages


def test_target_recheck_error_does_not_blacklist_stage() -> None:

    class _BrokenContext(_FakeContext):
        def run_recognition_direct(self, *a: Any, **k: Any) -> Any:
            raise TypeError("signature mismatch")

    state = _planner_with([_material("110103", 1, ["13-10"])])
    _scanned_and_at_far_left(state)
    assert not balanced_fallback.StageLookupTimeout().run(_BrokenContext(), _FAKE_ARGV).success
    assert not state.failed_stages
    assert not unavailable_stages(TEST_UID)


@pytest.mark.parametrize(
    ("texts", "stage", "expected"),
    [
        (["13-10 Hard"], "13-10", True),
        (["13-10 Hard"], "13-13", False),
        (["010203"], "13-02", True),
        (["010203"], "13-20", False),
        (["192021"], "13-20", True),
        (["201"], "13-20", None),
        (["190221"], "13-02", None),
        (["201", "20"], "13-20", True),
    ],
)
def test_target_recheck_matches_stage_in_ocr_text(texts: list[str], stage: str, expected: bool | None) -> None:

    class _Ctx:
        tasker = _FakeTasker()

        def run_recognition_direct(self, *a: Any, **k: Any) -> Any:
            box = [1, 2, 3, 4]
            return types.SimpleNamespace(
                hit=True,
                box=box,
                all_results=[types.SimpleNamespace(text=text, box=box) for text in texts],
                best_result=types.SimpleNamespace(text=texts[0], box=box, score=0.9),
            )

    assert balanced_fallback._target_visible_on_screen(_Ctx(), stage) is expected


def test_blank_frames_retry_same_stage_once_then_skip_only_this_task(monkeypatch: pytest.MonkeyPatch) -> None:
    state = _planner_with([_material("110103", 1, ["13-10"])])
    _scanned_and_at_far_left(state)
    context = _FakeContext()
    frames: list[object] = []

    def capture() -> Any:
        frame = object()
        frames.append(frame)
        return types.SimpleNamespace(wait=lambda: types.SimpleNamespace(succeeded=True, get=lambda: frame))

    def empty(_: Any, __: Any, image: object) -> Any:
        assert image is frames[-1]
        return types.SimpleNamespace(hit=False, all_results=[], best_result=None)

    monkeypatch.setattr(context.tasker.controller, "post_screencap", capture)
    monkeypatch.setattr(context, "run_recognition_direct", empty)
    index = state.candidate_index
    action = balanced_fallback.StageLookupTimeout()
    assert action.run(context, _FAKE_ARGV).success
    assert len(frames) == 3 and state.current_stage == "13-10" and not state.reached_far_left
    assert context.next_overrides[-1] == ("StageLookupTimeout", ["Combat"])
    state.note_reached_far_left()
    assert action.run(context, _FAKE_ARGV).success
    assert len(frames) == 6 and context.run_tasks == [balanced_fallback.HOME_ENTRY] * 2
    assert context.next_overrides[-1] == ("StageLookupTimeout", [])
    assert not state.active and state.candidate_index == index and not state.failed_stages
    assert not unavailable_stages(TEST_UID) and not balanced_state.is_task_skipped(TEST_UID)


@pytest.mark.parametrize("readable", [2, 3])
def test_blank_frames_stop_retrying_when_numbers_appear(readable: int, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _FakeContext()
    readings = iter(["无数字"] * (readable - 1) + ["010203"])

    def recognize(*_: Any) -> Any:
        return types.SimpleNamespace(hit=True, all_results=[_TextResult(next(readings))], best_result=None)

    monkeypatch.setattr(context, "run_recognition_direct", recognize)
    assert balanced_fallback._target_visible_on_screen(context, "13-02") is True

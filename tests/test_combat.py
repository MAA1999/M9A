import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from maa.define import OCRResult, RecognitionDetail, RecognitionResult, Rect

import agent.custom.action.combat as combat_module
from agent.custom.action.combat import (
    _PSYCHUBE_DAILY_FREE_LIMIT,
    RecordNoFreePsychube,
    SelectChapter,
    SelectCombatStage,
    SSReopenReplay,
    StartReplayCandyRoute,
    TargetCountAbort,
    TargetCountCandyRoute,
    TargetCountDetermine,
    TargetCountEatCandy,
    TargetCountFinish,
    TargetCountInit,
    TargetCountProgress,
    TargetCountSelectTimes,
    _TargetCountPage,
    _TargetCountState,
    _tc_calculate_available_count,
    _tc_get_availability,
)


def _recognition_detail(text: str | None = None) -> RecognitionDetail:
    rect = Rect(1, 1, 2, 2)
    best_result: RecognitionResult | None = OCRResult(rect, 0.9, text) if text is not None else None
    return RecognitionDetail(
        reco_id=1,
        name="TestRecognition",
        algorithm="Test",
        hit=True,
        box=rect,
        all_results=[best_result] if best_result is not None else [],
        filtered_results=[best_result] if best_result is not None else [],
        best_result=best_result,
        raw_detail={},
        raw_image=np.zeros((1, 1, 3), dtype=np.uint8),
        draw_images=[],
    )


def _filtered_out_ocr_detail(text: str) -> RecognitionDetail:
    rect = Rect(1146, 26, 43, 19)
    raw = OCRResult(rect, 0.55, text)
    return RecognitionDetail(
        reco_id=1,
        name="RecognizeRemainingAp",
        algorithm="OCR",
        hit=False,
        box=None,
        all_results=[raw],
        filtered_results=[],
        best_result=None,
        raw_detail={},
        raw_image=np.zeros((1, 1, 3), dtype=np.uint8),
        draw_images=[],
    )


class _ScreenshotRequest:
    def wait(self) -> "_ScreenshotRequest":
        return self

    def get(self) -> object:
        return object()


class _RecognitionContext:
    def __init__(
        self,
        results: dict[str, RecognitionDetail | None],
        eat_candy_enabled: bool = True,
        attach: dict[str, object] | None = None,
    ) -> None:
        self.results = results
        self.calls: list[str] = []
        self.eat_candy_enabled = eat_candy_enabled
        self.attach = attach or {}
        self.override: tuple[str, list[str]] | None = None
        self.tasker = SimpleNamespace(controller=SimpleNamespace(post_screencap=lambda: _ScreenshotRequest()))

    def run_recognition(self, name: str, _image: object) -> RecognitionDetail | None:
        self.calls.append(name)
        return self.results.get(name)

    def get_node_object(self, name: str) -> object | None:
        if name != "SelectCombatStage":
            return None
        return SimpleNamespace(attach=self.attach)

    def get_node_data(self, name: str) -> dict[str, object] | None:
        if name != "EatCandy":
            return None
        return {"enabled": self.eat_candy_enabled}

    def override_next(self, node: str, next_nodes: list[str]) -> None:
        self.override = (node, next_nodes)


class _ActionContext:
    def __init__(self, task_failed: bool | None = None) -> None:
        self.override: tuple[str, list[str]] | None = None
        self.task_failed = task_failed

    def run_task(self, *_args: object, **_kwargs: object) -> object | None:
        if self.task_failed is None:
            return None
        return SimpleNamespace(status=SimpleNamespace(failed=self.task_failed))

    def override_next(self, node: str, next_nodes: list[str]) -> None:
        self.override = (node, next_nodes)


class _SSActionContext:
    def __init__(self, eat_candy_failed: bool | None = False, eat_candy_enabled: bool = True) -> None:
        self.tasks: list[str] = []
        self.stopped = False
        self.eat_candy_failed = eat_candy_failed
        self.eat_candy_enabled = eat_candy_enabled
        self.pipeline_overridden = False
        self.tasker = SimpleNamespace(
            controller=SimpleNamespace(cached_image=object()),
            post_stop=self._post_stop,
        )

    def run_task(self, name: str, *_args: object, **_kwargs: object) -> object | None:
        self.tasks.append(name)
        if name == "EatCandy" and self.eat_candy_failed is None:
            return None
        failed = self.eat_candy_failed if name == "EatCandy" else False
        return SimpleNamespace(status=SimpleNamespace(failed=failed))

    def run_recognition(self, _name: str, _image: object) -> None:
        return None

    def get_node_data(self, name: str) -> dict[str, object] | None:
        if name != "EatCandy":
            return None
        return {"enabled": self.eat_candy_enabled}

    def override_pipeline(self, _pipeline: object) -> None:
        self.pipeline_overridden = True

    def _post_stop(self) -> None:
        self.stopped = True


class _RouteContext:
    def __init__(self, eat_candy_enabled: bool, task_failed: bool | None = None) -> None:
        self.tasks: list[str] = []
        self.task_failed = task_failed
        self.eat_candy_enabled = eat_candy_enabled
        self.override: tuple[str, list[str]] | None = None

    def run_task(self, name: str, *_args: object, **_kwargs: object) -> object | None:
        self.tasks.append(name)
        if self.task_failed is None:
            return None
        return SimpleNamespace(status=SimpleNamespace(failed=self.task_failed))

    def get_node_data(self, name: str) -> dict[str, object] | None:
        if name != "EatCandy":
            return None
        return {"enabled": self.eat_candy_enabled}

    def override_next(self, node: str, next_nodes: list[str]) -> None:
        self.override = (node, next_nodes)


def _reset_target_count_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_TargetCountState, "target_count", 10)
    monkeypatch.setattr(_TargetCountState, "already_count", 0)
    monkeypatch.setattr(_TargetCountState, "current_times", 0)
    monkeypatch.setattr(_TargetCountState, "candy_attempts", 0)
    monkeypatch.setattr(_TargetCountState, "free_used", False)
    monkeypatch.setattr(_TargetCountState, "candy_page_hits", 0)
    monkeypatch.setattr(_TargetCountState, "psychube_free_cap", _PSYCHUBE_DAILY_FREE_LIMIT)
    monkeypatch.setattr(SelectCombatStage, "stage", None)


def test_calculate_available_count_distinguishes_zero_and_invalid_values() -> None:
    assert _tc_calculate_available_count(60, 60, 3) == 3
    assert _tc_calculate_available_count(0, 20, 1) == 0
    assert _tc_calculate_available_count(60, 0, 1) is None
    assert _tc_calculate_available_count(60, 60, 0) is None
    assert _tc_calculate_available_count(60, 61, 3) is None


def test_get_availability_recognizes_an_already_open_recovery_page() -> None:
    context = _RecognitionContext({"EatCandyPage": _recognition_detail()})

    availability = _tc_get_availability(context)  # type: ignore[arg-type]

    assert availability.page is _TargetCountPage.RECOVERY
    assert availability.available_count == 0
    assert context.calls == ["EatCandyPage"]


def test_get_availability_aborts_when_page_and_required_values_are_unknown() -> None:
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _recognition_detail("60"),
            "RecognizeCombatTimes": _recognition_detail("3"),
        }
    )

    availability = _tc_get_availability(context)  # type: ignore[arg-type]

    assert availability.page is _TargetCountPage.UNKNOWN
    assert availability.available_count is None


def test_get_availability_parses_fullwidth_remaining_ap_hit() -> None:
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _recognition_detail("１"),
            "RecognizeStageAp": _recognition_detail("60"),
            "RecognizeCombatTimes": _recognition_detail("3"),
        }
    )

    availability = _tc_get_availability(context)  # type: ignore[arg-type]

    assert availability.page is _TargetCountPage.STAGE
    assert availability.available_count == 0


def test_get_availability_recovers_fullwidth_remaining_ap_when_ocr_filtered() -> None:
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _filtered_out_ocr_detail("１"),
            "RecognizeStageAp": _recognition_detail("60"),
            "RecognizeCombatTimes": _recognition_detail("3"),
        }
    )

    availability = _tc_get_availability(context)  # type: ignore[arg-type]

    assert availability.page is _TargetCountPage.STAGE
    assert availability.available_count == 0


def test_determine_finishes_when_filtered_fullwidth_ap_is_insufficient(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(_TargetCountState, "candy_attempts", 2)
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _filtered_out_ocr_detail("１"),
            "RecognizeStageAp": _recognition_detail("60"),
            "RecognizeCombatTimes": _recognition_detail("3"),
        }
    )

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountFinish"])


def test_select_times_aborts_when_subtask_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _ActionContext()
    monkeypatch.setattr(_TargetCountState, "current_times", 3)

    TargetCountSelectTimes().run(context, None)  # type: ignore[arg-type]

    assert context.override == ("TargetCountSelectTimes", ["TargetCountAbort"])


def test_select_times_keeps_normal_next_when_subtask_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _ActionContext(task_failed=False)
    monkeypatch.setattr(_TargetCountState, "current_times", 3)

    TargetCountSelectTimes().run(context, None)  # type: ignore[arg-type]

    assert context.override is None


def test_eat_candy_aborts_when_subtask_fails() -> None:
    context = _ActionContext()

    TargetCountEatCandy().run(context, None)  # type: ignore[arg-type]

    assert context.override == ("TargetCountEatCandy", ["TargetCountAbort"])


def test_eat_candy_returns_to_determine_when_subtask_succeeds() -> None:
    context = _ActionContext(task_failed=False)

    TargetCountEatCandy().run(context, None)  # type: ignore[arg-type]

    assert context.override == ("TargetCountEatCandy", ["TargetCountDetermine"])


def test_determine_finishes_when_eat_candy_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _recognition_detail("10"),
            "RecognizeStageAp": _recognition_detail("25"),
            "RecognizeCombatTimes": _recognition_detail("1"),
        },
        eat_candy_enabled=False,
    )

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountFinish"])


def test_determine_keeps_eat_candy_next_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _recognition_detail("10"),
            "RecognizeStageAp": _recognition_detail("25"),
            "RecognizeCombatTimes": _recognition_detail("1"),
        },
        eat_candy_enabled=True,
    )

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountEatCandy"])


def test_determine_routes_depot_batch_end_to_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """库存保持：批次达标后留在关卡页交回规划节点，不回主界面。"""
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(_TargetCountState, "already_count", 10)
    context = _RecognitionContext({}, attach={"depot_accumulate": 1})

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["BF_Plan"])


def test_determine_finishes_when_depot_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """未开启库存保持时批次达标仍回主界面收尾。"""
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(_TargetCountState, "already_count", 10)
    context = _RecognitionContext({})

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountFinish"])


def test_progress_routes_depot_batch_end_to_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(_TargetCountState, "already_count", 10)
    context = _RecognitionContext({}, attach={"depot_accumulate": 1})

    result = TargetCountProgress().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountProgress", ["BF_Plan"])


def test_progress_continues_in_stage_without_depot(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    context = _RecognitionContext({})

    result = TargetCountProgress().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountProgress", ["TargetCountDetermine"])


def test_ss_reopen_stops_when_initial_availability_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _SSActionContext()
    unknown = combat_module._TargetCountAvailability(page=_TargetCountPage.UNKNOWN)
    monkeypatch.setattr(combat_module, "_tc_get_availability", lambda _context: unknown)

    result = SSReopenReplay().run(context, None)  # type: ignore[arg-type]

    assert not result.success
    assert context.tasks == ["SSToReplayIfCan", "HomeButton"]
    assert context.stopped


def test_ss_reopen_stops_when_availability_is_unknown_after_eating_candy(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _SSActionContext()
    availabilities = iter(
        [
            combat_module._TargetCountAvailability(page=_TargetCountPage.RECOVERY, available_count=0),
            combat_module._TargetCountAvailability(page=_TargetCountPage.UNKNOWN),
        ]
    )
    monkeypatch.setattr(combat_module, "_tc_get_availability", lambda _context: next(availabilities))

    result = SSReopenReplay().run(context, None)  # type: ignore[arg-type]

    assert not result.success
    assert context.tasks == ["SSToReplayIfCan", "EatCandy", "HomeButton"]
    assert context.stopped


def test_ss_reopen_stops_eating_after_first_successful_restoration(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _SSActionContext()
    availabilities = iter(
        [
            combat_module._TargetCountAvailability(page=_TargetCountPage.RECOVERY, available_count=0),
            combat_module._TargetCountAvailability(page=_TargetCountPage.STAGE, available_count=1),
        ]
    )
    monkeypatch.setattr(combat_module, "_tc_get_availability", lambda _context: next(availabilities))

    result = SSReopenReplay().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks == ["SSToReplayIfCan", "EatCandy", "OpenReplaysTimes", "SSReopenBackToMain"]
    assert context.pipeline_overridden
    assert not context.stopped


@pytest.mark.parametrize("eat_candy_failed", [None, True])
def test_ss_reopen_stops_when_eat_candy_subtask_fails(
    monkeypatch: pytest.MonkeyPatch,
    eat_candy_failed: bool | None,
) -> None:
    context = _SSActionContext(eat_candy_failed=eat_candy_failed)
    recovery = combat_module._TargetCountAvailability(page=_TargetCountPage.RECOVERY, available_count=0)
    monkeypatch.setattr(combat_module, "_tc_get_availability", lambda _context: recovery)

    result = SSReopenReplay().run(context, None)  # type: ignore[arg-type]

    assert not result.success
    assert context.tasks == ["SSToReplayIfCan", "EatCandy", "HomeButton"]
    assert context.stopped


def test_ss_reopen_ends_when_eat_candy_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _SSActionContext(eat_candy_enabled=False)
    recovery = combat_module._TargetCountAvailability(page=_TargetCountPage.RECOVERY, available_count=0)
    monkeypatch.setattr(combat_module, "_tc_get_availability", lambda _context: recovery)

    result = SSReopenReplay().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks == ["SSToReplayIfCan", "HomeButton"]
    assert not context.stopped


def test_record_no_free_psychube_sets_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_TargetCountState, "free_used", False)

    result = RecordNoFreePsychube().run(_ActionContext(), None)  # type: ignore[arg-type]

    assert result.success
    assert _TargetCountState.free_used is True


def test_select_combat_stage_resets_free_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SelectCombatStage, "stage", None)
    monkeypatch.setattr(_TargetCountState, "free_used", True)
    monkeypatch.setattr(_TargetCountState, "candy_page_hits", 1)
    context = SimpleNamespace(
        get_node_object=lambda _name: SimpleNamespace(attach={"level": None}),
        override_pipeline=lambda _pipeline: None,
        clear_hit_count=lambda _name: None,
    )
    argv = SimpleNamespace(custom_action_param='{"stage": "Psychube-07"}')

    result = SelectCombatStage().run(context, argv)  # type: ignore[arg-type]

    assert result.success
    assert _TargetCountState.free_used is False
    assert _TargetCountState.candy_page_hits == 0


def test_select_combat_stage_clears_scan_hit_counts() -> None:
    """每次选关都要清零扫描头的 max_hit 计数。

    库存保持一个任务会连续选多次关（TargetCountFinish → BF_Plan → 再 override 回 Combat），
    而 max_hit 是任务运行内累计：不清零的话几轮换材料就把右向扫描的预算用光，
    之后明明存在的关卡会被判成「未找到」。资源章节轮播的翻页头 SwipeRightForChapter
    同理——它的上限是「单次选关」用的，不跟着清就会在多轮选关里耗光。
    """
    cleared: list[str] = []
    context = SimpleNamespace(
        get_node_object=lambda _name: SimpleNamespace(attach={"level": None}),
        override_pipeline=lambda _pipeline: None,
        clear_hit_count=cleared.append,
    )
    argv = SimpleNamespace(custom_action_param='{"stage": "7-26"}')

    result = SelectCombatStage().run(context, argv)  # type: ignore[arg-type]

    assert result.success
    assert cleared == [
        "SwipeLeftAndFindStage",
        "SwipeRightAndFindStage",
        "SwipeRightForChapter",
    ]


def test_select_combat_stage_wires_accumulate_for_resource_stage() -> None:
    """资源本 + 库存保持：胜利链挂上 BF_DepotAccumulate 与胜利点击节点。"""
    captured: dict[str, object] = {}
    context = SimpleNamespace(
        get_node_object=lambda _name: SimpleNamespace(attach={"level": None, "depot_accumulate": 1}),
        override_pipeline=lambda pipeline: captured.update(pipeline),
        clear_hit_count=lambda _name: None,
    )
    argv = SimpleNamespace(custom_action_param='{"stage": "MA-06"}')

    result = SelectCombatStage().run(context, argv)  # type: ignore[arg-type]

    assert result.success
    victory = captured["TargetCountVictory"]
    assert isinstance(victory, dict)
    assert victory["next"] == ["BF_DepotAccumulate", "TargetCountVictoryClick"]
    # 胜利横幅点击节点在 all_in.json 里定义一次，运行时只引用、不重写
    assert "TargetCountVictoryClick" not in captured


def test_target_count_victory_click_is_defined_once_in_all_in() -> None:
    """胜利横幅点击节点是 all_in.json 的共享节点（combat / char_upgrade 只覆写 next）。"""
    pipeline = json.loads(Path("resource/base/pipeline/all_in.json").read_text(encoding="utf-8"))

    node = pipeline["TargetCountVictoryClick"]

    assert node["action"] == {"type": "Click"}
    assert node["recognition"]["param"]["roi"] == [678, 10, 473, 240]
    assert node["next"] == ["TargetCountWaitReplay", "[JumpBack]CombatEntering", "TargetCountVictoryClick"]


def test_select_combat_stage_wires_accumulate_after_drop_recognition() -> None:
    """主线 + 库存保持：掉落识别命中后也经过累计节点（否则会被它的 next 绕过）。"""
    captured: dict[str, object] = {}
    context = SimpleNamespace(
        get_node_object=lambda _name: SimpleNamespace(attach={"level": None, "depot_accumulate": 1}),
        override_pipeline=lambda pipeline: captured.update(pipeline),
        clear_hit_count=lambda _name: None,
    )
    argv = SimpleNamespace(custom_action_param='{"stage": "7-7"}')

    result = SelectCombatStage().run(context, argv)  # type: ignore[arg-type]

    assert result.success
    drop = captured["DropRecognition"]
    assert isinstance(drop, dict)
    assert drop["next"] == ["BF_DepotAccumulate", "TargetCountVictoryClick"]
    victory = captured["TargetCountVictory"]
    assert isinstance(victory, dict)
    assert victory["next"] == ["DropRecognition", "BF_DepotAccumulate", "TargetCountVictoryClick"]


def test_select_combat_stage_keeps_main_story_chain_without_depot() -> None:
    """未开启库存保持时主线胜利链保持原样（掉落后直接点掉）。"""
    captured: dict[str, object] = {}
    context = SimpleNamespace(
        get_node_object=lambda _name: SimpleNamespace(attach={"level": None}),
        override_pipeline=lambda pipeline: captured.update(pipeline),
        clear_hit_count=lambda _name: None,
    )
    argv = SimpleNamespace(custom_action_param='{"stage": "7-7"}')

    result = SelectCombatStage().run(context, argv)  # type: ignore[arg-type]

    assert result.success
    drop = captured["DropRecognition"]
    assert isinstance(drop, dict)
    assert drop["next"] == ["TargetCountVictoryClick"]


def test_select_combat_stage_keeps_resource_victory_chain_without_depot() -> None:
    """未开启库存保持时资源本流程不覆写胜利链。"""
    captured: dict[str, object] = {}
    context = SimpleNamespace(
        get_node_object=lambda _name: SimpleNamespace(attach={"level": None}),
        override_pipeline=lambda pipeline: captured.update(pipeline),
        clear_hit_count=lambda _name: None,
    )
    argv = SimpleNamespace(custom_action_param='{"stage": "MA-06"}')

    result = SelectCombatStage().run(context, argv)  # type: ignore[arg-type]

    assert result.success
    assert "TargetCountVictory" not in captured


def test_determine_psychube_keeps_fixed_times_when_free_attempts_remain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    context = _RecognitionContext({})

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountOpenPanel"])
    assert _TargetCountState.current_times == 2
    assert context.calls == []


def test_determine_psychube_respects_custom_target_count_smaller_than_free_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "target_count", 1)
    context = _RecognitionContext({})

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountOpenPanel"])
    assert _TargetCountState.current_times == 1
    assert context.calls == []


def test_progress_psychube_marks_free_used_after_two_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "current_times", 2)
    context = _RecognitionContext({})

    result = TargetCountProgress().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert _TargetCountState.already_count == 2
    assert _TargetCountState.free_used is True
    assert context.override == ("TargetCountProgress", ["TargetCountDetermine"])


def test_progress_psychube_marks_free_used_after_stepped_down_single_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "psychube_free_cap", 1)
    monkeypatch.setattr(_TargetCountState, "current_times", 1)
    context = _RecognitionContext({})

    result = TargetCountProgress().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert _TargetCountState.already_count == 1
    assert _TargetCountState.free_used is True
    assert context.override == ("TargetCountProgress", ["TargetCountDetermine"])


def test_determine_psychube_uses_availability_when_free_used(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "free_used", True)
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _recognition_detail("30"),
            "RecognizeStageAp": _recognition_detail("25"),
            "RecognizeCombatTimes": _recognition_detail("1"),
        }
    )

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountOpenPanel"])
    assert _TargetCountState.current_times == 1


def test_determine_psychube_eats_candy_when_free_used_and_no_ap(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "free_used", True)
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _recognition_detail("10"),
            "RecognizeStageAp": _recognition_detail("25"),
            "RecognizeCombatTimes": _recognition_detail("1"),
        },
        eat_candy_enabled=True,
    )

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountEatCandy"])
    assert _TargetCountState.candy_attempts == 1


def test_determine_psychube_finishes_when_free_used_and_candy_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "free_used", True)
    context = _RecognitionContext(
        {
            "RecognizeRemainingAp": _recognition_detail("10"),
            "RecognizeStageAp": _recognition_detail("25"),
            "RecognizeCombatTimes": _recognition_detail("1"),
        },
        eat_candy_enabled=False,
    )

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountFinish"])


def test_determine_psychube_falls_back_to_fixed_times_when_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "free_used", True)
    context = _RecognitionContext({})

    result = TargetCountDetermine().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.override == ("TargetCountDetermine", ["TargetCountOpenPanel"])
    assert _TargetCountState.current_times == 4


def test_candy_route_finishes_when_eat_candy_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    context = _RouteContext(eat_candy_enabled=False)

    result = TargetCountCandyRoute().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks == ["QuitEatCandyPage"]
    assert context.override == ("TargetCountCandyPage", ["TargetCountFinish"])


def test_candy_route_eats_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    context = _RouteContext(eat_candy_enabled=True)

    result = TargetCountCandyRoute().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks == []
    assert context.override == ("TargetCountCandyPage", ["TargetCountEatCandy"])
    assert _TargetCountState.free_used is True
    assert _TargetCountState.candy_page_hits == 1


def test_candy_route_finishes_gracefully_on_repeated_candy_page(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(_TargetCountState, "candy_page_hits", 1)
    context = _RouteContext(eat_candy_enabled=True)

    result = TargetCountCandyRoute().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks == ["QuitEatCandyPage"]
    assert context.override == ("TargetCountCandyPage", ["TargetCountFinish"])


def test_candy_route_psychube_steps_down_and_retries_when_eat_candy_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "current_times", 2)
    context = _RouteContext(eat_candy_enabled=False)

    first = TargetCountCandyRoute().run(context, None)  # type: ignore[arg-type]

    assert first.success
    assert _TargetCountState.psychube_free_cap == 1
    assert _TargetCountState.free_used is False
    assert context.tasks == ["QuitEatCandyPage"]
    assert context.override == ("TargetCountCandyPage", ["TargetCountDetermine"])

    # 降到 1 次后仍弹吃糖页且禁用吃糖，说明 1 次免费也没有且体力不足，直接收尾结束
    monkeypatch.setattr(_TargetCountState, "current_times", 1)
    second_context = _RouteContext(eat_candy_enabled=False)
    second = TargetCountCandyRoute().run(second_context, None)  # type: ignore[arg-type]

    assert second.success
    assert second_context.tasks == ["QuitEatCandyPage"]
    assert second_context.override == ("TargetCountCandyPage", ["TargetCountFinish"])


def test_candy_route_psychube_steps_down_when_eat_candy_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "current_times", 2)
    context = _RouteContext(eat_candy_enabled=True)

    result = TargetCountCandyRoute().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert _TargetCountState.psychube_free_cap == 1
    assert _TargetCountState.free_used is False
    assert context.tasks == []
    assert context.override == ("TargetCountCandyPage", ["TargetCountEatCandy"])


def test_start_replay_candy_route_ends_task_when_disabled() -> None:
    context = _RouteContext(eat_candy_enabled=False)

    result = StartReplayCandyRoute().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks == ["QuitEatCandyPage"]
    assert context.override == ("StartReplay", [])


def test_start_replay_candy_route_retries_after_eating(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    context = _RouteContext(eat_candy_enabled=True, task_failed=False)

    result = StartReplayCandyRoute().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks == ["EatCandy"]
    assert context.override == ("StartReplayCandyPage", ["StartReplay"])


def test_start_replay_candy_route_ends_on_repeated_candy_page(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(_TargetCountState, "candy_page_hits", 1)
    context = _RouteContext(eat_candy_enabled=True, task_failed=False)

    result = StartReplayCandyRoute().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks == ["QuitEatCandyPage"]
    assert context.override == ("StartReplay", [])


class _SelectChapterContext:
    """SelectChapter 的桩上下文：目标卷卡片在向前翻页若干次后才出现在画面里。"""

    def __init__(self, visible_after_swipes: int) -> None:
        self.tasks: list[str] = []
        self.swipes = 0
        self.visible_after_swipes = visible_after_swipes
        self.tasker = SimpleNamespace(controller=SimpleNamespace(post_screencap=lambda: _ScreenshotRequest()))

    def run_task(self, name: str, *_args: object, **_kwargs: object) -> object | None:
        self.tasks.append(name)
        if name == "SwipeRightForChapter":
            self.swipes += 1
        return None

    def run_recognition(self, name: str, _image: object, _override: object | None = None) -> RecognitionDetail | None:
        if name != "SelectMainStoryChapter":
            return None
        # 未翻够页数时目标卷卡片不在可视区，识别必然 MISS
        return _recognition_detail() if self.swipes >= self.visible_after_swipes else None


def test_select_chapter_swipes_forward_until_volume_card_is_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SelectCombatStage, "mainStoryChapter", 4)
    context = _SelectChapterContext(visible_after_swipes=2)

    result = SelectChapter().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert context.tasks[0] == "ReturnMainStoryChapter"
    assert context.tasks.count("SwipeRightForChapter") == 2


def test_select_chapter_clicks_without_swiping_when_volume_card_is_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SelectCombatStage, "mainStoryChapter", 3)
    context = _SelectChapterContext(visible_after_swipes=0)

    result = SelectChapter().run(context, None)  # type: ignore[arg-type]

    assert result.success
    assert "SwipeRightForChapter" not in context.tasks


def test_target_count_finish_and_abort_reset_stage_context(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(SelectCombatStage, "level", "Hard")
    monkeypatch.setattr(SelectCombatStage, "mainStoryChapter", 2)
    monkeypatch.setattr(_TargetCountState, "free_used", True)
    monkeypatch.setattr(_TargetCountState, "candy_page_hits", 1)
    monkeypatch.setattr(_TargetCountState, "psychube_free_cap", 1)

    finish_result = TargetCountFinish().run(_ActionContext(task_failed=False), None)  # type: ignore[arg-type]

    assert finish_result.success
    assert SelectCombatStage.stage is None
    assert SelectCombatStage.level is None
    assert SelectCombatStage.mainStoryChapter is None
    assert _TargetCountState.free_used is False
    assert _TargetCountState.candy_page_hits == 0
    assert _TargetCountState.psychube_free_cap == _PSYCHUBE_DAILY_FREE_LIMIT

    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "free_used", True)
    monkeypatch.setattr(_TargetCountState, "psychube_free_cap", 1)

    abort_result = TargetCountAbort().run(_ActionContext(task_failed=False), None)  # type: ignore[arg-type]

    assert not abort_result.success
    assert SelectCombatStage.stage is None
    assert _TargetCountState.free_used is False
    assert _TargetCountState.psychube_free_cap == _PSYCHUBE_DAILY_FREE_LIMIT


def test_target_count_init_preserves_stage_and_free_used(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_target_count_state(monkeypatch)
    monkeypatch.setattr(SelectCombatStage, "stage", "Psychube-07")
    monkeypatch.setattr(_TargetCountState, "free_used", True)
    monkeypatch.setattr(_TargetCountState, "candy_page_hits", 2)
    monkeypatch.setattr(_TargetCountState, "psychube_free_cap", 1)
    argv = SimpleNamespace(custom_action_param='{"target_count": 6}')

    result = TargetCountInit().run(_ActionContext(task_failed=False), argv)  # type: ignore[arg-type]

    assert result.success
    assert SelectCombatStage.stage == "Psychube-07"
    assert _TargetCountState.free_used is True
    assert _TargetCountState.target_count == 6
    assert _TargetCountState.candy_page_hits == 0
    assert _TargetCountState.psychube_free_cap == _PSYCHUBE_DAILY_FREE_LIMIT


def test_psychube_task_schema_and_farming_mode_overrides() -> None:
    data = json.loads(Path("tasks/Psychube.json").read_text(encoding="utf-8"))
    task = data["task"][0]
    assert task["name"] == "每日心相（意志解析）"
    assert task["option"][0] == "意志解析刷取模式"

    mode_option = data["option"]["意志解析刷取模式"]
    cases = {case["name"]: case for case in mode_option["cases"]}
    assert mode_option["cases"][0]["name"] == "仅每日免费"
    assert cases["仅每日免费"]["option"] == ["双重解析加成作战"]
    assert cases["仅每日免费"]["pipeline_override"] == {}

    drain = cases["清空体力"]["pipeline_override"]
    assert drain["Psychube"] == {"next": ["Combat"]}
    assert drain["SelectCombatStage"]["action"]["param"]["custom_action_param"]["stage"] == "Psychube-07"
    assert drain["AllIn"]["action"]["param"]["custom_action_param"]["target_count"] == 114514

    custom = cases["自定义次数"]
    assert custom["option"] == ["意志解析作战次数"]
    assert custom["pipeline_override"]["Psychube"] == {"next": ["Combat"]}
    assert (
        custom["pipeline_override"]["SelectCombatStage"]["action"]["param"]["custom_action_param"]["stage"]
        == "Psychube-07"
    )
    count_option = data["option"]["意志解析作战次数"]
    assert count_option["pipeline_override"]["AllIn"]["action"]["param"]["custom_action_param"]["target_count"] == (
        "{作战次数}"
    )

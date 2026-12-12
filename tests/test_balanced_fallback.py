"""均衡刷材料候选遍历与 StageNotFound 兜底的离线测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent.custom.action.balanced_fallback import (
    MaterialCandidate,
    StageNotFound,
    build_material_candidates,
    planner,
    reset_planner,
)
from agent.utils.balanced_candidates import (
    StageCandidate,
    candidates_for_material,
    is_stage_unavailable,
    parse_stage_order,
)
from agent.utils.material_catalog import MaterialEntry, parse_stage_code


class _Context:
    def __init__(self, home_ok: bool = True) -> None:
        self.home_ok = home_ok
        self.run_tasks: list[str] = []
        self.pipeline: list[dict] = []
        self.nexts: list[tuple[str, list[str]]] = []

    def run_task(self, entry: str, *args: object, **kwargs: object) -> SimpleNamespace:
        self.run_tasks.append(entry)
        return SimpleNamespace(status=SimpleNamespace(failed=not self.home_ok))

    def override_pipeline(self, pipeline: dict) -> None:
        self.pipeline.append(pipeline)

    def override_next(self, node: str, next_list: list[str]) -> None:
        self.nexts.append((node, next_list))


def _entry(item_id: str, name: str, stage: str, level: str = "Hard") -> MaterialEntry:
    return MaterialEntry(item_id=item_id, name=name, stage=parse_stage_code(stage), level=level, per_run=None)


def _material(item_id: str, name: str, stages: list[str], level: str = "Hard") -> MaterialCandidate:
    return MaterialCandidate(
        entry=_entry(item_id, name, stages[0], level),
        count=1,
        candidates=[StageCandidate(s, level, parse_stage_order(s)) for s in stages],
    )


@pytest.fixture(autouse=True)
def _clean_planner() -> None:
    reset_planner()
    yield
    reset_planner()


def test_candidates_put_registered_stage_first_then_descending() -> None:
    drop_index = {"13-4E": [110103], "12-10E": [110103], "7-26E": [110103], "6-1E": [999]}

    candidates = candidates_for_material("110103", level="Hard", registered_stage="7-26", drop_index=drop_index)

    assert [c.stage for c in candidates] == ["7-26", "13-4", "12-10"]


def test_stage_unavailable_covers_larger_stages_in_same_chapter() -> None:
    assert is_stage_unavailable({"13-10"}, "13-21")
    assert is_stage_unavailable({"13-10"}, "14-1")
    assert not is_stage_unavailable({"13-10"}, "12-18")
    assert is_stage_unavailable({"MA-06"}, "MA-06")
    assert not is_stage_unavailable({"MA-06"}, "MA-04")


def test_build_material_candidates_sorted_by_count() -> None:
    catalog = {
        "110103": _entry("110103", "甲", "7-26"),
        "110203": _entry("110203", "乙", "3-13"),
    }
    counts = {"110103": 5, "110203": 1}

    candidates = build_material_candidates(catalog, counts)

    assert [c.entry.item_id for c in candidates] == ["110203", "110103"]


def test_planner_skips_failed_stage_and_moves_to_next_material() -> None:
    state = planner()
    state.begin(
        [
            _material("110103", "甲", ["7-26", "6-6"]),
            _material("110203", "乙", ["3-13"]),
        ]
    )
    state.failed_stages.add("7-26")

    first = state.next_available_candidate()
    assert first is not None and first.stage == "6-6"

    state.mark_failed("6-6")
    second = state.next_available_candidate()
    assert second is not None and second.stage == "3-13"


def test_stage_not_found_advances_to_next_candidate() -> None:
    state = planner()
    state.begin([_material("110103", "甲", ["7-26", "6-6"])])
    state.current_stage = "7-26"
    context = _Context()

    result = StageNotFound().run(context, None)  # pyright: ignore[reportArgumentType]

    assert result.success is True
    assert "7-26" in state.failed_stages
    assert context.run_tasks == ["NavigateHome"]
    assert context.pipeline[-1]["SelectCombatStage"]["action"]["param"]["custom_action_param"]["stage"] == "6-6"
    assert context.nexts[-1] == ("StageNotFound", ["Combat"])


def test_stage_not_found_ends_task_when_all_candidates_exhausted() -> None:
    state = planner()
    state.begin([_material("110103", "甲", ["7-26"])])
    state.current_stage = "7-26"
    context = _Context()

    result = StageNotFound().run(context, None)  # pyright: ignore[reportArgumentType]

    assert result.success is True
    assert state.active is False
    assert context.nexts[-1] == ("StageNotFound", [])


def test_stage_not_found_fails_when_home_unreachable() -> None:
    state = planner()
    state.begin([_material("110103", "甲", ["7-26", "6-6"])])
    state.current_stage = "7-26"
    context = _Context(home_ok=False)

    result = StageNotFound().run(context, None)  # pyright: ignore[reportArgumentType]

    assert result.success is False
    assert state.active is False

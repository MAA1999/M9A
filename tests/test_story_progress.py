"""主线进度解析、按进度选关与 RecordStoryProgress 动作的离线测试。"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from maa.define import AndRecognitionResult, OCRResult, Rect
from utils.story_progress import (
    clear_current_progress,
    get_current_progress,
    parse_main_stage,
    parse_story_progress,
    resolve_stage_for_progress,
)

from agent.custom.action.story_progress import PROGRESS_VALUE_NODE, RecordStoryProgress


@pytest.fixture(autouse=True)
def _clean_progress() -> Iterator[None]:
    clear_current_progress()
    yield
    clear_current_progress()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("《12TH-1河岸静悄悄》", (12, 1)),
        ("《1ST-3 某关卡》", (1, 3)),
        ("2ND-5", (2, 5)),
        ("3RD - 12", (3, 12)),
        ("10-4", (10, 4)),
        ("无编号文本", None),
        ("", None),
    ],
)
def test_parse_story_progress(text: str, expected: tuple[int, int] | None) -> None:
    assert parse_story_progress(text) == expected


def test_parse_main_stage() -> None:
    assert parse_main_stage("13-10") == (13, 10)
    assert parse_main_stage("1-1") == (1, 1)
    assert parse_main_stage("MA-06") is None
    assert parse_main_stage("ME-04") is None


def test_resolve_stage_returns_registered_when_progress_missing_or_unlocked() -> None:
    drop_index = {"13-10E": [111002], "11-5E": [111002]}

    assert resolve_stage_for_progress("111002", "13-10", "Hard", None, drop_index=drop_index) == "13-10"
    assert resolve_stage_for_progress("111002", "13-10", "Hard", (13, 10), drop_index=drop_index) == "13-10"
    assert resolve_stage_for_progress("111002", "13-10", "Hard", (14, 1), drop_index=drop_index) == "13-10"
    assert resolve_stage_for_progress("203", "MA-06", "None", (2, 1), drop_index=drop_index) == "MA-06"


def test_resolve_stage_falls_back_to_highest_unlocked_same_difficulty_stage() -> None:
    drop_index = {
        "13-10E": [111002],
        "12-2G": [111002],  # 故事难度，不应被 Hard 选中
        "11-5E": [111002],
        "7-12E": [111002],
        "14-1E": [111002],  # 超出当前进度
    }

    assert resolve_stage_for_progress("111002", "13-10", "Hard", (12, 1), drop_index=drop_index) == "11-5"


def test_resolve_stage_returns_none_when_no_unlocked_stage_matches() -> None:
    drop_index = {"13-10E": [111002], "11-5E": [111002]}

    assert resolve_stage_for_progress("111002", "13-10", "Hard", (1, 1), drop_index=drop_index) is None


def test_record_story_progress_reads_and_sub_detail() -> None:
    label_detail = SimpleNamespace(
        reco_id=2,
        name="BF_StoryProgressLabel",
        hit=True,
        best_result=OCRResult(box=Rect(40, 402, 160, 45), text="你在哪一幕？", score=0.96),
    )
    value_detail = SimpleNamespace(
        reco_id=3,
        name=PROGRESS_VALUE_NODE,
        hit=True,
        best_result=OCRResult(box=Rect(40, 448, 340, 42), text="《12TH-1河岸静悄悄》", score=0.99),
    )
    detail = SimpleNamespace(
        reco_id=1,
        name="BF_ReadStoryProgress",
        hit=True,
        all_results=[],
        best_result=AndRecognitionResult(
            sub_results=[label_detail, value_detail],  # pyright: ignore[reportArgumentType]
        ),
        filtered_results=[],
    )
    argv = SimpleNamespace(reco_detail=detail)

    result = RecordStoryProgress().run(SimpleNamespace(), argv)  # pyright: ignore[reportArgumentType]

    assert result.success is True
    assert get_current_progress() == (12, 1)


def test_record_story_progress_allows_continue_when_unparseable() -> None:
    argv = SimpleNamespace(
        reco_detail=SimpleNamespace(
            reco_id=10,
            name="BF_ReadStoryProgress",
            hit=True,
            best_result=SimpleNamespace(text="无法解析"),
            raw_detail=[],
        )
    )

    result = RecordStoryProgress().run(SimpleNamespace(), argv)  # pyright: ignore[reportArgumentType]

    assert result.success is True
    assert get_current_progress() is None

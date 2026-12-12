from unittest.mock import Mock

import pytest
from custom.action.complete_induction import _RESEARCHER_PAGE_LAYOUTS, CIRecord, CISelectResearchers


@pytest.mark.parametrize(
    ("hit", "state", "checks"),
    [
        ("CIResearcherBlocked", "blocked", 1),
        ("CIResearcherRecruit", "unlockable", 2),
        ("CIResearcherPrice", "unlockable", 3),
        (None, "available", 3),
    ],
)
def test_researcher_ocr_only_overrides_card_roi(
    monkeypatch: pytest.MonkeyPatch, hit: str | None, state: str, checks: int
) -> None:
    selector = CISelectResearchers()
    monkeypatch.setattr(CIRecord, "researcher_known_available", set())
    nodes = ("CIResearcherBlocked", "CIResearcherRecruit", "CIResearcherPrice")
    for page in _RESEARCHER_PAGE_LAYOUTS:
        for card in page:
            context = Mock()
            context.run_recognition_direct.return_value = None
            context.run_recognition.side_effect = [
                Mock(hit=True, box=(1, 1, 2, 2)) if name == hit else None for name in nodes
            ]
            assert selector._detect_card_state(context, card).state == state
            assert context.run_recognition.call_count == checks
            for name, call in zip(nodes[:checks], context.run_recognition.call_args_list, strict=True):
                entry, image, override = call.args
                assert entry == name
                assert image is context.tasker.controller.post_screencap.return_value.wait.return_value.get.return_value
                roi = override[name]["recognition"]["param"]["roi"]
                assert override == {name: {"recognition": {"param": {"roi": roi}}}}
                x, y, width, height = card.target
                left, top, w, h = roi
                assert x <= left < left + w <= x + width
                assert y <= top < top + h <= y + height

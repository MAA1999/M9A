import re

import pytest
from custom.action.complete_induction import _RESEARCHER_PAGE_LAYOUTS, CISelectResearchers


@pytest.mark.parametrize(
    ("recruit", "requirement"),
    [
        ("解锁", "评级6解锁"),
        ("解鎖", "評級6解鎖"),
        ("RECRUIT", "Lv.6 Required"),
        ("募集", "評定ランク6で解放"),
        ("해제", "평점 6 해제"),
    ],
)
def test_researcher_labels_on_both_pages(recruit: str, requirement: str) -> None:
    selector = CISelectResearchers()
    for page in _RESEARCHER_PAGE_LAYOUTS:
        for card in page:
            blocked = selector._get_blocked_recognition(card)
            unlockable = selector._get_unlockable_recognition(card)
            assert any(re.search(pattern, requirement) for pattern in blocked.expected)
            assert not any(re.search(pattern, recruit) for pattern in blocked.expected)
            assert any(re.search(pattern, recruit) for pattern in unlockable.expected)
            assert not any(re.search(pattern, "Recruitment") for pattern in unlockable.expected)
            x, y, width, height = card.target
            for spec in (blocked, unlockable):
                left, top, w, h = spec.roi
                assert x <= left < left + w <= x + width
                assert y <= top < top + h <= y + height

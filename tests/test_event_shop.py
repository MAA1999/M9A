from typing import cast

from maa.define import BoxAndScoreResult, Rect

from agent.custom.reco.event_shop import _shop_order


def test_shop_order_groups_rows_and_deduplicates_template_hits() -> None:
    # Python binding may deserialize result boxes as coordinate lists.
    matches = [
        BoxAndScoreResult(box=cast(Rect, coords), score=0.9)
        for coords in ([320, 274, 27, 14], [113, 517, 27, 14], [114, 276, 27, 14], [113, 275, 27, 14])
    ]
    assert [(box.x, box.y) for box in _shop_order(matches)] == [(113, 275), (320, 274), (113, 517)]

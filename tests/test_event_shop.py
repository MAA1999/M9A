from typing import cast
from unittest.mock import Mock, call

import pytest
from maa.define import BoxAndScoreResult, OCRResult, Rect

from agent.custom.reco.event_shop import EventShopFind, _shop_order


def test_shop_order_groups_rows_and_deduplicates_template_hits() -> None:
    # Python binding may deserialize result boxes as coordinate lists.
    matches = [
        BoxAndScoreResult(box=cast(Rect, coords), score=0.9)
        for coords in ([320, 274, 27, 14], [113, 517, 27, 14], [114, 276, 27, 14], [113, 275, 27, 14])
    ]
    assert [(box.x, box.y) for box in _shop_order(matches)] == [(113, 275), (320, 274), (113, 517)]


@pytest.mark.parametrize("korean", [False, True])
def test_shop_find_reads_count_and_skips_only_available_cards(korean: bool) -> None:
    context, argv = Mock(), Mock()
    context.get_hit_count.return_value = 1
    boxes = [Rect(x, 438, 67 if korean else 27, 15) for x in (125, 362, 600)]
    matches = [BoxAndScoreResult(box=box, score=0.9) for box in boxes]
    labels = Mock(hit=True, box=boxes[0], filtered_results=matches)
    positive = Mock(hit=True, box=boxes[2], raw_detail={})
    # 第一张售罄，第二张此前买不起，应返回第三张。
    context.run_recognition.side_effect = [*([labels] if korean else [None, labels]), None, positive, positive]

    result = EventShopFind().analyze(context, argv)

    assert result is not None and result.box == boxes[2]
    node = "EventShopLimitCountKR" if korean else "EventShopLimitCount"
    roi = [667, 435, 30, 22] if korean else [596, 434, 73, 24]
    assert context.run_recognition.call_args == call(node, argv.image, {node: {"roi": roi}})


def test_shop_find_uses_full_rows_without_template_hits() -> None:
    context, argv = Mock(), Mock()
    context.get_hit_count.return_value = 1
    rows = [OCRResult(box=Rect(x, 436, 124, 17), score=0.99, text="Purchase limit: 2") for x in (337, 102)]
    context.run_recognition.side_effect = [None, None, Mock(hit=True, box=rows[0].box, filtered_results=rows)]

    result = EventShopFind().analyze(context, argv)

    assert result is not None and result.box == rows[0].box
    assert context.run_recognition.call_args == call("EventShopLimitText", argv.image)

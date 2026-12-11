from collections.abc import Iterable

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition
from maa.define import BoxAndScoreResult, OCRResult, Rect
from utils.maa_types import is_hit, results_as


def _shop_order(matches: Iterable[BoxAndScoreResult]) -> list[Rect]:
    # 同一标签可能被两种底色的模板同时命中，同一行的框也会有一两个像素的高度差。
    remaining = sorted((Rect(*match.box) for match in matches), key=lambda box: box.y)
    ordered: list[Rect] = []
    while remaining:
        row_end = remaining[0].y + remaining[0].h
        row = sorted((box for box in remaining if box.y < row_end), key=lambda box: box.x)
        remaining = [box for box in remaining if box.y >= row_end]
        right = 0
        for box in row:
            if box.x >= right:
                ordered.append(box)
                right = box.x + box.w
    return ordered


@AgentServer.custom_recognition("EventShopFind")
class EventShopFind(CustomRecognition):
    def analyze(self, context: Context, argv: CustomRecognition.AnalyzeArg) -> CustomRecognition.AnalyzeResult | None:
        labels = context.run_recognition("EventShopLimitLabel", argv.image)
        skip = context.get_hit_count("EventShopCannotBuy")
        boxes = _shop_order(results_as(labels, BoxAndScoreResult))
        if not boxes:
            # 其他活动的标签样式可能不同，仍接受原先能完整读出的限购行。
            text = context.run_recognition("EventShopLimitText", argv.image)
            rows = _shop_order(results_as(text, OCRResult))
            if skip < len(rows):
                return CustomRecognition.AnalyzeResult(box=rows[skip], detail={"source": "EventShopLimitText"})
            return None
        for box in boxes:
            # 以「限购」字样定行，再整行读数量，避免小字号的数字被检测器切到另一个框。
            roi = [box.x - 4, box.y - 4, box.w + 46, box.h + 9]
            limit = context.run_recognition("EventShopLimitCount", argv.image, {"EventShopLimitCount": {"roi": roi}})
            if not is_hit(limit):
                continue
            if skip:
                skip -= 1
                continue
            return CustomRecognition.AnalyzeResult(box=box, detail=limit.raw_detail)
        return None

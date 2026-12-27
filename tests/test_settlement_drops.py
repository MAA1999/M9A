import types
from pathlib import Path

import numpy as np
import pytest
from maa.define import BoxAndScoreResult, OCRResult, RecognitionDetail, Rect
from PIL import Image

from agent.utils import settlement_drops
from agent.utils.settlement_drops import (
    MAX_SWIPES,
    count_roi,
    filter_digit_colors,
    read_battle_drops,
    read_frame_count,
)

_ICON_BOX = (1131, 555, 83, 56)
_EMPTY_IMG = np.zeros((720, 1280, 3), dtype=np.uint8)


def _icon_detail(box: tuple[int, int, int, int] | None) -> RecognitionDetail:
    rect = Rect(*box) if box is not None else None
    return RecognitionDetail(
        reco_id=1,
        name="DropRegionRec",
        algorithm="TemplateMatch",
        hit=rect is not None,
        box=rect,
        all_results=[],
        filtered_results=[],
        best_result=BoxAndScoreResult(rect, 0.99) if rect is not None else None,
        raw_detail={},
        raw_image=np.zeros((1, 1, 3), dtype=np.uint8),
        draw_images=[],
    )


def _text_detail(text: str, roi: list[int]) -> RecognitionDetail:
    rect = Rect(*roi)
    return RecognitionDetail(
        reco_id=2,
        name="DropCountRec",
        algorithm="OCR",
        hit=bool(text),
        box=rect,
        all_results=[],
        filtered_results=[OCRResult(rect, 0.9, text)] if text else [],
        best_result=OCRResult(rect, 0.9, text) if text else None,
        raw_detail={},
        raw_image=np.zeros((1, 1, 3), dtype=np.uint8),
        draw_images=[],
    )


class _FakeController:
    """最小 controller 桩：记录滑动与截图次数。"""

    def __init__(self) -> None:
        self.swipes: list[tuple[int, int, int, int, int]] = []
        self.screencaps = 0
        self.resolution = (1280, 720)

    def post_screencap(self) -> "_FakeController":
        self.screencaps += 1
        return self

    def wait(self) -> "_FakeController":
        return self

    def get(self) -> np.ndarray:
        return _EMPTY_IMG

    def post_swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> "_FakeController":
        self.swipes.append((x1, y1, x2, y2, duration))
        return self


class _FakeContext:
    """按「每屏一帧」的脚本返回图标匹配与数量 OCR；记录数量 ROI。"""

    def __init__(self, frames: list[tuple[tuple[int, int, int, int] | None, str]]) -> None:
        self.controller = _FakeController()
        self.tasker = types.SimpleNamespace(controller=self.controller)
        self._frames = frames
        self.count_rois: list[list[int]] = []

    def _current_frame(self) -> tuple[tuple[int, int, int, int] | None, str]:
        index = min(max(self.controller.screencaps - 1, 0), len(self._frames) - 1)
        return self._frames[index]

    def run_recognition(self, name: str, image: object, override: dict) -> RecognitionDetail | None:
        icon_box, text = self._current_frame()
        if name == settlement_drops.DROP_REGION_NODE:
            return _icon_detail(icon_box)
        roi = override[name]["recognition"]["param"]["roi"]
        self.count_rois.append(roi)
        return _text_detail(text, roi)


@pytest.fixture(autouse=True)
def _no_settle_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settlement_drops, "SWIPE_SETTLE_SECONDS", 0)


def test_filter_digit_colors_keeps_gray_digits_only() -> None:
    """只留近灰白（数字）像素：彩色、过暗、过亮一律抹白。"""
    img = np.array([[[200, 200, 200], [200, 100, 50], [20, 20, 20], [250, 250, 250]]], dtype=np.uint8)
    result = filter_digit_colors(img)
    assert result[0, 0, 0] == 0  # 中灰 → 保留为黑
    assert result[0, 1, 0] == 255  # 彩色 → 抹白
    assert result[0, 2, 0] == 255  # 过暗 → 抹白
    assert result[0, 3, 0] == 255  # 过亮 → 抹白


def test_count_roi_matches_drop_core_constants() -> None:
    """数量区域与 drop_core 相同：box.x+22, y=613, box.w-44, 高 17。"""
    assert count_roi(list(_ICON_BOX)) == [1153, 613, 39, 17]


def test_count_roi_clamps_when_icon_is_too_narrow() -> None:
    """图标比数字区偏移还窄时宽度夹到 0，不把负宽度 roi 交给 OCR。"""
    assert count_roi([100, 555, 40, 56]) == [122, 613, 0, 17]
    assert count_roi([100, 555, 44, 56]) == [122, 613, 0, 17]
    assert count_roi([100, 555, 45, 56]) == [122, 613, 1, 17]


def test_read_frame_count_parses_digits() -> None:
    context = _FakeContext([(_ICON_BOX, "x300")])
    assert read_frame_count(context, _EMPTY_IMG, "203") == 300  # pyright: ignore[reportArgumentType]
    assert context.count_rois == [[1153, 613, 39, 17]]


def test_read_frame_count_none_without_icon() -> None:
    """图标未命中时不读数量，按未掉落处理。"""
    context = _FakeContext([(None, "300")])
    assert read_frame_count(context, _EMPTY_IMG, "203") is None  # pyright: ignore[reportArgumentType]
    assert context.count_rois == []


def test_read_frame_count_none_when_ocr_has_no_digits() -> None:
    context = _FakeContext([(_ICON_BOX, "")])
    assert read_frame_count(context, _EMPTY_IMG, "203") is None  # pyright: ignore[reportArgumentType]


def test_read_battle_drops_swipes_until_match() -> None:
    """首屏未命中时横向滑动重试，命中即返回。"""
    context = _FakeContext([(None, ""), (_ICON_BOX, "2")])
    assert read_battle_drops(context, "203") == 2  # pyright: ignore[reportArgumentType]
    assert len(context.controller.swipes) == 1
    assert context.controller.swipes[0][0] == settlement_drops.SWIPE_FROM[0]


def test_read_battle_drops_none_after_max_swipes() -> None:
    """滑满次数仍未命中返回 None。"""
    context = _FakeContext([(None, "")])
    assert read_battle_drops(context, "203") is None  # pyright: ignore[reportArgumentType]
    assert len(context.controller.swipes) == MAX_SWIPES


class _DropFlowContext:
    """多材料结算页桩：每屏是 item_id → (图标 box, 数量文字) 的映射。"""

    def __init__(self, frames: list[dict[int, tuple[tuple[int, int, int, int], str]]]) -> None:
        self.controller = _FakeController()
        self.tasker = types.SimpleNamespace(controller=self.controller)
        self._frames = frames
        self.count_rois: list[list[int]] = []
        self.run_tasks: list[str] = []

    def _current_frame(self) -> dict[int, tuple[tuple[int, int, int, int], str]]:
        index = min(max(self.controller.screencaps - 1, 0), len(self._frames) - 1)
        return self._frames[index]

    def run_recognition(self, name: str, image: object, override: dict) -> RecognitionDetail:
        if name == settlement_drops.DROP_REGION_NODE:
            template = override[name]["recognition"]["param"]["template"][0]
            item_id = int(template.rsplit("Item-", 1)[1].removesuffix(".png"))
            frame = self._current_frame()
            return _icon_detail(frame[item_id][0] if item_id in frame else None)
        if name == settlement_drops.DROP_COUNT_NODE:
            roi = override[name]["recognition"]["param"]["roi"]
            self.count_rois.append(roi)
            for box, text in self._current_frame().values():
                if settlement_drops.count_roi(list(box)) == roi:
                    return _text_detail(text, roi)
            return _text_detail("", roi)
        # 颜色校验节点：测试只看命中与否。
        return _icon_detail((0, 0, 10, 10))

    def run_task(self, entry: str, *args: object, **kwargs: object) -> object:
        self.run_tasks.append(entry)
        return None


_FLOW_BOX = (100, 555, 83, 56)
_HELPER_BOX = (300, 555, 83, 56)


@pytest.fixture
def _drop_state(monkeypatch: pytest.MonkeyPatch) -> type[settlement_drops.DropRecognitionState]:
    state = settlement_drops.DropRecognitionState
    monkeypatch.setattr(state, "_loaded", True)
    monkeypatch.setattr(state, "drop_index", {"3-13E": [110201]})
    monkeypatch.setattr(state, "id_to_name", {110201: "测试材料"})
    monkeypatch.setattr(state, "id_to_rarity", {110201: "blue"})
    monkeypatch.setattr(state, "current_drops", {})
    monkeypatch.setattr(state, "total_drops", {})
    monkeypatch.setattr(state, "_recognition_enabled", False)
    monkeypatch.setattr(state, "_user_id", "test-user")
    monkeypatch.setattr(state, "_version", "test-ver")
    return state


def test_run_drop_recognition_reads_counts_and_uploads(
    _drop_state: type[settlement_drops.DropRecognitionState],
) -> None:
    """上报表内关卡：读材料计数、辅助项不计数、上报载荷带上数量与关卡。"""
    context = _DropFlowContext(
        [
            {110201: (_FLOW_BOX, "2"), 205: (_HELPER_BOX, "")},
            {},
        ]
    )
    calls: list[tuple[dict[str, object], str, int, int]] = []

    def upload(payload: dict[str, object], version: str, width: int, height: int) -> bool:
        calls.append((payload, version, width, height))
        return True

    assert settlement_drops.run_drop_recognition(
        context,  # pyright: ignore[reportArgumentType]
        "3-13",
        "Hard",
        3,
        upload=upload,
    )
    assert _drop_state.current_drops == {110201: 2}
    assert _drop_state.total_drops == {110201: 2}  # 辅助项 205 不进累计
    assert len(context.count_rois) == 1  # 辅助项不做数量 OCR
    assert calls == [
        (
            {
                "userId": "test-user",
                "levelId": "3-13厄险",
                "total": 3,
                "item": [{"name": "测试材料", "num": 2, "id": 110201}],
            },
            "test-ver",
            1280,
            720,
        )
    ]


def test_run_drop_recognition_accumulates_without_upload(
    _drop_state: type[settlement_drops.DropRecognitionState],
) -> None:
    """没有私有上报模块时照常识别并累计（Android / dev 不再退回另一套识别）。"""
    context = _DropFlowContext([{110201: (_FLOW_BOX, "2")}, {}])
    assert settlement_drops.run_drop_recognition(context, "3-13", "Hard", 1)  # pyright: ignore[reportArgumentType]
    assert _drop_state.total_drops == {110201: 2}


def test_run_drop_recognition_rolls_back_out_of_range_counts(
    _drop_state: type[settlement_drops.DropRecognitionState],
) -> None:
    """数量超出合理范围时丢弃本场：current 与刚计入的 total 都要回滚，也不上报。"""
    _drop_state.total_drops = {110201: 1}
    context = _DropFlowContext([{110201: (_FLOW_BOX, "20")}, {}])
    calls: list[object] = []

    def upload(payload: dict[str, object], version: str, width: int, height: int) -> bool:
        calls.append(payload)
        return True

    assert settlement_drops.run_drop_recognition(
        context,  # pyright: ignore[reportArgumentType]
        "3-13",
        "Hard",
        1,
        upload=upload,
    )
    assert _drop_state.current_drops == {}
    assert _drop_state.total_drops == {110201: 1}
    assert calls == []


def test_rare_drop_screenshot_converts_bgr_to_rgb(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _drop_state: type[settlement_drops.DropRecognitionState]
) -> None:
    """MaaFW 截图是 BGR；存盘前转成 RGB，否则红蓝互换。"""
    monkeypatch.setattr(settlement_drops, "get_runtime_paths", lambda: types.SimpleNamespace(debug_dir=tmp_path))
    image = np.array([[[0, 0, 10]]], dtype=np.uint8)  # BGR: 红=10
    saved = settlement_drops._record_rare_drop_screenshot(  # pyright: ignore[reportPrivateUsage]
        image, {"yellow": 2, "purple": 0}, False
    )
    assert saved is True
    files = list(tmp_path.rglob("*.png"))
    assert len(files) == 1
    with Image.open(files[0]) as png:
        assert png.convert("RGB").getpixel((0, 0)) == (10, 0, 0)

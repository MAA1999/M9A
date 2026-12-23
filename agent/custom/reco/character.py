from dataclasses import dataclass, field
from typing import Literal, cast

import numpy as np
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition
from maa.define import BoxAndScoreResult, Rect
from PIL import Image
from utils.logger import logger
from utils.maa_types import is_hit, results_as
from utils.params import parse_params

_BASE_WIDTH = 1280
_BASE_HEIGHT = 720

_GRID_LEFT = 123.33
_CARD_WIDTH = 149.33
_COLUMN_STEP = 178.67
_COLUMN_COUNT = 6

_VIEW_TOP = 84
_VIEW_BOTTOM = 675
_CANDIDATE_Y_MAX = 620
_MARKER_ROI_TOP = 66
_MARKER_ROI_BOTTOM = 640
_MARKER_ROI_X_OFFSET = 137
_MARKER_ROI_WIDTH = 25

_MAX_CLICK_ATTEMPTS = 2
_MAX_SCAN_SWIPES = 60
_STABLE_PAGES = 2
_MARKER_SEPARATION = 24
_SCROLL_CARRY_MIN = 180
_SCROLL_CARRY_MAX = 480


@dataclass(frozen=True)
class _Marker:
    column: int
    y: int
    kind: Literal["red", "new"]
    score: float
    click_box: tuple[int, int, int, int]

    def matches(self, other: "_Marker") -> bool:
        return self.column == other.column and self.kind == other.kind and abs(self.y - other.y) <= _MARKER_SEPARATION


@dataclass
class _GridState:
    phase: Literal["scan", "done", "failed"] = "scan"
    scan_signature: np.ndarray | None = None
    scroll_signature: np.ndarray | None = None
    scan_stable: int = 0
    scan_swipes: int = 0
    cached_markers: list[_Marker] | None = None
    cached_grid_signature: np.ndarray | None = None
    processed: list[_Marker] = field(default_factory=list)
    pending: _Marker | None = None
    pending_attempts: int = 0
    returning_from_detail: bool = False
    fail_reason: str = ""


@AgentServer.custom_recognition("CharacterGridScan")
class CharacterGridScan(CustomRecognition):
    """角色列表角标扫描与纵向翻页状态机。

    参数格式：
    {
        "query": "candidate" | "ack" | "scroll" | "done" | "failed",
        "threshold": 0.85
    }

    query：
    - candidate: 返回当前页红点或 NEW 卡片的可见安全点击框
    - ack:       已通过详情页标志复核并确认候选，防止不消失的角标被重复点击
    - scroll:    当前页无候选时向上翻页，连续两次页面不变后判定到底
    - done:      已确认列表底部，交给 NavigateHome 收尾
    - failed:    扫描达到上限，交给显式失败动作
    """

    _states: dict[int, _GridState] = {}

    @classmethod
    def _state(cls, task_id: int) -> _GridState:
        return cls._states.setdefault(task_id, _GridState())

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | None:
        try:
            params = parse_params(argv.custom_recognition_param, "query", "threshold")
        except ValueError as error:
            logger.error(f"[CharacterGrid] 参数解析失败：{error}")
            return None

        query = params["query"]
        threshold = params["threshold"]
        if not isinstance(query, str) or query not in {
            "candidate",
            "ack",
            "scroll",
            "done",
            "failed",
        }:
            logger.error(f"[CharacterGrid] 无效 query：{query!r}")
            return None
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
            logger.error(f"[CharacterGrid] 无效 threshold：{threshold!r}")
            return None
        threshold_float = float(threshold)
        if threshold_float < 0.0 or threshold_float > 1.0:
            logger.error(f"[CharacterGrid] threshold 必须在 [0, 1] 内：{threshold_float}")
            return None

        task_id = int(argv.task_detail.task_id)
        state = self._state(task_id)
        if query == "candidate":
            return self._analyze_candidate(context, argv, state, threshold_float)
        if query == "ack":
            return self._analyze_ack(context, argv, state, threshold_float)
        if query == "scroll":
            return self._analyze_scroll(argv, state)
        if query == "done":
            result = self._analyze_done(state, threshold_float)
        else:
            result = self._analyze_failed(state, threshold_float)
        if result is not None:
            self._states.pop(task_id, None)
        return result

    def _analyze_candidate(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
        state: _GridState,
        threshold: float,
    ) -> CustomRecognition.AnalyzeResult | None:
        if state.phase != "scan":
            return None

        normalized_bgr = self._normalized_bgr(argv.image)
        normalized_rgb = np.ascontiguousarray(normalized_bgr[:, :, ::-1])
        signature = self._page_signature(normalized_rgb)
        grid_signature = self._grid_signature(normalized_rgb)
        markers: list[_Marker] | None = None
        if state.scan_signature is None:
            state.scan_signature = signature
            markers = self._detect_markers(context, normalized_bgr, threshold)
            self._remember_grid(state, markers, grid_signature)
        elif state.returning_from_detail:
            reusable = self._can_reuse_grid(state, grid_signature)
            state.scan_signature = signature
            state.pending = None
            state.pending_attempts = 0
            state.returning_from_detail = False
            if reusable:
                markers = self._reuse_markers(context, normalized_bgr, state, threshold)
            if markers is None:
                markers = self._detect_markers(context, normalized_bgr, threshold)
                self._remember_grid(state, markers, grid_signature)
                logger.debug("[CharacterGrid] 已从详情返回，页面变化或局部复核失败，回退整页扫描")
        elif not self._same_page(signature, state.scan_signature):
            markers = self._detect_markers(context, normalized_bgr, threshold)
            carried = [
                marker
                for marker in markers
                if any(_same_card_after_scroll(processed, marker) for processed in state.processed)
            ]
            state.scan_signature = signature
            state.processed = carried
            state.pending = None
            state.pending_attempts = 0
            self._remember_grid(state, markers, grid_signature)
            logger.debug(f"[CharacterGrid] 翻页后保留 {len(carried)} 个已检查角标")
        else:
            markers = self._detect_markers(context, normalized_bgr, threshold)
            self._remember_grid(state, markers, grid_signature)

        if state.pending is not None:
            pending_match = next((marker for marker in markers if marker.matches(state.pending)), None)
            if pending_match is None:
                state.processed.append(state.pending)
                logger.debug(
                    f"[CharacterGrid] 已处理候选：kind={state.pending.kind}, "
                    f"column={state.pending.column + 1}, y={state.pending.y}"
                )
                state.pending = None
                state.pending_attempts = 0
            elif state.pending_attempts < _MAX_CLICK_ATTEMPTS:
                state.pending_attempts += 1
                return self._candidate_result(argv.image, pending_match, retry=True)
            else:
                reason = (
                    f"[CharacterGrid] 候选连续 {_MAX_CLICK_ATTEMPTS} 次点击后仍在列表，"
                    f"无法进入详情：kind={state.pending.kind}, column={state.pending.column + 1}, y={state.pending.y}"
                )
                return self._fail(state, reason)

        candidates = [
            marker for marker in markers if not any(marker.matches(processed) for processed in state.processed)
        ]
        candidates.sort(key=lambda marker: (marker.y, marker.column))
        if not candidates:
            return None

        candidate = candidates[0]
        state.pending = candidate
        state.pending_attempts = 1
        return self._candidate_result(argv.image, candidate, retry=False)

    def _analyze_ack(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
        state: _GridState,
        threshold: float,
    ) -> CustomRecognition.AnalyzeResult | None:
        marker = state.pending
        if state.phase != "scan" or marker is None:
            return None

        detail = context.run_recognition("FlagInCharacterDetail", argv.image)
        if not is_hit(detail):
            return None

        state.processed.append(marker)
        state.pending = None
        state.pending_attempts = 0
        state.returning_from_detail = True
        logger.info(
            f"[CharacterGrid] 已进入详情并确认候选：kind={marker.kind}, column={marker.column + 1}, y={marker.y}"
        )
        return CustomRecognition.AnalyzeResult(
            box=_scale_box((0, 0, 0, 0), argv.image.shape[1], argv.image.shape[0]),
            detail={
                "query": "ack",
                "threshold": threshold,
                "kind": marker.kind,
                "column": marker.column + 1,
            },
        )

    @staticmethod
    def _candidate_result(
        image: np.ndarray,
        marker: _Marker,
        *,
        retry: bool,
    ) -> CustomRecognition.AnalyzeResult:
        logger.info(
            f"[CharacterGrid] 命中 {marker.kind} 候选：column={marker.column + 1}, "
            f"y={marker.y}, score={marker.score:.4f}, retry={retry}"
        )
        height, width = image.shape[:2]
        return CustomRecognition.AnalyzeResult(
            box=_scale_box(marker.click_box, width, height),
            detail={
                "kind": marker.kind,
                "column": marker.column + 1,
                "score": round(marker.score, 4),
                "retry": retry,
            },
        )

    def _analyze_scroll(
        self,
        argv: CustomRecognition.AnalyzeArg,
        state: _GridState,
    ) -> CustomRecognition.AnalyzeResult | None:
        if state.phase != "scan":
            return None

        normalized_bgr = self._normalized_bgr(argv.image)
        normalized_rgb = np.ascontiguousarray(normalized_bgr[:, :, ::-1])
        signature = self._page_signature(normalized_rgb)
        if state.scroll_signature is None:
            state.scroll_signature = signature
            state.scan_stable = 0
            return self._scroll_action(state)

        if self._same_page(signature, state.scroll_signature):
            state.scan_stable += 1
        else:
            state.scroll_signature = signature
            state.scan_stable = 0

        if state.scan_stable >= _STABLE_PAGES:
            state.phase = "done"
            logger.info(f"[CharacterGrid] 连续 {_STABLE_PAGES} 次滑动后页面不变，确认到达列表底部")
            return None

        if state.scan_swipes >= _MAX_SCAN_SWIPES:
            return self._fail(state, f"向上扫描 {_MAX_SCAN_SWIPES} 次后页面仍未稳定")
        return self._scroll_action(state)

    def _scroll_action(self, state: _GridState) -> CustomRecognition.AnalyzeResult | None:
        if state.scan_swipes >= _MAX_SCAN_SWIPES:
            return self._fail(state, f"向上扫描达到 {_MAX_SCAN_SWIPES} 次上限")
        state.scan_swipes += 1
        state.cached_markers = None
        state.cached_grid_signature = None
        return CustomRecognition.AnalyzeResult(
            box=[0, 0, 0, 0],
            detail={
                "query": "scroll",
                "swipe": state.scan_swipes,
                "stable": state.scan_stable,
            },
        )

    @staticmethod
    def _fail(state: _GridState, reason: str) -> CustomRecognition.AnalyzeResult | None:
        state.phase = "failed"
        state.fail_reason = reason
        logger.error(f"[CharacterGrid] 扫描失败：{reason}")
        return None

    @staticmethod
    def _analyze_done(
        state: _GridState,
        threshold: float,
    ) -> CustomRecognition.AnalyzeResult | None:
        if state.phase != "done":
            return None
        logger.info(f"[CharacterGrid] 扫描完成（共向上翻页 {state.scan_swipes} 次）")
        return CustomRecognition.AnalyzeResult(
            box=[0, 0, 0, 0],
            detail={"query": "done", "threshold": threshold, "swipes": state.scan_swipes},
        )

    @staticmethod
    def _analyze_failed(
        state: _GridState,
        threshold: float,
    ) -> CustomRecognition.AnalyzeResult | None:
        if state.phase != "failed":
            return None
        return CustomRecognition.AnalyzeResult(
            box=[0, 0, 0, 0],
            detail={
                "query": "failed",
                "threshold": threshold,
                "reason": state.fail_reason,
            },
        )

    def _detect_markers(
        self,
        context: Context,
        normalized_bgr: np.ndarray,
        threshold: float,
        columns: tuple[int, ...] | None = None,
    ) -> list[_Marker]:
        selected_columns = columns if columns is not None else tuple(range(_COLUMN_COUNT))
        markers = self._detect_red(context, normalized_bgr, threshold, selected_columns)
        markers.extend(self._detect_new(context, normalized_bgr, threshold, selected_columns))
        return markers

    @staticmethod
    def _detect_red(
        context: Context,
        normalized_bgr: np.ndarray,
        threshold: float,
        columns: tuple[int, ...],
    ) -> list[_Marker]:
        detected: list[_Marker] = []
        for column in columns:
            card_left = _GRID_LEFT + _COLUMN_STEP * column
            roi = [
                int(round(card_left + _MARKER_ROI_X_OFFSET)),
                _MARKER_ROI_TOP,
                _MARKER_ROI_WIDTH,
                _MARKER_ROI_BOTTOM - _MARKER_ROI_TOP,
            ]
            detail = context.run_recognition(
                "CharacterGridTrustMarker",
                normalized_bgr,
                {
                    "CharacterGridTrustMarker": {
                        "recognition": {
                            "param": {
                                "roi": roi,
                                "threshold": threshold,
                            }
                        },
                    }
                },
            )
            if not is_hit(detail):
                continue

            column_markers: list[_Marker] = []
            results = sorted(
                results_as(detail, BoxAndScoreResult),
                key=lambda result: float(result.score),
                reverse=True,
            )
            for result in results:
                if float(result.score) < threshold:
                    continue
                _, top, _, bottom = _box_bounds(result.box)
                center_y = (top + bottom) // 2
                if not _VIEW_TOP <= center_y <= _CANDIDATE_Y_MAX:
                    continue
                if any(abs(center_y - marker.y) <= _MARKER_SEPARATION for marker in column_markers):
                    continue
                click_box = _click_box(column, center_y)
                if click_box is None:
                    continue
                column_markers.append(
                    _Marker(
                        column=column,
                        y=center_y,
                        kind="red",
                        score=float(result.score),
                        click_box=click_box,
                    )
                )
            detected.extend(sorted(column_markers, key=lambda marker: marker.y))
        return detected

    @staticmethod
    def _detect_new(
        context: Context,
        normalized_bgr: np.ndarray,
        threshold: float,
        columns: tuple[int, ...],
    ) -> list[_Marker]:
        detected: list[_Marker] = []
        for column in columns:
            card_left = _GRID_LEFT + _COLUMN_STEP * column
            roi = [
                int(round(card_left + 125)),
                _MARKER_ROI_TOP,
                42,
                _MARKER_ROI_BOTTOM - _MARKER_ROI_TOP,
            ]
            detail = context.run_recognition(
                "CharacterGridNewMarker",
                normalized_bgr,
                {
                    "CharacterGridNewMarker": {
                        "recognition": {
                            "param": {
                                "roi": roi,
                                "threshold": threshold,
                            }
                        },
                    }
                },
            )
            if not is_hit(detail):
                continue

            column_markers: list[_Marker] = []
            results = sorted(
                results_as(detail, BoxAndScoreResult),
                key=lambda result: float(result.score),
                reverse=True,
            )
            for result in results:
                if float(result.score) < threshold:
                    continue
                _, top, _, bottom = _box_bounds(result.box)
                center_y = (top + bottom) // 2
                if not _VIEW_TOP <= center_y <= _CANDIDATE_Y_MAX:
                    continue
                if any(abs(center_y - marker.y) <= _MARKER_SEPARATION for marker in column_markers):
                    continue
                click_box = _click_box(column, center_y)
                if click_box is None:
                    continue
                column_markers.append(
                    _Marker(
                        column=column,
                        y=center_y,
                        kind="new",
                        score=float(result.score),
                        click_box=click_box,
                    )
                )
            detected.extend(sorted(column_markers, key=lambda marker: marker.y))

        return sorted(detected, key=lambda marker: (marker.y, marker.column))

    @staticmethod
    def _remember_grid(
        state: _GridState,
        markers: list[_Marker],
        grid_signature: np.ndarray,
    ) -> None:
        state.cached_markers = list(markers)
        state.cached_grid_signature = grid_signature

    @staticmethod
    def _can_reuse_grid(state: _GridState, grid_signature: np.ndarray) -> bool:
        return (
            state.cached_markers is not None
            and state.cached_grid_signature is not None
            and CharacterGridScan._same_grid_signature(state.cached_grid_signature, grid_signature)
        )

    def _reuse_markers(
        self,
        context: Context,
        normalized_bgr: np.ndarray,
        state: _GridState,
        threshold: float,
    ) -> list[_Marker] | None:
        cached_markers = state.cached_markers
        if cached_markers is None:
            return None

        pending = min(
            (
                marker
                for marker in cached_markers
                if not any(marker.matches(processed) for processed in state.processed)
            ),
            key=lambda marker: (marker.y, marker.column),
            default=None,
        )
        if pending is None:
            logger.debug("[CharacterGrid] 同页缓存已全部处理，回退整页重扫")
            return None

        columns = (pending.column,)
        if state.processed and state.processed[-1].column != pending.column:
            columns += (state.processed[-1].column,)
        live_markers = self._detect_markers(context, normalized_bgr, threshold, columns=columns)
        fresh = next((marker for marker in live_markers if marker.matches(pending)), None)
        if fresh is None:
            return None

        updated = [marker for marker in cached_markers if marker.column not in columns]
        updated.extend(live_markers)
        updated.sort(key=lambda marker: (marker.y, marker.column))
        state.cached_markers = updated
        logger.debug(
            f"[CharacterGrid] 复用同页缓存并局部复核候选：kind={fresh.kind}, "
            f"column={fresh.column + 1}, y={fresh.y}, score={fresh.score:.4f}"
        )
        return updated

    @staticmethod
    def _normalized_bgr(image: np.ndarray) -> np.ndarray:
        if image.ndim == 2:
            bgr = np.repeat(image[..., None], 3, axis=2)
        elif image.ndim == 3 and image.shape[2] >= 3:
            bgr = image[:, :, :3]
        else:
            raise ValueError(f"unsupported image shape: {image.shape}")

        height, width = bgr.shape[:2]
        if width == _BASE_WIDTH and height == _BASE_HEIGHT:
            return np.ascontiguousarray(bgr, dtype=np.uint8)
        resized = Image.fromarray(np.ascontiguousarray(bgr, dtype=np.uint8)).resize(
            (_BASE_WIDTH, _BASE_HEIGHT),
            Image.Resampling.LANCZOS,
        )
        return np.asarray(resized, dtype=np.uint8)

    @classmethod
    def _normalized_rgb(cls, image: np.ndarray) -> np.ndarray:
        bgr = cls._normalized_bgr(image)
        return np.ascontiguousarray(bgr[:, :, ::-1])

    @staticmethod
    def _page_signature(image: np.ndarray) -> np.ndarray:
        crop = image[_VIEW_TOP:_VIEW_BOTTOM, 100:1180]
        resized = Image.fromarray(crop).convert("L").resize((16, 9), Image.Resampling.LANCZOS)
        return np.asarray(resized, dtype=np.float32)

    @staticmethod
    def _grid_signature(image: np.ndarray) -> np.ndarray:
        crop = image[_VIEW_TOP:_VIEW_BOTTOM, 100:1180]
        resized = Image.fromarray(crop).convert("L").resize((48, 27), Image.Resampling.BILINEAR)
        return np.asarray(resized, dtype=np.float32)

    @staticmethod
    def _same_grid_signature(left: np.ndarray, right: np.ndarray) -> bool:
        difference = np.abs(left - right)
        return float(difference.mean()) <= 2.5 and int((difference > 24.0).sum()) <= 8

    @staticmethod
    def _same_page(left: np.ndarray, right: np.ndarray) -> bool:
        difference = np.abs(left - right)
        mean_absolute_difference = float(difference.mean())
        changed_cells = int((difference > 12.0).sum())
        return mean_absolute_difference <= 4.5 and changed_cells <= 8


def _same_card_after_scroll(previous: _Marker, current: _Marker) -> bool:
    if previous.column != current.column or previous.kind != current.kind:
        return False
    moved_up = previous.y - current.y
    return _SCROLL_CARRY_MIN <= moved_up <= _SCROLL_CARRY_MAX


def _box_bounds(box: object) -> tuple[int, int, int, int]:
    if isinstance(box, (list, tuple)):
        left, top, width, height = (int(value) for value in box)
    else:
        rect = cast(Rect, box)
        left, top, width, height = rect.x, rect.y, rect.w, rect.h
    return left, top, left + width, top + height


def _click_box(column: int, marker_y: int) -> tuple[int, int, int, int] | None:
    top = marker_y + 30
    height = min(140, _VIEW_BOTTOM - top)
    if height < 24:
        return None
    left = int(round(_GRID_LEFT + _COLUMN_STEP * column + 35))
    return (left, top, 84, height)


def _scale_box(
    box: tuple[int, int, int, int],
    image_width: int,
    image_height: int,
) -> list[int]:
    scale_x = image_width / _BASE_WIDTH
    scale_y = image_height / _BASE_HEIGHT
    base_left, base_top, base_width, base_height = box
    left = max(0, min(image_width - 1, int(np.floor(base_left * scale_x))))
    top = max(0, min(image_height - 1, int(np.floor(base_top * scale_y))))
    right = max(left + 1, min(image_width, int(np.ceil((base_left + base_width) * scale_x))))
    bottom = max(top + 1, min(image_height, int(np.ceil((base_top + base_height) * scale_y))))
    return [left, top, right - left, bottom - top]

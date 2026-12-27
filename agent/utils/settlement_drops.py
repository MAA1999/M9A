"""结算页掉落识别与累计状态。

这里是掉落识别的唯一实现（原先 drop_core.pyx 与库存保持的自读路径各有一份）：

- `DropRecognitionState`：本次结算的掉落、累计状态、结算页读取与总结输出；
- `run_drop_recognition`：胜利后读取结算页（上报表内关卡），可选把结果交给
  `upload` 回调上报；`libs.drop_core` 现在只负责签名和发送；
- `read_battle_drops`：库存保持读单个材料的结算行（表外关卡 / 货币）。

识别流程与原 drop_core 实现对齐：模板匹配图标 → 颜色校验 → 去重叠 → 灰白像素过滤后
OCR 数量，同一场战斗取首次读到的数量，掉落行最多滑 3 次；读不到按本局没有该材料处理。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from maa.context import Context
from maa.define import BoxAndScoreResult, RecognitionDetail
from PIL import Image
from utils.i18n import t
from utils.logger import logger
from utils.maa_types import best_box, best_result_as, ocr_text
from utils.runtime_paths import get_runtime_paths

DROP_REGION_NODE = "DropRegionRec"
DROP_COUNT_NODE = "DropCountRec"
DROP_INDEX_REL_PATH = "data/combat/drop_index.json"
ITEMS_REL_PATH = "data/combat/items.json"
INTERFACE_REL_PATH = "interface.json"
USER_ID_REL_PATH = "config/user_id.txt"

COUNT_ROI_TOP = 613
COUNT_ROI_HEIGHT = 17
COUNT_ROI_DX = 22
COUNT_ROI_DW = -44
MAX_SWIPES = 3
SWIPE_FROM = (1155, 572)
SWIPE_TO = (921, 571)
SWIPE_DURATION = 500
SWIPE_SETTLE_SECONDS = 0.3

# 上报回调由调用方注入（combat.py 从 libs.drop_core 取）。
# payload 已含 userId / levelId / total / item；实现负责签名并发送。
UploadReport = Callable[[dict[str, Any], str, int, int], bool]

_Box = Sequence[int]


def _use_ansi_drop_colors() -> bool:
    client_name = os.environ.get("PI_CLIENT_NAME", "").strip().upper()
    return client_name in ("MAAPICLI", "VSCODE")


def _format_drop_item_text(item_name: str, rarity: str) -> str:
    color = DropRecognitionState.RARITY_ANSI_COLORS.get(rarity, "")
    if _use_ansi_drop_colors():
        if not color:
            return item_name
        return f"{color}{item_name}{DropRecognitionState.ANSI_RESET}"
    return html.escape(item_name)


def _format_drop_line(item_name: str, rarity: str, count: object) -> str:
    item_text = _format_drop_item_text(item_name, rarity)
    if _use_ansi_drop_colors():
        return f"  {item_text} x{count}"

    html_color = DropRecognitionState.RARITY_HTML_COLORS.get(rarity, "")
    line_text = f"{item_name} x{count}"
    escaped_line = html.escape(line_text)
    if not html_color:
        return escaped_line
    return f'<span style="color:{html_color};">{escaped_line}</span>'


def _emit_drop_message(context: Context | None, message: str) -> None:
    if _use_ansi_drop_colors() or context is None:
        logger.info(message)
        return

    pipeline_override: dict[str, Any] = {
        "DropFocusMessage": {
            "focus": {
                "Node.Action.Starting": message,
            }
        }
    }
    context.run_task("DropFocusMessage", pipeline_override=pipeline_override)


def filter_digit_colors(img: np.ndarray) -> np.ndarray:
    """近灰白像素留黑、其余抹白，得到只含数字的二值图。"""
    max_channel = np.max(img, axis=2)
    min_channel = np.min(img, axis=2)
    gray_mask = (max_channel - min_channel) < 50
    brightness = np.mean(img, axis=2)
    brightness_mask = (brightness >= 100) & (brightness <= 240)
    mask = gray_mask & brightness_mask
    result = np.ones_like(img) * 255
    result[mask] = 0
    return result


def count_roi(box: _Box) -> list[int]:
    """由图标 box 推数量文字区域。

    图标模板比 `-COUNT_ROI_DW` 窄时宽度会算成非正数；夹到 0 让 OCR 明确读空
    （按「本局没有该材料」处理，少计只会多刷一点，方向安全）。
    """
    x, _, w, _ = box[:4]
    return [x + COUNT_ROI_DX, COUNT_ROI_TOP, max(0, w + COUNT_ROI_DW), COUNT_ROI_HEIGHT]


def _best_score(detail: RecognitionDetail) -> float:
    best = best_result_as(detail, BoxAndScoreResult)
    return best.score if best is not None else 1.0


def _match_item(context: Context, img: np.ndarray, item_id: int) -> tuple[list[int], float] | None:
    """在当前帧里找该材料图标，返回 (box, score)；未命中返回 None。"""
    template = f"Items_processed/Item-{item_id}.png"
    detail = context.run_recognition(
        DROP_REGION_NODE,
        img,
        {DROP_REGION_NODE: {"recognition": {"param": {"template": [template]}}}},
    )
    box = best_box(detail)
    if box is None or detail is None:
        return None
    score = _best_score(detail)
    return [box.x, box.y, box.w, box.h], score


def _match_items(
    context: Context,
    img: np.ndarray,
    item_ids: Sequence[int],
    *,
    verify_rarity: bool,
) -> list[tuple[int, list[int], float]]:
    """把一个画面的所有候选材料匹配出来，去重叠并按 x 排序。"""
    raw_matches: list[tuple[int, list[int], float]] = []
    for item_id in item_ids:
        matched = _match_item(context, img, item_id)
        if matched is None:
            continue
        box, score = matched
        if verify_rarity and not DropRecognitionState.verify_rarity_color(context, img, box, item_id):
            logger.debug(
                f"颜色验证失败: {DropRecognitionState.get_item_name(item_id)} ({item_id}, "
                f"{DropRecognitionState.id_to_rarity.get(item_id, '?')}) at {box}"
            )
            continue
        logger.debug(f"模板匹配: {DropRecognitionState.get_item_name(item_id)} ({item_id}) at {box}, score={score:.3f}")
        raw_matches.append((item_id, box, score))
    return DropRecognitionState.filter_overlapping_matches(raw_matches)


def _read_count(context: Context, filtered_img: np.ndarray, box: _Box, label: str) -> int | None:
    """读图标下方的数量；未命中或读不到数字返回 None。"""
    roi = count_roi(box)
    count_detail = context.run_recognition(
        DROP_COUNT_NODE,
        filtered_img,
        {DROP_COUNT_NODE: {"recognition": {"param": {"roi": roi}}}},
    )
    text = ocr_text(count_detail)
    digits = re.sub(r"\D", "", text)
    if not digits:
        logger.warning(f"结算页 {label} 数量识别失败: {text!r}（roi={roi}）")
        return None
    return int(digits)


def read_frame_count(context: Context, img: np.ndarray, item_id: str, label: str = "") -> int | None:
    """在当前帧读该材料的掉落数量；未命中或读不到数字返回 None。"""
    matched = _match_item(context, img, int(item_id))
    if matched is None:
        return None
    box, _ = matched
    return _read_count(context, filter_digit_colors(img), box, label or item_id)


def read_battle_drops(context: Context, item_id: str, label: str = "") -> int | None:
    """读一局战斗的掉落数量；读不到返回 None（按未掉落处理）。"""
    for swipe in range(MAX_SWIPES + 1):
        img = context.tasker.controller.post_screencap().wait().get()
        matched = _match_items(context, img, [int(item_id)], verify_rarity=False)
        if matched:
            count = _read_count(context, filter_digit_colors(img), matched[0][1], label or item_id)
            if count is not None:
                return count
        if swipe >= MAX_SWIPES:
            break
        logger.debug(f"结算页未找到 {item_id}，横向滑动第 {swipe + 1} 次")
        context.tasker.controller.post_swipe(*SWIPE_FROM, *SWIPE_TO, SWIPE_DURATION).wait()
        time.sleep(SWIPE_SETTLE_SECONDS)
    return None


class DropRecognitionState:
    """掉落识别状态（原 drop_core.DropRecognitionState，现为公开实现）。"""

    drop_index: dict[str, list[int]] = {}
    items_data: dict[str, dict[str, dict[str, Any]]] = {}
    id_to_name: dict[int, str] = {}
    id_to_rarity: dict[int, str] = {}
    current_drops: dict[int, int] = {}
    total_drops: dict[int, int] = {}
    _loaded: bool = False
    _user_id: str = ""
    _recognition_enabled: bool = False
    _version: str = ""

    HELPER_ITEMS: set[int] = {203, 205, 1002}
    HELPER_ITEM_NAMES: dict[int, str] = {203: "利齿子儿", 205: "微尘", 1002: "启寤Ⅰ"}

    RARITY_TO_COLOR_NODE = {
        "gold": "DropRarityGold",
        "yellow": "DropRarityYellow",
        "purple": "DropRarityPurple",
        "blue": "DropRarityBlue",
        "green": "DropRarityGreen",
    }

    RARITY_ANSI_COLORS = {
        "gold": "\033[93m",
        "yellow": "\033[33m",
        "purple": "\033[95m",
        "blue": "\033[94m",
        "green": "\033[92m",
    }
    ANSI_RESET = "\033[0m"
    RARITY_HTML_COLORS = {
        "gold": "gold",
        "yellow": "goldenrod",
        "purple": "mediumorchid",
        "blue": "dodgerblue",
        "green": "forestgreen",
    }

    @classmethod
    def load_data(cls) -> None:
        if cls._loaded:
            return
        paths = get_runtime_paths()

        try:
            raw_index = json.loads(paths.resolve(DROP_INDEX_REL_PATH).read_text(encoding="utf-8"))
            if not isinstance(raw_index, dict):
                raise ValueError("drop_index.json 顶层不是对象")
            cls.drop_index = {str(key): [int(item) for item in items] for key, items in raw_index.items()}
            logger.debug(f"已加载掉落索引，共 {len(cls.drop_index)} 个关卡")
        except Exception as exc:
            logger.error(f"加载掉落索引失败: {exc}")
            cls.drop_index = {}

        try:
            raw_items = json.loads(paths.resolve(ITEMS_REL_PATH).read_text(encoding="utf-8"))
            if not isinstance(raw_items, dict):
                raise ValueError("items.json 顶层不是对象")
            cls.items_data = raw_items
            cls.id_to_name = {}
            cls.id_to_rarity = {}
            for rarity, rarity_items in cls.items_data.items():
                for item_id, item_info in rarity_items.items():
                    cls.id_to_name[int(item_id)] = str(item_info["name"])
                    cls.id_to_rarity[int(item_id)] = rarity
            logger.debug(f"已加载物品数据，共 {len(cls.id_to_name)} 个物品")
        except Exception as exc:
            logger.error(f"加载 items.json 失败: {exc}")
            cls.items_data = {}
            cls.id_to_name = {}
            cls.id_to_rarity = {}

        cls._loaded = True

    @classmethod
    def get_version(cls) -> str:
        if cls._version:
            return cls._version
        try:
            raw = json.loads(get_runtime_paths().resolve(INTERFACE_REL_PATH).read_text(encoding="utf-8"))
            cls._version = str(raw.get("version", "debug")) if isinstance(raw, dict) else "debug"
        except Exception:
            cls._version = "debug"
        return cls._version

    @classmethod
    def get_user_id(cls) -> str:
        if cls._user_id:
            return cls._user_id
        path = get_runtime_paths().config_dir / "user_id.txt"
        try:
            uid = path.read_text(encoding="utf-8").strip()
            if uid:
                cls._user_id = uid
                return uid
        except OSError:
            pass

        uid = hashlib.md5(str(uuid.getnode()).encode()).hexdigest()[:16]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(uid, encoding="utf-8")
        except OSError:
            pass
        cls._user_id = uid
        return uid

    @classmethod
    def reset_current(cls) -> None:
        cls.current_drops = {}
        cls._recognition_enabled = True

    @classmethod
    def discard_current(cls) -> None:
        """撤销本场刚计入的 current_drops，并把同样的数量从 total_drops 回滚。"""
        for item_id, count in cls.current_drops.items():
            remaining = cls.total_drops.get(item_id, 0) - count
            if remaining > 0:
                cls.total_drops[item_id] = remaining
            else:
                cls.total_drops.pop(item_id, None)
        cls.current_drops = {}

    @classmethod
    def add_drop(cls, item_id: int, count: int = 1, is_helper: bool = False) -> None:
        if not is_helper and item_id not in cls.current_drops:
            cls.current_drops[item_id] = count
            cls.total_drops[item_id] = cls.total_drops.get(item_id, 0) + count

    @classmethod
    def get_level_key(cls, stage: str, level: str) -> str:
        suffix = "E" if level == "Hard" else "G"
        return f"{stage}{suffix}"

    @classmethod
    def _get_level_id(cls, stage: str, level: str) -> str:
        difficulty = "厄险" if level == "Hard" else "故事"
        return f"{stage}{difficulty}"

    @classmethod
    def get_item_name(cls, item_id: int) -> str:
        name = cls.id_to_name.get(item_id)
        if name:
            return name
        name = cls.HELPER_ITEM_NAMES.get(item_id)
        if name:
            return name
        return str(item_id)

    @classmethod
    def verify_rarity_color(cls, context: Context, img: np.ndarray, box: _Box, item_id: int) -> bool:
        rarity = cls.id_to_rarity.get(item_id)
        if not rarity or rarity not in cls.RARITY_TO_COLOR_NODE:
            return True

        color_node = cls.RARITY_TO_COLOR_NODE[rarity]
        x, y, w, h = box[:4]
        color_roi = [x - 5, y + 76, w + 14, h - 39]
        detail = context.run_recognition(
            color_node,
            img,
            {color_node: {"recognition": {"param": {"roi": color_roi}}}},
        )
        return bool(detail is not None and detail.hit)

    @staticmethod
    def boxes_overlap(box1: _Box, box2: _Box, threshold: float = 0.5) -> bool:
        x1, y1, w1, h1 = box1[:4]
        x2, y2, w2, h2 = box2[:4]
        inter_x1 = max(x1, x2)
        inter_y1 = max(y1, y2)
        inter_x2 = min(x1 + w1, x2 + w2)
        inter_y2 = min(y1 + h1, y2 + h2)
        if inter_x1 >= inter_x2 or inter_y1 >= inter_y2:
            return False
        inter_area = (inter_x2 - inter_x1) * (inter_y2 - inter_y1)
        min_area = min(w1 * h1, w2 * h2)
        return float(inter_area) / float(min_area) >= threshold

    @staticmethod
    def filter_overlapping_matches(matches: list[tuple[int, list[int], float]]) -> list[tuple[int, list[int], float]]:
        if not matches:
            return []
        sorted_matches = sorted(matches, key=lambda item: item[2], reverse=True)
        result: list[tuple[int, list[int], float]] = []
        for item_id, box, score in sorted_matches:
            if any(DropRecognitionState.boxes_overlap(box, kept_box) for _, kept_box, _ in result):
                continue
            result.append((item_id, box, score))
        result.sort(key=lambda item: item[1][0])
        return result

    @staticmethod
    def filter_digit_colors(img: np.ndarray) -> np.ndarray:
        return filter_digit_colors(img)

    @classmethod
    def print_total_summary(cls, context: Context | None = None) -> None:
        if not cls._recognition_enabled:
            return
        if not cls.total_drops:
            _emit_drop_message(context, t("drop.no_drops"))
            return

        _emit_drop_message(context, t("drop.summary"))
        rarity_groups: dict[str, list[tuple[int, int]]] = {
            "gold": [],
            "yellow": [],
            "purple": [],
            "blue": [],
            "green": [],
            "other": [],
        }
        for item_id, count in cls.total_drops.items():
            rarity = cls.id_to_rarity.get(item_id, "other")
            if rarity not in rarity_groups:
                rarity = "other"
            rarity_groups[rarity].append((item_id, count))

        for rarity in ("gold", "yellow", "purple", "blue", "green", "other"):
            items = rarity_groups[rarity]
            if not items:
                continue
            items.sort(key=lambda item: item[1], reverse=True)
            _emit_drop_message(context, f"[{t(f'drop.rarity.{rarity}')}]")
            for item_id, count in items:
                _emit_drop_message(context, _format_drop_line(cls.get_item_name(item_id), rarity, count))

    @classmethod
    def reset_total(cls) -> None:
        cls.total_drops = {}
        cls._recognition_enabled = False

    @classmethod
    def report_drops(
        cls,
        stage: str,
        level: str,
        current_times: int,
        width: int,
        height: int,
        upload: UploadReport,
    ) -> bool:
        """组装上报载荷并交给注入的 upload（drop_core 只做签名 + 发送）。"""
        items: list[dict[str, Any]] = []
        for item_id, count in cls.current_drops.items():
            if count <= 0:
                continue
            items.append({"name": cls.get_item_name(item_id), "num": count, "id": item_id})

        total = current_times if current_times > 0 else 1
        level_id = cls._get_level_id(stage, level)
        payload: dict[str, Any] = {
            "userId": cls.get_user_id(),
            "levelId": level_id,
            "total": total,
            "item": items,
        }
        result = upload(payload, cls.get_version(), width, height)
        if result:
            logger.debug(f"掉落上报成功: {level_id}, {len(items)} 种物品")
        else:
            logger.error("掉落上报失败")
        return result


def _count_for_match(
    context: Context,
    filtered_img: np.ndarray,
    item_id: int,
    box: list[int],
    item_name: str,
    item_count_cache: dict[int, int],
    failed_recognition_ids: set[int],
) -> int | None:
    """读一个材料的数量；失败时沿用本场已读到的缓存，并记入失败集合等后续划屏重试。"""
    count = _read_count(context, filtered_img, box, item_name)
    if count is not None:
        item_count_cache[item_id] = count
        return count
    if item_id in item_count_cache:
        cached = item_count_cache[item_id]
        logger.warning(f"数量识别失败: {item_name}，使用缓存数量 x{cached}")
        return cached
    logger.warning(f"数量识别失败: {item_name}，记录并跳过，等待后续滑动重试")
    failed_recognition_ids.add(item_id)
    return None


def _check_drop_ranges() -> bool:
    """按品质检查本场掉落数量是否在合理范围；不合范围时丢弃本次读数。"""
    rarity_counts = {"yellow": 0, "purple": 0, "blue": 0, "green": 0}
    for item_id, count in DropRecognitionState.current_drops.items():
        rarity = DropRecognitionState.id_to_rarity.get(item_id, "")
        if rarity in rarity_counts:
            rarity_counts[rarity] += count

    valid_ranges = {
        "yellow": (0, 4),
        "purple": (0, 8),
        "blue": (0, 16),
        "green": (0, 28),
    }
    valid = True
    for rarity, (min_count, max_count) in valid_ranges.items():
        if not (min_count <= rarity_counts[rarity] <= max_count):
            logger.warning(
                f"掉落数据异常: {rarity} 材料数量 {rarity_counts[rarity]} 超出合理范围 [{min_count}, {max_count}]"
            )
            valid = False
    if not valid:
        logger.warning("掉落数据超出合理范围，已丢弃本次数据")
    return valid


def _record_rare_drop_screenshot(
    img: np.ndarray,
    rarity_counts: dict[str, int],
    screenshot_saved: bool,
) -> bool:
    """黄/紫高价值掉落第一次达标时留一张截图，返回是否已保存过。"""
    should_save = rarity_counts["yellow"] >= 2 or rarity_counts["purple"] >= 5
    if not should_save or screenshot_saved:
        return screenshot_saved
    try:
        timestamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
        dir_path = get_runtime_paths().debug_dir / "rare_drops"
        filename = f"{DropRecognitionState.get_user_id()}_{timestamp}.png"
        dir_path.mkdir(parents=True, exist_ok=True)
        # MaaFW 的截图数组是 BGR，直接给 Pillow 会红蓝互换。
        Image.fromarray(np.ascontiguousarray(img[:, :, ::-1])).save(dir_path / filename, "PNG")
        logger.info(
            f"检测到高价值掉落 (黄{rarity_counts['yellow']} 紫{rarity_counts['purple']})，"
            f"已保存截图: {dir_path / filename}"
        )
        return True
    except Exception as exc:
        logger.error(f"保存高价值掉落截图失败: {exc}")
        return screenshot_saved


def run_drop_recognition(
    context: Context,
    stage: str,
    level: str,
    current_times: int,
    *,
    upload: UploadReport | None = None,
) -> bool:
    """执行一次结算页掉落识别。

    `upload` 为 None（没有 drop_core）时照常识别并累计，只是不上报。
    """
    DropRecognitionState.load_data()
    DropRecognitionState.reset_current()

    width, height = context.tasker.controller.resolution
    level_key = DropRecognitionState.get_level_key(stage, level)
    reportable_items = DropRecognitionState.drop_index.get(level_key, [])
    if not reportable_items:
        logger.warning(f"关卡 {level_key} 没有掉落验证数据，跳过掉落识别")
        return True

    possible_items = list(set(reportable_items) | DropRecognitionState.HELPER_ITEMS)
    helper_items = DropRecognitionState.HELPER_ITEMS

    recognized_ids: set[int] = set()
    rare_drop_counts = {"yellow": 0, "purple": 0}
    screenshot_saved = False
    item_count_cache: dict[int, int] = {}
    failed_recognition_ids: set[int] = set()

    for swipe_count in range(MAX_SWIPES + 1):
        img = context.tasker.controller.post_screencap().wait().get()
        matched_items = _match_items(context, img, possible_items, verify_rarity=True)
        filtered_img = filter_digit_colors(img) if matched_items else img

        for item_id, box, _ in matched_items:
            is_helper = item_id in helper_items
            item_name = DropRecognitionState.get_item_name(item_id)

            if is_helper:
                logger.debug(f"掉落(辅助): {item_name}")
                DropRecognitionState.add_drop(item_id, 1, is_helper=True)
                recognized_ids.add(item_id)
                continue

            count = _count_for_match(
                context,
                filtered_img,
                item_id,
                box,
                item_name,
                item_count_cache,
                failed_recognition_ids,
            )
            if count is None:
                continue

            logger.debug(f"掉落: {item_name} x{count}")

            if item_id not in recognized_ids:
                rarity = DropRecognitionState.id_to_rarity.get(item_id, "")
                if rarity in rare_drop_counts:
                    rare_drop_counts[rarity] += count
                    screenshot_saved = _record_rare_drop_screenshot(img, rare_drop_counts, screenshot_saved)

            DropRecognitionState.add_drop(item_id, count, is_helper=is_helper)
            recognized_ids.add(item_id)
            failed_recognition_ids.discard(item_id)

        if not matched_items or swipe_count >= MAX_SWIPES:
            break

        context.tasker.controller.post_swipe(*SWIPE_FROM, *SWIPE_TO, SWIPE_DURATION).wait()
        time.sleep(SWIPE_SETTLE_SECONDS)

    if failed_recognition_ids:
        failed_items = [DropRecognitionState.get_item_name(item_id) for item_id in failed_recognition_ids]
        logger.warning(f"以下物品在所有滑动中均未能成功识别数量: {', '.join(failed_items)}")

    if DropRecognitionState.current_drops and not _check_drop_ranges():
        DropRecognitionState.discard_current()
        return True

    if recognized_ids:
        if DropRecognitionState.current_drops:
            _emit_drop_message(context, t("drop.stats"))
            for item_id, count in DropRecognitionState.current_drops.items():
                item_name = DropRecognitionState.get_item_name(item_id)
                rarity = DropRecognitionState.id_to_rarity.get(item_id, "")
                _emit_drop_message(context, _format_drop_line(item_name, rarity, count))
        else:
            _emit_drop_message(context, t("drop.empty_report"))

        if upload is not None:
            DropRecognitionState.report_drops(stage, level, current_times, width, height, upload)
    else:
        _emit_drop_message(context, t("drop.none_recognized"))

    return True

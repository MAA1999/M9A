import json
import re
import time
from pathlib import Path
from typing import Any

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils.logger import logger
from utils.maa_types import best_box, ocr_text
from utils.maafocus import focus
from utils.material_catalog import colorize_name
from utils.runtime_paths import get_runtime_paths
from utils.warehouse_snapshot import load_snapshot_file, save_snapshot_file, snapshot_bucket

from .record_id import RecordID


def parse_count_from_text(text: str) -> int | None:
    """从 OCR 文本中提取数量候选：取最长数字组（真实数量位数多于边缘噪声）。

    Args:
        text: OCR 识别文本（可能含逗号分隔符及噪声字符）。

    Returns:
        解析出的数量；文本中无数字时返回 None。
    """
    groups = re.findall(r"\d+", text.replace(",", ""))
    if not groups:
        return None
    return int(max(groups, key=len))


@AgentServer.custom_action("WarehouseInventoryScan")
class WarehouseInventoryScan(CustomAction):
    """仓库材料数量识别：扫描仓库素材页所有已配模板的材料，记录数量并落盘 JSON。

    与 BalancedFarmingAnalyze 的差异：
    - 不选关卡，只做"识别 + 保存"
    - 数据源为 data/combat/items.json 的完整材料表（按稀有度分组）
    - 输出到 config/warehouse_inventory.json（可被未来功能复用）
    - 模板缺失的材料跳过并记录状态，预留未来扩展
    """

    # 材料表：全部可刷取材料（items.json，按稀有度分组）
    _ITEMS_PATH = "data/combat/items.json"
    # 输出文件：仓库数量快照（未来功能读取此文件）
    _OUTPUT_PATH = "config/warehouse_inventory.json"
    # 仓库列表最多翻页次数（往返扫描：向下 6 屏 + 向上 6 屏，
    # 保证每个材料至少被读到 2-3 次，便于用众数纠正单次误读）
    _MAX_SCROLL_PAGES = 12

    # ---- 滑动参数（1280x720 基准） ----
    _SCROLL_X = 640  # 滑动固定横坐标（列表中心）
    _SCROLL_Y_TOP = 230  # 滑动起始/结束的屏幕上方 y
    _SCROLL_Y_BOTTOM = 560  # 滑动起始/结束的屏幕下方 y
    _SCROLL_DURATION_MS = 1000  # 每次滑动耗时
    _SCROLL_SETTLE_SLEEP = 1.5  # 每屏滚动后等待列表稳定
    _SCROLL_TO_TOP_PAGES = 6  # 扫描前回顶的滑动次数
    _SCROLL_TO_TOP_SLEEP = 0.8  # 回顶每次滑动后的等待

    # ---- 数量识别 ROI 参数 ----
    _SCREEN_HEIGHT = 720  # 屏幕高度（1280x720 基准）
    _COUNT_ROI_HEIGHT = 30  # 数量 ROI 高度
    _COUNT_ROI_DX_RATIO = 0.25  # 横向 ROI 起点 = 图标 x + w * 0.25
    _COUNT_ROI_DW_RATIO = -0.5  # 横向 ROI 宽度增量 = -w * 0.5（只取中部一半）
    _TALL_ICON_MIN_HEIGHT = 80  # 高/矮图标分组阈值
    _TALL_ICON_TOP_OFFSETS = (82, 85, 90, 95)  # 高图标：数字在图标顶 +N px
    _SHORT_ICON_BOTTOM_OFFSETS = (2, 6, 10)  # 矮图标：数字在图标底 +N px

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        try:
            with open(get_runtime_paths().resolve(self._ITEMS_PATH), encoding="utf-8") as f:
                items_by_rarity: dict[str, dict[str, dict[str, Any]]] = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logger.error(f"读取材料映射表失败: {self._ITEMS_PATH}, {e}")
            focus(context, "warehouse.read_failed")
            return CustomAction.RunResult(success=False)

        # 扁平化全部材料，记录来源稀有度分组
        materials: dict[str, dict[str, Any]] = {}
        for rarity, items in items_by_rarity.items():
            for item_id, info in items.items():
                materials[item_id] = {**info, "rarity": rarity}

        # 只保留有模板的材料（预留扩展：模板缺失的材料跳过，未来补模板即生效）
        with_template = {item_id: info for item_id, info in materials.items() if self._has_template(item_id)}
        if not with_template:
            logger.error(f"没有任何材料模板可用（{self._ITEMS_PATH} 与 image/Warehouse/ 不匹配）")
            focus(context, "warehouse.read_failed")
            return CustomAction.RunResult(success=False)

        # 每页都对全部材料做匹配，收集多次读数；
        # 单次读数可能被稀有度装饰条干扰（如 3→31、1→11、231→21），
        # 通过往返多轮扫描收集多次读数，用众数（出现最多的值）纠正。
        readings: dict[str, list[int]] = {item_id: [] for item_id in with_template}
        # 图标已找到但数量识别失败的材料，不能按 0 计，需排除出候选
        unreadable: set[str] = set()

        # 三段往返扫描：向下滚 → 向上滚 → 再向下滚，每个材料经过屏幕 2-3 次，
        # 收集多次读数后用众数消除单次误读。
        # 注意：先回到列表顶部再开始扫描，确保顶部材料被完整覆盖；
        # 固定扫描 12 屏：实测顶部材料（金/黄，列表最前）只经过 2 次屏幕，
        # 无法凑满 3 次，因此"全部材料 ≥3 次读数"的提前退出条件永不成立，
        # 故不做提前退出，跑满 12 屏保证覆盖与多次读数。
        focus(context, "warehouse.scanning")
        logger.info("回滚到列表顶部")
        for _ in range(self._SCROLL_TO_TOP_PAGES):
            context.tasker.controller.post_swipe(
                self._SCROLL_X, self._SCROLL_Y_TOP, self._SCROLL_X, self._SCROLL_Y_BOTTOM, self._SCROLL_DURATION_MS
            ).wait()
            time.sleep(self._SCROLL_TO_TOP_SLEEP)
        segment = max(self._MAX_SCROLL_PAGES // 3, 2)
        for page in range(self._MAX_SCROLL_PAGES):
            logger.info(f"仓库扫描第 {page + 1}/{self._MAX_SCROLL_PAGES} 屏")
            img = context.tasker.controller.post_screencap().wait().get()
            for item_id in with_template:
                found, count = self._recognize_item(context, img, item_id, with_template[item_id]["name"])
                if not found:
                    continue
                if count is None:
                    unreadable.add(item_id)
                else:
                    readings[item_id].append(count)
            # 按方向滚动（三段：下 → 上 → 下）
            if page < segment:
                start_y, end_y = self._SCROLL_Y_BOTTOM, self._SCROLL_Y_TOP  # 第一段向下
            elif page < segment * 2:
                start_y, end_y = self._SCROLL_Y_TOP, self._SCROLL_Y_BOTTOM  # 第二段向上
            else:
                start_y, end_y = self._SCROLL_Y_BOTTOM, self._SCROLL_Y_TOP  # 第三段向下
            logger.debug(f"第 {page + 1} 屏后滚动 ({start_y}->{end_y})")
            context.tasker.controller.post_swipe(
                self._SCROLL_X, start_y, self._SCROLL_X, end_y, self._SCROLL_DURATION_MS
            ).wait()
            time.sleep(self._SCROLL_SETTLE_SLEEP)

        counts: dict[str, int] = {}
        skipped: list[str] = []
        for item_id, values in readings.items():
            label = colorize_name(with_template[item_id]["name"], with_template[item_id]["rarity"])
            if values:
                counts[item_id] = self._best_count(values)
                if len(set(values)) > 1:
                    logger.debug(f"材料 {label} 多次读数不一致 {values}，取 {counts[item_id]}")
            elif item_id in unreadable:
                logger.warning(f"材料 {label} 数量识别失败，跳过")
                skipped.append(item_id)
            else:
                logger.warning(f"仓库中未找到材料 {label}，按 0 计")
                counts[item_id] = 0

        if not counts:
            logger.error("没有任何材料识别成功，终止任务")
            focus(context, "warehouse.read_failed")
            return CustomAction.RunResult(success=False)

        # 落盘 JSON：包含数量快照 + 元信息，供未来功能读取。
        # 顺序与 data/combat/items.json 一致：按品质等级（金→黄→紫→蓝→绿）排列，
        # 同品级内按 items.json 中的条目顺序（with_template 保留了该插入顺序）。
        scanned = {item_id: counts[item_id] for item_id in with_template if item_id in counts}
        # 保留本次没扫的既有读数（如库存保持的角色页读数）与其时间戳，避免被整表重写挤掉。
        # 过滤条件是本次扫描范围 with_template：图标已找到但数量没读出来的材料不算"有读数"，
        # 留着旧值会被规划当成新鲜读数用（旧值偏高就误判达标、不再刷）。
        kept: dict[str, Any] = {}
        carry: dict[str, Any] = {}
        previous = snapshot_bucket(load_snapshot_file(Path(self._OUTPUT_PATH)), RecordID.current_account_id())
        prev_counts = previous.get("counts")
        if isinstance(prev_counts, dict):
            kept = {k: v for k, v in prev_counts.items() if k not in with_template}
        if "currency_updated_at" in previous:
            carry["currency_updated_at"] = previous["currency_updated_at"]
        output = {
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "counts": {**kept, **scanned},
            "skipped": [item_id for item_id in with_template if item_id in skipped],
            "materials": {
                item_id: {
                    "name": with_template[item_id]["name"],
                    "rarity": with_template[item_id]["rarity"],
                }
                for item_id in with_template
            },
            **carry,
        }
        try:
            self._write_snapshot(output)
        except OSError as e:
            logger.error(f"写入库存数据失败: {self._OUTPUT_PATH}, {e}")
            focus(context, "warehouse.save_failed")
            return CustomAction.RunResult(success=False)

        summary = ", ".join(
            f"{colorize_name(with_template[item_id]['name'], with_template[item_id]['rarity'])}x{counts[item_id]}"
            for item_id in with_template
            if item_id in counts
        )
        logger.info(f"已读取仓库材料数量: {summary}")
        # 提示覆盖整个材料目录，包括缺模板的材料。快照的 skipped 仍只记录数量无法读取的材料。
        focus(context, "warehouse.finished", count=len(scanned), skipped=len(materials) - len(scanned))
        logger.debug(f"库存数据已保存到 {self._OUTPUT_PATH}")
        if skipped:
            names = "、".join(
                colorize_name(with_template[item_id]["name"], with_template[item_id]["rarity"]) for item_id in skipped
            )
            logger.warning(f"本次数量识别失败已跳过: {names}")

        return CustomAction.RunResult(success=True)

    def _write_snapshot(self, output: dict[str, Any]) -> None:
        """把本次扫描结果写进当前账号的桶，其余账号的读数原样保留。

        落盘复用 utils.warehouse_snapshot 的原子写入（临时文件 + os.replace）：
        失败时清理临时文件并原样抛出，不会在 _OUTPUT_PATH 留下损坏的部分 JSON。
        """
        out_path = Path(self._OUTPUT_PATH)
        data = load_snapshot_file(out_path)
        bucket = snapshot_bucket(data, RecordID.current_account_id())
        bucket.clear()
        bucket.update(output)
        save_snapshot_file(data, out_path)

    def _has_template(self, item_id: str) -> bool:
        """模板文件是否存在（image/Warehouse/Item-<id>.png）。"""
        return Path(f"resource/base/image/Warehouse/Item-{item_id}.png").exists()

    def _best_count(self, values: list[int]) -> int:
        """从多次读数中选最可信的数量。

        误读模式：稀有度装饰条可能被 OCR 并入数字（3→31、1→11），
        或数字被截断（231→21）。因此：
        1. 众数（出现最多的值）优先——真实读数通常重复出现；
        2. 无众数时取最小值——装饰条并入（读大）是实测中最常见的
           误读方向（金羊毛 1→11、双蛇权杖 3→31），取最小可消除；
           截断误读（231→21）相对少见，且配合往返多轮扫描时
           真值更可能重复出现形成众数。
        """
        from collections import Counter

        counter = Counter(values)
        most_common = counter.most_common()
        if len(most_common) > 1 and most_common[0][1] > most_common[1][1]:
            return most_common[0][0]
        # 无众数：取最小值（装饰条误读把数字读大，取最小消除此类误读）
        return min(values)

    def _recognize_item(self, context: Context, img: Any, item_id: str, name: str = "") -> tuple[bool, int | None]:
        """匹配单个材料图标并识别其下方数量。

        Returns:
            (是否找到图标, 数量)，图标找到但数量识别失败时数量为 None。
        """
        # order_by=Score：默认按位置取最左达标框，同族近似图标会串号取到别家数量；
        # green_mask：典类模板仅保留徽记区域（其余涂纯绿），把跨材料近似匹配压到阈值之下
        reco_detail = context.run_recognition(
            "BF_ItemIcon",
            img,
            {
                "BF_ItemIcon": {
                    "recognition": {
                        "param": {
                            "template": f"Warehouse/Item-{item_id}.png",
                            "order_by": "Score",
                            "green_mask": True,
                        }
                    }
                }
            },
        )
        box = best_box(reco_detail)
        if box is None:
            return False, None

        x, y, w, h = box
        # 数量数字在格子底部固定位置。实测（2026-08-06）：
        # - 高图标材料（金/紫/蓝，h≥80）：数字在「图标顶 +82~95px」
        # - 矮图标材料（绿/蓝，h<80）：数字在「图标底 +0~26px」
        # 按图标高度选择偏移组，避免跨组混读引入装饰条噪声。
        # 数量数字居中于图标；横向只取图标中部一半（数字区），
        # 避免把两侧装饰竖线卷入（金羊毛数字 1 + 装饰线会被 OCR 读成 11）。
        # 实测（2026-08-06）：50% 宽已覆盖 1~5 位数（如 test 材料 20023/1919）；
        # 放宽到 70% 会把金色装饰条卷入（金羊毛 1 读成 7、长青剑全空），不可取。
        dx = int(w * self._COUNT_ROI_DX_RATIO)
        dw = int(w * self._COUNT_ROI_DW_RATIO)
        dh = self._COUNT_ROI_HEIGHT
        if h >= self._TALL_ICON_MIN_HEIGHT:
            offsets = self._TALL_ICON_TOP_OFFSETS
        else:
            # 矮图标（h<80）：数字在图标底 +2~10px（实测 h=78 时 top+82 命中）
            offsets = tuple(h + off for off in self._SHORT_ICON_BOTTOM_OFFSETS)
        candidates: list[int] = []
        for dy_top in offsets:
            if y + dy_top + dh > self._SCREEN_HEIGHT:
                continue
            count_roi = [x + dx, y + dy_top, w + dw, dh]
            count_detail = context.run_recognition(
                "BF_ItemCount",
                img,
                {"BF_ItemCount": {"recognition": {"param": {"roi": count_roi}}}},
            )
            text = ocr_text(count_detail)
            # 取最长数字组：真实数量位数多于边缘噪声误认的零散数字
            count = parse_count_from_text(text)
            logger.debug(f"{item_id} box={list(box)} top={dy_top} text='{text}'")
            if count is not None:
                candidates.append(count)
        if not candidates:
            logger.debug(f"材料 {name or item_id} 本屏图标已找到但数量识别失败（可能别的屏能读到）")
            return True, None
        # 多个偏移读数用 _best_count 聚合（众数优先，无众数取最长位数），
        # 与跨屏聚合策略一致，避免平局时依赖偏移顺序。
        return True, self._best_count(candidates)

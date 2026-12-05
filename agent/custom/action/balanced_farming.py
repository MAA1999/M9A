import re
import time
from collections.abc import Mapping
from typing import Any

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils.logger import logger
from utils.maa_types import best_box, ocr_text
from utils.material_catalog import SOURCE_WAREHOUSE, CatalogError, MaterialEntry, load_catalog
from utils.runtime_paths import get_runtime_paths

from .balanced_fallback import build_material_candidates, finish_planner, planner

# 本模块要跳转的 pipeline 节点（名字与 resource/base/pipeline/balanced_farming.json 一致）
ANALYZE_NODE = "BF_Analyze"
SKIPPED_NODE = "BF_Skipped"
SELECT_STAGE_NODE = "SelectCombatStage"
# 回主界面：原版共享的回家链（ResetReturnMain → ReturnMain），与 balanced_fallback 用同一个
HOME_ENTRY = "ResetReturnMain"


def balanced_candidates(catalog: Mapping[str, MaterialEntry]) -> dict[str, MaterialEntry]:
    """旧「均衡取最少」流程（`BalancedFarmingAnalyze`）的候选材料。

    两类排除：
    - 货币类材料（source=character）不在仓库页，扫不到；
    - **关卡族默认不参与**（`FamilySpec.legacy` 默认 False，必须显式置 True 才进候选）——
      洞悉本（ME/SL/SS/BW）等资源关卡族因此被整体跳过，它们只在「库存保持」里按逐材料目标刷；
      不排除的话「谁最少刷谁」会一直往洞悉本上撞。

    当前候选只剩主线材料（主线没有 family，恒参与）。

    入参必须是 `load_catalog()` 的产物而不是原始 JSON —— 目录里的仓库材料已经不写 `name`
    （显示名的单一来源是 items.json），只有经过目录构建才拿得到名称。
    """
    return {
        item_id: entry
        for item_id, entry in catalog.items()
        if entry.source == SOURCE_WAREHOUSE and entry.stage.is_legacy_farmable
    }


@AgentServer.custom_action("BalancedFarmingAnalyze")
class BalancedFarmingAnalyze(CustomAction):
    _DATA_PATH = "data/combat/balanced_farming.json"
    # 仓库列表最多翻页次数，防止滑动判断异常时死循环
    _MAX_SCROLL_PAGES = 5
    # 数量 ROI：贴图标底边、高 30px，横向只取图标中部一半（避免把格子两侧装饰竖线认成数字）。
    # 横向收窄是必需的：整宽 71x36 会把单字符「1」稀释成小目标，OCR 置信度掉到 MaaFW 默认阈值
    # 0.3 以下被丢弃（实测 110403 祝圣秘银 x1 只有 0.228，读不到数量）；中部 44x30 可回到 0.44。
    _SCREEN_HEIGHT = 720
    _COUNT_ROI_HEIGHT = 30
    _COUNT_ROI_DX_RATIO = 0.25
    _COUNT_ROI_DW_RATIO = -0.5

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        try:
            catalog = load_catalog(get_runtime_paths().resolve(self._DATA_PATH))
        except CatalogError as e:
            logger.error(f"读取材料映射表失败: {self._DATA_PATH}, {e}")
            return CustomAction.RunResult(success=False)
        materials = balanced_candidates(catalog)
        # 被排除的材料由同一份策略推导，日志与实际过滤结果不会脱节
        skipped = [
            entry.name
            for item_id, entry in catalog.items()
            if entry.source == SOURCE_WAREHOUSE and item_id not in materials
        ]
        if skipped:
            logger.info(f"均衡刷取不包含以下材料（请在「库存保持」里按目标刷取）: {'、'.join(skipped)}")
        if not materials:
            logger.error(f"材料映射表里没有可均衡刷取的材料: {self._DATA_PATH}")
            return CustomAction.RunResult(success=False)

        # 每页都对全部材料做匹配，收集多次读数；
        # 图标艺术边缘偶尔使 OCR 多认一位（膨胀型误读），取最小读数纠正
        readings: dict[str, list[int]] = {item_id: [] for item_id in materials}
        # 图标已找到但数量识别失败的材料，不能按 0 计，需排除出候选
        unreadable: set[str] = set()

        for page in range(self._MAX_SCROLL_PAGES):
            img = context.tasker.controller.post_screencap().wait().get()
            for item_id in materials:
                found, count = self._recognize_item(context, img, item_id, materials[item_id].name)
                if not found:
                    continue
                if count is None:
                    unreadable.add(item_id)
                else:
                    readings[item_id].append(count)
            pending = [item_id for item_id in materials if not readings[item_id]]
            if not pending:
                break
            # 还有材料没读到数量，向下翻一屏继续找
            logger.debug(f"第 {page + 1} 屏未读到: {pending}，向下滚动")
            context.tasker.controller.post_swipe(640, 560, 640, 230, 1000).wait()
            time.sleep(1.5)

        counts: dict[str, int] = {}
        for item_id, values in readings.items():
            if values:
                counts[item_id] = min(values)
                if len(set(values)) > 1:
                    logger.warning(f"材料 {materials[item_id].name} 多次读数不一致 {values}，取最小值 {min(values)}")
            elif item_id in unreadable:
                logger.warning(f"材料 {materials[item_id].name} 数量识别失败，本次不参与均衡")
            else:
                logger.warning(f"仓库中未找到材料 {materials[item_id].name}，按 0 计")
                counts[item_id] = 0

        if not counts:
            logger.error("没有任何材料识别成功，终止任务")
            return CustomAction.RunResult(success=False)

        summary = ", ".join(f"{materials[item_id].name}x{counts[item_id]}" for item_id in sorted(counts))
        logger.info(f"仓库材料数量: {summary}")

        target_id = min(sorted(counts), key=lambda item_id: counts[item_id])
        target: MaterialEntry = materials[target_id]

        # 只有读到数量的材料参与顺延。
        candidates = build_material_candidates(materials, counts)
        planner().begin(candidates)
        # 跨材料检查全部候选，以免单个材料耗尽时停用任务。
        target_candidate = planner().next_available_candidate()
        active_material = planner().current_material()
        if active_material is not None:
            target = active_material.entry
            target_id = active_material.entry.item_id

        # 日志使用 planner 实际选中的材料和关卡。
        if target_candidate is not None and active_material is not None:
            registered = f"{target.stage.code} {target.level}"
            actual = f"{target_candidate.stage} {target_candidate.level}"
            pick = "数量最少的材料" if target_id == min(sorted(counts), key=lambda k: counts[k]) else "顺延到的材料"
            if actual != registered:
                logger.info(
                    f"{pick}: {target.name}({counts[target_id]})，登记关卡 {registered} 不可用，顺延到 {actual}"
                )
            else:
                logger.info(f"{pick}: {target.name}({counts[target_id]})，目标关卡: {actual}")

        if target_candidate is None:
            # 先从仓库返回主页，成功后才写停用标记。BF_Skipped 不负责导航。
            detail = context.run_task(HOME_ENTRY)
            if detail is None or detail.status.failed:
                logger.error("跳过均衡任务前未能回到主界面，本次按失败结束（避免把游戏留在仓库页）")
                finish_planner()
                return CustomAction.RunResult(success=False)

            logger.warning("所有参与材料的候选关卡此前都被记录为不可用，结束本任务")
            outcome = planner().persist_skip_flag()
            if outcome == "saved":
                logger.warning("已标记「跳过均衡刷材料任务」，下次运行直接跳过")
            elif outcome == "memory_only":
                logger.warning("本次未保存停用标记，下次运行会重新尝试")
            else:
                logger.error("停用标记保存失败，下次运行不会自动跳过")
            context.override_next(ANALYZE_NODE, [SKIPPED_NODE])
            return CustomAction.RunResult(success=True)

        context.override_pipeline(
            {
                "SelectCombatStage": {
                    "action": {"param": {"custom_action_param": {"stage": target_candidate.stage}}},
                    "attach": {"level": target_candidate.level},
                }
            }
        )
        planner().begin_stage_lookup(target_candidate.stage)

        return CustomAction.RunResult(success=True)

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
        dx = int(w * self._COUNT_ROI_DX_RATIO)
        dw = int(w * self._COUNT_ROI_DW_RATIO)
        dh = self._COUNT_ROI_HEIGHT
        if y + h + dh > self._SCREEN_HEIGHT:
            # 数量条被屏幕底部裁切，本屏不读，等滚动后完整出现再读
            return False, None
        count_roi = [x + dx, y + h, w + dw, dh]
        count_detail = context.run_recognition(
            "BF_ItemCount",
            img,
            {"BF_ItemCount": {"recognition": {"param": {"roi": count_roi}}}},
        )
        text = ocr_text(count_detail)
        # 取最长数字组：真实数量位数多于边缘噪声误认的零散数字
        groups = re.findall(r"\d+", text.replace(",", ""))
        logger.debug(f"{item_id} box={list(box)} text='{text}'")
        if not groups:
            logger.debug(f"材料 {name or item_id} 本屏图标已找到但数量识别失败: '{text}'")
            return True, None
        return True, int(max(groups, key=len))

"""均衡选关的两级顺延与停用。见 docs/zh_cn/develop/balanced-farming.md。"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils import logger
from utils.balanced_state import (
    STAGE_TEXT_ROI,
    StageCandidate,
    candidates_for_material,
    is_stage_unavailable,
    record_unavailable,
    set_task_skipped,
    unavailable_stages,
)
from utils.material_catalog import MaterialEntry
from utils.params import parse_params

# 单关搜索总预算（毫秒），从开始选关时计时。
LOOKUP_BUDGET_MS = 120_000

# pipeline 节点名
COMBAT_ENTRY_NODE = "Combat"
SELECT_STAGE_NODE = "SelectCombatStage"
TIMEOUT_NODE = "StageLookupTimeout"
SKIPPED_NODE = "BF_Skipped"
# 回主界面：原版共享的回家链（ResetReturnMain → ReturnMain）
HOME_ENTRY = "ResetReturnMain"


@dataclass
class MaterialCandidate:
    """一种参与本次均衡刷取的材料及其候选关卡。"""

    entry: MaterialEntry
    """材料目录里的登记信息（关卡、难度、每局掉落等）。"""

    count: int
    """仓库里的数量（决定「从少到多」的顺延顺序）。"""

    candidates: list[StageCandidate] = field(default_factory=list)
    """候选关卡：原登记关卡优先，其余按数字 `(章节, 关卡)` 降序。"""


def build_material_candidates(
    materials: Mapping[str, MaterialEntry],
    counts: Mapping[str, int],
) -> list[MaterialCandidate]:
    """按库存数量、材料 ID 升序排列有读数的材料。"""
    ordered: list[MaterialCandidate] = []
    for item_id in sorted(counts, key=lambda key: (counts[key], key)):
        entry = materials.get(item_id)
        if entry is None:
            continue
        ordered.append(
            MaterialCandidate(
                entry=entry,
                count=counts[item_id],
                candidates=candidates_for_material(
                    item_id,
                    level=entry.level,
                    registered_stage=entry.stage.code,
                ),
            )
        )
    return ordered


def build_depot_material_candidates(
    catalog: Mapping[str, MaterialEntry],
    inventory: Mapping[str, int],
    targets: Mapping[str, int],
) -> list[MaterialCandidate]:
    """库存保持只刷正缺口，最大缺口优先，其余按库存数量、材料 ID 升序。"""
    deficits: dict[str, int] = {}
    for item_id, target in targets.items():
        if target <= 0 or item_id not in catalog:
            continue
        count = inventory.get(item_id)
        if count is None:
            continue  # 没有读数 → 不参与（缺读数不等于关卡不可用）
        if count >= target:
            continue  # 已达标 → 不硬刷
        deficits[item_id] = target - count

    if not deficits:
        return []

    first = max(sorted(deficits), key=lambda key: deficits[key])
    rest = sorted((key for key in deficits if key != first), key=lambda key: (inventory[key], key))
    order = [first, *rest]

    return [
        MaterialCandidate(
            entry=catalog[item_id],
            count=inventory[item_id],
            candidates=candidates_for_material(
                item_id,
                level=catalog[item_id].level,
                registered_stage=catalog[item_id].stage.code,
            ),
        )
        for item_id in order
    ]


class BalancedFallback:
    """跨 pipeline 节点共享的任务内选关和顺延状态。"""

    def __init__(self) -> None:
        self.account_id: str = ""
        """入口采样确认的游戏 UID；为空时仅使用任务内记录。"""

        self.active: bool = False
        """本轮是否启用均衡顺延。"""

        self.materials: list[MaterialCandidate] = []
        """参与本轮的材料：第 0 个是本次先刷的，其余按库存数量从少到多。"""

        self.current_index: int = 0
        """外层遍历位置。"""

        self.candidate_index: int = 0
        """内层遍历位置。"""

        self.failed_materials: set[str] = set()
        """本轮已确认「全部候选不可用」的材料，不重复尝试。"""

        self.failed_stages: set[str] = set()
        """本次任务确认不可用的关卡，包括未能持久保存的记录。"""

        self.depot_mode: bool = False
        """库存保持只检查部分材料，耗尽候选时不写账号级停用标记。"""

        self.current_stage: str = ""
        """当前正在寻找的关卡（超时时记录它）。"""
        self.retried_blank_lookup = False

        self.lookup_started_at: float = 0.0
        """本次选关寻找的开始时刻（用于总预算）。"""

        self.swipe_count: int = 0
        """本次选关触发预算检查的扫描次数，用于日志。"""

        self.reached_far_left: bool = False
        """本次寻找命中过本章第一关后，才可以复核目标是否缺失。"""

    # ---------------------------------------------------------------- 生命周期
    def reset(self) -> None:
        """任务入口重置（每个任务各自一份）。"""
        self.account_id = ""
        self.active = False
        self.depot_mode = False
        self.materials = []
        self.current_index = 0
        self.candidate_index = 0
        self.failed_materials = set()
        self.failed_stages = set()
        self.current_stage = ""
        self.lookup_started_at = 0.0
        self.swipe_count = 0
        self.reached_far_left = False

    def begin(
        self,
        materials: Sequence[MaterialCandidate],
        *,
        account_id: str | None = None,
    ) -> None:
        """开始本轮遍历，保留 `failed_stages` 供本任务后续规划过滤。"""
        if account_id is not None:
            self.account_id = account_id
        self.materials = list(materials)
        self.current_index = 0
        self.candidate_index = 0
        self.failed_materials = set()
        self.active = True
        self.current_stage = ""
        self.lookup_started_at = 0.0
        self.swipe_count = 0
        self.reached_far_left = False

    def begin_stage_lookup(self, stage: str, *, retry_after_blank: bool = False) -> None:
        """为单次选关重置预算、计数和最左命中标记。"""
        self.current_stage = stage
        self.retried_blank_lookup = retry_after_blank
        self.lookup_started_at = time.monotonic()
        self.swipe_count = 0
        self.reached_far_left = False

    def note_swipe(self) -> None:
        """记录一次 `StageLookupBudget` 检查。"""
        self.swipe_count += 1

    def note_reached_far_left(self) -> None:
        """记录「本次寻找已经滑到本章第一关」（由 `StageLookupFarLeft` 命中时调用）。"""
        self.reached_far_left = True

    def budget_exceeded(self) -> bool:
        """寻找单个目标关卡是否超过总预算。"""
        if self.lookup_started_at <= 0:
            return False
        return (time.monotonic() - self.lookup_started_at) * 1000 >= self.lookup_budget_ms

    @property
    def lookup_budget_ms(self) -> int:
        """本次寻找的总预算（毫秒）。"""
        return LOOKUP_BUDGET_MS

    # ---------------------------------------------------------------- 遍历
    def current_material(self) -> MaterialCandidate | None:
        """当前正在尝试的材料。"""
        if self.current_index >= len(self.materials):
            return None
        return self.materials[self.current_index]

    def next_candidate(self) -> StageCandidate | None:
        """从当前材料取候选，合并任务内失败记录与账号历史进行过滤。"""
        material = self.current_material()
        if material is None:
            return None
        known = unavailable_stages(self.account_id) | self.failed_stages
        while self.candidate_index < len(material.candidates):
            candidate = material.candidates[self.candidate_index]
            self.candidate_index += 1
            if is_stage_unavailable(known, candidate.stage):
                logger.info(f"{material.entry.name}：关卡 {candidate.stage} 已在不可用清单里，顺延到下一个候选")
                continue
            return candidate
        return None

    def next_available_candidate(self) -> StageCandidate | None:
        """当前材料耗尽后继续找后续材料。全部有效候选耗尽时返回 `None`。"""
        while True:
            candidate = self.next_candidate()
            if candidate is not None:
                return candidate
            if self.all_materials_unavailable():
                return None
            # 当前材料用尽 → 记为本轮失败，换下一种材料继续
            material = self.current_material()
            if material is not None:
                logger.info(f"{material.entry.name} 的候选关卡全部不可用，顺延到下一种材料")
            self.finish_material()

    def mark_unavailable(self, stage: str) -> bool:
        """记录到任务内存，返回账号历史是否写入成功。"""
        self.failed_stages.add(str(stage))
        saved = record_unavailable(self.account_id, stage)
        if not saved:
            logger.error(f"关卡不可用记录保存失败：{stage}（本次运行内仍然生效，但下次运行不会记得）")
        return saved

    def finish_material(self) -> None:
        """当前材料的候选已全部不可用 → 标记本轮失败，移到下一种材料。"""
        material = self.current_material()
        if material is not None:
            self.failed_materials.add(material.entry.item_id)
        self.current_index += 1
        self.candidate_index = 0
        self.current_stage = ""

    def all_materials_unavailable(self) -> bool:
        """判断本轮有效参与材料是否已遍历完。"""
        return self.current_index >= len(self.materials)

    def failed_names(self) -> str:
        """收尾时用的失败材料摘要。"""
        names = [material.entry.name for material in self.materials if material.entry.item_id in self.failed_materials]
        return "、".join(names)

    def exhausted_names(self) -> list[str]:
        """按遍历顺序列出耗尽的材料，供库存保持增量汇总。"""
        return [material.entry.name for material in self.materials if material.entry.item_id in self.failed_materials]

    def persist_skip_flag(self) -> str:
        """返回 `saved`（已持久化）、`memory_only`（本次收尾）或 `failed`（写入失败）。"""
        if self.depot_mode:
            logger.info("库存保持的参与材料候选已用尽，本次结束；不写「跳过均衡刷材料任务」标记（其它材料可能仍可刷）")
            return "memory_only"

        if not self.account_id:
            logger.warning("账号未知，停用标记不会保存 —— 下次运行会重新尝试")
            return "memory_only"
        if set_task_skipped(self.account_id, True):
            return "saved"
        logger.error("「跳过均衡刷材料任务」标记保存失败，下次运行不会自动跳过")
        return "failed"


# 模块级单例：一个任务一份，跨 pipeline 节点共享
_planner = BalancedFallback()


def planner() -> BalancedFallback:
    """取本轮的顺延状态机。"""
    return _planner


def reset_planner() -> None:
    """任务入口重置顺延状态。"""
    _planner.reset()


def finish_planner() -> None:
    """关闭模块级顺延并清理搜索计时，防止干扰后续任务。"""
    _planner.active = False
    _planner.current_stage = ""
    _planner.lookup_started_at = 0.0
    _planner.swipe_count = 0


def _target_visible_on_screen(context: Context, stage: str) -> bool | None | Literal["blank"]:
    """用原图在共享 ROI 复核目标，只有明确缺失（`False`）才允许记录。

    `True` 表示目标可见，`None` 表示无法确认，`blank` 表示连续三帧没有数字。
    """
    from maa.pipeline import JOCR, JRecognitionType
    from utils.maa_types import ocr_text

    for _ in range(3):
        if context.tasker.stopping:
            return None
        capture = context.tasker.controller.post_screencap().wait()
        if not capture.succeeded:
            return None
        detail = context.run_recognition_direct(
            JRecognitionType.OCR, JOCR(roi=STAGE_TEXT_ROI, only_rec=False), capture.get()
        )
        if detail is None:
            return None
        texts = [getattr(result, "text", "") or "" for result in detail.all_results]
        texts.append(ocr_text(detail))
        if any(re.search(r"[0-9]", text) for text in texts):
            return _match_stage_number(texts, stage)
    return "blank"


def _match_stage_number(texts: list[str], stage: str) -> bool | None:
    number = stage.rsplit("-", 1)[-1]
    if not number.isdigit():
        return any(stage in text for text in texts)

    expected = number.zfill(2)
    ambiguous = False
    for text in texts:
        # 完整关卡名只取连字符右侧的序号，避免章节号被当成目标。
        for digits in re.findall(r"(?:[0-9]+-)?([0-9]+)", text):
            if len(digits) % 2:
                ambiguous = True
                continue
            pairs = [digits[i : i + 2] for i in range(0, len(digits), 2)]
            if any(int(right) != int(left) + 1 for left, right in pairwise(pairs)):
                ambiguous = True
                continue
            if expected in pairs:
                return True
    return None if ambiguous else False


@AgentServer.custom_action("StageLookupTimeout")
class StageLookupTimeout(CustomAction):
    """处理扫描尾失败、预算耗尽或最左命中，确认目标缺失后才记录并顺延。"""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        parse_params(argv.custom_action_param)
        state = planner()

        if not state.active:
            logger.error("未在关卡列表中找到目标关卡，请检查关卡配置")
            return CustomAction.RunResult(success=False)

        if context.tasker.stopping:
            logger.warning("任务正在停止，不记录关卡不可用")
            return CustomAction.RunResult(success=False)

        if not state.reached_far_left:
            # on_error 也会接收滑动失败，必须先有本次扫描的最左命中。
            logger.warning(
                f"寻找关卡 {state.current_stage} 中止，但未滑到本章第一关"
                f"（已滑动 {state.swipe_count} 次）—— 可能是滑动或截图偶发失败，"
                f"不记录关卡不可用，本次按扫描异常处理"
            )
            return CustomAction.RunResult(success=False)

        stage = state.current_stage
        if stage:
            # 最左命中仍可能漏掉同屏目标，落盘前独立复核。
            try:
                visible = _target_visible_on_screen(context, stage)
            except Exception as exc:
                logger.warning(f"关卡 {stage} 的可见性复核未完成：{exc}，不记录不可用")
                finish_planner()
                return CustomAction.RunResult(success=False)
            if visible is None or context.tasker.stopping:
                logger.warning(f"关卡 {stage} 的可见性无法确认，不记录不可用")
                finish_planner()
                return CustomAction.RunResult(success=False)
            if visible == "blank":
                home = context.run_task(HOME_ENTRY)
                if home is None or not home.status.succeeded or context.tasker.stopping:
                    finish_planner()
                    return CustomAction.RunResult(success=False)
                if state.retried_blank_lookup:
                    logger.warning(f"关卡 {stage} 两轮导航均连续三帧无数字，只跳过本次均衡任务")
                    finish_planner()
                    context.override_next(TIMEOUT_NODE, [])
                else:
                    logger.warning(f"关卡 {stage} 连续三帧无数字，从主页重新寻找同一关卡")
                    state.begin_stage_lookup(stage, retry_after_blank=True)
                    context.override_next(TIMEOUT_NODE, [COMBAT_ENTRY_NODE])
                return CustomAction.RunResult(success=True)
            if visible:
                logger.warning(f"关卡 {stage} 仍未找到，但它此刻就在屏幕上（识别到目标），本次不记录不可用")
                return CustomAction.RunResult(success=False)

            logger.warning(
                f"关卡 {stage} 找不到（已滑到本章第一关，共滑动 {state.swipe_count} 次），标记为不可用并顺延"
            )
            state.mark_unavailable(stage)

        candidate = state.next_available_candidate()

        if candidate is None:
            # 先从关卡页回主页，再写停用标记。已确认的关卡记录保留。
            detail = context.run_task(HOME_ENTRY)
            if detail is None or detail.status.failed:
                logger.error("跳过均衡任务前未能回到主界面，本次按失败结束（避免把游戏留在关卡列表页）")
                finish_planner()
                return CustomAction.RunResult(success=False)

            names = state.failed_names()
            outcome = state.persist_skip_flag()
            if outcome == "saved":
                logger.warning(
                    f"所有参与材料的候选关卡都不可用（{names}），已标记「跳过均衡刷材料任务」，下次运行直接跳过"
                )
            elif outcome == "memory_only":
                logger.warning(f"所有参与材料的候选关卡都不可用（{names}）。本次未保存停用标记，下次运行会重新尝试")
            else:
                logger.error(f"所有参与材料的候选关卡都不可用（{names}），但停用标记保存失败，下次运行不会自动跳过")
            context.override_next(TIMEOUT_NODE, [SKIPPED_NODE])
            return CustomAction.RunResult(success=True)

        material = state.current_material()
        label = material.entry.name if material else candidate.stage
        logger.info(f"{label} 顺延到关卡 {candidate.stage} {candidate.level}")

        # 换候选时同步库存目标与掉落配置。延迟导入以避免循环依赖。
        if material is not None:
            from .depot_maintain import retarget_material

            synced = retarget_material(context, material.entry.item_id, candidate.stage, candidate.level)
            if synced is False:
                logger.error(f"库存保持目标切换失败，无法把掉落记到材料 {material.entry.name}，结束本次均衡刷材料")
                detail = context.run_task(HOME_ENTRY)
                if detail is None or detail.status.failed:
                    logger.warning("结束前未能回到主界面，请检查游戏当前界面")
                context.override_next(TIMEOUT_NODE, [])
                finish_planner()
                return CustomAction.RunResult(success=False)

        # Combat 从主页开始导航。
        detail = context.run_task(HOME_ENTRY)
        if detail is None or detail.status.failed:
            logger.error("顺延到下一候选前未能回到主界面，本次按失败结束（避免从错误界面开始选关）")
            context.override_next(TIMEOUT_NODE, [])
            finish_planner()
            return CustomAction.RunResult(success=False)

        # attach 合并独立键，覆盖 level 时保留 depot_accumulate。
        context.override_pipeline(
            {
                SELECT_STAGE_NODE: {
                    "action": {"param": {"custom_action_param": {"stage": candidate.stage}}},
                    "attach": {"level": candidate.level},
                }
            }
        )
        state.begin_stage_lookup(candidate.stage)
        context.override_next(TIMEOUT_NODE, [COMBAT_ENTRY_NODE])
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("BalancedTaskSkip")
class BalancedTaskSkip(CustomAction):
    """清理顺延状态并结束本次均衡刷材料任务。具体原因由进入收尾的分支记录。"""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        parse_params(argv.custom_action_param)
        finish_planner()
        logger.info("本次任务结束")
        return CustomAction.RunResult(success=True)

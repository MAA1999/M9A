"""均衡刷材料的候选遍历与「关卡找不到」兜底。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils import logger
from utils.balanced_candidates import (
    StageCandidate,
    candidates_for_material,
    is_stage_unavailable,
)
from utils.material_catalog import MaterialEntry

# pipeline 节点名
COMBAT_ENTRY_NODE = "Combat"
SELECT_STAGE_NODE = "SelectCombatStage"
NOT_FOUND_NODE = "StageNotFound"
HOME_ENTRY = "NavigateHome"


@dataclass
class MaterialCandidate:
    """一种参与本次均衡刷取的材料及其候选关卡。"""

    entry: MaterialEntry
    count: int
    candidates: list[StageCandidate] = field(default_factory=list)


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


class BalancedFallback:
    """跨 pipeline 节点共享的本次选关状态。"""

    def __init__(self) -> None:
        self.active = False
        self.materials: list[MaterialCandidate] = []
        self.current_index = 0
        self.candidate_index = 0
        self.failed_stages: set[str] = set()
        self.failed_materials: set[str] = set()
        self.current_stage = ""

    def begin(self, materials: Sequence[MaterialCandidate]) -> None:
        self.materials = list(materials)
        self.current_index = 0
        self.candidate_index = 0
        self.failed_stages = set()
        self.failed_materials = set()
        self.current_stage = ""
        self.active = True

    def reset(self) -> None:
        self.active = False
        self.materials = []
        self.current_index = 0
        self.candidate_index = 0
        self.failed_stages = set()
        self.failed_materials = set()
        self.current_stage = ""

    def current_material(self) -> MaterialCandidate | None:
        if self.current_index >= len(self.materials):
            return None
        return self.materials[self.current_index]

    def next_candidate(self) -> StageCandidate | None:
        material = self.current_material()
        if material is None:
            return None
        while self.candidate_index < len(material.candidates):
            candidate = material.candidates[self.candidate_index]
            self.candidate_index += 1
            if is_stage_unavailable(self.failed_stages, candidate.stage):
                logger.info(f"{material.entry.name}：关卡 {candidate.stage} 已确认不可用，跳过")
                continue
            return candidate
        return None

    def next_available_candidate(self) -> StageCandidate | None:
        while True:
            candidate = self.next_candidate()
            if candidate is not None:
                return candidate
            material = self.current_material()
            if material is None:
                return None
            logger.info(f"{material.entry.name} 的候选关卡全部不可用，换下一种材料")
            self.failed_materials.add(material.entry.item_id)
            self.current_index += 1
            self.candidate_index = 0
            self.current_stage = ""

    def mark_failed(self, stage: str) -> None:
        self.failed_stages.add(str(stage))

    def failed_names(self) -> str:
        return "、".join(m.entry.name for m in self.materials if m.entry.item_id in self.failed_materials)


_planner = BalancedFallback()


def planner() -> BalancedFallback:
    return _planner


def reset_planner() -> None:
    _planner.reset()


def finish_planner() -> None:
    _planner.active = False
    _planner.current_stage = ""


@AgentServer.custom_action("StageNotFound")
class StageNotFound(CustomAction):
    """扫描轮数用尽仍未找到目标关卡：记录并换下一个候选。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        state = planner()
        if not state.active:
            logger.error("未在关卡列表中找到目标关卡，请检查关卡配置")
            return CustomAction.RunResult(success=False)

        if state.current_stage:
            logger.warning(f"关卡 {state.current_stage} 扫描完仍未找到，标记为不可用并顺延")
            state.mark_failed(state.current_stage)

        candidate = state.next_available_candidate()
        if candidate is None:
            logger.warning(f"所有参与材料的候选关卡都不可用（{state.failed_names()}），结束本次均衡刷材料任务")
            finish_planner()
            context.override_next(NOT_FOUND_NODE, [])
            return CustomAction.RunResult(success=True)

        state.current_stage = candidate.stage
        detail = context.run_task(HOME_ENTRY)
        if detail is None or detail.status.failed:
            logger.error("顺延到下一候选前未能回到主界面，本次按失败结束")
            finish_planner()
            return CustomAction.RunResult(success=False)

        context.override_pipeline(
            {
                SELECT_STAGE_NODE: {
                    "action": {"param": {"custom_action_param": {"stage": candidate.stage}}},
                    "attach": {"level": candidate.level},
                }
            }
        )
        material = state.current_material()
        label = material.entry.name if material is not None else candidate.stage
        logger.info(f"{label} 顺延到关卡 {candidate.stage} {candidate.level}")
        context.override_next(NOT_FOUND_NODE, [COMBAT_ENTRY_NODE])
        return CustomAction.RunResult(success=True)

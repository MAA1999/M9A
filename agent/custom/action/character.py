from custom.reco.character import CharacterGridScan
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils.logger import logger


@AgentServer.custom_action("CharacterGridAbort")
class CharacterGridAbort(CustomAction):
    """角色列表角标扫描异常时显式终止任务。"""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        CharacterGridScan.clear(int(argv.task_detail.task_id))
        logger.error("角色列表角标扫描失败，终止任务以避免静默漏领信任奖励")
        return CustomAction.RunResult(success=False)

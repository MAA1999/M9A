from custom.reco.cosmic_conquest import CCQRunState
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils.logger import logger


@AgentServer.custom_action("CCQCountBattle")
class CCQCountBattle(CustomAction):
    """连战场数计数：在「战斗」被点击（每场战斗开始）时执行。

    本场战斗（无论最终胜/负）计入本次最高连战场数；随后点击识别框原按钮。
    参数：无（共享状态见 custom.reco.cosmic_conquest.CCQRunState）。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        state = CCQRunState
        state.ensure_task(argv.task_detail.task_id)
        state.battles += 1
        logger.info(f"开始第 {state.battles} 场连战")

        box = argv.box
        context.tasker.controller.post_click(
            box.x + box.w // 2,
            box.y + box.h // 2,
        ).wait()
        return CustomAction.RunResult(success=True)

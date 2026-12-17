from custom.reco.cosmic_conquest import CCQRunState
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils.logger import logger


@AgentServer.custom_action("CCQCountBattle")
class CCQCountBattle(CustomAction):
    """连战场数计数：在「战斗」被点击（每场战斗开始）时执行。

    点击成功才计入本次最高连战场数（无论最终胜/负）；点击失败不计场数并返回失败。
    参数：无（共享状态见 custom.reco.cosmic_conquest.CCQRunState）。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        state = CCQRunState
        state.ensure_task(argv.task_detail.task_id)

        box = argv.box
        job = context.tasker.controller.post_click(
            box.x + box.w // 2,
            box.y + box.h // 2,
        ).wait()
        if not job.succeeded:
            logger.warning("CCQCountBattle: 点击失败，本场不计入场数")
            return CustomAction.RunResult(success=False)

        state.battles += 1
        logger.info(f"开始第 {state.battles} 场连战")
        return CustomAction.RunResult(success=True)

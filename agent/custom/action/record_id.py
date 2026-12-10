from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from maa.pipeline import JActionType, JClick
from utils.logger import logger
from utils.maa_types import iter_details, ocr_text
from utils.params import parse_params


@AgentServer.custom_action("RecordID")
class RecordID(CustomAction):
    global_user_name: str = ""
    global_id: str = ""

    @classmethod
    def current_account_id(cls) -> str:
        return cls.global_id.strip()

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        texts = {
            part.name: ocr_text(part).strip()
            for part in iter_details(argv.reco_detail)
            if part.name in ("HomeUserName", "HomeUserId")
        }
        user_name = texts.get("HomeUserName", "")
        account_id = texts.get("HomeUserId", "")
        if not account_id:
            logger.info("未识别到ID文本")
            # 用户名已变化时，上一账号的 UID 不能用于当前账号的库存快照。
            if not user_name or not RecordID.global_user_name or user_name == RecordID.global_user_name:
                account_id = RecordID.current_account_id()
        if not user_name:
            logger.info("未识别到用户名文本")
            if account_id == RecordID.global_id:
                user_name = RecordID.global_user_name

        if user_name != RecordID.global_user_name or account_id != RecordID.global_id:
            RecordID.global_user_name = user_name
            RecordID.global_id = account_id
            logger.info(f"欢迎: {user_name} - {account_id}")

        if parse_params(argv.custom_action_param).get("click") is True:
            click = context.run_action_direct(JActionType.Click, JClick(), argv.box)
            return CustomAction.RunResult(success=click is not None and click.success)
        return CustomAction.RunResult(success=True)

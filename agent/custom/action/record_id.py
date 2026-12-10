from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from maa.define import RecognitionDetail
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

    @staticmethod
    def _identity(detail: RecognitionDetail | None) -> tuple[str, str]:
        if detail is None or not detail.hit:
            return "", ""
        texts = {
            part.name: ocr_text(part).strip()
            for part in iter_details(detail)
            if part.name in ("HomeUserName", "HomeUserId")
        }
        user_name = texts.get("HomeUserName", "")
        account_id = texts.get("HomeUserId", "")
        return user_name, account_id if account_id.isascii() and account_id.isdecimal() else ""

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        params = parse_params(argv.custom_action_param)
        if params.get("clear") is True:
            RecordID.global_user_name = RecordID.global_id = ""
            return CustomAction.RunResult(success=True)

        user_name, account_id = self._identity(argv.reco_detail)
        cached_id = RecordID.current_account_id()
        same_name = bool(user_name) and user_name == RecordID.global_user_name
        if not account_id and same_name and cached_id:
            account_id = cached_id
        elif (
            not account_id
            or (cached_id and account_id != cached_id)
            or (user_name and RecordID.global_user_name and not same_name)
        ):
            capture = context.tasker.controller.post_screencap().wait()
            detail = context.run_recognition("RecordId", capture.get()) if capture.succeeded else None
            name_again, id_again = self._identity(detail)
            consistent = (not account_id or account_id == id_again) and (
                not user_name or not name_again or user_name == name_again
            )
            account_id = id_again if consistent else ""
            user_name = name_again or user_name
            # 首帧没读到 UID、复读也只补回同名用户名（UID 仍漏读）时，与第 46 行同理可复用缓存：
            # 复读用户名等于缓存用户名即证明是同一账号，不应因用户名晚一帧读到就把可复用的 UID 清掉。
            if not account_id and consistent and cached_id and user_name and user_name == RecordID.global_user_name:
                account_id = cached_id
            if not account_id:
                logger.warning("主页复读仍无法确认 UID，已清除缓存 UID")
        if not user_name and account_id and account_id == cached_id:
            user_name = RecordID.global_user_name

        if user_name != RecordID.global_user_name or account_id != RecordID.global_id:
            RecordID.global_user_name = user_name
            RecordID.global_id = account_id
            logger.info(f"欢迎: {user_name} - {account_id}")

        if params.get("click") is True:
            click = context.run_action_direct(JActionType.Click, JClick(), argv.box)
            return CustomAction.RunResult(success=click is not None and click.success)
        return CustomAction.RunResult(success=True)

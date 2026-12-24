from custom.reco.character import CharacterGridScan
from maa.agent.agent_server import AgentServer
from maa.event_sink import NotificationType
from maa.tasker import Tasker, TaskerEventSink


@AgentServer.tasker_sink()
class CharacterGridStateCleanup(TaskerEventSink):
    def on_tasker_task(
        self,
        tasker: Tasker,
        noti_type: NotificationType,
        detail: TaskerEventSink.TaskerTaskDetail,
    ) -> None:
        if noti_type in {NotificationType.Succeeded, NotificationType.Failed, NotificationType.Cancelled}:
            CharacterGridScan.clear(int(detail.task_id))

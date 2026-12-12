"""用独立的空动作发送动态 Focus，不改变当前任务的后继节点。"""

from html import escape

from maa.context import Context

from .i18n import t
from .logger import logger

_NODE = "M9AAgentFocus"


def focus(context: Context, key: str, **values: str | int) -> None:
    """发送一条纯文本进度消息。通知失败不影响战斗计数和库存写入。"""
    try:
        message = t(key, **values)
        if message == key:
            logger.warning("未找到 Agent 提示译文 {}", key)
            return
        node = {
            "action": "DoNothing",
            "pre_delay": 0,
            "post_delay": 0,
            "focus": {"Node.Action.Starting": {"content": escape(message, quote=False), "display": ["log"]}},
        }
        result = context.run_action(_NODE, pipeline_override={_NODE: node})
        if result is None or not result.success:
            logger.warning("Agent 提示未发送 {}", key)
    except Exception as exc:
        logger.warning("发送 Agent 提示失败 {}: {}", key, exc)

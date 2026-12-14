import re
from typing import Any

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition
from maa.define import RectType
from utils.logger import logger
from utils.maa_types import is_hit, ocr_results, ocr_text
from utils.params import parse_params


@AgentServer.custom_recognition("ActivityRe_releaseChapter")
class ActivityRe_releaseChapter(CustomRecognition):
    """
    识别复刻活动对应卡片

    参数格式：
    {
        "Re_release_name": "活动名（字符串或多语言数组，中文优先）"
    }

    候选在内部按标点拆分为无标点片段（alias 机制本就为规避标点误读），
    片段内部空格放宽为 ``\\\\s*`` 并整体转义；拉丁字母为主的片段额外包
    ``(?i)\\\\b…\\\\b`` 宽松正则。任一片段命中 OCR 文本即返回该卡片框，
    与引擎 OCR ``expected`` 的正则语义一致。
    """

    # 按标点拆分：OCR 常吞/误读标点，全名候选会因此失配
    SPLIT_PUNCT = "，,、。．！!？?：:；;～~…‥·•—―－‐\"'「」『』（）()《》〈〉【】[]〝〞"

    @classmethod
    def _candidates(cls, names: list[str]) -> list[str]:
        """活动名 -> 无标点候选（宽松正则），带包含去重。"""
        fragments: list[str] = []
        for name in names:
            parts: list[str] = []
            current: list[str] = []
            for char in name:
                if char in cls.SPLIT_PUNCT:
                    parts.append("".join(current))
                    current = []
                else:
                    current.append(char)
            parts.append("".join(current))
            fragments.extend(part.strip() for part in parts if part.strip())

        candidates: list[str] = []
        for fragment in fragments:
            # 片段内部空格放宽（OCR 空格噪声），其余字符全部转义
            pattern = r"\s*".join(re.escape(chunk) for chunk in fragment.split())
            if sum(1 for c in fragment if c.isascii() and c.isalpha()) > len(fragment) // 2:
                pattern = rf"(?i)\b{pattern}\b"
            if pattern in candidates or any(existing in pattern for existing in candidates):
                continue  # 已有候选是本候选的字面子串：更长候选无额外召回
            candidates = [existing for existing in candidates if existing not in pattern]
            candidates.append(pattern)
        return candidates

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | RectType | None:

        expected = parse_params(argv.custom_recognition_param, "Re_release_name")["Re_release_name"]
        # 空活动名（或全空数组）会让匹配恒真，退化成"匹配任意文本"，从而点中
        # 当期活动卡片；这里必须直接判失败，交给节点的 on_error 处理
        if isinstance(expected, str):
            name_list = [expected.strip()]
        elif isinstance(expected, list):
            name_list = [item.strip() for item in expected if isinstance(item, str)]
        else:
            name_list = []
        name_list = [item for item in name_list if item]
        if not name_list:
            logger.error(
                f"[ActivityRe_releaseChapter] Re_release_name 为空，拒绝匹配（避免退化为匹配任意文本）"
                f" | node={argv.node_name}"
            )
            return CustomRecognition.AnalyzeResult(box=None, detail={})

        # 候选推导全部走 re.escape 转义，不依赖 PipelineParser 的正则预检；
        # 回调内异常不会让节点失败，兜底按字面匹配并大声记录
        patterns: list[re.Pattern[str]] = []
        literals: list[str] = []
        for candidate in self._candidates(name_list):
            try:
                patterns.append(re.compile(candidate))
            except re.error:
                logger.error(
                    f"[ActivityRe_releaseChapter] 候选不是合法正则，按字面匹配回退"
                    f" | node={argv.node_name} | candidate={candidate!r}"
                )
                literals.append(candidate)

        def match(text: str) -> bool:
            return any(pattern.search(text) for pattern in patterns) or any(literal in text for literal in literals)

        reco_detail_1 = context.run_recognition("ActivityLeftList", argv.image)
        reco_detail_2 = context.run_recognition("ActivityDownList", argv.image)

        for result in ocr_results(reco_detail_1):
            if match(result.text):
                return CustomRecognition.AnalyzeResult(box=result.box, detail={})

        for result in ocr_results(reco_detail_2):
            if match(result.text):
                return CustomRecognition.AnalyzeResult(box=result.box, detail={})

        return CustomRecognition.AnalyzeResult(box=None, detail={})


@AgentServer.custom_recognition("FindFirstUnplayedStageByCheckmark")
class FindFirstUnplayedStageByCheckmark(CustomRecognition):
    """
    遍历定义的关卡列表。
    对每个关卡，在指定ROI进行模板匹配以查找“绿色√”图片。
    如果“绿色√”图片未找到，则认为关卡未玩过，并返回其 click_target 区域。
    如果所有关卡都找到了“绿色√”，则返回 None。

    参数格式 (custom_recognition_param):
    {
        "difficulty": "Easy" | "Normal" | "Hard",
        "mode": "Normal" | "Quickly"
        // "template_node_name": "Alarm_FindStageFlag" // (可选)
    }
    """

    # 简单难度下的关卡坐标 (x, y, w, h)
    EASY_COORDS = [
        ((449, 139, 61, 57), (339, 210, 91, 61)),  # 左上
        ((931, 178, 66, 53), (815, 240, 60, 51)),  # 右上
        ((613, 410, 66, 55), (497, 481, 61, 54)),  # 下
    ]

    # 普通/高难难度下的关卡坐标 (x, y, w, h)
    NORMAL_HARD_COORDS = [
        ((403, 143, 62, 56), (326, 209, 66, 35)),  # 左上
        ((1037, 143, 61, 60), (948, 204, 59, 53)),  # 右上
        ((378, 449, 58, 56), (286, 509, 37, 39)),  # 左下
        ((957, 477, 63, 60), (886, 517, 50, 46)),  # 右下
        ((758, 227, 63, 52), (601, 297, 80, 63)),  # 中间
    ]

    # 难度前缀映射
    PREFIX = {"Easy": "日常第", "Normal": "中等第", "Hard": "高难第"}

    def get_stage_list(self, difficulty: str) -> list[dict[str, Any]]:
        """
        根据难度返回关卡列表，每个关卡包含id、检测区域和点击区域。
        """
        if difficulty == "Easy":
            coords_data_list = self.EASY_COORDS
        elif difficulty in ("Normal", "Hard"):
            coords_data_list = self.NORMAL_HARD_COORDS
        else:
            return []

        prefix = self.PREFIX.get(difficulty, difficulty)
        return [
            {
                "id": f"{prefix}{i + 1}关",
                "checkmark_roi": list(checkmark_coord_tuple),  # 检查“√”的区域
                "click_target": list(click_target_coord_tuple),  # 未通关时点击的区域
            }
            for i, (checkmark_coord_tuple, click_target_coord_tuple) in enumerate(coords_data_list)
        ]

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | RectType | None:
        """
        遍历关卡，查找第一个未通关的关卡，返回其点击区域。
        """

        params = parse_params(argv.custom_recognition_param)
        difficulty = params.get("difficulty")
        mode = params.get("mode")
        # logger.info(f"[Checkmark] 开始检查关卡，难度: {difficulty}, 模式: {mode}")

        if not isinstance(difficulty, str):
            logger.error(f"[Checkmark] 无效难度: '{difficulty}'。")
            return None

        stages = self.get_stage_list(difficulty)
        if not stages:
            logger.error(f"[Checkmark] 无效难度: '{difficulty}'。")
            return None

        # 检查用的模板节点名，可自定义
        checkmark_node_name = params.get("template_node_name", "Alarm_FindStageFlag")
        # 根据模式选择遍历目标
        targets = [stages[-1]] if mode == "Quickly" else stages if mode == "Normal" else []

        if not targets:
            logger.error(f"[Checkmark] 无效模式: '{mode}'。")
            return None

        for stage in targets:
            sid = stage["id"]
            roi = stage["checkmark_roi"]
            click = stage["click_target"]

            logger.info(f"[Checkmark] 检查 '{sid}' 区域 {roi}。")
            # 在指定ROI区域查找“绿色√”模板
            result = context.run_recognition(
                checkmark_node_name,
                argv.image,
                pipeline_override={checkmark_node_name: {"roi": roi}},
            )

            if is_hit(result):
                # 找到“√”，说明已通关
                logger.info(f"[Checkmark] '{sid}' 已通关。")
                if mode == "Quickly":
                    # 快速模式下只检查最后一个关卡
                    return None
                continue
            else:
                # 未找到“√”，说明未通关，返回点击区域
                logger.info(f"[Checkmark] '{sid}' 未通关，返回点击区域 {click}。")
                return CustomRecognition.AnalyzeResult(
                    box=click,
                    detail={},
                )

        logger.info("[Checkmark] 所有关卡已通关。")
        return None


@AgentServer.custom_recognition("SailingRecordSelectTarget")
class SailingRecordSelectTarget(CustomRecognition):
    """
    识别航海记录界面中的目标关卡

    参数格式：
    {
        "level": 0 | 1,  // 0: 普通, 1: 困难
    }
    """

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | RectType | None:

        level = parse_params(argv.custom_recognition_param, "level")["level"]

        # level 1
        if level == 1:
            reco_detail = context.run_recognition("SailingRecordFindDifficult", argv.image)
            if is_hit(reco_detail) and reco_detail.box is not None:
                # 扩展 roi 到 click_target
                box = [
                    reco_detail.box[0] - 317,
                    reco_detail.box[1] + 25,
                    reco_detail.box[2] + 318,
                    reco_detail.box[3] + 50,
                ]
                # 识别并记录数字
                reco_detail = context.run_recognition(
                    "SailingRecordFindNormal",
                    argv.image,
                    {"SailingRecordFindNormal": {"roi": box, "only_rec": False}},
                )
                text = ocr_text(reco_detail)
                # 提取数字，支持负数
                num1 = num2 = 0
                match = re.search(r"(-?\d+)\s*~\s*(-?\d+)", text)
                if match:
                    num1, num2 = int(match.group(1)), int(match.group(2))
                SailingRecordSelectTarget.min = num1
                SailingRecordSelectTarget.max = num2
                return CustomRecognition.AnalyzeResult(box=box, detail={})
            return CustomRecognition.AnalyzeResult(box=None, detail={})

        # level 0
        if level == 0:
            reco_details = []
            for roi in [[174, 255, 140, 19], [176, 374, 137, 20], [175, 492, 125, 23]]:
                reco_detail = context.run_recognition(
                    "SailingRecordFindNormal",
                    argv.image,
                    {"SailingRecordFindNormal": {"roi": roi}},
                )
                if not is_hit(reco_detail):
                    return CustomRecognition.AnalyzeResult(box=None, detail={})
                reco_details.append(reco_detail)

            diffs, nums = [], []
            for detail in reco_details:
                # text: 所需点数20~25 或 所需点数-3~3 (含负数)
                text = ocr_text(detail)
                # 提取数字，支持负数
                match = re.search(r"(-?\d+)\s*~\s*(-?\d+)", text)
                if match:
                    num1, num2 = int(match.group(1)), int(match.group(2))
                    nums.append((num1, num2))
                    diff = num2 - num1
                    diffs.append(diff)
            index = diffs.index(max(diffs))
            SailingRecordSelectTarget.min, SailingRecordSelectTarget.max = nums[index]
            # 扩展 roi 到 click_target
            box = [
                reco_details[index].box[0] - 53,
                reco_details[index].box[1] - 42,
                reco_details[index].box[2] + 226,
                reco_details[index].box[3] + 50,
            ]
            return CustomRecognition.AnalyzeResult(box=box, detail={})

        return CustomRecognition.AnalyzeResult(box=None, detail={})


@AgentServer.custom_recognition("SailingRecordBoatRecord")
class SailingRecordBoatRecord(CustomRecognition):
    """识别选择船队界面中骰子的点数"""

    def analyze(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
    ) -> CustomRecognition.AnalyzeResult | RectType | None:

        roi = [131, 476, 24, 19]
        dices = []
        for _i in range(3):
            points = []
            for _j in range(6):
                reco_detail = context.run_recognition(
                    "SailingRecordBoatPointRecord",
                    argv.image,
                    {"SailingRecordBoatPointRecord": {"roi": roi}},
                )
                if not is_hit(reco_detail):
                    return CustomRecognition.AnalyzeResult(box=None, detail={})
                point = ocr_text(reco_detail)
                point = 0 if point in ["?", "？"] else point
                points.append(int(point))
                roi = [roi[0] + 47, roi[1], roi[2], roi[3]]
            dices.append(points)
            roi = [roi[0] + 100, roi[1], roi[2], roi[3]]
        SailingRecordBoatRecord.dices = dices
        return CustomRecognition.AnalyzeResult(box=[0, 0, 0, 0], detail={})

import re
import time
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from maa.define import OCRResult, RecognitionDetail
from utils.logger import logger
from utils.maa_types import boxed_results, is_hit, ocr_result, ocr_text
from utils.params import parse_params

# 尝试导入掉落识别模块（仅官方发布版可用）
DropRecognitionState: Any = None
run_drop_recognition: Any = None
_drop_recognition_available: bool = False
try:
    from libs.drop_core import (  # pyright: ignore[reportMissingImports]
        DropRecognitionState,
        run_drop_recognition,
    )  # pyright: ignore[reportMissingImports]

    _drop_recognition_available = True
except ImportError:
    logger.warning("掉落识别模块不可用，掉落上报功能已禁用")


@AgentServer.custom_action("SwitchCombatTimes")
class SwitchCombatTimes(CustomAction):
    """
    选择战斗次数 。

    参数格式:
    {
        "times": "目标次数"
    }
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        times = parse_params(argv.custom_action_param, "times")["times"]

        context.run_task("OpenReplaysTimes", {"OpenReplaysTimes": {"next": []}})
        context.run_task(
            "SetReplaysTimes",
            {
                "SetReplaysTimes": {
                    "template": [
                        f"Combat/SetReplaysTimesX{times}.png",
                        f"Combat/SetReplaysTimesX{times}_selected.png",
                    ],
                    "order_by": "Score",
                    "next": ["SetReplaysTimes", "FlagInStartReplay"],
                }
            },
        )

        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("PsychubeDoubleTimes")
class PsychubeDoubleTimes(CustomAction):
    """
    "识别加成次数，根据结果覆盖 PsychubeVictoryOverrideTask 中参数"
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        img = context.tasker.controller.post_screencap().wait().get()
        reco_detail = context.run_recognition(
            "PsychubeDouble",
            img,
        )

        if is_hit(reco_detail):
            text = ocr_text(reco_detail)
            pattern = "(\\d)/4"
            m = re.search(pattern, text)
            if not m:
                logger.error("未能解析 Psychube 加成次数: {}", text)
                return CustomAction.RunResult(success=True)
            times = int(m.group(1))
            expected = self._int2Chinese(times)
            context.override_pipeline(
                {
                    "PsychubeVictoryOverrideTask": {
                        "custom_action_param": {
                            "PsychubeFlagInReplayTwoTimes": {"expected": f"{expected}"},
                            "SwitchCombatTimes": {"custom_action_param": {"times": times}},
                            "PsychubeVictory": {
                                "next": [
                                    "HomeFlag",
                                    "PsychubeVictory",
                                    "[JumpBack]HomeButton",
                                    "[JumpBack]CombatEntering",
                                    "[JumpBack]HomeLoading",
                                ]
                            },
                            "PsychubeDouble": {"enabled": False},
                        }
                    }
                }
            )

        return CustomAction.RunResult(success=True)

    def _int2Chinese(self, times: int) -> str:
        Chinese = ["一", "二", "三", "四"]
        return Chinese[times - 1]


@AgentServer.custom_action("TeamSelect")
class TeamSelect(CustomAction):
    """
    队伍选择

    参数格式：
    {
        "team": "队伍选择"
    }
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        team = parse_params(argv.custom_action_param, "team")["team"]

        img = context.tasker.controller.post_screencap().wait().get()

        reco_off_old = context.run_recognition(
            "TeamlistOff",
            img,
            {"TeamlistOff": {"recognition": {"param": {"template": "Combat/TeamList_Off_old.png"}}}},
        )
        reco_open_old = context.run_recognition(
            "TeamlistOpen",
            img,
            {
                "TeamlistOpen": {
                    "recognition": {
                        "param": {
                            "roi": [940, 631, 48, 48],
                            "template": "Combat/TeamList_Open_old.png",
                        }
                    }
                }
            },
        )

        if is_hit(reco_off_old) or is_hit(reco_open_old):
            # 旧版
            target_list = [
                [794, 406],
                [794, 466],
                [797, 525],
                [798, 586],
            ]
            target = target_list[team - 1]
            flag = False
            while not flag:
                img = context.tasker.controller.post_screencap().wait().get()

                reco_open_old = context.run_recognition(
                    "TeamlistOpen",
                    img,
                    {
                        "TeamlistOpen": {
                            "recognition": {
                                "param": {
                                    "roi": [940, 631, 48, 48],
                                    "template": "Combat/TeamList_Open_old.png",
                                }
                            }
                        }
                    },
                )
                if is_hit(reco_open_old):
                    context.tasker.controller.post_click(target[0], target[1]).wait()
                    time.sleep(1)
                    flag = True
                else:
                    reco_off_old = context.run_recognition(
                        "TeamlistOff",
                        img,
                        {"TeamlistOff": {"recognition": {"param": {"template": "Combat/TeamList_Off_old.png"}}}},
                    )
                    if is_hit(reco_off_old):
                        context.tasker.controller.post_click(965, 650).wait()
                        time.sleep(1)
        else:
            # 新版
            reco_off_new = context.run_recognition(
                "TeamlistOff",
                img,
                {"TeamlistOff": {"recognition": {"param": {"template": "Combat/TeamList_Off.png"}}}},
            )
            if not is_hit(reco_off_new):
                logger.debug("未识别到队伍选择界面")
                return CustomAction.RunResult(success=False)
            flag = False
            team_names, team_uses = [], {}
            while not flag:
                img = context.tasker.controller.post_screencap().wait().get()

                reco_open_new = context.run_recognition(
                    "TeamlistOpen",
                    img,
                    {
                        "TeamlistOpen": {
                            "recognition": {
                                "param": {
                                    "roi": [36, 63, 137, 141],
                                    "template": "Combat/TeamList_Open.png",
                                }
                            }
                        }
                    },
                )
                if is_hit(reco_open_new):
                    # 识别到在队伍选择界面
                    time.sleep(2)  # 等待界面稳定
                    img = context.tasker.controller.post_screencap().wait().get()
                    reco_result = context.run_recognition("TeamListEditRoi", img)
                    if not is_hit(reco_result) or not reco_result.filtered_results:
                        logger.error("未识别到成员队列")
                        return CustomAction.RunResult(success=False)
                    else:
                        # 识别到每个队伍左上角标志，获取每个队伍的名称和按键位置
                        team_rois = boxed_results(reco_result)
                        team_name_rois, team_confirm_rois = [], []
                        for team_roi in team_rois:
                            x, y, w, h = team_roi.box
                            team_name_rois.append([x + 38, y, w + 72, h])
                            team_confirm_rois.append([x + 708, y + 73, w + 108, h + 32])
                        for i in range(len(team_name_rois)):
                            # 识别每个队伍名称
                            reco_detail = context.run_recognition(
                                "TeamListOCR",
                                img,
                                {
                                    "TeamListOCR": {
                                        "recognition": {
                                            "param": {
                                                "roi": team_name_rois[i],
                                                "ecpected": ".*",
                                                "only_rec": True,
                                            }
                                        }
                                    }
                                },
                            )
                            team_name = ocr_text(reco_detail)
                            if team_name not in team_names:
                                team_names.append(team_name)
                            # 队伍名称为新增，识别使用&使用中状态
                            reco_detail = context.run_recognition(
                                "TeamListOCR",
                                img,
                                {
                                    "TeamListOCR": {
                                        "recognition": {
                                            "param": {
                                                "roi": team_confirm_rois[i],
                                                "ecpected": "使用",
                                                "only_rec": False,
                                            }
                                        }
                                    }
                                },
                            )
                            team_use_result = ocr_result(reco_detail)
                            if not is_hit(reco_detail) or team_use_result is None:
                                team_use_text = ""
                                team_use_roi = None
                            else:
                                team_use_text = team_use_result.text
                                team_use_roi = team_use_result.box
                            team_use_status = -1
                            if "使用中" in team_use_text:
                                team_use_status = 1
                            elif "使用" in team_use_text:
                                team_use_status = 0
                            team_uses.update(
                                {
                                    team_name: {
                                        "roi": team_use_roi,
                                        "status": team_use_status,
                                    }
                                }
                            )
                        # 识别完当页所有队伍信息，判断目标队伍是否存在
                        if team > len(team_names):
                            # 目标队伍不在当页，翻页并进行下一轮识别
                            context.tasker.controller.post_swipe(980, 630, 980, 190, 1000).wait()
                            time.sleep(1)
                            continue
                        elif team <= len(team_names):
                            # 目标队伍在当前页，进行队伍选择
                            target_team_name = team_names[team - 1]
                            target_team_use = team_uses[target_team_name]
                            if target_team_use["status"] == 1:
                                # 目标队伍已是使用中，直接退出
                                exit_retry = 0
                                while exit_retry < 5:
                                    context.run_task("BackButton")
                                    time.sleep(1)
                                    img = context.tasker.controller.post_screencap().wait().get()
                                    reco_open_new = context.run_recognition(
                                        "TeamlistOpen",
                                        img,
                                        {
                                            "TeamlistOpen": {
                                                "recognition": {
                                                    "param": {
                                                        "roi": [36, 63, 137, 141],
                                                        "template": "Combat/TeamList_Open.png",
                                                    }
                                                }
                                            }
                                        },
                                    )
                                    if not is_hit(reco_open_new):
                                        # 已退出选择界面
                                        flag = True
                                        break
                                    exit_retry += 1
                                break
                            elif target_team_use["status"] == 0:
                                # 目标队伍非使用中，点击使用并自动退出当前界面
                                retry = 0
                                while True:
                                    retry += 1
                                    if retry > 5:
                                        logger.warning("队伍选择失败，超过最大重试次数")
                                        return CustomAction.RunResult(success=True)
                                    x, y, w, h = target_team_use["roi"]
                                    context.tasker.controller.post_click(x + w // 2, y + h // 2).wait()
                                    time.sleep(1)
                                    img = context.tasker.controller.post_screencap().wait().get()
                                    reco_detail = context.run_recognition("ReadyForAction", img)

                                    if is_hit(reco_detail):
                                        break

                                flag = True
                                break
                else:
                    reco_off_new = context.run_recognition(
                        "TeamlistOff",
                        img,
                        {"TeamlistOff": {"recognition": {"param": {"template": "Combat/TeamList_Off.png"}}}},
                    )
                    if is_hit(reco_off_new):
                        # 识别到不在队伍选择界面，点击打开
                        context.tasker.controller.post_click(965, 650).wait()
                        time.sleep(1)
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("CombatTargetLevel")
class CombatTargetLevel(CustomAction):
    """
    主线目标难度

    参数格式：
    {
        "level": "难度选择"
    }
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        valid_levels = {"童话", "故事", "厄险"}
        level = parse_params(argv.custom_action_param, "level")["level"]

        if not level or level not in valid_levels:
            logger.error("目标难度不存在")
            return CustomAction.RunResult(success=False)

        img = context.tasker.controller.post_screencap().wait().get()
        reco_detail = context.run_recognition("TargetLevelRec", img)

        reco_text = ocr_text(reco_detail)
        if not reco_text or not any(difficulty in reco_text for difficulty in valid_levels):
            logger.warning("未识别到当前难度")
            return CustomAction.RunResult(success=False)

        text = reco_text

        if level == "厄险":
            if "厄险" not in text:
                context.tasker.controller.post_click(1175, 265).wait()
        elif level == "故事":
            if "厄险" in text:
                context.tasker.controller.post_click(1130, 265).wait()
            elif "童话" in text:
                context.tasker.controller.post_click(1095, 265).wait()
        else:
            if "童话" not in text:
                context.tasker.controller.post_click(945, 265).wait()

        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("ActivityTargetLevel")
class ActivityTargetLevel(CustomAction):
    """
    活动目标难度

    参数格式：
    {
        "level": "难度选择"
    }
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        valid_levels = {"故事", "意外", "艰难"}
        level = parse_params(argv.custom_action_param, "level")["level"]

        node = context.get_node_data("ActivityTargetLevel")
        click = None
        if isinstance(node, dict):
            click = node.get("attach", {}).get("clicks")
        if not click:
            click = [[945, 245], [1190, 245]]

        if not level or level not in valid_levels:
            logger.error("目标难度不存在")
            return CustomAction.RunResult(success=False)

        img = context.tasker.controller.post_screencap().wait().get()
        reco_detail = context.run_recognition("ActivityTargetLevelRec", img)

        reco_text = ocr_text(reco_detail)
        if not reco_text or not any(difficulty in reco_text for difficulty in valid_levels):
            logger.warning("未识别到当前难度")
            return CustomAction.RunResult(success=False)

        cur_level = reco_text

        retry = 0

        while cur_level != level:
            retry += 1
            if retry > 10:
                logger.error("切换难度失败，超过最大重试次数，请检查选择难度是否正确")
                return CustomAction.RunResult(success=False)
            if cur_level == "故事":
                context.tasker.controller.post_click(click[1][0], click[1][1]).wait()
                time.sleep(0.5)
            elif cur_level == "艰难":
                context.tasker.controller.post_click(click[0][0], click[0][1]).wait()
                time.sleep(0.5)
            else:
                if level == "故事":
                    context.tasker.controller.post_click(click[0][0], click[0][1]).wait()
                    time.sleep(0.5)
                else:
                    context.tasker.controller.post_click(click[1][0], click[1][1]).wait()
                    time.sleep(0.5)

            img = context.tasker.controller.post_screencap().wait().get()
            reco_detail = context.run_recognition("ActivityTargetLevelRec", img)

            cur_level = ocr_text(reco_detail) or None

        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("SelectChapter")
class SelectChapter(CustomAction):
    """
    章节选择 。

    卷卡片排在一个横向列表里，目标卷可能不在当前可视区（第4卷「未选择的路」在默认
    视图右侧约一屏），此时点击节点必然 MISS，流程会空转到超时。因此进入点击循环前
    先向前翻页把目标卷卡片翻进可视区；向后翻页由 MainChapter_X 的
    [JumpBack]SwipeLeftForChapter 兜底。
    """

    # 向前翻页查找目标卷的次数上限
    MAX_SWIPES = 4

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        # 返回大章节
        context.run_task("ReturnMainStoryChapter", {"ReturnMainStoryChapter": {}})

        template = f"Combat/MainStoryChapter_{SelectCombatStage.mainStoryChapter}.png"
        override = {"SelectMainStoryChapter": {"template": template}}

        # 目标卷不在画面里时向前翻页，避免点不到卡片而空转到超时
        for _ in range(self.MAX_SWIPES):
            img = context.tasker.controller.post_screencap().wait().get()
            if is_hit(context.run_recognition("SelectMainStoryChapter", img, override)):
                break
            logger.info(f"画面中未找到 {template}，向前翻页查找")
            context.run_task("SwipeRightForChapter")

        flag, count = False, 0
        while not flag:
            context.run_task("SelectMainStoryChapter", override)
            img = context.tasker.controller.post_screencap().wait().get()
            count += 1
            # 判断是否还能匹配上大章节（位置不同/角度不同）
            rec = context.run_recognition("SelectMainStoryChapter", img, override)
            if not is_hit(rec) or count >= 5:
                flag = True

        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("SelectCombatStage")
class SelectCombatStage(CustomAction):
    # 类静态变量，用于跨任务传递关卡信息
    stage = None
    # stageName = None
    level = None
    mainStoryChapter = None

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        # 获取关卡信息
        param = parse_params(argv.custom_action_param, "stage")
        stage = param["stage"]

        node_obj = context.get_node_object("SelectCombatStage")
        if node_obj is None:
            logger.error("SelectCombatStage 节点不存在")
            return CustomAction.RunResult(success=False)
        level = node_obj.attach.get("level", "Hard")
        # 库存保持按实际掉落提前停止时，把累计节点插进胜利链（节点定义见 balanced_farming.json）。
        # 累计必须排在掉落识别之后、且两处都要挂：掉落识别命中会走它自己的 next，
        # 只写在 TargetCountVictory.next 里会被绕过（可上报关卡的实测表现是快照不更新、重复刷）。
        # 胜利横幅的点击节点（TargetCountVictoryClick）在 all_in.json 里定义一次，这里只改 next。
        depot_accumulate = bool(node_obj.attach.get("depot_accumulate", False))
        victory_tail = [*(["BF_DepotAccumulate"] if depot_accumulate else []), "TargetCountVictoryClick"]
        logger.info(f"当前关卡: {stage}, 难度: {level}")

        # 拆分关卡编号，如 "5-19" 拆为 ["5", "19"]
        parts = stage.split("-")
        if len(parts) < 2:
            logger.error(f"关卡格式错误: {stage}")
            return CustomAction.RunResult(success=False)

        mainChapter = parts[0]  # 主章节编号或资源关卡
        targetStageName = parts[1]  # 关卡序号或资源关卡编号

        # 若关卡序号为数字，补零为两位字符串
        if targetStageName.isdigit():
            targetStageName = f"{int(targetStageName):02d}"

        # 判断是否主线章节（数字），并确定大章节编号
        if mainChapter.isdigit():
            # 大章节（卷）编号：1-7 第1卷「生者与余众」，8-10 第2卷「旅行归来」，
            # 11-13 第3卷「故事的根须」，14+ 第4卷「未选择的路」（4.0 新增）
            chapter_num = int(mainChapter)
            if chapter_num <= 7:
                mainStoryChapter = 1
            elif chapter_num <= 10:
                mainStoryChapter = 2
            elif chapter_num <= 13:
                mainStoryChapter = 3
            else:
                mainStoryChapter = 4
            # 主线关卡流程
            pipeline = {
                "EnterTheShowFlag": {"next": ["MainChapter_X"]},
                "MainChapter_XEnter": {"template": [f"Combat/MainChapter_{mainChapter}Enter.png"]},
                "TargetStageName_OCR": {"expected": [f"{targetStageName}"]},
                "StageDifficulty": {"next": [f"StageDifficulty_{level}", "TargetStageName"]},
                # 掉落识别相关节点
                "TargetCountVictory": {
                    "action": {"type": "DoNothing"},
                    "next": ["DropRecognition", *victory_tail],
                },
                "DropRecognition": {
                    "recognition": {
                        "type": "OCR",
                        "param": {
                            "roi": [678, 10, 473, 240],
                            "expected": ["战斗", "胜利"],
                        },
                    },
                    "action": {
                        "type": "Custom",
                        "param": {"custom_action": "DropRecognition"},
                    },
                    "next": victory_tail,
                },
            }
        else:
            mainStoryChapter = None
            # 资源关卡流程
            pipeline: dict[str, Any] = {
                "EnterTheShowFlag": {"next": [f"ResourceChapter_{mainChapter}"]},
                "TargetStageName_OCR": {"expected": [f"{targetStageName}"]},
                "StageDifficulty": {"next": [f"StageDifficulty_{level}", "TargetStageName"]},
            }
            if depot_accumulate:
                # 与主线同形：结算页出现后先跑库存保持累计再点掉它。
                # 不挂的话自读模式的快照不会更新，规划会反复刷同一批目标。
                pipeline["TargetCountVictory"] = {
                    "action": {"type": "DoNothing"},
                    "next": list(victory_tail),
                }

        context.override_pipeline(pipeline)

        # max_hit 是「本次任务运行内累计」（MaaFW 的 Context::TaskState.hit_count，只有 post_task 才清零），
        # 而库存保持一个任务会连续选多次关：TargetCountFinish → BF_Plan，规划节点再 override 回 Combat
        # （depot_maintain.py 的 MAX_ROUNDS_PER_TASK = 50）。不清零的话，「先刷 7-7、再刷 7-26」这类
        # 换材料重选关会共用同一份 30 次预算，几轮就把右向扫描用光，之后明明存在的关卡被判「未找到」。
        # 每次选关开始时把两个扫描头的计数清零，让 max_hit 的语义回到「单次选关的上限」。
        # SwipeRightForChapter 同理（资源章节轮播翻页头）。
        for scan_node in ("SwipeLeftAndFindStage", "SwipeRightAndFindStage", "SwipeRightForChapter"):
            context.clear_hit_count(scan_node)

        SelectCombatStage.stage = stage
        # SelectCombatStage.stageName = stageName
        SelectCombatStage.level = level
        SelectCombatStage.mainStoryChapter = mainStoryChapter
        _TargetCountState.free_used = False
        _TargetCountState.candy_page_hits = 0
        _TargetCountState.psychube_free_cap = _PSYCHUBE_DAILY_FREE_LIMIT

        return CustomAction.RunResult(success=True)


_PSYCHUBE_DAILY_FREE_LIMIT = 2


class _TargetCountState:
    target_count: int = 0
    already_count: int = 0
    current_times: int = 0
    candy_attempts: int = 0
    # 心相关卡当日免费次数已用完（由 RecordNoFreePsychube 在章节导航时记录，
    # 或由吃糖页兜底路由在免费假设被推翻时置位）
    free_used: bool = False
    # 兜底路由本次选关内遇到吃糖界面的次数（SelectCombatStage 时重置）
    candy_page_hits: int = 0
    # 心相假设仍有免费次数时的单批复现上限（默认每日免费 2 次；不足时降为 1）
    psychube_free_cap: int = _PSYCHUBE_DAILY_FREE_LIMIT


class _TargetCountPage(Enum):
    STAGE = auto()
    RECOVERY = auto()
    UNKNOWN = auto()


@dataclass(frozen=True)
class _TargetCountAvailability:
    page: _TargetCountPage
    available_count: int | None = None


# OCR 流水线：trim → replace → expected。filtered / best 是 replace 之后又过了 expected 的结果；
# 未命中时 filtered 为空，all_results 才留着替换前的原文。全角数字和 @ / 。在这里再归一一次。
_OCR_DIGIT_TRANS = str.maketrans("０１２３４５６７８９@。", "012345678900")


def _tc_ocr_raw_text(detail: RecognitionDetail | None) -> str:
    text = ocr_text(detail)
    if text:
        return text
    if detail is None:
        return ""
    for result in detail.all_results:
        if isinstance(result, OCRResult) and result.text:
            return result.text
    return ""


def _tc_parse_int(text: str) -> int | None:
    try:
        return int(text.translate(_OCR_DIGIT_TRANS))
    except ValueError:
        return None


def _tc_get_int(context: Context, img: Any, rec_name: str) -> int | None:
    rec = context.run_recognition(rec_name, img)
    text = _tc_ocr_raw_text(rec)
    if not text:
        logger.debug(f"{rec_name} 识别失败")
        return None

    value = _tc_parse_int(text)
    if value is None:
        logger.debug(f"{rec_name} 识别结果不是有效整数: {text}")
    return value


def _tc_calculate_available_count(remaining_ap: int, stage_ap: int, combat_times: int) -> int | None:
    if remaining_ap < 0 or stage_ap <= 0 or combat_times <= 0:
        return None

    stage_ap_per_combat, remainder = divmod(stage_ap, combat_times)
    if stage_ap_per_combat <= 0 or remainder != 0:
        return None

    return remaining_ap // stage_ap_per_combat


def _tc_get_availability(context: Context) -> _TargetCountAvailability:
    img = context.tasker.controller.post_screencap().wait().get()
    if is_hit(context.run_recognition("EatCandyPage", img)):
        logger.debug("检测到活性恢复页，当前无可复现次数")
        return _TargetCountAvailability(page=_TargetCountPage.RECOVERY, available_count=0)

    remaining_ap = _tc_get_int(context, img, "RecognizeRemainingAp")
    stage_ap = _tc_get_int(context, img, "RecognizeStageAp")
    combat_times = _tc_get_int(context, img, "RecognizeCombatTimes")
    if remaining_ap is None or stage_ap is None or combat_times is None:
        logger.error(
            "无法识别关卡体力信息: remaining_ap={}, stage_ap={}, combat_times={}",
            remaining_ap,
            stage_ap,
            combat_times,
        )
        return _TargetCountAvailability(page=_TargetCountPage.UNKNOWN)

    available_count = _tc_calculate_available_count(remaining_ap, stage_ap, combat_times)
    if available_count is None:
        logger.error(
            "关卡体力信息无效: remaining_ap={}, stage_ap={}, combat_times={}",
            remaining_ap,
            stage_ap,
            combat_times,
        )
        return _TargetCountAvailability(page=_TargetCountPage.UNKNOWN)

    logger.debug(f"剩余体力: {remaining_ap}, 关卡体力: {stage_ap // combat_times}")
    return _TargetCountAvailability(page=_TargetCountPage.STAGE, available_count=available_count)


def _tc_pick_times(available_count: int, target_count: int, already_count: int) -> int:
    left_count = max(target_count - already_count, 0)
    return min(4, available_count, left_count)


def _tc_is_psychube_stage() -> bool:
    stage = SelectCombatStage.stage
    return isinstance(stage, str) and stage.startswith("Psychube-")


def _tc_is_eat_candy_disabled(context: Context) -> bool:
    node = context.get_node_data("EatCandy")
    return node is not None and not node.get("enabled", True)


def _tc_reset_stage_context() -> None:
    """任务收尾时重置选关与心相免费状态，避免残留到后续不经过 SelectCombatStage 的任务（如活动刷取）。"""
    SelectCombatStage.stage = None
    SelectCombatStage.level = None
    SelectCombatStage.mainStoryChapter = None
    _TargetCountState.free_used = False
    _TargetCountState.candy_page_hits = 0
    _TargetCountState.psychube_free_cap = _PSYCHUBE_DAILY_FREE_LIMIT


def _tc_can_step_down_psychube_free(no_progress: bool) -> bool:
    """免费假设下心相关卡多连触发吃糖页且未卡循环时，先降批重试剩余免费次数。"""
    return (
        not no_progress
        and _tc_is_psychube_stage()
        and not _TargetCountState.free_used
        and _TargetCountState.current_times > 1
    )


def _tc_psychube_free_exhausted() -> bool:
    """心相关卡完成本批复现后，判断每日免费次数是否已确定消耗完毕。"""
    return (
        _tc_is_psychube_stage()
        and not _TargetCountState.free_used
        and (_TargetCountState.already_count >= _PSYCHUBE_DAILY_FREE_LIMIT or _TargetCountState.psychube_free_cap <= 1)
    )


def request_combat_stop() -> None:
    """把当前批次设为最后一批：本批复现结束后由 TargetCountProgress 正常收尾。"""
    _TargetCountState.target_count = _TargetCountState.already_count + _TargetCountState.current_times


def battles_done() -> int:
    """本轮作战已完成的战斗场次（由 TargetCountInit 在每轮开始时清零）。"""
    return _TargetCountState.already_count


# 库存保持的规划节点（定义在 balanced_farming.json）
DEPOT_PLAN_NODE = "BF_Plan"


def depot_batch_end_node(context: Context) -> str:
    """批次结束时的去向：库存保持留在关卡页把控制权交回规划节点（就地续刷），否则回主界面收尾。"""
    node = context.get_node_object("SelectCombatStage")
    if node is not None and bool(node.attach.get("depot_accumulate", False)):
        return DEPOT_PLAN_NODE
    return "TargetCountFinish"


@AgentServer.custom_action("RecordNoFreePsychube")
class RecordNoFreePsychube(CustomAction):
    """
    记录心相关卡当日免费次数已用完，供 TargetCountDetermine 改按剩余体力核算可复现次数。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        _TargetCountState.free_used = True
        logger.info("心相关卡免费次数已用完，将按剩余体力计算可复现次数")
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("TargetCountInit")
class TargetCountInit(CustomAction):
    """
    初始化刷图计数。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        param = parse_params(argv.custom_action_param)
        target_count = int(param.get("target_count", 114514))

        _TargetCountState.target_count = target_count
        _TargetCountState.already_count = 0
        _TargetCountState.current_times = 0
        _TargetCountState.candy_attempts = 0
        _TargetCountState.candy_page_hits = 0
        _TargetCountState.psychube_free_cap = _PSYCHUBE_DAILY_FREE_LIMIT

        # 清空之前的掉落统计
        if _drop_recognition_available:
            DropRecognitionState.reset_total()

        logger.info(f"目标刷图次数：{target_count}")

        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("TargetCountDetermine")
class TargetCountDetermine(CustomAction):
    """
    决定下一步动作：复现 / 吃糖 / 结束。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        # 已达到目标次数，结束任务
        if _TargetCountState.already_count >= _TargetCountState.target_count:
            context.override_next("TargetCountDetermine", [depot_batch_end_node(context)])
            return CustomAction.RunResult(success=True)

        if _tc_is_psychube_stage() and not _TargetCountState.free_used:
            # 意志解析有每日免费次数，免费次数耗尽前不能通过批次总消耗反推可复现次数；先按免费上限分批消耗。
            times = _tc_pick_times(
                _TargetCountState.psychube_free_cap,
                _TargetCountState.target_count,
                _TargetCountState.already_count,
            )
        else:
            availability = _tc_get_availability(context)
            if availability.page is _TargetCountPage.UNKNOWN or availability.available_count is None:
                if _tc_is_psychube_stage():
                    # 免费次数已用完但体力信息识别失败，退回固定次数尝试，由吃糖页兜底节点防卡死。
                    logger.warning("心相关卡体力信息识别失败，退回固定复现次数")
                    times = _tc_pick_times(4, _TargetCountState.target_count, _TargetCountState.already_count)
                else:
                    context.override_next("TargetCountDetermine", ["TargetCountAbort"])
                    return CustomAction.RunResult(success=True)
            else:
                times = _tc_pick_times(
                    availability.available_count,
                    _TargetCountState.target_count,
                    _TargetCountState.already_count,
                )

        if times > 0:
            _TargetCountState.current_times = times
            logger.info(f"准备复现 {times} 次，累计已刷 {_TargetCountState.already_count} 次")
            context.override_next("TargetCountDetermine", ["TargetCountOpenPanel"])
            return CustomAction.RunResult(success=True)

        if _tc_is_eat_candy_disabled(context):
            logger.info("未启用吃糖，直接结束刷图任务")
            context.override_next("TargetCountDetermine", ["TargetCountFinish"])
            return CustomAction.RunResult(success=True)

        if _TargetCountState.candy_attempts >= 2:
            logger.debug("尝试补体两次后仍不足，结束任务")
            context.override_next("TargetCountDetermine", ["TargetCountFinish"])
            return CustomAction.RunResult(success=True)

        _TargetCountState.candy_attempts += 1
        logger.debug(f"无可复现次数，尝试第 {_TargetCountState.candy_attempts} 次补体")
        context.override_next("TargetCountDetermine", ["TargetCountEatCandy"])
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("TargetCountSelectTimes")
class TargetCountSelectTimes(CustomAction):
    """
    根据状态选择复现次数。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        times = _TargetCountState.current_times
        if times <= 0:
            logger.error("当前复现次数无效，终止任务")
            context.override_next("TargetCountSelectTimes", ["TargetCountAbort"])
            return CustomAction.RunResult(success=True)

        logger.info(f"选择复现 {times} 次")
        task_detail = context.run_task(
            "SetReplaysTimes",
            {
                "SetReplaysTimes": {
                    "template": [
                        f"Combat/SetReplaysTimesX{times}.png",
                        f"Combat/SetReplaysTimesX{times}_selected.png",
                    ],
                    "next": ["SetReplaysTimes", "FlagInStartReplay"],
                }
            },
        )
        if task_detail is None or task_detail.status.failed:
            logger.error(f"选择复现 {times} 次失败，终止任务")
            context.override_next("TargetCountSelectTimes", ["TargetCountAbort"])
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("TargetCountEatCandy")
class TargetCountEatCandy(CustomAction):
    """
    通过 EatCandy 流水线补体力。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        task_detail = context.run_task("EatCandy")
        if task_detail is None or task_detail.status.failed:
            logger.error("补充体力任务执行失败，终止任务")
            context.override_next("TargetCountEatCandy", ["TargetCountAbort"])
        else:
            context.override_next("TargetCountEatCandy", ["TargetCountDetermine"])
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("TargetCountCandyRoute")
class TargetCountCandyRoute(CustomAction):
    """
    连续复现点击后弹出吃糖界面的兜底路由，防止复现链无法识别吃糖界面而超时失败。

    心相免费假设下多连触发吃糖页说明免费次数不足本批：首次弹页先降批（如 2 -> 1）
    并按吃糖开关尝试重试剩余免费次数；否则切换为按剩余体力核算可复现次数，
    再次弹页说明补体无进展，关闭吃糖界面优雅结束任务。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        _TargetCountState.candy_page_hits += 1
        no_progress = _TargetCountState.candy_page_hits >= 2
        eat_candy_disabled = _tc_is_eat_candy_disabled(context)

        if _tc_can_step_down_psychube_free(no_progress):
            _TargetCountState.psychube_free_cap = _TargetCountState.current_times - 1
            if eat_candy_disabled:
                logger.info(
                    "心相关卡复现 {} 次时体力不足且未启用吃糖，降为 {} 次重试剩余免费次数",
                    _TargetCountState.current_times,
                    _TargetCountState.psychube_free_cap,
                )
                context.run_task("QuitEatCandyPage", {"QuitEatCandyPage": {"next": []}})
                context.override_next("TargetCountCandyPage", ["TargetCountDetermine"])
            else:
                logger.info(
                    "心相关卡复现 {} 次时体力不足，降为 {} 次并尝试从吃糖界面补充体力",
                    _TargetCountState.current_times,
                    _TargetCountState.psychube_free_cap,
                )
                context.override_next("TargetCountCandyPage", ["TargetCountEatCandy"])
            return CustomAction.RunResult(success=True)

        if eat_candy_disabled or no_progress:
            logger.info("体力不足且无法通过吃糖继续，关闭吃糖界面并结束刷图任务")
            context.run_task("QuitEatCandyPage", {"QuitEatCandyPage": {"next": []}})
            context.override_next("TargetCountCandyPage", ["TargetCountFinish"])
            return CustomAction.RunResult(success=True)

        _TargetCountState.free_used = True
        logger.info("体力不足，转为按剩余体力核算复现次数，并尝试从吃糖界面补充体力")
        context.override_next("TargetCountCandyPage", ["TargetCountEatCandy"])
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("StartReplayCandyRoute")
class StartReplayCandyRoute(CustomAction):
    """
    固定次数复现点击后弹出吃糖界面的兜底路由。

    吃糖开启时首次先吃糖再回到复现按钮重试；再次弹页说明补体无进展，
    关闭吃糖界面并结束任务。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        _TargetCountState.candy_page_hits += 1
        no_progress = _TargetCountState.candy_page_hits >= 2

        if _tc_is_eat_candy_disabled(context) or no_progress:
            logger.info("体力不足且无法通过吃糖继续，关闭吃糖界面并结束任务")
            context.run_task("QuitEatCandyPage", {"QuitEatCandyPage": {"next": []}})
            context.override_next("StartReplay", [])
            return CustomAction.RunResult(success=True)

        logger.info("体力不足，从吃糖界面补充体力后重试复现")
        task_detail = context.run_task("EatCandy")
        if task_detail is None or task_detail.status.failed:
            logger.warning("吃糖子任务执行失败，仍将重试复现")
        context.override_next("StartReplayCandyPage", ["StartReplay"])
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("TargetCountProgress")
class TargetCountProgress(CustomAction):
    """
    统计复现次数并决定是否继续。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        _TargetCountState.already_count += _TargetCountState.current_times
        _TargetCountState.current_times = 0
        _TargetCountState.candy_attempts = 0
        _TargetCountState.candy_page_hits = 0

        if _tc_psychube_free_exhausted():
            _TargetCountState.free_used = True
            logger.info("心相关卡免费次数已消耗完毕，后续将按剩余体力计算可复现次数")

        logger.info(f"累计已刷 {_TargetCountState.already_count} 次")

        if _TargetCountState.already_count >= _TargetCountState.target_count:
            logger.info("达到目标次数，准备结束任务")
            context.override_next("TargetCountProgress", [depot_batch_end_node(context)])
        else:
            context.override_next("TargetCountProgress", ["TargetCountDetermine"])

        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("TargetCountFinish")
class TargetCountFinish(CustomAction):
    """
    结束刷图，返回主界面。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        logger.info(f"任务结束，总共刷了 {_TargetCountState.already_count} 次")

        # 输出掉落总结
        if _drop_recognition_available:
            DropRecognitionState.print_total_summary(context)
            DropRecognitionState.reset_total()

        _tc_reset_stage_context()
        context.run_task("HomeButton")
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("TargetCountAbort")
class TargetCountAbort(CustomAction):
    """
    识别失败等异常情况下终止刷图任务，返回主界面。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        logger.error(f"无法获取可复现次数，终止刷图任务，已刷 {_TargetCountState.already_count} 次")
        _tc_reset_stage_context()
        context.run_task("HomeButton")
        return CustomAction.RunResult(success=False)


@AgentServer.custom_action("SSReopenReplay")
class SSReopenReplay(CustomAction):
    """
    重开关卡复现。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        # 尝试切换到复现状态
        context.run_task("SSToReplayIfCan")

        # 看看要不要吃不吃糖
        availability = _tc_get_availability(context)
        available_count = availability.available_count
        if availability.page is _TargetCountPage.UNKNOWN or available_count is None:
            logger.error("无法识别关卡体力信息，停止重开关卡")
            context.run_task("HomeButton")
            context.tasker.post_stop()
            return CustomAction.RunResult(success=False)

        if available_count <= 0:
            if _tc_is_eat_candy_disabled(context):
                logger.info("未启用吃糖，任务结束")
                context.run_task("HomeButton")
                return CustomAction.RunResult(success=True)

            logger.debug("没体力咯，吃个糖")
            for _ in range(2):  # 最多吃两次糖，防止吃mini糖体力不够
                task_detail = context.run_task("EatCandy")
                if task_detail is None or task_detail.status.failed:
                    logger.error("补充体力任务执行失败，停止重开关卡")
                    context.run_task("HomeButton")
                    context.tasker.post_stop()
                    return CustomAction.RunResult(success=False)

                availability = _tc_get_availability(context)
                available_count = availability.available_count
                if availability.page is _TargetCountPage.UNKNOWN or available_count is None:
                    logger.error("补充体力后无法识别关卡体力信息，停止重开关卡")
                    context.run_task("HomeButton")
                    context.tasker.post_stop()
                    return CustomAction.RunResult(success=False)

                if available_count > 0:
                    break
            if available_count <= 0:
                logger.debug("尝试吃糖后体力不够，任务结束。")
                context.run_task("HomeButton")
                context.tasker.post_stop()
                return CustomAction.RunResult(success=True)

        # 开始刷图
        img = context.tasker.controller.cached_image
        reco_detail = context.run_recognition("SSCannotReplay", img)
        if is_hit(reco_detail):
            # 无法复现，直接开始任务
            context.run_task("SSNoReplay")
        else:
            # 可复现
            context.override_pipeline(
                {
                    "SetReplaysTimes": {
                        "template": [
                            "Combat/SetReplaysTimesX1.png",
                            "Combat/SetReplaysTimesX1_selected.png",
                        ]
                    }
                }
            )
            context.run_task("OpenReplaysTimes")
            context.run_task("SSReopenBackToMain")

        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("EatCandyStart")
class EatCandyStart(CustomAction):
    """
    开始吃糖。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:

        params: dict[str, Any] | None = context.get_node_data("EatCandyStart")
        if not params:
            logger.error("EatCandyStart 节点不存在")
            return CustomAction.RunResult(success=False)
        # 有效期：24h, 7d, 14d, infinite
        # 最大吃糖次数：0表示无限吃

        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("ResetEatCandyFlag")
class ResetEatCandyFlag(CustomAction):
    """
    重置吃糖标记，用于 QuitEatCandyPage 后清除非快速模式的限制。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        from custom.reco.combat import CandyPageRecord

        CandyPageRecord.reset_eaten_flag()
        return CustomAction.RunResult(success=True)


@AgentServer.custom_action("DropRecognition")
class DropRecognition(CustomAction):
    """
    掉落物品识别。
    在战斗胜利后识别掉落的物品和数量。
    """

    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        if not _drop_recognition_available:
            return CustomAction.RunResult(success=True)

        success = run_drop_recognition(
            context,
            SelectCombatStage.stage,
            SelectCombatStage.level,
            _TargetCountState.current_times,
        )
        return CustomAction.RunResult(success=success)

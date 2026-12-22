"""重返未来：1999 4.2 活动「群星征服战」的自定义识别。

这里每次看一帧画面，回答“现在该点哪里”或“要不要走这条分支”，自己不截图、不点击、不等待：
- 流程、点击、拖动、重试在 resource/base/pipeline/activity/CosmicConquest.json 和 CosmicConquestStarTour.json；
- 读画面用的区域、模板、颜色在 CosmicConquestRead.json，读不准先去那里调。

每个 *Page 类负责一个界面：read() 把画面读成数据，choose() 根据数据决定点哪里。
"""

import re
import time
from collections import Counter
from collections.abc import Collection, Sequence
from itertools import combinations
from typing import Any, NamedTuple

import numpy as np
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_recognition import CustomRecognition
from maa.define import BoxAndScoreResult, OCRResult
from utils.logger import logger
from utils.maa_types import is_hit, results_as
from utils.params import parse_params

type Box = tuple[int, int, int, int]

# 只表示“命中”、不用来点击的占位框
HIT: Box = (0, 0, 1, 1)


# ---------------------------------------------------------------- 魔精资料：游戏更新出了新魔精，先看这里

# 没登记的魔精只会上阵，不会合成。登记一只新魔精：
# 1. UNITS 加一行，再到 image/CosmicConquest 的 Board、Bench 目录各放一张同名的头顶模板；
# 2. 想让脚本开局时选它：CosmicConquest.json 里 CosmicConquest_Members_PickMain 和 _ScrollRight 的 names 都加上；
# 3. 想优先拿它的训练卡：加进 TARGET_SCORES；想在群星特快里升级它：加进 EXPRESS_UNITS。


class Unit(NamedTuple):
    """魔精上阵时优先站的列（4 是最前排）和行。"""

    columns: Sequence[int]
    rows: Sequence[int]


UNITS = {
    "Doorman": Unit((4, 3), (1, 3, 2, 0, 4)),  # 门卫魔精
    "Medic": Unit((2, 3, 1), (2, 1, 3, 0, 4)),  # 急救魔精
    "Vfx": Unit((0, 1, 2), (0, 2, 4, 1, 3)),  # 特效魔精
    "Dart": Unit((0, 1, 2), (1, 3, 2, 0, 4)),  # 飞镖魔精
    "Spook": Unit((0, 1, 2), (1, 3, 2, 0, 4)),  # 惊魂魔精
}
# 没登记的魔精叫这个名字，站中间
UNKNOWN = "unknown"
UNKNOWN_UNIT = Unit((2, 3, 1, 0, 4), (1, 3, 2, 0, 4))
MAIN_ATTACKER = "Vfx"

# 训练卡强化谁，加多少分
TARGET_SCORES = {
    "所有团员": 20,
    "特效魔精": 16,
    "惊魂魔精": 15,
    "票务魔精": 14,
    "急救魔精": 10,
    "门卫魔精": 8,
    "飞镖魔精": 6,
}

# 主力魔精 → (头像坐标, 想要的词条)，按升级先后排列
EXPRESS_UNITS = {
    "特效魔精": ((915, 266), ("攻击", "攻速")),
    "惊魂魔精": ((915, 516), ("攻击", "冷却", "攻速")),
    "门卫魔精": ((351, 141), ("防御", "生命")),
    "急救魔精": ((351, 391), ("生命", "冷却", "攻速")),
}


# ---------------------------------------------------------------- 读画面的小工具


def is_shown(context: Context, image: np.ndarray, node: str, dx: int = 0, dy: int = 0) -> bool:
    """节点 node 在画面上是否命中；dx、dy 把它的识别区域平移到别的列或行。"""
    return is_hit(context.run_recognition(node, image, {node: {"roi_offset": [dx, dy, 0, 0]}}))


def read_text(context: Context, image: np.ndarray, node: str, dx: int = 0, dy: int = 0) -> str:
    """节点 node 读到的文字，去掉空白；没读到返回空串。dx、dy 同上。"""
    detail = context.run_recognition(node, image, {node: {"roi_offset": [dx, dy, 0, 0]}})
    return re.sub(r"\s+", "", "".join(result.text for result in results_as(detail, OCRResult)))


def first_number(text: str) -> int | None:
    found = re.search(r"\d+", text)
    return int(found.group()) if found else None


# ---------------------------------------------------------------- 公共基类


class SafeRecognition(CustomRecognition):
    """MaaFW 会把识别回调里抛出的异常当成“命中”，所以在这里统一兜底成未命中。"""

    def analyze(self, context: Context, argv: CustomRecognition.AnalyzeArg) -> Box | None:
        try:
            return self.locate(context, argv, parse_params(argv.custom_recognition_param))
        except Exception:
            logger.exception(f"[群星征服战] {type(self).__name__} 识别出错")
            return None

    def locate(self, context: Context, argv: CustomRecognition.AnalyzeArg, params: dict[str, Any]) -> Box | None:
        raise NotImplementedError


class Page[Reading](SafeRecognition):
    """一个需要连续操作的界面。先等画面停稳、上一步生效，再决定下一步。

    判断只依据画面，不靠固定延时，所以电脑快慢都走同样的流程：
    - 读数保持 STABLE_SECONDS 不变才算停稳；细节一直随动画抖的，要点保持 GIST_STABLE_SECONDS 不变也算；
    - 点过之后画面没变，说明还没生效，最多等 PATIENCE_SECONDS，仍没变就认定这一步无效。
    """

    STABLE_SECONDS = 0.3
    GIST_STABLE_SECONDS = 1.0
    PATIENCE_SECONDS = 8.0  # 要比 pipeline 节点的 timeout（20 秒）小，否则等不到重试就超时了

    def __init__(self) -> None:
        super().__init__()
        self._task_id: int | None = None
        self.forget()

    def forget(self) -> None:
        self._image: np.ndarray | None = None
        self._asked: set[str] = set()  # 这一轮里已经问过的节点
        self._now = 0.0  # 这一轮的时刻
        self._reading: Reading | None = None
        self._gist: object = None
        self._reading_since = 0.0  # 整个读数从什么时候起没变过
        self._gist_since = 0.0  # 读数的要点从什么时候起没变过
        self._acted_on: object = None
        self._acted_at = 0.0

    def read(self, context: Context, image: np.ndarray) -> Reading | None:
        """把画面读成可以比较相等的数据；不在这个界面或还读不出来时返回 None。"""
        raise NotImplementedError

    def gist(self, reading: Reading) -> object:
        """读数的要点：变了就说明画面真的变了。有些细节会随动画抖动，要在这里去掉。"""
        return reading

    def choose(self, context: Context, reading: Reading, params: dict[str, Any], no_effect: bool) -> Box | None:
        """决定点哪里；这一步不归当前节点做时返回 None。no_effect 表示上一步点了没反应。"""
        raise NotImplementedError

    def locate(self, context: Context, argv: CustomRecognition.AnalyzeArg, params: dict[str, Any]) -> Box | None:
        if argv.task_detail.task_id != self._task_id:
            self._task_id = argv.task_detail.task_id
            self.forget()

        # next 里的几个节点依次来问，看的是同一帧：画面只读一次，时刻也用同一个，
        # 否则排在前面的差几毫秒没等够，会被后面的抢先
        new_frame = self._image is None or not np.array_equal(argv.image, self._image)
        if new_frame or argv.node_name in self._asked:
            self._asked.clear()
            self._now = time.monotonic()
        self._asked.add(argv.node_name)
        if new_frame:
            self._update(self.read(context, argv.image))
            self._image = argv.image
        if self._reading is None:
            return None

        now = self._now
        if now - self._reading_since < self.STABLE_SECONDS and now - self._gist_since < self.GIST_STABLE_SECONDS:
            return None
        no_effect = self._gist == self._acted_on
        if no_effect and now - self._acted_at < self.PATIENCE_SECONDS:
            return None

        box = self.choose(context, self._reading, params, no_effect)
        if box is not None:
            self._acted_on, self._acted_at = self._gist, now
        return box

    def _update(self, reading: Reading | None) -> None:
        gist = None if reading is None else self.gist(reading)
        if reading != self._reading:
            self._reading, self._reading_since = reading, self._now
        if gist != self._gist:
            self._gist, self._gist_since = gist, self._now


# ---------------------------------------------------------------- 选择远征团员


class MemberCard(NamedTuple):
    name: str
    x: int
    selected: bool


@AgentServer.custom_recognition("CosmicConquestMembersPage")
class MembersPage(Page[tuple[MemberCard, ...]]):
    """选团员。step=pick：点 names 里第一张还没选的卡；step=scroll：眼前没有可点的了，该翻页。"""

    def read(self, context: Context, image: np.ndarray) -> tuple[MemberCard, ...] | None:
        cards: list[MemberCard] = []
        for result in results_as(context.run_recognition("CosmicConquest_Read_MemberNames", image), OCRResult):
            x = result.box[0] + result.box[2] // 2
            if not 150 <= x <= 1130:
                continue  # 卡片宽 300，有一截在屏幕外时看不全选中框，也点不准
            selected = is_shown(context, image, "CosmicConquest_Read_MemberSelected", dx=x - 216)
            # 列表滑到最后每帧只挪一两个像素，坐标取整后才能及时判断出已经停稳
            cards.append(MemberCard(result.text, x // 20 * 20, selected))
        return tuple(cards) or None

    def choose(
        self, context: Context, reading: tuple[MemberCard, ...], params: dict[str, Any], no_effect: bool
    ) -> Box | None:
        waiting = {card.name: card for card in reading if not card.selected}
        card = next((waiting[name] for name in params["names"] if name in waiting), None)
        if params["step"] == "scroll":
            return HIT if card is None else None
        return (card.x - 40, 240, 80, 80) if card else None


# ---------------------------------------------------------------- 偶遇商人

# 点第一张卡的横坐标，商人和训练共用。偏左是为了让第三张卡避开备战页的 Battle 按钮：
# 电脑很慢时可能多点一次，那时画面已经回到备战页，点在空地上才没事
CARD_CLICK_X = 150

# 三张卡相对第一张的横向偏移
MERCHANT_CARDS = (0, 405, 810)

# (关键词, 分数)，一张卡命中的各项相加。文字是标题加正文、去掉空白，例如“商店折扣招募时，有18%概率获取1次免费招募”
MERCHANT_SCORES = (
    (r"突击训练.*经验|大篷车.*训练|训练.*大篷车|大篷车升级时", 100),
    (r"小小星辉|免费招募|定时补给|额外获[得取]|备战区为空|概率.*免费|刷新次数", 70),
    (r"所有团员|全体|所有我方团员|攻速|防御|伤害", 40),
    (r"战斗失败时|挽回好名声", -30),
    (r"(扣除|消耗).{0,6}生命", -50),
    # 棋子变大变小后，看站位判断等级就不准了；变大还会互相遮挡，更难认
    (r"体型", -60),
    (r"增加.{0,5}体型", -20),
    # 代价太大：血扣到 1、只剩一只才生效、棋子随机变、星辉清空；或根本拿不到：大篷车升不到 12 级
    (r"生命至1点|仅剩1个|最后英雄|随机变化|失去当前所有|大篷车.*12级", -200),
)


@AgentServer.custom_recognition("CosmicConquestMerchantPage")
class MerchantPage(Page[tuple[str, ...]]):
    """偶遇商人：三选一。"""

    def read(self, context: Context, image: np.ndarray) -> tuple[str, ...] | None:
        cards = tuple(read_text(context, image, "CosmicConquest_Read_MerchantCard", dx) for dx in MERCHANT_CARDS)
        return cards if all(cards) else None

    def choose(self, context: Context, reading: tuple[str, ...], params: dict[str, Any], no_effect: bool) -> Box | None:
        voyager = context.get_hit_count("CosmicConquest_Manager_VoyagerConfirm") > 0
        scores = [score_merchant_card(text, voyager) for text in reading]
        best = scores.index(max(scores))
        logger.debug(f"[群星征服战] 商人 {list(zip(reading, scores, strict=True))} → 第 {best + 1} 张")
        return (CARD_CLICK_X + MERCHANT_CARDS[best], 330, 40, 60)


def score_merchant_card(text: str, voyager: bool) -> int:
    score = sum(points for pattern, points in MERCHANT_SCORES if re.search(pattern, text))
    if "隐藏菜单" in text:
        # 送一只 5 级，但大篷车锁在 6 级：只有主攻训练的远旅不怕
        score += 60 if voyager else -200
    return score


# ---------------------------------------------------------------- 选择训练

TRAINING_CARDS = (0, 415, 825)

QUALITY_SCORES = {
    "CosmicConquest_Read_CardPrismatic": 40,
    "CosmicConquest_Read_CardGold": 25,
    "CosmicConquest_Read_CardSilver": 12,
}
# 技能卡（文案带“强化”或“新技能”）比纯加属性的值钱，带下面这些效果的更值钱
SKILL_SCORE = 30
SKILL_BONUS = (
    (r"40%.*护盾|反伤|格挡.*(回血|回复)", 15),
    (r"沉默|流血|减疗|群攻|范围|灼烧|冰霜|驱散|复活|护盾|星辉|穿透", 5),
)


class TrainingCard(NamedTuple):
    quality: int
    target: str
    effect: str

    @property
    def is_skill(self) -> bool:
        return "强化" in self.effect or "新技能" in self.effect

    @property
    def score(self) -> int:
        score = self.quality + TARGET_SCORES.get(self.target, 0)
        if self.is_skill:
            score += SKILL_SCORE + max(
                (bonus for pattern, bonus in SKILL_BONUS if re.search(pattern, self.effect)), default=0
            )
        return score


class TrainingOffer(NamedTuple):
    cards: tuple[TrainingCard, ...]
    can_refresh: bool


@AgentServer.custom_recognition("CosmicConquestTrainingPage")
class TrainingPage(Page[TrainingOffer]):
    """选择训练：三选一；三张都是最低品质的加属性卡、又还有刷新次数时，先刷新最差的那张。"""

    def read(self, context: Context, image: np.ndarray) -> TrainingOffer | None:
        cards: list[TrainingCard] = []
        for dx in TRAINING_CARDS:
            target = read_text(context, image, "CosmicConquest_Read_TrainingTarget", dx)
            effect = read_text(context, image, "CosmicConquest_Read_TrainingEffect", dx)
            if not target or not effect:
                return None
            quality = next((score for node, score in QUALITY_SCORES.items() if is_shown(context, image, node, dx)), 0)
            cards.append(TrainingCard(quality, target, effect))
        return TrainingOffer(tuple(cards), is_shown(context, image, "CosmicConquest_Read_RefreshLeft"))

    def choose(self, context: Context, reading: TrainingOffer, params: dict[str, Any], no_effect: bool) -> Box | None:
        cards = reading.cards
        scores = [card.score for card in cards]
        if reading.can_refresh and not no_effect and not any(card.quality or card.is_skill for card in cards):
            worst = scores.index(min(scores))
            return (371 + TRAINING_CARDS[worst], 168, 20, 20)  # 卡片右上角的刷新按钮
        best = scores.index(max(scores))
        logger.debug(f"[群星征服战] 训练 {list(zip(cards, scores, strict=True))} → 第 {best + 1} 张")
        return (CARD_CLICK_X + TRAINING_CARDS[best], 270, 35, 40)


# ---------------------------------------------------------------- 备战：棋盘几何

# 坐标都按 1280×720 写。模拟器是 1080P、2K 等别的 16:9 分辨率时，框架会先把截图缩到这个大小再交给代码
# 5×5 棋盘有透视：每行的上下边界，以及该行左右边界（取行的上沿）
ROW_EDGES = (149, 227, 308, 394, 485, 586)
ROW_LEFT = (343, 334, 324, 314, 303)
ROW_RIGHT = (939, 947, 956, 966, 976)
BENCH_LEFT = (538, 657, 776, 894)
SIZE = 5
# 格子编号：0-24 是棋盘（行 × 5 + 列），25-28 是备战席
BENCH_START = SIZE * SIZE


def center_of(spot: int) -> tuple[int, int]:
    """格子编号 → 中心坐标。"""
    if spot >= BENCH_START:
        return BENCH_LEFT[spot - BENCH_START] + 51, 649
    row, column = divmod(spot, SIZE)
    width = (ROW_RIGHT[row] - ROW_LEFT[row]) / SIZE
    return round(ROW_LEFT[row] + width * column) + round(width) // 2, (ROW_EDGES[row] + ROW_EDGES[row + 1]) // 2


def spot_at(x: float, y: float) -> int | None:
    """坐标 → 格子编号；不在棋盘和备战席上返回 None。"""
    for slot, left in enumerate(BENCH_LEFT):
        if left <= x < left + 102 and 598 <= y < 700:
            return BENCH_START + slot
    for row in range(SIZE):
        if ROW_EDGES[row] <= y < ROW_EDGES[row + 1]:
            column = int((x - ROW_LEFT[row]) * SIZE // (ROW_RIGHT[row] - ROW_LEFT[row]))
            return row * SIZE + column if 0 <= column < SIZE else None
    return None


def count_pieces(image: np.ndarray, spot: int) -> int:
    """数棋盘的一格里有几只小人，也就是几级。

    小人的站位是固定的，看几个位置有没有被占住，就知道有几只（上面是后排，下面是前排）：

        1 级    2 级    3 级    4 级    5 级
                         o      o o     o o
          o     o o     o o     o o      o
                                        o o

    地面很亮，有小人的地方至少有一个颜色通道是暗的。各个比例由真机画面标定，已包含小人呼吸时的缩放。
    """
    center_x, center_y = center_of(spot)
    dark = image[center_y - 60 : center_y + 30, center_x - 48 : center_x + 48].min(axis=2) < 152

    def filled(left: int, right: int, top: int, bottom: int) -> float:
        """一块区域被占住的比例。以格子中心为原点，向右、向下为正；左右对称的两块取平均。"""
        rows = dark[top + 60 : bottom + 60]
        return float(rows[:, left + 48 : right + 48].mean() + rows[:, 48 - right : 48 - left].mean()) / 2

    # 中心两侧是空地：只有居中的 1 只
    if filled(-28, -16, -4, 16) < 0.3:
        return 1
    # 上方正中没有后排的头顶，最外侧也空着（有后排时，前排会站得更开）：没有后排
    if filled(-12, 12, -52, -40) + filled(-44, -28, 0, 8) < 0.69:
        return 2
    # 上方左右两角没有头顶：后排只有 1 只
    if filled(-32, -20, -56, -32) < 0.4:
        return 3
    # 看前排两只之间：4 级时挨在一起，5 级时站得更开，露出地面。这一条余量最小，但认错也只是白拖一次
    return 4 if filled(2, 6, 2, 22) > 0.39 else 5


def is_occupied(image: np.ndarray, spot: int) -> bool:
    """格子里有没有棋子：空格子是平整的地面，像素起伏很小。"""
    x, y = center_of(spot)
    if spot >= BENCH_START:
        return float(image[y - 39 : y + 39, x - 39 : x + 39].std()) > 24
    # 只看中间偏上的一小块：棋子都会盖住这里，下一行高个子探上来的头顶又够不着
    return float(image[y - 30 : y, x - 24 : x + 24].std()) > 38


# ---------------------------------------------------------------- 备战：棋子与决策

MAX_LEVEL = 5
MAX_STEPS_PER_WAVE = 150  # 防止读错时没完没了；星辉多的时候，正常一波也要 100 步左右
MAX_TRIES = 2  # 网络卡一下就会丢掉一次操作，所以同一步两次没反应才放弃


class Piece(NamedTuple):
    unit: str
    level: int


class Step(NamedTuple):
    action: str  # drag / recruit / train / caravan / battle
    source: int = -1
    target: int = -1


class PrepView(NamedTuple):
    """备战页上的全部信息。读不出的数字为 None，对应的操作就不做；hp 只在用得到时才读。"""

    wave: int
    last_wave: int
    capacity: int
    stars: int
    hp: int | None
    train_level: int | None
    train_cost: int | None
    caravan_level: int | None
    caravan_cost: int | None
    recruit_cost: int  # 免费时为 0
    voyager: bool
    # 29 个格子，编号见 BENCH_START
    pieces: tuple[Piece | None, ...]

    @property
    def bench(self) -> tuple[Piece | None, ...]:
        return self.pieces[BENCH_START:]

    @property
    def deployed(self) -> int:
        """场上有几只。"""
        return sum(piece is not None for piece in self.pieces[:BENCH_START])


def plan_prep(view: PrepView, blocked: Collection[Step]) -> Step:
    """备战策略：合成 → 上阵 → 花星辉 → 开战。blocked 是本波试过几次都没反应的步骤。"""
    return _plan_merge(view, blocked) or _plan_deploy(view, blocked) or _plan_spending(view, blocked) or Step("battle")


def _plan_merge(view: PrepView, blocked: Collection[Step]) -> Step | None:
    """同种同级两只合成高一级，不花钱。备战席的往场上合，主力输出和高等级优先。"""
    candidates: list[tuple[tuple[int, bool, int, int], Step]] = []
    # 备战席排在前面，保证从备战席拖到棋盘，而不是反过来
    spots = [*range(BENCH_START, len(view.pieces)), *range(BENCH_START)]
    for source, target in combinations(spots, 2):
        piece = view.pieces[source]
        if piece is None or piece != view.pieces[target] or not 1 <= piece.level < MAX_LEVEL:
            continue
        step = Step("drag", source, target)
        if step in blocked:
            continue
        benched = (source >= BENCH_START) + (target >= BENCH_START)
        # 前期场上不满 3 只时，两只 3 级比一只 4 级能打
        if benched == 0 and piece.level == 3 and view.deployed < 3 and view.wave < 4:
            continue
        priority = {1: 3, 2: 2, 0: 1}[benched]
        candidates.append(((priority, piece.unit == MAIN_ATTACKER, piece.level, -source), step))
    return max(candidates)[1] if candidates else None


def _plan_deploy(view: PrepView, blocked: Collection[Step]) -> Step | None:
    """人口没满就把备战席等级最高的放上场，站到它擅长的位置。"""
    if view.deployed >= view.capacity:
        return None
    benched = [(piece, spot) for spot, piece in enumerate(view.bench, BENCH_START) if piece]
    for piece, source in sorted(benched, key=lambda item: item[0].level, reverse=True):
        unit = UNITS.get(piece.unit, UNKNOWN_UNIT)
        preferred = [row * SIZE + column for column in unit.columns for row in unit.rows]
        for target in (*preferred, *range(BENCH_START)):
            step = Step("drag", source, target)
            if view.pieces[target] is None and step not in blocked:
                return step
    return None


def _plan_spending(view: PrepView, blocked: Collection[Step]) -> Step | None:
    """花星辉：招募补人口，训练和大篷车提升长期战力。wishes 从上到下就是优先级。"""
    bench_free = any(piece is None for piece in view.bench)
    board_free = view.deployed < view.capacity
    owned = sum(piece is not None for piece in view.pieces)
    early = view.wave <= 2

    recruit = bench_free and view.stars >= view.recruit_cost
    free_recruit = recruit and view.recruit_cost == 0
    train = (
        view.train_level is not None
        and view.train_cost is not None
        and view.train_level < 10
        and view.stars >= view.train_cost
    )
    caravan = _should_upgrade_caravan(view)

    if view.wave >= view.last_wave:
        # 最后一波：升级大篷车只剩人口有用，训练优先
        wishes = [("recruit", free_recruit), ("train", train), ("caravan", caravan), ("recruit", recruit)]
    else:
        wishes = [
            ("recruit", free_recruit),
            # 远旅靠训练等级吃加成，开局先把训练升到 2 级
            ("train", train and early and view.voyager and (view.train_level or 0) < 2),
            ("recruit", recruit and (board_free or (early and owned < 4))),
            ("caravan", caravan),
            ("train", train),
            ("recruit", recruit),
        ]
    return next((Step(action) for action, wanted in wishes if wanted and Step(action) not in blocked), None)


def _should_upgrade_caravan(view: PrepView) -> bool:
    """大篷车每级加 1 人口。人口满了才值得升，而且等级不超过训练等级（远旅要始终低于训练等级才有加成）。"""
    if view.caravan_level is None or view.caravan_cost is None or view.train_level is None:
        return False
    if view.deployed < view.capacity or view.stars < view.caravan_cost:
        return False
    if view.caravan_cost == 1 and (view.hp or 0) <= 4:
        # 商人事件会把费用变成 1，但每次升级扣生命：血少或读不出时不升
        return False
    next_level = view.caravan_level + 1
    return next_level < view.train_level if view.voyager else next_level <= min(view.train_level, 10)


@AgentServer.custom_recognition("CosmicConquestPrepPage")
class PrepPage(Page[PrepView]):
    """备战页。step 是本节点负责的操作：drag（合成或上阵）、recruit、train、caravan、battle。"""

    def forget(self) -> None:
        super().forget()
        self._wave_key: tuple[int, int] | None = None
        self._last_step: Step | None = None
        self._steps = 0
        self._failures: Counter[Step] = Counter()  # 每一步没反应的次数

    def read(self, context: Context, image: np.ndarray) -> PrepView | None:
        if not is_shown(context, image, "CosmicConquest_Prep"):
            return None

        def number(node: str) -> int | None:
            return first_number(read_text(context, image, node))

        wave = re.search(r"(\d+)/(\d+)", read_text(context, image, "CosmicConquest_Read_Wave"))
        population = re.search(r"\d+/(\d+)", read_text(context, image, "CosmicConquest_Read_Population"))
        stars = number("CosmicConquest_Read_Stars")
        recruit = read_text(context, image, "CosmicConquest_Read_Recruit")
        if not wave or not population or stars is None or not recruit:
            return None
        caravan_cost = number("CosmicConquest_Read_CaravanCost")
        return PrepView(
            wave=int(wave[1]),
            last_wave=int(wave[2]),
            capacity=int(population[1]),
            stars=stars,
            hp=number("CosmicConquest_Read_Hp") if caravan_cost == 1 else None,
            train_level=number("CosmicConquest_Read_TrainLevel"),
            train_cost=number("CosmicConquest_Read_TrainCost"),
            caravan_level=number("CosmicConquest_Read_CaravanLevel"),
            caravan_cost=caravan_cost,
            # 「免费2次」为 0；读不出按原价 5 算
            recruit_cost=0 if re.search(r"费\d+次", recruit) else first_number(recruit) or 5,
            voyager=is_shown(context, image, "CosmicConquest_Read_Voyager"),
            pieces=self._read_pieces(context, image),
        )

    def _read_pieces(self, context: Context, image: np.ndarray) -> tuple[Piece | None, ...]:
        """每格是什么魔精、几级。"""
        # 格子 → 在这格里命中的 (模板分数, 魔精)；模板是一只小人的头顶
        heads: dict[int, list[tuple[float, str]]] = {spot: [] for spot in range(BENCH_START + len(BENCH_LEFT))}
        for unit in UNITS:
            for area in ("Board", "Bench"):
                node = f"CosmicConquest_Read_{area}Unit"
                template = {"recognition": {"param": {"template": f"CosmicConquest/{area}/{unit}.png"}}}
                for head in results_as(context.run_recognition(node, image, {node: template}), BoxAndScoreResult):
                    x, y, w, _ = head.box
                    # 后排小人的头会探出上边线，往下移到身体中段再判断在哪一格
                    spot = spot_at(x + w / 2, y + 29)
                    if spot is not None:
                        heads[spot].append((head.score, unit))

        def piece_at(spot: int) -> Piece | None:
            if not is_occupied(image, spot):
                return None
            if not heads[spot]:
                return Piece(UNKNOWN, 0)
            unit = max(heads[spot])[1]
            if spot < BENCH_START:
                return Piece(unit, count_pieces(image, spot))
            # 备战席背景不同，几乎都是 1 级，数头顶就够了
            return Piece(unit, sum(name == unit for _, name in heads[spot]))

        return tuple(piece_at(spot) for spot in heads)

    def gist(self, reading: PrepView) -> object:
        """种类和等级偶尔会随动画抖动，画面变没变只看数字和哪些格子有棋子。"""
        return reading._replace(pieces=()), tuple(piece is not None for piece in reading.pieces)

    def choose(self, context: Context, reading: PrepView, params: dict[str, Any], no_effect: bool) -> Box | None:
        # 第几局、这一局开战过几次：变了就是新一轮备战，步数和“没反应”的记录重新算
        wave_key = (
            context.get_hit_count("CosmicConquest_Settlement"),
            context.get_hit_count("CosmicConquest_Prep_Battle"),
        )
        if wave_key != self._wave_key:
            self._wave_key, self._steps, self._failures = wave_key, 0, Counter()
        elif no_effect and self._last_step:
            self._failures[self._last_step] += 1
            self._last_step = None  # 同一轮里几个节点都会来问，只记一次

        blocked = [step for step, times in self._failures.items() if times >= MAX_TRIES]
        step = plan_prep(reading, blocked) if self._steps < MAX_STEPS_PER_WAVE else Step("battle")
        if step.action != params["step"]:
            return None
        self._last_step = step
        self._steps += 1
        if step.action == "battle":
            logger.info(
                f"[群星征服战] 第 {reading.wave}/{reading.last_wave} 波开战："
                f"上场 {reading.deployed}/{reading.capacity}，剩余星辉 {reading.stars}"
            )
        if step.action != "drag":
            return HIT
        logger.debug(f"[群星征服战] 拖动 {reading.pieces[step.source]}：{step.source} → {step.target}")
        end_x, end_y = center_of(step.target)
        context.override_pipeline(
            {"CosmicConquest_Prep_Drag": {"action": {"param": {"end": [end_x - 5, end_y - 5, 10, 10]}}}}
        )
        x, y = center_of(step.source)
        return (x - 5, y - 5, 10, 10)


# ---------------------------------------------------------------- 群星特快

# 三条词条相对第一条的纵向偏移
EXPRESS_ROWS = (0, 46, 92)
# 锁 0 / 1 / 2 条时派送一次的价格；锁 3 条要 60，不划算，从不这样做
EXPRESS_PRICES = (10, 20, 40)
MAX_EXPRESS_ROLLS = 60


class ExpressRow(NamedTuple):
    text: str
    maxed: bool
    recommended: bool
    locked: bool


class ExpressView(NamedTuple):
    unit: str
    coins: int
    # 「派送一次」按钮上的价格；没解锁的魔精没有这个按钮，为 None
    price: int | None
    rows: tuple[ExpressRow, ...]


def plan_express(view: ExpressView, all_maxed: bool) -> str | int:
    """对当前魔精做什么："next" 换下一只、"stop" 钱不够了、"roll" 派送一次，或整数 = 点第几条的锁。"""
    if view.price is None:
        return "next"  # 没解锁
    if any("派送" in row.text or "获得提升" in row.text for row in view.rows):
        wanted_locks: set[int] = set()  # 还没派送过，没有词条
    elif not all_maxed:
        # 第一轮：不锁，把三条的数值都刷到上限（进度只涨不跌，每次最便宜）
        if all(row.maxed for row in view.rows):
            return "next"
        wanted_locks = set()
    else:
        # 第二轮：数值已封顶，只换词条种类。锁住想要的（最多两条）继续刷
        wanted = EXPRESS_UNITS[view.unit][1]
        good = [i for i, row in enumerate(view.rows) if row.recommended or any(w in row.text for w in wanted)]
        if len(good) == len(view.rows):
            return "next"
        wanted_locks = set(good[:2])

    price = EXPRESS_PRICES[len(wanted_locks)]
    if view.coins < price:
        return "stop"
    locked = {i for i, row in enumerate(view.rows) if row.locked}
    if wrong := locked ^ wanted_locks:
        return min(wrong)
    # 派送会花掉代币且不能撤销，价格和预期不符就不点
    return "roll" if view.price == price else "stop"


@AgentServer.custom_recognition("CosmicConquestExpressPage")
class ExpressPage(Page[ExpressView]):
    """群星特快：给四只主力刷词条。step=click：下一步要点的位置；step=done：没有要做的了。"""

    def forget(self) -> None:
        super().forget()
        self._visit = -1

    def read(self, context: Context, image: np.ndarray) -> ExpressView | None:
        coins = first_number(read_text(context, image, "CosmicConquest_Read_ExpressCoins"))
        unit = read_text(context, image, "CosmicConquest_Read_ExpressName")
        if coins is None or not unit:
            return None
        rows = tuple(
            ExpressRow(
                text=read_text(context, image, "CosmicConquest_Read_ExpressRow", dy=dy),
                maxed=is_shown(context, image, "CosmicConquest_Read_ExpressRowMaxed", dy=dy),
                recommended=is_shown(context, image, "CosmicConquest_Read_ExpressRowRecommended", dy=dy),
                locked=is_shown(context, image, "CosmicConquest_Read_ExpressRowLocked", dy=dy),
            )
            for dy in EXPRESS_ROWS
        )
        return ExpressView(
            unit, coins, first_number(read_text(context, image, "CosmicConquest_Read_ExpressPrice")), rows
        )

    def choose(self, context: Context, reading: ExpressView, params: dict[str, Any], no_effect: bool) -> Box | None:
        visit = context.get_hit_count("CosmicConquest_Settlement")
        if visit != self._visit:  # 新的一局：名单和进度重新开始
            self._visit = visit
            self._todo = list(EXPRESS_UNITS)
            self._second_round: list[str] = []
            self._all_maxed = False
            self._rolls = 0
            no_effect = False
        box = self._next_click(reading, no_effect)
        if params["step"] == "done":
            return HIT if box is None else None
        return box

    def _next_click(self, reading: ExpressView, no_effect: bool) -> Box | None:
        while self._todo:
            unit = self._todo[0]
            (x, y), _ = EXPRESS_UNITS[unit]
            if reading.unit != unit:
                if not no_effect:
                    return (x - 10, y - 10, 20, 20)
                self._todo.pop(0)  # 点了头像也切不过去：还没解锁
                no_effect = False
                continue
            action = plan_express(reading, self._all_maxed)
            if action != "next":
                if no_effect or action == "stop" or self._rolls >= MAX_EXPRESS_ROLLS:
                    return None
                if isinstance(action, int):
                    return (744, 405 + EXPRESS_ROWS[action], 10, 10)
                self._rolls += 1
                return (600, 625, 60, 20)
            self._todo.pop(0)
            # 数值刷满但词条还不理想的，等第一轮全部刷满后再来
            if not self._all_maxed and plan_express(reading, True) != "next":
                self._second_round.append(unit)
            if not self._todo and not self._all_maxed:
                self._todo, self._all_maxed = self._second_round, True
        return None


# ---------------------------------------------------------------- 停止条件


@AgentServer.custom_recognition("CosmicConquestCountReached")
class CountReached(SafeRecognition):
    """节点 node 的命中次数达到 limit 时命中；limit 为 0 表示不限。用来数打了几局、几场。"""

    def __init__(self) -> None:
        super().__init__()
        self._logged = (0, 0)

    def locate(self, context: Context, argv: CustomRecognition.AnalyzeArg, params: dict[str, Any]) -> Box | None:
        node, limit = params["node"], int(params["limit"])
        count = context.get_hit_count(node)
        progress = (argv.task_detail.task_id, count)
        if count and progress != self._logged:
            self._logged = progress
            logger.info(
                f"[群星征服战] 已完成 {count} {'场连战' if node == 'CosmicConquest_StarTour_Fight' else '局远征'}"
            )
        return HIT if 0 < limit <= count else None


@AgentServer.custom_recognition("CosmicConquestStreakReached")
class StreakReached(SafeRecognition):
    """星际巡演「当前胜场记录」达到 target 时命中；target 为 0 表示不限。"""

    def __init__(self) -> None:
        super().__init__()
        self._last: int | None = None

    def locate(self, context: Context, argv: CustomRecognition.AnalyzeArg, params: dict[str, Any]) -> Box | None:
        streak = parse_streak(read_text(context, argv.image, "CosmicConquest_StarTour_Win"), self._last)
        if streak is None:
            if int(params["target"]) == 0:
                return None  # 不限连胜，读不出也接着打
            logger.warning("[群星征服战] 没读出当前胜场，先离开，连胜会保留")
            return HIT
        if streak != self._last:
            self._last = streak
            logger.info(f"[群星征服战] 当前连胜 {streak}")
        return HIT if 0 < int(params["target"]) <= streak else None


def parse_streak(text: str, last: int | None) -> int | None:
    """从「当前胜场记录为 101!」里取数字。last 是上一次的胜场，没有就传 None。"""
    found = re.search(r"记录为(\d+)([!！]?)", text)
    if not found:
        return None
    streak = int(found[1])
    # 句尾的叹号偶尔读成 1（101! → 1011）：没看到叹号、末位是 1、又和上次接不上，就去掉末位
    if not found[2] and streak > 10 and streak % 10 == 1 and (last is None or streak not in (last, last + 1)):
        return streak // 10
    return streak

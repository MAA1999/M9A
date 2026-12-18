"""重返未来：1999 v4.2 活动「群星征服战 (Cosmic Conquest)」自定义动作模块。"""

import colorsys
import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from custom.reco.cosmic_conquest import DEFAULT_MANAGER, CQState, UnitPiece
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from maa.define import BoxAndScoreResult, OCRResult, RecognitionDetail
from maa.pipeline import JOCR, JRecognitionType, JTemplateMatch
from utils.logger import logger
from utils.maa_types import is_hit, ocr_results, results_as
from utils.params import parse_params

type Rect = tuple[int, int, int, int]
type Pt = tuple[int, int]
type SlotPos = int | tuple[int, int]
type MergeAct = tuple[str, SlotPos, str, SlotPos, str, int]
type ExpRow = tuple[str, bool, bool, bool]
RunResult = CustomAction.RunResult

VOYAGER = "远旅"
ZONE_NAMES = tuple("近邻星系Ⅰ 近邻星系Ⅱ 遥远星域Ⅰ 遥远星域Ⅱ 宇宙深处Ⅰ 宇宙深处Ⅱ".split())
MEMBER_PRIMARY, MEMBER_BACKUP = ("门卫魔精", "急救魔精", "特效魔精", "惊魂魔精"), ("飞镖魔精", "票务魔精")
MEMBER_BLACKLIST, _R0 = ("特技魔精", "高速骑手"), (1, 3, 2, 0, 4)
UNITS: dict[str, tuple[str, tuple[int, ...], tuple[int, ...], int, int]] = {
    "门卫魔精": ("Doorman", (4, 3), _R0, 2, 0),
    "急救魔精": ("Medic", (2, 3, 1), (2, 1, 3, 0, 4), 2, 0),
    "特效魔精": ("Vfx", (0, 1, 2), (0, 2, 4, 1, 3), 0, 1),
    "飞镖魔精": ("Dart", (0, 1, 2), _R0, 0, 0),
    "惊魂魔精": ("Spook", (0, 1, 2), _R0, 0, 0),
    "票务魔精": ("", (4, 3), _R0, 2, 0),
    "unknown": ("", (2, 3, 1, 0, 4), _R0, 0, 0),
}
MERCHANT_KWS = (
    (r"突击训练.*经验|招募.*突击训练|大篷车.*训练|训练.*大篷车|全体.*升级|魔精.*升级", 100, 0),
    (r"(?<!消耗「)(?<!消耗)小小星辉|免费招募|定时补给|额外获得|额外营收|备战区为空|概率.*免费|刷新次数", 70, 15),
    (r"所有团员|全体|最大生命护盾|开场补给|攻速|防御|伤害|平稳驾驶", 40, 0),
    (r"战斗失败时|挽回好名声", -30, 0),
    (r"仅剩一个|最后英雄|大篷车.*12级|随机变化", -100, 0),
)
TRAINING_KWS = (
    (r"40%.*护盾|反伤|格挡.*回血", 45),
    (r"沉默|削血|流血|减疗|群攻|范围|灼烧|冰霜|驱散|复活|护盾|产.*星辉|穿透", 35),
)
_TWK = "所有团员 全体 特效魔精 惊魂魔精 票务魔精 急救魔精 门卫魔精 飞镖魔精".split()
TARGET_WEIGHTS = dict(zip(_TWK, (20, 20, 16, 15, 14, 10, 8, 6), strict=True))
_EP = (("攻击", "攻速"), ("攻击", "冷却缩减", "攻速"), ("防御", "生命"), ("生命", "冷却缩减", "攻速"))
EXPRESS_PREFS: dict[str, tuple[str, ...]] = dict(zip("特效魔精 惊魂魔精 门卫魔精 急救魔精".split(), _EP, strict=True))
MATCH_SCOPED_HIT_NODES = tuple(
    "CQ_SetupConfirm CQ_SelectMembers CQ_StartExpedition CQ_Merchant CQ_TrainingPick CQ_ClickBattle "
    "CQ_BattleSpeed2x CQ_CloseUnitDetail CQ_CloseSubPage CQ_CloseInspectView CQ_RunSettlementClose "
    "CQ_RankUpClose CQ_CloseGarment CQ_LobbyExpress".split()
)
_G, _GY, _GX = range(5), (188, 267, 351, 439, 535), (879, 885, 892, 900, 908)
_GI = ((155, 83, 52), (233, 87, 55), (314, 90, 60), (400, 94, 65), (491, 99, 75))
_CELLS = [(r, c) for r in _G for c in _G]
GRID_CENTERS = tuple(tuple((round(402 - 8 * r + (_GX[r] - 402 + 8 * r) * c / 4), _GY[r]) for c in _G) for r in _G)
GRID_INNER_ROIS = tuple(tuple((GRID_CENTERS[r][c][0] - _GI[r][1] // 2, *_GI[r]) for c in _G) for r in _G)
_BX = (538, 657, 776, 894)
BENCH_INNER_ROIS, BENCH_CENTERS = tuple((x + 12, 610, 78, 78) for x in _BX), tuple((x + 51, 649) for x in _BX)
_CHEV: tuple[tuple[str, SlotPos, Pt, int, int, float, float], ...] = (
    *(("board", (r, c), GRID_CENTERS[r][c], 80, 45, 30.0, 27.0) for r, c in _CELLS),
    *(("bench", i, pt, 65, 55, 25.0, 25.0) for i, pt in enumerate(BENCH_CENTERS)),
)
HUD_POPCAP_ROI, HUD_STARS_ROI, HUD_HP_ROI = (608, 10, 122, 44), (805, 28, 100, 40), (85, 325, 50, 48)
HUD_CARAVAN_LV_ROI, HUD_CARAVAN_COST_ROI = (402, 686, 72, 30), (395, 616, 88, 42)
HUD_RECRUIT_COST_ROI, HUD_TRAINING_ROI = (1025, 608, 185, 55), (560, 12, 160, 48)
_TRX = ((90, 105, 225, 381), (505, 520, 640, 794), (915, 935, 1055, 1208))
EXPRESS_BTN_PT, EXPRESS_ROW_Y = (632, 635), (390, 436, 482)
_EXN = "门卫魔精 高速骑手 急救魔精 飞镖魔精 特技魔精 特效魔精 票务魔精 惊魂魔精".split()
EXPRESS_SLOTS: dict[str, Pt] = {n: (351 if i < 4 else 915, 141 + 125 * (i % 4)) for i, n in enumerate(_EXN)}
_PURE_STAT_RE = re.compile(
    r"(?:所有团员|全体|我方|团员|自身|攻击力?|最大生命值?|生命上限|生命值?|防御力?|攻击速度|攻速|移动速度|移速|"
    r"冷却缩减|冷却时间|技能冷却|暴击率?|暴击创伤|治疗效果|治疗量|伤害提升|伤害加成|受创减免|免伤|提升|提高|增加|"
    r"降低|减少|[+＋\-－]?\d+(?:\.\d+)?%?|点|秒|[，,。、；;：:\s])"
)
_PAIR_RE, _INT_RE = re.compile(r"(\d+)\s*/\s*(\d+)"), re.compile(r"(\d+)")


def _crop(img: np.ndarray, r: Rect) -> np.ndarray | None:
    x0, y0, x1, y1 = max(0, r[0]), max(0, r[1]), min(img.shape[1], r[0] + r[2]), min(img.shape[0], r[1] + r[3])
    return p if x1 > x0 and y1 > y0 and (p := img[y0:y1, x0:x1]).size else None


def parse_wave(s: str) -> tuple[int, int] | None:
    return (w, t) if (m := _PAIR_RE.search(s)) and 1 <= (w := int(m.group(1))) <= (t := int(m.group(2))) <= 20 else None


def parse_popcap(text: str, expected_cap: int | None = None) -> tuple[int, int] | None:
    def cln(s0: str, cap: int) -> int:
        return next((int(x) for x in (s0, s0[1:], s0[-1]) if x and int(x) <= cap), int(s0))

    s = re.sub(r"\s+", "", text)
    if m := _PAIR_RE.search(re.sub(r"[Il|／\\]", "/", s)):
        return (cln(m.group(1), cap), cap) if (cap := int(m.group(2))) > 0 else None
    if not (dm := _INT_RE.search(s)):
        return None
    dg = dm.group(1)
    if expected_cap and expected_cap >= 4 and dg.endswith(suf := f"1{expected_cap}") and len(dg) > len(suf):
        if 0 <= (d := cln(dg[: -len(suf)], expected_cap)) <= expected_cap:
            return (d, expected_cap)
    return (d, c) if len(dg) == 3 and dg[1] == "1" and 4 <= (c := int(dg[2])) <= 9 and (d := int(dg[0])) <= c else None


def parse_stars_ocr(s: str) -> int | None:
    return int(m.group(1)) if (m := _INT_RE.search(s)) else (0 if s.strip(" .,'\"`-_|\t\n") in set("CcOoDQ") else None)


def parse_recruit_cost(text: str, default_cost: int = 5) -> tuple[int, int]:
    if "免费" in (s := re.sub(r"\s+", "", text)):
        return (int(m.group(1)) if (m := re.search(r"免费\s*(\d+)\s*次", s)) else 1, 0)
    nums = [int(t) for t in _INT_RE.findall(re.sub(r"\d+\.", " ", text))]
    return (0, ([n for n in nums if 1 <= n <= 20] or nums or [default_cost])[-1])


def is_valid_member_card(raw_text: str, box: Any) -> tuple[str | None, bool]:
    if not (nm := re.sub(r"\s+", "", raw_text)):
        return (None, False)
    if "?" in nm or "？" in nm or "解锁" in nm:
        return (None, True)
    ok = 90 <= box[0] and box[0] + box[2] <= 1190 and bool(re.fullmatch(r"[\u4e00-\u9fff]{4,8}", nm))
    return (nm, False) if ok else (None, False)


def classify_training_quality(img: np.ndarray, roi: Rect) -> str:
    if (p := _crop(img, roi)) is None or p.ndim < 3 or p.shape[2] < 3:
        return "copper"
    b, g, r = (max(0.0, min(255.0, float(c))) / 255.0 for c in p[:, :, :3].mean(axis=(0, 1)))
    h, s, v = (a * k for a, k in zip(colorsys.rgb_to_hsv(r, g, b), (360.0, 100.0, 100.0), strict=True))
    if 40 <= h <= 58 and s >= 48 and v >= 56:
        return "gold"
    return "silver" if 190 <= h <= 240 and s <= 22 else ("prismatic" if s >= 30 and not (20 <= h <= 58) else "copper")


def score_merchant_card(title: str, desc: str, *, active_manager: str, wave: int, hp: int) -> int:
    if not (text := re.sub(r"\s+", "", f"{title}{desc}")):
        return -999
    tot = sum(sc + (eb if wave <= 5 else 0) for pat, sc, eb in MERCHANT_KWS if re.search(pat, text))
    tot += (60 if active_manager == VOYAGER else -100) if "隐藏菜单" in text else 0
    return tot + ((25 if hp >= 6 else -80) if re.search(r"扣除.{0,6}生命|消耗.{0,6}生命", text) else 0)


def score_training_card(q: str, tgt: str, desc: str, mgr: str = DEFAULT_MANAGER, cdr0: int = 0) -> tuple[int, int, int]:
    t, d = re.sub(r"\s+", "", tgt), re.sub(r"\s+", "", desc)
    c = t + d
    sb = max((sc for pat, sc in TRAINING_KWS if re.search(pat, c)), default=0)
    sb = 30 if not sb and len(d) >= 12 and len(_PURE_STAT_RE.sub("", d)) >= 4 else sb
    tsc = max((w for n, w in TARGET_WEIGHTS.items() if n in t or (not t and n in c)), default=0)
    m = re.search(r"冷却(?:缩减|时间)?[^0-9%]{0,8}(\d+)%", c) or re.search(r"(\d+)%[^0-9]{0,6}冷却", c)
    cdr = int(m.group(1)) if m else 0
    other = sb > 0 or any(k in d for k in ("攻击", "生命", "防御", "攻速", "暴击", "伤害"))
    pen = (-5 if other else -50) if (cdr or "冷却" in c) and cdr0 >= (40 if mgr == VOYAGER else 55) else 0
    return ({"prismatic": 40, "gold": 25, "silver": 12}.get(q, 0) + sb + tsc + pen, cdr, sb)


def express_row_flags(img: np.ndarray, row_idx: int, text: str) -> tuple[bool, bool, bool]:
    y0, pm = EXPRESS_ROW_Y[row_idx], re.search(r"\+?\s*(\d+(?:\.\d+)?)\s*%", text)
    pct = float(pm.group(1)) if pm else 0.0
    mx = ("冷却" in text and pct >= 9.95) or ("冷却" not in text and pct >= 19.95)
    if (p := _crop(img, (640, y0, 86, 36))) is not None and p.ndim >= 3:
        mx = mx or int(((p[:, :, 2] > 180) & (p[:, :, 1] < 110) & (p[:, :, 0] < 110)).sum()) >= 60
    th = lk = False
    if (p := _crop(img, (480, y0 - 6, 26, 26))) is not None and p.ndim >= 3:
        th = int(((p[:, :, 2] > 180) & (p[:, :, 1] > 60) & (p[:, :, 1] < 130) & (p[:, :, 0] < 70)).sum()) >= 40
    if (p := _crop(img, (730, y0 + 2, 38, 36))) is not None and p.ndim >= 3:
        gold = int(((p[:, :, 2] > 170) & (p[:, :, 1] > 140) & (p[:, :, 0] < 105)).sum())
        shr = int((p[4:16, 15:28, :3].mean(axis=2) < 110).sum()) if p.shape[0] >= 16 and p.shape[1] >= 28 else 0
        lk = (float(p[:, :, 2].mean()) > 171.0 and shr >= 38) or gold >= 8
    return mx, th, lk


def decide_express_step(r: Sequence[ExpRow], unr: bool, c: int, pf: Sequence[str], ph: int) -> tuple[str, list[int]]:
    if unr:
        return ("roll" if c >= 10 else "stop", [])
    lk = [i for i, x in enumerate(r) if x[3]]
    if ph == 1:
        if r and all(x[1] for x in r):
            return ("next", [])
        return ("toggle", lk) if lk else ("roll" if c >= 10 else "stop", [])
    ext = (*pf, *(("冷却",) if "冷却缩减" in pf else ()), *(("移速",) if "移动速度" in pf else ()))
    good = [i for i, (t, _, th, _) in enumerate(r) if th or any(s in t for s in ext)]
    if r and len(good) >= len(r):
        return ("next", [])
    if c < (10, 20, 40)[len(tgt := good[:2])]:
        return ("stop", [])
    return ("toggle", diff) if (diff := sorted(set(lk) ^ set(tgt))) else ("roll", [])


@dataclass
class HudSnapshot:
    wave: int | None
    deployed: int | None
    cap: int | None
    stars: int | None
    hp: int | None
    train_lv: int | None
    train_cost: int | None
    caravan_lv: int | None
    caravan_cost: int | None
    recruit_free: int
    recruit_cost: int
    total_waves: int | None = None


def can_upgrade_caravan(hud: HudSnapshot, mgr: str = DEFAULT_MANAGER) -> bool:
    lv, c, st, dep, cap, tlv = hud.caravan_lv, hud.caravan_cost, hud.stars, hud.deployed, hud.cap, hud.train_lv
    if lv is None or c is None or st is None or dep is None or cap is None or tlv is None:
        return False
    if st < c or dep < cap or (c == 1 and (hud.hp or 0) <= 4) or (nxt := lv + 1) > (9 if mgr == VOYAGER else 10):
        return False
    return nxt < tlv if mgr == VOYAGER else nxt <= tlv


def decide_prep_action(
    hud: HudSnapshot,
    board: Sequence[Sequence[UnitPiece | None]],
    bench: Sequence[UnitPiece | None],
    mgr: str = DEFAULT_MANAGER,
    w1_tr: int = 0,
    blk: set[Any] | None = None,
    chain: Sequence[tuple[str, SlotPos]] = (),
) -> tuple[str, Any, Any, str]:
    b, occ_bn = blk or set(), sum(p is not None for p in bench)
    bn_ok, dep, cap, st, lv, tc = occ_bn < len(bench), hud.deployed, hud.cap, hud.stars, hud.train_lv, hud.train_cost
    bd_ok = dep is not None and cap is not None and dep < cap
    free_rc = "recruit" not in b and hud.recruit_free > 0 and (bn_ok or bd_ok)
    pay_rc = "recruit" not in b and hud.recruit_free == 0 and bn_ok and st is not None and st >= hud.recruit_cost
    slots: list[tuple[str, SlotPos, UnitPiece]] = [("bench", i, p) for i, p in enumerate(bench) if p]
    slots.extend(("board", (r, c), p) for r, rw in enumerate(board) for c, p in enumerate(rw) if p)
    full = dep is not None and cap is not None and dep >= cap
    base3 = full or occ_bn > 0 or free_rc or pay_rc or (hud.wave or 0) >= 4 or (dep or 0) >= 3
    tiles = Counter(p.unit for k, _, p in slots if k == "board")
    mcands: list[tuple[tuple[int, int, int, int], MergeAct]] = []
    for i, (k1, p1, u1) in enumerate(slots):
        _, _, _, scap, p5 = UNITS.get(u1.unit, UNITS["unknown"])
        ok3 = base3 or (scap > 0 and tiles[u1.unit] >= scap)
        if u1.unit == "unknown" or not (1 <= u1.level < 5) or (k1 == "board" and u1.level == 3 and not ok3):
            continue
        tie = -p1 if isinstance(p1, int) else -(p1[0] * 5 + p1[1])
        for k2, p2, u2 in slots[i + 1 :]:
            if u1 == u2 and (k1, p1, k2, p2) not in b:
                rk = (3 if k2 == "board" else 2) if k1 == "bench" else 1
                mcands.append(((rk, 10 * p5, u1.level, tie), (k1, p1, k2, p2, u1.unit, u1.level)))
    if mcands:
        m = max(mcands, key=lambda x: x[0])[1]
        return ("merge", m, None, f"merge {m[4]} Lv.{m[5]}")
    unp = [(k, p0, u) for k, p0, u in slots if ("chev", k, p0) not in b and u.level < 5]
    if chain and sum(u.level < 5 for _, _, u in slots) >= 2:
        if ck := next((x for x in chain if x in {(k, p0) for k, p0, _ in unp}), None):
            return ("chevron_check", ck[0], ck[1], f"chain {ck}")
    if bd_ok:
        cs = [(i, p) for i, p in enumerate(bench) if p and ("deploy", i) not in b]
        for bi, pc in sorted(cs, key=lambda x: (x[1].level, x[1].unit != "unknown"), reverse=True):
            _, cols, rows, _, _ = UNITS.get(pc.unit, UNITS["unknown"])
            order = [(r, c) for c in cols for r in rows] + _CELLS
            if cell := next(((r, c) for r, c in order if board[r][c] is None), None):
                return ("deploy", bi, cell, f"deploy {pc.unit}")
    if len(unp) >= 2 and (uk := next(((k, p0) for k, p0, u in unp if u.unit == "unknown" or not u.level), None)):
        return ("chevron_check", uk[0], uk[1], f"chevron {uk[0]}[{uk[1]}]")
    tr_ok = "train" not in b and st is not None and lv is not None and tc is not None and lv < 10 and st >= tc
    cv_ok = "caravan" not in b and can_upgrade_caravan(hud, mgr)
    w, tw = hud.wave, hud.total_waves
    w12, end = w is not None and w <= 2, w is not None and tw is not None and w >= tw
    ot = w12 and mgr == VOYAGER and ((lv is not None and lv < 2) or w1_tr < 2) and tr_ok
    or_ = (w12 and (dep or 0) + occ_bn < 4 or bd_ok) and pay_rc
    acts = (("train", ot), ("recruit", or_), ("caravan", cv_ok), ("train", tr_ok), ("recruit", pay_rc))
    if end:
        acts = (("train", tr_ok), ("caravan", cv_ok), ("recruit", pay_rc))
    if k := next((k for k, ok in (("recruit", free_rc), *acts) if ok), None):
        return (k, None, None, f"w{w}/{tw}" if end else k)
    if len(unp) >= 2:
        n5 = Counter(u.unit for _, _, u in slots if u.level < 5)
        sw = [(k, p0) for k, p0, u in unp if u.unit == "unknown" or not u.level or n5[u.unit] >= 2 or n5["unknown"]]
        if len(sw) >= 2:
            return ("chevron_check", sw[0][0], sw[0][1], f"sweep {sw[0]}")
    return ("done", None, None, f"w{w}/{tw}" if w and tw else "done")


class _IO:
    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    def grab(self, clean: bool = False) -> np.ndarray:
        im = self.ctx.tasker.controller.post_screencap().wait().get()
        return self.tap((100, 500), 0.3) if clean and self.hit(im, (815, 188, 110, 42), ["加成详情"]) else im

    def click(self, pt: Pt) -> None:
        self.ctx.tasker.controller.post_click(*pt).wait()

    def tap(self, pt: Pt, delay: float) -> np.ndarray:
        self.click(pt)
        time.sleep(delay)
        return self.grab()

    def ocr(self, img: np.ndarray, roi: Rect) -> list[OCRResult]:
        return ocr_results(self.ctx.run_recognition_direct(JRecognitionType.OCR, JOCR(roi=roi), img))

    def txt(self, img: np.ndarray, roi: Rect, sep: str = "") -> str:
        return sep.join(x.text for x in self.ocr(img, roi))

    def hit(self, img: np.ndarray, roi: Rect, exp: list[str]) -> bool:
        return is_hit(self.ctx.run_recognition_direct(JRecognitionType.OCR, JOCR(roi=roi, expected=exp), img))

    def tm(self, img: np.ndarray, roi: Rect, tpl: str, th: float) -> RecognitionDetail | None:
        p = JTemplateMatch(roi=roi, template=[f"CosmicConquest/{tpl}"], threshold=[th])
        return self.ctx.run_recognition_direct(JRecognitionType.TemplateMatch, p, img)

    def num(self, img: np.ndarray, roi: Rect, lv: bool = False) -> int | None:
        s = self.txt(img, roi)
        m = (re.search(r"[Ll][Vv]\.?\s*(\d+)", s) or _INT_RE.search(s)) if lv else _INT_RE.search(s)
        return int(m.group(1)) if m else None

    def cnt(self, img: np.ndarray, roi: Rect) -> int | None:
        return int(m.group(1)) if (m := _PAIR_RE.search(re.sub(r"\s+", "", self.txt(img, roi)))) else None

    def drag(self, p1: Pt, p2: Pt) -> np.ndarray:
        self.ctx.tasker.controller.post_swipe(*p1, *p2, 400).wait()
        time.sleep(0.35)
        return self.grab(True)

    def _move(self, x1: int, y1: int, x2: int, y2: int, n: int, dt: float) -> None:
        for s in range(1, n + 1):
            if self.ctx.tasker.stopping:
                break
            self.ctx.tasker.controller.post_touch_move(x1 + (x2 - x1) * s // n, y1 + (y2 - y1) * s // n).wait()
            time.sleep(dt)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, dur: int) -> None:
        n = max(8, min(20, dur // 45))
        self.ctx.tasker.controller.post_touch_down(x1, y1).wait()
        try:
            time.sleep(0.05)
            self._move(x1, y1, x2, y2, n, max(0.015, dur / 1000.0 / n))
            time.sleep(0.18)
        finally:
            self.ctx.tasker.controller.post_touch_up().wait()
        time.sleep(0.35)

    def pt(self, pos: SlotPos) -> Pt:
        return BENCH_CENTERS[pos] if isinstance(pos, int) else GRID_CENTERS[pos[0]][pos[1]]

    def occ(self, pos: SlotPos, img: np.ndarray) -> bool:
        roi, th = (BENCH_INNER_ROIS[pos], 28.0) if isinstance(pos, int) else (GRID_INNER_ROIS[pos[0]][pos[1]], 33.0)
        return float(p.std()) > th if (p := _crop(img, roi)) is not None else False

    def slot(self, pos: SlotPos) -> UnitPiece | None:
        return CQState.bench[pos] if isinstance(pos, int) else CQState.board[pos[0]][pos[1]]

    def set_slot(self, pos: SlotPos, piece: UnitPiece | None) -> None:
        if isinstance(pos, int):
            CQState.bench[pos] = piece
        else:
            CQState.board[pos[0]][pos[1]] = piece

    def reconcile(self, img: np.ndarray) -> tuple[int, int]:
        bo = bn = 0
        for r, c in _CELLS:
            o = self.occ((r, c), img)
            bo, CQState.board[r][c] = bo + o, (CQState.board[r][c] or UnitPiece("unknown", 0)) if o else None
        for bi in range(4):
            if not self.occ(bi, img):
                CQState.bench[bi] = None
                continue
            bn, cur = bn + 1, CQState.bench[bi]
            if cur is None or cur.unit == "unknown":
                best = (-1.0, "unknown")
                for un, (tp, *_) in UNITS.items():
                    if tp and is_hit(d := self.tm(img, (_BX[bi], 598, 102, 102), f"Units/{tp}.png", 0.58)):
                        sc = float(d.best_result.score) if isinstance(d.best_result, BoxAndScoreResult) else 0.58
                        best = max(best, (sc, un))
                CQState.bench[bi] = UnitPiece(best[1], cur.level if cur else 1)
        return bo, bn

    def chevron_merge(self, sk: str, sp: SlotPos) -> tuple[str, SlotPos] | None:
        (sx, sy), tgt = self.pt(sp), None
        ny = max(0, sy - 10)
        self.ctx.tasker.controller.post_touch_down(sx, sy).wait()
        try:
            time.sleep(0.08)
            self._move(sx, sy, sx, ny, 1, 0.18)
            d = self.tm(self.grab(), (280, 130, 720, 570), "MergeChevron.png", 0.7)
            for h in results_as(d, BoxAndScoreResult):
                cx, cy, best = h.box[0] + h.box[2] / 2, h.box[1] + h.box[3] / 2, None
                for k, pos, pt, xh, yh, ox, oy in _CHEV:
                    if (k, pos) != (sk, sp) and -55 <= (dx := cx - pt[0]) <= xh and -65 <= (dy := cy - pt[1]) <= yh:
                        c0 = ((dx - ox) ** 2 + (dy + oy) ** 2, k, pos, pt)
                        best = c0 if best is None or c0[0] < best[0] else best
                if best is not None and (tgt is None or (best[1] == "board" and tgt[0] != "board")):
                    tgt = (best[1], best[2], best[3])
            if tgt:
                self._move(sx, ny, *tgt[2], 8, 0.03)
            else:
                self.ctx.tasker.controller.post_touch_move(sx, sy).wait()
            time.sleep(0.15 if tgt else 0.05)
        finally:
            self.ctx.tasker.controller.post_touch_up().wait()
        time.sleep(0.4 if tgt else 0.18)
        post = self.grab(True)
        if not tgt or self.occ(sp, post):
            return None
        dk, dp, _ = tgt
        kn = [u for u in (self.slot(dp), self.slot(sp)) if u and u.unit != "unknown" and u.level >= 1]
        same = bool(kn) and (len(kn) == 1 or kn[0].unit == kn[1].unit)
        up = UnitPiece(kn[0].unit, min(5, max(u.level for u in kn) + 1)) if same else UnitPiece("unknown", 0)
        self.set_slot(sp, None)
        self.set_slot(dp, up)
        return (dk, dp)


class _CQAction(CustomAction):
    spec: tuple[str, Any, tuple[str, ...]] = ("", None, ())

    def _run(self, ctx: Context, io: _IO, val: Any) -> None: ...

    def run(self, context: Context, argv: CustomAction.RunArg) -> RunResult:
        CQState.ensure_task(argv.task_detail.task_id)
        k, df, vs = self.spec
        try:
            p = parse_params(argv.custom_action_param)
            v = p.get(k, df) if k else None
            ok = (isinstance(v, str) and v in vs) if vs else (isinstance(v, int) and not isinstance(v, bool) and v >= 1)
            if (p and not k) or (k and (set(p) - {k} or not ok)):
                raise ValueError(f"参数非法: {p!r}")
        except ValueError as exc:
            return logger.error(f"[CQ] {type(self).__name__} 错误: {exc}") or RunResult(False)
        self._run(context, _IO(context), v)
        return RunResult(True)


@AgentServer.custom_action("CCQCountBattle")
class CCQCountBattle(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> RunResult:
        CQState.ensure_task(argv.task_detail.task_id)
        b = argv.box
        if not context.tasker.controller.post_click(b[0] + b[2] // 2, b[1] + b[3] // 2).wait().succeeded:
            return logger.warning("CCQCountBattle: 点击失败，本场不计入场数") or RunResult(False)
        CQState.battles += 1
        return logger.info(f"开始第 {CQState.battles} 场连战") or RunResult(True)


@AgentServer.custom_action("CQSelectZone")
class CQSelectZone(_CQAction):
    def _run(self, ctx: Context, io: _IO, val: Any) -> None:
        sw, seen_lk = 0, False
        while not ctx.tasker.stopping:
            img = io.grab()
            nh, lh = io.ocr(img, (40, 430, 1200, 100)), io.ocr(img, (40, 490, 1200, 65))
            lxs = [x.box[0] + x.box[2] / 2 for x in nh + lh if "解锁" in x.text]
            vis: dict[int, tuple[int, bool]] = {}
            for it in nh:
                s = re.sub(r"Ⅱ[IⅠ]|I{2}|Ⅰ{2}", "Ⅱ", re.sub(r"\s+", "", it.text)).replace("I", "Ⅰ")
                idx = (
                    None if "解锁" in s or "通关" in s else next((i for i, n in enumerate(ZONE_NAMES) if n in s), None)
                )
                if idx is not None:
                    cx = it.box[0] + it.box[2] / 2
                    vis[idx] = (int(cx), not any(abs(lx - cx) <= 180 for lx in lxs))
            seen_lk |= any(not u for _, u in vis.values())
            if unlk := [i for i, (_, u) in vis.items() if u]:
                best = max(unlk)
                if seen_lk or best == len(ZONE_NAMES) - 1 or sw >= 4 or best < max(vis):
                    return io.click((vis[best][0], 360))
                io.swipe(1000, 360, 200, 360, 400)
            elif sw < 4:
                io.swipe(300, 360, 1000, 360, 400)
            else:
                return io.click((665, 360))
            sw += 1


@AgentServer.custom_action("CQSelectManager")
class CQSelectManager(_CQAction):
    def _run(self, ctx: Context, io: _IO, val: Any) -> None:
        img = io.grab()
        chosen = VOYAGER if "解锁" not in io.txt(img, (906, 533, 136, 32)) else DEFAULT_MANAGER
        pt = (974, 478) if chosen == VOYAGER else (106, 478)
        top = re.sub(r"\s+", "", io.txt(io.tap(pt, 0.4), (95, 118, 260, 68)))
        if top and chosen not in top and chosen != DEFAULT_MANAGER:
            chosen = DEFAULT_MANAGER
            io.tap((106, 478), 0.4)
        CQState.active_manager = chosen
        logger.info(f"[CQ] 已选经理「{chosen}」")


@AgentServer.custom_action("CQSelectMembers")
class CQSelectMembers(_CQAction):
    def _run(self, ctx: Context, io: _IO, val: Any) -> None:
        rank, c_roi = {n: i for i, n in enumerate((*MEMBER_PRIMARY, *MEMBER_BACKUP))}, (605, 550, 65, 36)
        sel, fail, miss, clicks, sw, saw_lk = set[str](), set[str](), dict[str, int](), 0, 0, False
        cards: list[tuple[str, int, bool]] | None = None
        cnt, wait = None, False
        for ph in (0, 1, 2):
            sdir, prev_ns, single = (-1 if (sw or saw_lk) else 1), None, False
            while clicks < 12 and not ctx.tasker.stopping:
                if cards is None:
                    if wait:
                        time.sleep(0.3)
                    im = io.grab()
                    lxs = [x.box[0] + x.box[2] / 2 for x in io.ocr(im, (40, 390, 1200, 70)) if "解锁" in x.text]
                    cards, wait, saw_lk = [], False, saw_lk or bool(lxs)
                    for it in io.ocr(im, (40, 82, 1200, 60)):
                        nm, lk0 = is_valid_member_card(it.text, it.box)
                        cx = int(it.box[0] + it.box[2] / 2)
                        saw_lk |= (lk := lk0 or (nm is not None and any(abs(lx - cx) <= 160 for lx in lxs)))
                        if nm:
                            cards.append((nm, cx, not lk))
                    if (cnt := io.cnt(im, c_roi)) is not None and cnt >= 4:
                        return
                hit_edge, prev_ns = (prev_ns == (names := tuple(n for n, _, _ in cards))), None
                cands: list[tuple[int, str, int]] = []
                for n, cx, u in cards:
                    bl = any(n == x or (len(n) >= 2 and (n in x or x in n)) for x in MEMBER_BLACKLIST)
                    if u and n not in sel | fail and (n in MEMBER_PRIMARY if ph == 0 else ph == 2 or not bl):
                        cands.append((rank.get(n, 200 if bl else 100), n, cx))
                cands.sort()
                if not cands:
                    if sw >= 5 or (ph == 0 and (saw_lk or hit_edge)):
                        break
                    sdir = -sdir if ph and hit_edge else sdir
                    io.swipe(*(360, 280, 900, 280, 750) if ph and sdir < 0 else (900, 280, 360, 280, 750))
                    sw, cards, wait, prev_ns, single = sw + 1, None, True, names, False
                    continue
                batch = cands[:1] if single else cands[: min(max(1, 4 - (cnt or 0)), 12 - clicks)]
                for k, (_, _, cx) in enumerate(batch):
                    if ctx.tasker.stopping:
                        return
                    io.click((cx, 280))
                    clicks += 1
                    time.sleep(0.25 if k == len(batch) - 1 else 0.18)
                if (nc := io.cnt(io.grab(), c_roi)) is not None and nc >= 4:
                    return
                if cnt is None or nc is None or nc >= cnt + len(batch):
                    sel.update(nm for _, nm, _ in batch)
                    cnt = nc
                elif len(batch) > 1:
                    cards, wait, single = None, True, True
                elif nc == cnt:
                    nm = batch[0][1]
                    miss[nm] = (m := miss.get(nm, 0) + 1)
                    if m >= (2 if nm in rank else 1):
                        fail.add(nm)
                    cards, wait = None, True
                else:
                    sel.add(batch[0][1])
                    if clicks < 12:
                        clicks, nc = clicks + 1, io.cnt(io.tap((batch[0][2], 280), 0.25), c_roi) or nc
                    if (cnt := nc) >= 4:
                        return


@AgentServer.custom_action("CQPickPerk")
class CQPickPerk(_CQAction):
    def _run(self, ctx: Context, io: _IO, val: Any) -> None:
        im, cs = io.grab(), ((95, 235), (500, 639), (905, 1043))
        m, w, h = CQState.active_manager, CQState.last_wave, CQState.last_hp
        scs = [score_merchant_card(io.txt(im, (x, 325, 280, 162)), "", active_manager=m, wave=w, hp=h) for x, _ in cs]
        io.click((cs[max(range(3), key=scs.__getitem__)][1], 370))


@AgentServer.custom_action("CQPickTraining")
class CQPickTraining(_CQAction):
    def _run(self, ctx: Context, io: _IO, val: Any) -> None:
        img, mgr, cdr0 = io.grab(), CQState.active_manager, CQState.accumulated_cdr
        for used in range(2):
            if ctx.tasker.stopping:
                return
            rows: list[tuple[str, int, int, int]] = []
            for t, qx, _, _ in _TRX:
                q = classify_training_quality(img, (qx, 190, 65, 35))
                tt, dt = io.txt(img, (t, 352, 280, 44)), io.txt(img, (t - 5, 398, 285, 140))
                rows.append((q, *score_training_card(q, tt, dt, mgr, cdr0)))
            qs, scs, cdrs, sbs = zip(*rows, strict=True)
            if used == 0 and all(q == "copper" for q in qs) and not any(sbs) and max(scs) < 25:
                if (rem := io.cnt(img, (548, 104, 180, 32))) and rem > 0:
                    img = io.tap((_TRX[min(range(3), key=scs.__getitem__)][3], 178), 0.6)
                    continue
            b = max(range(3), key=scs.__getitem__)
            CQState.accumulated_cdr += cdrs[b]
            return io.click((_TRX[b][2], 290))


@AgentServer.custom_action("CQPrepTurn")
class CQPrepTurn(_CQAction):
    spec = ("max_prep_actions", 25, ())

    def _run(self, ctx: Context, io: _IO, val: Any) -> None:
        if io.hit(img := io.grab(), HUD_TRAINING_ROI, ["选择训练"]):
            return
        clv = io.num(img, HUD_CARAVAN_LV_ROI, True)
        w, tw = parse_wave(io.txt(img, (395, 25, 110, 42))) or (None, None)
        pop = parse_popcap(io.txt(img, HUD_POPCAP_ROI), 3 + clv if clv is not None else None) or (None, None)
        rf, rc = parse_recruit_cost(io.txt(img, HUD_RECRUIT_COST_ROI, " "))
        st, hp = parse_stars_ocr(io.txt(img, HUD_STARS_ROI)), io.num(img, HUD_HP_ROI)
        tlv, tc = io.num(img, (262, 686, 72, 30), True), io.num(img, (255, 616, 85, 42))
        hud = HudSnapshot(w, *pop, st, hp, tlv, tc, clv, io.num(img, HUD_CARAVAN_COST_ROI), rf, rc, tw)
        s = CQState
        if hud.wave is not None and hud.wave != s.last_wave:
            if hud.wave < s.last_wave:
                s.reset_match()
            s.last_wave, s.prep_steps_this_wave, s.wave1_train_done = hud.wave, 0, 0
        s.last_total_waves, s.last_hp = hud.total_waves or s.last_total_waves, s.last_hp if hud.hp is None else hud.hp
        bo, bn = io.reconcile(img)
        if (hud.deployed is None or hud.cap is None) and hud.caravan_lv is not None:
            hud.deployed, hud.cap = (bo if hud.deployed is None else hud.deployed), hud.cap or (3 + hud.caravan_lv)
        blk, chain, stall = set[Any](), list[tuple[str, SlotPos]](), 0

        def _merged(sk: str, dst: tuple[str, SlotPos] | None = None) -> None:
            nonlocal bo, bn, stall
            bo, bn, stall = max(0, bo - (sk == "board")), max(0, bn - (sk != "board")), 0
            hud.deployed = max(0, hud.deployed - (sk == "board")) if hud.deployed is not None else None
            if dst is not None:
                blk.discard(("chev", *dst))
                chain[:] = [dst, *(x for x in chain if x != dst)]

        def _sync(im: np.ndarray, exp: int | None, an: bool = False) -> None:
            p = parse_popcap(io.txt(im, HUD_POPCAP_ROI), exp)
            hud.deployed, hud.cap = p or ((bo if exp else None) if an else bo, exp)

        def _mark(ok: bool, key: Any) -> None:
            nonlocal stall
            stall = 0 if ok else (blk.add(key) or stall + 1)

        while s.prep_steps_this_wave < val and stall < 2 and not ctx.tasker.stopping:
            args = (hud, s.board, s.bench, s.active_manager, s.wave1_train_done, blk, chain)
            kind, a, b, rsn = decide_prep_action(*args)
            if kind == "done":
                tw0 = hud.total_waves or s.last_total_waves
                logger.info(f"[CQ] W{hud.wave or '?'}/{tw0} ({rsn}, st={hud.stars}, pop={hud.deployed}/{hud.cap})")
                return
            s.prep_steps_this_wave += 1
            if kind == "merge":
                sk, sp, dk, dp, un, ulv = a
                img = io.drag(io.pt(sp), io.pt(dp))
                if not io.occ(sp, img) and io.occ(dp, img):
                    io.set_slot(sp, None)
                    io.set_slot(dp, UnitPiece(un, ulv + 1))
                    blk.discard(("chev", dk, dp))
                    has_u = any(p and (p.unit == "unknown" or not p.level) for p in (*s.bench, *sum(s.board, [])))
                    _merged(sk, (dk, dp) if ulv + 1 < 5 and has_u else None)
                elif not io.occ(sp, img):
                    _mark(False, (sk, sp, dk, dp))
                else:
                    blk.add((sk, sp, dk, dp))
                    for k0, p0 in ((sk, sp), (dk, dp)):
                        blk.discard(("chev", k0, p0))
                        if io.occ(p0, img):
                            io.set_slot(p0, UnitPiece(un, 0))
                    logger.info(f"[CQ] 合成换位失步，重置 {sp}/{dp} level=0 交 ^^ 校准")
            elif kind == "deploy":
                pc, img = s.bench[a], io.drag(BENCH_CENTERS[a], GRID_CENTERS[b[0]][b[1]])
                if ok := (not io.occ(a, img) and io.occ(b, img)):
                    s.board[b[0]][b[1]], s.bench[a] = pc or UnitPiece("unknown", 1), None
                    bo, bn = bo + 1, max(0, bn - 1)
                    hud.deployed = hud.deployed + 1 if hud.deployed is not None else None
                _mark(ok, ("deploy", a))
            elif kind == "chevron_check":
                chain[:] = [x for x in chain if x != (a, b)]
                blk.add(("chev", a, b))
                if (dst := io.chevron_merge(a, b)) is not None:
                    _merged(a, dst if (du := io.slot(dst[1])) is None or du.level < 5 else None)
            elif kind == "train":
                if io.hit(io.tap((301, 660), 0.6), HUD_TRAINING_ROI, ["选择训练"]):
                    s.wave1_train_done += int(hud.wave is not None and hud.wave <= 2)
                    return
                _mark(False, "train")
            elif kind == "caravan":
                p0, img = (hud.caravan_cost, hud.caravan_lv, hud.cap, hud.stars, hud.hp), io.tap((443, 660), 0.45)
                hud.caravan_lv = clv = io.num(img, HUD_CARAVAN_LV_ROI, True)
                hud.caravan_cost = io.num(img, HUD_CARAVAN_COST_ROI)
                hud.stars = parse_stars_ocr(io.txt(img, HUD_STARS_ROI))
                _sync(img, 3 + clv if clv is not None else None, True)
                if p0[0] == 1 and (nhp := io.num(img, HUD_HP_ROI)) is not None:
                    hud.hp = s.last_hp = nhp
                _mark((clv, hud.cap, hud.stars) != p0[1:4] or (p0[0] == 1 and hud.hp != p0[4]), "caravan")
            elif kind == "recruit":
                p0, img = (bn >= 4, hud.stars, hud.recruit_free, bo, bn), io.tap((1114, 674), 0.45)
                if io.hit(img, (1090, 90, 190, 65), ["空间已满", "无法招募"]):
                    _mark(False, "recruit")
                    continue
                hud.stars = parse_stars_ocr(io.txt(img, HUD_STARS_ROI))
                hud.recruit_free, hud.recruit_cost = parse_recruit_cost(io.txt(img, HUD_RECRUIT_COST_ROI, " "))
                bo, bn = io.reconcile(img)
                if p0[0] or bo > p0[3]:
                    _sync(img, 3 + hud.caravan_lv if hud.caravan_lv is not None else hud.cap)
                _mark((hud.stars, hud.recruit_free, bo, bn) != p0[1:], "recruit")


@AgentServer.custom_action("CQRecordRun")
class CQRecordRun(_CQAction):
    def _run(self, ctx: Context, io: _IO, val: Any) -> None:
        s = CQState
        s.completed_runs += 1
        dt = max(0.0, time.monotonic() - s.run_started_at) if s.run_started_at > 0 else 0.0
        logger.info(f"[CQ] 第{s.completed_runs}局 ({s.active_manager}, W{s.last_wave}/{s.last_total_waves}, {dt:.1f}s)")
        s.reset_match()
        for node in MATCH_SCOPED_HIT_NODES:
            try:
                ctx.clear_hit_count(node)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[CQ] 清理命中计数失败 {node}: {exc}")


@AgentServer.custom_action("CQUpgradeExpress")
class CQUpgradeExpress(_CQAction):
    def _run(self, ctx: Context, io: _IO, val: Any) -> None:
        img, c_roi, n_roi, b_roi = io.grab(), (1100, 10, 155, 45), (530, 88, 220, 48), (460, 595, 360, 75)
        if (coins := io.num(img, c_roi)) is None or coins < 10:
            return logger.info(f"[CQ] 群星特快跳过: 余额={coins}")
        start_c, rolls, unlocked, status, stop = coins, 0, list[str](), dict[str, str](), False
        for ph, names in ((1, tuple(EXPRESS_PREFS)), (2, unlocked)):
            if ph == 2 and (stop or rolls >= 60 or not unlocked or any(status.get(n) != "3/3满级" for n in unlocked)):
                break
            for name in names:
                if stop or rolls >= 60 or ctx.tasker.stopping:
                    break
                if name not in io.txt(img, n_roi):
                    img = io.tap(EXPRESS_SLOTS[name], 0.45)
                if name not in io.txt(img, n_roi) or "派送" not in io.txt(img, b_roi):
                    status[name] = "未解锁"
                    continue
                if ph == 1:
                    unlocked.append(name)
                prefs, toggles, no_chg, cur_c, res = EXPRESS_PREFS.get(name, ()), 0, 0, None, ""
                while rolls < 60 and not ctx.tasker.stopping:
                    if (c := cur_c if cur_c is not None else io.num(img, c_roi)) is None:
                        stop, res = True, "余额不可读"
                        break
                    cur_c, coins, btn = None, c, io.txt(img, b_roi)
                    txts = [io.txt(img, (490, y, 240, 38)) for y in EXPRESS_ROW_Y]
                    rows = [(t, *express_row_flags(img, i, t)) for i, t in enumerate(txts)]
                    unr = any("通过派送" in t or "获得提升" in t for t in txts)
                    act, idxs = decide_express_step(rows, unr, coins, prefs, ph)
                    if act in ("next", "stop"):
                        stop |= act == "stop"
                        res = ("3/3满级" if ph == 1 else "毕业") if act == "next" else f"余额不足({coins})"
                        break
                    if act == "roll" and any(x in btn for x in (("20", "40", "60") if ph == 1 else ("60",))):
                        if not (idxs := [i for i, r in enumerate(rows) if r[3]]) or toggles >= 3:
                            res = logger.warning(f"[CQ] 群星特快安全拦截: {name} ph={ph} btn={btn!r}") or "费用校验拦截"
                            break
                        act = "toggle"
                    if act == "toggle":
                        if toggles >= 3:
                            res = "切锁受阻"
                            break
                        for i in idxs:
                            img = io.tap((749, EXPRESS_ROW_Y[i] + 20), 0.3)
                        toggles += 1
                        continue
                    prev_c, toggles, rolls = coins, 0, rolls + 1
                    cur_c = io.num(img := io.tap(EXPRESS_BTN_PT, 1.1), c_roi)
                    coins, no_chg = (cur_c if cur_c is not None else coins), (no_chg + 1 if cur_c == prev_c else 0)
                    if no_chg >= 2:
                        stop, res = True, "扣费无响应"
                        break
                status[name] = res or f"达单次上限({rolls})"
        logger.info(f"[CQ] 群星特快结束: 代币 {start_c}->{coins}, 派送 {rolls} 次, 状态={status}")

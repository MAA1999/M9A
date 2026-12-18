"""群星征服战（Cosmic Conquest）精炼参数化全覆盖单测。"""

import ast
import json
import re
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest
from custom.action import cosmic_conquest as cq
from custom.reco import cosmic_conquest as cq_reco
from maa.define import BoxAndScoreResult, OCRResult, RecognitionDetail, Rect

REPO_ROOT = Path(__file__).resolve().parents[1]
_EMPTY = np.empty((0, 0, 3), dtype=np.uint8)
type _R = tuple[int, int, int, int]
_HUD_ROIS: tuple[_R, ...] = (
    (395, 25, 110, 42),
    cq.HUD_POPCAP_ROI,
    cq.HUD_STARS_ROI,
    cq.HUD_HP_ROI,
    (262, 686, 72, 30),
    (255, 616, 85, 42),
    cq.HUD_CARAVAN_LV_ROI,
    cq.HUD_CARAVAN_COST_ROI,
    cq.HUD_RECRUIT_COST_ROI,
)


def _blank() -> np.ndarray:
    return np.zeros((720, 1280, 3), dtype=np.uint8)


def _tex(img: np.ndarray, roi: _R) -> None:
    x, y, w, h = roi
    ys, xs = np.indices((h, w))
    img[y : y + h, x : x + w, :] = np.where((xs + ys) % 2 == 0, 240, 10).astype(np.uint8)[:, :, None]


def _fill(img: np.ndarray, roi: _R, bgr: tuple[int, int, int]) -> None:
    x, y, w, h = roi
    img[y : y + h, x : x + w, :] = bgr


def _det(algo: str, res: list[Any]) -> RecognitionDetail:
    hit = bool(res)
    b, best = (res[0].box, res[0]) if hit else (None, None)
    return RecognitionDetail(int(hit), algo.lower(), algo, hit, b, res, res, best, {}, _EMPTY, [])


_MISS = _det("OCR", [])


def _ocr(items: str | list[tuple[str, _R]], box: _R = (0, 0, 40, 20)) -> RecognitionDetail:
    pairs = [(items, box)] if isinstance(items, str) else items
    return _det("OCR", [OCRResult(box=cast(Any, list(b)), text=t, score=0.99) for t, b in pairs])


def _tm(boxes: _R | list[tuple[_R, float]], score: float = 0.9) -> RecognitionDetail:
    pairs = [(boxes, score)] if isinstance(boxes, tuple) else boxes
    return _det("TemplateMatch", [BoxAndScoreResult(box=cast(Any, list(b)), score=s) for b, s in pairs])


class _Job:
    def __init__(self, val: Any = None, *, ok: bool = True) -> None:
        self._v, self.succeeded = val, ok

    def wait(self) -> "_Job":
        return self

    def get(self) -> Any:
        return self._v


class _Ctrl:
    def __init__(self, frames: list[np.ndarray], *, click_ok: bool = True) -> None:
        self.frames, self.click_ok, self._i, self.ups, self.caps = frames, click_ok, 0, 0, 0
        self.clicks: list[tuple[int, int]] = []
        self.swipes: list[Any] = []
        self.downs: list[Any] = []
        self.moves: list[Any] = []

    def post_screencap(self) -> _Job:
        self.caps += 1
        f = self.frames[min(self._i, len(self.frames) - 1)] if self.frames else _blank()
        self._i = min(self._i + 1, max(0, len(self.frames) - 1))
        return _Job(f)

    def post_click(self, x: int, y: int) -> _Job:
        self.clicks.append((x, y))
        return _Job(None, ok=self.click_ok)

    def post_swipe(self, *args: int) -> _Job:
        self.swipes.append(args)
        return _Job()

    def post_touch_down(self, x: int, y: int) -> _Job:
        self.downs.append((x, y))
        return _Job()

    def post_touch_move(self, x: int, y: int) -> _Job:
        self.moves.append((x, y))
        return _Job()

    def post_touch_up(self) -> _Job:
        self.ups += 1
        return _Job()


class _Ctx:
    def __init__(self, ctrl: _Ctrl, fn: Callable[[Any, Any, np.ndarray], RecognitionDetail] | None = None) -> None:
        self.tasker = SimpleNamespace(controller=ctrl, stopping=False)
        self._fn, self.cleared = fn, list[str]()

    def run_recognition_direct(self, rt: Any, rp: Any, img: np.ndarray) -> RecognitionDetail:
        return self._fn(rt, rp, img) if self._fn else _MISS

    def clear_hit_count(self, node: str) -> None:
        self.cleared.append(node)


def _arg(p: dict[str, Any] | str | None = None, tid: int = 1, box: _R = (100, 200, 80, 40)) -> Any:
    raw = json.dumps(p) if isinstance(p, dict) else (p or "")
    return SimpleNamespace(
        task_detail=SimpleNamespace(task_id=tid), custom_action_param=raw, custom_recognition_param=raw, box=Rect(*box)
    )


def _hud(*vals: str) -> dict[_R, str]:
    defaults = ("5/12", "4/4", "0", "10", "Lv.3", "10", "Lv.2", "10", "5")
    return dict(zip(_HUD_ROIS, vals + defaults[len(vals) :], strict=True))


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cq.time, "sleep", lambda _s: None)
    monkeypatch.setattr(cq_reco.time, "sleep", lambda _s: None)
    cq.CQState.reset_task(task_id=1)


def test_assets_geometry_nodes_and_param_validation() -> None:
    raw = (REPO_ROOT / "resource/base/pipeline/activity/CosmicConquest.json").read_text(encoding="utf-8")
    pipe = json.loads(re.sub(r"(?m)^\s*//.*$", "", raw))
    assert len(cq.MATCH_SCOPED_HIT_NODES) == 14 and not (REPO_ROOT / "data/cosmic_conquest/strategy.json").exists()
    assert all(n in pipe for n in cq.MATCH_SCOPED_HIT_NODES)
    for r in range(5):
        xs = [cq.GRID_CENTERS[r][c][0] for c in range(5)]
        assert xs == sorted(xs) and 0 < xs[0] and xs[-1] < 1280
        if r:
            assert cq.GRID_CENTERS[r][0][1] > cq.GRID_CENTERS[r - 1][0][1]
    assert len(cq.BENCH_CENTERS) == 4 and len(cq.BENCH_INNER_ROIS) == 4
    ctx = cast(Any, _Ctx(_Ctrl([_blank()])))
    for act, bad in [
        (cq.CQSelectZone(), [{"target_zone": "near_1"}, {"extra": 1}, "{bad"]),
        (cq.CQSelectManager(), [{"manager": "远旅"}]),
        (cq.CQPrepTurn(), [{"max_prep_actions": 0}, {"max_prep_actions": True}, {"bad": 1}]),
        (cq.CQRecordRun(), [{"x": 1}]),
    ]:
        assert all(not act.run(ctx, _arg(b)).success for b in bad)
    bad_r: list[Any] = [{"max_runs": -1}, {"max_runs": True}, {"extra": 1}, "{bad"]
    assert all(cq_reco.CQRunLimitReached().analyze(ctx, _arg(b)) is None for b in bad_r)


@pytest.mark.parametrize(
    ("raw", "exp"),
    [("1/12", (1, 12)), ("波次 15/15", (15, 15)), ("0/12", None), ("13/12", None), ("1/21", None), ("abc", None)],
)
def test_parse_wave(raw: str, exp: tuple[int, int] | None) -> None:
    assert cq.parse_wave(raw) == exp


@pytest.mark.parametrize(
    ("raw", "ec", "exp"),
    [
        ("4/4", None, (4, 4)),
        ("94/4", None, (4, 4)),
        ("3I6", None, (3, 6)),
        ("717", None, (7, 7)),
        ("8110", 10, (8, 10)),
        ("98110", 10, (8, 10)),
        ("12", None, None),
    ],
)
def test_parse_popcap(raw: str, ec: int | None, exp: tuple[int, int] | None) -> None:
    assert cq.parse_popcap(raw, ec) == exp


def test_ocr_parsers_and_member_filters() -> None:
    for s, exp in [("28", 28), ("0", 0), ("C", 0), ("c.", 0), ("O", 0), ("o", 0), ("D", 0), ("Q", 0), ("--", None)]:
        assert cq.parse_stars_ocr(s) == exp
    assert cq.parse_recruit_cost("免费3次") == (3, 0) and cq.parse_recruit_cost("免费") == (1, 0)
    assert cq.parse_recruit_cost("1. 消耗 5") == (0, 5) and cq.parse_recruit_cost("无数字", 7) == (0, 7)
    for txt, bx, exp in [
        ("门卫魔精", (150, 90, 120, 30), ("门卫魔精", False)),
        ("门卫魔精", (60, 90, 120, 30), (None, False)),
        ("门卫魔精", (1100, 90, 120, 30), (None, False)),
        ("未解锁", (200, 90, 100, 30), (None, True)),
        ("???", (200, 90, 100, 30), (None, True)),
        ("短名", (200, 90, 100, 30), (None, False)),
    ]:
        assert cq.is_valid_member_card(txt, bx) == exp


def test_turbo_select_members_batch_click_and_rescue() -> None:
    # 同屏批量点击 + 黑名单/未解锁跳过 + 无惯性滑动补选替补
    f0, f1, f2 = _blank(), _blank(), _blank()
    ctrl, seq = _Ctrl([f0, f0, f1, f1, f2]), iter(["0/4", "2/4", "2/4", "4/4"])

    def reco1(_rt: Any, p: Any, im: np.ndarray) -> RecognitionDetail:
        r = tuple(p.roi)
        if r == (605, 550, 65, 36):
            return _ocr(next(seq, "4/4"))
        if r == (40, 390, 1200, 70):
            return _ocr("解锁", (820, 410, 80, 30)) if im is f1 else _MISS
        if r == (40, 82, 1200, 60):
            c0 = [("门卫魔精", (150, 90, 120, 30)), ("特技魔精", (380, 90, 120, 30)), ("特效魔精", (620, 90, 120, 30))]
            c1 = [("飞镖魔精", (200, 90, 120, 30)), ("票务魔精", (480, 90, 120, 30)), ("惊魂魔精", (800, 90, 120, 30))]
            return _ocr(c0 if im is f0 else c1)
        return _MISS

    assert cq.CQSelectMembers().run(cast(Any, _Ctx(ctrl, reco1)), _arg(tid=2)).success
    assert (210, 280) in ctrl.clicks and (680, 280) in ctrl.clicks and (440, 280) not in ctrl.clicks
    assert ctrl.swipes == [] and len(ctrl.downs) >= 1 and len(ctrl.moves) >= 8 and ctrl.ups == len(ctrl.downs)

    # 批量漏点触发单点补救 + 误取消选中自动重补
    ctrl2, c2 = _Ctrl([_blank()] * 10), iter(["0/4", "1/4", "1/4", "2/4", "1/4", "2/4", "4/4"])
    cards = [("门卫魔精", (150, 90, 120, 30)), ("急救魔精", (420, 90, 120, 30)), ("特效魔精", (700, 90, 120, 30))]

    def reco2(_rt: Any, p: Any, _im: np.ndarray) -> RecognitionDetail:
        r = tuple(p.roi)
        return _ocr(next(c2, "4/4")) if r == (605, 550, 65, 36) else (_ocr(cards) if r == (40, 82, 1200, 60) else _MISS)

    assert cq.CQSelectMembers().run(cast(Any, _Ctx(ctrl2, reco2)), _arg(tid=3)).success and len(ctrl2.clicks) >= 5


def test_economy_voyager_and_endgame_dump() -> None:
    eb: list[list[cq.UnitPiece | None]] = [[None] * 5 for _ in range(5)]
    ebn: list[cq.UnitPiece | None] = [None] * 4
    H = cq.HudSnapshot
    assert not cq.can_upgrade_caravan(H(3, 5, 5, 20, 10, 4, 10, 3, 10, 0, 5, 12), "远旅")
    assert cq.can_upgrade_caravan(H(3, 5, 5, 20, 10, 5, 10, 3, 10, 0, 5, 12), "远旅")
    assert not cq.can_upgrade_caravan(H(9, 9, 9, 50, 10, 10, 10, 9, 10, 0, 5, 15), "远旅")
    assert not cq.can_upgrade_caravan(H(4, 5, 5, 10, 4, 6, 10, 3, 1, 0, 5, 12), "库珀花环")
    assert cq.can_upgrade_caravan(H(4, 5, 5, 10, 5, 6, 10, 3, 1, 0, 5, 12), "库珀花环")
    assert cq.decide_prep_action(H(1, 2, 4, 15, 10, 1, 5, 1, 10, 0, 5, 12), eb, ebn, "远旅", 0)[0] == "train"
    assert cq.decide_prep_action(H(5, 3, 5, 20, 10, 3, 10, 2, 10, 0, 5, 12), eb, ebn, "库珀花环")[0] == "recruit"
    for w, tw in ((12, 12), (15, 15)):
        assert cq.decide_prep_action(H(w, 6, 6, 15, 10, 5, 10, 4, 10, 0, 5, tw), eb, ebn, "远旅")[0] == "train"
        assert cq.decide_prep_action(H(w, 6, 6, 8, 10, 10, 99, 6, 99, 0, 5, tw), eb, ebn, "远旅")[0] == "recruit"


def test_merchant_and_training_scoring_hsv_refresh() -> None:
    assert cq.score_merchant_card("测试", "消耗「小小星辉」3点", active_manager="库珀花环", wave=3, hp=10) == 0
    assert cq.score_merchant_card("测试", "获得小小星辉", active_manager="库珀花环", wave=3, hp=10) == 85
    assert cq.score_merchant_card("隐藏菜单", "效果", active_manager="远旅", wave=4, hp=10) == 60
    assert cq.score_merchant_card("隐藏菜单", "效果", active_manager="库珀花环", wave=4, hp=10) == -100
    assert cq.score_merchant_card("血契", "扣除2点生命", active_manager="远旅", wave=4, hp=6) == 25
    assert cq.score_merchant_card("血契", "扣除2点生命", active_manager="远旅", wave=4, hp=5) == -80
    ctrl_p = _Ctrl([_blank()])
    cq.CQState.active_manager, cq.CQState.last_wave, cq.CQState.last_hp = "远旅", 4, 10
    ctx_p = _Ctx(ctrl_p, lambda _rt, p, _im: _ocr("隐藏菜单" if tuple(p.roi)[0] == 500 else "战斗失败时"))
    assert cq.CQPickPerk().run(cast(Any, ctx_p), _arg(tid=1)).success and ctrl_p.clicks == [(639, 370)]

    # HSV 品质（含棱彩 H=227,S=51）+ CDR 软上限（多属性 -5 / 纯冷却 -50）+ 全铜免费刷新 + y=290
    im_q = _blank()
    for x, bgr in ((10, (40, 195, 220)), (40, (200, 185, 175)), (70, (50, 80, 120)), (100, (200, 120, 98))):
        _fill(im_q, (x, 10, 20, 20), bgr)
    got_q = [cq.classify_training_quality(im_q, (x, 10, 20, 20)) for x in (10, 40, 70, 100)]
    assert got_q == ["gold", "silver", "copper", "prismatic"]
    assert cq.score_training_card("copper", "特效魔精", "攻击+10%，冷却缩减15%", "远旅", 40) == (11, 15, 0)
    assert cq.score_training_card("copper", "特效魔精", "冷却缩减15%", "远旅", 40) == (-34, 15, 0)

    f_cop, f_gld = _blank(), _blank()
    for qx in (105, 520, 935):
        _fill(f_cop, (qx, 190, 65, 35), (50, 80, 120))
    _fill(f_gld, (520, 190, 65, 35), (40, 195, 220))
    ctrl_t = _Ctrl([f_cop, f_gld])

    def reco_t(_rt: Any, p: Any, im: np.ndarray) -> RecognitionDetail:
        r = tuple(p.roi)
        if r == (548, 104, 180, 32):
            return _ocr("1/1")
        if r[1] == 352:
            return _ocr("飞镖魔精" if r[0] == 90 else ("特效魔精" if im is f_gld and r[0] == 505 else "门卫魔精"))
        return _ocr("冷却缩减10%" if im is f_gld and r[0] == 500 else "攻击+5%")

    assert cq.CQPickTraining().run(cast(Any, _Ctx(ctrl_t, reco_t)), _arg(tid=5)).success
    assert ctrl_t.clicks == [(381, 178), (640, 290)] and cq.CQState.accumulated_cdr == 10


def test_merge_v31_smart_sweep_and_self_heal() -> None:
    b: list[list[cq.UnitPiece | None]] = [[None] * 5 for _ in range(5)]
    bn: list[cq.UnitPiece | None] = [None] * 4
    H, U = cq.HudSnapshot, cq.UnitPiece
    b[0][0], b[0][1] = U("特效魔精", 4), U("特效魔精", 4)
    m4 = cq.decide_prep_action(H(5, 2, 6, 0, 10, 3, 10, 3, 10, 0, 5, 12), b, bn)
    assert m4[0] == "merge" and m4[1][5] == 4
    b[0][0], b[0][1] = U("特效魔精", 3), U("特效魔精", 3)
    assert cq.decide_prep_action(H(2, 2, 4, 0, 10, 3, 10, 3, 10, 0, 5, 12), b, bn)[0] != "merge"
    assert cq.decide_prep_action(H(4, 2, 4, 0, 10, 3, 10, 3, 10, 0, 5, 12), b, bn)[0] == "merge"

    # 智能 ^^ 终检：永不探 Lv.5 / 孤立单只，仅探同类 >=2 且跳过最后 1 格
    bsw: list[list[cq.UnitPiece | None]] = [[None] * 5 for _ in range(5)]
    bsw[0][0], bsw[0][1], bsw[0][2] = U("特效魔精", 5), U("急救魔精", 2), U("门卫魔精", 3)
    h0 = H(8, 3, 3, 0, 10, 5, 10, 3, 10, 0, 5, 15)
    assert cq.decide_prep_action(h0, bsw, bn)[0] == "done"
    bsw[0][3] = U("门卫魔精", 1)
    assert cq.decide_prep_action(h0, bsw, bn)[:3] == ("chevron_check", "board", (0, 2))
    assert cq.decide_prep_action(h0, bsw, bn, blk={("chev", "board", (0, 2))})[0] == "done"

    # 多 ^^ 优先 board + 连锁合 chain_probe + 换位失步自愈重置 level=0
    cq.CQState.reset_task(task_id=32)
    f0, f1, f2 = _blank(), _blank(), _blank()
    for im, cells in ((f0, ((0, 0), (0, 1), (0, 2))), (f1, ((0, 1), (0, 2))), (f2, ((0, 2),))):
        for r, c in cells:
            _tex(im, cq.GRID_INNER_ROIS[r][c])
    fh1, fh2 = f0.copy(), f1.copy()
    c01, c02, b0 = cq.GRID_CENTERS[0][1], cq.GRID_CENTERS[0][2], cq.BENCH_CENTERS[0]
    ctrl1, hm = _Ctrl([f0, fh1, f1, fh2, f2]), _hud("3/12", "3/6")

    def reco1(_rt: Any, p: Any, im: np.ndarray) -> RecognitionDetail:
        if getattr(p, "template", None):
            if im is fh1:
                return _tm([((b0[0] + 20, b0[1] - 25, 18, 16), 0.95), ((c01[0] + 20, c01[1] - 25, 18, 16), 0.88)])
            return _tm((c02[0] + 20, c02[1] - 25, 18, 16), 0.9) if im is fh2 else _MISS
        return _ocr(hm[tuple(p.roi)]) if tuple(p.roi) in hm else _MISS

    assert cq.CQPrepTurn().run(cast(Any, _Ctx(ctrl1, reco1)), _arg(tid=32)).success
    assert cq.CQState.board[0][0] is None and cq.CQState.board[0][1] is None and cq.CQState.board[0][2] is not None
    assert len(ctrl1.downs) == 2

    cq.CQState.reset_task(task_id=33)
    cq.CQState.board[0][0], cq.CQState.board[0][1] = U("特效魔精", 2), U("特效魔精", 2)
    fs, hm2 = _blank(), _hud("4/12", "2/2")
    _tex(fs, cq.GRID_INNER_ROIS[0][0])
    _tex(fs, cq.GRID_INNER_ROIS[0][1])
    ctx2 = _Ctx(_Ctrl([fs] * 4), lambda _rt, p, _im: _ocr(hm2[tuple(p.roi)]) if tuple(p.roi) in hm2 else _MISS)
    assert cq.CQPrepTurn().run(cast(Any, ctx2), _arg({"max_prep_actions": 4}, tid=33)).success
    assert cq.CQState.board[0][0] == U("特效魔精", 0) and cq.CQState.board[0][1] == U("特效魔精", 0)


def test_prep_turn_wave_reset_popcap_fallback_and_detail_popup() -> None:
    cq.CQState.reset_task(task_id=40)
    cq.CQState.last_wave, cq.CQState.prep_steps_this_wave, cq.CQState.bench[0] = 5, 25, cq.UnitPiece("门卫魔精", 1)
    f0, f_pop, f_after = _blank(), _blank(), _blank()
    _tex(f0, cq.GRID_INNER_ROIS[0][0])
    _tex(f0, cq.BENCH_INNER_ROIS[0])
    _tex(f_after, cq.GRID_INNER_ROIS[0][0])
    _tex(f_after, cq.GRID_INNER_ROIS[4][4])
    hm = _hud("6/12", "", "0", "9", "Lv.3", "10", "Lv.1", "10")
    ctrl = _Ctrl([f0, f_pop, f_after])

    def reco_p(_rt: Any, p: Any, im: np.ndarray) -> RecognitionDetail:
        r = tuple(p.roi)
        if r == (815, 188, 110, 42):
            return _ocr("加成详情") if im is f_pop else _MISS
        return _ocr(hm[r]) if r in hm else _MISS

    assert cq.CQPrepTurn().run(cast(Any, _Ctx(ctrl, reco_p)), _arg({"max_prep_actions": 1}, tid=40)).success
    assert cq.CQState.last_wave == 6 and cq.CQState.prep_steps_this_wave == 1 and (100, 500) in ctrl.clicks

    f_c0, f_c1 = _blank(), _blank()
    ctrl_c = _Ctrl([f_c0, f_c1])
    h0 = _hud("2/12", "4/4", "1", "8", "Lv.4", "10", "Lv.1", "1")
    h1 = _hud("2/12", "4/5", "0", "7", "Lv.4", "10", "Lv.2", "10")
    ctx_c = _Ctx(
        ctrl_c, lambda _rt, p, im: _ocr((h0 if im is f_c0 else h1)[tuple(p.roi)]) if tuple(p.roi) in h0 else _MISS
    )
    assert cq.CQPrepTurn().run(cast(Any, ctx_c), _arg({"max_prep_actions": 2}, tid=40)).success
    assert cq.CQState.last_wave == 2 and cq.CQState.last_hp == 7 and (443, 660) in ctrl_c.clicks


def test_zone_manager_record_and_pr1082_with_streak_tolerance() -> None:
    ctx_m = _Ctx(
        _Ctrl([_blank(), _blank()]), lambda _rt, p, _im: _ocr("远旅") if tuple(p.roi) == (95, 118, 260, 68) else _MISS
    )
    assert cq.CQSelectManager().run(cast(Any, ctx_m), _arg(tid=100)).success
    assert cq.CQState.active_manager == "远旅" and ctx_m.cleared == []
    ctrl_z = _Ctrl([_blank()])
    zones = [("近邻星系II", (250, 440, 140, 40)), ("遥远星域I", (650, 440, 140, 40))]

    def reco_z(_rt: Any, p: Any, _im: np.ndarray) -> RecognitionDetail:
        r = tuple(p.roi)
        if r == (40, 430, 1200, 100):
            return _ocr(zones)
        return _ocr("通关解锁", (650, 500, 120, 30)) if r == (40, 490, 1200, 65) else _MISS

    assert cq.CQSelectZone().run(cast(Any, _Ctx(ctrl_z, reco_z)), _arg(tid=100)).success
    assert ctrl_z.clicks == [(320, 360)]
    ctx_rec = _Ctx(_Ctrl([_blank()]))
    assert cq.CQRecordRun().run(cast(Any, ctx_rec), _arg(tid=100)).success and len(ctx_rec.cleared) == 14
    assert cq_reco.CQRunLimitReached().analyze(cast(Any, ctx_rec), _arg({"max_runs": 1}, tid=100)) is not None

    for txt, last, exp in [
        ("当前胜场记录为 5", None, 5),
        ("当前胜场记录为 101!", None, 101),
        ("当前胜场记录为 101！", None, 101),
        ("当前胜场记录为 1011", None, 101),
        ("当前胜场记录为 1011", 100, 101),
        ("当前胜场记录为 1011", 101, 101),
        ("当前胜场记录为 11", 10, 11),
        ("当前胜场记录为 11", 11, 11),
        ("当前胜场记录为 101", 101, 101),
        ("当前胜场记录为 101", 10, 10),
        ("当前胜场记录为 11", 1, 1),
        ("无数字", None, None),
    ]:
        assert cq_reco.parse_streak(txt, last) == exp

    ctx_ok = _Ctx(_Ctrl([_blank()], click_ok=True))
    assert cq.CCQCountBattle().run(cast(Any, ctx_ok), _arg(tid=10)).success and cq.CQState.battles == 1
    assert not cq.CCQCountBattle().run(cast(Any, _Ctx(_Ctrl([_blank()], click_ok=False))), _arg(tid=10)).success
    assert cq.CQState.battles == 1
    gate = cq_reco.CCQMaxGate()
    assert gate.analyze(cast(Any, ctx_ok), _arg({"max_battles": 0}, tid=10)) is None
    assert gate.analyze(cast(Any, ctx_ok), _arg({"max_battles": 1, "log_style": "win"}, tid=10)) is not None
    assert gate.analyze(cast(Any, ctx_ok), _arg({"max_battles": 1, "log_style": "fail"}, tid=10)) is not None

    f1, f2, f3 = _blank(), _blank(), _blank()
    seen, judge = list[int](), cq_reco.CCQStreakJudge()
    ctx_s = _Ctx(
        _Ctrl([f1, f2, f3]),
        lambda _rt, _p, im: (seen.append(id(im)), _ocr("当前胜场记录为 5!") if im is f3 else _MISS)[1],
    )
    assert judge.analyze(cast(Any, ctx_s), _arg({"target_streak": 6}, tid=20)) is None
    assert seen == [id(f1), id(f2), id(f3)] and cq.CQState.wins == 1 and cq.CQState.last_streak == 5
    ctx_dup = _Ctx(_Ctrl([f3]), lambda _rt, _p, _im: _ocr("当前胜场记录为 5"))
    assert judge.analyze(cast(Any, ctx_dup), _arg(tid=20)) is None and cq.CQState.wins == 1
    assert judge.analyze(cast(Any, ctx_dup), _arg({"target_streak": 5}, tid=20)) is not None
    res_un = judge.analyze(cast(Any, _Ctx(_Ctrl([_blank()] * 3))), _arg(tid=20))
    assert res_un is not None and res_un.detail == {"reason": "streak unreadable"}


def test_cosmic_express_flags_policy_action_and_guard() -> None:
    im = _blank()
    _fill(im, (645, 395, 20, 10), (30, 30, 220))
    _fill(im, (482, 386, 10, 10), (20, 95, 220))
    _fill(im, (735, 396, 10, 10), (50, 180, 210))
    assert cq.express_row_flags(im, 0, "攻击+10%") == (True, True, True)
    assert cq.express_row_flags(_blank(), 1, "冷却缩减+10%") == (True, False, False)

    r_p1 = [("攻击+10%", False, False, True), ("防御+10%", False, False, False), ("生命+10%", False, False, False)]
    assert cq.decide_express_step(r_p1, False, 100, ("攻击",), 1) == ("toggle", [0])
    assert cq.decide_express_step([("a", True, False, False)] * 3, False, 100, ("攻击",), 1) == ("next", [])
    r_p2 = [("攻击+20%", True, False, False), ("攻速+20%", True, False, False), ("防御+20%", True, False, False)]
    assert cq.decide_express_step(r_p2, False, 40, ("攻击", "攻速"), 2) == ("toggle", [0, 1])
    assert cq.decide_express_step(r_p2, False, 30, ("攻击", "攻速"), 2) == ("stop", [])

    ctrl_g = _Ctrl([_blank()])
    m_g = {(1100, 10, 155, 45): "100", (530, 88, 220, 48): "特效魔精", (460, 595, 360, 75): "派送20"}
    ctx_g = _Ctx(ctrl_g, lambda _rt, p, _im: _ocr(m_g.get(tuple(p.roi), "攻击+10%")))
    assert cq.CQUpgradeExpress().run(cast(Any, ctx_g), _arg(tid=77)).success and cq.EXPRESS_BTN_PT not in ctrl_g.clicks


def test_engineering_guardrails_ast() -> None:
    banned = (
        "ClickKey",
        "post_click_key",
        "CQInit",
        "strategy.json",
        "fmt: skip",
        ".box.x",
        ".box.y",
        ".box.w",
        ".box.h",
    )
    for rel in ("agent/custom/action/cosmic_conquest.py", "agent/custom/reco/cosmic_conquest.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert all(bad not in src for bad in banned)
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                        assert "controller" not in t.attr
            if isinstance(node, ast.While):
                assert "stopping" in ast.unparse(node.test)

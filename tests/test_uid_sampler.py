"""`utils.uid_sampler` 的采样规则与错误处理。"""

from __future__ import annotations

from typing import Any

import pytest

from agent.utils import uid_sampler


class _FakeJob:
    def wait(self) -> _FakeJob:
        return self

    def get(self) -> Any:
        return _FAKE_IMAGE


class _FakeController:
    def post_screencap(self) -> _FakeJob:
        return _FakeJob()


class _FakeTasker:
    controller = _FakeController()


class _FakeDetail:
    def __init__(self, text: str) -> None:
        from maa.define import OCRResult, Rect

        self.text = text
        self.hit = bool(text)
        self.box = Rect(10, 20, 30, 40) if text else None
        self.best_result = OCRResult(box=Rect(10, 20, 30, 40), text=text, score=0.99) if text else None
        self.all_results: list[object] = []
        self.filtered_results: list[object] = []


_FAKE_IMAGE = object()


class _Ctx:
    tasker = _FakeTasker()

    def __init__(self, texts: list[str], *, raises: type[BaseException] | None = None) -> None:
        self._texts = list(texts)
        self._raises = raises
        self.calls = 0

    def run_recognition_direct(self, *_a: object, **_k: object) -> _FakeDetail:
        self.calls += 1
        if self._raises is not None:
            raise self._raises("boom")
        return _FakeDetail(self._texts.pop(0) if self._texts else "")


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uid_sampler.time, "sleep", lambda _s: None)


def test_first_round_all_equal_returns_early() -> None:
    ctx = _Ctx(["ID:123456789"] * 3)
    assert uid_sampler.sample_uid(ctx) == "123456789"  # type: ignore[arg-type]
    assert ctx.calls == 3, "第一轮就一致，不该读第二轮"


@pytest.mark.parametrize(
    "second_round",
    [(3, 3, 3), (1, 1, 2), (1, 1, 1)],
    ids=["second-round-agrees", "four-to-two", "five-to-one"],
)
def test_conflicting_valid_uids_are_rejected(second_round: tuple[int, int, int]) -> None:
    ctx = _Ctx([f"ID:12345678{digit}" for digit in (1, 1, 2, *second_round)])
    assert uid_sampler.sample_uid(ctx) == ""  # type: ignore[arg-type]
    assert ctx.calls == 6


def test_all_empty_is_rejected() -> None:
    ctx = _Ctx(["", "", "", "", "", ""])
    assert uid_sampler.sample_uid(ctx) == ""  # type: ignore[arg-type]


def test_interface_error_is_not_swallowed() -> None:
    ctx = _Ctx([], raises=AttributeError)
    with pytest.raises(AttributeError):
        uid_sampler.sample_uid(ctx)  # type: ignore[arg-type]


def test_id_roi_includes_id_label() -> None:
    roi = uid_sampler._id_roi()
    assert roi == uid_sampler._ID_ROI
    # 用 RecordID 的数字区间作为基准，核对左侧标签与右侧数字。
    assert roi[0] < 54, "起点要在 ID: 左边"
    assert roi[0] + roi[2] > 54 + 92, "右边界要覆盖整个数字串"


def test_extract_digits_takes_after_id_label() -> None:
    assert uid_sampler.extract_digits("ID:118404470") == "118404470"
    assert uid_sampler.extract_digits("小径 ID:118404470") == "118404470"
    assert uid_sampler.extract_digits("ID：118404470") == "118404470"
    assert uid_sampler.extract_digits("id:118404470") == "118404470"


def test_extract_digits_rejects_player_name_digits() -> None:
    assert uid_sampler.extract_digits("Player123 ID:118404470") == "118404470"


def test_extract_digits_requires_id_label() -> None:
    assert uid_sampler.extract_digits("118404470") == ""
    assert uid_sampler.extract_digits("PlayerName 118404470") == ""


def test_extract_digits_ignores_fullwidth() -> None:
    assert uid_sampler.extract_digits("ID:１１８４０４４７０") == ""


def test_extract_digits_empty() -> None:
    assert uid_sampler.extract_digits("") == ""
    assert uid_sampler.extract_digits("LV.73") == ""


def test_read_once_rejects_level_and_stamina() -> None:
    # 等级和体力的数字拼接后恰好符合 UID 长度限制。
    ctx = _Ctx(["LV.73 46040/46300"] * 6)
    assert uid_sampler.sample_uid(ctx) == ""  # type: ignore[arg-type]


def test_read_once_accepts_id_prefixed_text() -> None:
    ctx = _Ctx(["柿柿柿柿柿子 ID:107354242"] * 3)
    assert uid_sampler.sample_uid(ctx) == "107354242"  # type: ignore[arg-type]


def test_uid_length_bounds() -> None:
    assert not uid_sampler._looks_like_uid("12345")
    assert uid_sampler._looks_like_uid("118404470")
    assert not uid_sampler._looks_like_uid("1234567890123")


def test_extract_digits_rejects_letters_inside_uid() -> None:
    assert uid_sampler.extract_digits("ID:1184O4470") == ""
    assert uid_sampler.extract_digits("ID:1184044O70") == ""
    assert uid_sampler.extract_digits("ID:1184-4470") == ""


def test_sample_rejects_malformed_readings() -> None:
    ctx = _Ctx(["ID:1184O4470"] * 6)
    assert uid_sampler.sample_uid(ctx) == ""  # type: ignore[arg-type]


class _BrokenController:
    def post_screencap(self, *args: object, **kwargs: object) -> object:
        raise TypeError("post_screencap() got an unexpected keyword argument")


class _BrokenTasker:
    controller = _BrokenController()


class _BrokenContext:
    tasker = _BrokenTasker()


def test_read_once_reraises_interface_type_error() -> None:
    import pytest

    with pytest.raises(TypeError):
        uid_sampler._read_once(_BrokenContext())  # type: ignore[arg-type]


class _MissingMethodController:
    pass


class _MissingMethodTasker:
    controller = _MissingMethodController()


class _MissingMethodContext:
    tasker = _MissingMethodTasker()


def test_read_once_reraises_missing_interface_attribute_error() -> None:
    import pytest

    with pytest.raises(AttributeError):
        uid_sampler._read_once(_MissingMethodContext())  # type: ignore[arg-type]


class _FlakyController:
    def post_screencap(self) -> object:
        raise RuntimeError("画面还没准备好")


class _FlakyTasker:
    controller = _FlakyController()


class _FlakyContext:
    tasker = _FlakyTasker()


def test_read_once_returns_empty_on_transient_capture_failure() -> None:
    assert uid_sampler._read_once(_FlakyContext()) == ""  # type: ignore[arg-type]

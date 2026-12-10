from unittest.mock import Mock

import pytest
from maa.custom_action import CustomAction
from maa.define import AndRecognitionResult, OCRResult, OrRecognitionResult, RecognitionDetail, Rect

from agent.custom.action.record_id import RecordID


def _home_match(name: str, uid: str) -> Mock:
    box = Rect(0, 0, 1, 1)
    username = Mock(
        spec=RecognitionDetail, reco_id=1, hit=bool(name), best_result=OCRResult(box, 1, name) if name else None
    )
    username.name = "HomeUserName"
    account = Mock(
        spec=RecognitionDetail, reco_id=2, hit=bool(uid), best_result=OCRResult(box, 1, uid) if uid else None
    )
    account.name = "HomeUserId"
    optional_id = Mock(spec=RecognitionDetail, reco_id=3, best_result=OrRecognitionResult([account]))
    optional_id.name = "OptionalId"
    match = Mock(spec=RecognitionDetail, reco_id=4, best_result=AndRecognitionResult([username, optional_id]))
    match.name = "HomeFlag"
    match.hit = True
    return match


@pytest.mark.parametrize(
    ("cached_name", "name", "uid", "retry", "expected_uid"),
    [
        ("司辰", "司辰", "", None, "987654321"),
        ("司辰", "司辰", "987654321", None, "987654321"),
        ("", "新账号", "", ("新账号", ""), ""),
        ("", "新账号", "", ("新账号", "123456789"), "123456789"),
        ("司辰", "新账号", "123456789", ("新账号", "123456789"), "123456789"),
        ("司辰", "", "123456789", ("", "123456780"), ""),
        ("司辰", "", "", ("", ""), ""),
        ("司辰", "", "", ("司辰", ""), "987654321"),  # 复读只补回同名用户名 → 复用缓存 UID
        ("司辰", "", "", ("新账号", ""), ""),  # 复读用户名与缓存不同 → 不复用，清空
    ],
)
def test_record_id_uses_home_match_and_account_cache(
    cached_name: str,
    name: str,
    uid: str,
    retry: tuple[str, str] | None,
    expected_uid: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    argv = Mock(spec=CustomAction.RunArg, reco_detail=_home_match(name, uid), custom_action_param="null")
    context = Mock()
    if retry:
        context.run_recognition.return_value = _home_match(*retry)
    monkeypatch.setattr(RecordID, "global_id", "987654321")
    monkeypatch.setattr(RecordID, "global_user_name", cached_name)

    assert RecordID().run(context, argv).success
    if retry:
        context.tasker.controller.post_screencap.assert_called_once_with()
        context.run_recognition.assert_called_once_with(
            "RecordId", context.tasker.controller.post_screencap.return_value.wait.return_value.get.return_value
        )
    else:
        context.tasker.controller.post_screencap.assert_not_called()
    assert RecordID.current_account_id() == expected_uid


def test_switch_clears_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(RecordID, "global_id", "987654321")
    monkeypatch.setattr(RecordID, "global_user_name", "司辰")
    assert RecordID().run(Mock(), Mock(custom_action_param='{"clear":true}')).success
    assert (RecordID.global_user_name, RecordID.current_account_id()) == ("", "")

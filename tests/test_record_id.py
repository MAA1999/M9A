from unittest.mock import Mock

import pytest
from maa.custom_action import CustomAction
from maa.define import AndRecognitionResult, OCRResult, OrRecognitionResult, RecognitionDetail, Rect

from agent.custom.action.record_id import RecordID


@pytest.mark.parametrize(
    ("cached_uid", "name", "uid", "expected_name", "expected_uid"),
    [
        ("987654321", "新账号", "123456789", "新账号", "123456789"),
        ("987654321", "司辰", "", "司辰", "987654321"),
        ("987654321", "", "", "司辰", "987654321"),
        ("987654321", "新账号", "", "新账号", ""),
        ("987654321", "", "123456789", "", "123456789"),
        ("", "司辰", "", "司辰", ""),
    ],
)
def test_record_id_uses_home_match_and_account_cache(
    cached_uid: str, name: str, uid: str, expected_name: str, expected_uid: str, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    argv = Mock(spec=CustomAction.RunArg, reco_detail=match, custom_action_param="null")
    context = Mock(spec_set=[])
    monkeypatch.setattr(RecordID, "global_id", cached_uid)
    monkeypatch.setattr(RecordID, "global_user_name", "司辰" if cached_uid else "")

    assert RecordID().run(context, argv).success
    assert RecordID.global_user_name == expected_name
    assert RecordID.current_account_id() == expected_uid

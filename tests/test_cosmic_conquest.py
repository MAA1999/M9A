"""CCQStreakJudge 胜场文本解析：OCR 把结尾「！」误读成 1 时也能解析回正确数字。

样本来自 2026-12-18 实跑（debug/maafw.log 的 OCR text）：
`当前胜场记录为1011` 真值是 101!，依次类推。
"""

import pytest

from agent.custom.reco.cosmic_conquest import _parse_streak


@pytest.mark.parametrize(
    ("text", "last_streak", "expected"),
    [
        ("当前胜场记录为1011", 100, 101),
        ("当前胜场记录为1211", 120, 121),
        ("当前胜场记录为1221", 121, 122),
        ("当前胜场记录为1311", 130, 131),
        ("当前胜场记录为100！", 99, 100),
        ("当前胜场记录为1000！", 999, 1000),
        ("当前胜场记录为11！", 10, 11),
        ("当前胜场记录为97！", None, 97),
        ("当前胜场记录为1011！", 1010, 1011),
    ],
)
def test_parse_streak_exclamation_misread(text: str, last_streak: int | None, expected: int) -> None:
    assert _parse_streak(text, last_streak) == expected


def test_parse_streak_no_match() -> None:
    assert _parse_streak("当前胜场记录为", None) is None
    assert _parse_streak("无关文本", None) is None

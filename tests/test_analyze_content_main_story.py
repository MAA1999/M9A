"""回归：主线版本（MainStory）在 en/jp/tw 公告里的作战窗口/类型解析。

背景：2026-12 的 4.0「應門者 / Pa gur yv y porthaur? / 門番は何者か？」是主线版本：
- tw 公告先出现「全新主線篇章…」，其后又出现「應門者」活動正篇，旧实现会把已识别的
  MainStory 覆盖成 SideStory；
- en/jp 公告开头是登录福利的版本时长（到 1/28），旧实现取这条作为作战结束，多算了
  商店/版本尾巴；主活动（Main Event / イベント本編）实际到 1/25 结束。
本文件用精简但结构一致的公告行覆盖这三处。
"""

from tools.activity_data.analyzeContent import _analyze_en_lines, _analyze_jp_lines, _analyze_tw_lines

# en：12/17 10:00 EST ～ 1/25 04:59:59 EST
EN_COMBAT_START = 1797519600000
EN_COMBAT_END = 1800871199000

# jp：12/17 10:00 JST ～ 1/25 04:59:59 JST
JP_COMBAT_START = 1797469200000
JP_COMBAT_END = 1800820799000

# tw：12/17 10:00 CST ～ 1/25 04:59:59 CST
TW_COMBAT_START = 1797472800000
TW_COMBAT_END = 1800824399000


def test_en_main_story_uses_main_event_window() -> None:
    lines = [
        "Log in to Get an Unowned 6-Star Character",
        "[Eligibility]: Complete the main story 1ST-01.",
        "[Duration]: After the version update on 2026-12-17 - 2027-01-28 04:59 (UTC-5)",
        "New Main Story Chapter",
        "Main Event",
        "[Duration]: After the version update on 2026-12-17 - 2027-01-25 04:59 (UTC-5)",
        "[Event Shop]: After the version update on 2026-12-17 - 2027-01-28 04:59 (UTC-5)",
    ]

    activity = _analyze_en_lines(lines)

    assert activity["combat"]["event_type"] == "MainStory"
    assert activity["combat"]["start_time"] == EN_COMBAT_START
    assert activity["combat"]["end_time"] == EN_COMBAT_END


def test_jp_main_story_uses_event_main_story_window() -> None:
    lines = [
        "ログインで未所持★6キャラをGET",
        "【イベント期間】2026年12月17日（木）アップデート後～2027年1月28日（木）4:59",
        "新メインストーリー追加",
        "イベント本編",
        "【イベント期間】2026年12月17日（木）アップデート後～2027年1月25日（月）4:59",
        "【イベント交換所開放期間】2026年12月17日（木）アップデート後～2027年1月28日（木）4:59",
    ]

    activity = _analyze_jp_lines(lines)

    assert activity["combat"]["event_type"] == "MainStory"
    assert activity["combat"]["start_time"] == JP_COMBAT_START
    assert activity["combat"]["end_time"] == JP_COMBAT_END


def test_tw_main_story_not_downgraded_by_event_main_story_section() -> None:
    lines = [
        "「全新主線篇章·第十四章·應門者」",
        "「應門者」活動正篇",
        "【活動時間】12/17 版本更新後 - 1/25 4:59",
        "【商店兌換時間】12/17 版本更新後 - 1/28 4:59",
    ]

    activity = _analyze_tw_lines(lines, 2026, 12)

    assert activity["combat"]["event_type"] == "MainStory"
    assert activity["combat"]["start_time"] == TW_COMBAT_START
    assert activity["combat"]["end_time"] == TW_COMBAT_END


def test_tw_side_story_still_classified_as_side_story() -> None:
    lines = [
        "「某活動」活動正篇",
        "【活動時間】12/17 版本更新後 - 1/25 4:59",
    ]

    activity = _analyze_tw_lines(lines, 2026, 12)

    assert activity["combat"]["event_type"] == "SideStory"

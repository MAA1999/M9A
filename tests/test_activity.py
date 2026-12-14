from types import SimpleNamespace
from typing import Any

from custom.action import activity as activity_action

# 注意：自定义动作/识别要用生产代码相同的模块名（custom.*）导入，
# 否则同一个文件会被加载两次，AgentServer 会因重复注册直接抛 RuntimeError
from custom.reco.activity import ActivityRe_releaseChapter

# 让"当前生效"与真实时钟无关（档期条目形状）
ALWAYS_OPEN = {"start_time": 0, "end_time": 9_999_999_999_999}


class _FakeContext:
    def __init__(self) -> None:
        self.pipeline_overrides: list[dict[str, Any]] = []
        self.next_overrides: list[tuple[str, list[str]]] = []

    def override_pipeline(self, pipeline_override: dict[str, Any]) -> None:
        self.pipeline_overrides.append(pipeline_override)

    def override_next(self, node_name: str, next_list: list[str]) -> None:
        self.next_overrides.append((node_name, next_list))


class _RecoContextWithoutCalls:
    def run_recognition(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("参数非法时不应执行识别")


def _argv(param: str, node_name: str = "JudgeDuringRe_release") -> Any:
    return SimpleNamespace(custom_action_param=param, node_name=node_name)


def test_active_section_returns_open_re_release() -> None:
    active = {"start_time": 1000, "end_time": 3000}
    schedule = {
        "old": {
            "combat": {"start_time": 0, "end_time": 1000},
            "re-release": active,
        },
        "current": {
            "combat": {"start_time": 2000, "end_time": 4000},
        },
    }

    result = activity_action._active_section(schedule, 2000, "re-release")

    assert result is not None
    key, entry = result
    assert key == "old"
    assert entry is active


def test_active_section_returns_none_outside_open_period() -> None:
    schedule = {
        "current": {
            "combat": {"start_time": 2000, "end_time": 4000},
            "re-release": {"start_time": 1000, "end_time": 1500},
        }
    }

    assert activity_action._active_section(schedule, 2000, "re-release") is None


def test_section_content_tolerates_missing_content() -> None:
    """回归：档期条目没有内容层（或内容缺 name/alias）时不能抛 KeyError。"""
    schedule = {"3.9": {"version_name": "重燃！流金之海", "re-release": dict(ALWAYS_OPEN)}}
    versions: dict[str, Any] = {}

    active = activity_action._active_section(schedule, 1_700_000_000_000, "re-release")

    assert active is not None
    key, entry = active
    content = activity_action._section_content(versions, key, entry, "re-release")
    assert content == {}
    assert activity_action._re_release_alias(content) is None


def test_section_content_resolves_variant_ref() -> None:
    """档期条目的 content 指向变体键时取变体内容（追进度期内容错位的落点）。"""
    entry = {**ALWAYS_OPEN, "content": "3.0@os"}
    versions = {
        "3.0": {"activity": {"re-release": {"name": "77号往事", "alias": "77号"}}},
        "3.0@os": {"activity": {"re-release": {"name": "圣火纪行：东区黎明", "alias": "圣火"}}},
    }

    content = activity_action._section_content(versions, "3.0", entry, "re-release")

    assert content == versions["3.0@os"]["activity"]["re-release"]


def test_active_section_skips_entry_without_time_fields() -> None:
    schedule = {"broken": {"combat": {"event_type": "MainStory"}}}

    assert activity_action._active_section(schedule, 1_700_000_000_000, "combat") is None
    assert activity_action._active_section(schedule, 1_700_000_000_000, "anecdote") is None


def test_active_section_finds_open_window_despite_expired_newer_section() -> None:
    """回归：倒序扫描不提前退出——较晚版本的过期板块不能遮蔽较早版本仍在开放的窗口。"""
    schedule = {
        "old": {"re-release": {"start_time": 1000, "end_time": 9000}},
        "new": {"re-release": {"start_time": 2000, "end_time": 3000}},
    }

    result = activity_action._active_section(schedule, 5000, "re-release")

    assert result is not None
    key, _ = result
    assert key == "old"


def test_during_act_skips_when_combat_content_missing(monkeypatch: Any) -> None:
    """档期开窗但内容缺失（如自动更新只落了时间窗）时按不可用跳过，不带空内容进默认链路。"""
    schedule = {"1.0": {"combat": dict(ALWAYS_OPEN)}}
    monkeypatch.setattr(activity_action, "_load_schedule", lambda resource: schedule)
    monkeypatch.setattr(activity_action, "_load_versions", lambda: {})
    context = _FakeContext()

    result = activity_action.DuringAct().run(context, _argv('{"resource": "cn"}', "JudgeDuringAct"))

    assert result.success is True
    assert activity_action.DuringAct.is_main_story is False
    assert context.next_overrides == [("JudgeDuringAct", [])]
    assert context.pipeline_overrides == []


def test_during_act_skips_when_no_active_combat(monkeypatch: Any) -> None:
    schedule = {"1.0": {"combat": {"start_time": 0, "end_time": 1000}}}
    monkeypatch.setattr(activity_action, "_load_schedule", lambda resource: schedule)
    monkeypatch.setattr(activity_action, "_load_versions", lambda: {})
    context = _FakeContext()

    result = activity_action.DuringAct().run(context, _argv('{"resource": "cn"}', "JudgeDuringAct"))

    assert result.success is True
    assert context.next_overrides == [("JudgeDuringAct", [])]


def test_during_re_release_skips_when_alias_missing(monkeypatch: Any) -> None:
    """回归：复刻内容缺 name/alias 时应明确跳过并提示，而不是拿空别名继续点卡片。"""
    schedule = {
        "3.9": {
            "version_name": "重燃！流金之海",
            "re-release": dict(ALWAYS_OPEN),
        }
    }
    monkeypatch.setattr(activity_action, "_load_schedule", lambda resource: schedule)
    monkeypatch.setattr(activity_action, "_load_versions", lambda: {})
    context = _FakeContext()

    result = activity_action.DuringRe_release().run(context, _argv('{"resource": "cn"}'))

    assert result.success is True
    assert context.pipeline_overrides == []
    assert context.next_overrides == [("JudgeDuringRe_release", ["ActivityRe_releaseChapterError"])]


def test_during_re_release_applies_alias_and_override(monkeypatch: Any) -> None:
    data_override = {"JudgeDuringRe_release": {"next": ["ActivityRe_releaseChapter"]}}
    schedule = {
        "3.9": {
            "version_name": "重燃！流金之海",
            "re-release": dict(ALWAYS_OPEN),
        }
    }
    versions = {
        "3.9": {
            "activity": {
                "re-release": {
                    "name": "迁流的盛宴",
                    "alias": "迁流的盛宴",
                    "override": data_override,
                }
            }
        }
    }
    monkeypatch.setattr(activity_action, "_load_schedule", lambda resource: schedule)
    monkeypatch.setattr(activity_action, "_load_versions", lambda: versions)
    context = _FakeContext()

    result = activity_action.DuringRe_release().run(context, _argv('{"resource": "cn"}'))

    assert result.success is True
    assert context.next_overrides == []
    assert {
        "ActivityMainChapter": {"enabled": True},
        "ActivityRe_releaseChapter": {"custom_recognition_param": {"Re_release_name": "迁流的盛宴"}},
    } in context.pipeline_overrides
    assert data_override in context.pipeline_overrides


def test_during_re_release_resolves_content_variant(monkeypatch: Any) -> None:
    """外服档期引用变体键（3.0 复刻内容与 CN 错位）时按变体内容匹配。"""
    schedule = {
        "3.0": {
            "version_name": "行为艺术",
            "re-release": {**ALWAYS_OPEN, "content": "3.0@os"},
        }
    }
    versions = {
        "3.0": {"activity": {"re-release": {"name": "77号往事", "alias": "77号"}}},
        "3.0@os": {"activity": {"re-release": {"name": "圣火纪行：东区黎明", "alias": "圣火"}}},
    }
    monkeypatch.setattr(activity_action, "_load_schedule", lambda resource: schedule)
    monkeypatch.setattr(activity_action, "_load_versions", lambda: versions)
    context = _FakeContext()

    result = activity_action.DuringRe_release().run(context, _argv('{"resource": "en"}'))

    assert result.success is True
    assert {
        "ActivityMainChapter": {"enabled": True},
        "ActivityRe_releaseChapter": {"custom_recognition_param": {"Re_release_name": "圣火"}},
    } in context.pipeline_overrides


def test_re_release_alias_accepts_candidate_list() -> None:
    """多语言候选数组（中文优先）：有效则原样返回，全空视为缺失。"""
    assert activity_action._re_release_alias({"alias": ["迁流的盛宴", "A Flowing Feast"]}) == [
        "迁流的盛宴",
        "A Flowing Feast",
    ]
    assert activity_action._re_release_alias({"alias": ["  "], "name": "圣火纪行：东区黎明"}) == "圣火纪行：东区黎明"
    assert activity_action._re_release_alias({"alias": ["", "   "], "name": [""]}) is None


def test_during_re_release_passes_candidate_list(monkeypatch: Any) -> None:
    """i18n 五语展开后的形态：alias 为候选数组时注入 Re_release_name 保持数组。"""
    schedule = {"3.9": {"version_name": "重燃！流金之海", "re-release": dict(ALWAYS_OPEN)}}
    versions = {
        "3.9": {
            "activity": {
                "re-release": {
                    "name": "迁流的盛宴",
                    "alias": ["迁流的盛宴", "A Flowing Feast"],
                }
            }
        }
    }
    monkeypatch.setattr(activity_action, "_load_schedule", lambda resource: schedule)
    monkeypatch.setattr(activity_action, "_load_versions", lambda: versions)
    context = _FakeContext()

    result = activity_action.DuringRe_release().run(context, _argv('{"resource": "en"}'))

    assert result.success is True
    assert {
        "ActivityMainChapter": {"enabled": True},
        "ActivityRe_releaseChapter": {
            "custom_recognition_param": {"Re_release_name": ["迁流的盛宴", "A Flowing Feast"]}
        },
    } in context.pipeline_overrides


def test_activity_re_release_recognition_rejects_empty_name() -> None:
    """回归：空别名会让 `candidate in text` 恒真，必须直接判失败。"""
    recognition = ActivityRe_releaseChapter()

    result = recognition.analyze(
        _RecoContextWithoutCalls(),
        SimpleNamespace(custom_recognition_param='{"Re_release_name": ""}', node_name="ActivityRe_releaseChapter"),
    )

    assert result.box is None


def test_activity_re_release_recognition_rejects_empty_candidate_list() -> None:
    """全空候选数组同样拒绝匹配，不能退化为匹配任意文本。"""
    recognition = ActivityRe_releaseChapter()

    result = recognition.analyze(
        _RecoContextWithoutCalls(),
        SimpleNamespace(
            custom_recognition_param='{"Re_release_name": ["", "   "]}',
            node_name="ActivityRe_releaseChapter",
        ),
    )

    assert result.box is None


def test_activity_re_release_recognition_matches_candidate_list(monkeypatch: Any) -> None:
    """多语言候选数组：任一候选命中即返回该卡片框。"""
    from custom.reco import activity as activity_reco

    fake_results = [SimpleNamespace(text="A Flowing Feast", box=[10, 20, 30, 40])]
    monkeypatch.setattr(activity_reco, "ocr_results", lambda detail: fake_results)

    class _ListContext:
        def run_recognition(self, *args: Any, **kwargs: Any) -> Any:
            return object()

    recognition = ActivityRe_releaseChapter()

    result = recognition.analyze(
        _ListContext(),
        SimpleNamespace(
            custom_recognition_param='{"Re_release_name": ["迁流的盛宴", "A Flowing Feast"]}',
            node_name="ActivityRe_releaseChapter",
            image=object(),
        ),
    )

    assert result.box == [10, 20, 30, 40]


def test_activity_re_release_recognition_matches_regex_candidate(monkeypatch: Any) -> None:
    """候选按正则 search 匹配（引擎 expected 同语义）：词边界 + 大小写不敏感的
    英文候选命中 OCR 大小写噪声文本，裸字面字符串做不到。"""
    from custom.reco import activity as activity_reco

    fake_results = [SimpleNamespace(text="a flowing FEAST", box=[10, 20, 30, 40])]
    monkeypatch.setattr(activity_reco, "ocr_results", lambda detail: fake_results)

    class _ListContext:
        def run_recognition(self, *args: Any, **kwargs: Any) -> Any:
            return object()

    recognition = ActivityRe_releaseChapter()

    result = recognition.analyze(
        _ListContext(),
        SimpleNamespace(
            custom_recognition_param='{"Re_release_name": ["迁流的盛宴", "(?i)\\\\bFlowing\\\\b"]}',
            node_name="ActivityRe_releaseChapter",
            image=object(),
        ),
    )

    assert result.box == [10, 20, 30, 40]


def test_activity_re_release_recognition_falls_back_on_invalid_regex(monkeypatch: Any) -> None:
    """数据层没有 PipelineParser 的正则预检：坏正则候选按字面回退，不能抛异常
    （回调内异常不会让节点失败）。"""
    from custom.reco import activity as activity_reco

    fake_results = [SimpleNamespace(text="迁流的盛宴(限时)", box=[10, 20, 30, 40])]
    monkeypatch.setattr(activity_reco, "ocr_results", lambda detail: fake_results)

    class _ListContext:
        def run_recognition(self, *args: Any, **kwargs: Any) -> Any:
            return object()

    recognition = ActivityRe_releaseChapter()

    result = recognition.analyze(
        _ListContext(),
        SimpleNamespace(
            custom_recognition_param='{"Re_release_name": ["迁流的盛宴("]}',
            node_name="ActivityRe_releaseChapter",
            image=object(),
        ),
    )

    assert result.box == [10, 20, 30, 40]

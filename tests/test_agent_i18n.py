import ast
import json
from pathlib import Path
from string import Formatter
from unittest.mock import Mock

import pytest
from utils import i18n
from utils.maafocus import focus

from agent.custom.action import combat

ROOT = Path(__file__).resolve().parents[1]

# settlement_drops.py 通过 utils.i18n.t 取这些提示，但不在 agent/ 的 focus() 调用点里。
DROP_MESSAGE_KEYS = {
    "drop.empty_report",
    "drop.no_drops",
    "drop.none_recognized",
    "drop.rarity.blue",
    "drop.rarity.gold",
    "drop.rarity.green",
    "drop.rarity.other",
    "drop.rarity.purple",
    "drop.rarity.yellow",
    "drop.stats",
    "drop.summary",
}


def test_agent_translations_match_focus_calls() -> None:
    """CI 校验语言、消息键、具名占位符及其调用方，避免回退掩盖漏译。"""
    used: dict[str, set[str]] = {}
    for path in (ROOT / "agent").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != "focus":
                continue
            assert len(node.args) == 2 and all(arg.arg for arg in node.keywords), (path, node.lineno)
            key = node.args[1]
            assert isinstance(key, ast.Constant) and isinstance(key.value, str), (path, node.lineno)
            fields = {arg.arg for arg in node.keywords if arg.arg}
            assert used.setdefault(key.value, fields) == fields, (path, node.lineno)
    assert used
    expected_fields = {**used, **{key: set() for key in DROP_MESSAGE_KEYS}}
    languages = json.loads((ROOT / "interface.json").read_text(encoding="utf-8"))["languages"]
    assert set(languages) == set(i18n.LANGUAGES)
    for code, path in languages.items():
        messages = json.loads((ROOT / f"locales/agent/{code}.json").read_text(encoding="utf-8"))
        assert messages.keys() == expected_fields.keys(), code
        for key, template in messages.items():
            assert template.strip(), (code, key)
            fields = {field for _, field, _, _ in Formatter().parse(template) if field is not None}
            assert fields == expected_fields[key], (code, key)
        interface = json.loads((ROOT / path).read_text(encoding="utf-8"))
        catalog = json.loads((ROOT / "data/combat/balanced_farming.json").read_text(encoding="utf-8"))
        for item_id in catalog:
            assert interface[f"Option.BalancedFarming.Material.{item_id}"], (code, item_id)


def test_agent_language_and_interface_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n.pienv, "client_language", lambda: " EN-US ")
    label = i18n.t("Option.BalancedFarming.Material.205")
    assert label == "Dust (LP-06)"
    assert i18n.t("depot.progress", item=label, current=4, needed=9) == "Restocking Dust (LP-06). Collected 4 of 9."
    assert i18n.t("drop.summary") == "Material drop summary:"
    monkeypatch.setattr(i18n.pienv, "client_language", lambda: "../../untrusted")
    assert i18n.t("combat.progress", count=3) == "累计已刷 3 次"


def test_agent_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(i18n, "get_runtime_paths", lambda: Mock(resolve=lambda _: tmp_path))
    monkeypatch.setattr(i18n.pienv, "client_language", lambda: "en_us")
    directory = tmp_path / "agent"
    directory.mkdir()
    (directory / "zh_cn.json").write_text('{"missing":"缺译","bad":"完成 {n} 次"}', encoding="utf-8")
    (directory / "en_us.json").write_text('{"bad":"Done {other}"}', encoding="utf-8")
    assert i18n.t("missing") == "缺译"
    assert i18n.t("bad", n=5) == "完成 5 次"
    assert i18n.t("unknown") == "unknown"


def test_focus_is_an_isolated_action(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n.pienv, "client_language", lambda: "en_us")
    context = Mock()
    focus(context, "depot.unmet", item="<item>")
    call = context.run_action.call_args
    node = call.kwargs["pipeline_override"][call.args[0]]
    assert node["action"] == "DoNothing" and "next" not in node
    assert node["pre_delay"] == node["post_delay"] == 0
    assert node["focus"]["Node.Action.Starting"] == {
        "content": "Restocking stopped before reaching the target for &lt;item&gt;.",
        "display": ["log"],
    }
    context.run_action.side_effect = RuntimeError("client disconnected")
    focus(context, "combat.finished", count=2)
    assert context.run_action.call_count == 2


@pytest.mark.parametrize("aborted", [False, True])
def test_combat_focus_uses_confirmed_runs(monkeypatch: pytest.MonkeyPatch, aborted: bool) -> None:
    monkeypatch.setattr(i18n.pienv, "client_language", lambda: "en_us")
    monkeypatch.setattr(combat.DropRecognitionState, "print_total_summary", lambda context=None: None)
    monkeypatch.setattr(combat.DropRecognitionState, "reset_total", lambda: None)
    state = Mock(target_count=10, already_count=2, current_times=3)
    monkeypatch.setattr(combat, "_TargetCountState", state)
    context = Mock()
    assert combat.TargetCountProgress().run(context, Mock()).success
    context.override_next.assert_called_once_with("TargetCountProgress", ["TargetCountDetermine"])
    action = combat.TargetCountAbort() if aborted else combat.TargetCountFinish()
    assert action.run(context, Mock()).success == (not aborted)
    context.run_task.assert_called_once_with("HomeButton")
    messages = [
        call.kwargs["pipeline_override"][call.args[0]]["focus"]["Node.Action.Starting"]["content"]
        for call in context.run_action.call_args_list
    ]
    assert messages == [
        "Runs completed so far: 5",
        "Could not read the available replay count. Farming stopped after 5 runs."
        if aborted
        else "Farming finished. Runs completed: 5",
    ]

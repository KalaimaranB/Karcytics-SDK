"""Protocol 2: groups, kinds, what an action sends, and the user's policy."""

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from karcytics_sdk.plugin.agent import AgentActions, AgentEndpoint, AgentImage, AgentResult
from karcytics_sdk.plugin.agent_confirm import AgentConfirmBar, ask_in_window
from karcytics_sdk.plugin.agent_policy import (
    CHANGE,
    EVENTS,
    EXPORT,
    NAMES,
    OFF,
    ON_REQUEST,
    PICTURES,
    SUMMARIES,
    VIEW,
    AgentPolicy,
    SampleAliases,
)


def _takes(argument: str) -> dict[str, object]:
    return {"type": "object", "properties": {argument: {"type": "string"}}}


def _flow_like() -> tuple[AgentActions, list[str]]:
    calls: list[str] = []
    actions = AgentActions(guide="Plot first, then gate.")
    actions.group("gating", "Gating", "Draw and remove gates.")
    actions.group("distributions", "Distributions", "Numbers behind a plot.", default=ON_REQUEST)
    actions.group("export", "Export", "Files.", default=OFF)

    @actions.action(sends=[NAMES, SUMMARIES])
    def list_samples(ctx):
        """List the samples."""
        return [ctx.sample_name(n) for n in ("Tube A.fcs", "Tube B.fcs")]

    @actions.action(kind=VIEW, sends=[NAMES], input_schema=_takes("sample"))
    def show_plot(sample):
        """Show a plot."""
        calls.append(f"show {sample}")

    @actions.action(group="gating", kind=CHANGE, sends=[NAMES, SUMMARIES], input_schema=_takes("sample"))
    def add_gate(ctx, sample):
        """Add a gate."""
        calls.append(f"gate {ctx.real_sample(sample)}")
        return "added"

    @actions.action(
        group="gating",
        kind=CHANGE,
        sends=[NAMES],
        input_schema=_takes("population"),
        confirm=lambda population: f"Delete {population} and 3 below it?",
    )
    def delete_population(population):
        """Delete a population."""
        calls.append(f"delete {population}")

    @actions.action(group="distributions", sends=[EVENTS])
    def get_events():
        """Per-cell values."""
        return [[1, 2]]

    @actions.action(group="export", kind=EXPORT)
    def export_statistics():
        """Write a CSV."""
        calls.append("export")

    @actions.action(sends=[SUMMARIES, PICTURES])
    def plot():
        """A plot and its summary."""
        return AgentResult([AgentImage(b"png"), "12% gated"])

    return actions, calls


def _names(listed):
    return [a["name"] for a in listed]


def test_descriptors_carry_group_kind_and_sends():
    actions, _ = _flow_like()
    by_name = {a["name"]: a for a in actions.describe()}

    assert by_name["add_gate"]["group"] == "gating"
    assert by_name["add_gate"]["kind"] == "change"
    assert by_name["add_gate"]["mutates"] is True
    assert by_name["show_plot"]["mutates"] is False
    assert by_name["delete_population"]["confirm"] is True
    assert by_name["plot"]["sends"] == ["summaries", "pictures"]


def test_the_guide_is_a_core_action():
    actions, _ = _flow_like()
    assert actions.run("guide")["content"][0]["text"] == "Plot first, then gate."


def test_groups_are_listed_with_their_defaults():
    actions, _ = _flow_like()
    groups = {g["id"]: g["default"] for g in actions.describe_groups()}
    assert groups == {"core": "direct", "gating": "direct", "distributions": "on_request", "export": "off"}


def test_an_old_hub_with_no_policy_gets_full_access_but_no_event_values():
    actions, _ = _flow_like()
    listed = _names(actions.describe(AgentPolicy.from_wire(None)))

    assert "add_gate" in listed
    assert "get_events" not in listed
    assert "export_statistics" not in listed  # off by default, and saving files is not allowed


def test_read_only_offers_looking_and_view_actions():
    actions, calls = _flow_like()
    policy = AgentPolicy(access="read")

    assert "show_plot" in _names(actions.describe(policy))
    assert "add_gate" not in _names(actions.describe(policy))
    refused = actions.run("add_gate", {"sample": "S1"}, policy=policy)
    assert refused["isError"] is True
    assert "reading only" in refused["content"][0]["text"]
    assert calls == []


def test_a_group_switched_off_is_refused_and_one_switched_on_is_offered():
    actions, _ = _flow_like()
    policy = AgentPolicy(groups={"gating": OFF, "export": "direct"}, may_save_files=True)

    listed = _names(actions.describe(policy))
    assert "add_gate" not in listed
    assert "export_statistics" in listed
    assert (
        "switched off the 'gating' tools"
        in actions.run("add_gate", {"sample": "x"}, policy=policy)["content"][0]["text"]
    )


def test_event_values_only_when_allowed():
    actions, _ = _flow_like()
    assert actions.run("get_events", policy=AgentPolicy())["isError"] is True
    allowed = AgentPolicy(events=True)
    assert actions.run("get_events", policy=allowed)["isError"] is False


def test_pictures_off_strips_images_but_keeps_the_rest():
    actions, _ = _flow_like()
    result = actions.run("plot", policy=AgentPolicy(pictures=False))

    assert [item["type"] for item in result["content"]] == ["text", "text"]
    assert result["content"][0]["text"] == "12% gated"
    assert "Pictures were left out" in result["content"][1]["text"]


def test_hidden_sample_names_are_aliased_both_ways():
    actions, calls = _flow_like()
    hidden = AgentPolicy(hide_sample_names=True)

    listed = actions.run("list_samples", policy=hidden)["content"][0]["text"]
    assert "Tube A" not in listed and '"S1"' in listed and '"S2"' in listed
    actions.run("add_gate", {"sample": "S2"}, policy=hidden)
    assert calls == ["gate Tube B.fcs"]


def test_aliases_keep_their_numbers_and_redact_free_text():
    aliases = SampleAliases()
    aliases.hidden = True
    assert [aliases.name_for(n) for n in ("b.fcs", "a.fcs", "b.fcs")] == ["S1", "S2", "S1"]
    assert aliases.redact("a.fcs has 5% more than b.fcs") == "S2 has 5% more than S1"
    aliases.hidden = False
    assert aliases.name_for("b.fcs") == "b.fcs"


def test_a_destructive_action_asks_first_by_default():
    actions, calls = _flow_like()
    asked: list[str] = []

    denied = actions.run("delete_population", {"population": "CD4+"}, confirmer=lambda q: asked.append(q) or False)
    assert asked == ["Delete CD4+ and 3 below it?"]
    assert denied["isError"] is True and calls == []

    actions.run("delete_population", {"population": "CD4+"}, confirmer=lambda q: True)
    assert calls == ["delete CD4+"]


def test_no_one_to_ask_means_no():
    actions, calls = _flow_like()
    assert actions.run("delete_population", {"population": "CD4+"})["isError"] is True
    assert calls == []


def test_asking_for_every_change_or_never():
    actions, calls = _flow_like()
    asked: list[str] = []
    every = AgentPolicy(ask_before="changes")
    actions.run("add_gate", {"sample": "x"}, policy=every, confirmer=lambda q: asked.append(q) or True)
    assert asked == ["The assistant wants to run add_gate(sample='x')."]

    never = AgentPolicy(ask_before="never")
    actions.run("delete_population", {"population": "P"}, policy=never)
    assert calls == ["gate x", "delete P"]


def test_the_policy_from_the_wire_ignores_junk():
    policy = AgentPolicy.from_wire(
        {"access": "root", "groups": {"gating": "maybe", "export": "off"}, "max_events": -1, "unknown": 1}
    )
    assert policy.access == "full"
    assert dict(policy.groups) == {"export": "off"}
    assert policy.max_events == 2000
    assert AgentPolicy.from_wire(policy.to_wire()) == policy


def test_keywords_can_be_limited():
    policy = AgentPolicy(keywords=("$CYT",))
    assert policy.filter_keywords({"$CYT": "Aurora", "PATIENT": "J. Doe"}) == {"$CYT": "Aurora"}


def test_the_endpoint_applies_the_hubs_policy():
    actions, calls = _flow_like()
    endpoint = AgentEndpoint(actions)

    listed = endpoint.handle_list({"policy": {"access": "read"}})
    assert "add_gate" not in _names(listed["actions"])
    assert {g["id"] for g in listed["groups"]} >= {"core", "gating"}
    result = endpoint.handle_run({"name": "add_gate", "arguments": {"sample": "x"}, "policy": {"access": "read"}})
    assert result["isError"] is True and calls == []


def test_undeclared_group_or_unknown_data_is_refused_at_declaration():
    actions = AgentActions()
    with pytest.raises(ValueError, match="declare group"):
        actions.add("x", lambda: None, description="X.", group="nope")
    with pytest.raises(ValueError, match="sends"):
        actions.add("y", lambda: None, description="Y.", sends=["secrets"])


def test_the_bar_answers_allow_deny_and_timeout(qtbot):
    window = QWidget()
    window.resize(900, 600)
    qtbot.addWidget(window)

    def click(button_name: str) -> None:
        bar = window.findChild(AgentConfirmBar)
        assert bar is not None and "Delete CD4+?" in bar.question.text()
        getattr(bar, button_name).click()

    asked = AgentConfirmBar(window, "Delete <b>CD4+</b>?", 5)
    assert asked.question.textFormat() == Qt.TextFormat.PlainText  # names are shown, not rendered
    asked.setParent(None)

    QTimer.singleShot(50, lambda: click("allow_button"))
    assert ask_in_window(window, "Delete CD4+?") is True
    QTimer.singleShot(50, lambda: click("deny_button"))
    assert ask_in_window(window, "Delete CD4+?") is False
    assert ask_in_window(window, "Delete CD4+?", timeout_s=1) is False


def test_from_qimage_still_encodes_for_pictures():
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    assert AgentImage.from_qimage(image).data.startswith(b"\x89PNG")


def test_the_hub_can_ask_for_every_action_unfiltered():
    actions, _ = _flow_like()
    listed = AgentEndpoint(actions).handle_list({"all": True, "policy": {"access": "read"}})
    assert {"add_gate", "get_events", "export_statistics"} <= set(_names(listed["actions"]))

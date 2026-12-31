"""The assistant action registry: declaring, describing, validating and running actions."""

from __future__ import annotations

import base64
import json

import pytest

from karcytics_sdk.plugin.agent import (
    PROTOCOL_VERSION,
    AgentActionError,
    AgentActions,
    AgentEndpoint,
    AgentImage,
    AgentResult,
    RequestDispatcherLike,
    validate_arguments,
)
from karcytics_sdk.plugin.agent_policy import ASK_CHANGES, CHANGE, AgentPolicy

GATE_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "points": {
            "type": "array",
            "minItems": 3,
            "items": {"type": "array", "items": {"type": "number"}},
        },
        "kind": {"enum": ["polygon", "threshold"]},
    },
    "required": ["name", "points"],
    "additionalProperties": False,
}


def _text(result):
    return result["content"][0]["text"]


def test_decorator_uses_the_function_name_and_docstring():
    actions = AgentActions()

    @actions.action()
    def list_samples():
        """List the samples.

        One per loaded file.
        """
        return []

    (descriptor,) = actions.describe()
    assert descriptor == {
        "name": "list_samples",
        "description": "List the samples.\n\nOne per loaded file.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "group": "core",
        "kind": "read",
        "sends": [],
        "mutates": False,
    }


def test_title_and_mutates_are_described():
    actions = AgentActions()
    actions.add("add_gate", lambda **_: None, description="Add a gate.", title="Add gate", mutates=True)

    (descriptor,) = actions.describe()
    assert descriptor["title"] == "Add gate"
    assert descriptor["mutates"] is True
    assert descriptor["kind"] == "change"


@pytest.mark.parametrize("name", ["", "Add", "1x", "has-dash", "x" * 41, "spa ce"])
def test_bad_names_are_refused(name):
    with pytest.raises(ValueError):
        AgentActions().add(name, lambda: None, description="d")


def test_a_description_is_required():
    with pytest.raises(ValueError, match="description"):
        AgentActions().add("x", lambda: None, description="  ")


def test_a_name_is_declared_once():
    actions = AgentActions()
    actions.add("x", lambda: None, description="d")
    with pytest.raises(ValueError, match="already"):
        actions.add("x", lambda: None, description="d")


def test_the_schema_must_describe_an_object():
    with pytest.raises(ValueError, match="object"):
        AgentActions().add("x", lambda: None, description="d", input_schema={"type": "string"})


def test_run_passes_arguments_as_keywords_and_wraps_text():
    actions = AgentActions()
    actions.add("greet", lambda name: f"hi {name}", description="d", input_schema=GATE_SCHEMA | {"required": []})

    assert actions.run("greet", {"name": "CD4"}) == {
        "content": [{"type": "text", "text": "hi CD4"}],
        "isError": False,
    }


def test_structured_values_become_json_text():
    np = pytest.importorskip("numpy")
    actions = AgentActions()
    actions.add("stats", lambda: {"count": np.int64(5), "means": np.array([1.5, 2.0])}, description="d")

    assert _text(actions.run("stats")) == '{"count":5,"means":[1.5,2.0]}'


def test_none_reads_as_done():
    actions = AgentActions()
    actions.add("noop", lambda: None, description="d")
    assert _text(actions.run("noop")) == "Done."


def test_images_and_multi_part_results():
    actions = AgentActions()
    actions.add("plot", lambda: AgentResult([AgentImage(b"\x89PNG..."), "FSC vs SSC"]), description="d")

    result = actions.run("plot")
    assert result["isError"] is False
    image, caption = result["content"]
    assert image == {"type": "image", "data": base64.b64encode(b"\x89PNG...").decode(), "mimeType": "image/png"}
    assert caption == {"type": "text", "text": "FSC vs SSC"}


def test_an_unknown_action_lists_the_known_ones():
    actions = AgentActions()
    actions.add("a", lambda: None, description="d")
    result = actions.run("b")
    assert result["isError"] is True
    assert "Available: a" in _text(result)


def test_invalid_arguments_are_reported_without_calling_the_handler():
    called = []
    actions = AgentActions()
    actions.add("add_gate", lambda **kw: called.append(kw), description="d", input_schema=GATE_SCHEMA)

    result = actions.run("add_gate", {"points": [[1, 2]], "colour": "red"})

    assert result["isError"] is True
    message = _text(result)
    assert "arguments.name is required" in message
    assert "arguments.points needs at least 3 items" in message
    assert "arguments.colour is not a known argument" in message
    assert called == []


def test_an_action_error_reads_as_its_message():
    def fail():
        raise AgentActionError("No sample is selected.")

    actions = AgentActions()
    actions.add("fail", fail, description="d")
    assert actions.run("fail") == {"content": [{"type": "text", "text": "No sample is selected."}], "isError": True}


def test_an_unexpected_exception_becomes_an_error_result():
    actions = AgentActions()
    actions.add("boom", lambda: 1 / 0, description="d")
    result = actions.run("boom")
    assert result["isError"] is True
    assert "ZeroDivisionError" in _text(result)


def test_a_result_that_cannot_be_sent_is_an_error(monkeypatch):
    monkeypatch.setattr("karcytics_sdk.plugin.agent_results.MAX_RESULT_BYTES", 10)
    actions = AgentActions()
    actions.add("big", lambda: AgentImage(b"x" * 100), description="d")
    result = actions.run("big")
    assert result["isError"] is True
    assert "limit" in _text(result)


def _taking(**properties):
    actions = AgentActions()
    schema = {"type": "object", "properties": properties}
    actions.add("add_gate", lambda **kw: str(sorted(kw)), description="d", input_schema=schema)
    return actions


def test_an_undeclared_argument_is_refused_with_the_closest_known_one():
    actions = _taking(parent={"type": "string"}, name={"type": "string"})

    result = actions.run("add_gate", {"parrent": "Cells"})

    assert result["isError"] is True
    assert "arguments.parrent is not a known argument (did you mean 'parent'?)" in _text(result)
    assert "Known arguments: parent, name" in _text(result)


def test_an_undeclared_argument_like_nothing_known_still_lists_what_is():
    message = _text(_taking(parent={"type": "string"}).run("add_gate", {"zzz": 1}))
    assert "did you mean" not in message
    assert "Known arguments: parent" in message


def test_a_schema_may_allow_more_arguments_itself():
    actions = AgentActions()
    schema = {"type": "object", "properties": {}, "additionalProperties": True}
    actions.add("free", lambda **kw: str(sorted(kw)), description="d", input_schema=schema)
    assert _text(actions.run("free", {"anything": 1})) == "['anything']"
    assert schema == {"type": "object", "properties": {}, "additionalProperties": True}


def test_a_wrong_choice_lists_the_allowed_ones():
    message = _text(_taking(side={"enum": ["above", "below"]}).run("add_gate", {"side": "left"}))
    assert "arguments.side must be one of ['above', 'below']" in message


@pytest.mark.parametrize("as_text", [False, True])
def test_json_that_is_too_long_is_refused_not_cut(monkeypatch, as_text):
    monkeypatch.setattr("karcytics_sdk.plugin.agent_results.MAX_TEXT_CHARS", 50)
    rows = list(range(100))
    actions = AgentActions()
    actions.add("events", lambda: json.dumps(rows) if as_text else rows, description="d")

    result = actions.run("events")

    assert result["isError"] is True
    size = len(json.dumps(rows) if as_text else json.dumps(rows, separators=(",", ":")))
    assert f"{size} characters" in _text(result) and "limit of 50" in _text(result)
    assert "fewer events, channels, bins or samples" in _text(result)
    assert "carried out" not in _text(result)


def test_a_change_whose_result_is_too_long_says_the_change_was_made(monkeypatch):
    monkeypatch.setattr("karcytics_sdk.plugin.agent_results.MAX_TEXT_CHARS", 50)
    actions = AgentActions()
    actions.add("copy_gates", lambda: list(range(100)), description="d", mutates=True)
    assert "The action itself was carried out." in _text(actions.run("copy_gates"))


def test_plain_text_that_is_too_long_is_cut_with_a_note(monkeypatch):
    monkeypatch.setattr("karcytics_sdk.plugin.agent_results.MAX_TEXT_CHARS", 50)
    actions = AgentActions()
    actions.add("prose", lambda: "[note] " + "word " * 40, description="d")
    result = actions.run("prose")
    assert result["isError"] is False
    assert "cut at 50 characters" in _text(result)


@pytest.mark.parametrize(
    ("value", "schema", "expected"),
    [
        (3, {"type": "integer"}, []),
        (True, {"type": "integer"}, ["arguments must be integer, got bool"]),
        (2.5, {"type": ["integer", "null"]}, ["arguments must be integer or null, got float"]),
        (None, {"type": ["integer", "null"]}, []),
        (5, {"type": "number", "minimum": 0, "maximum": 4}, ["arguments must be at most 4"]),
        ("", {"type": "string", "minLength": 1}, ["arguments must have at least 1 characters"]),
        ("c", {"enum": ["a", "b"]}, ["arguments must be one of ['a', 'b']"]),
        ([1, "x"], {"type": "array", "items": {"type": "number"}}, ["arguments[1] must be number, got str"]),
        (
            {"a": 1},
            {"type": "object", "properties": {"a": {"type": "string"}}},
            ["arguments.a must be string, got int"],
        ),
    ],
)
def test_validation(value, schema, expected):
    assert validate_arguments(value, schema) == expected


class _Dispatcher:
    def __init__(self):
        self.handlers = {}

    def register(self, method, handler):
        self.handlers[method] = handler


def test_endpoint_without_actions_reports_none_and_is_ready():
    endpoint = AgentEndpoint(None)
    dispatcher = _Dispatcher()
    endpoint.register(dispatcher)

    assert dispatcher.handlers["agent_actions"]({}) == {
        "protocol": PROTOCOL_VERSION,
        "ready": True,
        "actions": [],
        "groups": [],
    }
    assert dispatcher.handlers["agent_run"]({"name": "x"})["isError"] is True


def test_endpoint_with_a_factory_waits_for_the_panel():
    seen = []

    def build(panel):
        seen.append(panel)
        actions = AgentActions()
        actions.add("hello", lambda: f"from {panel}", description="d")
        return actions

    endpoint = AgentEndpoint(build)
    assert endpoint.handle_list({})["ready"] is False
    assert "still opening" in _text(endpoint.handle_run({"name": "hello"}))

    endpoint.attach("panel-1")

    assert seen == ["panel-1"]
    assert [a["name"] for a in endpoint.handle_list({})["actions"]] == ["hello"]
    assert _text(endpoint.handle_run({"name": "hello", "arguments": {}})) == "from panel-1"


def test_a_failing_factory_leaves_the_module_with_no_actions():
    def build(_panel):
        raise RuntimeError("bad")

    endpoint = AgentEndpoint(build)
    endpoint.attach(object())
    assert endpoint.handle_list({}) == {"protocol": PROTOCOL_VERSION, "ready": True, "actions": [], "groups": []}


def test_run_requests_are_checked():
    actions = AgentActions()
    actions.add("a", lambda: None, description="d")
    endpoint = AgentEndpoint(actions)
    assert "needs an action name" in _text(endpoint.handle_run({}))
    assert "must be an object" in _text(endpoint.handle_run({"name": "a", "arguments": [1]}))


def test_dispatcher_protocol_is_satisfied_by_the_real_dispatcher():
    from karcytics_sdk.plugin.ui_daemon_runtime import RequestDispatcher

    dispatcher: RequestDispatcherLike = RequestDispatcher()
    AgentEndpoint(None).register(dispatcher)
    assert dispatcher.dispatch({"method": "agent_actions", "kwargs": {}})["ready"] is True


def test_image_from_widget(qapp):
    from PySide6.QtWidgets import QLabel

    label = QLabel("plot")
    label.resize(400, 100)
    image = AgentImage.from_widget(label, max_side=200)

    assert image.data.startswith(b"\x89PNG")
    from PySide6.QtGui import QImage

    decoded = QImage.fromData(image.data)
    assert max(decoded.width(), decoded.height()) == 200


def test_a_module_can_watch_its_assistant_work():
    """The window must be able to show what the assistant is doing, including the wait."""
    from karcytics_sdk.plugin.agent import ASKING, DONE, FAILED, RUNNING, AgentEvent

    actions = AgentActions()
    actions.add(
        "look",
        lambda: "fine",
        description="Look at it.",
        title="Looking",
        input_schema={"type": "object", "properties": {}},
    )
    actions.add(
        "cut",
        lambda: "cut",
        description="Cut it.",
        title="Cutting",
        kind=CHANGE,
        confirm=True,
        input_schema={"type": "object", "properties": {}},
    )
    seen: list[AgentEvent] = []
    actions.watching(seen.append)

    actions.run("look")
    assert [e.phase for e in seen] == [RUNNING, DONE]
    assert seen[0].title == "Looking" and not seen[0].changes
    assert seen[-1].seconds >= 0.0

    seen.clear()
    policy = AgentPolicy(ask_before=ASK_CHANGES)
    actions.run("cut", policy=policy, confirmer=lambda _q: False)
    assert [e.phase for e in seen] == [RUNNING, ASKING, RUNNING, FAILED]
    assert seen[1].note and seen[1].changes  # the question is there to show

    seen.clear()
    actions.run("no such action")
    assert [e.phase for e in seen] == [RUNNING, FAILED]


def test_a_watcher_that_breaks_does_not_break_the_call():
    actions = AgentActions()
    actions.add(
        "look",
        lambda: "fine",
        description="Look at it.",
        input_schema={"type": "object", "properties": {}},
    )

    def broken(_event):
        raise RuntimeError("no indicator")

    actions.watching(broken)
    assert actions.run("look")["content"][0]["text"] == "fine"

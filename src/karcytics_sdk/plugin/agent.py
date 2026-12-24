"""Actions a module offers to an AI assistant (Claude and others) through the Hub.

A module declares what an assistant may do in it: read its samples, render a
plot, add a gate. Each action is a name, a description written for the
assistant, a JSON Schema for its inputs, and a function. The Hub collects the
actions of every open module and offers them to the assistant (over MCP, and
later the in-app chat), so a module never deals with MCP or any AI service
itself. See the Hub's docs/internal/32_Agent_Bridge.md.

    from karcytics_sdk.plugin.agent import AgentActions, AgentActionError, AgentImage

    def build_agent_actions(panel):
        actions = AgentActions()

        @actions.action(input_schema={"type": "object", "properties": {}})
        def list_samples():
            \"\"\"List the samples loaded in this analysis.\"\"\"
            return [{"name": s.name, "events": s.count} for s in panel.samples()]

        @actions.action(
            mutates=True,
            input_schema={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        )
        def rename_sample(name):
            \"\"\"Rename the selected sample.\"\"\"
            if not panel.selected_sample():
                raise AgentActionError("No sample is selected.")
            panel.rename_selected(name)  # the same call the UI makes, so undo works
            return f"Renamed to {name}."

        return actions

    run_ui_daemon(build_panel, agent_actions=build_agent_actions, ...)

Rules a module's actions follow:

* Handlers run on the module's GUI thread (requests arrive through
  `_RequestBridge`), so they may read and change widgets directly. Keep them
  quick; a long computation blocks the window like any other GUI-thread work.
* An action that changes the analysis sets ``mutates=True`` and goes through
  the module's normal functions, the ones its buttons call, so the change is
  in undo history and shows on screen. The Hub hides mutating actions when
  the user only allows reading.
* Raise `AgentActionError` for a problem the assistant should read and act
  on ("no sample is selected"). Any other exception is reported as a failure.

Wire protocol (requests from the Hub over the stdio control pipe):

* ``agent_actions`` -> ``{"protocol": 1, "ready": bool, "actions": [descriptor, ...]}``
* ``agent_run`` ``{"name": str, "arguments": dict}`` ->
  ``{"content": [item, ...], "isError": bool}``, items being
  ``{"type": "text", "text": ...}`` or
  ``{"type": "image", "data": <base64>, "mimeType": "image/png"}``.

A module on an SDK without this file answers both with
``{"error": "Unknown method ..."}``, which the Hub reads as "no actions".
"""

from __future__ import annotations

import base64
import inspect
import json
import logging
import re
import textwrap
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
LIST_METHOD = "agent_actions"
RUN_METHOD = "agent_run"

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
# What one result may carry across the pipe. A plot image at the size an
# assistant reads without shrinking it is a few hundred KB as PNG; this cap
# only stops a runaway result from stalling the control pipe.
MAX_RESULT_BYTES = 12 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
_EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}


class AgentActionError(Exception):
    """A problem the assistant should read and act on, reported as an error result."""


@dataclass(frozen=True)
class AgentImage:
    """An image in an action's result. Build one with `from_qimage` or `from_widget`."""

    data: bytes
    mime_type: str = "image/png"

    @classmethod
    def from_qimage(cls, image: Any, max_side: int | None = None) -> AgentImage:
        """Encode a `QImage` as PNG, scaled down so its long side is at most `max_side`."""
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt

        if max_side and max(image.width(), image.height()) > max_side:
            image = image.scaled(
                max_side,
                max_side,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        array = QByteArray()
        buffer = QBuffer(array)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        buffer.close()
        return cls(bytes(array.data()))

    @classmethod
    def from_widget(cls, widget: Any, max_side: int | None = None) -> AgentImage:
        """Capture a widget exactly as it is drawn on screen."""
        return cls.from_qimage(widget.grab().toImage(), max_side=max_side)


@dataclass
class AgentResult:
    """A result with several parts, for example a plot image and a summary of it."""

    parts: list[Any] = field(default_factory=list)


@dataclass(frozen=True)
class AgentAction:
    """One declared action. Build these through `AgentActions.add` or `.action`."""

    name: str
    description: str
    handler: Callable[..., Any]
    input_schema: dict[str, Any] = field(default_factory=lambda: dict(_EMPTY_SCHEMA))
    title: str | None = None
    mutates: bool = False

    def descriptor(self) -> dict[str, Any]:
        """The action as the Hub sees it, without the handler."""
        out: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "mutates": self.mutates,
        }
        if self.title:
            out["title"] = self.title
        return out


class AgentActions:
    """The actions one module offers to an assistant."""

    def __init__(self) -> None:
        self._actions: dict[str, AgentAction] = {}

    def __len__(self) -> int:
        return len(self._actions)

    def __contains__(self, name: object) -> bool:
        return name in self._actions

    def names(self) -> list[str]:
        return list(self._actions)

    def add(  # noqa: PLR0913  (the extras are keyword-only)
        self,
        name: str,
        handler: Callable[..., Any],
        *,
        description: str,
        input_schema: dict[str, Any] | None = None,
        title: str | None = None,
        mutates: bool = False,
    ) -> AgentAction:
        """Declare an action. Its handler is called with the arguments as keywords."""
        if not _NAME_RE.match(name):
            raise ValueError(f"Action name {name!r} must be lowercase letters, digits and _ (max 40, letter first).")
        if name in self._actions:
            raise ValueError(f"Action {name!r} is already declared.")
        description = textwrap.dedent(description or "").strip()
        if not description:
            raise ValueError(f"Action {name!r} needs a description; it is what the assistant reads.")
        schema = dict(input_schema) if input_schema is not None else dict(_EMPTY_SCHEMA)
        if schema.get("type") != "object":
            raise ValueError(f"Action {name!r}: input_schema must be a JSON Schema with type 'object'.")
        schema.setdefault("properties", {})
        action = AgentAction(name, description, handler, schema, title, mutates)
        self._actions[name] = action
        return action

    def action(
        self,
        name: str | None = None,
        *,
        description: str | None = None,
        input_schema: dict[str, Any] | None = None,
        title: str | None = None,
        mutates: bool = False,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator form of `add`. The name defaults to the function's, the description to its docstring."""

        def decorate(func: Callable[..., Any]) -> Callable[..., Any]:
            self.add(
                name or func.__name__,
                func,
                description=description or inspect.getdoc(func) or "",
                input_schema=input_schema,
                title=title,
                mutates=mutates,
            )
            return func

        return decorate

    def describe(self) -> list[dict[str, Any]]:
        """Every action's descriptor, in declaration order."""
        return [action.descriptor() for action in self._actions.values()]

    def run(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Validate the arguments, call the handler and return the wire result. Never raises."""
        action = self._actions.get(name)
        if action is None:
            return error_result(f"This module has no action {name!r}. Available: {', '.join(self._actions) or 'none'}.")
        arguments = arguments if arguments is not None else {}
        problems = validate_arguments(arguments, action.input_schema)
        if problems:
            return error_result(f"Invalid arguments for {name}: " + "; ".join(problems))
        try:
            value = action.handler(**arguments)
        except AgentActionError as exc:
            return error_result(str(exc))
        except Exception as exc:  # noqa: BLE001  # a broken action must not take the module down
            logger.exception("Assistant action failed.", extra={"log_event": "agent_action_failed", "action": name})
            return error_result(f"{name} failed: {type(exc).__name__}: {exc}")
        try:
            return to_wire_result(value)
        except (TypeError, ValueError) as exc:
            logger.exception("Assistant action returned an unusable result.", extra={"action": name})
            return error_result(f"{name} returned a result that can't be sent: {exc}")


def error_result(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _content_item(value: Any) -> dict[str, Any]:
    if isinstance(value, AgentImage):
        return {"type": "image", "data": base64.b64encode(value.data).decode("ascii"), "mimeType": value.mime_type}
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, indent=2, default=_json_default, ensure_ascii=False)
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + f"\n… (cut at {MAX_TEXT_CHARS} characters)"
    return {"type": "text", "text": text}


def _json_default(value: Any) -> Any:
    # numpy scalars and arrays, paths, sets: whatever an analysis naturally hands back.
    if hasattr(value, "tolist"):
        return value.tolist()
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    return str(value)


def to_wire_result(value: Any) -> dict[str, Any]:
    """Turn what a handler returned into the wire result."""
    parts: Iterable[Any]
    if isinstance(value, AgentResult):
        parts = value.parts
    elif value is None:
        parts = ["Done."]
    else:
        parts = [value]
    content = [_content_item(part) for part in parts]
    size = sum(len(item.get("data", "")) + len(item.get("text", "")) for item in content)
    if size > MAX_RESULT_BYTES:
        raise ValueError(f"result is {size // 1024} KB, over the {MAX_RESULT_BYTES // (1024 * 1024)} MB limit")
    return {"content": content, "isError": False}


_TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _check_number(value: Any, schema: dict[str, Any], path: str) -> list[str]:
    problems = []
    if "minimum" in schema and value < schema["minimum"]:
        problems.append(f"{path} must be at least {schema['minimum']}")
    if "maximum" in schema and value > schema["maximum"]:
        problems.append(f"{path} must be at most {schema['maximum']}")
    return problems


def _check_string(value: str, schema: dict[str, Any], path: str) -> list[str]:
    problems = []
    if "minLength" in schema and len(value) < schema["minLength"]:
        problems.append(f"{path} must have at least {schema['minLength']} characters")
    if "maxLength" in schema and len(value) > schema["maxLength"]:
        problems.append(f"{path} must have at most {schema['maxLength']} characters")
    return problems


def _check_array(value: list[Any], schema: dict[str, Any], path: str) -> list[str]:
    problems = []
    if "minItems" in schema and len(value) < schema["minItems"]:
        problems.append(f"{path} needs at least {schema['minItems']} items")
    if "maxItems" in schema and len(value) > schema["maxItems"]:
        problems.append(f"{path} allows at most {schema['maxItems']} items")
    if isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            problems.extend(validate_arguments(item, schema["items"], f"{path}[{i}]"))
    return problems


def _check_object(value: dict[str, Any], schema: dict[str, Any], path: str) -> list[str]:
    properties = schema.get("properties", {})
    problems = [f"{path}.{key} is required" for key in schema.get("required", []) if key not in value]
    for key, item in value.items():
        if key in properties:
            problems.extend(validate_arguments(item, properties[key], f"{path}.{key}"))
        elif schema.get("additionalProperties") is False:
            problems.append(f"{path}.{key} is not a known argument")
    return problems


def validate_arguments(value: Any, schema: dict[str, Any], path: str = "arguments") -> list[str]:
    """Check `value` against the JSON Schema subset actions use.

    Covers type (one or a list), properties, required, additionalProperties
    false, enum, minimum/maximum, minLength/maxLength, items, minItems/maxItems.
    Anything else in a schema is passed to the assistant but not enforced
    here; the handler checks it.
    """
    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_TYPE_CHECKS.get(t, lambda _v: True)(value) for t in types):
            return [f"{path} must be {' or '.join(types)}, got {type(value).__name__}"]
    problems: list[str] = []
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path} must be one of {schema['enum']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        problems.extend(_check_number(value, schema, path))
    elif isinstance(value, str):
        problems.extend(_check_string(value, schema, path))
    elif isinstance(value, list):
        problems.extend(_check_array(value, schema, path))
    elif isinstance(value, dict):
        problems.extend(_check_object(value, schema, path))
    return problems


class RequestDispatcherLike(Protocol):
    """What `AgentEndpoint.register` needs: `ui_daemon_runtime.RequestDispatcher`."""

    def register(self, method: str, handler: Callable[[dict[str, Any]], Any]) -> None: ...


ActionsSource = AgentActions | Callable[[Any], "AgentActions | None"] | None


class AgentEndpoint:
    """The module-side half of the protocol: answers `agent_actions` and `agent_run`.

    `ui_daemon_runtime.run()` creates one and registers both methods before
    the panel exists, then calls `attach(panel)` once it does. Until then
    (and for a module that declares no actions) the module reports itself
    as having none.
    """

    def __init__(self, source: ActionsSource = None) -> None:
        self._source = source
        self._actions: AgentActions | None = source if isinstance(source, AgentActions) else None
        self._ready = isinstance(source, AgentActions) or source is None

    def attach(self, panel: Any) -> None:
        """Build the actions from the panel, if they come from a factory."""
        if callable(self._source) and not isinstance(self._source, AgentActions):
            try:
                built = self._source(panel)
            except Exception:  # noqa: BLE001  # the window must come up without its assistant actions
                logger.exception("Building the assistant actions failed.", extra={"log_event": "agent_actions_failed"})
                built = None
            self._actions = built if isinstance(built, AgentActions) else None
        self._ready = True

    def handle_list(self, _kwargs: dict[str, Any]) -> dict[str, Any]:
        actions = self._actions.describe() if self._actions is not None else []
        return {"protocol": PROTOCOL_VERSION, "ready": self._ready, "actions": actions}

    def handle_run(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        if not self._ready:
            return error_result("The module is still opening. Try again in a few seconds.")
        if self._actions is None:
            return error_result("This module offers no assistant actions.")
        name = kwargs.get("name")
        arguments = kwargs.get("arguments")
        if not isinstance(name, str):
            return error_result("agent_run needs an action name.")
        if arguments is not None and not isinstance(arguments, dict):
            return error_result("Action arguments must be an object.")
        return self._actions.run(name, arguments)

    def register(self, dispatcher: RequestDispatcherLike) -> None:
        dispatcher.register(LIST_METHOD, self.handle_list)
        dispatcher.register(RUN_METHOD, self.handle_run)


__all__ = [
    "LIST_METHOD",
    "PROTOCOL_VERSION",
    "RUN_METHOD",
    "AgentAction",
    "AgentActionError",
    "AgentActions",
    "AgentEndpoint",
    "AgentImage",
    "AgentResult",
    "RequestDispatcherLike",
    "error_result",
    "to_wire_result",
    "validate_arguments",
]

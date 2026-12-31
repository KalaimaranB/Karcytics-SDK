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

Since protocol 2 every action also says which **group** it belongs to (the
module declares its groups, each `direct`, `on_request` or `off` by default),
its **kind** (`read`, `view`, `change`, `compute`, `export`) and what data it
**sends** (`names`, `summaries`, `pictures`, `events`). The Hub sends the
user's `AgentPolicy` with every request; the SDK refuses what it forbids
before the handler runs, and asks the user in the window first when the
policy says so. A handler whose first parameter is `ctx` receives an
`AgentContext`: the policy, the sample-name aliases, and `confirm()`.

    actions = AgentActions(guide="When to use which tools: ...")
    actions.group("gating", "Gating", "Draw, edit and remove gates.")

    @actions.action(group="gating", kind=CHANGE, sends=[NAMES, SUMMARIES], confirm=True, input_schema=...)
    def delete_population(ctx, population):
        \"\"\"Delete a population and everything gated inside it.\"\"\"
        ...

Rules a module's actions follow:

* Handlers run on the module's GUI thread (requests arrive through
  `_RequestBridge`), so they may read and change widgets directly. Keep them
  quick: long work is a ``kind="compute"`` action that starts a job (agent_jobs.py).
* An action that changes the analysis sets ``mutates=True`` and goes through
  the module's normal functions, the ones its buttons call, so the change is
  in undo history and shows on screen. The Hub hides mutating actions when
  the user only allows reading.
* Set `actions.sample_names` to a function giving every sample's real name. When
  the user hides sample names, whatever goes back to the assistant is then
  cleaned of them here, whichever way an action comes to mention one. Only
  pictures are the handler's own job.
* An argument the schema doesn't declare is refused, unless the schema sets
  ``additionalProperties`` itself.
* Raise `AgentActionError` for a problem the assistant should read and act
  on ("no sample is selected"). Any other exception is reported as a failure.

Wire protocol (requests from the Hub over the stdio control pipe):

* ``agent_actions`` ``{"policy": {...}}`` -> ``{"protocol": 2, "ready": bool,
  "actions": [descriptor, ...], "groups": [group, ...]}``. Descriptors carry
  ``group``, ``kind``, ``sends`` and, for protocol 1 readers, ``mutates``.
  Actions the policy refuses are left out.
* ``agent_run`` ``{"name": str, "arguments": dict, "policy": {...}}`` ->
  ``{"content": [item, ...], "isError": bool}``, items being
  ``{"type": "text", "text": ...}`` or
  ``{"type": "image", "data": <base64>, "mimeType": "image/png"}``.

A module on an SDK without this file answers both with
``{"error": "Unknown method ..."}``, which the Hub reads as "no actions".
"""

from __future__ import annotations

import inspect
import logging
import re
import textwrap
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .agent_jobs import GET_JOB, AgentJobs, declare_job_actions
from .agent_policy import (
    CHANGE,
    COMPUTE,
    DATA_KINDS,
    DIRECT,
    GROUP_MODES,
    KINDS,
    LOOKING_KINDS,
    READ,
    AgentPolicy,
    SampleAliases,
)
from .agent_results import (
    AgentImage,
    AgentResult,
    ResultTooLargeError,
    error_result,
    redacted,
    to_wire_result,
    without_pictures,
)
from .agent_schema import validate_arguments

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 2
CORE_GROUP = "core"
GUIDE_ACTION = "guide"
LIST_METHOD = "agent_actions"
RUN_METHOD = "agent_run"

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}


class AgentActionError(Exception):
    """A problem the assistant should read and act on, reported as an error result."""


@dataclass(frozen=True)
class AgentGroup:
    """A set of related actions the user can offer directly, on request, or not at all."""

    id: str
    title: str
    description: str
    default: str = DIRECT

    def descriptor(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "description": self.description, "default": self.default}


Confirmer = Callable[[str], bool]


def _refuse_all(_question: str) -> bool:
    return False


@dataclass
class AgentContext:
    """What a handler gets as `ctx`: the user's policy for this call, aliases, and asking."""

    action: str
    policy: AgentPolicy
    aliases: SampleAliases
    confirmer: Confirmer = _refuse_all
    jobs: AgentJobs = field(default_factory=AgentJobs)  # for compute actions; see agent_jobs.py

    def confirm(self, question: str) -> bool:
        """Ask the user in the module's window. False if they deny, time out, or no one can be asked."""
        return bool(self.confirmer(question))

    def sample_name(self, real: str) -> str:
        """The sample's name as the assistant may see it (an alias when names are hidden)."""
        return self.aliases.name_for(real)

    def real_sample(self, given: str) -> str:
        """The real sample name for an alias (or real name) the assistant passed."""
        return self.aliases.real_for(given)


#: What an assistant's call is doing, for a module that shows it (`AgentActions.watching`).
ASKING = "asking"  # waiting for the user to allow it
RUNNING = "running"
DONE = "done"
FAILED = "failed"


@dataclass(frozen=True)
class AgentEvent:
    """One moment in an assistant's call, for a module that shows what is happening.

    A module cannot see this for itself: the wait for permission and a call refused before the
    handler runs both happen here, not in the handler. Transparency is part of the contract —
    a user must be able to watch an assistant work — so the hook belongs with the protocol.
    """

    action: str  # the action's name, as the assistant called it
    title: str  # what to show a person: the action's title, else its name
    kind: str
    phase: str  # ASKING, RUNNING, DONE or FAILED
    changes: bool  # whether this action can change the analysis
    seconds: float = 0.0  # how long it took, on DONE and FAILED
    note: str = ""  # the question while asking; the reason when it failed


@dataclass(frozen=True)
class AgentAction:
    """One declared action. Build these through `AgentActions.add` or `.action`."""

    name: str
    description: str
    handler: Callable[..., Any]
    input_schema: dict[str, Any] = field(default_factory=lambda: dict(_EMPTY_SCHEMA))
    title: str | None = None
    group: str = CORE_GROUP
    kind: str = READ
    sends: tuple[str, ...] = ()
    confirm: bool | Callable[..., str] = False  # ask before running when the policy says so

    @property
    def mutates(self) -> bool:
        return self.kind not in LOOKING_KINDS

    def descriptor(self) -> dict[str, Any]:
        """The action as the Hub sees it, without the handler."""
        out: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "group": self.group,
            "kind": self.kind,
            "sends": list(self.sends),
            "mutates": self.mutates,
        }
        if self.title:
            out["title"] = self.title
        if self.confirm:
            out["confirm"] = True
        return out


def _takes_context(func: Callable[..., Any]) -> bool:
    try:
        params = list(inspect.signature(func).parameters)
    except (TypeError, ValueError):
        return False
    return bool(params) and params[0] == "ctx"


def _call(func: Callable[..., Any], ctx: AgentContext, arguments: dict[str, Any]) -> Any:
    return func(ctx, **arguments) if _takes_context(func) else func(**arguments)


class AgentActions:
    """The actions one module offers to an assistant."""

    def __init__(self, guide: str | None = None) -> None:
        """`guide` is a short text on when to use which tools; it becomes a `guide` action."""
        self._actions: dict[str, AgentAction] = {}
        self._groups: dict[str, AgentGroup] = {}
        self._watcher: Callable[[AgentEvent], None] | None = None
        self.aliases = SampleAliases()
        self.jobs = AgentJobs()
        # Every sample's real name, asked for before each call when the user hides them.
        self.sample_names: Callable[[], Iterable[str]] | None = None
        self.group(CORE_GROUP, "Core", "Look at the analysis: samples, channels, populations and plots.")
        if guide:
            text = textwrap.dedent(guide).strip()
            self.add(
                GUIDE_ACTION,
                lambda: text,
                description="How this module's tools fit together. Read it before a task with several steps.",
            )

    def watching(self, watcher: Callable[[AgentEvent], None] | None) -> None:
        """Call `watcher` as each call starts, waits, and finishes, so a window can show it.

        It runs on the thread the call runs on. Whatever it raises is logged and dropped: a
        module that cannot draw its own indicator must still answer the assistant.
        """
        self._watcher = watcher

    def _tell(
        self,
        action: AgentAction | None,
        name: str,
        phase: str,
        seconds: float = 0.0,
        note: str = "",
    ) -> None:
        watcher = self._watcher
        if watcher is None:
            return
        title = (action.title or name) if action is not None else name
        kind = action.kind if action is not None else READ
        changes = bool(action is not None and action.mutates)
        try:
            watcher(AgentEvent(name, title, kind, phase, changes, seconds, note))
        except Exception:
            logger.exception("Showing the assistant's activity failed.", extra={"log_event": "agent_watch_failed"})

    def group(self, group_id: str, title: str, description: str, default: str = DIRECT) -> AgentGroup:
        """Declare (or redeclare) a group of actions and how it is offered by default."""
        if not _NAME_RE.match(group_id):
            raise ValueError(f"Group id {group_id!r} must be lowercase letters, digits and _.")
        if default not in GROUP_MODES:
            raise ValueError(f"Group {group_id!r}: default must be one of {GROUP_MODES}.")
        declared = AgentGroup(group_id, title, textwrap.dedent(description).strip(), default)
        self._groups[group_id] = declared
        return declared

    def groups(self) -> list[AgentGroup]:
        return list(self._groups.values())

    def get(self, name: str) -> AgentAction | None:
        return self._actions.get(name)

    def __len__(self) -> int:
        return len(self._actions)

    def __contains__(self, name: object) -> bool:
        return name in self._actions

    def names(self) -> list[str]:
        return list(self._actions)

    def add(  # noqa: PLR0913 - the extras are keyword-only
        self,
        name: str,
        handler: Callable[..., Any],
        *,
        description: str,
        input_schema: dict[str, Any] | None = None,
        title: str | None = None,
        mutates: bool = False,
        group: str = CORE_GROUP,
        kind: str | None = None,
        sends: Iterable[str] = (),
        confirm: bool | Callable[..., str] = False,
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
        schema.setdefault("additionalProperties", False)
        kind = kind or (CHANGE if mutates else READ)
        if kind not in KINDS:
            raise ValueError(f"Action {name!r}: kind must be one of {KINDS}.")
        if group not in self._groups:
            raise ValueError(f"Action {name!r}: declare group {group!r} with .group() first.")
        sends = tuple(sends)
        unknown = [s for s in sends if s not in DATA_KINDS]
        if unknown:
            raise ValueError(f"Action {name!r}: sends {unknown} are not among {DATA_KINDS}.")
        action = AgentAction(name, description, handler, schema, title, group, kind, sends, confirm)
        self._actions[name] = action
        if kind == COMPUTE and GET_JOB not in self._actions:
            declare_job_actions(self, AgentResult)
        return action

    def action(  # noqa: PLR0913 - mirrors add(); all keyword-only
        self,
        name: str | None = None,
        *,
        description: str | None = None,
        input_schema: dict[str, Any] | None = None,
        title: str | None = None,
        mutates: bool = False,
        group: str = CORE_GROUP,
        kind: str | None = None,
        sends: Iterable[str] = (),
        confirm: bool | Callable[..., str] = False,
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
                group=group,
                kind=kind,
                sends=sends,
                confirm=confirm,
            )
            return func

        return decorate

    def refusal(self, action: AgentAction, policy: AgentPolicy) -> str | None:
        """Why `policy` forbids `action`, or None."""
        group = self._groups[action.group]
        return policy.refusal(kind=action.kind, sends=action.sends, group=group.id, group_default=group.default)

    def describe(self, policy: AgentPolicy | None = None) -> list[dict[str, Any]]:
        """The descriptors of the actions `policy` allows (all, without one), in declaration order."""
        return [a.descriptor() for a in self._actions.values() if policy is None or self.refusal(a, policy) is None]

    def describe_groups(self) -> list[dict[str, Any]]:
        used = {a.group for a in self._actions.values()}
        return [g.descriptor() for g in self._groups.values() if g.id in used]

    def context(self, name: str, policy: AgentPolicy, confirmer: Confirmer | None = None) -> AgentContext:
        """What the handler gets as `ctx`. With names hidden, raises if the samples can't be listed."""
        self._apply_hiding(policy)
        return AgentContext(name, policy, self.aliases, confirmer or _refuse_all, self.jobs)

    def run(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        policy: AgentPolicy | None = None,
        confirmer: Confirmer | None = None,
    ) -> dict[str, Any]:
        """Check the policy and arguments, ask if needed, call the handler. Never raises.

        `confirmer` answers "may the assistant do this?"; the module process
        passes one that asks in the window, tests pass their own.
        """
        policy = policy or AgentPolicy()
        try:
            ctx = self.context(name, policy, confirmer)
        except Exception:  # not one word of it goes back: it may well hold a name
            logger.exception("Listing the samples to hide failed.", extra={"log_event": "agent_names_failed"})
            return error_result("Nothing was done: the user hides sample names, and they could not be hidden.")
        action = self._actions.get(name)
        failed = False
        started = time.monotonic()
        self._tell(action, name, RUNNING)
        try:
            value = self._perform(name, action, ctx, arguments if arguments is not None else {})
        except AgentActionError as exc:
            value, failed = str(exc), True
        except Exception as exc:  # a broken action must not take the module down
            logger.exception("Assistant action failed.", extra={"log_event": "agent_action_failed", "action": name})
            value, failed = f"{name} failed: {type(exc).__name__}: {exc}", True
        self._tell(
            action,
            name,
            FAILED if failed else DONE,
            time.monotonic() - started,
            str(value) if failed else "",
        )
        try:
            return self._answer(ctx, value, failed)
        except ResultTooLargeError as exc:
            done = "The action itself was carried out. " if action is not None and action.mutates else ""
            return error_result(f"{done}{exc}")

    def _perform(self, name: str, action: AgentAction | None, ctx: AgentContext, arguments: dict[str, Any]) -> Any:
        """The handler's value. Raises `AgentActionError` with the reason when the call may not run."""
        problem = self._problem(name, action, ctx.policy, arguments)
        if problem or action is None:
            raise AgentActionError(problem or f"No action {name!r}.")
        if ctx.policy.asks_before(action.kind, bool(action.confirm)):
            question = self._question(action, ctx, arguments)
            self._tell(action, name, ASKING, note=question)
            allowed = ctx.confirm(question)
            self._tell(action, name, RUNNING)
            if not allowed:
                raise AgentActionError(f"The user did not allow {name}. Ask them before trying it again.")
            # The window kept working while it waited, so another call may have changed this.
            self.aliases.hidden = ctx.policy.hide_sample_names
        return _call(action.handler, ctx, arguments)

    def _answer(self, ctx: AgentContext, value: Any, failed: bool) -> dict[str, Any]:
        """The wire result for `value`, holding only what the user lets the assistant see."""
        policy = ctx.policy
        if not policy.pictures and isinstance(value, (AgentImage, AgentResult)):
            value = without_pictures(value)
        try:
            self._apply_hiding(policy)  # again: the action may have added or renamed a sample
        except Exception:
            logger.exception("Listing the samples to hide failed.", extra={"log_event": "agent_names_failed"})
            return error_result(
                "The answer is withheld: the user hides sample names, and they could not be hidden. "
                "The action itself may have been carried out."
            )
        try:
            result = to_wire_result(redacted(value, self.aliases) if policy.hide_sample_names else value)
        except ResultTooLargeError:
            raise
        except Exception as exc:
            logger.exception("Assistant action returned an unusable result.", extra={"action": ctx.action})
            return error_result(self.aliases.redact(f"{ctx.action} returned a result that can't be sent: {exc}"))
        return {**result, "isError": failed}

    def _apply_hiding(self, policy: AgentPolicy) -> None:
        self.aliases.hidden = policy.hide_sample_names
        if policy.hide_sample_names and self.sample_names is not None:
            self.aliases.register(self.sample_names())

    def _problem(
        self, name: str, action: AgentAction | None, policy: AgentPolicy, arguments: dict[str, Any]
    ) -> str | None:
        """Why the call can't run (unknown, forbidden, bad arguments), or None."""
        if action is None:
            return f"This module has no action {name!r}. Available: {', '.join(self._actions) or 'none'}."
        refused = self.refusal(action, policy)
        if refused:
            return f"{name} is not allowed: {refused}. They can change this in Preferences → AI Assistants."
        problems = validate_arguments(arguments, action.input_schema)
        if problems:
            return f"Invalid arguments for {name}: " + "; ".join(problems)
        return None

    @staticmethod
    def _question(action: AgentAction, ctx: AgentContext, arguments: dict[str, Any]) -> str:
        if callable(action.confirm):
            return str(_call(action.confirm, ctx, arguments))
        shown = ", ".join(f"{k}={v!r}" for k, v in arguments.items())
        return f"The assistant wants to run {action.title or action.name}({shown})."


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
        self._confirmer: Confirmer | None = None
        self._source = source
        self._actions: AgentActions | None = source if isinstance(source, AgentActions) else None
        self._ready = isinstance(source, AgentActions) or source is None

    def attach(self, panel: Any, window: Any = None) -> None:
        """Build the actions from the panel, if they come from a factory; ask for changes in `window`."""
        if window is not None:
            from .agent_confirm import window_confirmer  # karcytics: allow KS360 - Qt widgets only once a window exists

            self._confirmer = window_confirmer(window)
        if callable(self._source) and not isinstance(self._source, AgentActions):
            try:
                built = self._source(panel)
            except Exception:  # the window must come up without its assistant actions
                logger.exception("Building the assistant actions failed.", extra={"log_event": "agent_actions_failed"})
                built = None
            self._actions = built if isinstance(built, AgentActions) else None
        self._ready = True

    def describe_groups(self) -> list[dict[str, Any]]:
        """The module's groups of actions; none for a module without any."""
        return self._actions.describe_groups() if self._actions is not None else []

    def handle_list(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        if self._actions is None:
            return {"protocol": PROTOCOL_VERSION, "ready": self._ready, "actions": [], "groups": []}
        # The Hub asks for everything ("all") so it can apply the policy itself and draw the settings page.
        policy = None if kwargs.get("all") else AgentPolicy.from_wire(kwargs.get("policy"))
        return {
            "protocol": PROTOCOL_VERSION,
            "ready": self._ready,
            "actions": self._actions.describe(policy),
            "groups": self._actions.describe_groups(),
        }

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
        policy = AgentPolicy.from_wire(kwargs.get("policy"))
        return self._actions.run(name, arguments, policy=policy, confirmer=self._confirmer)

    def register(self, dispatcher: RequestDispatcherLike) -> None:
        dispatcher.register(LIST_METHOD, self.handle_list)
        dispatcher.register(RUN_METHOD, self.handle_run)


__all__ = [
    "CORE_GROUP",
    "GUIDE_ACTION",
    "LIST_METHOD",
    "PROTOCOL_VERSION",
    "RUN_METHOD",
    "ASKING",
    "DONE",
    "FAILED",
    "RUNNING",
    "AgentAction",
    "AgentActionError",
    "AgentContext",
    "AgentEvent",
    "AgentGroup",
    "AgentActions",
    "AgentEndpoint",
    "AgentImage",
    "AgentResult",
    "RequestDispatcherLike",
    "ResultTooLargeError",
    "error_result",
    "to_wire_result",
    "validate_arguments",
]

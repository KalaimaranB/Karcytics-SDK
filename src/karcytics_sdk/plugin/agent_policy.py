"""What the user lets an assistant do and see in one module, as the module receives it.

The Hub builds this from Preferences → AI Assistants and sends it with every
`agent_actions` / `agent_run` request. The SDK refuses what it forbids before
a handler runs; a handler reads it (through `AgentContext.policy`) for what
only the module can apply: hiding sample names in its text and pictures,
capping event values, filtering keywords.

Missing fields mean the defaults below, so an older Hub that sends no policy
gets full access with event values off.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields
from typing import Any

# What an action does to the user's work.
READ = "read"  # looks at the analysis
VIEW = "view"  # changes what the window shows, never the analysis
CHANGE = "change"  # changes the analysis; one undo step
COMPUTE = "compute"  # starts a long job whose results land in the analysis
EXPORT = "export"  # writes a file
KINDS = (READ, VIEW, CHANGE, COMPUTE, EXPORT)
LOOKING_KINDS = (READ, VIEW)  # allowed with read-only access

# What data an action's results may carry to the assistant.
NAMES = "names"  # sample, channel, marker, population names and keywords
SUMMARIES = "summaries"  # counts, percentages, statistics, histogram bins
PICTURES = "pictures"  # rendered plots and window captures
EVENTS = "events"  # per-cell values
DATA_KINDS = (NAMES, SUMMARIES, PICTURES, EVENTS)

# How a group of actions is offered.
DIRECT = "direct"  # in the assistant's tool list
ON_REQUEST = "on_request"  # listed only when the assistant asks for the group
OFF = "off"
GROUP_MODES = (DIRECT, ON_REQUEST, OFF)

# When the user is asked in the module's window before a change runs.
ASK_NEVER = "never"
ASK_DESTRUCTIVE = "destructive"  # only actions declared with confirm=...
ASK_CHANGES = "changes"  # every change, compute and export
ASK_MODES = (ASK_NEVER, ASK_DESTRUCTIVE, ASK_CHANGES)

FULL = "full"
READ_ONLY = "read"


@dataclass(frozen=True)
class AgentPolicy:
    """The user's choices for one module. Build one with `from_wire` from what the Hub sent."""

    access: str = FULL  # FULL or READ_ONLY (the Hub sends no requests when access is off)
    groups: Mapping[str, str] = field(default_factory=dict)  # group id -> mode, over its default
    names: bool = True
    hide_sample_names: bool = False
    keywords: tuple[str, ...] | None = None  # FCS keywords that may be sent; None means all
    summaries: bool = True
    pictures: bool = True
    events: bool = False
    max_events: int = 2000
    max_event_channels: int = 8
    ask_before: str = ASK_DESTRUCTIVE
    may_save_files: bool = False

    @classmethod
    def from_wire(cls, raw: Any) -> AgentPolicy:
        """Read the Hub's policy dict, ignoring anything unknown or malformed."""
        if not isinstance(raw, Mapping):
            return cls()
        known = {f.name for f in fields(cls)}
        values: dict[str, Any] = {}
        for key, value in raw.items():
            if key not in known:
                continue
            values[key] = value
        if "groups" in values:
            groups = values["groups"]
            values["groups"] = (
                {str(k): v for k, v in groups.items() if v in GROUP_MODES} if isinstance(groups, Mapping) else {}
            )
        if values.get("keywords") is not None:
            values["keywords"] = tuple(str(k) for k in values["keywords"])
        if values.get("access") not in (FULL, READ_ONLY):
            values.pop("access", None)
        if values.get("ask_before") not in ASK_MODES:
            values.pop("ask_before", None)
        for key in ("max_events", "max_event_channels"):
            if key in values and not (isinstance(values[key], int) and values[key] > 0):
                values.pop(key)
        return cls(**values)

    def to_wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {f.name: getattr(self, f.name) for f in fields(self)}
        out["groups"] = dict(self.groups)
        out["keywords"] = list(self.keywords) if self.keywords is not None else None
        return out

    def allows_data(self, kind: str) -> bool:
        return bool(getattr(self, kind, False)) if kind in DATA_KINDS else False

    def group_mode(self, group: str, default: str = DIRECT) -> str:
        return self.groups.get(group, default)

    def keyword_allowed(self, keyword: str) -> bool:
        return self.keywords is None or keyword in self.keywords

    def filter_keywords(self, keywords: Mapping[str, Any]) -> dict[str, Any]:
        """The keywords that may be sent, from a sample's full set."""
        return {k: v for k, v in keywords.items() if self.keyword_allowed(k)}

    def refusal(self, *, kind: str, sends: Iterable[str], group: str, group_default: str) -> str | None:
        """Why an action may not run under this policy, or None if it may.

        Pictures never refuse an action: a picture is always optional, the
        handler leaves it out and the Hub strips any that slip through.
        """
        if self.group_mode(group, group_default) == OFF:
            return f"the user has switched off the '{group}' tools for this module"
        if self.access != FULL and kind not in LOOKING_KINDS:
            return "the user allows reading only, not changes"
        if kind == EXPORT and not self.may_save_files:
            return "the user has not allowed saving files"
        for data in sends:
            if data != PICTURES and not self.allows_data(data):
                return f"the user does not share {data} with the assistant"
        return None

    def asks_before(self, kind: str, destructive: bool) -> bool:
        """Whether the user is asked in the window before an action of this kind runs."""
        if kind in LOOKING_KINDS or self.ask_before == ASK_NEVER:
            return False
        return self.ask_before == ASK_CHANGES or destructive


_ALIAS_RE = re.compile(r"^S(\d+)$")


class SampleAliases:
    """Stable stand-in names (S1, S2, …) for samples, when the user hides their names.

    The numbering is fixed for the life of the module process: a sample keeps
    its alias however often it is listed. With names shown, both directions
    are the identity, so handlers call these unconditionally.
    """

    def __init__(self) -> None:
        self._alias: dict[str, str] = {}
        self._real: dict[str, str] = {}
        self._last = 0
        self._reserved: set[str] = set()  # real names an alias must not look like
        self._pattern: re.Pattern[str] | None = None  # rebuilt after a new name
        self._written: dict[str, str] = {}  # each way a real name may be written -> its alias
        self.hidden = False

    def register(self, names: Iterable[str]) -> None:
        """Give every sample in `names` its alias, in order. Those that have one keep it."""
        known = [str(name) for name in names if name]
        self._reserved.update(known)
        for name in known:
            self._assign(name)

    def _assign(self, real: str) -> str:
        alias = self._alias.get(real)
        if alias is None:
            self._reserved.add(real)
            # A sample may really be called "S2": skip that number, or text already
            # holding the alias S2 would read as that sample.
            alias = self._next_alias()
            while alias in self._reserved:
                alias = self._next_alias()
            self._alias[real] = alias
            self._real[alias] = real
            self._pattern = None
        return alias

    def _next_alias(self) -> str:
        self._last += 1
        return f"S{self._last}"

    def name_for(self, real: str) -> str:
        """What the assistant is shown for this sample."""
        if not self.hidden:
            return real
        return self._assign(real)

    def real_for(self, given: str) -> str:
        """The real sample name for what the assistant wrote (an alias, or a real name)."""
        text = given.strip()
        if _ALIAS_RE.match(text) and text in self._real:
            return self._real[text]
        return text

    def redact(self, text: str) -> str:
        """Replace every known real sample name in free text with its alias.

        A name counts only where no letter or digit touches it, so a sample
        called "A" leaves other words alone ("_" and "." do not count as
        letters). Longer names win, and it is one pass: an alias just written
        is never itself replaced.
        """
        if not self.hidden:
            return text
        pattern = self._pattern or self._compile()
        return pattern.sub(lambda found: self._written[found.group()], text) if self._written else text

    def _compile(self) -> re.Pattern[str]:
        self._written = {}
        for real, alias in self._alias.items():
            if real.strip():
                # Error messages often hold a name's repr, and ready-made JSON its escaped form.
                for written in (repr(real)[1:-1], json.dumps(real)[1:-1]):
                    self._written.setdefault(written, alias)
        self._written.update({real: alias for real, alias in self._alias.items() if real.strip()})
        longest_first = sorted(self._written, key=len, reverse=True)
        self._pattern = re.compile(rf"(?<![^\W_])(?:{'|'.join(map(re.escape, longest_first))})(?![^\W_])")
        return self._pattern


__all__ = [
    "ASK_CHANGES",
    "ASK_DESTRUCTIVE",
    "ASK_MODES",
    "ASK_NEVER",
    "CHANGE",
    "COMPUTE",
    "DATA_KINDS",
    "DIRECT",
    "EVENTS",
    "EXPORT",
    "FULL",
    "GROUP_MODES",
    "KINDS",
    "LOOKING_KINDS",
    "NAMES",
    "OFF",
    "ON_REQUEST",
    "PICTURES",
    "READ",
    "READ_ONLY",
    "SUMMARIES",
    "VIEW",
    "AgentPolicy",
    "SampleAliases",
]

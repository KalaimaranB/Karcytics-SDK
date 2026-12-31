"""One line of a project's record: what was done, by whom, and the hash that holds it in place.

Everyone in this field is building an AI that can do the work. Nobody is building the part a
reviewer needs afterwards: a plain list of what was actually done to the analysis, by a person,
by an assistant or by the module itself, in the order it happened. That list is also what a
regulated lab is asked for, and what re-running the analysis on new files reads.

A record that can be quietly tidied up is worth nothing, so each entry carries the hash of the
one before it as part of its own content. Changing an entry, or lifting one out, leaves the rest
of the chain pointing at something that is no longer there, which `Ledger.verify` can see without
asking a server for anything. It does not stop someone rewriting the whole file from scratch —
nothing short of a signature or an outside witness would — but it does mean no entry can be
touched in silence.

Keep this module free of Qt: the record is written from workers and read in tests with no display.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, fields
from typing import Any

#: The record's file name inside a project.
RECORD_FILE = "record.jsonl"

#: Who did it.
YOU = "you"
ASSISTANT = "assistant"
MODULE = "module"


def _canonical(data: dict[str, Any]) -> str:
    """The one spelling of a JSON object everybody must agree on, or no two hashes would match."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class Entry:
    """One thing that happened, written once and never again.

    `label` is the whole point: a person reading the record should understand what happened
    without knowing a single tool name. Everything else is there so the same step can be
    checked, or run again on other files.
    """

    seq: int  # from 1, in order
    at: str  # ISO-8601, UTC, to the second
    by: str  # YOU, ASSISTANT or MODULE
    module: str  # "flow_cytometry"
    label: str  # what happened, in the words a person would read
    action: str = ""  # the tool's name, for an assistant's entry
    arguments: dict[str, Any] = field(default_factory=dict)  # as the tool was called
    scope: dict[str, Any] = field(default_factory=dict)  # what it touched: samples, populations, channels
    before: dict[str, Any] = field(default_factory=dict)  # digests of the state, never events
    after: dict[str, Any] = field(default_factory=dict)
    model: str = ""  # which model, when an assistant did it
    conversation: str = ""
    app: str = ""  # Hub version
    module_version: str = ""
    seconds: float = 0.0
    prev: str = ""  # the previous entry's hash ("" for the first)
    digest: str = ""  # this entry's own hash

    def as_json(self) -> str:
        """The entry as the one line that goes in the file, with no newline of its own."""
        return _canonical(asdict(self))

    @classmethod
    def from_json(cls, line: str) -> Entry:
        """Read one line back.

        Raises `ValueError` for anything this version cannot read as an entry — a half-written
        line, or one from a newer SDK with fields we would not know to hash. The ledger catches
        that and carries on with the lines it can read, so damage costs only the damaged line.
        """
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"not an entry: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("not an entry: the line is not a JSON object")
        unknown = sorted(set(data) - {spec.name for spec in fields(cls)})
        if unknown:
            raise ValueError(f"not an entry: it carries {', '.join(unknown)}, which this version cannot check")
        try:
            return cls(**data)
        except TypeError as exc:  # a field is missing, or named twice
            raise ValueError(f"not an entry: {exc}") from exc

    def content_digest(self) -> str:
        """What `digest` should be: a hash of every other field, this entry's `prev` included."""
        body = {name: value for name, value in asdict(self).items() if name != "digest"}
        return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


__all__ = ["ASSISTANT", "MODULE", "RECORD_FILE", "YOU", "Entry"]

"""The project's record: entries go on the end, nothing is ever rewritten.

A project can collect a great many entries — every gate, every plot, every call an assistant
makes — so the file is only ever opened for append and one line is written. That keeps the
hundred-thousandth entry as cheap as the first, and it is also what makes the record trustworthy:
code that never rewrites the file cannot quietly lose the middle of it.

    ledger = Ledger(project_dir / RECORD_FILE, module="flow_cytometry", module_version="1.2.0")
    ledger.append(YOU, "Drew gate CD3+ on Sample A", scope={"samples": ["Sample A"]})
    check = ledger.verify()   # ok=False names the first entry that no longer adds up

Reading is kept just as careful. Opening an existing record reads it once to learn how many
entries it holds and which hash the next one must point at; after that `entries()` walks only
the lines it was asked for. Nothing here holds the whole file in memory at any point.

Qt-free on purpose: this runs in workers and in tests with no display.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .entry import Entry

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Check:
    """What `Ledger.verify` found."""

    ok: bool
    entries: int  # how many entries could be read
    broken_at: int | None  # the first entry number where the log stops adding up
    reason: str  # plain words; "" when ok


class Ledger:
    """Every entry in one project's record, with the file behind it.

    `path=None` is a project nobody has saved yet: the entries are held in memory and
    `move_to` writes them out, in order, the moment there is somewhere to put them.
    """

    def __init__(self, path: Path | None = None, module: str = "", module_version: str = "") -> None:
        self._guard = threading.Lock()
        self._path = path
        self._module = module
        self._module_version = module_version
        self._lines = 0  # lines sitting in the file
        self._readable = 0  # of those, how many could be read as entries
        self._next_seq = 1
        self._head = ""
        self._held: list[Entry] = []  # entries that are not in the file: no path yet, or a write failed
        self._failed = False
        if path is not None:
            self._open(path)

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def count(self) -> int:
        """How many entries the record holds, damaged lines left out."""
        return self._readable + len(self._held)

    @property
    def failed(self) -> bool:
        """A write did not reach the disk. It stays true once it happens, so a module can say so."""
        return self._failed

    def head(self) -> str:
        """The last entry's hash, which the next one must point at. Empty for an empty record."""
        return self._head

    def append(self, by: str, label: str, **fields: Any) -> Entry:
        """Add one entry and return it. Safe to call from any thread.

        A write that cannot reach the disk never reaches the caller either: an assistant must not
        fail because a disk is full. The entry is kept in memory, `failed` turns true, and every
        later append tries again to put the whole backlog down.
        """
        with self._guard:
            entry = self._stamp(by, label, fields)
            self._head = entry.digest
            self._next_seq = entry.seq + 1
            self._held.append(entry)
            self._flush()
            return entry

    def entries(self, start: int = 0, limit: int | None = None) -> list[Entry]:
        """A page of the record, oldest first: skip `start` entries, take at most `limit`.

        `start` counts lines, so a damaged line in a page costs that page one entry rather than
        shifting every page after it.
        """
        with self._guard:
            path, held, written = self._path, list(self._held), self._lines
        found: list[Entry] = []
        if path is not None and start < written:
            found = _read(path, start, limit)
        want = None if limit is None else limit - len(found)
        if held and (want is None or want > 0):
            first = max(0, start - written) if path is not None else start
            found.extend(held[first:] if want is None else held[first : first + want])
        return found

    def recent(self, n: int = 20) -> list[Entry]:
        """The last `n` entries, newest last — what a footer or a review panel shows."""
        return self.entries(max(0, self.count - n), n)

    def verify(self) -> Check:
        """Walk the whole record and say whether it still adds up.

        Only the first break is named: once a line is missing or changed, everything after it
        looks wrong too, and a reviewer needs the place to start looking, not a list.
        """
        count, reason = 0, ""
        broken_at: int | None = None
        prev, expected = "", 1
        for position, line in enumerate(self._every_line(), start=1):
            try:
                entry = Entry.from_json(line)
            except ValueError as exc:
                if broken_at is None:
                    broken_at, reason = expected, f"line {position} cannot be read: {exc}"
                continue
            trouble = _trouble(entry, expected, prev)
            if trouble and broken_at is None:
                broken_at, reason = (expected if entry.seq != expected else entry.seq), trouble
            count += 1
            prev, expected = entry.digest, entry.seq + 1
        return Check(broken_at is None, count, broken_at, reason)

    def move_to(self, path: Path) -> None:
        """Keep the record at `path` from now on: a project saved for the first time.

        Whatever is held in memory is written there, in order. If the record already had a file
        and the new place is empty, that file is copied first, so saving a project somewhere new
        does not leave half its chain behind.
        """
        with self._guard:
            if path == self._path:
                return
            old = self._path
            self._path = path
            if old is not None and self._lines and not _line_count(path):
                _copy(old, path)
            self._open(path)
            self._carry_on_from_file()
            self._flush()

    def _carry_on_from_file(self) -> None:
        """Number what is held after the file's last entry. Called with the guard held.

        A project opened before its folder is known holds its first entries in memory,
        numbered from 1. If the folder already has a record, writing them out as they were
        would break its chain, and the next opening would say the record does not add up.
        Each held entry is stamped again onto the file's tail, keeping when it was made.
        """
        for index, entry in enumerate(self._held):
            moved = replace(entry, seq=self._next_seq, prev=self._head, digest="")
            moved = replace(moved, digest=moved.content_digest())
            self._held[index] = moved
            self._next_seq, self._head = moved.seq + 1, moved.digest

    def _open(self, path: Path) -> None:
        """Learn what an existing file holds: how long it is, and where its chain has got to."""
        last: Entry | None = None
        self._lines, self._readable = 0, 0
        self._next_seq, self._head = 1, ""
        for line in _lines_of(path):
            self._lines += 1
            try:
                last = Entry.from_json(line)
            except ValueError:
                continue  # verify() reports it; everything else still reads
            self._readable += 1
        if last is not None:
            self._next_seq, self._head = last.seq + 1, last.digest

    def _stamp(self, by: str, label: str, given: dict[str, Any]) -> Entry:
        """Build the entry, then hash it. Called with the guard held."""
        fields: dict[str, Any] = {
            "module": self._module,
            "module_version": self._module_version,
            **given,
            "seq": self._next_seq,
            "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "by": by,
            "label": label,
            "prev": self._head,
            "digest": "",
        }
        entry = Entry(**fields)
        return replace(entry, digest=entry.content_digest())

    def _flush(self) -> None:
        """Try to put everything held into the file. Called with the guard held."""
        if self._path is None or not self._held:
            return
        payload = "".join(f"{entry.as_json()}\n" for entry in self._held)
        try:
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
        except OSError:
            self._failed = True
            logger.exception(
                "The project's record could not be written; the entries are held in memory.",
                extra={"log_event": "record_write_failed", "path": str(self._path)},
            )
            return
        self._lines += len(self._held)
        self._readable += len(self._held)
        self._held.clear()

    def _every_line(self) -> Iterator[str]:
        """Each line of the record in order: the file first, then anything still held."""
        with self._guard:
            path, held = self._path, list(self._held)
        if path is not None:
            yield from _lines_of(path)
        for entry in held:
            yield entry.as_json()


def _trouble(entry: Entry, expected: int, prev: str) -> str:
    """What is wrong with this entry, in words a reviewer can act on. Empty when it is sound."""
    if entry.seq != expected:
        return f"entry {expected} is missing: the one after it is numbered {entry.seq}"
    if entry.prev != prev:
        return f"entry {entry.seq} does not follow the entry before it"
    if entry.digest != entry.content_digest():
        return f"entry {entry.seq} has been changed since it was written"
    return ""


def _lines_of(path: Path) -> Iterator[str]:
    """Every non-empty line of a file, one at a time. A file that cannot be read yields nothing."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if stripped:
                    yield stripped
    except FileNotFoundError:
        return  # no record yet: every project starts this way, so it is not worth a word
    except OSError:
        logger.exception(
            "The project's record could not be read.",
            extra={"log_event": "record_read_failed", "path": str(path)},
        )


def _read(path: Path, start: int, limit: int | None) -> list[Entry]:
    """The entries on the lines asked for, damaged ones left out."""
    found: list[Entry] = []
    for index, line in enumerate(_lines_of(path)):
        if index < start:
            continue
        if limit is not None and len(found) >= limit:
            break
        try:
            found.append(Entry.from_json(line))
        except ValueError:
            continue
    return found


def _line_count(path: Path) -> int:
    return sum(1 for _ in _lines_of(path))


def _copy(old: Path, new: Path) -> None:
    """Carry an existing record to its new home a chunk at a time: it may be very long."""
    try:
        with old.open("rb") as source, new.open("wb") as target:
            while chunk := source.read(1 << 20):
                target.write(chunk)
    except OSError:
        logger.exception(
            "The project's record could not be copied to its new place.",
            extra={"log_event": "record_copy_failed", "path": str(new)},
        )


__all__ = ["Check", "Ledger"]

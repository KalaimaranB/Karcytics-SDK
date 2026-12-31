"""The record of a project: an append-only log of everything done to it, hash-chained.

`entry.Entry` is one line of it, `ledger.Ledger` is the file and the appending. Both are Qt-free
so a worker, a test or a headless re-run can read and write the record with no display.
"""

from .entry import ASSISTANT, MODULE, RECORD_FILE, YOU, Entry
from .ledger import Check, Ledger

__all__ = ["ASSISTANT", "MODULE", "RECORD_FILE", "YOU", "Check", "Entry", "Ledger"]

"""The project's record: entries chain together, and damage to the file shows."""

from __future__ import annotations

import json
import threading
import time

import pytest

from karcytics_sdk.plugin.record import ASSISTANT, MODULE, RECORD_FILE, YOU, Entry, Ledger


@pytest.fixture
def record(tmp_path):
    return tmp_path / RECORD_FILE


def _fill(ledger, how_many, by=YOU):
    for n in range(how_many):
        ledger.append(by, f"Step {n}")


def _lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def _stamped(entry):
    """The entry with the hash it would have been written with."""
    return Entry(**{**json.loads(entry.as_json()), "digest": entry.content_digest()})


def test_an_empty_record_has_no_entries_and_no_head(record):
    ledger = Ledger(record, module="flow_cytometry")
    assert ledger.count == 0 and ledger.head() == ""
    assert ledger.entries() == []
    assert ledger.verify().ok and ledger.verify().entries == 0


def test_each_entry_is_numbered_stamped_and_pointed_at_the_one_before_it(record):
    ledger = Ledger(record, module="flow_cytometry", module_version="1.2.0")
    first = ledger.append(YOU, "Drew gate CD3+", scope={"samples": ["A"]})
    second = ledger.append(ASSISTANT, "Drew gate CD4+", action="add_gate", arguments={"name": "CD4+"}, model="opus")

    assert (first.seq, second.seq) == (1, 2)
    assert first.prev == "" and second.prev == first.digest
    assert ledger.head() == second.digest
    assert first.module == "flow_cytometry" and first.module_version == "1.2.0"
    assert first.at.endswith("Z") and len(first.at) == 20
    assert second.arguments == {"name": "CD4+"}
    assert ledger.count == 2


def test_a_whole_chain_of_entries_verifies(record):
    ledger = Ledger(record, module="flow_cytometry")
    _fill(ledger, 25)
    check = ledger.verify()
    assert check.ok and check.entries == 25
    assert check.broken_at is None and check.reason == ""


def test_an_entry_changed_in_the_middle_is_caught_and_named(record):
    ledger = Ledger(record, module="flow_cytometry")
    _fill(ledger, 5)
    lines = _lines(record)
    doctored = json.loads(lines[2])
    doctored["label"] = "Something else entirely"
    lines[2] = json.dumps(doctored)
    record.write_text("\n".join(lines) + "\n", encoding="utf-8")

    check = Ledger(record).verify()
    assert not check.ok and check.broken_at == 3
    assert "changed" in check.reason


def test_an_entry_lifted_out_of_the_middle_is_caught(record):
    ledger = Ledger(record, module="flow_cytometry")
    _fill(ledger, 5)
    lines = _lines(record)
    del lines[2]
    record.write_text("\n".join(lines) + "\n", encoding="utf-8")

    check = Ledger(record).verify()
    assert not check.ok and check.broken_at == 3
    assert "missing" in check.reason
    assert check.entries == 4  # the four that are left still read


def test_rewriting_an_entry_without_breaking_its_own_hash_still_breaks_the_next_one(record):
    """Someone who recomputes the hash of the entry they edited cannot also fix the chain."""
    ledger = Ledger(record, module="flow_cytometry")
    _fill(ledger, 4)
    lines = _lines(record)
    rewritten = Entry(**{**json.loads(lines[1]), "label": "A kinder story", "digest": ""})
    lines[1] = _stamped(rewritten).as_json()
    record.write_text("\n".join(lines) + "\n", encoding="utf-8")

    check = Ledger(record).verify()
    assert not check.ok and check.broken_at == 3
    assert "does not follow" in check.reason


def test_a_last_line_cut_short_is_reported_and_the_rest_still_reads(record):
    ledger = Ledger(record, module="flow_cytometry")
    _fill(ledger, 6)
    whole = record.read_text(encoding="utf-8")
    record.write_text(whole[: -len(_lines(record)[-1]) // 2], encoding="utf-8")  # the last line, half gone

    reopened = Ledger(record)
    check = reopened.verify()
    assert not check.ok and check.broken_at == 6
    assert "cannot be read" in check.reason
    assert [entry.seq for entry in reopened.entries()] == [1, 2, 3, 4, 5]
    assert reopened.count == 5


def test_a_line_that_is_not_an_entry_at_all_is_skipped_rather_than_raising(record):
    ledger = Ledger(record, module="flow_cytometry")
    _fill(ledger, 3)
    with record.open("a", encoding="utf-8") as handle:
        handle.write('{"seq": 4, "surprise": true}\n')

    reopened = Ledger(record)
    assert [entry.seq for entry in reopened.entries()] == [1, 2, 3]
    assert not reopened.verify().ok


def test_entries_can_be_paged(record):
    ledger = Ledger(record, module="flow_cytometry")
    _fill(ledger, 50)
    assert [entry.seq for entry in ledger.entries(0, 10)] == list(range(1, 11))
    assert [entry.seq for entry in ledger.entries(10, 10)] == list(range(11, 21))
    assert [entry.seq for entry in ledger.entries(45)] == list(range(46, 51))
    assert ledger.entries(50, 10) == []
    assert [entry.seq for entry in ledger.recent(5)] == [46, 47, 48, 49, 50]


def test_appending_after_reopening_carries_on_the_same_chain(record):
    first = Ledger(record, module="flow_cytometry")
    _fill(first, 3)
    head = first.head()

    second = Ledger(record, module="flow_cytometry")
    assert second.count == 3 and second.head() == head
    fourth = second.append(MODULE, "Opened the project")
    assert fourth.seq == 4 and fourth.prev == head
    assert second.verify().ok and second.verify().entries == 4


def test_a_record_that_cannot_be_written_keeps_its_entries_and_says_so(tmp_path):
    nowhere = tmp_path / "not-a-folder" / RECORD_FILE  # the folder does not exist
    ledger = Ledger(nowhere, module="flow_cytometry")
    entry = ledger.append(ASSISTANT, "Drew gate CD8+", action="add_gate")

    assert ledger.failed  # the module can tell the user the record is not safe
    assert entry.seq == 1 and ledger.count == 1
    assert [held.label for held in ledger.entries()] == ["Drew gate CD8+"]
    assert ledger.append(YOU, "Carried on").seq == 2  # a full disk never stops the work
    assert ledger.count == 2


def test_a_write_that_works_again_puts_the_whole_backlog_down(tmp_path):
    folder = tmp_path / "later"
    ledger = Ledger(folder / RECORD_FILE, module="flow_cytometry")
    _fill(ledger, 2)
    assert ledger.failed

    folder.mkdir()
    ledger.append(YOU, "Step 2")
    assert ledger.count == 3
    assert ledger.verify().ok  # all three are in the file, in order
    assert ledger.failed  # but it stays on the record that writing it went wrong


def test_a_project_not_saved_yet_holds_everything_in_memory(tmp_path):
    ledger = Ledger(module="flow_cytometry")
    _fill(ledger, 4)
    assert ledger.path is None and ledger.count == 4 and not ledger.failed
    assert [entry.seq for entry in ledger.entries(1, 2)] == [2, 3]
    assert ledger.verify().ok


def test_saving_for_the_first_time_writes_out_what_was_held(tmp_path):
    ledger = Ledger(module="flow_cytometry")
    _fill(ledger, 5)
    ledger.move_to(tmp_path / RECORD_FILE)

    assert ledger.path == tmp_path / RECORD_FILE
    assert len(_lines(tmp_path / RECORD_FILE)) == 5
    ledger.append(YOU, "Step 5")
    assert Ledger(tmp_path / RECORD_FILE).verify() == ledger.verify()
    assert ledger.verify().ok and ledger.count == 6


def test_saving_a_project_somewhere_new_takes_its_record_along(tmp_path):
    first = tmp_path / "one" / RECORD_FILE
    first.parent.mkdir()
    ledger = Ledger(first, module="flow_cytometry")
    _fill(ledger, 3)

    second = tmp_path / "two" / RECORD_FILE
    second.parent.mkdir()
    ledger.move_to(second)
    ledger.append(YOU, "Step 3")

    assert len(_lines(second)) == 4
    assert Ledger(second).verify().ok  # the chain did not start again from nothing


def test_reopening_before_the_folder_is_known_carries_on_the_chain_already_there(record):
    """A module opens a saved project in memory first: its first entries must not restart at 1."""
    _fill(Ledger(record, module="flow_cytometry"), 3)
    ledger = Ledger(module="flow_cytometry")
    opened_at = ledger.append(MODULE, "Opened the project").at

    ledger.move_to(record)
    ledger.append(YOU, "Step 3")

    entries = Ledger(record).entries()
    assert [entry.seq for entry in entries] == [1, 2, 3, 4, 5]
    assert entries[3].label == "Opened the project" and entries[3].at == opened_at
    assert Ledger(record).verify().ok and ledger.verify().ok and ledger.count == 5


def test_appends_from_several_threads_all_land_in_order(record):
    ledger = Ledger(record, module="flow_cytometry")
    threads = [
        threading.Thread(target=_fill, args=(ledger, 20, who)) for who in (YOU, ASSISTANT, MODULE, "someone_else")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    reopened = Ledger(record)
    assert reopened.count == 80
    assert [entry.seq for entry in reopened.entries()] == list(range(1, 81))
    assert reopened.verify().ok


def test_ten_thousand_entries_append_and_reopen_without_reading_it_all(record):
    """A long project must cost the same per entry as a short one, and open without a wait.

    A hundred thousand behaves the same way and was measured by hand (about ten seconds to
    append, half a second to reopen); ten thousand is used here to keep the suite quick.
    """
    how_many = 10_000
    started = time.monotonic()
    ledger = Ledger(record, module="flow_cytometry")
    for n in range(how_many):
        ledger.append(YOU, f"Step {n}", scope={"samples": ["A"]})
    appended = time.monotonic() - started

    started = time.monotonic()
    reopened = Ledger(record, module="flow_cytometry")
    opened = time.monotonic() - started

    assert reopened.count == how_many
    assert reopened.head() == ledger.head()
    assert [entry.seq for entry in reopened.recent(3)] == [9_998, 9_999, 10_000]
    assert reopened.append(YOU, "One more").seq == how_many + 1
    assert appended < 30 and opened < 10  # generous: this only guards against a per-entry rewrite


def test_an_entry_survives_a_round_trip_through_its_own_json():
    entry = Entry(
        seq=1,
        at="2026-12-31T10:00:00Z",
        by=ASSISTANT,
        module="flow_cytometry",
        label="Drew gate CD3+ on Sämple Å",  # non-ASCII must not change the hash
        arguments={"gate": {"x": 1.5, "channels": ["FSC-A", "SSC-A"]}},
    )
    stamped = _stamped(entry)
    assert Entry.from_json(stamped.as_json()) == stamped
    assert stamped.digest == stamped.content_digest()


def test_a_line_from_a_newer_sdk_is_refused_rather_than_half_understood():
    """Hashing only the fields we know would call a sound entry broken, or a doctored one sound."""
    with pytest.raises(ValueError, match="cannot check"):
        Entry.from_json('{"seq": 1, "at": "x", "by": "you", "module": "m", "label": "l", "signature": "abc"}')


def test_a_line_that_is_no_entry_at_all_is_refused_in_plain_words():
    with pytest.raises(ValueError, match="not a JSON object"):
        Entry.from_json("[1, 2, 3]")
    with pytest.raises(ValueError, match="not an entry"):
        Entry.from_json('{"seq": 1}')  # the fields that say what happened are missing
    with pytest.raises(ValueError, match="not an entry"):
        Entry.from_json("half a lin")


def test_moving_a_record_to_where_it_already_is_leaves_it_alone(record):
    ledger = Ledger(record, module="flow_cytometry")
    _fill(ledger, 3)
    ledger.move_to(record)
    assert len(_lines(record)) == 3 and ledger.count == 3

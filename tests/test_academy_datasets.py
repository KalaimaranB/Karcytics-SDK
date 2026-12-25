"""A module's Academy dataset list."""

from __future__ import annotations

import hashlib
import json

import pytest

from karcytics_sdk.academy.datasets import (
    AcademyDataset,
    DatasetError,
    DatasetFile,
    file_matches,
    missing_datasets,
    read_datasets,
    write_datasets,
)

SHA = "a" * 64


def _dataset(dataset_id: str = "ire1-cell-cycle", **kw) -> AcademyDataset:
    files = kw.pop("files", (DatasetFile("a.fcs", 10, SHA), DatasetFile("b.fcs", 5, SHA)))
    return AcademyDataset(dataset_id, "IRE1 cell cycle", files, "CC-BY-4.0", "https://example.org/x", **kw)


def test_a_list_round_trips(tmp_path) -> None:
    path = tmp_path / "academy" / "datasets.json"
    datasets = [_dataset(attribution="Zuazo-Gaztelu et al. 2025", changes="subsampled"), _dataset("flowkit-8color")]
    write_datasets(path, datasets)
    found = read_datasets(path)
    assert list(found) == ["flowkit-8color", "ire1-cell-cycle"]
    assert found["ire1-cell-cycle"] == datasets[0] and found["ire1-cell-cycle"].size == 15
    assert "changes" not in json.loads(path.read_text())["datasets"][0]  # empty fields left out


@pytest.mark.parametrize(
    "make",
    [
        lambda: DatasetFile("../escape.fcs", 1, SHA),
        lambda: DatasetFile("a.fcs", -1, SHA),
        lambda: DatasetFile("a.fcs", 1, "XYZ"),
        lambda: DatasetFile("a.fcs", 1, SHA, url="http://insecure"),
        lambda: _dataset("Bad Id"),
        lambda: _dataset(files=()),
        lambda: _dataset(files=(DatasetFile("a.fcs", 1, SHA), DatasetFile("a.fcs", 1, SHA))),
        lambda: AcademyDataset("x", "X", (DatasetFile("a.fcs", 1, SHA),), "", "src"),
    ],
)
def test_bad_entries_are_refused(make) -> None:
    with pytest.raises(DatasetError):
        make()


def test_a_damaged_file_is_refused(tmp_path) -> None:
    path = tmp_path / "datasets.json"
    path.write_text(json.dumps({"format": 1, "datasets": [{"id": "x", "files": "nope"}]}))
    with pytest.raises(DatasetError):
        read_datasets(path)
    path.write_text(json.dumps({"format": 99, "datasets": []}))
    with pytest.raises(DatasetError):
        read_datasets(path)
    write_datasets(path, [_dataset()])
    data = json.loads(path.read_text())
    data["datasets"].append(data["datasets"][0])
    path.write_text(json.dumps(data))
    with pytest.raises(DatasetError):
        read_datasets(path)


def test_file_matches_checks_size_then_hash(tmp_path) -> None:
    content = b"events"
    path = tmp_path / "a.fcs"
    path.write_bytes(content)
    right = DatasetFile("a.fcs", len(content), hashlib.sha256(content).hexdigest())
    assert file_matches(path, right)
    assert not file_matches(path, DatasetFile("a.fcs", len(content) + 1, right.sha256))
    assert not file_matches(path, DatasetFile("a.fcs", len(content), SHA))
    assert not file_matches(tmp_path / "missing.fcs", right)


def test_missing_datasets() -> None:
    assert missing_datasets(["ire1-cell-cycle", "nope"], {"ire1-cell-cycle": _dataset()}) == ["nope"]

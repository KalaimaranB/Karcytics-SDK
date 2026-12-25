"""A module's Academy datasets: which files a course or challenge uses, and where they came from.

Each dataset lists its files with their size and SHA-256, so a download can be checked, and says
what anyone redistributing it must: the licence, the source, the attribution and any changes
made ("subsampled to 50,000 events"). A module ships the list as JSON in its package
(``academy/datasets.json``); a ``Challenge`` names its datasets by id.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FORMAT = 1
MAX_DATASETS_BYTES = 1_000_000
_ID = re.compile(r"[a-z0-9][a-z0-9_.-]*")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CHUNK = 1 << 20


class DatasetError(ValueError):
    """A dataset list that can't be used, with the reason."""


@dataclass(frozen=True)
class DatasetFile:
    """One file of a dataset."""

    name: str  # a plain file name, no folders
    size: int  # bytes
    sha256: str  # lowercase hex
    url: str = ""  # where to download it, if not from the module's usual mirror

    def __post_init__(self) -> None:
        if not self.name or self.name in (".", "..") or "/" in self.name or "\\" in self.name:
            raise DatasetError(f"file name {self.name!r} must be a plain name")
        if not isinstance(self.size, int) or isinstance(self.size, bool) or self.size < 0:
            raise DatasetError(f"{self.name}: size must be a whole number of bytes")
        if not _SHA256.fullmatch(self.sha256):
            raise DatasetError(f"{self.name}: sha256 must be 64 lowercase hex digits")
        if self.url and not self.url.startswith("https://"):
            raise DatasetError(f"{self.name}: url must be https")


@dataclass(frozen=True)
class AcademyDataset:
    """A set of files for the Academy, and its provenance."""

    id: str
    title: str
    files: tuple[DatasetFile, ...]
    licence: str  # e.g. "CC-BY-4.0"
    source: str  # where it came from (a URL or citation)
    attribution: str = ""  # the credit line to show
    changes: str = ""  # what was changed from the source, if anything
    description: str = ""

    def __post_init__(self) -> None:
        if not _ID.fullmatch(self.id):
            raise DatasetError(f"dataset id {self.id!r} must be lowercase letters, digits, - _ or .")
        if not self.title or not self.licence or not self.source:
            raise DatasetError(f"dataset {self.id}: title, licence and source are required")
        if not self.files:
            raise DatasetError(f"dataset {self.id} has no files")
        names = [f.name for f in self.files]
        if len(set(names)) != len(names):
            raise DatasetError(f"dataset {self.id} lists a file twice")

    @property
    def size(self) -> int:
        """All its files, in bytes."""
        return sum(f.size for f in self.files)

    def to_dict(self) -> dict[str, Any]:
        """The dataset as JSON (empty optional fields left out)."""
        out: dict[str, Any] = {"id": self.id, "title": self.title, "licence": self.licence, "source": self.source}
        for key in ("attribution", "changes", "description"):
            if value := getattr(self, key):
                out[key] = value
        out["files"] = [
            {"name": f.name, "size": f.size, "sha256": f.sha256, **({"url": f.url} if f.url else {})}
            for f in self.files
        ]
        return out

    @classmethod
    def from_dict(cls, data: Any) -> AcademyDataset:
        """A dataset from JSON."""
        if not isinstance(data, dict):
            raise DatasetError("a dataset must be an object")
        texts = {
            k: data.get(k, "") for k in ("id", "title", "licence", "source", "attribution", "changes", "description")
        }
        if not all(isinstance(v, str) for v in texts.values()):
            raise DatasetError(f"dataset {texts.get('id')!r}: its fields must be text")
        files = data.get("files")
        if not isinstance(files, list):
            raise DatasetError(f"dataset {texts['id']!r}: files must be a list")
        try:
            parsed = tuple(
                DatasetFile(f["name"], f["size"], f["sha256"], f.get("url", "")) for f in files if isinstance(f, dict)
            )
        except (KeyError, TypeError) as exc:
            raise DatasetError(f"dataset {texts['id']!r}: a file needs name, size and sha256") from exc
        if len(parsed) != len(files):
            raise DatasetError(f"dataset {texts['id']!r}: every file must be an object")
        return cls(files=parsed, **texts)


def write_datasets(path: Path, datasets: Iterable[AcademyDataset]) -> None:
    """Write the list (sorted by id, ids unique) as JSON."""
    items = sorted(datasets, key=lambda d: d.id)
    ids = [d.id for d in items]
    if len(set(ids)) != len(ids):
        raise DatasetError("dataset ids repeat")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"format": FORMAT, "datasets": [d.to_dict() for d in items]}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def read_datasets(path: Path) -> dict[str, AcademyDataset]:
    """The datasets in a list file, by id."""
    if path.stat().st_size > MAX_DATASETS_BYTES:
        raise DatasetError(f"{path.name} is too large to be a dataset list")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DatasetError(f"{path.name} can't be read: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("datasets"), list):
        raise DatasetError(f"{path.name} is not a format-{FORMAT} dataset list")
    found: dict[str, AcademyDataset] = {}
    for item in data["datasets"]:
        dataset = AcademyDataset.from_dict(item)
        if dataset.id in found:
            raise DatasetError(f"dataset {dataset.id} appears twice")
        found[dataset.id] = dataset
    return found


def file_matches(path: Path, expected: DatasetFile) -> bool:
    """Whether a file on disk is that dataset file: size first (cheap), then SHA-256."""
    try:
        if path.stat().st_size != expected.size:
            return False
        digest = hashlib.sha256()
        with path.open("rb") as f:
            while chunk := f.read(_CHUNK):
                digest.update(chunk)
    except OSError:
        return False
    return digest.hexdigest() == expected.sha256


def missing_datasets(wanted: Iterable[str], datasets: dict[str, AcademyDataset]) -> list[str]:
    """The ids in ``wanted`` (a challenge's datasets, say) that the list doesn't have."""
    return [d for d in wanted if d not in datasets]

"""Check that a ``uv.lock`` pins every remote dependency by hash.

A hash-locked install (``uv sync``/``uv pip install`` with hashes required) only
protects a plugin's dependency set if the lockfile actually carries a hash for
every artifact that will be fetched from an index. This module is the shared
check both sides use: the release pipeline asserts a plugin's lock is
hash-complete before signing it, and the Hub refuses to provision a plugin venv
from a lock that isn't (flow secure-distribution plan, 1.6 / 4.5).

Only packages pulled from a registry or URL need hashes. The plugin itself and
the editable SDK (``source = { editable | virtual | directory | path }``), and
VCS pins (``git``), carry no index hash and are exempt.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

# Source kinds that are fetched from an index and therefore must be hash-pinned.
_REMOTE_SOURCE_KEYS = frozenset({"registry", "url"})


class LockfileError(Exception):
    """The lockfile is missing, unparseable, or not fully hash-pinned."""


def _package_is_hashed(package: dict) -> bool:
    sdist = package.get("sdist")
    sdist_hashed = isinstance(sdist, dict) and bool(sdist.get("hash"))

    wheels = package.get("wheels")
    if isinstance(wheels, list) and wheels:
        wheels_hashed = all(isinstance(w, dict) and bool(w.get("hash")) for w in wheels)
    else:
        wheels_hashed = False

    # A registry package ships an sdist, wheels, or both. It is safe only if
    # every artifact present carries a hash, and at least one is present.
    if isinstance(wheels, list) and wheels and not wheels_hashed:
        return False
    if isinstance(sdist, dict) and not sdist.get("hash"):
        return False
    return sdist_hashed or wheels_hashed


def lockfile_hash_gaps(uv_lock_path: Path) -> list[str]:
    """Return the names of remote-sourced packages that are not fully hash-pinned.

    An empty list means every index-fetched dependency carries a hash. Raises
    :class:`LockfileError` if the file is missing or not valid TOML.
    """
    path = Path(uv_lock_path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise LockfileError(f"Lockfile not found: {path}") from e
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise LockfileError(f"Could not read lockfile {path}: {e}") from e

    gaps = []
    for package in data.get("package", []):
        if not isinstance(package, dict):
            continue
        source = package.get("source")
        source_keys = set(source) if isinstance(source, dict) else set()
        # Only packages fetched from an index need hashes; local/editable/VCS
        # sources carry none and are exempt.
        if not (source_keys & _REMOTE_SOURCE_KEYS):
            continue
        if not _package_is_hashed(package):
            gaps.append(str(package.get("name", "<unnamed>")))
    return sorted(gaps)


def require_hash_locked(uv_lock_path: Path) -> None:
    """Raise :class:`LockfileError` unless every remote dependency is hash-pinned."""
    gaps = lockfile_hash_gaps(uv_lock_path)
    if gaps:
        raise LockfileError("Lockfile is not fully hash-pinned; these packages are missing hashes: " + ", ".join(gaps))

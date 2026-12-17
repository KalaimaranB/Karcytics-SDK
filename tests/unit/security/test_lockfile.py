"""Hash-lock validation of a uv.lock."""

import pytest

from karcytics_sdk.security.lockfile import (
    LockfileError,
    lockfile_hash_gaps,
    require_hash_locked,
)

_HASHED_REGISTRY_PKG = """
[[package]]
name = "annotated-types"
version = "0.8.0"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://x/annotated_types-0.8.0.tar.gz", hash = "sha256:aaa" }
wheels = [
    { url = "https://x/annotated_types-0.8.0-py3-none-any.whl", hash = "sha256:bbb" },
]
"""

# The plugin itself (virtual) and the editable SDK carry no index hash.
_LOCAL_PKGS = """
[[package]]
name = "flow-cytometry"
version = "1.0.0"
source = { virtual = "." }

[[package]]
name = "karcytics-sdk"
version = "3.3.13"
source = { editable = "../Karcytics-SDK" }
"""


def _write(tmp_path, body):
    p = tmp_path / "uv.lock"
    p.write_text(body, encoding="utf-8")
    return p


def test_fully_hashed_lock_has_no_gaps(tmp_path):
    path = _write(tmp_path, _HASHED_REGISTRY_PKG + _LOCAL_PKGS)
    assert lockfile_hash_gaps(path) == []
    require_hash_locked(path)  # does not raise


def test_local_and_editable_sources_are_exempt(tmp_path):
    """A virtual/editable source has no index hash and must not be flagged."""
    path = _write(tmp_path, _LOCAL_PKGS)
    assert lockfile_hash_gaps(path) == []


def test_registry_package_missing_all_hashes_is_a_gap(tmp_path):
    body = """
[[package]]
name = "sketchy"
version = "1.0.0"
source = { registry = "https://pypi.org/simple" }
wheels = [
    { url = "https://x/sketchy-1.0.0-py3-none-any.whl" },
]
"""
    path = _write(tmp_path, body)
    assert lockfile_hash_gaps(path) == ["sketchy"]
    with pytest.raises(LockfileError, match="sketchy"):
        require_hash_locked(path)


def test_registry_package_with_one_unhashed_wheel_is_a_gap(tmp_path):
    body = """
[[package]]
name = "partly"
version = "1.0.0"
source = { registry = "https://pypi.org/simple" }
wheels = [
    { url = "https://x/partly-1.0.0-py311.whl", hash = "sha256:aaa" },
    { url = "https://x/partly-1.0.0-py312.whl" },
]
"""
    path = _write(tmp_path, body)
    assert lockfile_hash_gaps(path) == ["partly"]


def test_sdist_only_hashed_is_ok(tmp_path):
    body = """
[[package]]
name = "sourcey"
version = "1.0.0"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://x/sourcey-1.0.0.tar.gz", hash = "sha256:aaa" }
"""
    path = _write(tmp_path, body)
    assert lockfile_hash_gaps(path) == []


def test_missing_file_raises(tmp_path):
    with pytest.raises(LockfileError, match="not found"):
        lockfile_hash_gaps(tmp_path / "nope.lock")


def test_bad_toml_raises(tmp_path):
    path = _write(tmp_path, "this is = = not toml [[[")
    with pytest.raises(LockfileError):
        lockfile_hash_gaps(path)

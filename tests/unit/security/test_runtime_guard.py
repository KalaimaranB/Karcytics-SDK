"""The per-process code-lock (v1 gate + v2 decrypt scaffold)."""

import pytest

from karcytics_sdk.security import runtime_guard as guard
from karcytics_sdk.security.entitlement import EntitlementClaims

CLAIMS = EntitlementClaims(
    plugin_id="flow_cytometry",
    install_id="install-abc-123",
    issued_at=1000,
    expires_at=1300,
    nonce="n",
)


@pytest.fixture(autouse=True)
def _reset_guard():
    """Guard state is process-global; keep tests isolated from each other."""
    guard.lock()
    guard.register_module_decryptor(None)  # type: ignore[arg-type]
    yield
    guard.lock()
    guard.register_module_decryptor(None)  # type: ignore[arg-type]


def test_starts_locked():
    assert guard.is_unlocked() is False
    with pytest.raises(guard.RuntimeLocked):
        guard.require_unlocked()


def test_unlock_then_require_returns_claims():
    guard.unlock(CLAIMS)
    assert guard.is_unlocked() is True
    assert guard.require_unlocked() is CLAIMS


def test_lock_returns_to_locked():
    guard.unlock(CLAIMS)
    guard.lock()
    assert guard.is_unlocked() is False
    with pytest.raises(guard.RuntimeLocked):
        guard.require_unlocked()


def test_require_unlocked_includes_context_in_message():
    with pytest.raises(guard.RuntimeLocked, match="my_module"):
        guard.require_unlocked(context="my_module")


def test_decrypt_requires_unlocked():
    with pytest.raises(guard.RuntimeLocked):
        guard.decrypt_locked_module("m", b"cipher")


def test_decrypt_without_registered_decryptor_is_locked_error():
    """v1 ships module bodies in the clear, so no decryptor is registered and
    the v2 decrypt path must refuse rather than silently return something.
    """
    guard.unlock(CLAIMS)
    with pytest.raises(guard.RuntimeLocked, match="v2"):
        guard.decrypt_locked_module("m", b"cipher")


def test_registered_decryptor_is_used_when_unlocked():
    guard.unlock(CLAIMS)
    guard.register_module_decryptor(lambda name, ct: b"plain:" + name.encode() + b":" + ct)
    assert guard.decrypt_locked_module("m", b"cipher") == b"plain:m:cipher"

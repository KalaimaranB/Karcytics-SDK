"""Launch-time security primitives shared by the Hub and a plugin process.

These are the building blocks a semi-compiled, token-gated plugin is built on
(flow secure-distribution plan, Phase 1):

- :mod:`karcytics_sdk.security.entitlement` — the Ed25519 launch token the Hub
  mints and the plugin verifies before it runs any of its own code.
- :mod:`karcytics_sdk.security.runtime_guard` — the per-process code-lock a
  protected (compiled) module checks so it refuses to run on a direct import
  that never went through a validated launch.
- :mod:`karcytics_sdk.security.lockfile` — the check that a ``uv.lock`` pins
  every remote dependency by hash, so a plugin's venv can be provisioned
  hash-locked.

Nothing here reaches into ``karcytics.*`` (the Hub package): a plugin runs in
its own process and may import only ``karcytics_sdk``.
"""

from karcytics_sdk.security.entitlement import (
    BadSignature,
    EntitlementClaims,
    EntitlementError,
    ExpiredToken,
    InstallMismatch,
    MalformedToken,
    PluginMismatch,
    mint_entitlement_token,
    verify_entitlement_token,
)
from karcytics_sdk.security.lockfile import (
    LockfileError,
    lockfile_hash_gaps,
    require_hash_locked,
)
from karcytics_sdk.security.runtime_guard import (
    RuntimeLocked,
    is_unlocked,
    lock,
    require_unlocked,
    unlock,
)

__all__ = [
    "BadSignature",
    "EntitlementClaims",
    "EntitlementError",
    "ExpiredToken",
    "InstallMismatch",
    "LockfileError",
    "MalformedToken",
    "PluginMismatch",
    "RuntimeLocked",
    "is_unlocked",
    "lock",
    "lockfile_hash_gaps",
    "mint_entitlement_token",
    "require_hash_locked",
    "require_unlocked",
    "unlock",
    "verify_entitlement_token",
]

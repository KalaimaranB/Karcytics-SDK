"""The per-process code-lock a protected (compiled) module checks before it runs.

A semi-compiled plugin ships its logic as compiled ``.so``/``.pyd`` modules. On
its own, a compiled module still imports and runs if someone lifts it out of the
Hub and imports it directly. The code-lock closes that: a protected module calls
:func:`require_unlocked` at the top of its entry points, and that raises unless
the process has been *unlocked* — which only happens after the plugin's launch
shim has verified a valid entitlement token
(:func:`karcytics_sdk.security.entitlement.verify_entitlement_token`) and called
:func:`unlock`.

**v1 (the POC that ships first)** is exactly this in-process gate: an unlocked
flag plus the verified claims, held for the life of the process. It raises the
cost of running protected code out of context, but a determined attacker who
controls the machine can patch it out — an acknowledged client-side ceiling (see
the plan's known limitations).

**v2 (later)** encrypts each protected module's body at rest and only decrypts it
with a key unwrapped from the (server-minted) token, so patching the flag out
isn't enough — there is nothing runnable until the real key arrives. The
:func:`register_module_decryptor` / :func:`decrypt_locked_module` hooks below are
the seam v2 plugs into; v1 ships module bodies in the clear and never calls them.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from karcytics_sdk.security.entitlement import EntitlementClaims


class RuntimeLocked(Exception):
    """A protected module was reached without the process being unlocked."""


_lock = threading.Lock()
_claims: EntitlementClaims | None = None
_module_decryptor: Callable[[str, bytes], bytes] | None = None


def unlock(claims: EntitlementClaims) -> None:
    """Arm the process as entitled, recording the verified launch-token claims.

    Call this once, from the plugin's launch shim, only after
    :func:`verify_entitlement_token` has returned successfully. Idempotent: a
    second call replaces the recorded claims (e.g. a re-launch within the same
    process).
    """
    global _claims
    with _lock:
        _claims = claims


def lock() -> None:
    """Clear the unlocked state. Mainly for tests and for re-locking on shutdown."""
    global _claims
    with _lock:
        _claims = None


def is_unlocked() -> bool:
    """Whether the process has been unlocked by a validated launch."""
    with _lock:
        return _claims is not None


def require_unlocked(context: str = "") -> EntitlementClaims:
    """Return the verified claims, or raise :class:`RuntimeLocked` if not unlocked.

    Protected modules call this at the top of their entry points. ``context`` is
    an optional label (e.g. the module or function name) included in the error to
    make an out-of-context import easy to spot in a log.
    """
    with _lock:
        if _claims is None:
            where = f" ({context})" if context else ""
            raise RuntimeLocked(
                f"This module is part of a licensed Karcytics plugin and cannot run "
                f"outside a validated plugin launch{where}."
            )
        return _claims


# --- v2 scaffold: encryption-at-rest of protected module bodies -------------
#
# Unused in v1 (module bodies ship in the clear). v2 registers a real decryptor
# that unwraps a key from the server-minted token and AEAD-decrypts the body.


def register_module_decryptor(fn: Callable[[str, bytes], bytes]) -> None:
    """Install the function v2 uses to decrypt a protected module body.

    ``fn(name, ciphertext) -> plaintext``. v1 never calls this; it exists so the
    loader seam is stable before the v2 crypto lands.
    """
    global _module_decryptor
    with _lock:
        _module_decryptor = fn


def decrypt_locked_module(name: str, ciphertext: bytes) -> bytes:
    """Decrypt an encrypted module body (v2), requiring the process be unlocked.

    Raises :class:`RuntimeLocked` if the process is not unlocked, or if no
    decryptor is registered — which is always the case under v1, where module
    bodies are not encrypted at rest and this path is never taken.
    """
    require_unlocked(context=f"decrypt:{name}")
    with _lock:
        decryptor = _module_decryptor
    if decryptor is None:
        raise RuntimeLocked(
            f"No module decryptor is registered; cannot decrypt '{name}'. "
            "Encryption-at-rest of protected modules is a v2 capability."
        )
    return decryptor(name, ciphertext)

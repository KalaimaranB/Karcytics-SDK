"""The Ed25519 launch token the Hub mints and a plugin verifies at startup.

The Hub mints a short-lived token bound to one plugin and one install, signs it
with its launch private key, and hands it to the plugin process (over the spawn
stdin frame). Before the plugin runs any of its own code it verifies the token
against an **embedded public key** — so a plugin binary lifted onto another
machine, or started outside the Hub, has no valid token and refuses to run.

This covers the first two runtime guards from the plan's diagram:

- **G1** signature valid under the embedded public key, and
- **G2** the token names *this* install and has not expired (plus a nonce, so a
  captured token is at least identifiable; true server-side replay defeat is a
  v2 concern — see the plan's known limitations).

The token also says which **edition** the Hub is running: ``"full"`` under a
licence, or ``"learner"`` under the built-in student licence, where a plugin
opens only Karcytics' published teaching data. A token that names no edition, or
one this SDK doesn't know, reads as ``"learner"``: a token never grants more than
it says.

Token wire format (compact, URL-safe, no new dependencies beyond ``cryptography``
which the SDK already requires)::

    base64url(canonical_json_payload) "." base64url(ed25519_signature)

The payload is canonical JSON (sorted keys, no whitespace) so the exact bytes
that were signed can be reproduced on the verifying side byte-for-byte.
"""

from __future__ import annotations

import base64
import json
import secrets
import time
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ed25519

TOKEN_VERSION = 1

#: Default lifetime of a minted token. A launch token only has to live long
#: enough to start the plugin, so it is deliberately short.
DEFAULT_TTL_SECONDS = 300
_TOKEN_PARTS = 2  # "<payload>.<signature>"

#: Every feature, under a licence.
EDITION_FULL = "full"
#: The built-in student licence: a plugin opens only Karcytics' published teaching data.
EDITION_LEARNER = "learner"
EDITIONS = (EDITION_FULL, EDITION_LEARNER)


class EntitlementError(Exception):
    """Base class for every reason a launch token is refused."""


class MalformedToken(EntitlementError):
    """The token is not two base64url parts, or its payload is not valid JSON."""


class BadSignature(EntitlementError):
    """The signature does not verify under the given public key."""


class PluginMismatch(EntitlementError):
    """The token was minted for a different plugin id."""


class InstallMismatch(EntitlementError):
    """The token was minted for a different install id."""


class ExpiredToken(EntitlementError):
    """The token's expiry is in the past (allowing for leeway)."""


@dataclass(frozen=True)
class EntitlementClaims:
    """The verified contents of a launch token."""

    plugin_id: str
    install_id: str
    issued_at: int
    expires_at: int
    nonce: str
    version: int = TOKEN_VERSION
    edition: str = EDITION_LEARNER


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    # Translate url-safe alphabet and validate strictly, so a token with
    # non-alphabet characters is a MalformedToken rather than being silently
    # scrubbed down to whatever happens to be left (the default decoder ignores
    # stray characters, which would misclassify garbage as a bad signature).
    translated = (text + pad).replace("-", "+").replace("_", "/")
    try:
        # binascii.Error (raised on bad base64) is a subclass of ValueError.
        return base64.b64decode(translated, validate=True)
    except ValueError as e:
        raise MalformedToken(f"Not valid base64url: {e}") from e


def _canonical_payload(claims: EntitlementClaims) -> bytes:
    payload = {
        "v": claims.version,
        "plugin_id": claims.plugin_id,
        "install_id": claims.install_id,
        "iat": claims.issued_at,
        "exp": claims.expires_at,
        "nonce": claims.nonce,
        "edition": claims.edition,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def mint_entitlement_token(  # noqa: PLR0913  (keyword-only claims, clearer named than a dict)
    private_key: ed25519.Ed25519PrivateKey,
    *,
    plugin_id: str,
    install_id: str,
    edition: str = EDITION_LEARNER,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    nonce: str | None = None,
    now: int | None = None,
) -> str:
    """Mint a signed launch token for one plugin on one install.

    Called on the Hub side with the launch private key. ``edition`` is one of
    :data:`EDITIONS`; it defaults to the learner edition, so only a Hub that
    says ``"full"`` grants it. ``ttl_seconds`` sets how long the token stays
    valid; ``nonce`` defaults to a fresh random value.
    """
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    if edition not in EDITIONS:
        raise ValueError(f"edition must be one of {EDITIONS}, not {edition!r}")
    issued_at = int(now if now is not None else time.time())
    claims = EntitlementClaims(
        plugin_id=plugin_id,
        install_id=install_id,
        issued_at=issued_at,
        expires_at=issued_at + ttl_seconds,
        nonce=nonce if nonce is not None else secrets.token_hex(16),
        edition=edition,
    )
    payload = _canonical_payload(claims)
    signature = private_key.sign(payload)
    return f"{_b64url_encode(payload)}.{_b64url_encode(signature)}"


def _edition(value: object) -> str:
    """A signed token's edition; one that names none, or an unknown one, is the learner's."""
    return EDITION_FULL if value == EDITION_FULL else EDITION_LEARNER


def _coerce_public_key(public_key: ed25519.Ed25519PublicKey | bytes) -> ed25519.Ed25519PublicKey:
    if isinstance(public_key, ed25519.Ed25519PublicKey):
        return public_key
    # Raw 32-byte Ed25519 public key — the form a compiled plugin embeds.
    return ed25519.Ed25519PublicKey.from_public_bytes(public_key)


def verify_entitlement_token(  # noqa: PLR0913  (keyword-only claims, clearer named than a dict)
    token: str,
    public_key: ed25519.Ed25519PublicKey | bytes,
    *,
    plugin_id: str,
    install_id: str,
    now: int | None = None,
    leeway_seconds: int = 0,
) -> EntitlementClaims:
    """Verify a launch token and return its claims, or raise an ``EntitlementError``.

    Called on the plugin side with the embedded public key. Checks, in order:
    the token is well formed (``MalformedToken``), the signature is valid
    (``BadSignature``), it was minted for this ``plugin_id`` (``PluginMismatch``)
    and this ``install_id`` (``InstallMismatch``), and it has not expired
    (``ExpiredToken``). ``leeway_seconds`` tolerates small clock differences.
    The claims' ``edition`` is ``"full"`` only when the signed payload says so.
    """
    key = _coerce_public_key(public_key)

    parts = token.split(".")
    if len(parts) != _TOKEN_PARTS or not parts[0] or not parts[1]:
        raise MalformedToken("Token must be '<payload>.<signature>'.")
    payload_bytes = _b64url_decode(parts[0])
    signature = _b64url_decode(parts[1])

    try:
        key.verify(signature, payload_bytes)
    except InvalidSignature as e:
        raise BadSignature("Launch token signature is not valid.") from e

    try:
        # UnicodeDecodeError is a subclass of ValueError.
        data = json.loads(payload_bytes.decode("utf-8"))
    except ValueError as e:
        raise MalformedToken(f"Token payload is not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise MalformedToken("Token payload is not an object.")

    try:
        claims = EntitlementClaims(
            plugin_id=str(data["plugin_id"]),
            install_id=str(data["install_id"]),
            issued_at=int(data["iat"]),
            expires_at=int(data["exp"]),
            nonce=str(data["nonce"]),
            version=int(data.get("v", TOKEN_VERSION)),
            edition=_edition(data.get("edition")),
        )
    except (KeyError, TypeError, ValueError) as e:
        raise MalformedToken(f"Token payload is missing or has a bad field: {e}") from e

    # The checks below run only after the signature has verified, so their
    # messages never leak anything an attacker could use to forge a token.
    if claims.plugin_id != plugin_id:
        raise PluginMismatch(f"Token is for plugin '{claims.plugin_id}', not '{plugin_id}'.")
    if claims.install_id != install_id:
        raise InstallMismatch("Token was minted for a different install.")
    current = int(now if now is not None else time.time())
    if current > claims.expires_at + max(0, leeway_seconds):
        raise ExpiredToken("Launch token has expired.")

    return claims

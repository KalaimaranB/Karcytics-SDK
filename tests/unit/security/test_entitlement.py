"""Reject matrix for the Ed25519 launch token (mint/verify)."""

import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from karcytics_sdk.security.entitlement import (
    BadSignature,
    EntitlementClaims,
    ExpiredToken,
    InstallMismatch,
    MalformedToken,
    PluginMismatch,
    mint_entitlement_token,
    verify_entitlement_token,
)

PLUGIN = "flow_cytometry"
INSTALL = "install-abc-123"


@pytest.fixture
def keypair():
    priv = ed25519.Ed25519PrivateKey.generate()
    return priv, priv.public_key()


def _mint(priv, **overrides):
    kwargs = {"plugin_id": PLUGIN, "install_id": INSTALL, "ttl_seconds": 300}
    kwargs.update(overrides)
    return mint_entitlement_token(priv, **kwargs)


def test_round_trip_returns_claims(keypair):
    priv, pub = keypair
    token = _mint(priv, nonce="fixed-nonce")
    claims = verify_entitlement_token(token, pub, plugin_id=PLUGIN, install_id=INSTALL)
    assert isinstance(claims, EntitlementClaims)
    assert claims.plugin_id == PLUGIN
    assert claims.install_id == INSTALL
    assert claims.nonce == "fixed-nonce"
    assert claims.expires_at == claims.issued_at + 300


def test_verify_accepts_raw_public_key_bytes(keypair):
    """A compiled plugin embeds the raw 32-byte public key, not a key object."""
    priv, pub = keypair
    raw = pub.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    token = _mint(priv)
    claims = verify_entitlement_token(token, raw, plugin_id=PLUGIN, install_id=INSTALL)
    assert claims.plugin_id == PLUGIN


def test_wrong_key_is_bad_signature(keypair):
    priv, _ = keypair
    other_pub = ed25519.Ed25519PrivateKey.generate().public_key()
    token = _mint(priv)
    with pytest.raises(BadSignature):
        verify_entitlement_token(token, other_pub, plugin_id=PLUGIN, install_id=INSTALL)


def test_tampered_payload_is_bad_signature(keypair):
    priv, pub = keypair
    token = _mint(priv)
    payload_b64, sig_b64 = token.split(".")
    # Flip the last character of the payload so it decodes but no longer matches
    # the signature.
    flipped = "A" if payload_b64[-1] != "A" else "B"
    tampered = payload_b64[:-1] + flipped + "." + sig_b64
    with pytest.raises((BadSignature, MalformedToken)):
        verify_entitlement_token(tampered, pub, plugin_id=PLUGIN, install_id=INSTALL)


def test_plugin_mismatch(keypair):
    priv, pub = keypair
    token = _mint(priv)
    with pytest.raises(PluginMismatch):
        verify_entitlement_token(token, pub, plugin_id="other_plugin", install_id=INSTALL)


def test_install_mismatch(keypair):
    priv, pub = keypair
    token = _mint(priv)
    with pytest.raises(InstallMismatch):
        verify_entitlement_token(token, pub, plugin_id=PLUGIN, install_id="other-install")


def test_expired(keypair):
    priv, pub = keypair
    past = int(time.time()) - 10_000
    token = _mint(priv, now=past)  # issued and expiring far in the past
    with pytest.raises(ExpiredToken):
        verify_entitlement_token(token, pub, plugin_id=PLUGIN, install_id=INSTALL)


def test_leeway_tolerates_small_overrun(keypair):
    priv, pub = keypair
    now = int(time.time())
    token = mint_entitlement_token(priv, plugin_id=PLUGIN, install_id=INSTALL, ttl_seconds=1, now=now)
    # 3 s past expiry, but within 10 s of leeway.
    claims = verify_entitlement_token(token, pub, plugin_id=PLUGIN, install_id=INSTALL, now=now + 4, leeway_seconds=10)
    assert claims.plugin_id == PLUGIN


@pytest.mark.parametrize(
    "bad",
    ["", "no-dot", "only.", ".only", "a.b.c", "!!!.$$$", "a." + "b" * 4],
)
def test_malformed_tokens(keypair, bad):
    _priv, pub = keypair
    with pytest.raises(MalformedToken):
        verify_entitlement_token(bad, pub, plugin_id=PLUGIN, install_id=INSTALL)


def test_mint_rejects_nonpositive_ttl(keypair):
    priv, _ = keypair
    with pytest.raises(ValueError, match="ttl_seconds"):
        _mint(priv, ttl_seconds=0)

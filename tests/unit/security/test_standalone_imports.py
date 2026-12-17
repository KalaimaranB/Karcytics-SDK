"""The security + trust code must run inside a plugin's own .venv.

A plugin process may import only ``karcytics_sdk`` — never the Hub package
``karcytics.*``. The launch-token verify, the runtime guard and the
TrustManager all run inside the plugin process (the TrustManager re-hashes the
plugin's own files there), so a stray ``import karcytics`` would make a plugin
venv depend on the Hub and break at runtime. This guards that boundary
statically (flow secure-distribution plan, 1.5).
"""

import re
from pathlib import Path

import karcytics_sdk.security as security_pkg
from karcytics_sdk.host import trust_manager

# `karcytics` not followed by `_sdk` — i.e. the Hub package, not the SDK.
_FORBIDDEN = re.compile(r"(?m)^\s*(?:from|import)\s+karcytics(?!_sdk)\b")


def _security_sources():
    pkg_dir = Path(security_pkg.__file__).parent
    return sorted(pkg_dir.glob("*.py"))


def test_no_hub_imports_in_security_and_trust():
    files = [Path(trust_manager.__file__), *_security_sources()]
    offenders = {}
    for f in files:
        hits = _FORBIDDEN.findall(f.read_text(encoding="utf-8"))
        if hits:
            offenders[f.name] = hits
    assert not offenders, f"Hub (karcytics.*) imports found in plugin-side code: {offenders}"

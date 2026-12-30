"""The environment a plugin's process starts with."""

from __future__ import annotations

import os
from pathlib import Path

from karcytics_sdk.security.launch import LAUNCH_FRAME_ENV

# A PyInstaller-frozen Hub sets these so its own bootloader can find the Qt/
# Python libraries bundled inside the .app — but a plugin worker is a
# completely separate interpreter with its own venv and its own real PySide6
# install. Inheriting them unmodified via os.environ.copy() makes the
# child's dynamic linker load the Hub's bundled Qt frameworks *alongside*
# the venv's own, producing objc class collisions and a fatal
# "Could not load the Qt platform plugin" once the worker touches any Qt
# API (see docs/internal/26 — the UI daemon does this, the analysis daemon
# currently doesn't, which is why only the former ever surfaced this).
_FROZEN_ENV_VARS_TO_STRIP = (
    "DYLD_LIBRARY_PATH",
    "DYLD_FRAMEWORK_PATH",
    "DYLD_INSERT_LIBRARIES",
    "LD_LIBRARY_PATH",
    "QT_PLUGIN_PATH",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "QML2_IMPORT_PATH",
    "QML_IMPORT_PATH",
    "PYTHONHOME",
)


def build_worker_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build the environment for a plugin worker subprocess.

    Starts from a copy of the current process's environment with the
    frozen-Hub-specific variables above stripped, so a worker process
    running its own venv's Python never picks up the Hub's bundled Qt/
    library search paths.
    """
    env = os.environ.copy()
    for var in _FROZEN_ENV_VARS_TO_STRIP:
        env.pop(var, None)
    # Set again by the caller only when it really sends a token frame: a child
    # told to expect one that never comes would block reading stdin.
    env.pop(LAUNCH_FRAME_ENV, None)
    if extra:
        env.update(extra)
    return env


def cache_env(plugin_id: str) -> dict[str, str]:
    """Where a plugin's process keeps compiled code: outside the plugin's own folder.

    Python and numba would otherwise run what they find in the folder's
    ``__pycache__``. That can't be signed, so a file planted there would run
    unchecked. What the user has set for either stays.
    """
    folder = Path.home() / ".karcytics" / "compiled" / plugin_id
    wanted = {"PYTHONPYCACHEPREFIX": folder / "python", "NUMBA_CACHE_DIR": folder / "numba"}
    return {name: str(path) for name, path in wanted.items() if not os.environ.get(name)}

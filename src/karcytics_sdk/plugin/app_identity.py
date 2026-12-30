"""How a process that isn't a real app bundle shows its own name and icon to the system."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Any


def patch_macos_bundle_name(display_name: str, logger: Any) -> None:
    """Make macOS's native menu bar show `display_name` instead of the
    literal name of whatever bare Python process is running.

    A public SDK helper — not just for isolated plugins. Any process that
    isn't a real `.app` bundle hits this: every isolated plugin runs as a
    bare `python3 ui_daemon.py` subprocess (see `daemon.py`'s
    `PluginUIDaemon._start_process`), and so does the Hub itself in dev mode
    (`karcytics` console script / `python -m karcytics` — see
    `karcytics.__main__`'s `KarcyticsApp.__init__`; a PyInstaller-frozen
    build is the one case that's already a real bundle and doesn't need
    this). None of these have an `Info.plist` for macOS to read a
    `CFBundleName` from, so Cocoa falls back to the running executable's own
    name for the bold title of the native application menu, while Qt's
    Cocoa integration separately derives the "Hide "/"Quit " menu item text
    from `QCoreApplication::applicationName()` (which itself defaults to
    the script's basename when unset) — hence a user seeing something like
    mismatched "python3" / "ui_daemon.py" text without this.
    Patching `NSBundle.mainBundle()`'s own info dictionary before
    `QApplication` spins up Cocoa's application menu is the standard
    workaround for this (used by e.g. the `rumps` menu-bar-app library) —
    it makes `[[NSRunningApplication currentApplication] localizedName]`
    (what the WindowServer actually renders as the bold title) resolve to
    `display_name` instead of falling through to the executable name.

    Best-effort and macOS-only: `pyobjc-framework-cocoa` is a
    `sys_platform == 'darwin'`-only dependency (see the SDK's
    pyproject.toml), so this silently no-ops everywhere else, and any
    failure here (an unsupported pyobjc version, an already-frozen
    dictionary) degrades to the pre-existing generic title rather than
    taking the calling process down over cosmetics.
    """
    if sys.platform != "darwin":
        return
    try:
        from Foundation import NSBundle  # karcytics: allow KS360 - installed on macOS only

        info = NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = display_name
            info["CFBundleDisplayName"] = display_name
    except Exception:
        logger.debug(
            "Could not patch macOS bundle name for the menu bar; falling back to the default process name.",
            extra={"log_event": "macos_bundle_name_patch_failed"},
        )


def set_windows_app_user_model_id(app_id: str, logger: Any) -> None:
    """Give this process its own Windows taskbar identity, so the taskbar
    shows the icon set via `QApplication.setWindowIcon` instead of the
    running executable's.

    Windows' counterpart to `patch_macos_bundle_name`, for the same set of
    processes: every isolated plugin runs under its `.venv`'s bare
    `python.exe`, and so does the Hub in dev mode. Without an explicit
    AppUserModelID, the taskbar groups each of their windows under
    `python.exe` and shows Python's icon (or a generic one) for the button,
    whatever `setWindowIcon` was given. Setting one makes the shell treat the
    process as its own app and take the button's icon from the window. A
    frozen `Karcytics.exe` already has its icon embedded, but setting this
    there too is harmless.

    Must run before the process creates its first window. Best-effort and
    Windows-only: silently no-ops elsewhere, and a failure leaves the
    taskbar as it was rather than taking the process down over cosmetics.
    """
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except Exception:
        logger.debug(
            "Could not set the Windows AppUserModelID; the taskbar may show the generic Python icon.",
            extra={"log_event": "windows_app_id_failed"},
        )


def resolve_app_icon_path(icon_path: str | Path | None) -> Path | None:
    """Pick this window's icon: the plugin's own if it provided one and it
    exists, else the Hub's default icon (see `PluginUIDaemon
    .set_default_icon_path`, threaded through via `KARCYTICS_CORE_ICON_PATH`
    — set once by the Hub, at `core_services_bootstrap.start_core_services`),
    else `None` if neither resolves to a real file.
    """
    candidate = Path(icon_path) if icon_path else None
    if candidate is None or not candidate.exists():
        fallback = os.environ.get("KARCYTICS_CORE_ICON_PATH")
        candidate = Path(fallback) if fallback else None
    return candidate if candidate is not None and candidate.exists() else None

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

`karcytics-sdk` — the shared package (`src/karcytics_sdk`) that both the Hub app (`Karcytics` repo) and every plugin depend on. It's the *only* thing a plugin is allowed to import from outside its own code; a compliant plugin never imports `karcytics.*` from the Hub. Versioned and released independently of the Hub (currently consumed via an editable local path from the Hub's `pyproject.toml`).

See `../Karcytics/ECOSYSTEM.md` for the full map of all 7 Karcytics repos and their relationships.

> **README caveat:** the root `README.md`'s plugin example (`KarcyticsPlugin` interface + `manifest.json` with `entrypoint`) is stale — it predates the current contract and doesn't match the code. The real contract: a plugin subclasses `karcytics_sdk.plugin.base.PluginBase` (a `QWidget`), and its `pyproject.toml` declares `[tool.karcytics.plugin] entry_point = "module:function"` returning a `PluginBase` instance. See the Hub repo's `docs/internal/15_ModuleManager_and_PluginContract.md` and `16_PluginBase_and_SDK_Contract.md` for the verified, current version — trust those over this repo's own README/docs if they disagree.

## Commands

```bash
uv run pytest tests/ -q                          # full suite (coverage gate: --cov-fail-under=20)
uv run pytest tests/unit/plugin/test_x.py -q     # single test file
uv run ruff check src tests --fix
uv run ruff format src tests
uv run mypy src
```

Pre-commit runs ruff (lint + format), mypy, and license compliance automatically — don't pre-run the full suite before committing, just the tests for what you touched. Tests use a single persistent headless `QApplication` fixture (`tests/conftest.py`); widgets are never `.show()`n.

## Structure

- `src/karcytics_sdk/plugin/` — author-facing: `base.py` (`PluginBase`), `analysis.py` (`AnalysisBase`/`AnalysisRunnable`/`AnalysisWorker` — pure, UI-free compute), `state.py` (`PluginState` dataclasses, deep-copied into the engine to keep it isolated from live UI edits), `events.py` (`CentralEventBus`), `rendering/` (Matplotlib canvas + render pipeline).
- `src/karcytics_sdk/host/` — Hub-facing: `core_services.py`, `trust_manager.py`/`trust_path.py`/`trust_storage.py`/`trust_overrides.py` (Ed25519 signature verification), `module_status_widget.py`, `marketplace_cache.py`.
- `src/karcytics_sdk/interfaces/` — Protocols implemented by the Hub and consumed by plugins: `ITaskScheduler`, `IEventBus`, `ILogger`, `ICrashReporter`.
- `src/karcytics_sdk/cli/commands/` — the `karcytics-sdk` CLI: `scaffold` (new plugin), `security` (signing/identity), `migrate`, `diagnostics`.
- `src/karcytics_sdk/evaluator/` — the static conformance checker behind `karcytics-sdk doctor`: `registry.py` (every rule), `org_rules.py` (KS1xx: layout/CI/tooling), `functional_rules.py` (KS2xx: one AST pass per file), `catalog.py` (which Qt classes have an SDK equivalent). It only reads the target repo, never imports it. See `docs/Doctor.md`.
- `src/karcytics_sdk/testing/` — test helpers exported for *plugin repos* to use in their own test suites.

## Qt binding

The SDK is PySide6 only (LGPL; PyQt6 is GPL and incompatible with our license — see Hub issue #134). Never import PyQt6. Five PySide6 behaviours differ from PyQt6 in ways tests don't always catch:

- That same kind of slot is also delivered *through the sender*: if the sender is destroyed before the queued call runs, the slot is silently dropped. Never let an object be destroyed from inside a slot of its own signal while other slots may still be queued — hold it for one more event-loop turn (see the task scheduler's `_cleanup`/`_release`), and don't connect `deleteLater` to that signal. This is what left the flow canvas stuck on "Rendering…".
- Declare a signal that carries a dict as `Signal(object)`, never `Signal(dict)`: PySide6 converts `dict` to a `QVariantMap` and silently drops non-string keys. `karcytics-sdk doctor` flags this as KS204.
- A slot that is not a bound method of a `QObject` (a lambda, `functools.partial`, plain function) runs on the **sender's** thread, not the connecting thread. For a `QObject` worker moved to a `QThread`, connect its signals to bound methods of a GUI-thread `QObject`, never to a lambda that touches widgets. Signals declared on a `QThread` subclass itself are unaffected (the thread object lives on the GUI thread).
- Use `shiboken6.isValid(obj)` to check a Qt object is still alive (the inverse of PyQt's `sip.isdeleted`).
- PySide6's type stubs omit `Optional` on arguments Qt accepts `None` for (`setParentItem(None)`, `setGraphicsEffect(None)`); those calls carry `# type: ignore[arg-type]`.

## Key architectural pattern

Every plugin panel splits into a `PluginBase` (QWidget, all UI/signals) and an `AnalysisBase` subclass (pure compute, no Qt imports) — the engine takes a frozen `PluginState` snapshot rather than reading live widget state, so it's thread-safe and independently unit-testable/headless-runnable. Don't put computation directly in a `PluginBase` method; put it in the paired `AnalysisBase`.

Theming: a plugin always runs in its own process, so plugin-only code imports `Colors`/`Fonts`/`theme_manager` from `plugin/theme_fallback.py` (the Hub pushes its live colours there). SDK widgets the Hub also shows in its own windows (`plugin/components.py`) call `theme_fallback.resolve_theme()`, which returns the Hub's real theme inside the Hub's process. Never import `karcytics.*` directly: the SDK must not depend on the Hub (the doctor's KS201).

See `docs/Architectural_Design.md` for the fuller rationale (decoupled UI/engine boundary, headless Qt testing setup, RAII cleanup for worker threads).

"""A matplotlib canvas base class with an async data layer and a cheap overlay layer.

Generalizes a pattern already proven out inside the flow-cytometry plugin
(a "data layer" vs "gate overlay layer" split, with `copy_from_bbox`-based
blitting for the cheap layer) into a reusable SDK base class wired to the
`pipeline` module's compute/rasterize split:

- The **data layer** is expensive and asynchronous: `request_data_redraw()`
  debounces, then submits a `RenderComputeStage` through an `ITaskScheduler`
  so the compute runs off the Qt main thread. When it finishes, the result
  is rasterized under a `RasterLock` and applied to the canvas.
- The **overlay layer** is cheap and synchronous: `draw_overlay_artists_blit()`
  restores the cached data-layer bitmap and blits a handful of artists
  (e.g. a gate being dragged) on top, with no compute stage involved.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import shiboken6
from PySide6.QtCore import QTimer, Signal

from .lock import MPL_RASTER_LOCK, RasterLock


def _mpl_canvas_base() -> type:
    """Lazily import and return ``FigureCanvasQTAgg``.

    Deferred so that plugins that never use ``LayeredMatplotlibCanvas``
    are not forced to have ``matplotlib`` installed in their venv.
    """
    from matplotlib.backends.backend_qtagg import (
        FigureCanvasQTAgg,
    )

    return FigureCanvasQTAgg


if TYPE_CHECKING:
    from collections.abc import Iterable

    from matplotlib.artist import Artist
    from matplotlib.figure import Figure

    from karcytics_sdk.interfaces.i_crash_reporter import ICrashReporter
    from karcytics_sdk.interfaces.i_task_scheduler import ITaskScheduler

    from ..state import PluginState
    from .pipeline import RasterizeStage, RenderComputeStage

logger = logging.getLogger(__name__)


class _LockedPaint:
    """Paint and draw under a non-blocking `RasterLock` acquire, retrying while a render holds it.

    A retry runs from a QTimer callback: if the canvas was destroyed while it
    was queued (replaced by a new plot, its window closed), touching the C++
    widget would crash natively rather than raise, so each retry first checks
    the canvas is still alive.

    Deliberately not wired to a crash reporter: Qt paints on its own schedule
    (show/resize/focus churn), so failures here are largely Qt lifecycle noise
    rather than render bugs; those are caught at their source.
    """

    raster_lock: RasterLock

    def paintEvent(self, event: Any) -> None:
        _base_paint = super().paintEvent  # type: ignore[misc]  # the canvas base, after this mixin
        self.raster_lock.try_run(lambda: _base_paint(event), self._retry_update)

    def draw_idle(self) -> None:
        """Hidden, only note that a draw is due: the paint when it is shown draws it once."""
        if self.isVisible():  # type: ignore[attr-defined]  # a QWidget, after this mixin
            super().draw_idle()  # type: ignore[misc]  # the canvas base, after this mixin
        else:
            self._draw_pending = True  # matplotlib's flag; its paintEvent acts on it

    def draw(self) -> None:
        self.raster_lock.try_run(self._draw_now, self._retry_draw)

    def finish_frame(self) -> None:
        """Show the frame as it is now: artists were painted straight onto it, so the redraw
        that adding them asked for isn't needed.
        """
        self._draw_pending = False
        self.update()  # type: ignore[attr-defined]  # a QWidget, after this mixin

    def _draw_now(self) -> None:
        try:
            super().draw()  # type: ignore[misc]  # the canvas base, after this mixin
            self._draw_pending = False  # this frame has all an earlier draw_idle() was for
        except RuntimeError as exc:
            # FreeType's FT_Render_Glyph overflows when extreme axis limits or
            # DPI push a glyph past its raster buffer. The canvas keeps its
            # last frame until the limits recover: a warning, not a crash.
            logger.warning("Canvas draw failed (FT_Render_Glyph or similar): %s", exc)

    def _retry_update(self) -> None:
        if shiboken6.isValid(self):
            self.update()  # type: ignore[attr-defined]  # a QWidget, after this mixin

    def _retry_draw(self) -> None:
        if shiboken6.isValid(self):
            self.draw()


class LayeredMatplotlibCanvas(_LockedPaint, _mpl_canvas_base()):  # type: ignore[misc]  # matplotlib is imported lazily (optional)
    """`FigureCanvasQTAgg` base class with a debounced async data layer and a cheap overlay layer.

    `raster_lock` defaults to the shared `MPL_RASTER_LOCK` singleton and
    `task_scheduler` defaults to `runtime_services.task_scheduler` — both
    overridable at construction so tests can inject a synchronous fake
    scheduler and a private lock instead of the process-wide ones.
    """

    data_layer_started = Signal()
    data_layer_finished = Signal()
    data_layer_failed = Signal(str)

    def __init__(  # noqa: PLR0913, PLR0917 - a small DI-style constructor; each param is a distinct collaborator, not a group that bundles cleanly
        self,
        figure: Figure,
        raster_lock: RasterLock | None = None,
        task_scheduler: ITaskScheduler | None = None,
        parent: Any = None,
        crash_reporter: ICrashReporter | None = None,
        plugin_id: str | None = None,
    ) -> None:
        super().__init__(figure)
        if parent is not None:
            self.setParent(parent)

        self.raster_lock = raster_lock or MPL_RASTER_LOCK
        self._task_scheduler = task_scheduler
        self._crash_reporter = crash_reporter
        self._plugin_id = plugin_id

        self._compute_stage: RenderComputeStage | None = None
        self._rasterize_stage: RasterizeStage | None = None
        self._pending_state: PluginState | None = None
        self._generation = 0
        self._bitmap_cache: Any = None

        self._redraw_timer = QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.timeout.connect(self._submit_data_layer)

    # ── Data layer ──────────────────────────────────────────────────

    def set_compute_stage(self, stage: RenderComputeStage) -> None:
        """Set the (expensive, off-thread) compute stage for the data layer."""
        self._compute_stage = stage

    def set_rasterize_stage(self, stage: RasterizeStage) -> None:
        """Set the (short, lock-held) rasterize stage for the data layer."""
        self._rasterize_stage = stage

    def request_data_redraw(self, state: PluginState | None = None, debounce_ms: int = 50) -> None:
        """Schedule a data-layer recompute+redraw, debounced by `debounce_ms`.

        Rapid successive calls (e.g. a slider being dragged) collapse into a
        single compute submission once the debounce window elapses. Requires
        `set_compute_stage()`/`set_rasterize_stage()` to have been called
        first.
        """
        if self._compute_stage is None or self._rasterize_stage is None:
            raise RuntimeError(
                "LayeredMatplotlibCanvas.request_data_redraw() requires set_compute_stage() "
                "and set_rasterize_stage() to be called first."
            )
        self._pending_state = state
        self._redraw_timer.start(debounce_ms)

    def _submit_data_layer(self) -> None:
        # request_data_redraw() already refused to schedule this timer
        # without both stages set; asserting here (rather than trusting
        # that invariant silently) also satisfies the type checker across
        # the timer-callback boundary.
        assert self._compute_stage is not None
        assert self._rasterize_stage is not None

        scheduler = self._task_scheduler
        if scheduler is None:
            from ..runtime_services import task_scheduler as default_scheduler

            scheduler = default_scheduler

        self._generation += 1
        generation = self._generation
        self.data_layer_started.emit()

        worker = scheduler.submit(self._compute_stage, self._pending_state)
        worker.finished.connect(lambda results, g=generation: self._on_compute_finished(g, results))
        worker.error.connect(lambda message, g=generation: self._on_compute_failed(g, message))

    def _on_compute_finished(self, generation: int, results: dict[str, Any]) -> None:
        # The lambda slots above outlive the canvas: a worker finishing after
        # the canvas is deleted (a plot closed mid-render) still calls here.
        if not shiboken6.isValid(self) or generation != self._generation:
            return  # Deleted, or superseded by a newer request.
        self._apply_data_layer(results["render_data"])
        self.data_layer_finished.emit()

    def _on_compute_failed(self, generation: int, message: str) -> None:
        if not shiboken6.isValid(self) or generation != self._generation:
            return
        logger.error("Data layer compute failed: %s", message)
        if self._crash_reporter is not None:
            self._crash_reporter.report_error(
                f"Data layer compute failed: {message}",
                exception=None,
                plugin_id=self._plugin_id,
                fatal=False,
            )
        self.data_layer_failed.emit(message)

    def _apply_data_layer(self, render_data: Any) -> None:
        _base_draw = super().draw  # captured here where super() has __class__ context

        def _draw() -> None:
            if not shiboken6.isValid(self):
                return  # Deleted while this draw waited for the raster lock.
            stage = self._rasterize_stage
            if stage is None:
                return  # set_rasterize_stage() was never called; nothing to draw with
            ax = self.figure.gca()
            ax.clear()
            stage.rasterize(ax, render_data)
            _base_draw()
            self._bitmap_cache = self.copy_from_bbox(self.figure.bbox)

        self.raster_lock.try_run(
            _draw,
            lambda: self._apply_data_layer(render_data),
            crash_reporter=self._crash_reporter,
            plugin_id=self._plugin_id,
        )

    # ── Overlay layer ───────────────────────────────────────────────

    def request_overlay_redraw(self) -> None:
        """Re-blit the cached data-layer bitmap with no additional artists."""
        self.draw_overlay_artists_blit([])

    def draw_overlay_artists_blit(self, artists: Iterable[Artist]) -> None:
        """Restore the cached data-layer bitmap and blit `artists` on top.

        Cheap and synchronous — never submits to `task_scheduler` and never
        triggers a data-layer recompute. `artists` is materialized to a list
        up front so a lazily-evaluated iterable isn't silently exhausted
        or re-evaluated differently across a lock-busy retry.
        """
        artists = list(artists)

        def _blit() -> None:
            if self._bitmap_cache is None:
                return
            self.restore_region(self._bitmap_cache)
            ax = self.figure.gca()
            for artist in artists:
                ax.draw_artist(artist)
            self.blit(ax.bbox)

        self.raster_lock.try_run(
            _blit,
            lambda: self.draw_overlay_artists_blit(artists),
            crash_reporter=self._crash_reporter,
            plugin_id=self._plugin_id,
        )

    @property
    def bitmap_cache(self) -> Any:
        """The cached bitmap of the last successfully drawn data layer, or None."""
        return self._bitmap_cache

    # ── Lock-guarded Qt/matplotlib entry points ────────────────────


class LockedFigureCanvas(_LockedPaint, _mpl_canvas_base()):  # type: ignore[misc]  # matplotlib is imported lazily (optional)
    """A plain `FigureCanvasQTAgg` that serializes all Agg rasterization behind a `RasterLock`.

    Matplotlib's Agg/FreeType backend is not thread-safe: concurrent draws
    from different `Figure` objects on different threads can corrupt shared
    C-level state (glyph cache, font transforms) and crash with garbage
    arguments deep in matplotlib's `ft2font`. Any plugin widget with its own
    standalone `FigureCanvasQTAgg` — one that doesn't need the full async
    compute/rasterize split `LayeredMatplotlibCanvas` provides — still shares
    the same process-wide matplotlib backend state as everything else, and
    so still needs its paint/draw calls serialized through the same lock
    instance. Use this class in place of `FigureCanvasQTAgg` instead of
    hand-rolling the lock dance again.

    `raster_lock` defaults to the shared `MPL_RASTER_LOCK` singleton,
    overridable at construction so tests can inject a private lock instead
    of the process-wide one.
    """

    def __init__(self, figure: Figure, raster_lock: RasterLock | None = None) -> None:
        super().__init__(figure)
        self.raster_lock = raster_lock or MPL_RASTER_LOCK
